
#!/usr/bin/env python3
"""
Barkr Unified Asset Database Q4 loader for Jewelry.

Grounded in:
- barkr-unified-db-dev(5).sql
- Q4 SOT Barkr DB Guide - Jewelry.csv
- the standardized Jewelry JSON reference files supplied with this loader generation task.

Null policy:
- Nullable database columns preserve JSON null as SQL NULL.
- Required textual values / lookup components use literal "N/A" when the source is
  null or blank. Lookup rows are resolved/created and their generated keys are used.
- Required typed values (UUID, boolean, integer) are NOT replaced with invented
  numeric/boolean sentinels. Such a record is rolled back and reported.
- Each JSON asset is one database transaction. A failed asset cannot leave partial
  SaleEvent / AssetListing / AssetPrice / lookup / feature rows behind.

Dependencies:
    pip install psycopg2-binary python-dotenv

Required workspace-root .env variables:
    DB_HOST
    DB_PORT
    DB_NAME
    DB_USER
    DB_PASSWORD
"""
from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping, Sequence

import psycopg2
from psycopg2.extras import register_uuid
from dotenv import load_dotenv

if __package__:
    from .loader_support import (
        LoaderSession,
        acquire_json_lock_and_check_duplicate,
        count_json_array,
        get_or_create_identity,
        get_or_create_uuid_pk,
        iter_json_array,
    )
else:  # Direct execution: python loader/barkr_<asset>_db_loader.py
    from loader_support import (  # type: ignore
        LoaderSession,
        acquire_json_lock_and_check_duplicate,
        count_json_array,
        get_or_create_identity,
        get_or_create_uuid_pk,
        iter_json_array,
    )

# psycopg2 UUID adapter for Python uuid.UUID <-> PostgreSQL uuid.
register_uuid()

ASSET_TYPE = 'Jewelry'
SCRIPT_DIR = Path(__file__).resolve().parent
JSON_PATHS = (
    SCRIPT_DIR / 'TRANSFORMED_DATA/remapped_jewelry.json',
)
# Some supplied auction/marketplace QA files intentionally reuse the same JSON IDs.
# AssetProcessing.json_id is treated as the idempotency key; a later occurrence of
# an already-pushed ID is skipped rather than inserted twice.

CANONICALIZE_DATA_SOURCE = True
KNOWN_SOURCE_QA_WARNING = None

NA_TEXT = "N/A"


class ValidationError(ValueError):
    pass


def qa_warn(message: str) -> None:
    print(f"[QA WARNING] {message}", file=sys.stderr)


def is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def required_text(value: Any, field: str, *, allow_na: bool = True) -> str:
    if is_missing(value):
        if allow_na:
            return NA_TEXT
        raise ValidationError(f"{field} is required and cannot safely use N/A")
    if isinstance(value, (dict, list, tuple, set)):
        raise ValidationError(f"{field} must be scalar text, got {type(value).__name__}")
    return str(value).strip()


def optional_text(value: Any, field: str) -> str | None:
    if is_missing(value):
        return None
    if isinstance(value, (dict, list, tuple, set)):
        raise ValidationError(f"{field} must be scalar text, got {type(value).__name__}")
    return str(value).strip()


def parse_uuid(value: Any, field: str) -> uuid.UUID:
    if is_missing(value):
        raise ValidationError(f"{field} is required UUID; N/A is not type-safe")
    try:
        return uuid.UUID(str(value).strip())
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValidationError(f"{field} must be a valid UUID: {value!r}") from exc


def parse_timestamp(value: Any, field: str, *, nullable: bool = True) -> datetime | None:
    if is_missing(value):
        if nullable:
            return None
        raise ValidationError(f"{field} is required timestamp; N/A is not type-safe")
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValidationError(f"{field} must be ISO date/timestamp, got {value!r}") from exc
    else:
        raise ValidationError(f"{field} must be ISO date/timestamp, got {type(value).__name__}")
    if dt.tzinfo is not None:
        raise ValidationError(
            f"{field} contains timezone information but the Barkr column is timestamp without time zone"
        )
    return dt


def parse_int(value: Any, field: str, *, nullable: bool = True) -> int | None:
    if is_missing(value):
        if nullable:
            return None
        raise ValidationError(f"{field} is required integer; N/A is not type-safe")
    if isinstance(value, bool):
        raise ValidationError(f"{field} must be integer, not boolean")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise ValidationError(f"{field} must be a whole integer, got {value!r}")
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        raise ValidationError(f"{field} must be a whole integer, got {value!r}")
    if isinstance(value, str):
        raw = value.strip()
        if raw.upper() == NA_TEXT:
            if nullable:
                raise ValidationError(
                    f"{field} is numeric and cannot safely store textual N/A; source must be null or numeric"
                )
            raise ValidationError(f"{field} is required integer; textual N/A is not type-safe")
        try:
            dec = Decimal(raw)
        except InvalidOperation as exc:
            raise ValidationError(f"{field} must be integer, got {value!r}") from exc
        if dec == dec.to_integral_value():
            return int(dec)
    raise ValidationError(f"{field} must be integer, got {value!r}")


def parse_float(value: Any, field: str, *, nullable: bool = True) -> float | None:
    if is_missing(value):
        if nullable:
            return None
        raise ValidationError(f"{field} is required numeric value; N/A is not type-safe")
    if isinstance(value, bool):
        raise ValidationError(f"{field} must be numeric, not boolean")
    try:
        return float(str(value).strip())
    except (ValueError, TypeError) as exc:
        raise ValidationError(f"{field} must be numeric, got {value!r}") from exc


def parse_decimal(value: Any, field: str, *, nullable: bool = True) -> Decimal | None:
    if is_missing(value):
        if nullable:
            return None
        raise ValidationError(f"{field} is required numeric value; N/A is not type-safe")
    if isinstance(value, bool):
        raise ValidationError(f"{field} must be numeric, not boolean")
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValidationError(f"{field} must be numeric, got {value!r}") from exc


def parse_bool(value: Any, field: str, *, nullable: bool = False) -> bool | None:
    if value is None:
        if nullable:
            return None
        raise ValidationError(f"{field} is required boolean; N/A is not type-safe")
    if isinstance(value, bool):
        return value
    raise ValidationError(f"{field} must be JSON boolean true/false, got {value!r}")


def parse_binary_bool(value: Any, field: str) -> bool:
    if value is None:
        raise ValidationError(f"{field} is required boolean; N/A is not type-safe")
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.strip() in ("0", "1"):
        return value.strip() == "1"
    raise ValidationError(f"{field} must be 0/1 (or JSON boolean), got {value!r}")


def parse_yes_no(value: Any, field: str) -> bool:
    if value is None:
        raise ValidationError(f"{field} is required yes/no boolean; N/A is not type-safe")
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized == "yes":
            return True
        if normalized == "no":
            return False
    raise ValidationError(f"{field} must be 'yes' or 'no', got {value!r}")


def canonical_numeric_text(value: Any, field: str, *, nullable: bool = True) -> str | None:
    if is_missing(value):
        if nullable:
            return None
        return NA_TEXT
    if isinstance(value, bool):
        raise ValidationError(f"{field} must be numeric, not boolean")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValidationError(f"{field} must be numeric, got {value!r}") from exc
    text = format(dec, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def one_text(value: Any, field: str) -> str:
    """Accept scalar or one-element list; reject multi-element cardinality."""
    if isinstance(value, list):
        if len(value) == 0:
            return NA_TEXT
        if len(value) > 1:
            raise ValidationError(
                f"{field} has {len(value)} values, but the Q4 schema has only one FK and no junction table"
            )
        value = value[0]
    return required_text(value, field)


def normalize_data_source(value: Any) -> str:
    raw = required_text(value, "data_source")
    if not CANONICALIZE_DATA_SOURCE or raw == NA_TEXT:
        return raw
    canonical = {
        "auction": "Auction",
        "marketplace": "Marketplace",
        "subscription": "Subscription",
    }
    return canonical.get(raw.casefold(), raw)


def connect_db():
    load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
    env_names = (
        "DB_HOST",
        "DB_PORT",
        "DB_NAME",
        "DB_USER",
        "DB_PASSWORD",
    )
    missing = [name for name in env_names if not os.getenv(name)]
    if missing:
        raise RuntimeError("Missing required .env variables: " + ", ".join(missing))
    return psycopg2.connect(
        host=os.environ["DB_HOST"],
        port=os.environ["DB_PORT"],
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )


def insert_common(cur, item: Mapping[str, Any]) -> tuple[uuid.UUID, int]:
    source_name = required_text(item.get("source_name"), "source_name")
    if KNOWN_SOURCE_QA_WARNING and source_name.casefold() == KNOWN_SOURCE_QA_WARNING[0].casefold():
        qa_warn(KNOWN_SOURCE_QA_WARNING[1])

    raw_asset_type = required_text(item.get("asset_type"), "asset_type", allow_na=False)
    if raw_asset_type.casefold() != ASSET_TYPE.casefold():
        raise ValidationError(
            f"asset_type {raw_asset_type!r} does not match this {ASSET_TYPE} loader"
        )

    location = required_text(item.get("location"), "location")
    source_name_id = get_or_create_identity(
        cur, "Source", "source_name_id", {"source_name": source_name}
    )
    asset_type_id = get_or_create_identity(
        cur,
        "AssetType",
        "asset_type_id",
        {"asset_type": ASSET_TYPE},
        case_insensitive_columns=("asset_type",),
    )
    location_id = get_or_create_identity(
        cur, "Location", "location_id", {"location": location}
    )

    sale_event_id = uuid.uuid4()
    sale_id = required_text(item.get("sale_id"), "sale_id")
    cur.execute(
        """
        INSERT INTO "SaleEvent"
            (sale_event_id, sale_id, source_name_id, asset_type_id, location_id,
             sale_date, sale_title, sale_url)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            sale_event_id,
            sale_id,
            source_name_id,
            asset_type_id,
            location_id,
            parse_timestamp(item.get("sale_date"), "sale_date"),
            optional_text(item.get("sale_title"), "sale_title"),
            optional_text(item.get("sale_url"), "sale_url"),
        ),
    )

    asset_listing_id = uuid.uuid4()
    cur.execute(
        """
        INSERT INTO "AssetListing"
            (asset_listing_id, sale_event_id, asset_number,
             description_block, image_url, asset_url)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (
            asset_listing_id,
            sale_event_id,
            optional_text(item.get("asset_number"), "asset_number"),
            optional_text(item.get("description_block"), "description_block"),
            optional_text(item.get("image_url"), "image_url"),
            optional_text(item.get("asset_url"), "asset_url"),
        ),
    )

    prices = item.get("asset_price")
    if prices is None:
        prices = []
    if not isinstance(prices, list):
        raise ValidationError("asset_price must be a JSON array or null")

    for index, price in enumerate(prices):
        if not isinstance(price, dict):
            raise ValidationError(f"asset_price[{index}] must be an object")
        pricing_type = required_text(
            price.get("pricing_type"), f"asset_price[{index}].pricing_type"
        )
        currency = required_text(
            price.get("currency"), f"asset_price[{index}].currency"
        ).upper()

        pricing_type_id = get_or_create_identity(
            cur,
            "PricingType",
            "pricing_type_id",
            {"pricing_type": pricing_type},
            case_insensitive_columns=("pricing_type",),
        )
        currency_id = get_or_create_identity(
            cur,
            "Currency",
            "currency_id",
            {"currency_code": currency},
            case_insensitive_columns=("currency_code",),
        )

        cur.execute(
            """
            INSERT INTO "AssetPrice"
                (asset_price_id, asset_listing_id, pricing_type_id, currency_id,
                 effective_date, amount, amount_usd)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                uuid.uuid4(),
                asset_listing_id,
                pricing_type_id,
                currency_id,
                parse_timestamp(
                    price.get("effective_date"),
                    f"asset_price[{index}].effective_date",
                ),
                parse_float(price.get("amount"), f"asset_price[{index}].amount"),
                parse_float(
                    price.get("amount_usd"), f"asset_price[{index}].amount_usd"
                ),
            ),
        )

    data_source = normalize_data_source(item.get("data_source"))
    data_source_id = get_or_create_identity(
        cur,
        "DataSource",
        "data_source_id",
        {"data_source": data_source},
        case_insensitive_columns=("data_source",),
    )
    return asset_listing_id, data_source_id


def insert_processing(
    cur, asset_listing_id: uuid.UUID, json_id: uuid.UUID, data_source_id: int
) -> None:
    cur.execute(
        """
        INSERT INTO "AssetProcessing"
            (asset_listing_id, json_id, data_source_id, push_date)
        VALUES (%s, %s, %s, CURRENT_TIMESTAMP)
        """,
        (asset_listing_id, json_id, data_source_id),
    )


def insert_asset_features(cur, item: Mapping[str, Any], asset_listing_id: uuid.UUID) -> None:
    brand_identifier_id = get_or_create_identity(
        cur, "JewelryBrand", "brand_identifier_id",
        {"brand_identifier": required_text(item.get("brand_identifier"), "brand_identifier")},
    )
    collection_identifier_id = get_or_create_identity(
        cur, "JewelryCollection", "collection_identifier_id",
        {"collection_identifier": required_text(item.get("collection_identifier"), "collection_identifier")},
    )
    model_identifier_id = get_or_create_identity(
        cur, "JewelryModel", "model_identifier_id",
        {"model_identifier": required_text(item.get("model_identifier"), "model_identifier")},
    )
    primary_id = get_or_create_identity(
        cur, "JewelryPrimary", "primary_id",
        {
            "primary_metal_type": required_text(item.get("primary_metal_type"), "primary_metal_type"),
            "primary_purity": required_text(item.get("primary_purity"), "primary_purity"),
            "primary_color": required_text(item.get("primary_color"), "primary_color"),
        },
    )
    gemstone_id = get_or_create_identity(
        cur, "JewelryGemstone", "gemstone_id",
        {
            "gemstone_type": required_text(item.get("gemstone_type"), "gemstone_type"),
            "gemstone_carat": parse_decimal(item.get("gemstone_carat"), "gemstone_carat"),
            "gemstone_shape": required_text(item.get("gemstone_shape"), "gemstone_shape"),
            "gemstone_color": required_text(item.get("gemstone_color"), "gemstone_color"),
            "gemstone_clarity": required_text(item.get("gemstone_clarity"), "gemstone_clarity"),
        },
    )

    if "diamond_fluorescence" in item:
        diamond_fluorescence = required_text(
            item.get("diamond_fluorescence"), "diamond_fluorescence"
        )
    elif "diamond_floresence" in item:
        qa_warn(
            "Using legacy guide spelling 'diamond_floresence'; upstream standardized key "
            "should be 'diamond_fluorescence'"
        )
        diamond_fluorescence = required_text(
            item.get("diamond_floresence"), "diamond_floresence"
        )
    else:
        diamond_fluorescence = NA_TEXT

    diamond_id = get_or_create_identity(
        cur, "JewelryDiamond", "diamond_id",
        {
            "diamond_carat": parse_decimal(item.get("diamond_carat"), "diamond_carat"),
            "diamond_color": required_text(item.get("diamond_color"), "diamond_color"),
            "diamond_fancy_color": required_text(item.get("diamond_fancy_color"), "diamond_fancy_color"),
            "diamond_clarity": required_text(item.get("diamond_clarity"), "diamond_clarity"),
            "diamond_cut_type": required_text(item.get("diamond_cut_type"), "diamond_cut_type"),
            "diamond_cut_grade": required_text(item.get("diamond_cut_grade"), "diamond_cut_grade"),
            "diamond_brand": required_text(item.get("diamond_brand"), "diamond_brand"),
            "diamond_certification": required_text(item.get("diamond_certification"), "diamond_certification"),
            "diamond_certificate": parse_int(item.get("diamond_certificate"), "diamond_certificate"),
            "diamond_type": required_text(item.get("diamond_type"), "diamond_type"),
            "diamond_potential": parse_int(item.get("diamond_potential"), "diamond_potential"),
            "diamond_source": required_text(item.get("diamond_source"), "diamond_source"),
            "diamond_mounting": required_text(item.get("diamond_mounting"), "diamond_mounting"),
            "diamond_polish": required_text(item.get("diamond_polish"), "diamond_polish"),
            "diamond_symmetry": required_text(item.get("diamond_symmetry"), "diamond_symmetry"),
            "diamond_fluorescence": diamond_fluorescence,
        },
    )
    pearl_id = get_or_create_identity(
        cur, "JewelryPearl", "pearl_id",
        {
            "pearl_type": required_text(item.get("pearl_type"), "pearl_type"),
            "pearl_diameter": parse_float(item.get("pearl_diameter"), "pearl_diameter"),
            "pearl_color": required_text(item.get("pearl_color"), "pearl_color"),
            "pearl_luster": required_text(item.get("pearl_luster"), "pearl_luster"),
        },
    )
    enamel_id = get_or_create_identity(
        cur, "JewelryEnamel", "enamel_id",
        {
            "enamel_primary_color": required_text(item.get("enamel_primary_color"), "enamel_primary_color"),
            "enamel_secondary_color": required_text(item.get("enamel_secondary_color"), "enamel_secondary_color"),
        },
    )
    country_id = get_or_create_identity(
        cur, "JewelryCountry", "country_id",
        {"country_of_origin": required_text(item.get("country_of_origin"), "country_of_origin")},
    )

    cur.execute(
        """
        INSERT INTO "JewelryFeatures"
            (asset_listing_id, brand_identifier_id, model_identifier_id, primary_id,
             gemstone_id, diamond_id, pearl_id, enamel_id, country_id,
             collection_identifier_id, product_name, reference_identifier,
             maker_signatures_and_hallmarks, total_item_weight_measurement,
             ring_size_measurement, jewelry_category_and_subtypes,
             necklace_length_measurement, bracelet_length_measurement,
             earring_length_measurement, pendant_length_measurement,
             chain_length_measurement, gemstone_count, diamond_count, pearl_count,
             gemstone_measurements, diamond_mounted, diamond_size, design_style,
             design_motif, lab, report_number, inclusions_note, item_count)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s)
        """,
        (
            asset_listing_id,
            brand_identifier_id,
            model_identifier_id,
            primary_id,
            gemstone_id,
            diamond_id,
            pearl_id,
            enamel_id,
            country_id,
            collection_identifier_id,
            optional_text(item.get("product_name"), "product_name"),
            optional_text(item.get("reference_identifier"), "reference_identifier"),
            optional_text(item.get("maker_signatures_and_hallmarks"), "maker_signatures_and_hallmarks"),
            parse_decimal(item.get("total_item_weight_measurement"), "total_item_weight_measurement"),
            optional_text(item.get("ring_size_measurement"), "ring_size_measurement"),
            optional_text(item.get("jewelry_category_and_subtypes"), "jewelry_category_and_subtypes"),
            parse_decimal(item.get("necklace_length_measurement"), "necklace_length_measurement"),
            parse_decimal(item.get("bracelet_length_measurement"), "bracelet_length_measurement"),
            parse_decimal(item.get("earring_length_measurement"), "earring_length_measurement"),
            parse_decimal(item.get("pendant_length_measurement"), "pendant_length_measurement"),
            parse_decimal(item.get("chain_length_measurement"), "chain_length_measurement"),
            parse_int(item.get("gemstone_count"), "gemstone_count"),
            parse_int(item.get("diamond_count"), "diamond_count"),
            parse_int(item.get("pearl_count"), "pearl_count"),
            optional_text(item.get("gemstone_measurements"), "gemstone_measurements"),
            parse_int(item.get("diamond_mounted"), "diamond_mounted"),
            parse_decimal(item.get("diamond_size"), "diamond_size"),
            optional_text(item.get("design_style"), "design_style"),
            optional_text(item.get("design_motif"), "design_motif"),
            optional_text(item.get("lab"), "lab"),
            optional_text(item.get("report_number"), "report_number"),
            optional_text(item.get("inclusions_note"), "inclusions_note"),
            parse_int(item.get("item_count"), "item_count"),
        ),
    )


def load_record(cur, item: Mapping[str, Any]) -> tuple[str, uuid.UUID | None]:
    json_id = parse_uuid(item.get("ID"), "ID")
    existing_listing = acquire_json_lock_and_check_duplicate(cur, json_id)
    if existing_listing is not None:
        return "skipped", existing_listing

    asset_listing_id, data_source_id = insert_common(cur, item)
    insert_asset_features(cur, item, asset_listing_id)
    insert_processing(cur, asset_listing_id, json_id, data_source_id)
    return "loaded", asset_listing_id


def main(input_json: Any = None, *, result_callback=None) -> int:
    paths = [Path(input_json)] if input_json is not None else [Path(p) for p in JSON_PATHS]
    missing_files = [str(p) for p in paths if not p.exists()]
    if missing_files:
        raise FileNotFoundError(
            "JSON input file(s) not found. Edit JSON_PATHS near the top of this script: "
            + ", ".join(missing_files)
        )

    # Every file is checked completely before connecting; records are then read one at a time.
    counts = [(path, count_json_array(path, ValidationError)) for path in paths]
    total = sum(count for _, count in counts)
    loaded = skipped = failed = 0
    processed = 0

    conn = connect_db()
    session = LoaderSession(conn)
    try:
        conn.autocommit = False
        for path, count in counts:
            print(f"\\nInput: {path} ({count} records)")
            for item in iter_json_array(path, ValidationError):
                processed += 1
                item_id = item.get("ID")
                record_result = {"record_id": str(item_id or ""), "asset_type": ASSET_TYPE, "status": "PASS", "action": "", "message": ""}
                try:
                    # One transaction per record; see loader_support for the round-trip savings.
                    with session.record() as cur:
                        status, listing_id = load_record(cur, item)
                    session.commit()
                    record_result.update(action=status, asset_listing_id=str(listing_id))
                    if status == "loaded":
                        loaded += 1
                        print(
                            f"[{processed}/{total}] LOADED  ID={item_id} "
                            f"asset_listing_id={listing_id}"
                        )
                    else:
                        skipped += 1
                        print(
                            f"[{processed}/{total}] SKIPPED duplicate ID={item_id} "
                            f"existing_asset_listing_id={listing_id}"
                        )
                except Exception as exc:
                    session.rollback()
                    failed += 1
                    record_result.update(status="FAIL", action="failed", message=f"{exc.__class__.__name__}: {exc}")
                    print(
                        f"[{processed}/{total}] FAILED  ID={item_id}: "
                        f"{exc.__class__.__name__}: {exc}",
                        file=sys.stderr,
                    )
                if result_callback is not None:
                    result_callback(record_result)
    finally:
        conn.close()

    print(
        f"\\nSummary for {ASSET_TYPE}: total={total}, loaded={loaded}, "
        f"skipped={skipped}, failed={failed}"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

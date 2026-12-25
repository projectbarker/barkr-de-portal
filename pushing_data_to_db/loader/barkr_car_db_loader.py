
#!/usr/bin/env python3
"""
Barkr Unified Asset Database Q4 loader for Car.

Grounded in:
- barkr-unified-db-dev(5).sql
- Q4 SOT Barkr DB Guide - Car.csv
- the standardized Car JSON reference files supplied with this loader generation task.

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

ASSET_TYPE = 'Car'
SCRIPT_DIR = Path(__file__).resolve().parent
JSON_PATHS = (
    SCRIPT_DIR / 'TRANSFORMED_DATA/remapped_car_auction.json',
    SCRIPT_DIR / 'TRANSFORMED_DATA/remapped_car_marketplace.json',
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
    manufacturer_id = get_or_create_identity(
        cur, "CarManufacturer", "manufacturer_id",
        {
            "manufacturer": required_text(item.get("manufacturer"), "manufacturer"),
            "model": required_text(item.get("model"), "model"),
        },
    )
    coach_builder_id = get_or_create_identity(
        cur, "CarCoachBuilder", "coach_builder_id",
        {"coach_builder": required_text(item.get("coach_builder"), "coach_builder")},
    )
    engine_type_id = get_or_create_identity(
        cur, "CarEngine", "engine_type_id",
        {"engine_type": required_text(item.get("engine_type"), "engine_type")},
    )
    transmission_type_id = get_or_create_identity(
        cur, "CarTransmission", "transmission_type_id",
        {"transmission_type": required_text(item.get("transmission_type"), "transmission_type")},
    )
    car_body_id = get_or_create_identity(
        cur, "CarBody", "car_body_id",
        {
            "body_style": required_text(item.get("body_style"), "body_style"),
            "plate_type": required_text(item.get("plate_type"), "plate_type"),
        },
    )
    color_id = get_or_create_identity(
        cur, "CarColor", "color_id",
        {
            "color_exterior": required_text(item.get("color_exterior"), "color_exterior"),
            "color_interior": required_text(item.get("color_interior"), "color_interior"),
        },
    )
    condition_id = get_or_create_identity(
        cur, "CarCondition", "condition_id",
        {
            "condition_exterior": required_text(item.get("condition_exterior"), "condition_exterior"),
            "condition_interior": required_text(item.get("condition_interior"), "condition_interior"),
            "condition_mechanical": required_text(item.get("condition_mechanical"), "condition_mechanical"),
        },
    )
    wheel_tire_id = get_or_create_identity(
        cur, "CarWheel", "wheel_tire_id",
        {
            "wheel_type": required_text(item.get("wheel_type"), "wheel_type"),
            "wheel_material": required_text(item.get("wheel_material"), "wheel_material"),
        },
    )
    car_tire_id = get_or_create_identity(
        cur, "CarTire", "car_tire_id",
        {
            "tire_brand": required_text(item.get("tire_brand"), "tire_brand"),
            "tire_type": required_text(item.get("tire_type"), "tire_type"),
        },
    )

    cur.execute(
        """
        INSERT INTO "CarFeatures"
            (asset_listing_id, manufacturer_id, coach_builder_id, year_of_manufacture,
             chassis_number, engine_number, body_number, engine_type_id,
             engine_displacement, transmission_type_id, drivetrain, suspension, brake,
             car_body_id, color_id, mileage, condition_id, matching_numbers,
             restoration_history, maintenance_records, provenance, production_number,
             notable_awards, race_history, factory_options, tools_and_accessories,
             documentation, current_status, historical_significance, cultural_reference,
             wheel_tire_id, car_tire_id, wheel_size, tire_size, spare_wheel)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            asset_listing_id,
            manufacturer_id,
            coach_builder_id,
            parse_int(item.get("year_of_manufacture"), "year_of_manufacture"),
            optional_text(item.get("chassis_number"), "chassis_number"),
            optional_text(item.get("engine_number"), "engine_number"),
            optional_text(item.get("body_number"), "body_number"),
            engine_type_id,
            optional_text(item.get("engine_displacement"), "engine_displacement"),
            transmission_type_id,
            optional_text(item.get("drivetrain"), "drivetrain"),
            optional_text(item.get("suspension"), "suspension"),
            optional_text(item.get("brake"), "brake"),
            car_body_id,
            color_id,
            required_text(item.get("mileage"), "mileage"),
            condition_id,
            parse_bool(item.get("matching_numbers"), "matching_numbers"),
            required_text(item.get("restoration_history"), "restoration_history"),
            required_text(item.get("maintenance_records"), "maintenance_records"),
            required_text(item.get("provenance"), "provenance"),
            required_text(item.get("production_number"), "production_number"),
            required_text(item.get("notable_awards"), "notable_awards"),
            required_text(item.get("race_history"), "race_history"),
            required_text(item.get("factory_options"), "factory_options"),
            required_text(item.get("tools_and_accessories"), "tools_and_accessories"),
            required_text(item.get("documentation"), "documentation"),
            required_text(item.get("current_status"), "current_status"),
            required_text(item.get("historical_significance"), "historical_significance"),
            required_text(item.get("cultural_reference"), "cultural_reference"),
            wheel_tire_id,
            car_tire_id,
            optional_text(item.get("wheel_size"), "wheel_size"),
            optional_text(item.get("tire_size"), "tire_size"),
            parse_bool(item.get("spare_wheel"), "spare_wheel"),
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

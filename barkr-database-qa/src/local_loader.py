from __future__ import annotations

import uuid
import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from collections.abc import Callable
from typing import Any

from .input_validator import InputBatch
from .artwork_loader import load_artwork
from .jewelry_loader import load_jewelry
from .watch_loader import load_watch
from .car_loader import load_car
from .collectible_loader import load_card, load_memorabilia
from .source_selection import records_grouped_by_source


@dataclass
class LocalLoadStats:
    inserted_records: int = 0
    reused_records: int = 0
    failed_records: int = 0


ProgressCallback = Callable[[int, int, dict[str, Any], str], None]


def load_batches(conn, batches: list[InputBatch], logger, progress: ProgressCallback | None = None,
                 *, group_by_source: bool = False) -> LocalLoadStats:
    stats = LocalLoadStats()
    total_records = sum(len(batch.records) for batch in batches)
    record_index = 0
    records = records_grouped_by_source(batches) if group_by_source else (
        record for batch in batches for record in batch.records)
    for record in records:
        record_index += 1
        try:
            if progress:
                progress(record_index, total_records, record, "loading")
            existed = _record_existed(conn, record["ID"], record.get("asset_type"))
            _load_record(conn, record)
            if existed:
                stats.reused_records += 1
                status = "reused"
            else:
                stats.inserted_records += 1
                status = "loaded"
            conn.commit()
            if progress:
                progress(record_index, total_records, record, status)
        except Exception as exc:
            conn.rollback()
            stats.failed_records += 1
            logger.exception("Local load failed for JSON ID %s: %s", record.get("ID"), exc)
            if progress:
                progress(record_index, total_records, record, "failed")
    return stats


def _load_record(conn, record: dict[str, Any]) -> None:
    asset = str(record.get("asset_type", "")).strip().lower()
    if asset in {"card", "memorabilia"}:
        with conn.cursor() as cur:
            (load_card if asset == "card" else load_memorabilia)(cur, record)
        return
    if str(record.get("asset_type", "")).strip().lower() == "car":
        with conn.cursor() as cur:
            load_car(cur, record)
        return
    if str(record.get("asset_type", "")).strip().lower() == "watch":
        with conn.cursor() as cur:
            load_watch(cur, record)
        return
    if str(record.get("asset_type", "")).strip().lower() == "jewelry":
        with conn.cursor() as cur:
            load_jewelry(cur, record)
        return
    if str(record.get("asset_type", "")).strip().lower() == "artwork":
        with conn.cursor() as cur:
            load_artwork(cur, record)
        return
    with conn.cursor() as cur:
        json_id = str(record["ID"])
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (json_id,))
        existed_before = _select_one(cur, 'SELECT auction_lot_id FROM "LotProcessing" WHERE json_id = %s', (json_id,))

        asset_type_id = _lookup_bigint(cur, '"AssetType"', "asset_type_id", "lower(asset_type) = lower(%s)", (record["asset_type"],), {"asset_type": record["asset_type"]})
        auction_house_id = _lookup_bigint(cur, '"AuctionHouse"', "auction_house_id", "lower(auction_house) = lower(%s)", (_text(record.get("auction_house")),), {"auction_house": _text(record.get("auction_house"))})
        currency_code = _currency_code(record.get("currency"))
        currency_id = _lookup_bigint(cur, '"Currency"', "currency_id", "upper(currency_code) = upper(%s)", (currency_code,), {"currency_code": currency_code})
        location_text = _text(record.get("location"))
        if location_text is None and str(record.get("asset_type", "")).strip().lower() == "jet":
            location_text = "Unknown"
        location_id = _lookup_bigint(cur, '"Location"', "location_id", "lower(location) = lower(%s)", (location_text,), {"location": location_text}) if location_text is not None else None

        auction_sale_id = _lookup_sale(cur, record, auction_house_id, currency_id, asset_type_id, location_id)
        auction_lot_id = existed_before[0] if existed_before else str(uuid.uuid4())
        _upsert_auction_lot(cur, auction_lot_id, auction_sale_id, record)

        if str(record.get("asset_type", "")).strip().lower() == "artwork":
            _upsert_lot_processing(cur, json_id, auction_lot_id, record)
            _upsert_artwork(cur, auction_lot_id, record)
        elif str(record.get("asset_type", "")).strip().lower() == "watch":
            _upsert_watch(cur, auction_lot_id, record)
            _upsert_lot_processing(cur, json_id, auction_lot_id, record)
        elif str(record.get("asset_type", "")).strip().lower() == "jewelry":
            # JewelryFeatures and LotProcessing are sibling branches anchored
            # independently to AuctionLot. Resolve Jewelry lookup rows and
            # write JewelryFeatures before writing the processing branch.
            _upsert_jewelry(cur, auction_lot_id, record)
            _upsert_lot_processing(cur, json_id, auction_lot_id, record)
        elif str(record.get("asset_type", "")).strip().lower() == "jet":
            # JetFeatures and LotProcessing are sibling branches anchored to
            # the same AuctionLot; LotProcessing is not a parent of JetFeatures.
            _upsert_jet(cur, auction_lot_id, record)
            _upsert_lot_processing(cur, json_id, auction_lot_id, record)


def _record_existed(conn, json_id: str, asset_type: str | None = None) -> bool:
    with conn.cursor() as cur:
        table = "AssetProcessing" if str(asset_type).strip().lower() in {"artwork", "jewelry", "watch", "car", "card", "memorabilia"} else "LotProcessing"
        row = _select_one(cur, f'SELECT 1 FROM public."{table}" WHERE json_id = %s', (json_id,))
        return row is not None


def _lookup_sale(cur, record: dict[str, Any], auction_house_id: int, currency_id: int, asset_type_id: int, location_id: int | None) -> str:
    sale_id = _text(record.get("sale_id")) or _generated_sale_id(record)
    row = _select_one(cur, 'SELECT auction_sale_id FROM "AuctionSale" WHERE json_sale_id = %s LIMIT 1', (sale_id,))
    auction_sale_id = row[0] if row else str(uuid.uuid4())
    cur.execute(
        """
        INSERT INTO "AuctionSale" (
            auction_sale_id, json_sale_id, auction_house_id, currency_id, asset_type_id, location_id,
            sale_date, auction_title, auction_url
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (auction_sale_id) DO UPDATE SET
            auction_house_id = EXCLUDED.auction_house_id,
            currency_id = EXCLUDED.currency_id,
            asset_type_id = EXCLUDED.asset_type_id,
            location_id = EXCLUDED.location_id,
            sale_date = EXCLUDED.sale_date,
            auction_title = EXCLUDED.auction_title,
            auction_url = EXCLUDED.auction_url
        """,
        (
            auction_sale_id,
            sale_id,
            auction_house_id,
            currency_id,
            asset_type_id,
            location_id,
            _text(record.get("sale_date")),
            _text(record.get("auction_title")),
            _text(record.get("auction_url")),
        ),
    )
    return auction_sale_id


def _generated_sale_id(record: dict[str, Any]) -> str:
    parts = [
        "generated",
        _text(record.get("asset_type")) or "unknown_asset",
        _text(record.get("auction_house")) or "unknown_house",
        _text(record.get("sale_date")) or "unknown_date",
        _text(record.get("auction_title")) or "unknown_title",
        _text(record.get("auction_url")) or "unknown_url",
    ]
    return ":".join(part.replace(":", "-") for part in parts)


def _upsert_auction_lot(cur, auction_lot_id: str, auction_sale_id: str, record: dict[str, Any]) -> None:
    cur.execute(
        """
        INSERT INTO "AuctionLot" (
            auction_lot_id, auction_sale_id, lot_number, ah_low_estimate, ah_high_estimate,
            ah_bp_price, description_block, image_url, lot_url
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (auction_lot_id) DO UPDATE SET
            auction_sale_id = EXCLUDED.auction_sale_id,
            lot_number = EXCLUDED.lot_number,
            ah_low_estimate = EXCLUDED.ah_low_estimate,
            ah_high_estimate = EXCLUDED.ah_high_estimate,
            ah_bp_price = EXCLUDED.ah_bp_price,
            description_block = EXCLUDED.description_block,
            image_url = EXCLUDED.image_url,
            lot_url = EXCLUDED.lot_url
        """,
        (
            auction_lot_id,
            auction_sale_id,
            _text(record.get("lot_number")),
            _decimal(record.get("ah_low_estimate")),
            _decimal(record.get("ah_high_estimate")),
            _decimal(record.get("ah_bp_price")),
            _text(record.get("description_block")),
            _text(record.get("image_url")),
            _text(record.get("lot_url")),
        ),
    )


def _upsert_lot_processing(cur, json_id: str, auction_lot_id: str, record: dict[str, Any]) -> None:
    lot_processing_id = _select_one(cur, 'SELECT lot_process_id FROM "LotProcessing" WHERE json_id = %s', (json_id,))
    lot_processing_id = lot_processing_id[0] if lot_processing_id else _next_bigint(cur, '"LotProcessing"', "lot_process_id")
    cur.execute(
        """
        INSERT INTO "LotProcessing" (
            lot_process_id, auction_lot_id, json_id, ah_low_estimate_usd, ah_high_estimate_usd,
            ah_bp_price_usd, ah_price, ah_price_usd, push_date
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (lot_process_id) DO UPDATE SET
            auction_lot_id = EXCLUDED.auction_lot_id,
            json_id = EXCLUDED.json_id,
            ah_low_estimate_usd = EXCLUDED.ah_low_estimate_usd,
            ah_high_estimate_usd = EXCLUDED.ah_high_estimate_usd,
            ah_bp_price_usd = EXCLUDED.ah_bp_price_usd,
            ah_price = EXCLUDED.ah_price,
            ah_price_usd = EXCLUDED.ah_price_usd,
            push_date = EXCLUDED.push_date
        """,
        (
            lot_processing_id,
            auction_lot_id,
            json_id,
            _decimal(record.get("ah_low_estimate_usd")),
            _decimal(record.get("ah_high_estimate_usd")),
            _decimal(record.get("ah_bp_price_usd")),
            _decimal(record.get("ah_price")),
            _decimal(record.get("ah_price_usd")),
            datetime.now(),
        ),
    )


def _upsert_artwork(cur, auction_lot_id: str, record: dict[str, Any]) -> None:
    artist_id = _lookup_artist(cur, record)
    medium_id = _lookup_bigint(cur, '"ArtworkMedium"', "medium_id", "lower(medium) = lower(%s)", (_text(record.get("medium")),), {"medium": _text(record.get("medium"))}) if _text(record.get("medium")) is not None else None
    material_id = _lookup_material(cur, record, medium_id)
    unit_text = _text(record.get("unit")) or "Unknown"
    unit_id = _lookup_bigint(cur, '"ArtworkUnit"', "unit_id", "lower(unit) = lower(%s)", (unit_text,), {"unit": unit_text})
    authorship_id = _lookup_bigint(cur, '"Authorship"', "authorship_id", "lower(authorship) = lower(%s)", (_text(record.get("authorship")),), {"authorship": _text(record.get("authorship"))}) if _text(record.get("authorship")) is not None else None
    artwork_id = _select_one(cur, 'SELECT artwork_id FROM "ArtworkFeatures" WHERE auction_lot_id = %s', (auction_lot_id,))
    artwork_id = artwork_id[0] if artwork_id else str(uuid.uuid4())
    creation_year = _int(record.get("year_of_creation"))
    cur.execute(
        """
        INSERT INTO "ArtworkFeatures" (
            artwork_id, auction_lot_id, artwork_title, artist_id, authorship_id, material_id,
            depth, width, height, unit_id, signed, dated, titled, creation_year_start, creation_year_end,
            provenance, subject_matter, item_count, edition
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (artwork_id) DO UPDATE SET
            artwork_title = EXCLUDED.artwork_title,
            artist_id = EXCLUDED.artist_id,
            authorship_id = EXCLUDED.authorship_id,
            material_id = EXCLUDED.material_id,
            depth = EXCLUDED.depth,
            width = EXCLUDED.width,
            height = EXCLUDED.height,
            unit_id = EXCLUDED.unit_id,
            signed = EXCLUDED.signed,
            dated = EXCLUDED.dated,
            titled = EXCLUDED.titled,
            creation_year_start = EXCLUDED.creation_year_start,
            creation_year_end = EXCLUDED.creation_year_end,
            provenance = EXCLUDED.provenance,
            subject_matter = EXCLUDED.subject_matter,
            item_count = EXCLUDED.item_count,
            edition = EXCLUDED.edition
        """,
        (
            artwork_id,
            auction_lot_id,
            _text(record.get("artwork_title")),
            artist_id,
            authorship_id,
            material_id,
            _decimal(record.get("length")),
            _decimal(record.get("width")),
            _decimal(record.get("height")),
            unit_id,
            _bool(record.get("signed")),
            _bool(record.get("dated")),
            _bool(record.get("titled")),
            creation_year,
            creation_year,
            _text(record.get("provenance")),
            _text(record.get("subject_matter")),
            _int(record.get("item_count")),
            _text(record.get("edition")),
        ),
    )


def _upsert_watch(cur, auction_lot_id: str, record: dict[str, Any]) -> None:
    brand_model_id = _lookup_watch_brand_model(cur, record)
    case_material_id = _lookup_watch_value(cur, '"WatchCaseMaterial"', "case_material_id", "case_material", record.get("case_material"))
    band_material_id = _lookup_watch_value(cur, '"WatchBandMaterial"', "band_material_id", "band_material", record.get("band_material"))
    dial_color_id = _lookup_watch_value(cur, '"WatchDialColor"', "dial_color_id", "dial_color", record.get("dial_color"))
    gold_type_id = _lookup_watch_value(cur, '"WatchGoldType"', "gold_type_id", "gold_type", record.get("gold_type"))
    watch_id = _select_one(cur, 'SELECT watch_id FROM "WatchFeatures" WHERE auction_lot_id = %s', (auction_lot_id,))
    watch_id = watch_id[0] if watch_id else str(uuid.uuid4())
    cur.execute(
        """
        INSERT INTO "WatchFeatures" (
            watch_id, auction_lot_id, brand_model_id, case_material_id, band_material_id,
            dial_color_id, gold_type_id, reference_number, year_manufactured, box,
            papers, gold_present, diamonds, karats, diamonds_quantity, case_size, condition
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (watch_id) DO UPDATE SET
            auction_lot_id = EXCLUDED.auction_lot_id,
            brand_model_id = EXCLUDED.brand_model_id,
            case_material_id = EXCLUDED.case_material_id,
            band_material_id = EXCLUDED.band_material_id,
            dial_color_id = EXCLUDED.dial_color_id,
            gold_type_id = EXCLUDED.gold_type_id,
            reference_number = EXCLUDED.reference_number,
            year_manufactured = EXCLUDED.year_manufactured,
            box = EXCLUDED.box,
            papers = EXCLUDED.papers,
            gold_present = EXCLUDED.gold_present,
            diamonds = EXCLUDED.diamonds,
            karats = EXCLUDED.karats,
            diamonds_quantity = EXCLUDED.diamonds_quantity,
            case_size = EXCLUDED.case_size,
            condition = EXCLUDED.condition
        """,
        (
            watch_id,
            auction_lot_id,
            brand_model_id,
            case_material_id,
            band_material_id,
            dial_color_id,
            gold_type_id,
            _text(record.get("ref_no")),
            _int(record.get("year_manufactured")),
            _bool_or_false(record.get("box")),
            _bool_or_false(record.get("papers")),
            _bool_or_false(record.get("gold_present")),
            _bool_or_false(record.get("diamonds")),
            _float(record.get("karats")),
            _int(record.get("diamonds_quantity")),
            _text(record.get("case_size")),
            _text(record.get("condition")),
        ),
    )


def _lookup_watch_brand_model(cur, record: dict[str, Any]) -> int | None:
    brand = _text(record.get("brand")) or "Unknown"
    model = _text(record.get("model")) or "Unknown"
    return _lookup_bigint(
        cur,
        '"WatchBrandModel"',
        "brand_model_id",
        "lower(brand) IS NOT DISTINCT FROM lower(%s) AND lower(model) IS NOT DISTINCT FROM lower(%s)",
        (brand, model),
        {"brand": brand, "model": model},
    )


def _lookup_watch_value(cur, table: str, id_column: str, value_column: str, value: Any) -> int | None:
    text = _text(value) or "Unknown"
    return _lookup_bigint(cur, table, id_column, f"lower({value_column}) = lower(%s)", (text,), {value_column: text})


def _upsert_jewelry(cur, auction_lot_id: str, record: dict[str, Any]) -> None:
    brand_id = _lookup_required_value(cur, '"JewelryBrand"', "brand_identifier_id", "brand_identifier", record.get("brand_identifier"))
    model_id = _lookup_required_value(cur, '"JewelryModel"', "model_identifier_id", "model_identifier", record.get("model_identifier"))
    collection_id = _lookup_required_value(cur, '"JewelryCollection"', "collection_identifier_id", "collection_identifier", record.get("collection_identifier"))
    country_id = _lookup_required_value(cur, '"JewelryCountry"', "country_id", "country_of_origin", record.get("country_of_origin"))
    primary_id = _lookup_required_multi(
        cur,
        '"JewelryPrimary"',
        "primary_id",
        {
            "primary_metal_type": record.get("primary_metal_type"),
            "primary_purity": record.get("primary_purity"),
            "primary_color": record.get("primary_color"),
        },
        "primary_metal_type",
    )
    diamond_id = _lookup_required_multi(
        cur,
        '"JewelryDiamond"',
        "diamond_id",
        {
            "diamond_carat": _decimal(record.get("diamond_carat")),
            "diamond_color": record.get("diamond_color"),
            "diamond_fancy_color": record.get("diamond_fancy_color"),
            "diamond_clarity": record.get("diamond_clarity"),
            "diamond_cut_type": record.get("diamond_cut_type"),
            "diamond_cut_grade": record.get("diamond_cut_grade"),
            "diamond_brand": record.get("diamond_brand"),
            "diamond_certification": record.get("diamond_certification") or record.get("diamond_certificate"),
            "diamond_type": record.get("diamond_type"),
            "diamond_source": record.get("diamond_source"),
            "diamond_mounting": record.get("diamond_mounting"),
            "diamond_polish": record.get("diamond_polish"),
            "diamond_symmetry": record.get("diamond_symmetry"),
            "diamond_fluorescence": record.get("diamond_fluorescence") or record.get("diamond_flouresence"),
        },
        "diamond_type",
    )
    gemstone_id = _lookup_required_multi(
        cur,
        '"JewelryGemstone"',
        "gemstone_id",
        {
            "gemstone_type": record.get("gemstone_type"),
            "gemstone_carat": _decimal(record.get("gemstone_carat")),
            "gemstone_shape": record.get("gemstone_shape"),
            "gemstone_color": record.get("gemstone_color"),
            "gemstone_clarity": record.get("gemstone_clarity"),
        },
        "gemstone_type",
    )
    pearl_id = _lookup_required_multi(
        cur,
        '"JewelryPearl"',
        "pearl_id",
        {
            "pearl_type": record.get("pearl_type"),
            "pearl_color": record.get("pearl_color"),
            "pearl_luster": record.get("pearl_luster"),
        },
        "pearl_type",
    )
    enamel_id = _lookup_required_multi(
        cur,
        '"JewelryEnamel"',
        "enamel_id",
        {
            "enamel_primary_color": record.get("enamel_primary_color"),
            "enamel_secondary_color": record.get("enamel_secondary_color"),
        },
        "enamel_primary_color",
    )
    jewelry_id = _select_one(cur, 'SELECT jewelry_id FROM "JewelryFeatures" WHERE auction_lot_id = %s', (auction_lot_id,))
    jewelry_id = jewelry_id[0] if jewelry_id else _next_bigint(cur, '"JewelryFeatures"', "jewelry_id")
    cur.execute(
        """
        INSERT INTO "JewelryFeatures" (
            jewelry_id, auction_lot_id, brand_identifier_id, model_identifier_id, primary_id,
            gemstone_id, diamond_id, pearl_id, enamel_id, country_id, collection_identifier_id,
            product_name, reference_identifier, maker_signatures_and_hallmarks,
            total_item_weight_measurement, ring_size_measurement, jewelry_category_and_subtypes,
            necklace_length_measurement, bracelet_length_measurement, earring_length_measurement,
            pendant_length_measurement, chain_length_measurement, gemstone_count, diamond_count,
            pearl_count, gemstone_measurements, diamond_mounted, diamond_size, design_style,
            design_motif, lab, report_number, inclusions_note, item_count
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (jewelry_id) DO UPDATE SET
            brand_identifier_id = EXCLUDED.brand_identifier_id,
            model_identifier_id = EXCLUDED.model_identifier_id,
            collection_identifier_id = EXCLUDED.collection_identifier_id,
            country_id = EXCLUDED.country_id,
            primary_id = EXCLUDED.primary_id,
            diamond_id = EXCLUDED.diamond_id,
            gemstone_id = EXCLUDED.gemstone_id,
            pearl_id = EXCLUDED.pearl_id,
            enamel_id = EXCLUDED.enamel_id,
            product_name = EXCLUDED.product_name,
            reference_identifier = EXCLUDED.reference_identifier,
            maker_signatures_and_hallmarks = EXCLUDED.maker_signatures_and_hallmarks,
            total_item_weight_measurement = EXCLUDED.total_item_weight_measurement,
            ring_size_measurement = EXCLUDED.ring_size_measurement,
            jewelry_category_and_subtypes = EXCLUDED.jewelry_category_and_subtypes,
            necklace_length_measurement = EXCLUDED.necklace_length_measurement,
            bracelet_length_measurement = EXCLUDED.bracelet_length_measurement,
            earring_length_measurement = EXCLUDED.earring_length_measurement,
            pendant_length_measurement = EXCLUDED.pendant_length_measurement,
            chain_length_measurement = EXCLUDED.chain_length_measurement,
            gemstone_count = EXCLUDED.gemstone_count,
            diamond_count = EXCLUDED.diamond_count,
            pearl_count = EXCLUDED.pearl_count,
            gemstone_measurements = EXCLUDED.gemstone_measurements,
            diamond_mounted = EXCLUDED.diamond_mounted,
            diamond_size = EXCLUDED.diamond_size,
            design_style = EXCLUDED.design_style,
            design_motif = EXCLUDED.design_motif,
            lab = EXCLUDED.lab,
            report_number = EXCLUDED.report_number,
            inclusions_note = EXCLUDED.inclusions_note,
            item_count = EXCLUDED.item_count
        """,
        (
            jewelry_id,
            auction_lot_id,
            brand_id,
            model_id,
            primary_id,
            gemstone_id,
            diamond_id,
            pearl_id,
            enamel_id,
            country_id,
            collection_id,
            _text(record.get("product_name")),
            _text(record.get("reference_identifier")),
            _text(record.get("maker_signatures_and_hallmarks")),
            _decimal(record.get("total_item_weight_measurement")),
            _text(record.get("ring_size_measurement")),
            _text(record.get("jewelry_category_and_subtypes")),
            _decimal(record.get("necklace_length_measurement")),
            _decimal(record.get("bracelet_length_measurement")),
            _decimal(record.get("earring_length_measurement")),
            _decimal(record.get("pendant_length_measurement")),
            _decimal(record.get("chain_length_measurement")),
            _int(record.get("gemstone_count")),
            _int(record.get("diamond_count")),
            _int(record.get("pearl_count")),
            _text(record.get("gemstone_measurements")),
            _int(record.get("diamond_mounted")),
            _decimal(record.get("diamond_size")),
            _text(record.get("design_style")),
            _text(record.get("design_motif")),
            _text(record.get("lab")),
            _text(record.get("report_number")),
            _text(record.get("inclusions_note")),
            _int(record.get("item_count")),
        ),
    )




def _lookup_optional_value(cur, table: str, id_column: str, value_column: str, value: Any) -> int | None:
    text = _text(value)
    if text is None:
        return None
    return _lookup_bigint(cur, table, id_column, f"{value_column} = %s", (text,), {value_column: text})


def _upsert_jet(cur, auction_lot_id: str, record: dict[str, Any]) -> None:
    make = _text(record.get("make")) or "Unknown"
    model = _text(record.get("model")) or "Unknown"
    sub_model = _text(record.get("sub_model")) or "Unknown"
    make_model_id = _lookup_bigint(
        cur,
        '"JetMakeModel"',
        "make_model_id",
        "make = %s AND model = %s AND sub_model = %s",
        (make, model, sub_model),
        {"make": make, "model": model, "sub_model": sub_model},
    )
    _upsert_jet_tail(cur, auction_lot_id, record, make_model_id)




def _upsert_jet_tail(cur, auction_lot_id: str, record: dict[str, Any], make_model_id: int) -> None:
    type_id = _lookup_required_value(cur, '"JetType"', "type_id", "type", record.get("type"))
    engine_model = _text(record.get("engine_model_and_manufacturer")) or "Unknown"
    engine_programs = _text(record.get("engine_maintenance_and_programs")) or "Unknown"
    engine_id = _lookup_bigint(
        cur,
        '"JetEngine"',
        "engine_id",
        "engine_model_and_manufacturer = %s AND engine_maintenance_and_programs = %s",
        (engine_model, engine_programs),
        {
            "engine_model_and_manufacturer": engine_model,
            "engine_maintenance_and_programs": engine_programs,
        },
    )
    country_id = _lookup_required_value(
        cur,
        '"JetCountry"',
        "country_of_registration_id",
        "country_of_registration",
        record.get("country_of_registration"),
    )
    vref_id = _lookup_required_value(
        cur,
        '"VREFRating"',
        "vref_demand_rating_id",
        "vref_demand_rating",
        record.get("vref_demand_rating"),
    )
    usage_id = _lookup_required_value(
        cur,
        '"JetUsage"',
        "usage_id",
        "usage",
        record.get("usage"),
    )
    existing = _select_one(cur, 'SELECT jet_id FROM "JetFeatures" WHERE auction_lot_id = %s', (auction_lot_id,))
    jet_id = existing[0] if existing else _next_bigint(cur, '"JetFeatures"', "jet_id")
    cur.execute(
        """
        INSERT INTO "JetFeatures" (
            jet_id, auction_lot_id, make_model_id, type_id, manufacture_year, age,
            delivery_year, serial_number, production_range, total_aircraft_built,
            current_operational_aircraft, specifications_and_parts, capability_specifications,
            engine_id, engine_time, airframe_time, apu_time, equipment,
            certifications_and_inspections, overhaul_records, modification_records,
            country_of_registration_id, registration_documentation, airworthiness_directives,
            form_8130, log_book, interior_configuration, exterior_configuration,
            avionics_suite, base_location, vref_demand_rating_id, usage_id
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (jet_id) DO UPDATE SET
            auction_lot_id = EXCLUDED.auction_lot_id,
            make_model_id = EXCLUDED.make_model_id,
            type_id = EXCLUDED.type_id,
            manufacture_year = EXCLUDED.manufacture_year,
            age = EXCLUDED.age,
            delivery_year = EXCLUDED.delivery_year,
            serial_number = EXCLUDED.serial_number,
            production_range = EXCLUDED.production_range,
            total_aircraft_built = EXCLUDED.total_aircraft_built,
            current_operational_aircraft = EXCLUDED.current_operational_aircraft,
            specifications_and_parts = EXCLUDED.specifications_and_parts,
            capability_specifications = EXCLUDED.capability_specifications,
            engine_id = EXCLUDED.engine_id,
            engine_time = EXCLUDED.engine_time,
            airframe_time = EXCLUDED.airframe_time,
            apu_time = EXCLUDED.apu_time,
            equipment = EXCLUDED.equipment,
            certifications_and_inspections = EXCLUDED.certifications_and_inspections,
            overhaul_records = EXCLUDED.overhaul_records,
            modification_records = EXCLUDED.modification_records,
            country_of_registration_id = EXCLUDED.country_of_registration_id,
            registration_documentation = EXCLUDED.registration_documentation,
            airworthiness_directives = EXCLUDED.airworthiness_directives,
            form_8130 = EXCLUDED.form_8130,
            log_book = EXCLUDED.log_book,
            interior_configuration = EXCLUDED.interior_configuration,
            exterior_configuration = EXCLUDED.exterior_configuration,
            avionics_suite = EXCLUDED.avionics_suite,
            base_location = EXCLUDED.base_location,
            vref_demand_rating_id = EXCLUDED.vref_demand_rating_id,
            usage_id = EXCLUDED.usage_id
        """,
        (
            jet_id, auction_lot_id, make_model_id, type_id,
            _optional_integer(record.get("manufacture_year"), "manufacture_year"),
            _required_integer(record.get("age"), "age"),
            _optional_integer(record.get("delivery_year"), "delivery_year"),
            _text(record.get("serial_number")), _text(record.get("production_range")),
            _required_integer(record.get("total_aircraft_built"), "total_aircraft_built"),
            _required_integer(record.get("current_operational_aircraft"), "current_operational_aircraft"),
            _text(record.get("specifications_and_parts")), _text(record.get("capability_specifications")),
            engine_id, _text(record.get("engine_time")), _decimal_text(record.get("airframe_time")),
            _decimal_text(record.get("apu_time")), _text(record.get("equipment")),
            _text(record.get("certifications_and_inspections")), _text(record.get("overhaul_records")),
            _text(record.get("modification_records")), country_id,
            _text(record.get("registration_documentation")), _text(record.get("airworthiness_directives")),
            _text(record.get("form_8130")), _required_native_bool(record.get("log_book"), "log_book"),
            _text(record.get("interior_configuration")), _text(record.get("exterior_condition")),
            _text(record.get("avionics_suite")), _text(record.get("base_location")), vref_id, usage_id,
        ),
    )


def _lookup_required_value(cur, table: str, id_column: str, value_column: str, value: Any) -> int:
    text = _text(value) or "Unknown"
    return _lookup_bigint(cur, table, id_column, f"{value_column} = %s", (text,), {value_column: text})


def _lookup_required_multi(cur, table: str, id_column: str, values: dict[str, Any], fallback_column: str, fill_missing: bool = False) -> int:
    normalized = {column: _text(value) if not isinstance(value, Decimal) else value for column, value in values.items()}
    if all(value is None for value in normalized.values()):
        normalized[fallback_column] = "Unknown"
    if fill_missing:
        normalized = {column: value if value is not None else "Unknown" for column, value in normalized.items()}
    where_sql = " AND ".join(f"{column} IS NOT DISTINCT FROM %s" for column in normalized)
    return _lookup_bigint(cur, table, id_column, where_sql, tuple(normalized.values()), normalized)


def _lookup_optional_multi(cur, table: str, id_column: str, values: dict[str, Any]) -> int | None:
    normalized = {column: _text(value) for column, value in values.items()}
    if all(value is None for value in normalized.values()):
        return None
    where_sql = " AND ".join(f"{column} IS NOT DISTINCT FROM %s" for column in normalized)
    return _lookup_bigint(cur, table, id_column, where_sql, tuple(normalized.values()), normalized)


def _single_text(value: Any) -> str | None:
    if isinstance(value, list):
        cleaned = [_text(item) for item in value if _text(item) is not None]
        return cleaned[0] if cleaned else None
    return _text(value)


def _lookup_artist(cur, record: dict[str, Any]) -> str | None:
    name = _text(record.get("artist_name"))
    if name is None:
        return None
    birth = _int(record.get("artist_birth"))
    death = _int(record.get("artist_death"))
    row = _select_one(
        cur,
        'SELECT artist_id FROM "Artist" WHERE lower(artist_name) = lower(%s) AND artist_birth IS NOT DISTINCT FROM %s AND artist_death IS NOT DISTINCT FROM %s LIMIT 1',
        (name, birth, death),
    )
    artist_id = row[0] if row else str(uuid.uuid4())
    cur.execute(
        """
        INSERT INTO "Artist" (artist_id, artist_name, artist_birth, artist_death)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (artist_id) DO UPDATE SET
            artist_name = EXCLUDED.artist_name,
            artist_birth = EXCLUDED.artist_birth,
            artist_death = EXCLUDED.artist_death
        """,
        (artist_id, name, birth, death),
    )
    return artist_id


def _lookup_material(cur, record: dict[str, Any], medium_id: int | None) -> int | None:
    material = _text(record.get("material"))
    if material is None:
        return None
    row = _select_one(cur, 'SELECT material_id FROM "ArtworkMaterial" WHERE material = %s LIMIT 1', (material,))
    material_id = row[0] if row else _next_bigint(cur, '"ArtworkMaterial"', "material_id")
    cur.execute(
        """
        INSERT INTO "ArtworkMaterial" (material_id, material, medium_id)
        VALUES (%s, %s, %s)
        ON CONFLICT (material_id) DO UPDATE SET material = EXCLUDED.material, medium_id = EXCLUDED.medium_id
        """,
        (material_id, material, medium_id),
    )
    return material_id


def _lookup_bigint(cur, table: str, id_column: str, where_sql: str, params: tuple[Any, ...], values: dict[str, Any]) -> int:
    row = _select_one(cur, f"SELECT {id_column} FROM {table} WHERE {where_sql} LIMIT 1", params)
    item_id = row[0] if row else _next_bigint(cur, table, id_column)
    columns = [id_column] + list(values)
    placeholders = ", ".join(["%s"] * len(columns))
    update_assignments = ", ".join(f"{column} = EXCLUDED.{column}" for column in values)
    cur.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders}) ON CONFLICT ({id_column}) DO UPDATE SET {update_assignments}",
        (item_id, *values.values()),
    )
    return item_id


def _next_bigint(cur, table: str, column: str) -> int:
    cur.execute(f"SELECT COALESCE(MAX({column}), 0) + 1 FROM {table}")
    return int(cur.fetchone()[0])


def _select_one(cur, query: str, params: tuple[Any, ...]) -> tuple[Any, ...] | None:
    cur.execute(query, params)
    return cur.fetchone()


def _text(value: Any) -> str | None:
    if _is_nullish(value):
        return None
    return str(value)


def _currency_code(value: Any) -> str | None:
    text = _text(value)
    return text.strip().upper() if text is not None else None


def _decimal(value: Any) -> Decimal | None:
    if _is_nullish(value):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Cannot convert {value!r} to Decimal") from exc
    if result.is_nan():
        return None
    if not result.is_finite():
        raise ValueError(f"Cannot convert non-finite value {value!r} to Decimal")
    return result


def _int(value: Any) -> int | None:
    if _is_nullish(value):
        return None
    result = Decimal(str(value))
    return None if result.is_nan() else int(result)


def _float(value: Any) -> float | None:
    if _is_nullish(value):
        return None
    result = float(value)
    return None if result != result else result


def _bool(value: Any) -> bool | None:
    if _is_nullish(value):
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"yes", "true", "1", "y"}:
        return True
    if text in {"no", "false", "0", "n"}:
        return False
    raise ValueError(f"Cannot convert {value!r} to boolean")


def _bool_or_false(value: Any) -> bool:
    return _bool(value) if not _is_nullish(value) else False


def _is_nullish(value: Any) -> bool:
    if value is None:
        return True
    text = str(value).strip().lower()
    return text in {"", "nan", "none", "null"}


def _required_text(value: Any, field: str) -> str:
    text = _text(value)
    if text is None:
        raise ValueError(f"Jet field {field!r} is required.")
    return text.strip()


def _required_integer(value: Any, field: str) -> int:
    if _is_nullish(value):
        raise ValueError(f"Jet field {field!r} is required.")
    number = Decimal(str(value))
    if not number.is_finite() or number != number.to_integral_value():
        raise ValueError(f"Jet field {field!r} must be an integral number.")
    result = int(number)
    if not -(2**31) <= result <= 2**31 - 1:
        raise ValueError(f"Jet field {field!r} exceeds the PostgreSQL INTEGER range.")
    return result


def _optional_integer(value: Any, field: str) -> int | None:
    if _is_nullish(value):
        return None
    return _required_integer(value, field)


def _decimal_text(value: Any) -> str | None:
    number = _decimal(value)
    if number is None:
        return None
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _required_decimal_text(value: Any, field: str) -> str:
    text = _decimal_text(value)
    if text is None:
        raise ValueError(f"Jet field {field!r} is required.")
    return text


def _required_native_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"Jet field {field!r} must be native JSON true or false.")
    return value

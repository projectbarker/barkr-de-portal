from __future__ import annotations

import json
import re
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .jewelry_loader import LOOKUPS as JEWELRY_LOOKUPS, lookup_is_empty as jewelry_lookup_is_empty
from .watch_loader import LOOKUPS as WATCH_LOOKUPS, BOOLEAN_FIELDS as WATCH_BOOLEAN_FIELDS, lookup_is_empty as watch_lookup_is_empty
from .artwork_normalization import normalize_artwork_record, unit_is_missing_without_dimensions
from .car_loader import normalize_car_record, LOOKUPS as CAR_LOOKUPS, BOOLEAN_FIELDS as CAR_BOOLEAN_FIELDS
from .gpu_contract import COUNT_ROWS as GPU_COUNT_FIELDS, evaluate_gpu_contract, parse_count as parse_gpu_count
from .missing_text_policy import matches_required_text_fallback, conversion_evidence, POLICY_MESSAGE


PROJECT_ROOT = Path(__file__).resolve().parents[1]
GUIDE_DIR = PROJECT_ROOT / "config" / "sot_feature_rules"


@dataclass(frozen=True)
class VerificationSummary:
    records_found: int
    missing_records: int
    rows: list[dict[str, Any]]
    queries: list[dict[str, Any]]


@dataclass(frozen=True)
class RecordFetch:
    record: dict[str, Any] | None
    query: str


ARTWORK_JOIN_PATHS = {
    "AssetType": ("sale_event", "asset_type"),
    "Source": ("sale_event", "source"),
    "Currency": ("asset_price", "currency"),
    "Location": ("sale_event", "location"),
    "SaleEvent": ("sale_event", None),
    "AssetListing": ("asset_listing", None),
    "AssetProcessing": ("asset_processing", None),
    "AssetPrice": ("asset_price", None),
    "ArtworkFeatures": ("artwork_features", None),
    "Artist": ("artwork_features", "artist"),
    "ArtworkMaterial": ("artwork_features", "artwork_material"),
    "ArtworkMedium": ("artwork_material", "artwork_medium"),
    "ArtworkUnit": ("artwork_features", "artwork_unit"),
    "Authorship": ("artwork_features", "authorship"),
}


JEWELRY_JOIN_PATHS = {
    "AssetType": ("sale_event", "asset_type"),
    "AuctionHouse": ("auction_sale", "auction_house"),
    "Currency": ("auction_sale", "currency"),
    "Location": ("auction_sale", "location"),
    "AuctionSale": ("auction_sale", None),
    "AuctionLot": ("auction_lot", None),
    "LotProcessing": ("lot_processing", None),
    "JewelryFeatures": ("jewelry_features", None),
    "JewelryBrand": ("jewelry_features", "jewelry_brand"),
    "JewelryModel": ("jewelry_features", "jewelry_model"),
    "JewelryPrimary": ("jewelry_features", "jewelry_primary"),
    "JewelryGemstone": ("jewelry_features", "jewelry_gemstone"),
    "JewelryDiamond": ("jewelry_features", "jewelry_diamond"),
    "JewelryPearl": ("jewelry_features", "jewelry_pearl"),
    "JewelryEnamel": ("jewelry_features", "jewelry_enamel"),
    "JewelryCountry": ("jewelry_features", "jewelry_country"),
    "JewelryCollection": ("jewelry_features", "jewelry_collection"),
}


CARD_JOIN_PATHS = {
    "AssetType": ("sale_event", "asset_type"),
    "Source": ("sale_event", "source"),
    "Currency": ("asset_price", "currency"),
    "Location": ("sale_event", "location"),
    "SaleEvent": ("sale_event", None),
    "AssetListing": ("asset_listing", None),
    "AssetProcessing": ("asset_processing", None),
    "AssetPrice": ("asset_price", None),
    "CardFeatures": ("card_features", None),
    "CardPlayer": ("card_features", "card_player"),
    "Sport": ("card_features", "sport"),
    "LeagueTeam": ("card_features", "league_team"),
    "CardEvent": ("card_features", "card_event"),
    "CardManufacturer": ("card_features", "card_manufacturer"),
    "CardAutograph": ("card_features", "card_autograph"),
    "CardGrading": ("card_features", "card_grading"),
}

WATCH_JOIN_PATHS = {
    "AssetType": ("sale_event", "asset_type"),
    "Source": ("sale_event", "source"),
    "Currency": ("asset_price", "currency"),
    "Location": ("sale_event", "location"),
    "SaleEvent": ("sale_event", None),
    "AssetListing": ("asset_listing", None),
    "AssetProcessing": ("asset_processing", None),
    "AssetPrice": ("asset_price", None),
    "WatchFeatures": ("watch_features", None),
    "WatchBrandModel": ("watch_features", "watch_brand_model"),
    "WatchCaseMaterial": ("watch_features", "watch_case_material"),
    "WatchBandMaterial": ("watch_features", "watch_band_material"),
    "WatchDialColor": ("watch_features", "watch_dial_color"),
    "WatchGoldType": ("watch_features", "watch_gold_type"),
}

# Table and column names below were confirmed from Cloud SQL information_schema.
# These aliases adapt legacy guide exports to the live generalized Barkr schema.
CLOUD_COMMON_TABLE_RENAMES = {
    "AuctionHouse": "Source",
    "AuctionSale": "SaleEvent",
    "AuctionLot": "AssetListing",
    "LotProcessing": "AssetProcessing",
}
CLOUD_COMMON_COLUMN_RENAMES = {
    ("AuctionHouse", "auction_house"): "source_name",
    ("AuctionSale", "json_sale_id"): "sale_id",
    ("AuctionSale", "auction_title"): "sale_title",
    ("AuctionSale", "auction_url"): "sale_url",
    ("AuctionLot", "lot_number"): "asset_number",
    ("AuctionLot", "lot_url"): "asset_url",
}


FEATURE_TABLES = {
    "artwork": "ArtworkFeatures",
    "jewelry": "JewelryFeatures",
    "card": "CardFeatures",
    "watch": "WatchFeatures",
    "jet": "JetFeatures",
    "memorabilia": "MemorabiliaFeatures",
    "car": "CarFeatures",
    "gpu": "GPUFeatures",
}

FEATURE_PRIMARY_KEYS = {
    "ArtworkFeatures": "artwork_id",
    "JewelryFeatures": "jewelry_id",
    "CardFeatures": "card_id",
    "WatchFeatures": "watch_id",
    "JetFeatures": "jet_id",
    "MemorabiliaFeatures": "memorabilia_id",
    "CarFeatures": "car_id",
    "GPUFeatures": "gpu_id",
}

COMMON_LOOKUP_RELATIONSHIPS = {
    "AssetType": ("SaleEvent", "asset_type_id", "asset_type_id", ("asset_type",)),
    "Source": ("SaleEvent", "source_name_id", "source_name_id", ("source_name",)),
    "DataSource": ("AssetProcessing", "data_source_id", "data_source_id", ("data_source",)),
    "Currency": ("AssetPrice", "currency_id", "currency_id", ("currency_code",)),
    "PricingType": ("AssetPrice", "pricing_type_id", "pricing_type_id", ("pricing_type",)),
    "Location": ("SaleEvent", "location_id", "location_id", ("location",)),
}

ASSET_LOOKUP_RELATIONSHIPS = {
    "artwork": {
        "Artist": ("ArtworkFeatures", "artist_id", "artist_id", ("artist_name", "artist_birth", "artist_death")),
        "ArtworkMaterial": ("ArtworkFeatures", "material_id", "material_id", ("material", "medium_id")),
        "ArtworkUnit": ("ArtworkFeatures", "unit_id", "unit_id", ("unit",)),
        "Authorship": ("ArtworkFeatures", "authorship_id", "authorship_id", ("authorship",)),
    },
    "jewelry": {
        "JewelryBrand": ("JewelryFeatures", "brand_identifier_id", "brand_identifier_id", ("brand_identifier",)),
        "JewelryModel": ("JewelryFeatures", "model_identifier_id", "model_identifier_id", ("model_identifier",)),
        "JewelryCollection": ("JewelryFeatures", "collection_identifier_id", "collection_identifier_id", ("collection_identifier",)),
        "JewelryPrimary": ("JewelryFeatures", "primary_id", "primary_id", ("primary_metal_type", "primary_purity", "primary_color")),
        "JewelryGemstone": ("JewelryFeatures", "gemstone_id", "gemstone_id", ("gemstone_type", "gemstone_carat", "gemstone_shape", "gemstone_color", "gemstone_clarity")),
        "JewelryDiamond": ("JewelryFeatures", "diamond_id", "diamond_id", ("diamond_type", "diamond_carat", "diamond_color", "diamond_fancy_color", "diamond_clarity", "diamond_cut_type", "diamond_cut_grade", "diamond_brand", "diamond_certification", "diamond_certificate", "diamond_potential", "diamond_source", "diamond_mounting", "diamond_polish", "diamond_symmetry", "diamond_fluorescence")),
        "JewelryPearl": ("JewelryFeatures", "pearl_id", "pearl_id", ("pearl_type", "pearl_diameter", "pearl_color", "pearl_luster")),
        "JewelryEnamel": ("JewelryFeatures", "enamel_id", "enamel_id", ("enamel_primary_color", "enamel_secondary_color")),
        "JewelryCountry": ("JewelryFeatures", "country_id", "country_id", ("country_of_origin",)),
    },
    "card": {
        "CardPlayer": ("CardFeaturesPlayer", "player_id", "player_id", ("player",)),
        "Sport": ("CardFeatures", "sport_id", "sport_id", ("sport",)),
        "CardLeagueTeam": ("CardFeaturesLeagueTeam", "league_team_id", "league_team_id", ("team", "league")),
        "CardEvent": ("CardFeatures", "event_id", "event_id", ("event",)),
        "CardManufacturer": ("CardFeatures", "manufacturer_id", "manufacturer_id", ("manufacturer", "country")),
        "CardAutograph": ("CardFeatures", "autograph_id", "autograph_id", ("autograph_grade", "autograph_type")),
        "CardGrading": ("CardFeatures", "grading_id", "grading_id", ("company", "score", "description")),
    },
    "watch": {
        "WatchBrandModel": ("WatchFeatures", "brand_model_id", "brand_model_id", ("brand", "model")),
        "WatchCaseMaterial": ("WatchFeatures", "case_material_id", "case_material_id", ("case_material",)),
        "WatchBandMaterial": ("WatchFeatures", "band_material_id", "band_material_id", ("band_material",)),
        "WatchDialColor": ("WatchFeatures", "dial_color_id", "dial_color_id", ("dial_color",)),
        "WatchGoldType": ("WatchFeatures", "gold_type_id", "gold_type_id", ("gold_type",)),
    },
    "car": {
        "CarManufacturer": ("CarFeatures", "manufacturer_id", "manufacturer_id", ("manufacturer", "model")),
        "CarCoachBuilder": ("CarFeatures", "coach_builder_id", "coach_builder_id", ("coach_builder",)),
        "CarEngine": ("CarFeatures", "engine_type_id", "engine_type_id", ("engine_type",)),
        "CarTransmission": ("CarFeatures", "transmission_type_id", "transmission_type_id", ("transmission_type",)),
        "CarBody": ("CarFeatures", "car_body_id", "car_body_id", ("body_style", "plate_type")),
        "CarColor": ("CarFeatures", "color_id", "color_id", ("color_exterior", "color_interior")),
        "CarCondition": ("CarFeatures", "condition_id", "condition_id", ("condition_exterior", "condition_interior", "condition_mechanical")),
        "CarWheel": ("CarFeatures", "wheel_tire_id", "wheel_tire_id", ("wheel_type", "wheel_material")),
        "CarTire": ("CarFeatures", "car_tire_id", "car_tire_id", ("tire_brand", "tire_type")),
    },
    "gpu": {
        "GPUName": ("GPUFeatures", "gpu_name_id", "gpu_name_id", ("brand", "rack_name", "server_name")),
        "GPUManufacturer": ("GPUFeatures", "gpu_manufacturer_id", "gpu_manufacturer_id", ("gpu_manufacturer",)),
        "GPUModel": ("GPUFeatures", "gpu_model_id", "gpu_model_id", ("gpu_model",)),
        "GPUSystem": ("GPUFeatures", "system_type_id", "system_type_id", ("system_type",)),
    },
    "jet": {
        "JetMakeModel": ("JetFeatures", "make_model_id", "make_model_id", ("make", "model", "sub_model")),
        "JetType": ("JetFeatures", "type_id", "type_id", ("type",)),
        "JetEngine": ("JetFeatures", "engine_id", "engine_id", ("engine_model_and_manufacturer", "engine_maintenance_and_programs")),
        "JetCountry": ("JetFeatures", "country_of_registration_id", "country_of_registration_id", ("country_of_registration",)),
        "VREFRating": ("JetFeatures", "vref_demand_rating_id", "vref_demand_rating_id", ("vref_demand_rating",)),
        "JetUsage": ("JetFeatures", "usage_id", "usage_id", ("usage",)),
    },
    "memorabilia": {
        "MemorabiliaType": ("MemorabiliaFeatures", "memorabilia_type_id", "memorabilia_type_id", ("memorabilia_type",)),
        "MemorabiliaPersonality": ("MemorabiliaFeatures", "personality_id", "personality_id", ("personality",)),
        "MemorabiliaAuthentication": ("MemorabiliaFeatures", "authentication_id", "authentication_id", ("authentication",)),
        "MemorabiliaCondition": ("MemorabiliaFeatures", "condition_id", "condition_id", ("condition",)),
        "MemorabiliaMaterials": ("MemorabiliaFeatures", "materials_id", "materials_id", ("materials",)),
        "MemorabiliaManufacturer": ("MemorabiliaFeatures", "manufacturer_id", "manufacturer_id", ("manufacturer",)),
        "MemorabiliaSponsorLogo": ("MemorabiliaFeatures", "sponsor_logos_id", "sponsor_logos_id", ("sponsor_logos",)),
        "MemorabiliaSport": ("MemorabiliaSportFeatures", "sport_id", "sport_id", ("sport",)),
        "MemorabiliaLeagueTeam": ("MemorabiliaSportFeatures", "league_team_id", "league_team_id", ("league", "team")),
        "MemorabiliaPlayer": ("MemorabiliaSportFeatures", "player_id", "player_id", ("player",)),
        "MemorabiliaDriver": ("MemorabiliaAutomotiveFeature", "driver_id", "driver_id", ("driver",)),
        "MemorabiliaSeriesRace": ("MemorabiliaAutomotiveFeature", "series_race_id", "series_race_id", ("series", "race_event")),
        "MemorabiliaVehicleModel": ("MemorabiliaAutomotiveFeature", "vehicle_model_id", "vehicle_model_id", ("vehicle_model",)),
        "MemorabiliaAutomobiliaType": ("MemorabiliaAutomotiveFeature", "auto_memorabilia_type_id", "auto_memorabilia_type_id", ("auto_memorabilia_type",)),
        "MemorabiliaFranchise": ("MemorabiliaPopCultureFeatures", "franchise_id", "franchise_id", ("franchise",)),
        "MemorabiliaCharacter": ("MemorabiliaPopCultureFeatures", "character_id", "character_id", ("character",)),
        "MemorabiliaActorCreator": ("MemorabiliaPopCultureFeatures", "actor_or_creator_id", "actor_or_creator_id", ("actor_or_creator",)),
        "MemorabiliaMediaType": ("MemorabiliaPopCultureFeatures", "media_type_id", "media_type_id", ("media_type",)),
        "MemorabiliaPublisherStudio": ("MemorabiliaPopCultureFeatures", "publisher_or_studio_id", "publisher_or_studio_id", ("publisher_or_studio",)),
        "MemorabiliaGenre": ("MemorabiliaPopCultureFeatures", "genre_id", "genre_id", ("genre",)),
    },
}

MEMORABILIA_INTERMEDIATE_IDENTIFIERS = {
    "MemorabiliaSportFeatures": ("sports_feature_id", "sports_feature_id"),
    "MemorabiliaAutomotiveFeature": ("automotive_features_id", "automotive_features_id"),
    "MemorabiliaPopCultureFeatures": ("pop_culture_features_id", "pop_culture_features_id"),
}

FAILURE_STATUSES = {
    "FAIL",
    "MISSING_DB_RECORD",
    "MISSING_RECORD",
    "DUPLICATE",
    "ORPHAN_FOREIGN_KEY",
    "QUERY_ERROR",
    "TYPE_ERROR",
    "DB_ERROR",
    "NOT_MAPPED",
    "NOT_VERIFIABLE",
    "SKIPPED_DEPENDENCY_FAILURE",
}


NORMALIZED_PRICE_FIELDS = (
    ("asset_price[].pricing_type", "PricingType", "pricing_type", False),
    ("asset_price[].currency", "Currency", "currency_code", False),
    ("asset_price[].effective_date", "AssetPrice", "effective_date", True),
    ("asset_price[].amount", "AssetPrice", "amount", True),
    ("asset_price[].amount_usd", "AssetPrice", "amount_usd", True),
)
LEGACY_PRICE_FIELDS = {
    "ah_low_estimate", "ah_high_estimate", "ah_bp_price", "ah_low_estimate_usd", "ah_high_estimate_usd",
    "ah_bp_price_usd", "ah_price", "ah_price_usd", "rack_price", "server_price", "gpu_price", "total_price",
}


def _database_price_mappings(mappings):
    """Database discovery checks normalized price rows, without guessing legacy price aliases."""
    originals = {mapping.get("json_key"): mapping for mapping in mappings}
    result = [mapping for mapping in mappings if mapping.get("db_table") not in {"AssetPrice", "PricingType", "Currency"}
              and mapping.get("json_key") not in LEGACY_PRICE_FIELDS]
    for key, table, column, nullable in NORMALIZED_PRICE_FIELDS:
        mapping = dict(originals.get(key, {}))
        mapping.update(json_key=key, db_table=table, db_column=column, db_column_normalized=column,
                       db_nullable=nullable, mapping_origin="GENERALIZED_PRICE_SCHEMA",
                       db_data_type="numeric" if column in {"amount", "amount_usd"} else "timestamp" if column == "effective_date" else "text")
        result.append(mapping)
    return result


def discover_cloud_records(conn, asset_types: tuple[str, ...], *, include_source: bool = False) -> list[dict[str, Any]]:
    """Discover JSON IDs, optionally including auction houses for balanced sampling."""
    selected = tuple(dict.fromkeys(str(value).strip().lower() for value in asset_types if str(value).strip()))
    if not selected:
        selected = ("artwork", "card", "watch", "jewelry", "jet", "memorabilia", "car", "gpu")
    table_names = _resolve_table_names(conn)
    canonical = {"artwork": "Artwork", "card": "Card", "watch": "Watch", "jewelry": "Jewelry", "jet": "Jet", "memorabilia": "Memorabilia", "car": "Car", "gpu": "GPU"}
    rows = []
    if any(value in selected for value in ("artwork", "watch", "jewelry", "card", "memorabilia", "jet", "car", "gpu")):
        modern_selected = [value for value in selected if value in {"artwork", "watch", "jewelry", "card", "memorabilia", "jet", "car", "gpu"}]
        required = ("AssetProcessing", "AssetListing", "SaleEvent", "AssetType")
        if include_source:
            required += ("Source",)
        missing = [table for table in required if table not in table_names]
        if missing:
            raise ValueError(f"Generalized asset Cloud SQL discovery requires table(s): {', '.join(missing)}")
        source_column = ', source."source_name"' if include_source else ''
        source_join = (f'LEFT JOIN {_qid(table_names["Source"])} AS source ON sale."source_name_id" = source."source_name_id" '
                       if include_source else '')
        query = (f'SELECT lp."json_id", at."asset_type"{source_column} FROM {_qid(table_names["AssetProcessing"])} AS lp '
                 f'JOIN {_qid(table_names["AssetListing"])} AS listing ON lp."asset_listing_id" = listing."asset_listing_id" '
                 f'JOIN {_qid(table_names["SaleEvent"])} AS sale ON listing."sale_event_id" = sale."sale_event_id" '
                 f'JOIN {_qid(table_names["AssetType"])} AS at ON sale."asset_type_id" = at."asset_type_id" '
                 f'{source_join}'
                 'WHERE LOWER(at."asset_type") = ANY(%s) ORDER BY lp."json_id";')
        result, error = _run_select(conn, query, (modern_selected,))
        if error:
            raise RuntimeError(f"Unable to discover generalized Cloud SQL QA records: {error}")
        rows.extend(result)
    legacy = [value for value in selected if value not in {"artwork", "watch", "jewelry", "card", "memorabilia", "jet", "car", "gpu"}]
    if legacy:
        required = ("LotProcessing", "AuctionLot", "AuctionSale", "AssetType")
        missing = [table for table in required if table not in table_names]
        if missing:
            raise ValueError(f"Cloud SQL discovery requires table(s): {', '.join(missing)}")
        query = (f'SELECT lp."json_id", at."asset_type" FROM {_qid(table_names["LotProcessing"])} AS lp '
                 f'JOIN {_qid(table_names["AuctionLot"])} AS lot ON lp."auction_lot_id" = lot."auction_lot_id" '
                 f'JOIN {_qid(table_names["AuctionSale"])} AS sale ON lot."auction_sale_id" = sale."auction_sale_id" '
                 f'JOIN {_qid(table_names["AssetType"])} AS at ON sale."asset_type_id" = at."asset_type_id" '
                 'WHERE LOWER(at."asset_type") = ANY(%s) ORDER BY lp."json_id";')
        result, error = _run_select(conn, query, (legacy,))
        if error:
            raise RuntimeError(f"Unable to discover Cloud SQL QA records: {error}")
        rows.extend(result)
    records = {}
    for row in rows:
        normalized = str(row.get("asset_type") or "").strip().lower()
        json_id = row.get("json_id")
        if normalized in canonical and json_id is not None:
            record = {"ID": str(json_id), "asset_type": canonical[normalized]}
            if include_source:
                record["source_name"] = row.get("source_name")
            records.setdefault((str(json_id), normalized), record)
    return list(records.values())

def verify_batches(conn, batches) -> VerificationSummary:
    table_names = _resolve_table_names(conn)
    column_map = _column_map(conn)
    generalized_required = {"AssetProcessing", "AssetListing", "SaleEvent"}
    if generalized_required.issubset(table_names):
        return _verify_batches_focused(conn, batches, table_names, column_map)

    legacy_required = {"LotProcessing", "AuctionLot", "AuctionSale"}
    if legacy_required.issubset(table_names) or not table_names:
        # Keep the legacy adapter for old schemas and test hooks with no schema.
        return _verify_batches_legacy(conn, batches, table_names, column_map)

    missing_generalized = sorted(generalized_required - set(table_names))
    raise RuntimeError(
        "Cloud SQL schema is incomplete for query-based verification; "
        f"missing generalized tables: {', '.join(missing_generalized)}."
    )

def _verify_batches_legacy(conn, batches, table_names=None, column_map=None) -> VerificationSummary:
    if table_names is None:
        table_names = _resolve_table_names(conn)
    if column_map is None:
        column_map = _column_map(conn)
    rows = []
    queries: dict[tuple[str, str, str], dict[str, Any]] = {}
    records_found = 0
    missing_records = 0

    for batch in batches:
        for record in batch.records:
            asset_type = str(record.get("asset_type", "")).strip().lower()
            if asset_type not in {"artwork", "jewelry", "card", "watch", "jet"}:
                rows.extend(_not_mapped_rows(record, f"{record.get('asset_type')} readback verification is not currently implemented."))
                continue

            mappings = _load_asset_mappings(asset_type)
            if asset_type == "artwork":
                fetched = _fetch_artwork_record(conn, table_names, column_map, record.get("ID"))
                unmapped_reason = "Mapped column is not available through the Artwork readback join."
            elif asset_type == "jewelry":
                fetched = _fetch_jewelry_record(conn, table_names, column_map, record.get("ID"))
                unmapped_reason = "Mapped column is not available through the Jewelry readback join."
            elif asset_type == "card":
                fetched = _fetch_card_record(conn, table_names, column_map, record.get("ID"))
                unmapped_reason = "Mapped column is not available through the Card readback join."
            elif asset_type == "watch":
                fetched = _fetch_watch_record(conn, table_names, column_map, record.get("ID"))
                unmapped_reason = "Mapped column is not available through the Watch readback join."
            else:
                rows.extend(_not_mapped_rows(record, "Jet legacy readback is unavailable; use the query-based verifier with an inspectable schema."))
                continue

            if isinstance(fetched, RecordFetch):
                actual = fetched.record
                _record_query(queries, batch.path.name, asset_type, fetched.query, record.get("ID"))
            else:
                # Retain compatibility with custom verifier hooks returning a row directly.
                actual = fetched
            if actual is None:
                missing_records += 1
                rows.extend(_missing_record_rows(record, mappings))
                continue

            records_found += 1
            for mapping in mappings:
                json_key = mapping.get("json_key")
                table = mapping.get("db_table")
                column = mapping.get("db_column_normalized") or mapping.get("db_column")
                if not json_key or json_key not in record:
                    continue
                if not table or not column:
                    rows.append(_result_row(record, json_key, table, column, record.get(json_key), None, "NOT_MAPPED", "Mapping lacks a database destination."))
                    continue
                alias = _actual_alias(table, column)
                if alias not in actual:
                    if asset_type == "jewelry" and _has_jsonb_source(actual, json_key):
                        expected = _coerce_expected_for_record(record, mapping)
                        actual_value = _jsonb_source_value(actual, json_key)
                        status = "PASS" if _values_equal(expected, actual_value, mapping) else "FAIL"
                        reason = None if status == "PASS" else "Jewelry JSONB source value does not match QA JSON."
                        rows.append(_result_row(record, json_key, table, column, expected, actual_value, status, reason))
                        continue
                    if asset_type == "card" and _has_jsonb_source(actual, json_key, "CardFeatures"):
                        expected = _coerce_expected_for_record(record, mapping)
                        actual_value = _jsonb_source_value(actual, json_key, "CardFeatures")
                        status = "PASS" if _values_equal(expected, actual_value, mapping) else "FAIL"
                        reason = None if status == "PASS" else "Card JSONB source value does not match QA JSON."
                        rows.append(_result_row(record, json_key, table, column, expected, actual_value, status, reason))
                        continue
                    rows.append(_result_row(record, json_key, table, column, record.get(json_key), None, "NOT_MAPPED", unmapped_reason))
                    continue
                expected = _coerce_expected_for_record(record, mapping)
                actual_value = actual.get(alias)
                status = "PASS" if _values_equal(expected, actual_value, mapping) else "FAIL"
                reason = None if status == "PASS" else "Database value does not match QA JSON."
                if _is_required_fallback(expected, actual_value, table, column, record):
                    status = "PASS"
                    reason = "Source value is null; Cloud SQL requires this FK, so loader stored the configured fallback."
                rows.append(_result_row(record, json_key, table, column, expected, actual_value, status, reason))

    return VerificationSummary(
        records_found=records_found,
        missing_records=missing_records,
        rows=rows,
        queries=list(queries.values()),
    )


def _verify_batches_focused(conn, batches, table_names: dict[str, str], column_map: dict[str, set[str]]) -> VerificationSummary:
    qa_run_id = str(uuid.uuid4())
    rows: list[dict[str, Any]] = []
    records_found = 0
    missing_records = 0
    direct_row_cache: dict[tuple, Any] = {}
    foreign_key_row_cache: dict[tuple, Any] = {}
    asset_price_row_cache: dict[str, Any] = {}
    normalized_price_row_cache: dict[str, Any] = {}
    lookup_duplicate_row_cache: dict[tuple, Any] = {}

    for batch in batches:
        batch_row_start = len(rows)
        source_available = getattr(batch, "source_available", True)
        for record_index, record in enumerate(batch.records, start=1):
            asset_type = str(record.get("asset_type", "")).strip().lower()
            source_file = batch.path.name
            if asset_type not in FEATURE_TABLES:
                rows.extend(
                    _focused_not_mapped_rows(
                        qa_run_id,
                        source_file,
                        record_index,
                        record,
                        f"{record.get('asset_type')} query-based verification is not currently implemented.",
                    )
                )
                continue

            mappings = _load_asset_mappings(asset_type)
            if not source_available and {"AssetPrice", "PricingType", "Currency"}.issubset(table_names):
                mappings = _database_price_mappings(mappings)
            context, existence_rows = _resolve_record_context(
                conn,
                qa_run_id,
                source_file,
                record_index,
                record,
                asset_type,
                table_names,
            )
            rows.extend(existence_rows)
            context["_direct_row_cache"] = direct_row_cache
            context["_foreign_key_row_cache"] = foreign_key_row_cache
            context["_asset_price_row_cache"] = asset_price_row_cache
            context["_normalized_price_row_cache"] = normalized_price_row_cache
            context["_lookup_duplicate_row_cache"] = lookup_duplicate_row_cache
            if context.get("lot_processing") and context.get("auction_lot") and context.get("auction_sale"):
                records_found += 1
            else:
                missing_records += 1

            field_rows: list[dict[str, Any]] = []
            for mapping in mappings:
                json_key = mapping.get("json_key")
                if not json_key or (source_available and json_key not in record
                                    and not (str(json_key).startswith("asset_price[].") and record.get("asset_price") is not None)
                                    and not (asset_type == "jewelry" and mapping.get("db_table") in JEWELRY_LOOKUPS)
                                    and not (asset_type == "artwork" and mapping.get("db_table") == "ArtworkUnit")
                                    and not (asset_type == "watch" and (mapping.get("db_table") in WATCH_LOOKUPS
                                             or (mapping.get("db_table") == "WatchFeatures" and json_key in WATCH_BOOLEAN_FIELDS)))
                                    and not (asset_type == "car" and (mapping.get("db_table") in CAR_LOOKUPS or _mapping_is_required(mapping)))):
                    continue
                field_rows.append(
                    _verify_focused_field(
                        conn,
                        qa_run_id,
                        source_file,
                        record_index,
                        record,
                        asset_type,
                        mapping,
                        context,
                        table_names,
                        column_map,
                        source_available,
                    )
                )
            rows.extend(field_rows)
            if asset_type == "gpu" and source_available:
                rows.extend(_verify_gpu_workbook_checks(conn, qa_run_id, source_file, record_index,
                                                       record, field_rows, context, table_names))
            rows.extend(
                _verify_asset_price_values(
                    conn, qa_run_id, source_file, record_index, record, context, table_names
                )
            )
            rows.extend(
                _verify_lookup_duplicates(
                    conn,
                    qa_run_id,
                    source_file,
                    record_index,
                    record,
                    asset_type,
                    field_rows,
                    context,
                    table_names,
                    column_map,
                )
            )

        _attach_batch_source_evidence(rows[batch_row_start:], batch)

    return VerificationSummary(
        records_found=records_found,
        missing_records=missing_records,
        rows=rows,
        queries=_query_catalog(rows),
    )


def _attach_batch_source_evidence(rows, batch) -> None:
    """Source availability belongs to the input batch, not the check category.

    Existence, price, and duplicate checks may have no mapping-specific evidence.
    They still reference the supplied JSON record on local/check-JSON runs.
    Database discovery batches explicitly retain unavailable-source labels.
    """
    available = bool(getattr(batch, "source_available", True))
    source_mode = (getattr(batch, "source_name", None) or "LOCAL_INPUT") if available else "GOOGLE_CLOUD_SQL"
    for row in rows:
        evidence = dict(row.get("source_evidence") or {})
        evidence.update(source_mode=source_mode, original_json_available=available, source_record_found=available)
        indices = getattr(batch, "source_record_indices", ())
        record_index = row.get("record_index")
        if available and indices and isinstance(record_index, int) and 1 <= record_index <= len(indices):
            evidence["original_record_index"] = indices[record_index - 1]
        row["source_evidence"] = evidence



def _verify_asset_price_values(
    conn,
    qa_run_id: str,
    source_file: str,
    record_index: int,
    record: dict[str, Any],
    context: dict[str, dict[str, Any] | None],
    table_names: dict[str, str],
) -> list[dict[str, Any]]:
    expected_prices = record.get("asset_price")
    if expected_prices is None:
        return []
    if not isinstance(expected_prices, list):
        expected_prices = [expected_prices]
    listing = context.get("auction_lot") or {}
    listing_id = listing.get("asset_listing_id")
    if listing_id is None or not {"AssetPrice", "PricingType", "Currency"}.issubset(table_names):
        return []

    asset_price_table = _qid(table_names["AssetPrice"])
    pricing_table = _qid(table_names["PricingType"])
    currency_table = _qid(table_names["Currency"])
    sql = (
        f'SELECT pt."pricing_type", cur."currency_code", ap."effective_date", ap."amount", ap."amount_usd" '
        f'FROM {asset_price_table} AS ap '
        f'JOIN {pricing_table} AS pt ON ap."pricing_type_id" = pt."pricing_type_id" '
        f'JOIN {currency_table} AS cur ON ap."currency_id" = cur."currency_id" '
        'WHERE ap."asset_listing_id" = %s ORDER BY pt."pricing_type", cur."currency_code";'
    )
    price_cache = context.setdefault("_asset_price_row_cache", {})
    price_cache_key = str(listing_id)
    query_executed = price_cache_key not in price_cache
    if query_executed:
        actual_rows, error = _run_select(conn, sql, (listing_id,))
        price_cache[price_cache_key] = (actual_rows, error)
    else:
        actual_rows, error = price_cache[price_cache_key]
    if error:
        return [_detailed_result(
            qa_run_id, source_file, record_index, record, "ASSET-PRICE-QUERY", "FIELD_VALUE", "asset_price",
            "AssetPrice", "amount", expected_prices, None, "QUERY_ERROR", f"Asset price query failed: {error}",
            "asset_price_by_listing", sql, {"asset_listing_id": listing_id}, "ASSET_PRICE_READBACK",
            _record_identifier(record, context),
        )]

    def price_key(value: dict[str, Any]) -> tuple[str, str]:
        kind = "".join(char for char in str(value.get("pricing_type") or "").lower() if char.isalnum())
        currency = str(value.get("currency") or value.get("currency_code") or "").strip().upper()
        return kind, currency

    indexed: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in actual_rows:
        key = ("".join(char for char in str(row.get("pricing_type") or "").lower() if char.isalnum()), str(row.get("currency_code") or "").strip().upper())
        indexed.setdefault(key, []).append(row)

    results = []
    for index, expected in enumerate(expected_prices, start=1):
        if not isinstance(expected, dict):
            results.append(_detailed_result(
                qa_run_id, source_file, record_index, record, f"ASSET-PRICE-{index}", "FIELD_VALUE",
                f"asset_price[{index}]", "AssetPrice", "amount", expected, None, "TYPE_ERROR",
                "Each asset_price entry must be a JSON object.", "asset_price_by_listing", sql,
                {"asset_listing_id": listing_id}, "ASSET_PRICE_READBACK", _record_identifier(record, context),
                query_executed=False,
            ))
            continue
        key = price_key(expected)
        matches = indexed.get(key, [])
        expected_value = {
            "pricing_type": expected.get("pricing_type"),
            "currency": key[1],
            "effective_date": _date_only(expected.get("effective_date")),
            "amount": _coerce_expected(expected.get("amount"), {"data_type": "numeric"}),
            "amount_usd": _coerce_expected(expected.get("amount_usd"), {"data_type": "numeric"}),
        }
        if len(matches) == 0:
            status, actual_value, message = "MISSING_RECORD", None, f"No AssetPrice row matched pricing_type/currency={key!r}."
        elif len(matches) > 1:
            status, actual_value, message = "DUPLICATE", matches, f"Multiple AssetPrice rows matched pricing_type/currency={key!r}."
        else:
            row = matches[0]
            actual_value = {
                "pricing_type": row.get("pricing_type"),
                "currency": str(row.get("currency_code") or "").strip().upper(),
                "effective_date": _date_only(row.get("effective_date")),
                "amount": _coerce_expected(row.get("amount"), {"data_type": "numeric"}),
                "amount_usd": _coerce_expected(row.get("amount_usd"), {"data_type": "numeric"}),
            }
            comparable_expected = {**expected_value, "pricing_type": str(expected_value["pricing_type"] or "").strip().lower()}
            comparable_actual = {**actual_value, "pricing_type": str(actual_value["pricing_type"] or "").strip().lower()}
            status = "PASS" if comparable_expected == comparable_actual else "FAIL"
            message = "Asset price values match Cloud SQL." if status == "PASS" else "Asset price values do not match Cloud SQL."
        results.append(_detailed_result(
            qa_run_id, source_file, record_index, record,
            "ASSET-PRICE-" + _check_token(f"{key[0]}-{key[1]}"), "FIELD_VALUE",
            f"asset_price.{expected.get('pricing_type')}", "AssetPrice", "amount", expected_value, actual_value,
            status, message, "asset_price_by_listing", sql, {"asset_listing_id": listing_id},
            "ASSET_PRICE_COMPOSITE_VALUE_MATCH", _record_identifier(record, context),
            query_executed=query_executed,
        ))
    return results

def _resolve_record_context(
    conn,
    qa_run_id: str,
    source_file: str,
    record_index: int,
    record: dict[str, Any],
    asset_type: str,
    table_names: dict[str, str],
) -> tuple[dict[str, dict[str, Any] | None], list[dict[str, Any]]]:
    context: dict[str, dict[str, Any] | None] = {
        "lot_processing": None,
        "auction_lot": None,
        "auction_sale": None,
        "feature": None,
    }
    rows: list[dict[str, Any]] = []
    json_id = record.get("ID")

    if asset_type in {"artwork", "watch", "jewelry", "card", "memorabilia", "jet", "car", "gpu"}:
        lp_sql = (
            f'SELECT "lot_process_id", "asset_listing_id", "json_id" FROM {_qid(table_names["AssetProcessing"])} WHERE "json_id" = %s;'
        )
        lp_rows, error = _run_select(conn, lp_sql, (str(json_id),))
        lp_result, lp_record = _existence_result(qa_run_id, source_file, record_index, record, "EXISTS-ASSET-PROCESSING", "AssetProcessing", "json_id", json_id, lp_sql, {"json_id": json_id}, lp_rows, error, {"json_id": json_id})
        rows.append(lp_result)
        context["lot_processing"] = lp_record
        if lp_record is None:
            return context, rows
        listing_id = lp_record.get("asset_listing_id")
        listing_sql = f'SELECT "asset_listing_id", "sale_event_id" FROM {_qid(table_names["AssetListing"])} WHERE "asset_listing_id" = %s;'
        listing_rows, error = _run_select(conn, listing_sql, (listing_id,))
        listing_result, listing_record = _existence_result(qa_run_id, source_file, record_index, record, "EXISTS-ASSET-LISTING", "AssetListing", "asset_listing_id", listing_id, listing_sql, {"asset_listing_id": listing_id}, listing_rows, error, {"json_id": json_id, "asset_listing_id": listing_id})
        rows.append(listing_result)
        context["auction_lot"] = listing_record
        if listing_record is None:
            return context, rows
        sale_id = listing_record.get("sale_event_id")
        sale_sql = f'SELECT "sale_event_id" FROM {_qid(table_names["SaleEvent"])} WHERE "sale_event_id" = %s;'
        sale_rows, error = _run_select(conn, sale_sql, (sale_id,))
        sale_result, sale_record = _existence_result(qa_run_id, source_file, record_index, record, "EXISTS-SALE-EVENT", "SaleEvent", "sale_event_id", sale_id, sale_sql, {"sale_event_id": sale_id}, sale_rows, error, {"json_id": json_id, "asset_listing_id": listing_id, "sale_event_id": sale_id})
        rows.append(sale_result)
        context["auction_sale"] = sale_record
        feature_table = FEATURE_TABLES[asset_type]
        feature_pk = FEATURE_PRIMARY_KEYS[feature_table]
        if asset_type == "card":
            feature_extra = ', "autograph_id"'
        elif asset_type == "jet":
            feature_extra = ', "make_model_id", "type_id", "engine_id", "country_of_registration_id", "vref_demand_rating_id", "usage_id"'
        elif asset_type == "memorabilia":
            feature_extra = ', "memorabilia_type_id", "sports_feature_id", "automotive_features_id", "pop_culture_features_id"'
        else:
            feature_extra = ""
        feature_sql = f'SELECT {_qid(feature_pk)}, "asset_listing_id"{feature_extra} FROM {_qid(table_names[feature_table])} WHERE "asset_listing_id" = %s;'
        feature_rows, error = _run_select(conn, feature_sql, (listing_id,))
        feature_result, feature_record = _existence_result(qa_run_id, source_file, record_index, record, f"EXISTS-{_check_token(feature_table)}", feature_table, "asset_listing_id", listing_id, feature_sql, {"asset_listing_id": listing_id}, feature_rows, error, {"json_id": json_id, "asset_listing_id": listing_id})
        rows.append(feature_result)
        context["feature"] = feature_record
        if asset_type == "memorabilia" and feature_record is not None:
            required_fks = ("memorabilia_type_id", "sports_feature_id", "automotive_features_id", "pop_culture_features_id")
            for required_fk in required_fks:
                actual_fk = feature_record.get(required_fk)
                status = "PASS" if actual_fk is not None else "FAIL"
                message = "Required foreign key is populated." if actual_fk is not None else "Required Memorabilia FK is NULL; category-specific N/A values conflict with the workbook requirement and must be resolved."
                rows.append(_detailed_result(qa_run_id, source_file, record_index, record, "MEMORABILIA-REQUIRED-" + _check_token(required_fk), "FOREIGN_KEY_RESOLUTION", required_fk, "MemorabiliaFeatures", required_fk, "non-null foreign key", actual_fk, status, message, "feature_listing_lookup", feature_sql, {"asset_listing_id": listing_id}, "DATABASE_REQUIREDNESS", {"json_id": json_id, "asset_listing_id": listing_id}))
        if asset_type == "card" and feature_record is not None:
            autograph_fk = feature_record.get("autograph_id")
            status = "PASS" if autograph_fk is not None else "FAIL"
            message = "Required CardAutograph foreign key is populated." if autograph_fk is not None else "CardFeatures.autograph_id is required; source metadata must be resolved without a placeholder."
            rows.append(_detailed_result(qa_run_id, source_file, record_index, record, "CARD-AUTOGRAPH-FK-REQUIRED", "FOREIGN_KEY_RESOLUTION", "autograph_id", "CardFeatures", "autograph_id", "non-null CardAutograph foreign key", autograph_fk, status, message, "feature_listing_lookup", feature_sql, {"asset_listing_id": listing_id}, "DATABASE_REQUIREDNESS", {"json_id": json_id, "asset_listing_id": listing_id}, source_table="CardFeatures", source_column="autograph_id", referenced_table="CardAutograph", referenced_column="autograph_id"))
        return context, rows

    lp_sql = (
        f'SELECT "lot_process_id", "auction_lot_id", "json_id" '
        f'FROM {_qid(table_names["LotProcessing"])} WHERE "json_id" = %s;'
    )
    lp_rows, error = _run_select(conn, lp_sql, (str(json_id),))
    lp_result, lp_record = _existence_result(
        qa_run_id,
        source_file,
        record_index,
        record,
        "EXISTS-LOT-PROCESSING",
        "LotProcessing",
        "json_id",
        json_id,
        lp_sql,
        {"json_id": json_id},
        lp_rows,
        error,
        {"json_id": json_id},
    )
    rows.append(lp_result)
    context["lot_processing"] = lp_record
    if lp_record is None:
        return context, rows

    auction_lot_id = lp_record.get("auction_lot_id")
    lot_sql = (
        f'SELECT "auction_lot_id", "auction_sale_id" '
        f'FROM {_qid(table_names["AuctionLot"])} WHERE "auction_lot_id" = %s;'
    )
    lot_rows, error = _run_select(conn, lot_sql, (auction_lot_id,))
    lot_result, lot_record = _existence_result(
        qa_run_id,
        source_file,
        record_index,
        record,
        "EXISTS-AUCTION-LOT",
        "AuctionLot",
        "auction_lot_id",
        auction_lot_id,
        lot_sql,
        {"auction_lot_id": auction_lot_id},
        lot_rows,
        error,
        {"json_id": json_id, "auction_lot_id": auction_lot_id},
    )
    rows.append(lot_result)
    context["auction_lot"] = lot_record
    if lot_record is None:
        return context, rows

    auction_sale_id = lot_record.get("auction_sale_id")
    sale_sql = (
        f'SELECT "auction_sale_id" FROM {_qid(table_names["AuctionSale"])} '
        f'WHERE "auction_sale_id" = %s;'
    )
    sale_rows, error = _run_select(conn, sale_sql, (auction_sale_id,))
    sale_result, sale_record = _existence_result(
        qa_run_id,
        source_file,
        record_index,
        record,
        "EXISTS-AUCTION-SALE",
        "AuctionSale",
        "auction_sale_id",
        auction_sale_id,
        sale_sql,
        {"auction_sale_id": auction_sale_id},
        sale_rows,
        error,
        {"json_id": json_id, "auction_lot_id": auction_lot_id, "auction_sale_id": auction_sale_id},
    )
    rows.append(sale_result)
    context["auction_sale"] = sale_record

    feature_table = FEATURE_TABLES[asset_type]
    if feature_table in table_names:
        primary_key = FEATURE_PRIMARY_KEYS[feature_table]
        extra_columns = ""
        if asset_type == "memorabilia":
            extra_columns = ', "sports_feature_id", "automotive_features_id", "pop_culture_features_id"'
        feature_sql = (
            f'SELECT {_qid(primary_key)}, "auction_lot_id"{extra_columns} FROM {_qid(table_names[feature_table])} '
            f'WHERE "auction_lot_id" = %s;'
        )
        feature_rows, error = _run_select(conn, feature_sql, (auction_lot_id,))
        feature_result, feature_record = _existence_result(
            qa_run_id,
            source_file,
            record_index,
            record,
            f"EXISTS-{_check_token(feature_table)}",
            feature_table,
            "auction_lot_id",
            auction_lot_id,
            feature_sql,
            {"auction_lot_id": auction_lot_id},
            feature_rows,
            error,
            {"json_id": json_id, "auction_lot_id": auction_lot_id},
        )
        rows.append(feature_result)
        context["feature"] = feature_record

    return context, rows


def _existence_result(
    qa_run_id: str,
    source_file: str,
    record_index: int,
    record: dict[str, Any],
    check_id: str,
    table: str,
    column: str,
    identifier: Any,
    sql_template: str,
    query_parameters: dict[str, Any],
    query_rows: list[dict[str, Any]],
    error: str | None,
    record_identifier: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    count = len(query_rows)
    if error:
        status = "QUERY_ERROR"
        message = f"Could not query {table}: {error}"
        selected = None
    elif count == 0:
        status = "MISSING_RECORD"
        message = f"No {table} row matched {column}={identifier!r}."
        selected = None
    elif count > 1:
        status = "DUPLICATE"
        message = f"Expected one {table} row but found {count}."
        selected = None
    else:
        status = "PASS"
        message = f"Exactly one {table} row was found."
        selected = query_rows[0]
    result = _detailed_result(
        qa_run_id=qa_run_id,
        source_file=source_file,
        record_index=record_index,
        record=record,
        check_id=check_id,
        check_category="RECORD_EXISTENCE",
        field=None,
        table=table,
        column=column,
        expected=1,
        actual=count if not error else None,
        status=status,
        message=message,
        sql_template_id=check_id.lower().replace("-", "_"),
        sql_template=sql_template,
        query_parameters=query_parameters,
        comparison_method="ROW_COUNT_EQUALS_ONE",
        record_identifier=record_identifier,
    )
    return result, selected


def _verify_focused_field(
    conn,
    qa_run_id: str,
    source_file: str,
    record_index: int,
    record: dict[str, Any],
    asset_type: str,
    mapping: dict[str, Any],
    context: dict[str, dict[str, Any] | None],
    table_names: dict[str, str],
    column_map: dict[str, set[str]],
    source_available: bool = True,
) -> dict[str, Any]:
    if (asset_type == 'card' and mapping.get('db_table') == 'CardLeagueTeam'
            and 'CardLeagueTeam' not in table_names and 'LeagueTeam' in table_names):
        mapping = {**mapping, 'db_table': 'LeagueTeam'}
    json_key = str(mapping.get("json_key"))
    table = mapping.get("db_table")
    column = mapping.get("db_column_normalized") or mapping.get("db_column")
    expected = _coerce_expected_for_record(record, mapping) if source_available else None
    check_id = f"FIELD-{_check_token(asset_type)}-{_check_token(json_key)}"
    record_identifier = _record_identifier(record, context)
    if asset_type == "gpu" and source_available and json_key in GPU_COUNT_FIELDS and json_key in record:
        try:
            count = parse_gpu_count(record[json_key])
            if count is not None and str(mapping.get("db_data_type")).lower() == "integer" and not -(2 ** 31) <= count < 2 ** 31:
                raise ValueError("Count exceeds PostgreSQL INTEGER range.")
        except ValueError as exc:
            return _detailed_result(qa_run_id, source_file, record_index, record, check_id, "FIELD_VALUE", json_key,
                                    table, column, record[json_key], None, "TYPE_ERROR", str(exc), None, None, {},
                                    "GPU_SOURCE_COUNT_VALIDATION", record_identifier, query_executed=False,
                                    source_evidence=_source_evidence(mapping, source_available))
    if asset_type == "car" and source_available and json_key in CAR_BOOLEAN_FIELDS and type(record.get(json_key)) is not bool:
        return _detailed_result(
            qa_run_id, source_file, record_index, record, check_id, "FIELD_VALUE", json_key, table, column,
            record.get(json_key), None, "TYPE_ERROR", f"{json_key} must be a JSON boolean (true/false).",
            None, None, {}, "SOURCE_TYPE_VALIDATION", record_identifier, query_executed=False,
        )

    if not table or not column or table not in table_names:
        return _detailed_result(
            qa_run_id, source_file, record_index, record, check_id, "FIELD_VALUE", json_key, table, column,
            expected, None, "NOT_MAPPED", "Mapping does not resolve to an available database table and column.",
            None, None, {}, "NOT_APPLICABLE", record_identifier, query_executed=False,
        )

    if ({"AssetPrice", "PricingType", "Currency"}.issubset(table_names)
            and (table, column) in {("AssetPrice", "effective_date"), ("AssetPrice", "amount"), ("AssetPrice", "amount_usd"),
                                     ("PricingType", "pricing_type"), ("Currency", "currency_code")}):
        return _verify_normalized_price_field(conn, qa_run_id, source_file, record_index, record,
                                               mapping, context, table_names, source_available, column_map)

    dependency = _dependency_for_table(asset_type, table)
    if dependency and context.get(dependency) is None:
        return _detailed_result(
            qa_run_id, source_file, record_index, record, check_id, "FIELD_VALUE", json_key, table, column,
            expected, None, "SKIPPED_DEPENDENCY_FAILURE", f"Skipped because the required {dependency.replace('_', ' ')} record was not resolved.",
            None, None, {}, "DEPENDENCY_REQUIRED", record_identifier, query_executed=False,
        )

    relation = _lookup_relationship(asset_type, table)
    if (asset_type == 'card' and relation and relation[0] in {'CardFeaturesPlayer', 'CardFeaturesLeagueTeam'}
            and relation[0] not in table_names and relation[1] in column_map.get(table_names.get('CardFeatures'), set())):
        relation = ('CardFeatures', *relation[1:])
    if relation:
        return _verify_foreign_key_field(
            conn, qa_run_id, source_file, record_index, record, mapping, context,
            table_names, column_map, relation, expected, check_id, record_identifier, source_available,
        )
    return _verify_direct_field(
        conn, qa_run_id, source_file, record_index, record, asset_type, mapping,
        context, table_names, column_map, expected, check_id, record_identifier,
        source_available,
    )


def _verify_normalized_price_field(conn, qa_run_id, source_file, record_index, record,
                                   mapping, context, table_names, source_available, column_map):
    """Read one-to-many price rows once and validate each row without SELECT DISTINCT over JSON."""
    field = str(mapping["json_key"])
    table = mapping["db_table"]
    column = mapping.get("db_column_normalized") or mapping["db_column"]
    check_id = f"FIELD-{_check_token(record['asset_type'])}-{_check_token(field)}"
    listing_id = (context.get("auction_lot") or {}).get("asset_listing_id")
    required_columns = {
        "AssetPrice": {"asset_price_id", "asset_listing_id", "pricing_type_id", "currency_id", "effective_date", "amount", "amount_usd"},
        "PricingType": {"pricing_type_id", "pricing_type"}, "Currency": {"currency_id", "currency_code"},
    }
    missing_columns = [f"{name}.{col}" for name, required in required_columns.items()
                       if table_names[name] in column_map for col in sorted(required - column_map[table_names[name]])]
    if missing_columns:
        return _detailed_result(qa_run_id, source_file, record_index, record, check_id, "FIELD_VALUE", field,
                                table, column, None, None, "NOT_MAPPED", "Normalized price schema is missing column(s): " + ", ".join(missing_columns),
                                None, None, {}, "SCHEMA_VALIDATION", _record_identifier(record, context), query_executed=False,
                                source_evidence=_source_evidence(mapping, source_available))
    sql = (
        'SELECT ap."asset_price_id", ap."asset_listing_id", ap."pricing_type_id", ap."currency_id", '
        'ap."effective_date", ap."amount", ap."amount_usd", '
        'pt."pricing_type_id" AS "matched_pricing_type_id", pt."pricing_type", '
        'cur."currency_id" AS "matched_currency_id", cur."currency_code" '
        f'FROM {_qid(table_names["AssetPrice"])} AS ap '
        f'LEFT JOIN {_qid(table_names["PricingType"])} AS pt ON pt."pricing_type_id" = ap."pricing_type_id" '
        f'LEFT JOIN {_qid(table_names["Currency"])} AS cur ON cur."currency_id" = ap."currency_id" '
        'WHERE ap."asset_listing_id" = %s ORDER BY ap."asset_price_id";'
    )
    cache = context.setdefault("_normalized_price_row_cache", {})
    cache_key = str(listing_id)
    executed = listing_id is not None and cache_key not in cache
    if listing_id is None:
        prices, error = [], None
    elif executed:
        prices, error = _run_select(conn, sql, (listing_id,))
        cache[cache_key] = prices, error
    else:
        prices, error = cache[cache_key]
    source_prices = record.get("asset_price")
    if isinstance(source_prices, dict):
        source_prices = [source_prices]
    source_key = "currency" if column == "currency_code" else column

    def price_key(value):
        kind = "".join(char for char in str(value.get("pricing_type") or "").casefold() if char.isalnum())
        return kind, str(value.get("currency") or value.get("currency_code") or "").strip().upper()

    expected_prices = {}
    source_shape_error = source_available and source_prices is not None and (
        not isinstance(source_prices, list) or any(not isinstance(item, dict) for item in source_prices))
    source_keys = Counter()
    if source_available and isinstance(source_prices, list) and not source_shape_error:
        for item in source_prices:
            source_keys[price_key(item)] += 1
            expected_prices[price_key(item)] = item
    counts = Counter((str(price.get("asset_listing_id")), price.get("pricing_type_id"), price.get("currency_id")) for price in prices)
    duplicate_keys = [key for key, count in counts.items() if count > 1]
    details = []
    for price in prices:
        value = price.get(column)
        expected = None
        status, message = "PASS", "Database price-row value retrieved."
        if duplicate_keys:
            status, message = "DUPLICATE", "Repeated price business key or ambiguous lookup join; inspect price row IDs and referenced IDs."
        elif table == "Currency" and (price.get("currency_id") is None or price.get("matched_currency_id") is None):
            status, message = "ORPHAN_FOREIGN_KEY", "AssetPrice.currency_id does not resolve to Currency."
        elif table == "PricingType" and (price.get("pricing_type_id") is None or price.get("matched_pricing_type_id") is None):
            status, message = "ORPHAN_FOREIGN_KEY", "AssetPrice.pricing_type_id does not resolve to PricingType."
        elif table in {"Currency", "PricingType"} and _is_nullish(value):
            status, message = "FAIL", f"Referenced {table}.{column} is empty."
        elif source_available and table == "Currency" and str(record.get("asset_type")).lower() == "gpu" and not re.fullmatch(r"[A-Z]{3}", str(value)):
            status, message = "FAIL", "GPUV2 row 26 requires a three-letter canonical currency code."
        elif _is_nullish(value) and (_mapping_is_required(mapping) or mapping.get("db_nullable") is False):
            status, message = "FAIL", f"Required price value {column} is NULL."
        elif value is not None and column in {"amount", "amount_usd"}:
            try:
                numeric = Decimal(str(value))
                if not numeric.is_finite() or ("non_negative" in (mapping.get("rules") or []) and numeric < 0):
                    status, message = "TYPE_ERROR", f"Invalid numeric price value for {column}."
            except (InvalidOperation, ValueError):
                status, message = "TYPE_ERROR", f"Invalid numeric price value for {column}."
        if status == "PASS" and source_available:
            if isinstance(source_prices, list) and not source_shape_error:
                matched = expected_prices.get(price_key(price))
                if matched is None or source_keys[price_key(price)] != 1:
                    status, message = "FAIL", "Price row does not match one unambiguous source pricing-type/currency key."
                else:
                    expected = matched.get(source_key, matched.get("currency_code") if column == "currency_code" else None)
            elif not field.startswith("asset_price[].") and field in record:
                expected = record[field]
            else:
                status, message = "NOT_VERIFIABLE", "Source price objects are unavailable for this field comparison."
            compared_expected = str(expected).strip().upper() if column == "currency_code" and expected is not None else expected
            compared_value = str(value).strip().upper() if column == "currency_code" and value is not None else value
            if status == "PASS" and not _values_equal(_coerce_expected(compared_expected, mapping), _coerce_expected(compared_value, mapping), mapping):
                status, message = "FAIL", "Price-row value does not match the source JSON."
        details.append({"asset_price_id": price.get("asset_price_id"), "pricing_type_id": price.get("pricing_type_id"),
                        "pricing_type": price.get("pricing_type"), "currency_id": price.get("currency_id"),
                        "currency_code": price.get("currency_code"), "actual_value": value, "expected_value": expected,
                        "status": status, "message": message})
    statuses = [item["status"] for item in details]
    if error:
        status, message = "QUERY_ERROR", f"Normalized price query failed: {error}"
    elif source_shape_error:
        status, message = "TYPE_ERROR", "asset_price must be an array of price objects."
    elif listing_id is None:
        status, message = "SKIPPED_DEPENDENCY_FAILURE", "AssetListing was not resolved; price rows cannot be queried."
    elif not prices:
        if source_available and source_prices == [] and not _mapping_is_required(mapping):
            status, message = "PASS", "Source has an empty price array and no database price rows exist."
        else:
            status, message = "NOT_VERIFIABLE", (
                f"No AssetPrice rows exist for this listing. AssetListing {listing_id} was resolved, "
                "but the AssetPrice lookup by asset_listing_id returned 0 rows. "
                "No price-row foreign key or value was retrieved; NULL report values do not represent a stored NULL. "
                "Review price applicability or missing price data; currency and price values were not inferred."
            )
    else:
        status = next((item for item in ("DUPLICATE", "ORPHAN_FOREIGN_KEY", "TYPE_ERROR", "FAIL", "NOT_VERIFIABLE") if item in statuses), "PASS")
        if source_available and isinstance(source_prices, list) and set(source_keys) != {price_key(price) for price in prices}:
            status = "FAIL"
        message = (f"Verified {column} across {len(prices)} price rows; multiple pricing types/currencies are allowed and business keys were checked. "
                   + ("Compared values with source price objects." if source_available else "Database integrity/requiredness only; source-value accuracy was not checked. Nullable price values may be NULL.")) if status == "PASS" else \
                  f"Price-row check requires attention: {next((item['message'] for item in details if item['status'] != 'PASS'), 'source and database price keys differ')}."

    def unique(values):
        items = list(dict.fromkeys(values))
        return items[0] if len(items) == 1 else items or None

    is_reference = table in {"Currency", "PricingType"}
    source_fk = "currency_id" if table == "Currency" else "pricing_type_id"
    target_pk = source_fk
    match_column = "matched_currency_id" if table == "Currency" else "matched_pricing_type_id"
    actual = unique([price.get(column) for price in prices]) if is_reference else [
        {"asset_price_id": item["asset_price_id"], "pricing_type": item["pricing_type"], "currency_code": item["currency_code"], "value": item["actual_value"]} for item in details]
    expected = [item["expected_value"] for item in details] if source_available else None
    result = _detailed_result(
        qa_run_id, source_file, record_index, record, check_id,
        "FOREIGN_KEY_RESOLUTION" if is_reference else "FIELD_VALUE", field, table, column, expected, actual, status, message,
        "normalized_price_rows_by_listing", sql if listing_id is not None else None, {"asset_listing_id": listing_id},
        "PRICE_ROWS_VS_SOURCE" if source_available else "DATABASE_PRICE_ROW_INTEGRITY", _record_identifier(record, context),
        query_executed=executed, source_evidence=_source_evidence(mapping, source_available), source_table="AssetPrice",
        source_column=source_fk if is_reference else column, referenced_table=table if is_reference else None,
        referenced_column=target_pk if is_reference else None, resolved_column=column if is_reference else None,
        foreign_key_value=unique([price.get(source_fk) for price in prices]) if is_reference else None,
        referenced_record_identifier=unique([price.get(match_column) for price in prices]) if is_reference else None,
    )
    result.update(price_row_results=details, price_business_key=["asset_listing_id", "pricing_type_id", "currency_id"],
                  verification_scope="SOURCE_PRICE_COMPARISON" if source_available else "DATABASE_PRICE_INTEGRITY_ONLY")
    lookup_result = ("PARENT_LISTING_UNRESOLVED" if listing_id is None else "QUERY_ERROR" if error
                     else "ROWS_FOUND" if prices else "NO_PRICE_ROWS")
    result["price_lookup"] = {
        "parent_table": "AssetListing", "parent_id_column": "asset_listing_id", "parent_id": listing_id,
        "parent_resolved": listing_id is not None, "child_table": "AssetPrice", "child_link_column": "asset_listing_id",
        "result": lookup_result, "row_count": None if error or listing_id is None else len(prices),
        "query_result_source": "NOT_RUN" if listing_id is None else "DATABASE_QUERY" if executed else "CACHED_QUERY_RESULT",
        "sql_template_id": "normalized_price_rows_by_listing" if listing_id is not None else None,
    }
    if is_reference:
        result["foreign_key_evaluation"] = ("EVALUATED" if lookup_result == "ROWS_FOUND" else "NOT_ATTEMPTED_" + lookup_result)
    result["mapping_status"] = "NOT_VERIFIABLE" if error or listing_id is None else "PASS"
    result["value_status"] = ("PASS" if status == "PASS" else "FAIL") if source_available else "NOT_VERIFIABLE"
    return result


def _verify_gpu_workbook_checks(conn, qa_run_id, source_file, record_index, record, field_rows, context, table_names):
    listing_id = (context.get("auction_lot") or {}).get("asset_listing_id")
    actual_table = table_names.get("GPUFeatures")
    if listing_id is None or actual_table is None or context.get("feature") is None:
        return []  # Existing parent-existence checks carry the failure.
    cache = context.setdefault("_direct_row_cache", {})
    cache_key = (actual_table, "asset_listing_id", str(listing_id))
    sql = f'SELECT * FROM {_qid(actual_table)} WHERE "asset_listing_id" = %s;'
    executed = cache_key not in cache
    if executed:
        cache[cache_key] = _run_select(conn, sql, (listing_id,))
    found, error = cache[cache_key]
    if error or len(found) != 1:
        return [_detailed_result(qa_run_id, source_file, record_index, record, "GPU-WORKBOOK-READBACK", "GPU_WORKBOOK_RULE",
                                 None, "GPUFeatures", "asset_listing_id", None, None, "QUERY_ERROR" if error else "NOT_VERIFIABLE",
                                 f"GPUV2 checks require one feature row: {error or len(found)}", "gpu_workbook_feature_readback",
                                 sql, {"asset_listing_id": listing_id}, "GPU_WORKBOOK_READBACK", _record_identifier(record, context),
                                 query_executed=executed)]
    values = dict(found[0])
    system_rows = [row for row in field_rows if row.get("field") == "system_type"]
    system_available = bool(system_rows and system_rows[0]["status"] == "PASS")
    if system_available:
        values["system_type"] = system_rows[0]["actual_value"]
        if system_rows[0].get("comparison_method") == "DOCUMENTED_REQUIRED_TEXT_FALLBACK":
            # The stored N/A stands for a missing source value: the workbook rule for a missing system_type applies.
            values["system_type"] = None
    for field in ("asset_type", "data_source"):
        verified = next((row for row in field_rows if row.get("field") == field and row["status"] == "PASS"), None)
        if verified:
            values[field] = verified["actual_value"]
    checks = []
    for check in evaluate_gpu_contract(values, system_type_available=system_available):
        result = _detailed_result(qa_run_id, source_file, record_index, record, check["check_id"], "GPU_WORKBOOK_RULE",
                                  check["field"], check["table"], check["field"], check["expected"], check["actual"],
                                  check["status"], check["message"], None, None, {"asset_listing_id": listing_id},
                                  "GPU_WORKBOOK_CONSISTENCY", _record_identifier(record, context), query_executed=False)
        result.update(workbook_rule={"workbook": "GPU.xlsx", "sheet": "GPUV2", "row": check["workbook_row"]},
                      evaluation_mode="DERIVED_FROM_DATABASE_READBACK", formula_inputs=check.get("formula_inputs"),
                      rule_expected_value=check["expected"], verification_scope="GPU_WORKBOOK_DATABASE_RULES", mapping_status="PASS")
        checks.append(result)
    return checks


def _verify_direct_field(
    conn,
    qa_run_id: str,
    source_file: str,
    record_index: int,
    record: dict[str, Any],
    asset_type: str,
    mapping: dict[str, Any],
    context: dict[str, dict[str, Any] | None],
    table_names: dict[str, str],
    column_map: dict[str, set[str]],
    expected: Any,
    check_id: str,
    record_identifier: dict[str, Any],
    source_available: bool = True,
) -> dict[str, Any]:
    json_key = str(mapping.get("json_key"))
    table = str(mapping.get("db_table"))
    column = str(mapping.get("db_column_normalized") or mapping.get("db_column"))
    actual_table = table_names[table]
    identifier_column, identifier_value = _table_identifier(asset_type, table, record, context)
    if identifier_column is None:
        return _detailed_result(
            qa_run_id, source_file, record_index, record, check_id, "FIELD_VALUE", json_key, table, column,
            expected, None, "SKIPPED_DEPENDENCY_FAILURE", "No stable record identifier was available for this field query.",
            None, None, {}, "DEPENDENCY_REQUIRED", record_identifier, query_executed=False,
        )

    columns = column_map.get(actual_table, set())
    params: tuple[Any, ...]
    query_parameters: dict[str, Any]
    query_executed = True
    if column in columns:
        sql_template = (
            f'SELECT * FROM {_qid(actual_table)} '
            f'WHERE {_qid(identifier_column)} = %s;'
        )
        params = (identifier_value,)
        query_parameters = {identifier_column: identifier_value}
        cache = context.setdefault("_direct_row_cache", {})
        cache_key = (actual_table, identifier_column, str(identifier_value))
        if cache_key in cache:
            query_rows, error = cache[cache_key]
            query_executed = False
        else:
            query_rows, error = _run_select(conn, sql_template, params)
            cache[cache_key] = (query_rows, error)
    else:
        feature_table = FEATURE_TABLES[asset_type]
        feature_actual = table_names.get(feature_table)
        if table != feature_table or not feature_actual or "data" not in column_map.get(feature_actual, set()):
            return _detailed_result(
                qa_run_id, source_file, record_index, record, check_id, "FIELD_VALUE", json_key, table, column,
                expected, None, "NOT_MAPPED", "Mapped column is absent and no JSONB source column is available.",
                None, None, {}, "NOT_APPLICABLE", record_identifier, query_executed=False,
            )
        sql_template = (
            f'SELECT "data" ->> %s AS "actual_value" FROM {_qid(feature_actual)} '
            f'WHERE {_qid(identifier_column)} = %s;'
        )
        params = (json_key, identifier_value)
        query_parameters = {"json_key": json_key, identifier_column: identifier_value}

    used_text_fallback = False
    used_description_trim = False
    if column not in columns:
        query_rows, error = _run_select(conn, sql_template, params)
    if error:
        status, actual, message = "QUERY_ERROR", None, f"Field query failed: {error}"
    elif len(query_rows) == 0:
        status, actual, message = "MISSING_RECORD", None, f"No {table} row matched the stable identifier."
    elif len(query_rows) > 1:
        status, actual, message = "DUPLICATE", None, f"Expected one {table} row but found {len(query_rows)}."
    else:
        actual = query_rows[0].get(column) if column in columns else query_rows[0].get("actual_value")
        if not source_available:
            status = "FAIL" if _mapping_is_required(mapping) and _is_nullish(actual) else "PASS"
            message = (
                f"Required database value {table}.{column} is NULL."
                if status == "FAIL"
                else "Database value was checked directly; original JSON evidence was not available."
            )
        else:
            status = "PASS" if _values_equal(expected, actual, mapping) else "FAIL"
            message = "Database value matches the source JSON." if status == "PASS" else "Database value does not match the source JSON."
            if column in columns and matches_required_text_fallback(record, mapping, actual):
                status, message, used_text_fallback = 'PASS', POLICY_MESSAGE, True
            elif column in columns and status == 'FAIL' and _matches_description_trim(record, mapping, actual):
                status, used_description_trim = 'PASS', True
                message = 'Database text matches the source after the documented loader trim of leading/trailing whitespace.'

    comparison_method = _comparison_method(mapping) if source_available else "DATABASE_VALUE_AND_REQUIREDNESS"
    evidence = _source_evidence(mapping, source_available)
    if used_text_fallback:
        comparison_method = 'DOCUMENTED_REQUIRED_TEXT_FALLBACK'
        evidence.update(conversion_evidence())
    elif used_description_trim:
        comparison_method = 'DOCUMENTED_TEXT_TRIM'
        evidence.update(source_value_missing=False, loading_policy='CARD_MEMORABILIA_DESCRIPTION_TRIM',
                        storage_transformation='TRIM_LEADING_TRAILING_WHITESPACE', normalized_expected_value=actual)
    return _detailed_result(
        qa_run_id, source_file, record_index, record, check_id, "FIELD_VALUE", json_key, table, column,
        expected, actual, status, message, f"field_{_check_token(table).lower()}_{_check_token(column).lower()}",
        sql_template, query_parameters, comparison_method, record_identifier,
        query_executed=query_executed,
        source_evidence=evidence,
    )


def _verify_foreign_key_field(
    conn,
    qa_run_id: str,
    source_file: str,
    record_index: int,
    record: dict[str, Any],
    mapping: dict[str, Any],
    context: dict[str, dict[str, Any] | None],
    table_names: dict[str, str],
    column_map: dict[str, set[str]],
    relation: tuple[str, str, str, tuple[str, ...]],
    expected: Any,
    check_id: str,
    record_identifier: dict[str, Any],
    source_available: bool = True,
) -> dict[str, Any]:
    json_key = str(mapping.get("json_key"))
    referenced_table = str(mapping.get("db_table"))
    resolved_column = str(mapping.get("db_column_normalized") or mapping.get("db_column"))
    source_table, source_fk, referenced_pk, _business_columns = relation
    if source_table in {"CardFeaturesPlayer", "CardFeaturesLeagueTeam"}:
        return _verify_card_links(conn, qa_run_id, source_file, record_index, record, mapping,
                                  context, table_names, relation, check_id, record_identifier, source_available)
    source_actual = table_names.get(source_table)
    referenced_actual = table_names.get(referenced_table)
    identifier_column, identifier_value = _table_identifier(
        str(record.get("asset_type", "")).strip().lower(), source_table, record, context
    )
    if not source_actual or not referenced_actual or identifier_column is None:
        return _detailed_result(
            qa_run_id, source_file, record_index, record, check_id, "FOREIGN_KEY_RESOLUTION", json_key,
            referenced_table, resolved_column, expected, None, "SKIPPED_DEPENDENCY_FAILURE",
            "Foreign-key source record was not available.", None, None, {},
            "FOREIGN_KEY_RESOLUTION_AND_VALUE_MATCH", record_identifier, query_executed=False,
            source_table=source_table, source_column=source_fk, referenced_table=referenced_table,
            referenced_column=referenced_pk, resolved_column=resolved_column,
        )

    if referenced_table == "ArtworkMedium":
        material_actual = table_names.get("ArtworkMaterial")
        if not material_actual:
            return _detailed_result(
                qa_run_id, source_file, record_index, record, check_id, "FOREIGN_KEY_RESOLUTION", json_key,
                referenced_table, resolved_column, expected, None, "NOT_MAPPED", "ArtworkMaterial bridge table is unavailable.",
                None, None, {}, "FOREIGN_KEY_RESOLUTION_AND_VALUE_MATCH", record_identifier, query_executed=False,
            )
        sql_template = (
            f'SELECT bridge."medium_id" AS "foreign_key_value", ref.{_qid(referenced_pk)} AS "referenced_record_id", '
            f'ref.{_qid(resolved_column)} AS "resolved_value" FROM {_qid(source_actual)} AS src '
            f'LEFT JOIN {_qid(material_actual)} AS bridge ON src."material_id" = bridge."material_id" '
            f'LEFT JOIN {_qid(referenced_actual)} AS ref ON bridge."medium_id" = ref.{_qid(referenced_pk)} '
            f'WHERE src.{_qid(identifier_column)} = %s;'
        )
        source_table_for_result = "ArtworkMaterial"
        source_column_for_result = "medium_id"
    else:
        distinct = "DISTINCT " if source_table == "AssetPrice" else ""
        unit_dimensions = (', src."depth" AS "artwork_depth", src."width" AS "artwork_width", src."height" AS "artwork_height"'
                           if source_table == "ArtworkFeatures" and referenced_table == "ArtworkUnit" else "")
        sql_template = (
            f'SELECT {distinct}src.{_qid(source_fk)} AS "foreign_key_value", ref.{_qid(referenced_pk)} AS "referenced_record_id", '
            f'to_jsonb(ref) AS "referenced_row"{unit_dimensions} FROM {_qid(source_actual)} AS src '
            f'LEFT JOIN {_qid(referenced_actual)} AS ref ON src.{_qid(source_fk)} = ref.{_qid(referenced_pk)} '
            f'WHERE src.{_qid(identifier_column)} = %s;'
        )
        source_table_for_result = source_table
        source_column_for_result = source_fk

    query_parameters = {identifier_column: identifier_value}
    query_executed = True
    if source_table_for_result != "ArtworkMaterial":
        fk_cache = context.setdefault("_foreign_key_row_cache", {})
        cache_key = (source_table, source_fk, referenced_table, identifier_column, str(identifier_value))
        if cache_key in fk_cache:
            query_rows, error = fk_cache[cache_key]
            query_executed = False
        else:
            query_rows, error = _run_select(conn, sql_template, (identifier_value,))
            fk_cache[cache_key] = (query_rows, error)
    else:
        query_rows, error = _run_select(conn, sql_template, (identifier_value,))
    foreign_key_value = None
    referenced_record_id = None
    actual = None
    used_text_fallback = False
    if error:
        status, message = "QUERY_ERROR", f"Foreign-key query failed: {error}"
    elif len(query_rows) == 0:
        status, message = "MISSING_RECORD", f"No {source_table} row matched the stable identifier."
    elif len(query_rows) > 1:
        status, message = "DUPLICATE", f"Expected one {source_table} row but found {len(query_rows)}."
    else:
        result = query_rows[0]
        foreign_key_value = result.get("foreign_key_value")
        referenced_record_id = result.get("referenced_record_id")
        referenced_row = result.get("referenced_row") or {}
        actual = result.get("resolved_value") if source_table_for_result == "ArtworkMaterial" else referenced_row.get(resolved_column)
        optional_asset_lookup = ((source_table == "JewelryFeatures" and referenced_table in JEWELRY_LOOKUPS)
                                 or (source_table == "WatchFeatures" and referenced_table in WATCH_LOOKUPS)
                                 or (source_table == "ArtworkFeatures" and referenced_table == "ArtworkUnit"))
        asset_label = source_table.removesuffix("Features")
        empty_lookup = None
        if optional_asset_lookup and source_available:
            if source_table == "ArtworkFeatures":
                empty_lookup = unit_is_missing_without_dimensions(record)
            elif source_table == "WatchFeatures":
                empty_lookup = watch_lookup_is_empty(record, referenced_table)
            else:
                empty_lookup = jewelry_lookup_is_empty(record, referenced_table)
        if optional_asset_lookup and foreign_key_value is None:
            if (source_table == "ArtworkFeatures" and any(result.get("artwork_" + field) is not None for field in ("depth", "width", "height"))):
                status, message = "FAIL", "Artwork has stored dimensions but its unit reference is NULL."
            elif not source_available:
                status, message = "PASS", f"Optional {asset_label} reference is NULL; original JSON evidence was not available."
            elif empty_lookup:
                status, message = "PASS", "Source lookup attributes are missing; NULL reference preserved without a placeholder. NULL does not establish that the attribute is absent."
            else:
                status, message = "FAIL", f"{asset_label} source lookup attributes are populated but their database reference is NULL."
        elif foreign_key_value is None and (_mapping_is_required(mapping) or (source_table == "CarFeatures" and referenced_table in CAR_LOOKUPS)):
            status, message = "FAIL", f"Required foreign key {source_table_for_result}.{source_column_for_result} is NULL."
        elif foreign_key_value is not None and referenced_record_id is None:
            status, message = "ORPHAN_FOREIGN_KEY", f"{source_table_for_result}.{source_column_for_result} does not resolve to {referenced_table}."
        elif source_table == "CarFeatures" and referenced_table in CAR_LOOKUPS and all(
                _is_nullish(referenced_row.get(field)) for field in CAR_LOOKUPS[referenced_table][1]):
            status, message = "FAIL", "Required Car lookup contains no source attributes; all-null placeholder rows are not allowed."
        elif (optional_asset_lookup and empty_lookup and referenced_record_id is not None
              and matches_required_text_fallback(record, mapping, actual)):
            # The portal loaders store "N/A" for missing required text; the engine CLI keeps NULL (branch above).
            status, message, used_text_fallback = 'PASS', POLICY_MESSAGE, True
        elif optional_asset_lookup and empty_lookup:
            status, message = "FAIL", f"Source lookup attributes are missing; the {asset_label} reference should be NULL instead of pointing to a lookup row."
        elif not source_available:
            status = "PASS"
            message = (
                f"{source_table_for_result}.{source_column_for_result}={foreign_key_value!r} resolves to "
                f"{referenced_table}.{referenced_pk}={referenced_record_id!r} "
                f"with {resolved_column}={actual!r}. PASS validates database relationship integrity only; "
                "original JSON evidence was not available."
            )
        else:
            status = "PASS" if _values_equal(expected, actual, mapping) else "FAIL"
            message = "Foreign key resolves to the expected business value." if status == "PASS" else "Resolved foreign-key value does not match the source JSON."
            if (not optional_asset_lookup
                    and _is_required_fallback(expected, actual, referenced_table, resolved_column, record)):
                status = "PASS"
                message = "Source value is null; the required foreign key resolves to the configured required-text fallback."
            if foreign_key_value is not None and referenced_record_id is not None and matches_required_text_fallback(record, mapping, actual):
                status, message, used_text_fallback = 'PASS', POLICY_MESSAGE, True

    evidence = _source_evidence(mapping, source_available)
    comparison_method = 'FOREIGN_KEY_INTEGRITY_WITHOUT_SOURCE' if not source_available else 'FOREIGN_KEY_RESOLUTION_AND_VALUE_MATCH'
    if used_text_fallback:
        comparison_method = 'DOCUMENTED_REQUIRED_TEXT_FALLBACK'
        evidence.update(conversion_evidence())
    return _detailed_result(
        qa_run_id, source_file, record_index, record, check_id, "FOREIGN_KEY_RESOLUTION", json_key,
        referenced_table, resolved_column, expected, actual, status, message,
        f"fk_{_check_token(source_table_for_result).lower()}_{_check_token(source_column_for_result).lower()}_{_check_token(resolved_column).lower()}",
        sql_template, query_parameters,
        comparison_method,
        record_identifier,
        source_evidence=evidence, source_table=source_table_for_result,
        source_column=source_column_for_result, referenced_table=referenced_table,
        referenced_column=referenced_pk, resolved_column=resolved_column,
        foreign_key_value=foreign_key_value, referenced_record_identifier=referenced_record_id,
        query_executed=query_executed,
    )


def _verify_card_links(conn, qa_run_id, source_file, record_index, record, mapping,
                       context, table_names, relation, check_id, record_identifier, source_available):
    """Resolve every ordered link, retaining orphan and cardinality evidence."""
    source, fk, pk, business_columns = relation
    referenced = mapping["db_table"]
    column = mapping.get("db_column_normalized") or mapping["db_column"]
    key = str(mapping["json_key"])
    order = "player_order" if source == "CardFeaturesPlayer" else "team_order"
    card_id = (context.get("feature") or {}).get("card_id")
    if source not in table_names or card_id is None:
        return _detailed_result(
            qa_run_id, source_file, record_index, record, check_id, "FOREIGN_KEY_RESOLUTION", key,
            referenced, column, None, None, "SKIPPED_DEPENDENCY_FAILURE",
            "Card feature or v2 link table is unavailable; apply the Card/Memorabilia migration.",
            None, None, {}, "ORDERED_CARD_LINKS", record_identifier, query_executed=False,
        )
    same_key = ' AND '.join(f'dup.{_qid(field)} IS NOT DISTINCT FROM ref.{_qid(field)}' for field in business_columns)
    duplicate_count = f'(SELECT count(*) FROM {_qid(table_names[referenced])} dup WHERE {same_key})'
    sql = (f'SELECT src.{_qid(fk)} AS "foreign_key_value", src.{_qid(order)} AS "link_order", '
           f'ref.{_qid(pk)} AS "referenced_record_id", to_jsonb(ref) AS "referenced_row", '
           f'{duplicate_count} AS "business_key_count" '
           f'FROM {_qid(table_names[source])} AS src LEFT JOIN {_qid(table_names[referenced])} AS ref '
           f'ON src.{_qid(fk)}=ref.{_qid(pk)} WHERE src."card_id"=%s ORDER BY src.{_qid(order)};')
    cache = context.setdefault("_card_link_row_cache", {})
    cache_key = (source, str(card_id))
    executed = cache_key not in cache
    if executed:
        cache[cache_key] = _run_select(conn, sql, (card_id,))
    query_rows, error = cache[cache_key]
    actual = [(row.get("referenced_row") or {}).get(column) for row in query_rows]
    expected = None
    if source_available:
        raw = record.get(key)
        values = raw if isinstance(raw, list) else [raw]
        expected = list(dict.fromkeys(str(value).strip() for value in values
                                     if value is not None and str(value).strip())) or ["N/A"]
        if key == "league":
            expected = expected * len(query_rows)
    if error:
        status, message = "QUERY_ERROR", f"Card link query failed: {error}"
    elif not query_rows:
        status, message = "MISSING_RECORD", f"No {source} rows matched this card."
    elif any(row.get("referenced_record_id") is None for row in query_rows):
        status, message = "ORPHAN_FOREIGN_KEY", f"A {source} reference does not resolve to {referenced}."
    elif [row.get("link_order") for row in query_rows] != list(range(1, len(query_rows) + 1)):
        status, message = "FAIL", "Card link order must be consecutive, starting at 1."
    elif len({row.get("foreign_key_value") for row in query_rows}) != len(query_rows):
        status, message = "DUPLICATE", "A lookup row is linked to this card more than once."
    elif any(row.get('business_key_count', 1) > 1 for row in query_rows):
        status, message = "DUPLICATE", f"{referenced} contains multiple rows for a linked business key."
    elif not source_available:
        status, message = "PASS", "Every ordered Card reference resolves; original JSON evidence was not available."
    else:
        status = "PASS" if expected == actual else "FAIL"
        message = "All ordered Card values match the source JSON." if status == "PASS" else "Ordered Card values or their count differ from the source JSON."
    evidence = _source_evidence(mapping, source_available)
    comparison_method = 'ORDERED_CARD_LINKS'
    if status == 'PASS' and source_available and matches_required_text_fallback(record, mapping, actual):
        message = POLICY_MESSAGE
        comparison_method = 'DOCUMENTED_REQUIRED_TEXT_FALLBACK'
        evidence.update(conversion_evidence(actual))
        expected = record.get(key)  # Keep original null/blank input visible in reports.
    return _detailed_result(
        qa_run_id, source_file, record_index, record, check_id, "FOREIGN_KEY_RESOLUTION", key,
        referenced, column, expected, actual, status, message, f"card_links_{key}", sql,
        {"card_id": card_id}, comparison_method, record_identifier,
        source_evidence=evidence, source_table=source, source_column=fk,
        referenced_table=referenced, referenced_column=pk, resolved_column=column,
        foreign_key_value=[row.get("foreign_key_value") for row in query_rows],
        referenced_record_identifier=[row.get("referenced_record_id") for row in query_rows],
        query_executed=executed,
    )


def _verify_lookup_duplicates(
    conn,
    qa_run_id: str,
    source_file: str,
    record_index: int,
    record: dict[str, Any],
    asset_type: str,
    field_rows: list[dict[str, Any]],
    context: dict[str, dict[str, Any] | None],
    table_names: dict[str, str],
    column_map: dict[str, set[str]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    by_table_column = {
        (row.get("referenced_table"), row.get("resolved_column")): row.get("resolved_value")
        for row in field_rows
        if row.get("check_category") == "FOREIGN_KEY_RESOLUTION" and row.get("status") == "PASS"
        and not isinstance(row.get("resolved_value"), (list, dict))
    }
    # Material uniqueness includes its validated medium FK, not just its text.
    # The medium readback already traverses ArtworkFeatures -> ArtworkMaterial
    # -> ArtworkMedium, so use that resolved ID rather than guessing from JSON.
    for row in field_rows:
        if (row.get("check_category") == "FOREIGN_KEY_RESOLUTION"
                and row.get("status") == "PASS"
                and row.get("source_table") == "ArtworkMaterial"
                and row.get("source_column") == "medium_id"
                and row.get("referenced_table") == "ArtworkMedium"
                and row.get("foreign_key_value") is not None):
            by_table_column[("ArtworkMaterial", "medium_id")] = row["foreign_key_value"]
    relationships = {**COMMON_LOOKUP_RELATIONSHIPS, **ASSET_LOOKUP_RELATIONSHIPS.get(asset_type, {})}
    if asset_type == 'card' and 'LeagueTeam' in table_names and 'CardLeagueTeam' not in table_names:
        relationships['LeagueTeam'] = ('CardFeatures', 'league_team_id', 'league_team_id', ('team', 'league'))
    for table, (_source_table, _source_fk, _referenced_pk, business_columns) in relationships.items():
        actual_table = table_names.get(table)
        if not actual_table or not all(column in column_map.get(actual_table, set()) for column in business_columns):
            continue
        values = tuple(by_table_column.get((table, column)) for column in business_columns)
        if table == "ArtworkMaterial" and ("ArtworkMaterial", "medium_id") not in by_table_column:
            continue  # Failed/missing medium resolution is reported by its FK check.
        if all(value is None for value in values):
            continue
        predicates = " AND ".join(f'{_qid(column)} IS NOT DISTINCT FROM %s' for column in business_columns)
        select_columns = ", ".join(_qid(column) for column in business_columns)
        group_columns = select_columns
        sql_template = (
            f'SELECT {select_columns}, COUNT(*) AS "duplicate_count" FROM {_qid(actual_table)} '
            f'WHERE {predicates} GROUP BY {group_columns};'
        )
        query_parameters = {column: value for column, value in zip(business_columns, values)}
        duplicate_cache = context.setdefault("_lookup_duplicate_row_cache", {})
        cache_key = (actual_table, tuple(business_columns), tuple(str(value) for value in values))
        query_executed = cache_key not in duplicate_cache
        if query_executed:
            duplicate_cache[cache_key] = _run_select(conn, sql_template, values)
        query_rows, error = duplicate_cache[cache_key]
        duplicate_count = 0 if not query_rows else int(query_rows[0].get("duplicate_count") or 0)
        if error:
            status, message = "QUERY_ERROR", f"Duplicate query failed: {error}"
        elif duplicate_count > 1:
            status, message = "DUPLICATE", f"{table} contains {duplicate_count} rows for the same business key."
        else:
            status, message = "PASS", f"{table} business key is unique."
        check_id = f"DUPLICATE-{_check_token(table)}"
        rows.append(
            _detailed_result(
                qa_run_id, source_file, record_index, record, check_id, "LOOKUP_DUPLICATE", None,
                table, ",".join(business_columns), 1, duplicate_count, status, message,
                f"duplicate_{_check_token(table).lower()}", sql_template, query_parameters,
                "BUSINESS_KEY_UNIQUENESS", _record_identifier(record, context),
                referenced_table=table, resolved_column=",".join(business_columns),
                query_executed=query_executed,
            )
        )
    return rows


def _run_select(conn, sql_template: str, params: tuple[Any, ...]) -> tuple[list[dict[str, Any]], str | None]:
    try:
        with conn.cursor() as cur:
            cur.execute(sql_template, params)
            raw_rows = cur.fetchall()
            columns = [getattr(item, "name", item[0]) for item in cur.description]
        return [dict(zip(columns, row)) for row in raw_rows], None
    except Exception as exc:  # Each check reports its own query error.
        try:
            conn.rollback()
        except Exception:
            pass
        return [], str(exc)


def _detailed_result(
    qa_run_id: str,
    source_file: str,
    record_index: int,
    record: dict[str, Any],
    check_id: str,
    check_category: str,
    field: str | None,
    table: str | None,
    column: str | None,
    expected: Any,
    actual: Any,
    status: str,
    message: str,
    sql_template_id: str | None,
    sql_template: str | None,
    query_parameters: dict[str, Any],
    comparison_method: str,
    record_identifier: dict[str, Any],
    *,
    query_executed: bool = True,
    source_evidence: dict[str, Any] | None = None,
    source_table: str | None = None,
    source_column: str | None = None,
    referenced_table: str | None = None,
    referenced_column: str | None = None,
    resolved_column: str | None = None,
    foreign_key_value: Any = None,
    referenced_record_identifier: Any = None,
) -> dict[str, Any]:
    severity = "INFO" if status == "PASS" else ("WARNING" if status in {"NOT_MAPPED", "NOT_VERIFIABLE", "SKIPPED_DEPENDENCY_FAILURE"} else "ERROR")
    result = {
        "qa_run_id": qa_run_id,
        "qa_result_id": f"{qa_run_id}:{record.get('ID')}:{check_id}",
        "source_file": source_file,
        "record_index": record_index,
        "json_id": record.get("ID"),
        "asset_type": record.get("asset_type"),
        "check_id": check_id,
        "check_category": check_category,
        "field": field,
        "table": table,
        "column": column,
        "source_table": source_table or table,
        "source_column": source_column or column,
        "referenced_table": referenced_table,
        "referenced_column": referenced_column,
        "resolved_column": resolved_column,
        "record_identifier": record_identifier,
        "expected": expected,
        "expected_value": expected,
        "actual": actual,
        "actual_value": actual,
        "resolved_value": actual if referenced_table else None,
        "value": actual,
        "foreign_key_value": foreign_key_value,
        "fkey": foreign_key_value,
        "referenced_record_identifier": referenced_record_identifier,
        "foreign_key": {
            "source_table": source_table,
            "source_column": source_column,
            "value": foreign_key_value,
            "referenced_table": referenced_table,
            "referenced_column": referenced_column,
            "referenced_value": referenced_record_identifier,
        } if referenced_table else None,
        "sql_template_id": sql_template_id,
        "sql": sql_template,
        "sql_readable": _readable_sql(sql_template),
        "query_parameters": query_parameters,
        "query_executed": query_executed,
        "comparison_method": comparison_method,
        "status": status,
        "severity": severity,
        "confidence": "LOW" if status in {"NOT_MAPPED", "NOT_VERIFIABLE", "QUERY_ERROR"} else "HIGH",
        "message": message,
        "reason": None if status == "PASS" else message,
        "source_evidence": source_evidence,
    }
    if field:
        expected_mapping = {
            "table": source_table or table,
            "column": source_column or column,
        }
        actual_mapping = {
            "table": source_table or table,
            "column": source_column or column,
            "resolved_table": referenced_table,
            "resolved_column": resolved_column,
        }
        if referenced_table:
            expected_mapping.update(
                {
                    "foreign_table": referenced_table,
                    "foreign_key": referenced_column,
                    "resolved_column": resolved_column,
                }
            )
        if status == "NOT_MAPPED":
            mapping_status = "FAIL"
        elif not query_executed or status in {"QUERY_ERROR", "SKIPPED_DEPENDENCY_FAILURE"}:
            mapping_status = "NOT_VERIFIABLE"
        else:
            mapping_status = "PASS"
        if comparison_method in {"DATABASE_VALUE_AND_REQUIREDNESS", "FOREIGN_KEY_INTEGRITY_WITHOUT_SOURCE"}:
            value_status = "NOT_VERIFIABLE"
        elif status in {"NOT_MAPPED", "QUERY_ERROR", "SKIPPED_DEPENDENCY_FAILURE", "NOT_VERIFIABLE"}:
            value_status = "NOT_VERIFIABLE"
        else:
            value_status = "PASS" if status == "PASS" else "FAIL"
        result["expected_mapping"] = expected_mapping
        result["actual_mapping"] = actual_mapping
        result["mapping_status"] = mapping_status
        result["value_status"] = value_status
    else:
        result["expected_mapping"] = None
        result["actual_mapping"] = None
        result["mapping_status"] = "NOT_APPLICABLE"
        result["value_status"] = "NOT_APPLICABLE"
    return result


def _run_query_entry(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "sequence": 0,
        "check_id": row.get("check_id"),
        "json_id": row.get("json_id"),
        "parameters": row.get("query_parameters", {}),
        "status": row.get("status"),
        "foreign_key_value": row.get("foreign_key_value"),
        "value": row.get("actual_value"),
    }


def _query_catalog(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    catalog: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in rows:
        sql_template = row.get("sql")
        template_id = row.get("sql_template_id")
        if not sql_template or not template_id:
            continue
        key = (str(row.get("source_file")), str(template_id), str(sql_template))
        entry = catalog.setdefault(
            key,
            {
                "query_id": template_id,
                "asset_type": row.get("asset_type"),
                "purpose": row.get("check_category"),
                "tables_queried": re.findall(r'(?:FROM|JOIN)\s+"([^"]+)"', sql_template),
                "sql": sql_template,
                "parameters": list(row.get("query_parameters", {}).keys()),
                "executions": [],
                "execution_count": 0,
                "source_file": row.get("source_file"),
            },
        )
        execution = _run_query_entry(row)
        entry["execution_count"] += 1
        execution["sequence"] = entry["execution_count"]
        entry["executions"].append(execution)
    return list(catalog.values())


def _lookup_relationship(asset_type: str, table: str) -> tuple[str, str, str, tuple[str, ...]] | None:
    if asset_type == 'card' and table == 'LeagueTeam':
        return ('CardFeatures', 'league_team_id', 'league_team_id', ('team', 'league'))
    if table == "ArtworkMedium" and asset_type == "artwork":
        return ("ArtworkFeatures", "material_id", "medium_id", ("medium",))
    return COMMON_LOOKUP_RELATIONSHIPS.get(table) or ASSET_LOOKUP_RELATIONSHIPS.get(asset_type, {}).get(table)


def _dependency_for_table(asset_type: str, table: str) -> str | None:
    if table in {"LotProcessing", "AssetProcessing"}:
        return "lot_processing"
    if table in {"AuctionLot", "AssetListing"}:
        return "auction_lot"
    if table in {"AuctionSale", "SaleEvent"} or table in COMMON_LOOKUP_RELATIONSHIPS:
        return "auction_sale"
    if (
        table == FEATURE_TABLES.get(asset_type)
        or table in ASSET_LOOKUP_RELATIONSHIPS.get(asset_type, {})
        or (asset_type == "memorabilia" and table in MEMORABILIA_INTERMEDIATE_IDENTIFIERS)
        or (asset_type == "artwork" and table == "ArtworkMedium")
    ):
        return "feature"
    return None


def _table_identifier(
    asset_type: str,
    table: str,
    record: dict[str, Any],
    context: dict[str, dict[str, Any] | None],
) -> tuple[str | None, Any]:
    if table in {"CardFeaturesPlayer", "CardFeaturesLeagueTeam"}:
        return "card_id", (context.get("feature") or {}).get("card_id")
    if table == "AssetPrice" and asset_type in {"artwork", "watch", "jewelry", "card", "memorabilia", "jet", "car", "gpu"}:
        item = context.get("auction_lot") or {}
        return "asset_listing_id", item.get("asset_listing_id")
    if table in {"LotProcessing", "AssetProcessing"}:
        return "json_id", record.get("ID")
    if table in {"AuctionLot", "AssetListing"}:
        item = context.get("auction_lot") or {}
        col = "asset_listing_id" if asset_type in {"artwork", "watch", "jewelry", "card", "memorabilia", "jet", "car", "gpu"} else "auction_lot_id"
        return col, item.get(col)
    if table in {"AuctionSale", "SaleEvent"}:
        item = context.get("auction_sale") or {}
        col = "sale_event_id" if asset_type in {"artwork", "watch", "jewelry", "card", "memorabilia", "jet", "car", "gpu"} else "auction_sale_id"
        return col, item.get(col)
    if table == FEATURE_TABLES.get(asset_type):
        item = context.get("auction_lot") or {}
        col = "asset_listing_id" if asset_type in {"artwork", "watch", "jewelry", "card", "memorabilia", "jet", "car", "gpu"} else "auction_lot_id"
        return col, item.get(col)
    if asset_type == "memorabilia" and table in MEMORABILIA_INTERMEDIATE_IDENTIFIERS:
        identifier_column, feature_fk = MEMORABILIA_INTERMEDIATE_IDENTIFIERS[table]
        feature = context.get("feature") or {}
        return identifier_column, feature.get(feature_fk)
    relation = _lookup_relationship(asset_type, table)
    if relation:
        return _table_identifier(asset_type, relation[0], record, context)
    return None, None


def _record_identifier(record: dict[str, Any], context: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
    result = {"json_id": record.get("ID")}
    lp = context.get("lot_processing") or {}
    lot = context.get("auction_lot") or {}
    sale = context.get("auction_sale") or {}
    if lp.get("lot_process_id") is not None:
        result["lot_process_id"] = lp.get("lot_process_id")
    if lot.get("asset_listing_id") is not None:
        result["asset_listing_id"] = lot.get("asset_listing_id")
    elif lot.get("auction_lot_id") is not None:
        result["auction_lot_id"] = lot.get("auction_lot_id")
    if sale.get("sale_event_id") is not None:
        result["sale_event_id"] = sale.get("sale_event_id")
    elif sale.get("auction_sale_id") is not None:
        result["auction_sale_id"] = sale.get("auction_sale_id")
    return result


def _comparison_method(mapping: dict[str, Any]) -> str:
    db_type = str(mapping.get("db_data_type") or mapping.get("data_type") or "").lower()
    if any(token in db_type for token in ("numeric", "double", "integer", "bigint")):
        return "NUMERIC_NORMALIZED_EQUALITY"
    if "bool" in db_type:
        return "BOOLEAN_NORMALIZED_EQUALITY"
    if "date" in db_type or "timestamp" in db_type:
        return "DATE_ONLY_EQUALITY"
    return "TEXT_EXACT_EQUALITY"


def _mapping_is_required(mapping: dict[str, Any]) -> bool:
    rules = mapping.get("rules") or []
    return any(str(rule).strip().lower() == "required" for rule in rules)


def _source_evidence(mapping: dict[str, Any], source_available: bool = True) -> dict[str, Any]:
    return {
        "source_mode": "LOCAL_INPUT" if source_available else "GOOGLE_CLOUD_SQL",
        "original_json_available": source_available,
        "source_row": mapping.get("source_row"),
        "process_workbook": mapping.get("process_workbook"),
        "process_sheet": mapping.get("process_sheet"),
        "process_source_row": mapping.get("process_source_row"),
    }


def _focused_not_mapped_rows(
    qa_run_id: str,
    source_file: str,
    record_index: int,
    record: dict[str, Any],
    reason: str,
) -> list[dict[str, Any]]:
    return [
        _detailed_result(
            qa_run_id, source_file, record_index, record, f"NOT-MAPPED-{_check_token(field)}", "FIELD_VALUE",
            field, None, None, value, None, "NOT_MAPPED", reason, None, None, {}, "NOT_APPLICABLE",
            {"json_id": record.get("ID")}, query_executed=False,
        )
        for field, value in record.items()
    ]


def _qid(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def _readable_sql(sql_template: str | None) -> str | None:
    if sql_template is None:
        return None
    return sql_template.replace('"', "")


def _check_token(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", str(value)).strip("-").upper()


def _record_query(
    queries: dict[tuple[str, str, str], dict[str, Any]],
    source_file: str,
    asset_type: str,
    query: str,
    json_id: Any,
) -> None:
    display_asset_type = asset_type.title()
    key = (source_file, display_asset_type, query)
    formatted_query = _format_verification_sql(query)
    entry = queries.setdefault(
        key,
        {
            "query_id": f"{asset_type}_record_readback",
            "asset_type": display_asset_type,
            "purpose": "Fetch the loaded database record for post-push field verification.",
            "tables_queried": re.findall(r'(?:FROM|JOIN)\s+"([^"]+)"', formatted_query),
            "sql": formatted_query,
            "parameters": [{"position": 1, "name": "json_id", "placeholder": "%s"}],
            "executions": [],
            "execution_count": 0,
            "source_file": source_file,
        },
    )
    entry["execution_count"] += 1
    entry["executions"].append(
        {
            "sequence": entry["execution_count"],
            "parameters": {"json_id": None if json_id is None else str(json_id)},
        }
    )


def _format_verification_sql(query: str) -> str:
    normalized = re.sub(r"\s+", " ", query.strip().rstrip(";"))
    match = re.match(r"^SELECT (.+) FROM (.+) WHERE (.+) LIMIT 1$", normalized)
    if not match:
        return normalized

    select_list, from_clause, where_clause = match.groups()
    columns = select_list.split(", ")
    formatted_from = re.sub(r" (LEFT JOIN|JOIN) ", lambda value: f"\n{value.group(1)} ", from_clause)
    return (
        "SELECT\n  "
        + ",\n  ".join(columns)
        + "\nFROM "
        + formatted_from
        + "\nWHERE "
        + where_clause
        + "\nLIMIT 1;"
    )


def _fetch_artwork_record(conn, table_names: dict[str, str], column_map: dict[str, set[str]], json_id: Any) -> RecordFetch:
    from psycopg2 import sql

    lp = table_names["LotProcessing"]
    al = table_names["AuctionLot"]
    sale = table_names["AuctionSale"]

    joins = [
        sql.SQL("JOIN {} al ON lp.auction_lot_id = al.auction_lot_id").format(sql.Identifier(al)),
        sql.SQL("JOIN {} sale ON al.auction_sale_id = sale.auction_sale_id").format(sql.Identifier(sale)),
    ]
    aliases = {"LotProcessing": "lp", "AuctionLot": "al", "AuctionSale": "sale"}
    _add_optional_join(joins, aliases, table_names, "ArtworkFeatures", "af", "af.auction_lot_id = al.auction_lot_id")
    _add_optional_join(joins, aliases, table_names, "AssetType", "asset_type", "sale.asset_type_id = asset_type.asset_type_id")
    _add_optional_join(joins, aliases, table_names, "AuctionHouse", "auction_house", "sale.auction_house_id = auction_house.auction_house_id")
    _add_optional_join(joins, aliases, table_names, "Currency", "currency", "sale.currency_id = currency.currency_id")
    _add_optional_join(joins, aliases, table_names, "Location", "location", "sale.location_id = location.location_id")
    _add_optional_join(joins, aliases, table_names, "Artist", "artist", "af.artist_id = artist.artist_id")
    _add_optional_join(joins, aliases, table_names, "ArtworkMaterial", "artwork_material", "af.material_id = artwork_material.material_id")
    _add_optional_join(joins, aliases, table_names, "ArtworkMedium", "artwork_medium", "artwork_material.medium_id = artwork_medium.medium_id")
    _add_optional_join(joins, aliases, table_names, "ArtworkUnit", "artwork_unit", "af.unit_id = artwork_unit.unit_id")
    _add_optional_join(joins, aliases, table_names, "Authorship", "authorship", "af.authorship_id = authorship.authorship_id")

    select_parts = []
    for table, alias in aliases.items():
        actual_table = table_names.get(table)
        if not actual_table:
            continue
        for column in sorted(column_map.get(actual_table, set())):
            select_parts.append(
                sql.SQL("{}.{} AS {}").format(
                    sql.Identifier(alias),
                    sql.Identifier(column),
                    sql.Identifier(_actual_alias(table, column)),
                )
            )

    statement = sql.SQL("SELECT {} FROM {} lp {} WHERE lp.json_id = %s LIMIT 1").format(
        sql.SQL(", ").join(select_parts),
        sql.Identifier(lp),
        sql.SQL(" ").join(joins),
    )
    with conn.cursor() as cur:
        query = statement.as_string(cur)
        cur.execute(statement, (str(json_id),))
        result = cur.fetchone()
        if result is None:
            return RecordFetch(record=None, query=query)
        columns = [description[0] for description in cur.description]
    return RecordFetch(record=dict(zip(columns, result)), query=query)


def _fetch_jewelry_record(conn, table_names: dict[str, str], column_map: dict[str, set[str]], json_id: Any) -> RecordFetch:
    from psycopg2 import sql

    lp = table_names["LotProcessing"]
    al = table_names["AuctionLot"]
    sale = table_names["AuctionSale"]

    joins = [
        sql.SQL("JOIN {} al ON lp.auction_lot_id = al.auction_lot_id").format(sql.Identifier(al)),
        sql.SQL("JOIN {} sale ON al.auction_sale_id = sale.auction_sale_id").format(sql.Identifier(sale)),
    ]
    aliases = {"LotProcessing": "lp", "AuctionLot": "al", "AuctionSale": "sale"}
    _add_optional_join(joins, aliases, table_names, "JewelryFeatures", "jf", "jf.auction_lot_id = al.auction_lot_id")
    _add_optional_join(joins, aliases, table_names, "AssetType", "asset_type", "sale.asset_type_id = asset_type.asset_type_id")
    _add_optional_join(joins, aliases, table_names, "AuctionHouse", "auction_house", "sale.auction_house_id = auction_house.auction_house_id")
    _add_optional_join(joins, aliases, table_names, "Currency", "currency", "sale.currency_id = currency.currency_id")
    _add_optional_join(joins, aliases, table_names, "Location", "location", "sale.location_id = location.location_id")
    _add_optional_join(joins, aliases, table_names, "JewelryBrand", "jewelry_brand", "jf.brand_identifier_id = jewelry_brand.brand_identifier_id")
    _add_optional_join(joins, aliases, table_names, "JewelryModel", "jewelry_model", "jf.model_identifier_id = jewelry_model.model_identifier_id")
    _add_optional_join(joins, aliases, table_names, "JewelryPrimary", "jewelry_primary", "jf.primary_id = jewelry_primary.primary_id")
    _add_optional_join(joins, aliases, table_names, "JewelryGemstone", "jewelry_gemstone", "jf.gemstone_id = jewelry_gemstone.gemstone_id")
    _add_optional_join(joins, aliases, table_names, "JewelryDiamond", "jewelry_diamond", "jf.diamond_id = jewelry_diamond.diamond_id")
    _add_optional_join(joins, aliases, table_names, "JewelryPearl", "jewelry_pearl", "jf.pearl_id = jewelry_pearl.pearl_id")
    _add_optional_join(joins, aliases, table_names, "JewelryEnamel", "jewelry_enamel", "jf.enamel_id = jewelry_enamel.enamel_id")
    _add_optional_join(joins, aliases, table_names, "JewelryCountry", "jewelry_country", "jf.country_id = jewelry_country.country_id")
    _add_optional_join(joins, aliases, table_names, "JewelryCollection", "jewelry_collection", "jf.collection_identifier_id = jewelry_collection.collection_identifier_id")

    select_parts = []
    for table, alias in aliases.items():
        actual_table = table_names.get(table)
        if not actual_table:
            continue
        for column in sorted(column_map.get(actual_table, set())):
            select_parts.append(
                sql.SQL("{}.{} AS {}").format(
                    sql.Identifier(alias),
                    sql.Identifier(column),
                    sql.Identifier(_actual_alias(table, column)),
                )
            )

    statement = sql.SQL("SELECT {} FROM {} lp {} WHERE lp.json_id = %s LIMIT 1").format(
        sql.SQL(", ").join(select_parts),
        sql.Identifier(lp),
        sql.SQL(" ").join(joins),
    )
    with conn.cursor() as cur:
        query = statement.as_string(cur)
        cur.execute(statement, (str(json_id),))
        result = cur.fetchone()
        if result is None:
            return RecordFetch(record=None, query=query)
        columns = [description[0] for description in cur.description]
    return RecordFetch(record=dict(zip(columns, result)), query=query)


def _fetch_card_record(conn, table_names: dict[str, str], column_map: dict[str, set[str]], json_id: Any) -> RecordFetch:
    from psycopg2 import sql

    lp = table_names["LotProcessing"]
    al = table_names["AuctionLot"]
    sale = table_names["AuctionSale"]

    joins = [
        sql.SQL("JOIN {} al ON lp.auction_lot_id = al.auction_lot_id").format(sql.Identifier(al)),
        sql.SQL("JOIN {} sale ON al.auction_sale_id = sale.auction_sale_id").format(sql.Identifier(sale)),
    ]
    aliases = {"LotProcessing": "lp", "AuctionLot": "al", "AuctionSale": "sale"}
    _add_optional_join(joins, aliases, table_names, "CardFeatures", "cf", "cf.auction_lot_id = al.auction_lot_id")
    _add_optional_join(joins, aliases, table_names, "AssetType", "asset_type", "sale.asset_type_id = asset_type.asset_type_id")
    _add_optional_join(joins, aliases, table_names, "AuctionHouse", "auction_house", "sale.auction_house_id = auction_house.auction_house_id")
    _add_optional_join(joins, aliases, table_names, "Currency", "currency", "sale.currency_id = currency.currency_id")
    _add_optional_join(joins, aliases, table_names, "Location", "location", "sale.location_id = location.location_id")
    _add_optional_join(joins, aliases, table_names, "CardPlayer", "card_player", "cf.player_id = card_player.player_id")
    _add_optional_join(joins, aliases, table_names, "Sport", "sport", "cf.sport_id = sport.sport_id")
    _add_optional_join(joins, aliases, table_names, "LeagueTeam", "league_team", "cf.league_team_id = league_team.league_team_id")
    _add_optional_join(joins, aliases, table_names, "CardEvent", "card_event", "cf.event_id = card_event.event_id")
    _add_optional_join(joins, aliases, table_names, "CardManufacturer", "card_manufacturer", "cf.manufacturer_id = card_manufacturer.manufacturer_id")
    _add_optional_join(joins, aliases, table_names, "CardAutograph", "card_autograph", "cf.autograph_id = card_autograph.autograph_id")
    _add_optional_join(joins, aliases, table_names, "CardGrading", "card_grading", "cf.grading_id = card_grading.grading_id")

    select_parts = []
    for table, alias in aliases.items():
        actual_table = table_names.get(table)
        if not actual_table:
            continue
        for column in sorted(column_map.get(actual_table, set())):
            select_parts.append(
                sql.SQL("{}.{} AS {}").format(
                    sql.Identifier(alias),
                    sql.Identifier(column),
                    sql.Identifier(_actual_alias(table, column)),
                )
            )

    statement = sql.SQL("SELECT {} FROM {} lp {} WHERE lp.json_id = %s LIMIT 1").format(
        sql.SQL(", ").join(select_parts),
        sql.Identifier(lp),
        sql.SQL(" ").join(joins),
    )
    with conn.cursor() as cur:
        query = statement.as_string(cur)
        cur.execute(statement, (str(json_id),))
        result = cur.fetchone()
        if result is None:
            return RecordFetch(record=None, query=query)
        columns = [description[0] for description in cur.description]
    return RecordFetch(record=dict(zip(columns, result)), query=query)


def _fetch_watch_record(conn, table_names: dict[str, str], column_map: dict[str, set[str]], json_id: Any) -> RecordFetch:
    from psycopg2 import sql

    lp = table_names["LotProcessing"]
    al = table_names["AuctionLot"]
    sale = table_names["AuctionSale"]

    joins = [
        sql.SQL("JOIN {} al ON lp.auction_lot_id = al.auction_lot_id").format(sql.Identifier(al)),
        sql.SQL("JOIN {} sale ON al.auction_sale_id = sale.auction_sale_id").format(sql.Identifier(sale)),
    ]
    aliases = {"LotProcessing": "lp", "AuctionLot": "al", "AuctionSale": "sale"}
    _add_optional_join(joins, aliases, table_names, "WatchFeatures", "wf", "wf.auction_lot_id = al.auction_lot_id")
    _add_optional_join(joins, aliases, table_names, "AssetType", "asset_type", "sale.asset_type_id = asset_type.asset_type_id")
    _add_optional_join(joins, aliases, table_names, "AuctionHouse", "auction_house", "sale.auction_house_id = auction_house.auction_house_id")
    _add_optional_join(joins, aliases, table_names, "Currency", "currency", "sale.currency_id = currency.currency_id")
    _add_optional_join(joins, aliases, table_names, "Location", "location", "sale.location_id = location.location_id")
    _add_optional_join(joins, aliases, table_names, "WatchBrandModel", "watch_brand_model", "wf.brand_model_id = watch_brand_model.brand_model_id")
    _add_optional_join(joins, aliases, table_names, "WatchCaseMaterial", "watch_case_material", "wf.case_material_id = watch_case_material.case_material_id")
    _add_optional_join(joins, aliases, table_names, "WatchBandMaterial", "watch_band_material", "wf.band_material_id = watch_band_material.band_material_id")
    _add_optional_join(joins, aliases, table_names, "WatchDialColor", "watch_dial_color", "wf.dial_color_id = watch_dial_color.dial_color_id")
    _add_optional_join(joins, aliases, table_names, "WatchGoldType", "watch_gold_type", "wf.gold_type_id = watch_gold_type.gold_type_id")

    select_parts = []
    for table, alias in aliases.items():
        actual_table = table_names.get(table)
        if not actual_table:
            continue
        for column in sorted(column_map.get(actual_table, set())):
            select_parts.append(
                sql.SQL("{}.{} AS {}").format(
                    sql.Identifier(alias),
                    sql.Identifier(column),
                    sql.Identifier(_actual_alias(table, column)),
                )
            )

    statement = sql.SQL("SELECT {} FROM {} lp {} WHERE lp.json_id = %s LIMIT 1").format(
        sql.SQL(", ").join(select_parts),
        sql.Identifier(lp),
        sql.SQL(" ").join(joins),
    )
    with conn.cursor() as cur:
        query = statement.as_string(cur)
        cur.execute(statement, (str(json_id),))
        result = cur.fetchone()
        if result is None:
            return RecordFetch(record=None, query=query)
        columns = [description[0] for description in cur.description]
    return RecordFetch(record=dict(zip(columns, result)), query=query)


def _add_optional_join(joins, aliases, table_names, table: str, alias: str, condition: str) -> None:
    from psycopg2 import sql

    if table not in table_names:
        return
    aliases[table] = alias
    left_alias = condition.split(".", 1)[0]
    if left_alias == "af" and "ArtworkFeatures" not in aliases:
        return
    if left_alias == "jf" and "JewelryFeatures" not in aliases:
        return
    if left_alias == "cf" and "CardFeatures" not in aliases:
        return
    if left_alias == "wf" and "WatchFeatures" not in aliases:
        return
    if left_alias == "artwork_material" and "ArtworkMaterial" not in aliases:
        return
    joins.append(sql.SQL("LEFT JOIN {} {} ON " + condition).format(sql.Identifier(table_names[table]), sql.Identifier(alias)))


def _resolve_table_names(conn) -> dict[str, str]:
    from .schema_manifest import ALL_BARKR_TABLES

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
            """
        )
        existing = [row[0] for row in cur.fetchall()]
    by_key = {_identifier_key(table): table for table in existing}
    supported_tables = (*ALL_BARKR_TABLES, 'LeagueTeam')  # Legacy Card readback is supported without requiring that table in fresh v2 schemas.
    return {table: by_key[_identifier_key(table)] for table in supported_tables if _identifier_key(table) in by_key}


def _column_map(conn) -> dict[str, set[str]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
            """
        )
        columns = {}
        for table, column in cur.fetchall():
            columns.setdefault(table, set()).add(column)
        return columns


def _load_asset_mappings(asset_type: str) -> list[dict[str, Any]]:
    path = GUIDE_DIR / f"{asset_type}.json"
    guide = json.loads(path.read_text(encoding="utf-8"))
    mappings = guide.get("mappings")
    if isinstance(mappings, list) and mappings:
        source_mappings = [mapping for mapping in mappings if not mapping.get("qa_excluded")]
    else:
        features = guide.get("features", {})
        source_mappings = list(features.values()) if isinstance(features, dict) else []
    normalized = [_mapping_to_live_cloud_schema(mapping) for mapping in source_mappings]
    if not any(mapping.get("json_key") == "data_source" for mapping in normalized):
        normalized.append({
            "json_key": "data_source",
            "db_table": "DataSource",
            "db_column": "data_source",
            "db_column_normalized": "data_source",
            "db_data_type": "character varying",
            "data_type": "string",
            "severity": "ERROR",
        })
    return normalized


def _mapping_to_live_cloud_schema(mapping: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(mapping)
    source_table = normalized.get("db_table")
    source_column = normalized.get("db_column_normalized") or normalized.get("db_column")
    target_table = CLOUD_COMMON_TABLE_RENAMES.get(source_table, source_table)
    target_column = CLOUD_COMMON_COLUMN_RENAMES.get((source_table, source_column), source_column)
    if source_table == "MemorabiliaAutomobiliaType" and normalized.get("json_key") == "memorabilia_type":
        target_table, target_column = "MemorabiliaType", "memorabilia_type"
    normalized["db_table"] = target_table
    normalized["db_column"] = target_column
    normalized["db_column_normalized"] = target_column
    if normalized.get("json_key") == "ID":
        normalized["json_key"] = "ID"
    return normalized


def _coerce_expected(value: Any, mapping: dict[str, Any]) -> Any:
    if _is_nullish(value):
        return None
    db_type = str(mapping.get("db_data_type") or mapping.get("data_type") or "").lower()
    if "bool" in db_type:
        text = str(value).strip().lower()
        if text in {"yes", "true", "1", "y"}:
            return True
        if text in {"no", "false", "0", "n"}:
            return False
        return value
    if any(token in db_type for token in ("numeric", "double", "integer", "bigint")):
        try:
            return Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            return value
    if "date" in db_type or "timestamp" in db_type:
        return _date_only(value)
    return value


def _coerce_expected_for_record(record: dict[str, Any], mapping: dict[str, Any]) -> Any:
    table = mapping.get("db_table")
    column = mapping.get("db_column_normalized") or mapping.get("db_column")
    value = record.get(mapping.get("json_key"))
    if (str(record.get("asset_type", "")).strip().lower() in {"card", "memorabilia"}
            and mapping.get("json_key") == "data_source" and isinstance(value, str)):
        return {"auction": "Auction", "marketplace": "Marketplace", "subscription": "Subscription"}.get(value.strip().casefold(), value.strip())
    if str(record.get("asset_type", "")).strip().lower() == "car":
        value = normalize_car_record(record).get(mapping.get("json_key"))
        return _coerce_expected(value, mapping)
    if table == "ArtworkUnit" and column == "unit":
        return _coerce_expected(normalize_artwork_record(record).get("unit"), mapping)
    if (table, column) in {("CardPlayer", "player"), ("LeagueTeam", "team")} and isinstance(value, list):
        value = value[0] if len(value) == 1 else value
    if table == "CardGrading" and column == "score" and not _is_nullish(value):
        try:
            return format(Decimal(str(value).strip()).normalize(), "f")
        except (InvalidOperation, TypeError, ValueError):
            return value
    if (str(record.get("asset_type", "")).strip().lower() == "gpu" and mapping.get("json_key") == "data_source"
            and isinstance(value, str) and value.strip().casefold() == "marketplace"):
        return "Marketplace"
    if mapping.get("db_table") == "AuctionSale" and (mapping.get("db_column_normalized") or mapping.get("db_column")) == "json_sale_id":
        value = record.get(mapping.get("json_key"))
        if _is_nullish(value):
            return _generated_sale_id(record)
    if mapping.get("db_table") == "Currency" and (mapping.get("db_column_normalized") or mapping.get("db_column")) == "currency_code":
        value = record.get(mapping.get("json_key"))
        return None if _is_nullish(value) else str(value).strip().upper()
    return _coerce_expected(record.get(mapping.get("json_key")), mapping)


def _matches_description_trim(record: dict[str, Any], mapping: dict[str, Any], actual: Any) -> bool:
    """Match the collectible loaders' optional_text() conversion, preserving raw evidence."""
    if (str(record.get('asset_type', '')).strip().lower() not in {'card', 'memorabilia'}
            or mapping.get('db_table') != 'AssetListing'
            or (mapping.get('db_column_normalized') or mapping.get('db_column')) != 'description_block'
            or mapping.get('json_key') != 'description_block'):
        return False
    raw = record.get('description_block')
    return (isinstance(raw, str) and isinstance(actual, str)
            and raw != raw.strip() and bool(raw.strip()) and actual == raw.strip())


def _values_equal(expected: Any, actual: Any, mapping: dict[str, Any]) -> bool:
    if _is_nullish(expected):
        expected = None
    if _is_nullish(actual):
        actual = None
    if expected is None or actual is None:
        return expected is None and actual is None
    if (mapping.get('db_table') == 'DataSource'
            and (mapping.get('db_column_normalized') or mapping.get('db_column')) == 'data_source'
            and isinstance(expected, str) and isinstance(actual, str)):
        # Portal loaders resolve this lookup with LOWER(data_source), so an
        # existing lowercase row and a newly canonicalized value are equivalent.
        return expected.strip().lower() == actual.strip().lower()
    db_type = str(mapping.get("db_data_type") or mapping.get("data_type") or "").lower()
    if any(token in db_type for token in ("numeric", "double", "integer", "bigint")):
        try:
            return Decimal(str(expected)) == Decimal(str(actual))
        except (InvalidOperation, TypeError, ValueError):
            return False
    if "date" in db_type or "timestamp" in db_type:
        return _date_only(expected) == _date_only(actual)
    if isinstance(expected, list):
        cleaned = [str(item) for item in expected if item is not None]
        return len(cleaned) == 1 and cleaned[0] == str(actual)
    return str(expected) == str(actual)


def _generated_sale_id(record: dict[str, Any]) -> str:
    parts = [
        "generated",
        _text_or_unknown(record.get("asset_type"), "unknown_asset"),
        _text_or_unknown(record.get("auction_house"), "unknown_house"),
        _text_or_unknown(record.get("sale_date"), "unknown_date"),
        _text_or_unknown(record.get("auction_title"), "unknown_title"),
        _text_or_unknown(record.get("auction_url"), "unknown_url"),
    ]
    return ":".join(part.replace(":", "-") for part in parts)


def _text_or_unknown(value: Any, fallback: str) -> str:
    return fallback if _is_nullish(value) else str(value)


def _is_required_fallback(
    expected: Any,
    actual: Any,
    table: str | None,
    column: str | None,
    record: dict[str, Any] | None = None,
) -> bool:
    if expected is not None or str(actual).strip().lower() != "unknown":
        return False
    memorabilia_branches = {
        "sports": {
            "MemorabiliaSport",
            "MemorabiliaLeagueTeam",
            "MemorabiliaPlayer",
        },
        "automotive": {
            "MemorabiliaDriver",
            "MemorabiliaSeriesRace",
            "MemorabiliaVehicleModel",
            "MemorabiliaAutomobiliaType",
        },
        "pop culture": {
            "MemorabiliaFranchise",
            "MemorabiliaCharacter",
            "MemorabiliaActorCreator",
            "MemorabiliaMediaType",
            "MemorabiliaPublisherStudio",
            "MemorabiliaGenre",
        },
    }
    if table and record and str(record.get("asset_type", "")).strip().lower() == "memorabilia":
        active_branch = str(record.get("memorabilia_type", "")).strip().lower()
        field_branch = next(
            (branch for branch, tables in memorabilia_branches.items() if table in tables),
            None,
        )
        # The physical schema requires all three subtype rows and their lookup
        # IDs. For an inactive branch, the loader stores "Unknown" when the
        # source JSON uses null. Never apply this exception to the active branch.
        if field_branch is not None:
            return active_branch in memorabilia_branches and field_branch != active_branch
    return (table, column) in {
        ("ArtworkUnit", "unit"),
        ("JewelryBrand", "brand_identifier"),
        ("JewelryModel", "model_identifier"),
        ("JewelryCollection", "collection_identifier"),
        ("JewelryPrimary", "primary_metal_type"),
        ("JewelryGemstone", "gemstone_type"),
        ("JewelryDiamond", "diamond_type"),
        ("JewelryPearl", "pearl_type"),
        ("JewelryEnamel", "enamel_primary_color"),
        ("JewelryCountry", "country_of_origin"),
        ("LeagueTeam", "team"),
        ("LeagueTeam", "league"),
        ("CardManufacturer", "manufacturer"),
        ("CardManufacturer", "country"),
        ("CardAutograph", "autograph_grade"),
        ("CardAutograph", "autograph_type"),
        ("CardGrading", "company"),
        ("CardGrading", "score"),
        ("CardGrading", "description"),
        ("WatchBrandModel", "brand"),
        ("WatchBrandModel", "model"),
        ("WatchCaseMaterial", "case_material"),
        ("WatchBandMaterial", "band_material"),
        ("WatchDialColor", "dial_color"),
        ("WatchGoldType", "gold_type"),
        ("Location", "location"),
        ("JetType", "type"),
        ("JetEngine", "engine_model_and_manufacturer"),
        ("JetEngine", "engine_maintenance_and_programs"),
        ("JetCountry", "country_of_registration"),
    }


def _date_only(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if "T" in text:
        text = text.split("T", 1)[0]
    if " " in text and text[:4].isdigit():
        text = text.split(" ", 1)[0]
    return text


def _is_nullish(value: Any) -> bool:
    if value is None:
        return True
    text = str(value).strip().lower()
    return text in {"", "nan", "none", "null"}


def _has_jsonb_source(actual: dict[str, Any], json_key: str, table: str = "JewelryFeatures") -> bool:
    source = _jsonb_source(actual, table)
    return isinstance(source, dict) and json_key in source


def _jsonb_source_value(actual: dict[str, Any], json_key: str, table: str = "JewelryFeatures") -> Any:
    source = _jsonb_source(actual, table)
    return source.get(json_key) if isinstance(source, dict) else None


def _jsonb_source(actual: dict[str, Any], table: str) -> dict[str, Any] | None:
    source = actual.get(_actual_alias(table, "data"))
    if isinstance(source, dict):
        return source
    if isinstance(source, str):
        try:
            parsed = json.loads(source)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _missing_record_rows(record: dict[str, Any], mappings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for mapping in mappings:
        json_key = mapping.get("json_key")
        if not json_key or json_key not in record:
            continue
        rows.append(_result_row(record, json_key, mapping.get("db_table"), mapping.get("db_column"), record.get(json_key), None, "MISSING_DB_RECORD", "No database row found via LotProcessing.json_id."))
    return rows


def _not_mapped_rows(record: dict[str, Any], reason: str) -> list[dict[str, Any]]:
    return [_result_row(record, field, None, None, value, None, "NOT_MAPPED", reason) for field, value in record.items()]


def _result_row(record: dict[str, Any], field: str, table: str | None, column: str | None, expected: Any, actual: Any, status: str, reason: str | None) -> dict[str, Any]:
    return {
        "json_id": record.get("ID"),
        "asset_type": record.get("asset_type"),
        "field": field,
        "table": table,
        "column": column,
        "expected": expected,
        "actual": actual,
        "status": status,
        "reason": reason,
    }


def _actual_alias(table: str, column: str) -> str:
    return f"{table}__{column}"


def _identifier_key(value: str) -> str:
    return "".join(char for char in value.lower() if char.isalnum())

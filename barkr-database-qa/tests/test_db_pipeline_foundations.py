import json
import re
from pathlib import Path

import pytest

from src.input_validator import InputValidationError, load_and_validate_input_file
from src.schema_initializer import SchemaInitializationError, ensure_barkr_schema
from src import db_pipeline, db_verifier, main as main_module
from src.schema_manifest import (
    ALL_BARKR_TABLES,
    EXPECTED_TABLE_COUNT,
    calculate_schema_coverage,
    required_tables_for_asset_types,
    validate_manifest,
)
from src import local_loader


# verified-barkr-database.sql still links these feature tables to the legacy AuctionLot
# (auction_lot_id). The unified development schema that the SOT gate and the push loaders
# use (sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql) has the listing link, and the
# loaders write it, so the mappings are checked against that schema for these columns only.
# Remove an entry once the verified dump has the column; _assert_mapped_columns_exist fails then.
COLUMNS_NEWER_THAN_VERIFIED_DDL = {
    ("JetFeatures", "asset_listing_id"),
    ("MemorabiliaFeatures", "asset_listing_id"),
    ("MemorabiliaFeatures", "memorabilia_type_id"),
}
UNIFIED_DDL_PATH = Path(__file__).resolve().parents[2] / "sot_checker" / "SOT_Guidelines" / "barkr-unified-db-dev.sql"


def _ddl_has_column(ddl, table, column):
    table_match = re.search(
        rf'^CREATE TABLE public\."{re.escape(table)}" \((.*?)^\);',
        ddl,
        flags=re.MULTILINE | re.DOTALL,
    )
    return bool(table_match) and bool(
        re.search(rf'^\s+"?{re.escape(column)}"?\s+', table_match.group(1), flags=re.MULTILINE)
    )


def _assert_mapped_columns_exist(rules, verified_ddl, label):
    unified_ddl = UNIFIED_DDL_PATH.read_text(encoding="utf-8")
    for mapping in rules["mappings"]:
        table, column = mapping["db_table"], mapping["db_column"]
        if (table, column) in COLUMNS_NEWER_THAN_VERIFIED_DDL:
            assert not _ddl_has_column(verified_ddl, table, column), (
                f"verified-barkr-database.sql now has {table}.{column}; remove it from COLUMNS_NEWER_THAN_VERIFIED_DDL"
            )
            assert _ddl_has_column(unified_ddl, table, column), f"Missing mapped {label} column {table}.{column}"
        else:
            assert _ddl_has_column(verified_ddl, table, column), f"Missing mapped {label} column {table}.{column}"


@pytest.mark.parametrize("asset", ["artwork", "card", "car", "gpu", "jet", "jewelry", "memorabilia", "watch"])
def test_mapping_count_matches_the_mappings(asset):
    rules = json.loads(
        (Path(__file__).resolve().parents[1] / "config" / "sot_feature_rules" / f"{asset}.json").read_text(encoding="utf-8")
    )
    assert rules["mapping_count"] == len(rules["mappings"])
    assert rules["feature_count"] == len(rules["features"])


def test_currency_code_is_normalized_to_uppercase_for_cloud_sql():
    assert local_loader._currency_code("gbp") == "GBP"
    assert local_loader._currency_code(" USD ") == "USD"
    assert local_loader._currency_code(None) is None


class FakeCursor:
    def __init__(self, tables):
        self.tables = tables

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, *_args, **_kwargs):
        return None

    def fetchall(self):
        return [(table,) for table in self.tables]


class FakeConnection:
    def __init__(self, tables):
        self.tables = tables

    def cursor(self):
        return FakeCursor(self.tables)


def test_schema_manifest_contains_exactly_82_unique_tables():
    validate_manifest()

    assert len(ALL_BARKR_TABLES) == EXPECTED_TABLE_COUNT
    assert len(set(ALL_BARKR_TABLES)) == EXPECTED_TABLE_COUNT


def test_development_schema_requires_only_present_asset_tables():
    required = required_tables_for_asset_types({"artwork"}, require_full_schema=False)

    # Every asset now uses the generalized listing path (SaleEvent -> AssetListing),
    # not the legacy AuctionSale/AuctionLot/LotProcessing tables.
    assert "AssetListing" in required
    assert "AssetProcessing" in required
    assert "AuctionLot" not in required
    assert "ArtworkFeatures" in required
    assert "WatchFeatures" not in required
    assert len(required) == 16


def test_development_schema_requires_six_watch_specific_tables():
    required = required_tables_for_asset_types({"watch"}, require_full_schema=False)

    # Every asset now uses the generalized listing path (SaleEvent -> AssetListing),
    # not the legacy AuctionSale/AuctionLot/LotProcessing tables.
    assert "AssetListing" in required
    assert "AssetProcessing" in required
    assert "AuctionLot" not in required
    assert "WatchFeatures" in required
    assert "WatchBrandModel" in required
    assert "WatchCaseMaterial" in required
    assert "WatchBandMaterial" in required
    assert "WatchDialColor" in required
    assert "WatchGoldType" in required
    assert "WatchCaseSize" not in required
    assert "WatchMovementType" not in required
    assert len(required) == 16


def test_development_schema_requires_all_jet_tables():
    required = required_tables_for_asset_types({"jet"}, require_full_schema=False)

    assert set(
        (
            "JetCountry",
            "JetEngine",
            "JetFeatures",
            "JetMakeModel",
            "JetType",
            "JetUsage",
            "VREFRating",
        )
    ).issubset(required)
    assert len(required) == 17


def test_development_schema_requires_all_jewelry_tables():
    required = required_tables_for_asset_types({"jewelry"}, require_full_schema=False)

    assert set(
        (
            "JewelryBrand",
            "JewelryCollection",
            "JewelryCountry",
            "JewelryDiamond",
            "JewelryEnamel",
            "JewelryFeatures",
            "JewelryGemstone",
            "JewelryModel",
            "JewelryPearl",
            "JewelryPrimary",
        )
    ).issubset(required)
    assert len(required) == 20


def test_development_schema_requires_all_memorabilia_tables():
    required = required_tables_for_asset_types({"memorabilia"}, require_full_schema=False)

    assert "MemorabiliaFeatures" in required
    assert "MemorabiliaSportFeatures" in required
    assert "MemorabiliaAutomotiveFeature" in required
    assert "MemorabiliaPopCultureFeatures" in required
    assert "MemorabiliaLeagueTeam" in required
    assert "MemorabiliaSeriesRace" in required
    assert len(required) == 34


def test_full_schema_requires_all_manifest_tables():
    required = required_tables_for_asset_types({"artwork"}, require_full_schema=True)

    assert required == ALL_BARKR_TABLES


def test_schema_coverage_requires_verified_table_names():
    coverage = calculate_schema_coverage({"auctionlot", "artwork_features"}, ("AuctionLot", "ArtworkFeatures", "WatchFeatures"))

    assert coverage.existing_tables == ()
    assert coverage.missing_tables == ("AuctionLot", "ArtworkFeatures", "WatchFeatures")


def test_schema_coverage_does_not_treat_local_lowercase_table_as_cloud_schema():
    coverage = calculate_schema_coverage({"lot_processing"}, ("LotProcessing",))

    assert coverage.existing_tables == ()
    assert coverage.missing_tables == ("LotProcessing",)


def test_missing_authoritative_ddl_blocks_schema_creation_once(tmp_path: Path):
    conn = FakeConnection(["AuctionLot"])

    with pytest.raises(SchemaInitializationError) as excinfo:
        ensure_barkr_schema(conn, tmp_path, ("AuctionLot", "ArtworkFeatures"), logger=_NullLogger())

    message = str(excinfo.value)
    assert "verified-barkr-database.sql" in message
    assert str(tmp_path / "verified-barkr-database.sql") in message
    assert "No schema was invented" in message


def test_input_validation_uses_asset_type_not_filename(tmp_path: Path):
    path = tmp_path / "random_name.json"
    path.write_text(json.dumps([{"ID": "record-1", "asset_type": "  artwork  "}]), encoding="utf-8")

    batch = load_and_validate_input_file(path)

    assert batch.asset_type_counts == {"Artwork": 1}
    assert batch.records[0]["asset_type"] == "Artwork"


def test_input_validation_canonicalizes_jet(tmp_path: Path):
    path = tmp_path / "aircraft.json"
    path.write_text(
        json.dumps(
            [
                {
                    "ID": "jet-record-1",
                    "asset_type": " jet ",
                    "jet_type": "Light Jet",
                    "manufacturer_year": 2020,
                    "specifications_parts": "Wingspan: 47 ft",
                    "engine_model": "FJ44",
                    "engine_manufacturer": "Williams",
                    "engine_maintenance_programs": "TAP Blue",
                    "certifications_inspections": "FAR 91",
                }
            ]
        ),
        encoding="utf-8",
    )

    batch = load_and_validate_input_file(path)

    assert batch.asset_type_counts == {"Jet": 1}
    assert batch.records[0]["asset_type"] == "Jet"
    assert batch.records[0]["type"] == "Light Jet"
    assert batch.records[0]["manufacture_year"] == 2020
    assert batch.records[0]["specifications_and_parts"] == "Wingspan: 47 ft"
    assert batch.records[0]["engine_model_and_manufacturer"] == "FJ44 / Williams"
    assert batch.records[0]["engine_maintenance_and_programs"] == "TAP Blue"
    assert batch.records[0]["certifications_and_inspections"] == "FAR 91"


def test_input_validation_flattens_current_jewelry_sot_composites(tmp_path: Path):
    path = tmp_path / "jewelry.json"
    path.write_text(
        json.dumps(
            [
                {
                    "ID": "jewelry-record-1",
                    "asset_type": "Jewelry",
                    "brand_and_model_identifiers": {
                        "brand": "Cartier",
                        "collection": "Love",
                        "model": "Bracelet",
                        "reference": "B6035517",
                    },
                    "primary_metal_specification": {
                        "metal_type": "Gold",
                        "purity": "18K",
                        "color": "Yellow",
                    },
                    "primary_gemstone_specification": {
                        "type": "Sapphire",
                        "carat": 2.1,
                        "shape": "Oval",
                        "color": "Royal blue",
                        "clarity": "Eye-clean",
                        "measurements_mm": "8.2 x 6.4 x 4.1",
                    },
                    "diamond_set_specification": json.dumps(
                        {
                            "carat": 2.0,
                            "cut_type": "Pear brilliant-cut",
                            "fluorescence": "medium",
                            "mounted": 1,
                        }
                    ),
                    "pearl_specification": {
                        "type": "Akoya",
                        "diameter_mm": 7.5,
                        "count": 1,
                        "color": "white",
                        "luster": "high",
                    },
                    "design_style_and_motif": ["Art Deco", "floral"],
                    "enamel_color": ["Black", "Emerald green"],
                    "inclusions_and_certification": {
                        "lab": "GIA",
                        "report_number": "1234567890",
                        "inclusions_note": "feather",
                    },
                }
            ]
        ),
        encoding="utf-8",
    )

    record = load_and_validate_input_file(path).records[0]

    assert record["brand_identifier"] == "Cartier"
    assert record["collection_identifier"] == "Love"
    assert record["model_identifier"] == "Bracelet"
    assert record["reference_identifier"] == "B6035517"
    assert record["primary_metal_type"] == "Gold"
    assert record["gemstone_type"] == "Sapphire"
    assert record["gemstone_measurements"] == "8.2 x 6.4 x 4.1"
    assert record["diamond_carat"] == 2.0
    assert record["diamond_flouresence"] == "medium"
    assert record["diamond_mounted"] == 1
    assert record["pearl_type"] == "Akoya"
    assert record["pearl_count"] == 1
    assert record["design_style"] == "Art Deco"
    assert record["design_motif"] == "floral"
    assert record["enamel_primary_color"] == "Black"
    assert record["enamel_secondary_color"] == "Emerald green"
    assert record["lab"] == "GIA"
    assert record["report_number"] == "1234567890"
    assert record["inclusions_note"] == "feather"


def test_jet_rules_match_workbooks_and_verified_schema():
    project_root = Path(__file__).resolve().parents[1]
    rules = json.loads((project_root / "config" / "sot_feature_rules" / "jet.json").read_text(encoding="utf-8"))
    ddl = (project_root / "verified-barkr-database.sql").read_text(encoding="utf-8")

    assert rules["source_workbook"] == "jet.xlsx"
    assert rules["source_sheet"] == "Jet_Features"
    assert rules["process_workbook"] == "jet process.xlsx"
    assert rules["process_sheet"] == "Jet"
    assert rules["feature_count"] == 46
    assert rules["mapping_count"] == len(rules["mappings"]) == 81
    assert rules["features"]["make"]["sample"] == "LAKE TURBO RENEGADE LA-270"
    assert rules["features"]["sale_id"]["missing_value"] == {"allowed": False, "representation": "null"}
    assert rules["features"]["serial_number"]["missing_value"] == {"allowed": True, "representation": "null_or_omitted"}
    assert rules["features"]["exterior_condition"]["db_column"] == "exterior_configuration"

    _assert_mapped_columns_exist(rules, ddl, "Jet")


def test_jewelry_rules_match_current_workbooks_and_verified_schema():
    project_root = Path(__file__).resolve().parents[1]
    rules = json.loads((project_root / "config" / "sot_feature_rules" / "jewelry.json").read_text(encoding="utf-8"))
    ddl = (project_root / "verified-barkr-database.sql").read_text(encoding="utf-8")

    assert rules["source_workbook"] == "Jewelry (1).xlsx"
    assert rules["source_sheet"] == "Jewelry_Features"
    assert rules["process_workbook"] == "Jewelry (2).xlsx"
    assert rules["process_sheet"] == "JewelryV2"
    assert rules["feature_count"] == 70
    assert rules["mapping_count"] == 116
    assert len(rules["mappings"]) == 116

    for field in (
        "product_name",
        "brand_identifier",
        "model_identifier",
        "primary_metal_type",
        "gemstone_type",
        "diamond_type",
        "pearl_type",
        "design_style",
        "design_motif",
        "enamel_primary_color",
        "inclusions_note",
    ):
        assert rules["features"][field]["nullable"] is True
        assert rules["features"][field]["missing_value"] == {
            "allowed": True,
            "representation": "null_or_omitted",
        }

    # The approved JSON spelling is diamond_floresence; it maps to the DB fluorescence column.
    fluorescence = rules["features"]["diamond_floresence"]
    assert fluorescence["json_key"] == "diamond_floresence"
    assert fluorescence["db_table"] == "JewelryDiamond"
    assert fluorescence["db_column"] == "diamond_fluorescence"

    for mapping in rules["mappings"]:
        table = mapping["db_table"]
        column = mapping["db_column"]
        table_match = re.search(
            rf'^CREATE TABLE public\."{re.escape(table)}" \((.*?)^\);',
            ddl,
            flags=re.MULTILINE | re.DOTALL,
        )
        assert table_match, f"Missing mapped Jewelry table {table}"
        assert re.search(rf'^\s+"?{re.escape(column)}"?\s+', table_match.group(1), flags=re.MULTILINE), (
            f"Missing mapped Jewelry column {table}.{column}"
        )


def test_jet_foreign_key_relationships_are_explicit_and_complete():
    assert db_verifier.ASSET_LOOKUP_RELATIONSHIPS["jet"] == {
        "JetMakeModel": ("JetFeatures", "make_model_id", "make_model_id", ("make", "model", "sub_model")),
        "JetType": ("JetFeatures", "type_id", "type_id", ("type",)),
        "JetEngine": (
            "JetFeatures",
            "engine_id",
            "engine_id",
            ("engine_model_and_manufacturer", "engine_maintenance_and_programs"),
        ),
        "JetCountry": (
            "JetFeatures",
            "country_of_registration_id",
            "country_of_registration_id",
            ("country_of_registration",),
        ),
        "VREFRating": (
            "JetFeatures",
            "vref_demand_rating_id",
            "vref_demand_rating_id",
            ("vref_demand_rating",),
        ),
        "JetUsage": ("JetFeatures", "usage_id", "usage_id", ("usage",)),
    }


def test_jewelry_foreign_key_relationships_are_explicit_and_complete():
    assert db_verifier.ASSET_LOOKUP_RELATIONSHIPS["jewelry"] == {
        "JewelryBrand": (
            "JewelryFeatures",
            "brand_identifier_id",
            "brand_identifier_id",
            ("brand_identifier",),
        ),
        "JewelryModel": (
            "JewelryFeatures",
            "model_identifier_id",
            "model_identifier_id",
            ("model_identifier",),
        ),
        "JewelryCollection": (
            "JewelryFeatures",
            "collection_identifier_id",
            "collection_identifier_id",
            ("collection_identifier",),
        ),
        "JewelryPrimary": (
            "JewelryFeatures",
            "primary_id",
            "primary_id",
            ("primary_metal_type", "primary_purity", "primary_color"),
        ),
        "JewelryGemstone": (
            "JewelryFeatures",
            "gemstone_id",
            "gemstone_id",
            ("gemstone_type", "gemstone_carat", "gemstone_shape", "gemstone_color", "gemstone_clarity"),
        ),
        "JewelryDiamond": (
            "JewelryFeatures",
            "diamond_id",
            "diamond_id",
            (
                "diamond_type",
                "diamond_carat",
                "diamond_color",
                "diamond_fancy_color",
                "diamond_clarity",
                "diamond_cut_type",
                "diamond_cut_grade",
                "diamond_brand",
                "diamond_certification",
                "diamond_certificate",
                "diamond_potential",
                "diamond_source",
                "diamond_mounting",
                "diamond_polish",
                "diamond_symmetry",
                "diamond_fluorescence",
            ),
        ),
        "JewelryPearl": (
            "JewelryFeatures",
            "pearl_id",
            "pearl_id",
            ("pearl_type", "pearl_diameter", "pearl_color", "pearl_luster"),
        ),
        "JewelryEnamel": (
            "JewelryFeatures",
            "enamel_id",
            "enamel_id",
            ("enamel_primary_color", "enamel_secondary_color"),
        ),
        "JewelryCountry": (
            "JewelryFeatures",
            "country_id",
            "country_id",
            ("country_of_origin",),
        ),
    }


def test_memorabilia_rules_match_workbooks_and_verified_schema():
    project_root = Path(__file__).resolve().parents[1]
    rules = json.loads((project_root / "config" / "sot_feature_rules" / "memorabilia.json").read_text(encoding="utf-8"))
    ddl = (project_root / "verified-barkr-database.sql").read_text(encoding="utf-8")

    assert rules["source_workbook"] == "Memorabilia.xlsx"
    assert rules["source_sheet"] == "Memorabilia_Features"
    assert rules["process_workbook"] == "Memorabili_process.xlsx"
    assert rules["process_sheet"] == "Memorabilia"
    assert rules["mapping_count"] == len(rules["mappings"]) == 120
    assert rules["features"]["memorabilia_type"]["allowed_values"] == ["Sports", "Automotive", "Pop Culture"]

    assert not [mapping for mapping in rules["mappings"] if mapping.get("qa_excluded")]
    type_mappings = [mapping for mapping in rules["mappings"] if mapping["json_key"] == "memorabilia_type"]
    assert [(mapping["db_table"], mapping["db_column"]) for mapping in type_mappings] == [
        ("MemorabiliaType", "memorabilia_type")
    ]

    _assert_mapped_columns_exist(rules, ddl, "Memorabilia")

    corrected = {
        (mapping["db_table"], mapping["db_column"]): mapping
        for mapping in rules["mappings"]
        if mapping.get("schema_override_reason")
    }
    assert set(corrected) == {
        ("MemorabiliaCondition", "condition"),
        ("MemorabiliaPlayer", "player"),
        ("MemorabiliaFranchise", "franchise"),
    }
    assert all(mapping["db_data_type"] == "character varying(255)" for mapping in corrected.values())

    nullable_fields = {
        "ah_low_estimate",
        "ah_high_estimate",
        "ah_bp_price",
        "ah_low_estimate_usd",
        "ah_high_estimate_usd",
        "ah_bp_price_usd",
        "ah_price",
        "ah_price_usd",
        "release_year",
    }
    for field in nullable_fields:
        feature = rules["features"][field]
        assert feature["db_nullable"] is True
        assert feature["nullable"] is True
        assert feature["missing_value"]["allowed"] is True
        assert "required_value" not in feature["rules"]
        assert all(
            "required" not in mapping["rules"]
            for mapping in rules["mappings"]
            if mapping.get("json_key") == field
        )


def test_input_validation_rejects_duplicate_ids(tmp_path: Path):
    path = tmp_path / "batch.json"
    path.write_text(
        json.dumps(
            [
                {"ID": "record-1", "asset_type": "Artwork"},
                {"ID": "record-1", "asset_type": "Jewelry"},
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(InputValidationError, match="duplicate JSON ID"):
        load_and_validate_input_file(path)


def test_input_validation_rejects_missing_id(tmp_path: Path):
    path = tmp_path / "batch.json"
    path.write_text(json.dumps([{"asset_type": "Artwork"}]), encoding="utf-8")

    with pytest.raises(InputValidationError, match="missing required ID"):
        load_and_validate_input_file(path)


def test_input_validation_rejects_unsupported_asset_type(tmp_path: Path):
    path = tmp_path / "batch.json"
    path.write_text(json.dumps([{"ID": "record-1", "asset_type": "Book"}]), encoding="utf-8")

    with pytest.raises(InputValidationError, match="unsupported asset_type"):
        load_and_validate_input_file(path)


def test_watch_loader_uses_workbook_listing_path(monkeypatch):
    calls = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, params=()):
            if "pg_advisory_xact_lock" in query:
                calls.append(("advisory_lock", params[0]))

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(local_loader, "load_watch", lambda _cur, record: calls.append(("watch_listing", record["ID"])))
    monkeypatch.setattr(local_loader, "_lookup_sale", lambda *_args, **_kwargs: pytest.fail("Legacy auction path used"))

    local_loader._load_record(
        Connection(),
        {
            "ID": "json-1",
            "asset_type": "Watch",
            "auction_house": "House",
            "currency": "USD",
        },
    )

    assert calls == [("watch_listing", "json-1")]


def test_jewelry_loader_uses_workbook_listing_path(monkeypatch):
    calls = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, params=()):
            if "pg_advisory_xact_lock" in query:
                calls.append(("advisory_lock", params[0]))

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(local_loader, "load_jewelry", lambda _cur, record: calls.append(("jewelry_listing", record["ID"])))
    monkeypatch.setattr(local_loader, "_lookup_sale", lambda *_args: pytest.fail("Jewelry must not enter the legacy auction path"))

    local_loader._load_record(
        Connection(),
        {"ID": "jewelry-json-1", "asset_type": "Jewelry", "auction_house": "House", "currency": "USD"},
    )

    assert calls == [("jewelry_listing", "jewelry-json-1")]


def test_jet_loader_anchors_features_and_lot_processing_to_same_auction_lot(monkeypatch):
    calls = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, params=()):
            if "pg_advisory_xact_lock" in query:
                calls.append(("advisory_lock", params[0]))

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(local_loader.uuid, "uuid4", lambda: "auction-lot-jet-1")
    monkeypatch.setattr(local_loader, "_select_one", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(local_loader, "_lookup_bigint", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(local_loader, "_lookup_sale", lambda *_args, **_kwargs: "auction-sale-jet-1")
    monkeypatch.setattr(local_loader, "_upsert_auction_lot", lambda _cur, lot_id, sale_id, _record: calls.append(("auction_lot", lot_id, sale_id)))
    monkeypatch.setattr(local_loader, "_upsert_lot_processing", lambda _cur, json_id, lot_id, _record: calls.append(("lot_processing", json_id, lot_id)))
    monkeypatch.setattr(local_loader, "_upsert_jet", lambda _cur, lot_id, _record: calls.append(("jet_features", lot_id)))

    local_loader._load_record(
        Connection(),
        {"ID": "jet-json-1", "asset_type": "Jet", "auction_house": "House", "currency": "USD"},
    )

    assert calls == [
        ("advisory_lock", "jet-json-1"),
        ("auction_lot", "auction-lot-jet-1", "auction-sale-jet-1"),
        ("jet_features", "auction-lot-jet-1"),
        ("lot_processing", "jet-json-1", "auction-lot-jet-1"),
    ]


def test_memorabilia_loader_anchors_features_and_lot_processing_to_same_auction_lot(monkeypatch):
    calls = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, params=()):
            if "pg_advisory_xact_lock" in query:
                calls.append(("advisory_lock", params[0]))

    class Connection:
        def cursor(self):
            return Cursor()

    monkeypatch.setattr(local_loader.uuid, "uuid4", lambda: "auction-lot-mem-1")
    monkeypatch.setattr(local_loader, "_select_one", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(local_loader, "_lookup_bigint", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(local_loader, "_lookup_sale", lambda *_args, **_kwargs: "auction-sale-mem-1")
    monkeypatch.setattr(local_loader, "_upsert_auction_lot", lambda _cur, lot_id, sale_id, _record: calls.append(("auction_lot", lot_id, sale_id)))
    monkeypatch.setattr(local_loader, "_upsert_lot_processing", lambda _cur, json_id, lot_id, _record: calls.append(("lot_processing", json_id, lot_id)))
    monkeypatch.setattr(local_loader, "_upsert_memorabilia", lambda _cur, lot_id, _record: calls.append(("memorabilia_features", lot_id)))

    local_loader._load_record(
        Connection(),
        {"ID": "mem-json-1", "asset_type": "Memorabilia", "auction_house": "House", "currency": "USD"},
    )

    assert calls == [
        ("advisory_lock", "mem-json-1"),
        ("auction_lot", "auction-lot-mem-1", "auction-sale-mem-1"),
        ("memorabilia_features", "auction-lot-mem-1"),
        ("lot_processing", "mem-json-1", "auction-lot-mem-1"),
    ]


def test_memorabilia_loader_writes_all_three_subtype_branches_before_root(monkeypatch):
    inserts = []

    class Cursor:
        def execute(self, query, params=()):
            match = re.search(r'INSERT INTO "([^"]+)"', query)
            if match:
                inserts.append((match.group(1), params))

    monkeypatch.setattr(local_loader, "_lookup_bigint", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(local_loader, "_select_one", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(local_loader, "_next_bigint", lambda *_args, **_kwargs: 10)

    local_loader._upsert_memorabilia(
        Cursor(),
        "lot-mem-1",
        {
            "personality": "Athlete",
            "authentication": "PSA",
            "condition": "Excellent",
            "materials": "Cardboard",
            "manufacturer": "Topps",
            "sponsor_logos": "Nike",
            "sport": "Baseball",
            "league": "MLB",
            "team": "Yankees",
            "player": "Babe Ruth",
            "game_used": True,
            "rookie_item": False,
            "driver": "N/A",
            "series": "N/A",
            "race_event": "N/A",
            "vehicle_model": "N/A",
            "auto_memorabilia_type": "N/A",
            "race_used": False,
            "franchise": "N/A",
            "character": "N/A",
            "actor_or_creator": "N/A",
            "media_type": "N/A",
            "publisher_or_studio": "N/A",
            "genre": "N/A",
            "prop_used": False,
            "autographed": True,
            "limited_edition": False,
            "year_of_issuance": 1933,
        },
    )

    assert [table for table, _params in inserts] == [
        "MemorabiliaSportFeatures",
        "MemorabiliaAutomotiveFeature",
        "MemorabiliaPopCultureFeatures",
        "MemorabiliaFeatures",
    ]


def test_jet_loader_uses_exact_workbook_conversions():
    assert local_loader._required_integer(1987, "manufacture_year") == 1987
    assert local_loader._decimal_text(8450.0) == "8450"
    assert local_loader._required_decimal_text(1150.0, "apu_time") == "1150"
    assert local_loader._required_native_bool(False, "log_book") is False
    with pytest.raises(ValueError, match="integral"):
        local_loader._required_integer(1987.5, "manufacture_year")
    with pytest.raises(ValueError, match="native JSON"):
        local_loader._required_native_bool("false", "log_book")
    with pytest.raises(ValueError, match="non-finite"):
        local_loader._decimal_text("Infinity")
    with pytest.raises(ValueError, match="required"):
        local_loader._required_decimal_text(None, "airframe_time")
    assert local_loader._optional_integer(None, "manufacture_year") is None


def test_jet_loader_accepts_aircraft_post_nulls_and_uses_unknown_fk_rows(monkeypatch):
    lookup_values = []
    inserted = []

    class Cursor:
        def execute(self, query, params=()):
            if 'INSERT INTO "JetFeatures"' in query:
                inserted.append(params)

    def fake_lookup(_cur, table, _id_column, _where_sql, _params, values):
        lookup_values.append((table, values))
        return 1

    monkeypatch.setattr(local_loader, "_lookup_bigint", fake_lookup)
    monkeypatch.setattr(local_loader, "_select_one", lambda *_args: None)
    monkeypatch.setattr(local_loader, "_next_bigint", lambda *_args: 1)

    local_loader._upsert_jet(
        Cursor(),
        "lot-jet-1",
        {
            "make": "Cessna",
            "model": "Citation M2",
            "sub_model": "N/A",
            "type": None,
            "manufacture_year": None,
            "age": 5,
            "delivery_year": None,
            "total_aircraft_built": 403,
            "current_operational_aircraft": 403,
            "engine_model_and_manufacturer": None,
            "engine_maintenance_and_programs": None,
            "country_of_registration": "",
            "vref_demand_rating": "N/A",
            "usage": "Private",
            "airframe_time": None,
            "apu_time": 0,
            "log_book": False,
            "exterior_condition": "N/A",
        },
    )

    assert ('"JetType"', {"type": "Unknown"}) in lookup_values
    assert (
        '"JetEngine"',
        {"engine_model_and_manufacturer": "Unknown", "engine_maintenance_and_programs": "Unknown"},
    ) in lookup_values
    assert ('"JetCountry"', {"country_of_registration": "Unknown"}) in lookup_values
    assert len(inserted) == 1
    assert inserted[0][4] is None  # manufacture_year
    assert inserted[0][6] is None  # delivery_year
    assert inserted[0][15] is None  # airframe_time


def test_watch_loader_treats_nan_as_null():
    assert local_loader._int("nan") is None
    assert local_loader._float("nan") is None
    assert local_loader._decimal("nan") is None
    assert local_loader._text("nan") is None


def test_watch_readback_verifier_is_mapped(monkeypatch):
    record = {"ID": "json-1", "asset_type": "Watch", "ref_no": "ABC-123", "year_manufactured": "nan"}
    batch = type("Batch", (), {"records": (record,)})()

    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: {})
    monkeypatch.setattr(db_verifier, "_column_map", lambda _conn: {})
    monkeypatch.setattr(
        db_verifier,
        "_load_asset_mappings",
        lambda _asset_type: [
            {
                "json_key": "ref_no",
                "db_table": "WatchFeatures",
                "db_column": "reference_number",
                "db_column_normalized": "reference_number",
                "db_data_type": "character varying",
            },
            {
                "json_key": "year_manufactured",
                "db_table": "WatchFeatures",
                "db_column": "year_manufactured",
                "db_column_normalized": "year_manufactured",
                "db_data_type": "integer",
            },
        ],
    )
    monkeypatch.setattr(
        db_verifier,
        "_fetch_watch_record",
        lambda *_args: {
            db_verifier._actual_alias("WatchFeatures", "reference_number"): "ABC-123",
            db_verifier._actual_alias("WatchFeatures", "year_manufactured"): None,
        },
    )

    summary = db_verifier.verify_batches(object(), [batch])

    assert summary.records_found == 1
    assert [row["status"] for row in summary.rows] == ["PASS", "PASS"]
    assert all(row["table"] == "WatchFeatures" for row in summary.rows)


def test_artwork_null_unit_required_schema_fallback_is_pass(monkeypatch):
    record = {"ID": "json-1", "asset_type": "Artwork", "unit": None}
    batch = type("Batch", (), {"records": (record,)})()

    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: {})
    monkeypatch.setattr(db_verifier, "_column_map", lambda _conn: {})
    monkeypatch.setattr(
        db_verifier,
        "_load_asset_mappings",
        lambda _asset_type: [
            {
                "json_key": "unit",
                "db_table": "ArtworkUnit",
                "db_column": "unit",
                "db_column_normalized": "unit",
                "db_data_type": "character varying",
            }
        ],
    )
    monkeypatch.setattr(
        db_verifier,
        "_fetch_artwork_record",
        lambda *_args: {db_verifier._actual_alias("ArtworkUnit", "unit"): "Unknown"},
    )

    summary = db_verifier.verify_batches(object(), [batch])

    assert summary.records_found == 1
    assert len(summary.rows) == 1
    assert summary.rows[0]["status"] == "PASS"
    assert "Cloud SQL requires this FK" in summary.rows[0]["reason"]


def test_verification_summary_lists_parameterized_queries_for_its_source_file(monkeypatch):
    record = {"ID": "json-1", "asset_type": "Artwork", "unit": "cm"}
    batch = type("Batch", (), {"path": Path("artwork.json"), "records": (record,)})()

    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: {})
    monkeypatch.setattr(db_verifier, "_column_map", lambda _conn: {})
    monkeypatch.setattr(
        db_verifier,
        "_load_asset_mappings",
        lambda _asset_type: [
            {
                "json_key": "unit",
                "db_table": "ArtworkUnit",
                "db_column": "unit",
                "db_column_normalized": "unit",
                "db_data_type": "character varying",
            }
        ],
    )
    monkeypatch.setattr(
        db_verifier,
        "_fetch_artwork_record",
        lambda *_args: db_verifier.RecordFetch(
            record={db_verifier._actual_alias("ArtworkUnit", "unit"): "cm"},
            query='SELECT * FROM "LotProcessing" WHERE json_id = %s LIMIT 1',
        ),
    )

    summary = db_verifier.verify_batches(object(), [batch])

    assert summary.queries == [
        {
            "query_id": "artwork_record_readback",
            "asset_type": "Artwork",
            "purpose": "Fetch the loaded database record for post-push field verification.",
            "tables_queried": ["LotProcessing"],
            "sql": 'SELECT\n  *\nFROM "LotProcessing"\nWHERE json_id = %s\nLIMIT 1;',
            "parameters": [{"position": 1, "name": "json_id", "placeholder": "%s"}],
            "executions": [{"sequence": 1, "parameters": {"json_id": "json-1"}}],
            "execution_count": 1,
            "source_file": "artwork.json",
        }
    ]


def test_report_writer_creates_a_dedicated_verification_query_list(tmp_path, monkeypatch):
    queries = [
        {
            "query_id": "artwork_record_readback",
            "asset_type": "Artwork",
            "tables_queried": ["LotProcessing"],
            "sql": 'SELECT * FROM "LotProcessing" WHERE json_id = %s LIMIT 1',
            "parameters": [{"position": 1, "name": "json_id", "placeholder": "%s"}],
            "executions": [{"sequence": 1, "parameters": {"json_id": "json-1"}}],
            "execution_count": 1,
        }
    ]
    monkeypatch.setattr(db_pipeline, "write_notification_summary", lambda *_args: tmp_path / "notification.json")

    db_pipeline._write_report_files(
        tmp_path,
        "artwork",
        [
            {
                "json_id": "json-1",
                "asset_type": "Artwork",
                "field": "unit",
                "table": "ArtworkUnit",
                "column": "unit",
                "expected": "cm",
                "actual": "cm",
                "status": "PASS",
                "reason": None,
            }
        ],
        {
            "input_file": "artwork.json",
            "verification_queries": queries,
            "asset_type_counts": {"Artwork": 1},
        },
    )

    query_report = tmp_path / "artwork_verification_queries.json"
    report = json.loads(query_report.read_text(encoding="utf-8"))
    assert report["query_templates"][0]["query_id"] == "artwork_record_readback"
    assert report["record_checks"] == [
        {
            "sequence": 1,
            "json_id": "json-1",
            "query": {
                "query_id": "artwork_record_readback",
                "parameters": {"json_id": "json-1"},
            },
            "expected_result": {"unit": "cm"},
            "actual_result": {"unit": "cm"},
            "comparison": {
                "status": "PASS",
                "fields_checked": 1,
                "passed": 1,
                "failed": 0,
                "status_counts": {"PASS": 1},
            },
        }
    ]
    summary = json.loads((tmp_path / "artwork_summary.json").read_text(encoding="utf-8"))
    assert "verification_queries" not in summary
    assert summary["verification_queries_file"] == query_report.name
    assert summary["unique_query_templates"] == 1
    qa_report = json.loads((tmp_path / "artwork_qa_report.json").read_text(encoding="utf-8"))
    assert isinstance(qa_report, list)
    assert qa_report[0]["field"] == "unit"


def test_jewelry_required_lookup_null_fallback_is_pass(monkeypatch):
    record = {
        "ID": "json-1",
        "asset_type": "Jewelry",
        "brand_identifier": None,
        "pearl_type": None,
    }
    batch = type("Batch", (), {"records": (record,)})()

    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: {})
    monkeypatch.setattr(db_verifier, "_column_map", lambda _conn: {})
    monkeypatch.setattr(
        db_verifier,
        "_load_asset_mappings",
        lambda _asset_type: [
            {
                "json_key": "brand_identifier",
                "db_table": "JewelryBrand",
                "db_column": "brand_identifier",
                "db_column_normalized": "brand_identifier",
                "db_data_type": "text",
            },
            {
                "json_key": "pearl_type",
                "db_table": "JewelryPearl",
                "db_column": "pearl_type",
                "db_column_normalized": "pearl_type",
                "db_data_type": "text",
            },
        ],
    )
    monkeypatch.setattr(
        db_verifier,
        "_fetch_jewelry_record",
        lambda *_args: {
            db_verifier._actual_alias("JewelryBrand", "brand_identifier"): "Unknown",
            db_verifier._actual_alias("JewelryPearl", "pearl_type"): "Unknown",
        },
    )

    summary = db_verifier.verify_batches(object(), [batch])

    assert summary.records_found == 1
    assert [row["status"] for row in summary.rows] == ["PASS", "PASS"]


def test_missing_sale_id_uses_generated_cloud_safe_value(monkeypatch):
    record = {
        "ID": "json-1",
        "asset_type": "Card",
        "sale_id": None,
        "auction_house": "Memory Lane",
        "sale_date": "2022-02-19",
        "auction_title": "Winter Rarities 2022",
        "auction_url": "https://bid.memorylaneinc.com/lots/gallery/",
    }
    batch = type("Batch", (), {"records": (record,)})()
    expected_sale_id = local_loader._generated_sale_id(record)

    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: {})
    monkeypatch.setattr(db_verifier, "_column_map", lambda _conn: {})
    monkeypatch.setattr(
        db_verifier,
        "_load_asset_mappings",
        lambda _asset_type: [
            {
                "json_key": "sale_id",
                "db_table": "AuctionSale",
                "db_column": "json_sale_id",
                "db_column_normalized": "json_sale_id",
                "db_data_type": "character varying",
            }
        ],
    )
    monkeypatch.setattr(
        db_verifier,
        "_fetch_card_record",
        lambda *_args: {db_verifier._actual_alias("AuctionSale", "json_sale_id"): expected_sale_id},
    )

    summary = db_verifier.verify_batches(object(), [batch])

    assert expected_sale_id.startswith("generated:Card:Memory Lane:2022-02-19")
    assert summary.records_found == 1
    assert summary.rows[0]["status"] == "PASS"


def test_card_required_lookup_null_score_fallback_is_pass(monkeypatch):
    record = {
        "ID": "json-1",
        "asset_type": "Card",
        "grading_score": None,
    }
    batch = type("Batch", (), {"records": (record,)})()

    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: {})
    monkeypatch.setattr(db_verifier, "_column_map", lambda _conn: {})
    monkeypatch.setattr(
        db_verifier,
        "_load_asset_mappings",
        lambda _asset_type: [
            {
                "json_key": "grading_score",
                "db_table": "CardGrading",
                "db_column": "score",
                "db_column_normalized": "score",
                "db_data_type": "character varying",
            }
        ],
    )
    monkeypatch.setattr(
        db_verifier,
        "_fetch_card_record",
        lambda *_args: {db_verifier._actual_alias("CardGrading", "score"): "Unknown"},
    )

    summary = db_verifier.verify_batches(object(), [batch])

    assert summary.records_found == 1
    assert summary.rows[0]["status"] == "PASS"


def test_watch_required_lookup_null_fallback_is_pass(monkeypatch):
    record = {
        "ID": "json-1",
        "asset_type": "Watch",
        "model": None,
        "band_material": None,
    }
    batch = type("Batch", (), {"records": (record,)})()

    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: {})
    monkeypatch.setattr(db_verifier, "_column_map", lambda _conn: {})
    monkeypatch.setattr(
        db_verifier,
        "_load_asset_mappings",
        lambda _asset_type: [
            {
                "json_key": "model",
                "db_table": "WatchBrandModel",
                "db_column": "model",
                "db_column_normalized": "model",
                "db_data_type": "character varying",
            },
            {
                "json_key": "band_material",
                "db_table": "WatchBandMaterial",
                "db_column": "band_material",
                "db_column_normalized": "band_material",
                "db_data_type": "character varying",
            },
        ],
    )
    monkeypatch.setattr(
        db_verifier,
        "_fetch_watch_record",
        lambda *_args: {
            db_verifier._actual_alias("WatchBrandModel", "model"): "Unknown",
            db_verifier._actual_alias("WatchBandMaterial", "band_material"): "Unknown",
        },
    )

    summary = db_verifier.verify_batches(object(), [batch])

    assert summary.records_found == 1
    assert [row["status"] for row in summary.rows] == ["PASS", "PASS"]


class _NullLogger:
    def info(self, *_args, **_kwargs):
        return None

    def exception(self, *_args, **_kwargs):
        return None


def _focused_watch_schema():
    # The focused verifier runs only on the generalized listing schema:
    # AssetProcessing -> AssetListing -> SaleEvent, with features keyed by asset_listing_id.
    table_names = {
        "AssetProcessing": "AssetProcessing",
        "AssetListing": "AssetListing",
        "SaleEvent": "SaleEvent",
        "WatchFeatures": "WatchFeatures",
        "WatchBrandModel": "WatchBrandModel",
    }
    column_map = {
        "AssetProcessing": {"lot_process_id", "asset_listing_id", "json_id"},
        "AssetListing": {"asset_listing_id", "sale_event_id"},
        "SaleEvent": {"sale_event_id"},
        "WatchFeatures": {"watch_id", "asset_listing_id", "brand_model_id", "reference_number"},
        "WatchBrandModel": {"brand_model_id", "brand", "model"},
    }
    return table_names, column_map


def test_focused_verifier_emits_sql_fkey_and_resolved_value(monkeypatch, tmp_path):
    record = {
        "ID": "342e0d3e-9c21-4e94-abd3-286dd113bac6",
        "asset_type": "Watch",
        "brand": "Rolex",
        "reference_number": "126610LN",
    }
    batch = type("Batch", (), {"records": (record,), "path": tmp_path / "watch.json"})()
    table_names, column_map = _focused_watch_schema()
    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: table_names)
    monkeypatch.setattr(db_verifier, "_column_map", lambda _conn: column_map)
    monkeypatch.setattr(
        db_verifier,
        "_load_asset_mappings",
        lambda _asset_type: [
            {"json_key": "brand", "db_table": "WatchBrandModel", "db_column_normalized": "brand", "db_data_type": "text"},
            {"json_key": "reference_number", "db_table": "WatchFeatures", "db_column_normalized": "reference_number", "db_data_type": "text"},
        ],
    )

    def fake_select(_conn, sql, _params):
        if 'LEFT JOIN "WatchBrandModel"' in sql:
            return [{
                "foreign_key_value": 20,
                "referenced_record_id": 20,
                "referenced_row": {"brand_model_id": 20, "brand": "Rolex", "model": None},
            }], None
        if 'COUNT(*) AS "duplicate_count"' in sql:
            return [{"duplicate_count": 1}], None
        if 'FROM "AssetProcessing"' in sql:
            return [{"lot_process_id": 1, "asset_listing_id": "listing-1", "json_id": record["ID"]}], None
        if 'FROM "AssetListing"' in sql:
            return [{"asset_listing_id": "listing-1", "sale_event_id": "sale-1"}], None
        if 'FROM "SaleEvent"' in sql:
            return [{"sale_event_id": "sale-1"}], None
        if 'SELECT "watch_id", "asset_listing_id"' in sql:
            return [{"watch_id": 7, "asset_listing_id": "listing-1"}], None
        if 'SELECT * FROM "WatchFeatures"' in sql:
            return [{"watch_id": 7, "asset_listing_id": "listing-1", "reference_number": "126610LN"}], None
        raise AssertionError(sql)

    monkeypatch.setattr(db_verifier, "_run_select", fake_select)
    result = db_verifier.verify_batches(object(), [batch])

    brand = next(row for row in result.rows if row.get("field") == "brand")
    direct = next(row for row in result.rows if row.get("field") == "reference_number")
    assert brand["status"] == "PASS"
    assert brand["sql"].startswith("SELECT src.")
    assert '"' not in brand["sql_readable"]
    assert brand["fkey"] == 20
    assert brand["foreign_key_value"] == 20
    assert brand["value"] == "Rolex"
    assert brand["query_parameters"] == {"asset_listing_id": "listing-1"}
    assert direct["status"] == "PASS"
    assert direct["fkey"] is None
    assert direct["value"] == "126610LN"

    report = db_pipeline._build_query_verification_report(
        {"input_file": "watch.json", "verification_queries": result.queries}, result.rows
    )
    brand_check = next(item for item in report["record_checks"] if item.get("check_id") == brand["check_id"])
    # Report format v2 stores each SQL once in query_templates; record checks reference it by query_id.
    templates = {item["query_id"]: item["sql"] for item in report["query_templates"]}
    assert "sql" not in brand_check["query"]
    assert templates[brand_check["query"]["query_id"]] == brand["sql"]
    assert brand_check["fkey"] == 20
    assert brand_check["value"] == "Rolex"


def test_focused_verifier_skips_fields_when_parent_record_is_missing(monkeypatch, tmp_path):
    record = {"ID": "missing-id", "asset_type": "Watch", "reference_number": "126610LN"}
    batch = type("Batch", (), {"records": (record,), "path": tmp_path / "watch.json"})()
    table_names, column_map = _focused_watch_schema()
    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: table_names)
    monkeypatch.setattr(db_verifier, "_column_map", lambda _conn: column_map)
    monkeypatch.setattr(
        db_verifier,
        "_load_asset_mappings",
        lambda _asset_type: [
            {"json_key": "reference_number", "db_table": "WatchFeatures", "db_column_normalized": "reference_number", "db_data_type": "text"}
        ],
    )
    monkeypatch.setattr(db_verifier, "_run_select", lambda *_args: ([], None))

    result = db_verifier.verify_batches(object(), [batch])

    existence = next(row for row in result.rows if row["check_id"] == "EXISTS-ASSET-PROCESSING")
    field = next(row for row in result.rows if row.get("field") == "reference_number")
    assert result.missing_records == 1
    assert existence["status"] == "MISSING_RECORD"
    assert field["status"] == "SKIPPED_DEPENDENCY_FAILURE"
    assert field["query_executed"] is False
    assert field["sql"] is None


@pytest.mark.parametrize(
    ("query_rows", "query_error", "rules", "expected_status"),
    [
        ([{"foreign_key_value": 10, "referenced_record_id": None, "referenced_row": None}], None, [], "ORPHAN_FOREIGN_KEY"),
        ([{"foreign_key_value": 10, "referenced_record_id": 10, "referenced_row": {"currency_id": 10, "currency_code": "EUR"}}], None, [], "FAIL"),
        ([{"foreign_key_value": None, "referenced_record_id": None, "referenced_row": None}], None, ["required"], "FAIL"),
        ([], "database unavailable", [], "QUERY_ERROR"),
    ],
)
def test_focused_foreign_key_failure_modes(monkeypatch, query_rows, query_error, rules, expected_status):
    mapping = {
        "json_key": "currency",
        "db_table": "Currency",
        "db_column_normalized": "currency_code",
        "db_data_type": "text",
        "rules": rules,
    }
    record = {"ID": "json-1", "asset_type": "Watch", "currency": "USD"}
    context = {"auction_lot": {"asset_listing_id": "listing-1"}}
    monkeypatch.setattr(db_verifier, "_run_select", lambda *_args: (query_rows, query_error))

    row = db_verifier._verify_foreign_key_field(
        object(), "run-1", "watch.json", 1, record, mapping, context,
        {"AssetPrice": "AssetPrice", "Currency": "Currency"},
        {"AssetPrice": {"asset_price_id", "asset_listing_id", "currency_id"}, "Currency": {"currency_id", "currency_code"}},
        db_verifier.COMMON_LOOKUP_RELATIONSHIPS["Currency"], "USD", "FIELD-WATCH-CURRENCY",
        {"json_id": "json-1", "asset_listing_id": "listing-1"},
    )

    assert row["status"] == expected_status
    assert row["sql"]
    assert row["query_parameters"] == {"asset_listing_id": "listing-1"}


def test_jet_make_foreign_key_query_starts_at_jet_features(monkeypatch):
    captured = {}

    def fake_select(_conn, sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return [{
            "foreign_key_value": 12,
            "referenced_record_id": 12,
            "referenced_row": {"make_model_id": 12, "make": "Gulfstream", "model": "G650", "sub_model": None},
        }], None

    monkeypatch.setattr(db_verifier, "_run_select", fake_select)
    row = db_verifier._verify_foreign_key_field(
        object(),
        "run-jet",
        "jet.json",
        1,
        {"ID": "jet-1", "asset_type": "Jet", "make": "Gulfstream"},
        {
            "json_key": "make",
            "db_table": "JetMakeModel",
            "db_column_normalized": "make",
            "db_data_type": "character varying(255)",
            "rules": ["required"],
        },
        {"auction_lot": {"asset_listing_id": "listing-jet-1"}},
        {"JetFeatures": "JetFeatures", "JetMakeModel": "JetMakeModel"},
        {
            "JetFeatures": {"asset_listing_id", "make_model_id"},
            "JetMakeModel": {"make_model_id", "make", "model", "sub_model"},
        },
        db_verifier.ASSET_LOOKUP_RELATIONSHIPS["jet"]["JetMakeModel"],
        "Gulfstream",
        "FIELD-JET-MAKE",
        {"json_id": "jet-1", "asset_listing_id": "listing-jet-1"},
    )

    assert row["status"] == "PASS"
    assert row["source_table"] == "JetFeatures"
    assert row["source_column"] == "make_model_id"
    assert row["referenced_table"] == "JetMakeModel"
    assert row["referenced_column"] == "make_model_id"
    assert row["foreign_key_value"] == 12
    assert row["resolved_value"] == "Gulfstream"
    assert 'FROM "JetFeatures" AS src' in captured["sql"]
    assert 'LEFT JOIN "JetMakeModel" AS ref' in captured["sql"]
    assert captured["params"] == ("listing-jet-1",)


def test_memorabilia_player_query_follows_sport_branch_id(monkeypatch):
    captured = {}

    def fake_select(_conn, sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return [{
            "foreign_key_value": 7,
            "referenced_record_id": 7,
            "referenced_row": {"player_id": 7, "player": "Babe Ruth"},
        }], None

    monkeypatch.setattr(db_verifier, "_run_select", fake_select)
    row = db_verifier._verify_foreign_key_field(
        object(), "run-mem", "memorabilia.json", 1,
        {"ID": "mem-1", "asset_type": "Memorabilia", "player": "Babe Ruth"},
        {
            "json_key": "player",
            "db_table": "MemorabiliaPlayer",
            "db_column_normalized": "player",
            "db_data_type": "character varying(255)",
            "rules": ["required"],
        },
        {"feature": {"sports_feature_id": 41}},
        {
            "MemorabiliaSportFeatures": "MemorabiliaSportFeatures",
            "MemorabiliaPlayer": "MemorabiliaPlayer",
        },
        {
            "MemorabiliaSportFeatures": {"sports_feature_id", "player_id"},
            "MemorabiliaPlayer": {"player_id", "player"},
        },
        db_verifier.ASSET_LOOKUP_RELATIONSHIPS["memorabilia"]["MemorabiliaPlayer"],
        "Babe Ruth", "FIELD-MEMORABILIA-PLAYER", {"json_id": "mem-1"},
    )

    assert row["status"] == "PASS"
    assert row["source_table"] == "MemorabiliaSportFeatures"
    assert row["source_column"] == "player_id"
    assert row["referenced_table"] == "MemorabiliaPlayer"
    assert row["foreign_key_value"] == 7
    assert 'FROM "MemorabiliaSportFeatures" AS src' in captured["sql"]
    assert 'LEFT JOIN "MemorabiliaPlayer" AS ref' in captured["sql"]
    assert captured["params"] == (41,)


def test_memorabilia_null_fallback_is_allowed_only_for_inactive_branch():
    sports_record = {
        "asset_type": "Memorabilia",
        "memorabilia_type": "Sports",
    }

    assert db_verifier._is_required_fallback(
        None,
        "Unknown",
        "MemorabiliaSeriesRace",
        "race_event",
        sports_record,
    )
    assert not db_verifier._is_required_fallback(
        None,
        "Unknown",
        "MemorabiliaPlayer",
        "player",
        sports_record,
    )
    assert not db_verifier._is_required_fallback(
        None,
        "Unknown",
        "MemorabiliaAuthentication",
        "authentication",
        sports_record,
    )


def test_focused_duplicate_check_reports_business_key_query(monkeypatch):
    monkeypatch.setattr(
        db_verifier,
        "_run_select",
        lambda *_args: ([{"currency_code": "USD", "duplicate_count": 2}], None),
    )
    rows = db_verifier._verify_lookup_duplicates(
        object(), "run-1", "watch.json", 1,
        {"ID": "json-1", "asset_type": "Watch"}, "watch",
        [{
            "check_category": "FOREIGN_KEY_RESOLUTION",
            "status": "PASS",
            "referenced_table": "Currency",
            "resolved_column": "currency_code",
            "resolved_value": "USD",
        }],
        {}, {"Currency": "Currency"}, {"Currency": {"currency_id", "currency_code"}},
    )

    assert len(rows) == 1
    assert rows[0]["status"] == "DUPLICATE"
    assert rows[0]["value"] == 2
    assert 'COUNT(*) AS "duplicate_count"' in rows[0]["sql"]


def test_field_comparison_normalizes_numeric_and_timestamp_values():
    assert db_verifier._values_equal("15000.00", 15000, {"db_data_type": "numeric"})
    assert db_verifier._values_equal(
        "2017-05-13", "2017-05-13 00:00:00", {"db_data_type": "timestamp without time zone"}
    )


def test_interactive_menu_selects_google_cloud_watch(monkeypatch, capsys):
    answers = iter(["3", "3"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    assert main_module._prompt_pipeline_selection() == ("google-cloud", "watch")
    output = capsys.readouterr().out
    assert "Select QA mode:" in output
    assert "1. Input JSON QA" in output
    assert "2. Check JSON -> Cloud Database QA" in output
    assert "3. Database QA" in output
    assert "4. Exit" in output
    assert "Select Asset Type:" in output
    assert "4. Jewelry" in output
    assert "9. All" in output


def test_interactive_menu_selects_google_cloud_jet(monkeypatch):
    answers = iter(["3", "5"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    assert main_module._prompt_pipeline_selection() == ("google-cloud", "jet")


def test_interactive_menu_selects_google_cloud_memorabilia(monkeypatch):
    answers = iter(["3", "6"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    assert main_module._prompt_pipeline_selection() == ("google-cloud", "memorabilia")


def test_interactive_menu_selects_google_cloud_jewelry(monkeypatch):
    answers = iter(["3", "4"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    assert main_module._prompt_pipeline_selection() == ("google-cloud", "jewelry")


def test_google_cloud_discovery_uses_database_chain_and_deduplicates(monkeypatch):
    table_names = {
        "AssetProcessing": "AssetProcessing",
        "AssetListing": "AssetListing",
        "SaleEvent": "SaleEvent",
        "AssetType": "AssetType",
    }
    captured = {}
    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: table_names)

    def fake_select(_conn, sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return [
            {"json_id": "id-1", "asset_type": "Watch"},
            {"json_id": "id-1", "asset_type": "Watch"},
        ], None

    monkeypatch.setattr(db_verifier, "_run_select", fake_select)
    records = db_verifier.discover_cloud_records(object(), ("watch",))

    assert records == [{"ID": "id-1", "asset_type": "Watch"}]
    assert 'JOIN "AssetListing"' in captured["sql"]
    assert 'JOIN "SaleEvent"' in captured["sql"]
    assert 'JOIN "AssetType"' in captured["sql"]
    assert captured["params"] == (["watch"],)


def test_google_cloud_discovery_returns_jet_records(monkeypatch):
    table_names = {
        "AssetProcessing": "AssetProcessing",
        "AssetListing": "AssetListing",
        "SaleEvent": "SaleEvent",
        "AssetType": "AssetType",
    }
    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: table_names)
    monkeypatch.setattr(
        db_verifier,
        "_run_select",
        lambda _conn, _sql, _params: ([{"json_id": "jet-id-1", "asset_type": "Jet"}], None),
    )

    assert db_verifier.discover_cloud_records(object(), ("jet",)) == [
        {"ID": "jet-id-1", "asset_type": "Jet"}
    ]


def test_google_cloud_discovery_returns_jewelry_records(monkeypatch):
    table_names = {
        "AssetProcessing": "AssetProcessing",
        "AssetListing": "AssetListing",
        "SaleEvent": "SaleEvent",
        "AssetType": "AssetType",
    }
    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: table_names)
    monkeypatch.setattr(
        db_verifier,
        "_run_select",
        lambda _conn, _sql, _params: ([{"json_id": "jewelry-id-1", "asset_type": "Jewelry"}], None),
    )

    assert db_verifier.discover_cloud_records(object(), ("jewelry",)) == [
        {"ID": "jewelry-id-1", "asset_type": "Jewelry"}
    ]


def test_google_cloud_discovery_returns_memorabilia_records(monkeypatch):
    table_names = {
        "AssetProcessing": "AssetProcessing",
        "AssetListing": "AssetListing",
        "SaleEvent": "SaleEvent",
        "AssetType": "AssetType",
    }
    monkeypatch.setattr(db_verifier, "_resolve_table_names", lambda _conn: table_names)
    monkeypatch.setattr(
        db_verifier,
        "_run_select",
        lambda _conn, _sql, _params: ([{"json_id": "mem-id-1", "asset_type": "Memorabilia"}], None),
    )

    assert db_verifier.discover_cloud_records(object(), ("memorabilia",)) == [
        {"ID": "mem-id-1", "asset_type": "Memorabilia"}
    ]


def test_cloud_field_check_does_not_claim_json_value_comparison(monkeypatch):
    monkeypatch.setattr(
        db_verifier,
        "_run_select",
        lambda *_args: ([{"asset_listing_id": "listing-1", "reference_number": "126610LN"}], None),
    )
    row = db_verifier._verify_direct_field(
        object(), "run-1", "google_cloud_watch.json", 1,
        {"ID": "id-1", "asset_type": "Watch"}, "watch",
        {
            "json_key": "reference_number",
            "db_table": "WatchFeatures",
            "db_column_normalized": "reference_number",
            "db_data_type": "text",
            "rules": ["required"],
        },
        {"auction_lot": {"asset_listing_id": "listing-1"}},
        {"WatchFeatures": "WatchFeatures"},
        {"WatchFeatures": {"asset_listing_id", "reference_number"}},
        None, "FIELD-WATCH-REFERENCE-NUMBER", {"json_id": "id-1", "asset_listing_id": "listing-1"},
        False,
    )

    assert row["status"] == "PASS"
    assert row["expected_value"] is None
    assert row["actual_value"] == "126610LN"
    assert row["comparison_method"] == "DATABASE_VALUE_AND_REQUIREDNESS"
    assert row["source_evidence"]["original_json_available"] is False
    assert row["expected_mapping"] == {"table": "WatchFeatures", "column": "reference_number"}
    assert row["actual_mapping"]["table"] == "WatchFeatures"
    assert row["mapping_status"] == "PASS"
    assert row["value_status"] == "NOT_VERIFIABLE"


def test_google_cloud_pipeline_runs_without_local_input_files(monkeypatch, tmp_path):
    class Connection:
        def __init__(self):
            self.readonly = False
            self.closed = False

        def set_session(self, *, readonly, autocommit):
            self.readonly = readonly and not autocommit

        def close(self):
            self.closed = True

    conn = Connection()
    captured = {}
    monkeypatch.setattr(
        db_pipeline,
        "load_config",
        lambda _root: type("Config", (), {"qa_source_mode": "READ_ONLY", "dbname": "barkr"})(),
    )
    monkeypatch.setattr(db_pipeline, "connect", lambda _config: conn)
    monkeypatch.setattr(db_pipeline, "required_tables_for_asset_types", lambda *_args, **_kwargs: ("LotProcessing",))
    monkeypatch.setattr(db_pipeline, "_resolve_table_names", lambda _conn: {"LotProcessing": "LotProcessing"})
    def fake_discover(_conn, selected):
        captured["selected"] = selected
        return [{"ID": "id-1", "asset_type": "Watch"}]

    monkeypatch.setattr(db_pipeline, "discover_cloud_records", fake_discover)

    def fake_verify(_conn, batches):
        captured["batch"] = batches[0]
        return db_verifier.VerificationSummary(records_found=1, missing_records=0, rows=[], queries=[])

    monkeypatch.setattr(db_pipeline, "verify_batches", fake_verify)
    monkeypatch.setattr(db_pipeline, "_create_report_run_dir", lambda _asset: tmp_path)
    monkeypatch.setattr(db_pipeline, "_write_verification_reports", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(db_pipeline, "_print_verification_summary", lambda *_args: None)

    exit_code = db_pipeline._run_google_cloud_qa(
        db_pipeline.PipelineOptions(mode="verify-only", qa_source="google-cloud", asset_types=("watch",)),
        _NullLogger(),
    )

    assert exit_code == 0
    assert captured["selected"] == ("watch",)
    assert captured["batch"].source_available is False
    assert captured["batch"].source_name == "GOOGLE_CLOUD_SQL"
    assert conn.readonly is True
    assert conn.closed is True


def test_public_foreign_key_result_shows_id_before_resolved_value():
    internal = {
        "qa_run_id": "run-1",
        "qa_result_id": "result-1",
        "source_file": "google_cloud_watch.json",
        "record_index": 12,
        "json_id": "json-1",
        "asset_type": "Watch",
        "record_identifier": {"json_id": "json-1", "auction_lot_id": "lot-1"},
        "check_id": "FIELD-WATCH-CASE-MATERIAL",
        "check_category": "FOREIGN_KEY_RESOLUTION",
        "field": "case_material",
        "source_table": "WatchFeatures",
        "source_column": "case_material_id",
        "referenced_table": "WatchCaseMaterial",
        "referenced_column": "case_material_id",
        "resolved_column": "case_material",
        "foreign_key_value": 2,
        "referenced_record_identifier": 2,
        "resolved_value": "gold",
        "sql_template_id": "fk_case_material",
        "sql": 'SELECT ref."case_material" FROM "WatchCaseMaterial" ref WHERE ref."case_material_id" = %s;',
        "sql_readable": "SELECT ref.case_material FROM WatchCaseMaterial ref WHERE ref.case_material_id = %s;",
        "query_parameters": {"case_material_id": 2},
        "query_executed": True,
        "comparison_method": "FOREIGN_KEY_INTEGRITY_WITHOUT_SOURCE",
        "status": "PASS",
        "severity": "INFO",
        "confidence": "HIGH",
        "message": "Relationship is valid.",
        "source_evidence": {"source_mode": "GOOGLE_CLOUD_SQL", "original_json_available": False},
    }

    public = db_pipeline._format_qa_result(internal)

    assert public["foreign_key_check"] == {
        "step_1_start": {
            "table": "WatchFeatures",
            "id_name": "case_material_id",
            "full_id_name": "WatchFeatures.case_material_id",
            "id_value": 2,
        },
        "step_2_follow_id": {
            "from_id_name": "WatchFeatures.case_material_id",
            "from_id_value": 2,
            "to_id_name": "WatchCaseMaterial.case_material_id",
            "to_id_value": 2,
        },
        "step_3_resolved_row": {
            "table": "WatchCaseMaterial",
            "id_name": "case_material_id",
            "full_id_name": "WatchCaseMaterial.case_material_id",
            "id_value": 2,
            "value_name": "case_material",
            "value": "gold",
        },
    }
    assert public["status"] == "PASS"
    assert public["status_basis"] == "DATABASE_RELATIONSHIP_INTEGRITY"
    assert "expected" not in public
    assert "expected_value" not in public
    assert "actual" not in public
    assert "actual_value" not in public


def test_memorabilia_cloud_fk_result_uses_standard_three_steps_with_row_locator():
    internal = {
        "qa_run_id": "run-1",
        "qa_result_id": "run-1:json-1:FIELD-MEMORABILIA-DRIVER",
        "source_file": "google_cloud_memorabilia.json",
        "record_index": 1,
        "json_id": "json-1",
        "asset_type": "Memorabilia",
        "record_identifier": {
            "json_id": "json-1",
            "auction_lot_id": "lot-1",
            "auction_sale_id": "sale-1",
        },
        "check_id": "FIELD-MEMORABILIA-DRIVER",
        "check_category": "FOREIGN_KEY_RESOLUTION",
        "field": "driver",
        "table": "MemorabiliaDriver",
        "column": "driver",
        "source_table": "MemorabiliaAutomotiveFeature",
        "source_column": "driver_id",
        "referenced_table": "MemorabiliaDriver",
        "referenced_column": "driver_id",
        "resolved_column": "driver",
        "foreign_key_value": 1,
        "referenced_record_identifier": 1,
        "resolved_value": "N/A",
        "sql_template_id": "fk_mem_driver",
        "sql": 'SELECT ref."driver" FROM "MemorabiliaDriver" ref WHERE ref."driver_id" = %s;',
        "sql_readable": "SELECT ref.driver FROM MemorabiliaDriver ref WHERE ref.driver_id = %s;",
        "query_parameters": {"automotive_features_id": 5},
        "query_executed": True,
        "comparison_method": "FOREIGN_KEY_INTEGRITY_WITHOUT_SOURCE",
        "status": "PASS",
        "severity": "INFO",
        "confidence": "HIGH",
        "source_evidence": {"source_mode": "GOOGLE_CLOUD_SQL", "original_json_available": False},
    }

    public = db_pipeline._format_qa_result(internal)

    assert public["foreign_key_check"] == {
        "step_1_start": {
            "table": "MemorabiliaAutomotiveFeature",
            "id_name": "driver_id",
            "full_id_name": "MemorabiliaAutomotiveFeature.driver_id",
            "id_value": 1,
            "row_identifier": {
                "id_name": "automotive_features_id",
                "full_id_name": "MemorabiliaAutomotiveFeature.automotive_features_id",
                "id_value": 5,
            },
        },
        "step_2_follow_id": {
            "from_id_name": "MemorabiliaAutomotiveFeature.driver_id",
            "from_id_value": 1,
            "to_id_name": "MemorabiliaDriver.driver_id",
            "to_id_value": 1,
        },
        "step_3_resolved_row": {
            "table": "MemorabiliaDriver",
            "id_name": "driver_id",
            "full_id_name": "MemorabiliaDriver.driver_id",
            "id_value": 1,
            "value_name": "driver",
            "value": "N/A",
        },
    }
    assert "manual_verification_queries" not in public
    assert public["foreign_key_check"]["step_1_start"]["row_identifier"] == {
        "id_name": "automotive_features_id",
        "full_id_name": "MemorabiliaAutomotiveFeature.automotive_features_id",
        "id_value": 5,
    }
    assert public["foreign_key_check"]["step_1_start"]["table"] == "MemorabiliaAutomotiveFeature"
    assert public["foreign_key_check"]["step_1_start"]["row_identifier"]["id_value"] == 5
    assert "automotive_features_id=5" in public["message"]


def test_check_json_menu_selects_watch(monkeypatch, capsys):
    answers = iter(["2", "3"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    assert main_module._prompt_pipeline_selection() == ("check-json", "watch")
    output = capsys.readouterr().out
    # Check JSON mode now verifies every supported asset type (db_pipeline._run_check_json_cloud_qa).
    assert "Check JSON -> Cloud Database QA" in output
    assert "1. Artwork" in output
    assert "2. Card" in output
    assert "3. Watch" in output
    assert "4. Jewelry" in output
    assert "8. Gpu" in output
    assert "9. All" in output


def test_check_json_menu_selects_all_supported_assets(monkeypatch):
    answers = iter(["2", "9"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    assert main_module._prompt_pipeline_selection() == ("check-json", "all")


def test_check_json_menu_can_exit(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _prompt: "4")
    assert main_module._prompt_pipeline_selection() == ("exit", "")


def test_check_json_accepts_a_single_record_object(tmp_path: Path):
    path = tmp_path / "card_one.json"
    path.write_text(json.dumps({"ID": "card-1", "player": "Ada"}), encoding="utf-8")

    batch = load_and_validate_input_file(
        path,
        allowed_asset_types={"card"},
        default_asset_type="card",
    )

    assert len(batch.records) == 1
    assert batch.records[0]["asset_type"] == "Card"
    assert batch.records[0]["player"] == "Ada"


def test_input_validation_filters_types_and_infers_from_check_filename(tmp_path: Path):
    path = tmp_path / "watch_expected.json"
    path.write_text(json.dumps([
        {"ID": "watch-1"},
        {"asset_type": "Jet"},
        {"ID": "watch-2", "asset_type": "Watch"},
    ]), encoding="utf-8")

    batch = load_and_validate_input_file(
        path,
        allowed_asset_types={"WATCH"},
        default_asset_type="watch",
    )

    assert [record["ID"] for record in batch.records] == ["watch-1", "watch-2"]
    assert batch.asset_type_counts == {"Watch": 2}


def test_check_json_cloud_pipeline_uses_expected_records_read_only(monkeypatch, tmp_path: Path):
    class Connection:
        def __init__(self):
            self.readonly = False
            self.closed = False

        def set_session(self, *, readonly, autocommit):
            self.readonly = readonly and not autocommit

        def close(self):
            self.closed = True

    check_dir = tmp_path / "check"
    check_dir.mkdir()
    (check_dir / "watch_expected.json").write_text(
        json.dumps([{"ID": "00000000-0000-4000-8000-000000000001", "asset_type": "Watch", "brand": "Breguet"}]),
        encoding="utf-8",
    )
    # A non-selected file is not opened or parsed in a Watch-only run.
    (check_dir / "card_bad.json").write_text("not json", encoding="utf-8")
    conn = Connection()
    captured = {}
    monkeypatch.setattr(
        db_pipeline,
        "load_config",
        lambda _root: type("Config", (), {"qa_source_mode": "READ_ONLY", "dbname": "barkr"})(),
    )
    monkeypatch.setattr(db_pipeline, "connect", lambda _config: conn)
    monkeypatch.setattr(db_pipeline, "required_tables_for_asset_types", lambda *_args, **_kwargs: ("AssetProcessing",))
    monkeypatch.setattr(db_pipeline, "_resolve_table_names", lambda _conn: {"AssetProcessing": "AssetProcessing"})

    def fake_verify(_conn, batches):
        captured["batch"] = batches[0]
        return db_verifier.VerificationSummary(records_found=1, missing_records=0, rows=[{"status": "PASS"}], queries=[])

    monkeypatch.setattr(db_pipeline, "verify_batches", fake_verify)
    monkeypatch.setattr(db_pipeline, "load_batches", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("loader must not run")))
    monkeypatch.setattr(db_pipeline, "_create_report_run_dir", lambda _asset: tmp_path)
    monkeypatch.setattr(db_pipeline, "_write_verification_reports", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(db_pipeline, "_print_verification_summary", lambda *_args: None)

    result = db_pipeline._run_check_json_cloud_qa(
        db_pipeline.PipelineOptions(
            mode="verify-only", qa_source="check-json", asset_types=("watch",), check_dir=check_dir,
        ),
        object(),
    )

    assert result == 0
    assert captured["batch"].source_available is True
    assert captured["batch"].source_name == "CHECK_JSON_EXPECTED_SOURCE"
    assert captured["batch"].records[0]["brand"] == "Breguet"
    assert conn.readonly is True
    assert conn.closed is True


def test_detailed_fk_result_exposes_expected_and_queried_mapping():
    row = db_verifier._detailed_result(
        "run-1", "watch.json", 1,
        {"ID": "watch-1", "asset_type": "Watch"},
        "FIELD-WATCH-CURRENCY", "FOREIGN_KEY_RESOLUTION", "currency",
        "Currency", "currency_code", "CHF", "CHF", "PASS", "matches",
        "fk_currency", 'SELECT currency_code FROM "Currency" WHERE currency_id = %s;',
        {"currency_id": 3}, "FOREIGN_KEY_RESOLUTION_AND_VALUE_MATCH", {"json_id": "watch-1"},
        source_table="AuctionSale", source_column="currency_id",
        referenced_table="Currency", referenced_column="currency_id", resolved_column="currency_code",
    )

    assert row["expected_mapping"] == {
        "table": "AuctionSale", "column": "currency_id", "foreign_table": "Currency",
        "foreign_key": "currency_id", "resolved_column": "currency_code",
    }
    assert row["actual_mapping"]["table"] == "AuctionSale"
    assert row["actual_mapping"]["column"] == "currency_id"
    assert row["mapping_status"] == "PASS"
    assert row["value_status"] == "PASS"

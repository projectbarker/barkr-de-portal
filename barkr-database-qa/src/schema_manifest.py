from __future__ import annotations

from dataclasses import dataclass


SUPPORTED_ASSET_TYPES = {
    "artwork": "Artwork",
    "watch": "Watch",
    "jewelry": "Jewelry",
    "card": "Card",
    "car": "Car",
    "jet": "Jet",
    "gpu": "GPU",
    "memorabilia": "Memorabilia",
}

LEGACY_SHARED_TABLES = (
    "Source",
    "AssetType",
    "Location",
    "SaleEvent",
    "AssetListing",
    "AssetPrice",
    "AssetProcessing",
    "DataSource",
    "PricingType",
    "Currency",
)

GENERALIZED_SHARED_TABLES = (
    "Source", "AssetType", "Location", "SaleEvent", "AssetListing",
    "AssetPrice", "AssetProcessing", "DataSource", "PricingType", "Currency",
)

ARTWORK_SHARED_TABLES = GENERALIZED_SHARED_TABLES
SHARED_TABLES = tuple(dict.fromkeys(LEGACY_SHARED_TABLES + GENERALIZED_SHARED_TABLES))

ASSET_TABLES = {
    "artwork": (
        "Artist",
        "ArtworkFeatures",
        "ArtworkMaterial",
        "ArtworkMedium",
        "ArtworkUnit",
        "Authorship",
    ),
    "watch": (
        "WatchBandMaterial",
        "WatchBrandModel",
        "WatchCaseMaterial",
        "WatchDialColor",
        "WatchFeatures",
        "WatchGoldType",
    ),
    "jewelry": (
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
    ),
    "card": (
        "CardAutograph",
        "CardEvent",
        "CardFeatures",
        "CardGrading",
        "CardManufacturer",
        "CardPlayer",
        "CardLeagueTeam",
        "CardFeaturesPlayer",
        "CardFeaturesLeagueTeam",
        "Sport",
    ),
    "car": (
        "CarBody",
        "CarCoachBuilder",
        "CarColor",
        "CarCondition",
        "CarEngine",
        "CarFeatures",
        "CarManufacturer",
        "CarTire",
        "CarTransmission",
        "CarWheel",
    ),
    "jet": (
        "JetCountry",
        "JetEngine",
        "JetFeatures",
        "JetMakeModel",
        "JetType",
        "JetUsage",
        "VREFRating",
    ),
    "gpu": (
        "GPUFeatures",
        "GPUManufacturer",
        "GPUModel",
        "GPUName",
        "GPUSystem",
    ),
    "memorabilia": (
        "MemorabiliaType",
        "MemorabiliaActorCreator",
        "MemorabiliaAuthentication",
        "MemorabiliaAutomobiliaType",
        "MemorabiliaAutomotiveFeature",
        "MemorabiliaCharacter",
        "MemorabiliaCondition",
        "MemorabiliaDriver",
        "MemorabiliaFeatures",
        "MemorabiliaFranchise",
        "MemorabiliaGenre",
        "MemorabiliaLeagueTeam",
        "MemorabiliaManufacturer",
        "MemorabiliaMaterials",
        "MemorabiliaMediaType",
        "MemorabiliaPersonality",
        "MemorabiliaPlayer",
        "MemorabiliaPopCultureFeatures",
        "MemorabiliaPublisherStudio",
        "MemorabiliaSeriesRace",
        "MemorabiliaSponsorLogo",
        "MemorabiliaSport",
        "MemorabiliaSportFeatures",
        "MemorabiliaVehicleModel",
    ),
}

ALL_BARKR_TABLES = tuple(SHARED_TABLES + tuple(table for tables in ASSET_TABLES.values() for table in tables))
EXPECTED_TABLE_COUNT = len(tuple(dict.fromkeys(SHARED_TABLES + tuple(table for tables in ASSET_TABLES.values() for table in tables))))


@dataclass(frozen=True)
class SchemaCoverage:
    required_tables: tuple[str, ...]
    existing_tables: tuple[str, ...]
    missing_tables: tuple[str, ...]

    @property
    def is_ready(self) -> bool:
        return not self.missing_tables


def normalize_asset_type(value: object) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip().lower()
    return normalized or None


def canonical_asset_type(value: object) -> str | None:
    normalized = normalize_asset_type(value)
    if normalized is None:
        return None
    return SUPPORTED_ASSET_TYPES.get(normalized)


def required_tables_for_asset_types(asset_types: set[str], *, require_full_schema: bool) -> tuple[str, ...]:
    if require_full_schema:
        return ALL_BARKR_TABLES

    required = []
    for asset_type in sorted(asset_types):
        if asset_type in {"artwork", "watch", "jewelry", "card", "memorabilia", "jet", "car", "gpu"}:
            required.extend(GENERALIZED_SHARED_TABLES)
        else:
            required.extend(LEGACY_SHARED_TABLES)
        required.extend(ASSET_TABLES[asset_type])
    return tuple(dict.fromkeys(required))


def calculate_schema_coverage(existing_table_names: set[str], required_tables: tuple[str, ...]) -> SchemaCoverage:
    existing = []
    missing = []
    for table in required_tables:
        if table in existing_table_names:
            existing.append(table)
        else:
            missing.append(table)
    return SchemaCoverage(required_tables=required_tables, existing_tables=tuple(existing), missing_tables=tuple(missing))


def validate_manifest() -> None:
    if len(ALL_BARKR_TABLES) != EXPECTED_TABLE_COUNT:
        raise AssertionError(f"Barkr manifest contains {len(ALL_BARKR_TABLES)} tables; expected {EXPECTED_TABLE_COUNT}.")
    duplicate_tables = sorted(table for table in set(ALL_BARKR_TABLES) if ALL_BARKR_TABLES.count(table) > 1)
    if duplicate_tables:
        raise AssertionError(f"Barkr manifest contains duplicate tables: {', '.join(duplicate_tables)}.")


def _identifier_key(value: str) -> str:
    return "".join(char for char in value.lower() if char.isalnum())

"""Readback rules for the portal loaders' missing-text policy, for every asset type.

This does not invent source values or alter loading. Only destinations the portal
loader actually writes with required_text() (or required grading-score text) accept
the exact stored N/A value for missing source text. Nullable text and typed fields
retain their ordinary comparisons; price rows keep their own checks. The engine
CLI's preserved SQL NULL remains valid. Each asset's set below is pinned by a test
that loads a record with every covered text field null and lists where N/A landed.
"""
from __future__ import annotations

from typing import Any, Mapping


COMMON_TEXT_DESTINATIONS = frozenset({
    ('Source', 'source_name'), ('Location', 'location'),
    ('SaleEvent', 'sale_id'), ('DataSource', 'data_source'),
})

CARD_TEXT_DESTINATIONS = frozenset({
    ('CardPlayer', 'player'), ('Sport', 'sport'),
    ('LeagueTeam', 'league'), ('LeagueTeam', 'team'),
    ('CardLeagueTeam', 'league'), ('CardLeagueTeam', 'team'),
    ('CardEvent', 'event'),
    ('CardManufacturer', 'manufacturer'), ('CardManufacturer', 'country'),
    ('CardAutograph', 'autograph_grade'), ('CardAutograph', 'autograph_type'),
    ('CardGrading', 'company'), ('CardGrading', 'score'), ('CardGrading', 'description'),
})

MEMORABILIA_TEXT_DESTINATIONS = frozenset({
    ('MemorabiliaType', 'memorabilia_type'), ('MemorabiliaPersonality', 'personality'),
    ('MemorabiliaAuthentication', 'authentication'), ('MemorabiliaCondition', 'condition'),
    ('MemorabiliaMaterials', 'materials'), ('MemorabiliaManufacturer', 'manufacturer'),
    ('MemorabiliaSport', 'sport'), ('MemorabiliaLeagueTeam', 'league'), ('MemorabiliaLeagueTeam', 'team'),
    ('MemorabiliaPlayer', 'player'), ('MemorabiliaSportFeatures', 'jersey_number'),
    ('MemorabiliaSportFeatures', 'match_event'), ('MemorabiliaDriver', 'driver'),
    ('MemorabiliaSeriesRace', 'series'), ('MemorabiliaSeriesRace', 'race_event'),
    ('MemorabiliaVehicleModel', 'vehicle_model'), ('MemorabiliaAutomobiliaType', 'auto_memorabilia_type'),
    ('MemorabiliaSponsorLogo', 'sponsor_logos'), ('MemorabiliaFranchise', 'franchise'),
    ('MemorabiliaCharacter', 'character'), ('MemorabiliaActorCreator', 'actor_or_creator'),
    ('MemorabiliaMediaType', 'media_type'), ('MemorabiliaPublisherStudio', 'publisher_or_studio'),
    ('MemorabiliaGenre', 'genre'), ('MemorabiliaPopCultureFeatures', 'issue_number'),
    ('MemorabiliaFeatures', 'signed_by'), ('MemorabiliaFeatures', 'certification_number'),
    ('MemorabiliaFeatures', 'dimensions'), ('MemorabiliaFeatures', 'edition_number'),
    ('MemorabiliaFeatures', 'provenance'),
})

WATCH_TEXT_DESTINATIONS = frozenset({
    ('WatchBrandModel', 'brand'), ('WatchBrandModel', 'model'), ('WatchCaseMaterial', 'case_material'),
    ('WatchBandMaterial', 'band_material'), ('WatchDialColor', 'dial_color'), ('WatchGoldType', 'gold_type'),
})

ARTWORK_TEXT_DESTINATIONS = frozenset({
    ('Artist', 'artist_name'), ('Authorship', 'authorship'), ('ArtworkMedium', 'medium'),
    ('ArtworkMaterial', 'material'), ('ArtworkUnit', 'unit'),
})

JEWELRY_TEXT_DESTINATIONS = frozenset({
    ('JewelryBrand', 'brand_identifier'), ('JewelryCollection', 'collection_identifier'),
    ('JewelryModel', 'model_identifier'), ('JewelryCountry', 'country_of_origin'),
    ('JewelryPrimary', 'primary_metal_type'), ('JewelryPrimary', 'primary_purity'), ('JewelryPrimary', 'primary_color'),
    ('JewelryGemstone', 'gemstone_type'), ('JewelryGemstone', 'gemstone_shape'),
    ('JewelryGemstone', 'gemstone_color'), ('JewelryGemstone', 'gemstone_clarity'),
    ('JewelryDiamond', 'diamond_color'), ('JewelryDiamond', 'diamond_fancy_color'), ('JewelryDiamond', 'diamond_clarity'),
    ('JewelryDiamond', 'diamond_cut_type'), ('JewelryDiamond', 'diamond_cut_grade'), ('JewelryDiamond', 'diamond_brand'),
    ('JewelryDiamond', 'diamond_certification'), ('JewelryDiamond', 'diamond_type'), ('JewelryDiamond', 'diamond_source'),
    ('JewelryDiamond', 'diamond_mounting'), ('JewelryDiamond', 'diamond_polish'), ('JewelryDiamond', 'diamond_symmetry'),
    ('JewelryDiamond', 'diamond_fluorescence'),
    ('JewelryPearl', 'pearl_type'), ('JewelryPearl', 'pearl_color'), ('JewelryPearl', 'pearl_luster'),
    ('JewelryEnamel', 'enamel_primary_color'), ('JewelryEnamel', 'enamel_secondary_color'),
})

CAR_TEXT_DESTINATIONS = frozenset({
    ('CarManufacturer', 'manufacturer'), ('CarManufacturer', 'model'), ('CarCoachBuilder', 'coach_builder'),
    ('CarEngine', 'engine_type'), ('CarTransmission', 'transmission_type'),
    ('CarBody', 'body_style'), ('CarBody', 'plate_type'), ('CarColor', 'color_exterior'), ('CarColor', 'color_interior'),
    ('CarCondition', 'condition_exterior'), ('CarCondition', 'condition_interior'), ('CarCondition', 'condition_mechanical'),
    ('CarWheel', 'wheel_type'), ('CarWheel', 'wheel_material'), ('CarTire', 'tire_brand'), ('CarTire', 'tire_type'),
    ('CarFeatures', 'mileage'), ('CarFeatures', 'restoration_history'), ('CarFeatures', 'maintenance_records'),
    ('CarFeatures', 'provenance'), ('CarFeatures', 'production_number'), ('CarFeatures', 'notable_awards'),
    ('CarFeatures', 'race_history'), ('CarFeatures', 'factory_options'), ('CarFeatures', 'tools_and_accessories'),
    ('CarFeatures', 'documentation'), ('CarFeatures', 'current_status'), ('CarFeatures', 'historical_significance'),
    ('CarFeatures', 'cultural_reference'),
})

JET_TEXT_DESTINATIONS = frozenset({
    ('JetMakeModel', 'make'), ('JetMakeModel', 'model'), ('JetMakeModel', 'sub_model'), ('JetType', 'type'),
    ('JetEngine', 'engine_model_and_manufacturer'), ('JetEngine', 'engine_maintenance_and_programs'),
    ('JetCountry', 'country_of_registration'), ('VREFRating', 'vref_demand_rating'), ('JetUsage', 'usage'),
})

GPU_TEXT_DESTINATIONS = frozenset({
    ('GPUName', 'brand'), ('GPUName', 'rack_name'), ('GPUName', 'server_name'),
    ('GPUManufacturer', 'gpu_manufacturer'), ('GPUModel', 'gpu_model'), ('GPUSystem', 'system_type'),
})

TEXT_DESTINATIONS = {
    'artwork': ARTWORK_TEXT_DESTINATIONS, 'watch': WATCH_TEXT_DESTINATIONS, 'jewelry': JEWELRY_TEXT_DESTINATIONS,
    'car': CAR_TEXT_DESTINATIONS, 'jet': JET_TEXT_DESTINATIONS, 'gpu': GPU_TEXT_DESTINATIONS,
    'card': CARD_TEXT_DESTINATIONS, 'memorabilia': MEMORABILIA_TEXT_DESTINATIONS,
}

POLICY_NAME = 'REQUIRED_TEXT_NA'
POLICY_MESSAGE = ('Source value is missing; stored N/A matches the documented required-text loader policy. '
                  'The source information remains missing.')


def matches_required_text_fallback(record: Mapping[str, Any], mapping: Mapping[str, Any], actual: Any) -> bool:
    asset = str(record.get('asset_type', '')).strip().casefold()
    destinations = TEXT_DESTINATIONS.get(asset)
    if destinations is None:
        return False
    table = mapping.get('db_table')
    column = mapping.get('db_column_normalized') or mapping.get('db_column')
    if (table, column) not in COMMON_TEXT_DESTINATIONS | destinations:
        return False
    key = mapping.get('json_key')
    if not isinstance(key, str) or key not in record:
        return False  # A missing source key is not evidence of a supplied null.
    raw = record[key]
    missing = raw is None or (isinstance(raw, str) and not raw.strip())
    if asset == 'card' and (table, column) in {('CardPlayer', 'player'), ('CardLeagueTeam', 'team'), ('LeagueTeam', 'team')} and isinstance(raw, list):
        missing = all(value is None or (isinstance(value, str) and not value.strip()) for value in raw)
    if not missing:
        return False
    if isinstance(actual, list):
        return bool(actual) and all(value == 'N/A' for value in actual)
    return actual == 'N/A'


def conversion_evidence(normalized_value: Any = 'N/A') -> dict[str, Any]:
    return {'source_value_missing': True, 'loading_policy': POLICY_NAME,
            'storage_transformation': 'MISSING_REQUIRED_TEXT_TO_NA', 'normalized_expected_value': normalized_value}

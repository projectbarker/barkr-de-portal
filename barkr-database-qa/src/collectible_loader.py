"""Card/Memorabilia v2 CLI support; caller owns the record transaction.

Uses the engine's NULL policy: no invented lookup text or sentinel rows.
The feature mappings mirror the supplied portal loaders; reloads replace links.
"""
from __future__ import annotations

import uuid
from typing import Any, Mapping
from .listing_loader import _text, _number, _one, _lookup, _lock, load_listing


def required_text(value, field, **_kwargs):
    # Required database references fail at insertion if no source evidence exists.
    return _text(value, field)


def optional_text(value, field):
    return _text(value, field)


def parse_bool(value, field):
    if type(value) is not bool:
        raise ValueError(f"{field} must be a JSON boolean")
    return value


def parse_int(value, field):
    result = _number(value, field, integer=True)
    if result is not None and not -(2**31) <= result < 2**31:
        raise ValueError(f"{field} is outside the PostgreSQL integer range")
    return result


def canonical_numeric_text(value, field, **_kwargs):
    number = _number(value, field)
    return format(number.normalize(), 'f') if number is not None else None


def text_list(value, field):
    items = value if isinstance(value, list) else [value]
    texts = list(dict.fromkeys(text for item in items if (text := _text(item, field)) is not None))
    if not texts:
        raise ValueError(f"{field} requires at least one source value")
    return texts


def get_or_create_identity(cur, table, pk, values):
    return _lookup(cur, table, pk, values) if any(value is not None for value in values.values()) else None


def _upsert_features(cur, table, pk, feature_id, columns, values):
    data = dict(zip(columns, values))
    if feature_id is not None:
        assignments = ', '.join(f'"{column}"=%s' for column in data)
        cur.execute(f'UPDATE public."{table}" SET {assignments} WHERE "{pk}"=%s', (*data.values(), feature_id))
    else:
        names = ', '.join(f'"{column}"' for column in data)
        placeholders = ', '.join('%s' for _ in data)
        cur.execute(f'INSERT INTO public."{table}" ({names}) VALUES ({placeholders})', tuple(data.values()))


def load_collectible(cur, record, asset_type):
    record = dict(record)
    source = _text(record.get('data_source'), 'data_source', True)
    record['data_source'] = {'auction': 'Auction', 'marketplace': 'Marketplace', 'subscription': 'Subscription'}.get(source.casefold(), source)
    json_id = str(uuid.UUID(_text(record.get('ID'), 'ID', True)))
    if _text(record.get('asset_type'), 'asset_type', True).casefold() != asset_type.casefold():
        raise ValueError(f"Expected asset_type {asset_type}")
    _lock(cur, asset_type + ':' + json_id)
    cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', ('AssetProcessing.json_id|' + json_id,))
    existing = _one(cur, 'SELECT asset_listing_id FROM public."AssetProcessing" WHERE json_id=%s', (json_id,))
    table = asset_type + 'Features'
    pk = 'card_id' if asset_type == 'Card' else 'memorabilia_id'
    # A legacy feature is reused on its first generalized reload, preserving its ID.
    cur.execute("SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name=%s AND column_name='auction_lot_id'", (table,))
    legacy = None
    if cur.fetchone():
        legacy = _one(cur, f'SELECT f."{pk}" FROM public."{table}" f JOIN public."LotProcessing" p '
                      'ON f.auction_lot_id=p.auction_lot_id WHERE p.json_id=%s', (json_id,))
    listing_id = load_listing(cur, record, asset_type, existing, legacy_price_pointer=False, processing_unique_key=False)
    feature = _one(cur, f'SELECT "{pk}" FROM public."{table}" WHERE asset_listing_id=%s', (listing_id,))
    feature_id = feature[0] if feature else legacy[0] if legacy else None
    if asset_type == 'Card':
        feature_id = str(feature_id or uuid.uuid4())
        cur.execute('DELETE FROM public."CardFeaturesPlayer" WHERE card_id=%s', (feature_id,))
        cur.execute('DELETE FROM public."CardFeaturesLeagueTeam" WHERE card_id=%s', (feature_id,))
        insert_card_features(cur, record, listing_id, feature_id, existing_feature=bool(feature or legacy))
    else:
        insert_memorabilia_features(cur, record, listing_id, feature_id)


def load_card(cur, record):
    return load_collectible(cur, record, 'Card')


def load_memorabilia(cur, record):
    return load_collectible(cur, record, 'Memorabilia')


def insert_card_features(cur, item: Mapping[str, Any], asset_listing_id: uuid.UUID, feature_id=None, *, existing_feature=False) -> None:
    players = text_list(item.get("player"), "player")
    teams = text_list(item.get("team"), "team")
    league = required_text(item.get("league"), "league")

    player_ids = [
        get_or_create_identity(cur, "CardPlayer", "player_id", {"player": player})
        for player in players
    ]
    sport_id = get_or_create_identity(
        cur, "Sport", "sport_id",
        {"sport": required_text(item.get("sport"), "sport")},
    )
    league_team_ids = [
        get_or_create_identity(
            cur, "CardLeagueTeam", "league_team_id", {"league": league, "team": team}
        )
        for team in teams
    ]
    event_id = get_or_create_identity(
        cur, "CardEvent", "event_id",
        {"event": required_text(item.get("event"), "event")},
    )
    manufacturer_id = get_or_create_identity(
        cur, "CardManufacturer", "manufacturer_id",
        {
            "manufacturer": required_text(item.get("manufacturer"), "manufacturer"),
            "country": required_text(item.get("manufacture_country"), "manufacture_country"),
        },
    )
    autograph_id = get_or_create_identity(
        cur, "CardAutograph", "autograph_id",
        {
            "autograph_grade": required_text(item.get("autograph_grade"), "autograph_grade"),
            "autograph_type": required_text(item.get("autograph_type"), "autograph_type"),
        },
    )
    grading_score = canonical_numeric_text(
        item.get("grading_score"), "grading_score", nullable=False
    )
    grading_id = get_or_create_identity(
        cur, "CardGrading", "grading_id",
        {
            "company": required_text(item.get("grading_company"), "grading_company"),
            "score": grading_score,
            "description": required_text(item.get("grading_description"), "grading_description"),
        },
    )

    card_id = feature_id
    _upsert_features(
        cur, "CardFeatures", "card_id", feature_id if existing_feature else None,
        [
            'card_id', 'asset_listing_id', 'sport_id', 'event_id',
            'card_name', 'series', 'year_of_issuance', 'card_number',
            'manufacturer_id', 'rookie_card', 'autograph', 'autograph_id',
            'certification_number', 'grading_id', 'game_memorabilia', 'serial_number',
            'insert', 'short_print', 'hall_of_famer', 'cert_of_authenticity',
            'condition_note', 'special_note',
        ],
        (
            card_id,
            asset_listing_id,
            sport_id,
            event_id,
            optional_text(item.get("card_name"), "card_name"),
            optional_text(item.get("series"), "series"),
            parse_int(item.get("year_of_issuance"), "year_of_issuance"),
            optional_text(item.get("card_number"), "card_number"),
            manufacturer_id,
            parse_bool(item.get("rookie_card"), "rookie_card"),
            parse_bool(item.get("autograph"), "autograph"),
            autograph_id,
            optional_text(item.get("certification_number"), "certification_number"),
            grading_id,
            parse_bool(item.get("game_memorabilia"), "game_memorabilia"),
            optional_text(item.get("serial_number"), "serial_number"),
            parse_bool(item.get("insert"), "insert"),
            parse_bool(item.get("short_print"), "short_print"),
            parse_bool(item.get("hall_of_famer"), "hall_of_famer"),
            parse_bool(item.get("cert_of_authenticity"), "cert_of_authenticity"),
            optional_text(item.get("condition_note"), "condition_note"),
            optional_text(item.get("special_note"), "special_note"),
        ),
    )

    # One link row per player / team, keeping the JSON order (1, 2, 3 ...).
    # Two spellings that resolve to the same lookup row are linked once.
    for order, player_id in enumerate(dict.fromkeys(player_ids), start=1):
        cur.execute(
            """
            INSERT INTO "CardFeaturesPlayer" (card_id, player_id, player_order)
            VALUES (%s, %s, %s)
            """,
            (card_id, player_id, order),
        )
    for order, league_team_id in enumerate(dict.fromkeys(league_team_ids), start=1):
        cur.execute(
            """
            INSERT INTO "CardFeaturesLeagueTeam" (card_id, league_team_id, team_order)
            VALUES (%s, %s, %s)
            """,
            (card_id, league_team_id, order),
        )


def insert_memorabilia_features(cur, item: Mapping[str, Any], asset_listing_id: uuid.UUID, feature_id=None) -> None:
    memorabilia_type_id = get_or_create_identity(
        cur, "MemorabiliaType", "memorabilia_type_id",
        {"memorabilia_type": required_text(item.get("memorabilia_type"), "memorabilia_type")},
    )
    personality_id = get_or_create_identity(
        cur, "MemorabiliaPersonality", "personality_id",
        {"personality": required_text(item.get("personality"), "personality")},
    )
    authentication_id = get_or_create_identity(
        cur, "MemorabiliaAuthentication", "authentication_id",
        {"authentication": required_text(item.get("authentication"), "authentication")},
    )
    condition_id = get_or_create_identity(
        cur, "MemorabiliaCondition", "condition_id",
        {"condition": required_text(item.get("condition"), "condition")},
    )
    materials_id = get_or_create_identity(
        cur, "MemorabiliaMaterials", "materials_id",
        {"materials": required_text(item.get("materials"), "materials")},
    )
    manufacturer_id = get_or_create_identity(
        cur, "MemorabiliaManufacturer", "manufacturer_id",
        {"manufacturer": required_text(item.get("manufacturer"), "manufacturer")},
    )

    sport_id = get_or_create_identity(
        cur, "MemorabiliaSport", "sport_id",
        {"sport": required_text(item.get("sport"), "sport")},
    )
    league_team_id = get_or_create_identity(
        cur, "MemorabiliaLeagueTeam", "league_team_id",
        {
            "league": required_text(item.get("league"), "league"),
            "team": required_text(item.get("team"), "team"),
        },
    )
    player_id = get_or_create_identity(
        cur, "MemorabiliaPlayer", "player_id",
        {"player": required_text(item.get("player"), "player")},
    )
    sports_feature_id = get_or_create_identity(
        cur, "MemorabiliaSportFeatures", "sports_feature_id",
        {
            "sport_id": sport_id,
            "league_team_id": league_team_id,
            "player_id": player_id,
            "jersey_number": required_text(item.get("jersey_number"), "jersey_number"),
            "game_used": parse_bool(item.get("game_used"), "game_used"),
            "rookie_item": parse_bool(item.get("rookie_item"), "rookie_item"),
            "match_event": required_text(item.get("match_event"), "match_event"),
        },
    )

    driver_id = get_or_create_identity(
        cur, "MemorabiliaDriver", "driver_id",
        {"driver": required_text(item.get("driver"), "driver")},
    )
    series_race_id = get_or_create_identity(
        cur, "MemorabiliaSeriesRace", "series_race_id",
        {
            "series": required_text(item.get("series"), "series"),
            "race_event": required_text(item.get("race_event"), "race_event"),
        },
    )
    vehicle_model_id = get_or_create_identity(
        cur, "MemorabiliaVehicleModel", "vehicle_model_id",
        {"vehicle_model": required_text(item.get("vehicle_model"), "vehicle_model")},
    )
    auto_memorabilia_type_id = get_or_create_identity(
        cur, "MemorabiliaAutomobiliaType", "auto_memorabilia_type_id",
        {
            "auto_memorabilia_type": required_text(
                item.get("auto_memorabilia_type"), "auto_memorabilia_type"
            )
        },
    )
    automotive_features_id = get_or_create_identity(
        cur, "MemorabiliaAutomotiveFeature", "automotive_features_id",
        {
            "driver_id": driver_id,
            "series_race_id": series_race_id,
            "race_used": parse_bool(item.get("race_used"), "race_used"),
            "vehicle_model_id": vehicle_model_id,
            "auto_memorabilia_type_id": auto_memorabilia_type_id,
        },
    )

    sponsor_logos_id = get_or_create_identity(
        cur, "MemorabiliaSponsorLogo", "sponsor_logos_id",
        {"sponsor_logos": required_text(item.get("sponsor_logos"), "sponsor_logos")},
    )
    franchise_id = get_or_create_identity(
        cur, "MemorabiliaFranchise", "franchise_id",
        {"franchise": required_text(item.get("franchise"), "franchise")},
    )
    character_id = get_or_create_identity(
        cur, "MemorabiliaCharacter", "character_id",
        {"character": required_text(item.get("character"), "character")},
    )
    actor_or_creator_id = get_or_create_identity(
        cur, "MemorabiliaActorCreator", "actor_or_creator_id",
        {"actor_or_creator": required_text(item.get("actor_or_creator"), "actor_or_creator")},
    )
    media_type_id = get_or_create_identity(
        cur, "MemorabiliaMediaType", "media_type_id",
        {"media_type": required_text(item.get("media_type"), "media_type")},
    )
    publisher_or_studio_id = get_or_create_identity(
        cur, "MemorabiliaPublisherStudio", "publisher_or_studio_id",
        {
            "publisher_or_studio": required_text(
                item.get("publisher_or_studio"), "publisher_or_studio"
            )
        },
    )
    genre_id = get_or_create_identity(
        cur, "MemorabiliaGenre", "genre_id",
        {"genre": required_text(item.get("genre"), "genre")},
    )
    pop_culture_features_id = get_or_create_identity(
        cur, "MemorabiliaPopCultureFeatures", "pop_culture_features_id",
        {
            "franchise_id": franchise_id,
            "character_id": character_id,
            "actor_or_creator_id": actor_or_creator_id,
            "media_type_id": media_type_id,
            "publisher_or_studio_id": publisher_or_studio_id,
            "issue_number": required_text(item.get("issue_number"), "issue_number"),
            "prop_used": parse_bool(item.get("prop_used"), "prop_used"),
            "release_year": parse_int(item.get("release_year"), "release_year"),
            "genre_id": genre_id,
        },
    )

    _upsert_features(
        cur, "MemorabiliaFeatures", "memorabilia_id", feature_id,
        [
            'asset_listing_id', 'memorabilia_type_id', 'title', 'personality_id',
            'autographed', 'signed_by', 'authentication_id', 'certification_number',
            'year_of_issuance', 'condition_id', 'dimensions', 'materials_id',
            'limited_edition', 'edition_number', 'provenance', 'manufacturer_id',
            'sports_feature_id', 'automotive_features_id', 'pop_culture_features_id', 'sponsor_logos_id',
        ],
        (
            asset_listing_id,
            memorabilia_type_id,
            optional_text(item.get("title"), "title"),
            personality_id,
            parse_bool(item.get("autographed"), "autographed"),
            required_text(item.get("signed_by"), "signed_by"),
            authentication_id,
            required_text(item.get("certification_number"), "certification_number"),
            # v2: nullable, as the SOT allows ("integer or null").
            parse_int(item.get("year_of_issuance"), "year_of_issuance"),
            condition_id,
            required_text(item.get("dimensions"), "dimensions"),
            materials_id,
            parse_bool(item.get("limited_edition"), "limited_edition"),
            required_text(item.get("edition_number"), "edition_number"),
            required_text(item.get("provenance"), "provenance"),
            manufacturer_id,
            sports_feature_id,
            automotive_features_id,
            pop_culture_features_id,
            sponsor_logos_id,
        ),
    )


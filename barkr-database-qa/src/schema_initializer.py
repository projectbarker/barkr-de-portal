from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .schema_manifest import EXPECTED_TABLE_COUNT, SchemaCoverage, calculate_schema_coverage
from .jewelry_loader import LOOKUPS as JEWELRY_LOOKUPS
from .watch_loader import LOOKUPS as WATCH_LOOKUPS, BOOLEAN_FIELDS as WATCH_BOOLEAN_FIELDS
from .car_loader import LOOKUPS as CAR_LOOKUPS


class SchemaInitializationError(RuntimeError):
    pass


@dataclass(frozen=True)
class SchemaStatus:
    ddl_path: Path
    coverage: SchemaCoverage
    initialized: bool


def authoritative_ddl_path(project_root: Path) -> Path:
    return project_root / "verified-barkr-database.sql"


def ensure_barkr_schema(conn, project_root: Path, required_tables: tuple[str, ...], logger) -> SchemaStatus:
    ddl_path = authoritative_ddl_path(project_root).resolve()
    existing_tables = _public_table_names(conn)
    _require_collectible_migration(conn, existing_tables, required_tables)
    coverage = calculate_schema_coverage(existing_tables, required_tables)
    if coverage.is_ready:
        with conn:
            migrated = _ensure_artwork_listing_link(conn, required_tables, logger)
            migrated = _ensure_jewelry_schema(conn, required_tables, logger) or migrated
            migrated = _ensure_watch_schema(conn, required_tables, logger) or migrated
            migrated = _ensure_car_schema(conn, required_tables, logger) or migrated
        logger.info("Schema already initialized: %s/%s required tables exist", len(coverage.existing_tables), len(required_tables))
        return SchemaStatus(ddl_path=ddl_path, coverage=coverage, initialized=migrated)

    if not ddl_path.exists():
        raise SchemaInitializationError(_missing_ddl_message(ddl_path, coverage))

    logger.info("Initializing Barkr schema from %s", ddl_path)
    logger.info("Missing required Barkr tables: %s", ", ".join(coverage.missing_tables))
    sql_text = ddl_path.read_text(encoding="utf-8")
    sql_text = _missing_table_ddl(sql_text, existing_tables, required_tables)
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(sql_text)
            _ensure_artwork_listing_link(conn, required_tables, logger)
            _ensure_jewelry_schema(conn, required_tables, logger)
            _ensure_watch_schema(conn, required_tables, logger)
            _ensure_car_schema(conn, required_tables, logger)
            refreshed = inspect_schema_coverage(conn, required_tables)
            if not refreshed.is_ready:
                raise SchemaInitializationError(
                    "Authoritative DDL executed, but required Barkr tables are still missing: "
                    + ", ".join(refreshed.missing_tables)
                )
    except Exception:
        logger.exception("Schema initialization failed; transaction rolled back")
        raise

    return SchemaStatus(ddl_path=ddl_path, coverage=refreshed, initialized=True)


def _require_collectible_migration(conn, existing_tables, required_tables):
    """Never silently create an empty replacement for legacy collectible data."""
    message = "Apply sql/migrations/20261228_card_memorabilia_v2.sql explicitly to reconcile the existing schema."
    if "CardFeatures" in required_tables and "LeagueTeam" in existing_tables:
        raise SchemaInitializationError(message)
    for table in ("CardFeatures", "MemorabiliaFeatures"):
        if table not in existing_tables or table not in required_tables:
            continue
        with conn.cursor() as cur:
            cur.execute(f"SELECT column_name, is_nullable FROM information_schema.columns "
                        f"WHERE table_schema='public' AND table_name='{table}'")
            columns = dict(cur.fetchall())
        if columns and ("asset_listing_id" not in columns
                        or (table == "MemorabiliaFeatures" and columns.get("year_of_issuance") == "NO")
                        or (table == "CardFeatures" and any(columns.get(key) == "NO" for key in ("player_id", "league_team_id")))):
            raise SchemaInitializationError(message)


def _ensure_car_schema(conn, required_tables, logger) -> bool:
    """Retain legacy Car links; reloading JSON IDs attaches generalized listings."""
    if "CarFeatures" not in required_tables:
        return False
    with conn.cursor() as cur:
        cur.execute("""SELECT column_name, is_nullable FROM information_schema.columns
            WHERE table_schema='public' AND table_name='CarFeatures'""")
        columns = dict(cur.fetchall())
        if not columns:
            return False
        changed = False
        if "asset_listing_id" not in columns:
            cur.execute('ALTER TABLE public."CarFeatures" ADD COLUMN asset_listing_id uuid REFERENCES public."AssetListing"(asset_listing_id)')
            changed = True
        if columns.get("auction_lot_id") == "NO":
            cur.execute('ALTER TABLE public."CarFeatures" ALTER COLUMN auction_lot_id DROP NOT NULL')
            changed = True
        _synchronize_identities(cur, {"AssetType": "asset_type_id", "Location": "location_id", "Currency": "currency_id",
                                    "CarFeatures": "car_id", **{table: pk for table, (pk, _) in CAR_LOOKUPS.items()}})
        if changed:
            logger.info("Car listing link aligned with CarV2; legacy links, required references and existing data preserved.")
        return changed


def _ensure_artwork_listing_link(conn, required_tables, logger) -> bool:
    """Allow old Artwork rows and new listings to coexist during input reload.

    Retain the old FK and its values. New generalized rows do not require an
    AuctionLot. Existing rows acquire their listing link when reloaded by ID.
    """
    if "ArtworkFeatures" not in required_tables:
        return False
    with conn.cursor() as cur:
        cur.execute("""SELECT column_name, is_nullable FROM information_schema.columns
            WHERE table_schema='public' AND table_name='ArtworkFeatures'""")
        columns = dict(cur.fetchall())
        if columns:
            _synchronize_artwork_identities(cur)
        changed = False
        if columns.get("unit_id") == "NO":
            cur.execute('ALTER TABLE public."ArtworkFeatures" ALTER COLUMN unit_id DROP NOT NULL')
            logger.info("Artwork unit reference made nullable for records without dimensions; existing values and FK constraints preserved.")
            changed = True
        if "auction_lot_id" not in columns:
            return changed
        if "asset_listing_id" not in columns:
            cur.execute('''ALTER TABLE public."ArtworkFeatures" ADD COLUMN asset_listing_id uuid
                REFERENCES public."AssetListing"(asset_listing_id)''')
            changed = True
        if columns["auction_lot_id"] == "NO":
            cur.execute('ALTER TABLE public."ArtworkFeatures" ALTER COLUMN auction_lot_id DROP NOT NULL')
            changed = True
        if changed:
            logger.info("Artwork listing link added; existing auction links and data preserved. Reload input to populate new links.")
        return changed


def _synchronize_artwork_identities(cur) -> None:
    """Old loaders supplied explicit IDs; advance lagging identity sequences.

    Never reduce a sequence or change stored IDs. Table locks prevent concurrent
    inserts while checking the maximum and the identity state.
    """
    lookups = {
        "AssetType": "asset_type_id", "Location": "location_id", "Currency": "currency_id",
        "ArtworkMedium": "medium_id", "ArtworkMaterial": "material_id",
        "ArtworkUnit": "unit_id", "Authorship": "authorship_id",
    }
    _synchronize_identities(cur, lookups)


def _ensure_jewelry_schema(conn, required_tables, logger) -> bool:
    if "JewelryFeatures" not in required_tables:
        return False
    with conn.cursor() as cur:
        cur.execute("""SELECT table_name, column_name, is_nullable FROM information_schema.columns
            WHERE table_schema='public' AND table_name IN ('JewelryFeatures','JewelryDiamond','JewelryPearl')""")
        columns = {(table, column): nullable for table, column, nullable in cur.fetchall()}
        if ("JewelryFeatures", "jewelry_id") not in columns:
            return False
        changed = False
        additions = [
            ("JewelryFeatures", "asset_listing_id", 'uuid REFERENCES public."AssetListing"(asset_listing_id)'),
            ("JewelryDiamond", "diamond_certificate", "integer"),
            ("JewelryDiamond", "diamond_potential", "integer"),
            ("JewelryPearl", "pearl_diameter", "numeric"),
        ]
        for table, column, definition in additions:
            if (table, column) not in columns:
                cur.execute(f'ALTER TABLE public."{table}" ADD COLUMN "{column}" {definition}')
                changed = True
        if columns.get(("JewelryFeatures", "auction_lot_id")) == "NO":
            cur.execute('ALTER TABLE public."JewelryFeatures" ALTER COLUMN auction_lot_id DROP NOT NULL')
            changed = True
        for fk, _fields in JEWELRY_LOOKUPS.values():
            if columns.get(("JewelryFeatures", fk)) == "NO":
                cur.execute(f'ALTER TABLE public."JewelryFeatures" ALTER COLUMN "{fk}" DROP NOT NULL')
                changed = True
        _synchronize_identities(cur, {
            "AssetType": "asset_type_id", "Location": "location_id", "Currency": "currency_id",
            "JewelryFeatures": "jewelry_id", "JewelryBrand": "brand_identifier_id",
            "JewelryModel": "model_identifier_id", "JewelryCollection": "collection_identifier_id",
            "JewelryCountry": "country_id", "JewelryPrimary": "primary_id", "JewelryGemstone": "gemstone_id",
            "JewelryDiamond": "diamond_id", "JewelryPearl": "pearl_id", "JewelryEnamel": "enamel_id",
        })
        if changed:
            logger.info("Jewelry schema aligned, including nullable lookup references; existing rows and foreign key constraints preserved.")
        return changed


def _ensure_watch_schema(conn, required_tables, logger) -> bool:
    """Keep legacy Watch rows while new/reloaded records acquire listing links."""
    if "WatchFeatures" not in required_tables:
        return False
    with conn.cursor() as cur:
        cur.execute("""SELECT column_name, is_nullable FROM information_schema.columns
            WHERE table_schema='public' AND table_name='WatchFeatures'""")
        columns = dict(cur.fetchall())
        if not columns:
            return False
        changed = False
        if "asset_listing_id" not in columns:
            cur.execute('ALTER TABLE public."WatchFeatures" ADD COLUMN asset_listing_id uuid REFERENCES public."AssetListing"(asset_listing_id)')
            changed = True
        if columns.get("auction_lot_id") == "NO":
            cur.execute('ALTER TABLE public."WatchFeatures" ALTER COLUMN auction_lot_id DROP NOT NULL')
            changed = True
        for field in (*WATCH_BOOLEAN_FIELDS, *(pk for pk, _ in WATCH_LOOKUPS.values())):
            if columns.get(field) == "NO":
                cur.execute(f'ALTER TABLE public."WatchFeatures" ALTER COLUMN "{field}" DROP NOT NULL')
                changed = True
        cur.execute("""SELECT column_name, is_nullable FROM information_schema.columns
            WHERE table_schema='public' AND table_name='WatchBrandModel'""")
        brand_columns = dict(cur.fetchall())
        for field in ("brand", "model"):
            if brand_columns.get(field) == "NO":
                cur.execute(f'ALTER TABLE public."WatchBrandModel" ALTER COLUMN "{field}" DROP NOT NULL')
                changed = True
        _synchronize_identities(cur, {
            "AssetType": "asset_type_id", "Location": "location_id", "Currency": "currency_id",
            "WatchBrandModel": "brand_model_id", "WatchCaseMaterial": "case_material_id",
            "WatchBandMaterial": "band_material_id", "WatchDialColor": "dial_color_id", "WatchGoldType": "gold_type_id",
        })
        if changed:
            logger.info("Watch listing link and nullable attributes aligned; existing auction links, feature IDs, rows and FK constraints preserved.")
        return changed


def _synchronize_identities(cur, lookups) -> None:
    for table, pk in lookups.items():
        cur.execute(f'LOCK TABLE public."{table}" IN SHARE ROW EXCLUSIVE MODE')
        cur.execute(
            f'SELECT pg_get_serial_sequence(%s, %s), COALESCE(MAX("{pk}"), 0) FROM public."{table}"',
            (f'public."{table}"', pk),
        )
        sequence, maximum = cur.fetchone()
        if sequence and maximum:
            # The qualified sequence name comes from PostgreSQL, never input JSON.
            cur.execute(f"SELECT last_value, is_called FROM {sequence}")
            last_value, is_called = cur.fetchone()
            if maximum > last_value or (maximum == last_value and not is_called):
                cur.execute("SELECT setval(%s::regclass, %s, true)", (sequence, maximum))


def _missing_table_ddl(sql_text: str, existing_tables: set[str], required_tables: tuple[str, ...]) -> str:
    """Filter this project's pg_dump blocks without changing existing tables.

    Keep the dump order and all definitions for new tables, including identities
    and foreign keys. Include all absent dump tables so dependencies are present,
    just as on an empty-database initialization. Reject unfamiliar dump objects
    rather than executing unclassified SQL against a partially populated schema.
    """
    blocks = re.split(r"^-- TOC entry [^\n]*\n", sql_text, flags=re.MULTILINE)
    if len(blocks) == 1:
        raise SchemaInitializationError("Authoritative DDL must contain pg_dump TOC entry blocks.")
    definitions = []
    created_tables = set()
    for block in blocks[1:]:
        statement = "\n".join(line for line in block.splitlines() if not line.lstrip().startswith("--")).strip()
        if not statement:
            continue
        match = re.match(r'(CREATE TABLE|ALTER TABLE(?: ONLY)?) public\."((?:[^"]|"")+)"\s', statement)
        if not match:
            index = re.match(r'CREATE (?:UNIQUE )?INDEX "(?:[^"]|"")+" ON public\."((?:[^"]|"")+)"\s', statement)
            if index:
                definitions.append((index.group(1).replace('""', '"'), statement))
                continue
        if not match:
            raise SchemaInitializationError("Unsupported authoritative DDL block: " + statement.splitlines()[0])
        table = match.group(2).replace('""', '"')
        if match.group(1) == "CREATE TABLE":
            created_tables.add(table)
        definitions.append((table, statement))
    unavailable = set(required_tables) - existing_tables - created_tables
    if unavailable:
        raise SchemaInitializationError(
            "Required tables are absent from authoritative DDL: " + ", ".join(sorted(unavailable))
            + ". Supply an updated verified-barkr-database.sql matching the QA schema. "
            "No schema changes were executed."
        )
    # pg_dump clears search_path. Keep that setting transaction-local so the
    # loader/verifier can still resolve their quoted public tables after commit.
    preamble = blocks[0].replace("set_config('search_path', '', false)", "set_config('search_path', '', true)")
    return preamble + "\n" + "\n\n".join(
        statement for table, statement in definitions if table not in existing_tables
    )


def inspect_schema_coverage(conn, required_tables: tuple[str, ...]) -> SchemaCoverage:
    existing = _public_table_names(conn)
    return calculate_schema_coverage(existing, required_tables)


def _public_table_names(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
            """
        )
        return {row[0] for row in cur.fetchall()}


def _missing_ddl_message(ddl_path: Path, coverage: SchemaCoverage) -> str:
    return (
        "Full Barkr schema initialization requires\n"
        "verified-barkr-database.sql.\n\n"
        f"Expected location:\n{ddl_path}\n\n"
        f"Existing Barkr tables: {len(coverage.existing_tables)}/{EXPECTED_TABLE_COUNT}\n"
        f"Missing Barkr tables: {len(coverage.missing_tables)}/{EXPECTED_TABLE_COUNT}\n\n"
        "No schema was invented and no input data was modified."
    )

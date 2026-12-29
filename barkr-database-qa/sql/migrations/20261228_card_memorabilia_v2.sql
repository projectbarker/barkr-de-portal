-- Reconciles the supplied development schema with the supplied v2 loaders.
-- Apply explicitly to the intended database during a maintenance window.
-- Does not run from the portal or from schema initialization.
-- Legacy scalar references and auction links are retained; no rows are deleted.
BEGIN;

DO $$
BEGIN
    IF to_regclass('public."LeagueTeam"') IS NOT NULL THEN
        IF to_regclass('public."CardLeagueTeam"') IS NOT NULL THEN
            RAISE EXCEPTION 'Both LeagueTeam and CardLeagueTeam exist; reconcile their IDs before migrating';
        END IF;
        ALTER TABLE public."LeagueTeam" RENAME TO "CardLeagueTeam";
    END IF;
END $$;

ALTER TABLE public."CardFeatures"
    ADD COLUMN IF NOT EXISTS asset_listing_id uuid REFERENCES public."AssetListing"(asset_listing_id);
ALTER TABLE public."MemorabiliaFeatures"
    ADD COLUMN IF NOT EXISTS asset_listing_id uuid REFERENCES public."AssetListing"(asset_listing_id),
    ADD COLUMN IF NOT EXISTS memorabilia_type_id bigint REFERENCES public."MemorabiliaType"(memorabilia_type_id);
DO $$
DECLARE legacy_column text;
BEGIN
    FOREACH legacy_column IN ARRAY ARRAY['player_id', 'league_team_id'] LOOP
        IF EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema='public' AND table_name='CardFeatures' AND column_name=legacy_column) THEN
            EXECUTE format('ALTER TABLE public."CardFeatures" ALTER COLUMN %I DROP NOT NULL', legacy_column);
        END IF;
    END LOOP;
END $$;
ALTER TABLE public."MemorabiliaFeatures" ALTER COLUMN year_of_issuance DROP NOT NULL;

DO $$
DECLARE feature_table text;
BEGIN
    FOREACH feature_table IN ARRAY ARRAY['CardFeatures', 'MemorabiliaFeatures'] LOOP
        IF EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema='public' AND table_name=feature_table AND column_name='auction_lot_id') THEN
            EXECUTE format('ALTER TABLE public.%I ALTER COLUMN auction_lot_id DROP NOT NULL', feature_table);
        END IF;
    END LOOP;
END $$;

CREATE TABLE IF NOT EXISTS public."CardFeaturesPlayer" (
    card_id uuid NOT NULL REFERENCES public."CardFeatures"(card_id),
    player_id bigint NOT NULL REFERENCES public."CardPlayer"(player_id),
    player_order integer NOT NULL CHECK (player_order > 0),
    PRIMARY KEY (card_id, player_id),
    UNIQUE (card_id, player_order)
);
CREATE TABLE IF NOT EXISTS public."CardFeaturesLeagueTeam" (
    card_id uuid NOT NULL REFERENCES public."CardFeatures"(card_id),
    league_team_id bigint NOT NULL REFERENCES public."CardLeagueTeam"(league_team_id),
    team_order integer NOT NULL CHECK (team_order > 0),
    PRIMARY KEY (card_id, league_team_id),
    UNIQUE (card_id, team_order)
);

-- Lock out writes while taking the legacy snapshot. Re-running keeps existing links.
LOCK TABLE public."CardFeatures", public."CardFeaturesPlayer", public."CardFeaturesLeagueTeam"
    IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema='public' AND table_name='CardFeatures' AND column_name='player_id') THEN
        INSERT INTO public."CardFeaturesPlayer" (card_id, player_id, player_order)
        SELECT cf.card_id, cf.player_id, 1 FROM public."CardFeatures" cf
        WHERE cf.player_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM public."CardFeaturesPlayer" link WHERE link.card_id=cf.card_id);
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema='public' AND table_name='CardFeatures' AND column_name='league_team_id') THEN
        INSERT INTO public."CardFeaturesLeagueTeam" (card_id, league_team_id, team_order)
        SELECT cf.card_id, cf.league_team_id, 1 FROM public."CardFeatures" cf
        WHERE cf.league_team_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM public."CardFeaturesLeagueTeam" link WHERE link.card_id=cf.card_id);
    END IF;
END $$;

-- Existing legacy rows are not assigned invented listing or category values.
-- Reload/reconcile them from source JSON to populate those new links.
COMMIT;

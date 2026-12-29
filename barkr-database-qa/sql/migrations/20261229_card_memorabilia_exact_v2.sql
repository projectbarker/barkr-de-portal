-- Align the legacy test schema with Database_Updated_barkr-unified-db-v2.sql.
-- Run in one caller-owned transaction, after a backup, using a table-owner login.
-- Set LOCAL barkr.expected_database to the explicitly authorized target first.
-- No source files are loaded. Existing scalar Card references are moved to links.
-- BUAD_staging is verification-only and is explicitly forbidden as a target.

DO $$
BEGIN
    IF lower(current_database()) = 'buad_staging'
       OR current_database() IS DISTINCT FROM nullif(current_setting('barkr.expected_database', true), '') THEN
        RAISE EXCEPTION 'Migration target is not authorized; BUAD_staging is always forbidden';
    END IF;
END $$;

LOCK TABLE public."CardFeatures", public."CardPlayer", public."MemorabiliaFeatures"
    IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF to_regclass('public."LeagueTeam"') IS NOT NULL THEN
        IF to_regclass('public."CardLeagueTeam"') IS NOT NULL THEN
            RAISE EXCEPTION 'Both LeagueTeam and CardLeagueTeam exist; reconcile identities before migration';
        END IF;
        ALTER TABLE public."LeagueTeam" RENAME TO "CardLeagueTeam";
    END IF;
    IF to_regclass('public."CardLeagueTeam"') IS NULL THEN
        RAISE EXCEPTION 'The Card league/team lookup is missing';
    END IF;
    IF to_regclass('public."LeagueTeam_league_team_id_seq"') IS NOT NULL THEN
        ALTER SEQUENCE public."LeagueTeam_league_team_id_seq" RENAME TO "CardLeagueTeam_league_team_id_seq";
    END IF;
    IF EXISTS (SELECT 1 FROM pg_constraint
               WHERE conrelid='public."CardLeagueTeam"'::regclass AND conname='LeagueTeam_pkey') THEN
        ALTER TABLE public."CardLeagueTeam" RENAME CONSTRAINT "LeagueTeam_pkey" TO "CardLeagueTeam_pkey";
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS public."CardFeaturesPlayer" (
    card_id uuid NOT NULL,
    player_id bigint NOT NULL,
    player_order integer DEFAULT 1 NOT NULL,
    CONSTRAINT "CardFeaturesPlayer_pkey" PRIMARY KEY (card_id, player_id),
    CONSTRAINT "CardFeaturesPlayer_player_order_check" CHECK (player_order >= 1),
    CONSTRAINT "CardFeaturesPlayer_card_id_fkey" FOREIGN KEY (card_id)
        REFERENCES public."CardFeatures"(card_id) ON DELETE CASCADE,
    CONSTRAINT "CardFeaturesPlayer_player_id_fkey" FOREIGN KEY (player_id)
        REFERENCES public."CardPlayer"(player_id)
);
CREATE TABLE IF NOT EXISTS public."CardFeaturesLeagueTeam" (
    card_id uuid NOT NULL,
    league_team_id bigint NOT NULL,
    team_order integer DEFAULT 1 NOT NULL,
    CONSTRAINT "CardFeaturesLeagueTeam_pkey" PRIMARY KEY (card_id, league_team_id),
    CONSTRAINT "CardFeaturesLeagueTeam_team_order_check" CHECK (team_order >= 1),
    CONSTRAINT "CardFeaturesLeagueTeam_card_id_fkey" FOREIGN KEY (card_id)
        REFERENCES public."CardFeatures"(card_id) ON DELETE CASCADE,
    CONSTRAINT "CardFeaturesLeagueTeam_league_team_id_fkey" FOREIGN KEY (league_team_id)
        REFERENCES public."CardLeagueTeam"(league_team_id)
);
LOCK TABLE public."CardFeaturesPlayer", public."CardFeaturesLeagueTeam" IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema='public' AND table_name='CardFeatures' AND column_name='player_id') THEN
        INSERT INTO public."CardFeaturesPlayer" (card_id, player_id, player_order)
        SELECT cf.card_id, cf.player_id,
            COALESCE((SELECT MAX(link.player_order) FROM public."CardFeaturesPlayer" link WHERE link.card_id=cf.card_id), 0) + 1
        FROM public."CardFeatures" cf WHERE cf.player_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM public."CardFeaturesPlayer" link
                          WHERE link.card_id=cf.card_id AND link.player_id=cf.player_id);
        IF EXISTS (SELECT card_id, player_id FROM public."CardFeatures" WHERE player_id IS NOT NULL
                   EXCEPT SELECT card_id, player_id FROM public."CardFeaturesPlayer") THEN
            RAISE EXCEPTION 'Legacy player references were not preserved';
        END IF;
        ALTER TABLE public."CardFeatures" DROP COLUMN player_id;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema='public' AND table_name='CardFeatures' AND column_name='league_team_id') THEN
        INSERT INTO public."CardFeaturesLeagueTeam" (card_id, league_team_id, team_order)
        SELECT cf.card_id, cf.league_team_id,
            COALESCE((SELECT MAX(link.team_order) FROM public."CardFeaturesLeagueTeam" link WHERE link.card_id=cf.card_id), 0) + 1
        FROM public."CardFeatures" cf WHERE cf.league_team_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM public."CardFeaturesLeagueTeam" link
                          WHERE link.card_id=cf.card_id AND link.league_team_id=cf.league_team_id);
        IF EXISTS (SELECT card_id, league_team_id FROM public."CardFeatures" WHERE league_team_id IS NOT NULL
                   EXCEPT SELECT card_id, league_team_id FROM public."CardFeaturesLeagueTeam") THEN
            RAISE EXCEPTION 'Legacy team references were not preserved';
        END IF;
        ALTER TABLE public."CardFeatures" DROP COLUMN league_team_id;
    END IF;
END $$;

ALTER TABLE public."MemorabiliaFeatures" ALTER COLUMN year_of_issuance DROP NOT NULL;
CREATE INDEX IF NOT EXISTS "CardFeaturesPlayer_player_id_idx" ON public."CardFeaturesPlayer" USING btree (player_id);
CREATE INDEX IF NOT EXISTS "CardFeaturesLeagueTeam_league_team_id_idx" ON public."CardFeaturesLeagueTeam" USING btree (league_team_id);

-- The portal's login gets on the new link tables exactly the table privileges it already
-- holds on CardFeatures (barkr_qa has no default privileges, so it would otherwise get none).
DO $$
DECLARE privilege text;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='DE_portal') THEN
        FOREACH privilege IN ARRAY ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'] LOOP
            IF has_table_privilege('DE_portal', 'public."CardFeatures"', privilege) THEN
                EXECUTE format('GRANT %s ON public."CardFeaturesPlayer", public."CardFeaturesLeagueTeam" TO "DE_portal"',
                               privilege);
            END IF;
        END LOOP;
    END IF;
END $$;

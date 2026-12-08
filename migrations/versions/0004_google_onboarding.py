"""Create Google identities, onboarding state, sessions and initial wallet accounting."""

from alembic import op

revision = "0004_google_onboarding"
down_revision = "0003_support_requests"
branch_labels = None
depends_on = None

USER_TABLES = (
    "users", "profiles", "sessions", "consents", "parental_consents", "wallets",
    "notifications", "usage_events", "usage_counters", "feature_usage",
)
FUNCTIONS = (
    "fn_google_login(text,text,text,text,text,text)",
    "fn_rotate_session(text,text)",
    "fn_revoke_session(text)",
    "fn_revoke_access_session(uuid,uuid)",
    "fn_ack_disclaimer(uuid,text)",
    "fn_set_age_bracket(uuid,text)",
    "fn_complete_onboarding(uuid,text,text)",
    "fn_set_consent_status(uuid,text)",
    "fn_select_mode(uuid,text)",
    "fn_purge_age_blocked(uuid,text)",
)
USER_CONTEXT = "NULLIF(current_setting('app.user_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.users (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            google_sub text NOT NULL UNIQUE, email text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            last_login timestamptz NOT NULL DEFAULT now(), deleted_at timestamptz
        );
        CREATE TABLE public.profiles (
            user_id uuid PRIMARY KEY REFERENCES public.users ON DELETE CASCADE,
            display_name text NOT NULL, avatar_url text,
            language text NOT NULL DEFAULT 'en' CHECK (language IN ('en','hi')),
            ui_mode text CHECK (ui_mode IN ('simple','advanced')),
            age_bracket text CHECK (age_bracket IN ('under_15','15_17','18_24','25_34','35_44','45_54','55_plus')),
            is_minor boolean NOT NULL DEFAULT false,
            consent_status text NOT NULL DEFAULT 'n/a' CHECK (consent_status IN ('n/a','pending','active','revoked')),
            experience text CHECK (experience IN ('new','3_months','6_months','1_year','3_years','3_plus')),
            disclaimer_version text, disclaimer_ack_at timestamptz,
            onboarding_step smallint NOT NULL DEFAULT 1 CHECK (onboarding_step BETWEEN 1 AND 4)
        );
        CREATE TABLE public.sessions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
            refresh_hash text NOT NULL UNIQUE, ua_hash text NOT NULL,
            expires_at timestamptz NOT NULL, revoked_at timestamptz
        );
        CREATE INDEX sessions_user_idx ON public.sessions (user_id);
        CREATE TABLE public.consents (
            user_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
            type text NOT NULL CHECK (type IN ('disclaimer','privacy','terms','ai_third_party')),
            version text NOT NULL, accepted_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, type, version)
        );
        CREATE TABLE public.parental_consents (
            user_id uuid PRIMARY KEY REFERENCES public.users ON DELETE CASCADE,
            parent_email_hash text NOT NULL, status text NOT NULL CHECK (status IN ('pending','active','revoked')),
            requested_at timestamptz NOT NULL DEFAULT now(), verified_at timestamptz
        );
        CREATE TABLE public.wallets (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
            currency text NOT NULL DEFAULT 'INR' CHECK (currency = 'INR'),
            initial_paise bigint NOT NULL CHECK (initial_paise >= 0),
            cash_paise bigint NOT NULL CHECK (cash_paise >= 0),
            status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived'))
        );
        CREATE UNIQUE INDEX wallets_one_active_per_user ON public.wallets (user_id) WHERE status = 'active';
        CREATE TABLE public.ledger (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            wallet_id uuid NOT NULL REFERENCES public.wallets ON DELETE CASCADE,
            ref_type text NOT NULL, ref_id uuid, delta_paise bigint NOT NULL,
            balance_after bigint NOT NULL CHECK (balance_after >= 0),
            ts timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ledger_wallet_idx ON public.ledger (wallet_id);
        CREATE UNIQUE INDEX ledger_one_initial_credit ON public.ledger (wallet_id) WHERE ref_type = 'initial_credit';
        CREATE TABLE public.notifications (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
            type text NOT NULL, payload jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(), read_at timestamptz
        );
        CREATE INDEX notifications_user_idx ON public.notifications (user_id);
        CREATE TABLE public.usage_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
            feature_key text NOT NULL, event text NOT NULL, meta jsonb NOT NULL DEFAULT '{}',
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX usage_events_user_idx ON public.usage_events (user_id);
        CREATE TABLE public.usage_counters (
            user_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
            day date NOT NULL, metric text NOT NULL, count bigint NOT NULL CHECK (count >= 0),
            PRIMARY KEY (user_id, day, metric)
        );
        CREATE TABLE public.feature_usage (
            user_id uuid NOT NULL REFERENCES public.users ON DELETE CASCADE,
            feature_key text NOT NULL, first_used_at timestamptz NOT NULL,
            last_used_at timestamptz NOT NULL, use_count bigint NOT NULL CHECK (use_count > 0),
            PRIMARY KEY (user_id, feature_key)
        );
        CREATE TABLE public.deletion_ledger (
            user_hash text PRIMARY KEY, deleted_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE public.age_block_counts (
            day date PRIMARY KEY, count bigint NOT NULL CHECK (count >= 0)
        );
        ALTER TABLE public.support_requests ADD CONSTRAINT support_user_fk
            FOREIGN KEY (user_id) REFERENCES public.users ON DELETE SET NULL;
    """)
    for table in USER_TABLES:
        identity_column = "id" if table == "users" else "user_id"
        op.execute(f"REVOKE ALL ON public.{table} FROM PUBLIC, app_user_ops, app_server_ops")
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY own_rows ON public.{table} TO app_user_ops, app_server_ops
                USING ({identity_column} = {USER_CONTEXT})
                WITH CHECK ({identity_column} = {USER_CONTEXT})
        """)
        if table not in {"sessions", "parental_consents", "users"}:
            op.execute(f"GRANT SELECT ON public.{table} TO app_user_ops, app_server_ops")
    op.execute("""
        REVOKE ALL ON public.ledger, public.deletion_ledger, public.age_block_counts
            FROM PUBLIC, app_user_ops, app_server_ops;
        GRANT SELECT (id, created_at, deleted_at) ON public.users TO app_user_ops, app_server_ops;
        GRANT SELECT (id, user_id, expires_at, revoked_at) ON public.sessions TO app_user_ops, app_server_ops;
        GRANT SELECT (user_id, status, requested_at, verified_at)
            ON public.parental_consents TO app_user_ops, app_server_ops;
        GRANT UPDATE (display_name, avatar_url, language, ui_mode) ON public.profiles TO app_user_ops;
        ALTER TABLE public.ledger ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_ledger ON public.ledger FOR SELECT TO app_user_ops, app_server_ops
            USING (EXISTS (SELECT 1 FROM public.wallets WHERE id = wallet_id));
        GRANT SELECT ON public.ledger TO app_user_ops, app_server_ops;
        ALTER TABLE public.deletion_ledger ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.age_block_counts ENABLE ROW LEVEL SECURITY;
    """)
    create_functions()
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{function} TO app_server_ops")


def create_functions() -> None:
    op.execute("""
        CREATE FUNCTION public.fn_google_login(
            p_sub text, p_email text, p_name text, p_avatar text, p_refresh text, p_agent text
        ) RETURNS TABLE (account_id uuid, session_id uuid)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        DECLARE account uuid;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtext(p_sub));
            INSERT INTO public.users AS u (google_sub, email) VALUES (p_sub, p_email)
                ON CONFLICT (google_sub) DO UPDATE SET email = excluded.email, last_login = now()
                WHERE u.deleted_at IS NULL RETURNING u.id INTO account;
            IF account IS NULL THEN RETURN; END IF;
            INSERT INTO public.profiles (user_id, display_name, avatar_url) VALUES (account, p_name, p_avatar)
                ON CONFLICT (user_id) DO NOTHING;
            WITH new_wallet AS (
                INSERT INTO public.wallets (user_id, initial_paise, cash_paise)
                    VALUES (account, 50000000, 50000000)
                    ON CONFLICT (user_id) WHERE status = 'active' DO NOTHING RETURNING id
            )
            INSERT INTO public.ledger (wallet_id, ref_type, delta_paise, balance_after)
                SELECT id, 'initial_credit', 50000000, 50000000 FROM new_wallet;
            INSERT INTO public.usage_events (user_id, feature_key, event) VALUES (account, 'auth', 'login');
            RETURN QUERY INSERT INTO public.sessions AS s (user_id, refresh_hash, ua_hash, expires_at)
                VALUES (account, p_refresh, p_agent, now() + interval '30 days')
                RETURNING s.user_id, s.id;
        END;
        $fn$;

        CREATE FUNCTION public.fn_rotate_session(p_current text, p_new text)
        RETURNS TABLE (account_id uuid, session_id uuid)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
            UPDATE public.sessions s SET refresh_hash = p_new, expires_at = now() + interval '30 days'
              FROM public.users u
              WHERE s.refresh_hash = p_current AND s.expires_at > now() AND s.revoked_at IS NULL
                AND u.id = s.user_id AND u.deleted_at IS NULL
              RETURNING s.user_id, s.id;
        $fn$;
        CREATE FUNCTION public.fn_revoke_session(p_current text) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
            UPDATE public.sessions SET revoked_at = now() WHERE refresh_hash = p_current AND revoked_at IS NULL;
        $fn$;
        CREATE FUNCTION public.fn_revoke_access_session(p_user uuid, p_session uuid) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
            UPDATE public.sessions SET revoked_at = now()
                WHERE user_id = p_user AND id = p_session AND revoked_at IS NULL;
        $fn$;
    """)
    op.execute(f"""
        CREATE FUNCTION public.fn_ack_disclaimer(p_user uuid, p_version text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        BEGIN
            IF p_user IS DISTINCT FROM {USER_CONTEXT} THEN RETURN false; END IF;
            UPDATE public.profiles SET disclaimer_version = p_version, disclaimer_ack_at = now(),
                onboarding_step = greatest(onboarding_step, 2)
                WHERE user_id = p_user AND disclaimer_version IS DISTINCT FROM p_version;
            IF FOUND THEN
                INSERT INTO public.consents (user_id, type, version) VALUES (p_user, 'disclaimer', p_version)
                    ON CONFLICT DO NOTHING;
                INSERT INTO public.usage_events (user_id, feature_key, event, meta)
                    VALUES (p_user, 'onboarding', 'onboarding_step', '{{"step": 1}}');
            END IF;
            RETURN EXISTS (SELECT 1 FROM public.profiles WHERE user_id = p_user AND disclaimer_version = p_version);
        END;
        $fn$;
        CREATE FUNCTION public.fn_set_age_bracket(p_user uuid, p_age text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        BEGIN
            IF p_user IS DISTINCT FROM {USER_CONTEXT} OR p_age NOT IN ('18_24','25_34','35_44','45_54','55_plus')
                THEN RETURN false; END IF;
            UPDATE public.profiles SET age_bracket = p_age
                WHERE user_id = p_user AND onboarding_step = 2 AND age_bracket IS NULL;
            RETURN FOUND;
        END;
        $fn$;
        CREATE FUNCTION public.fn_complete_onboarding(p_user uuid, p_experience text, p_language text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        BEGIN
            IF p_user IS DISTINCT FROM {USER_CONTEXT} THEN RETURN false; END IF;
            UPDATE public.profiles SET experience = p_experience, language = p_language, onboarding_step = 3
                WHERE user_id = p_user AND onboarding_step = 2 AND age_bracket IS NOT NULL AND NOT is_minor;
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO public.usage_events (user_id, feature_key, event, meta)
                VALUES (p_user, 'onboarding', 'onboarding_step', '{{"step": 2}}');
            RETURN true;
        END;
        $fn$;
        CREATE FUNCTION public.fn_select_mode(p_user uuid, p_mode text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        BEGIN
            IF p_user IS DISTINCT FROM {USER_CONTEXT} THEN RETURN false; END IF;
            UPDATE public.profiles SET ui_mode = p_mode, onboarding_step = 4
                WHERE user_id = p_user AND onboarding_step = 3 AND NOT is_minor;
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO public.usage_events (user_id, feature_key, event, meta)
                VALUES (p_user, 'onboarding', 'mode_selected', jsonb_build_object('mode', p_mode));
            INSERT INTO public.usage_events (user_id, feature_key, event, meta)
                VALUES (p_user, 'onboarding', 'onboarding_step', '{{"step": 3}}');
            RETURN true;
        END;
        $fn$;
        CREATE FUNCTION public.fn_set_consent_status(p_user uuid, p_status text) RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
            UPDATE public.profiles SET consent_status = p_status
                WHERE user_id = p_user AND p_user = {USER_CONTEXT} AND is_minor;
        $fn$;
        CREATE FUNCTION public.fn_purge_age_blocked(p_user uuid, p_hash text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $fn$
        DECLARE subject text;
        BEGIN
            IF p_user IS DISTINCT FROM {USER_CONTEXT} THEN RETURN false; END IF;
            SELECT google_sub INTO subject FROM public.users WHERE id = p_user;
            IF subject IS NULL THEN RETURN false; END IF;
            PERFORM pg_advisory_xact_lock(hashtext(subject));
            DELETE FROM public.users u USING public.profiles p
                WHERE u.id = p_user AND p.user_id = u.id AND p.onboarding_step = 2 AND p.age_bracket IS NULL;
            IF NOT FOUND THEN RETURN false; END IF;
            INSERT INTO public.deletion_ledger (user_hash) VALUES (p_hash) ON CONFLICT DO NOTHING;
            INSERT INTO public.age_block_counts (day, count) VALUES ((now() AT TIME ZONE 'UTC')::date, 1)
                ON CONFLICT (day) DO UPDATE SET count = age_block_counts.count + 1;
            RETURN true;
        END;
        $fn$;
    """)


def downgrade() -> None:
    for function in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION public.{function}")
    op.execute("ALTER TABLE public.support_requests DROP CONSTRAINT support_user_fk")
    for table in ("age_block_counts", "deletion_ledger", "ledger", *reversed(USER_TABLES)):
        op.drop_table(table)

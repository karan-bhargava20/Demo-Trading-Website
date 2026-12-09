"""Account privacy workflows and restore-safe deletion records."""

from alembic import op

revision = "0008_privacy"
down_revision = "0007_trading"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.users ADD COLUMN deletion_key uuid NOT NULL DEFAULT gen_random_uuid();
        ALTER TABLE public.users ADD COLUMN inactivity_notice_at timestamptz;
        ALTER TABLE public.orders DROP CONSTRAINT orders_source_check,
            ADD CONSTRAINT orders_source_check CHECK (source IN
                ('manual','bracket','square_off','stop_out','reset','ai','account_delete'));
        CREATE TABLE public.data_requests (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid REFERENCES public.users ON DELETE SET NULL,
            requested_at timestamptz NOT NULL DEFAULT now(),
            request_day date NOT NULL DEFAULT ((now() AT TIME ZONE 'UTC')::date),
            expires_at timestamptz NOT NULL DEFAULT now() + interval '48 hours',
            archive bytea, UNIQUE(user_id,request_day)
        );
        ALTER TABLE public.data_requests ENABLE ROW LEVEL SECURITY;
        REVOKE ALL ON public.data_requests FROM PUBLIC, app_user_ops, app_server_ops;
        GRANT SELECT, INSERT (user_id), UPDATE (archive) ON public.data_requests TO app_server_ops;
        GRANT INSERT (user_id,type,version) ON public.consents TO app_server_ops;
        CREATE POLICY privacy_notice_insert ON public.consents AS RESTRICTIVE FOR INSERT TO app_server_ops
            WITH CHECK (type='privacy');
        CREATE POLICY own_requests ON public.data_requests TO app_server_ops
            USING (user_id = nullif(current_setting('app.user_id',true),'')::uuid)
            WITH CHECK (user_id = nullif(current_setting('app.user_id',true),'')::uuid);
        CREATE TABLE public.consent_proofs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            type text NOT NULL, version text NOT NULL, accepted_at timestamptz NOT NULL,
            deleted_at timestamptz NOT NULL
        );
        ALTER TABLE public.consent_proofs ENABLE ROW LEVEL SECURITY;
        REVOKE ALL ON public.consent_proofs FROM PUBLIC, app_user_ops, app_server_ops;
        CREATE FUNCTION public.fn_deletion_marker(p_key uuid) RETURNS text
        LANGUAGE sql IMMUTABLE STRICT SET search_path = pg_catalog
        AS $$ SELECT encode(sha256(convert_to('account:' || p_key::text, 'UTF8')), 'hex') $$;
        CREATE FUNCTION public.fn_privacy_identity(p_user uuid, p_sub text) RETURNS boolean
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
            SELECT EXISTS (SELECT 1 FROM public.users WHERE id=p_user AND google_sub=p_sub AND deleted_at IS NULL
                           AND id=nullif(current_setting('app.user_id',true),'')::uuid)
        $$;
        CREATE FUNCTION public.fn_account_deletion(p_user uuid) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        DECLARE marker text;
        BEGIN
            IF p_user IS DISTINCT FROM nullif(current_setting('app.user_id',true),'')::uuid THEN RETURN false; END IF;
            UPDATE public.users SET deleted_at=now() WHERE id=p_user AND deleted_at IS NULL
                RETURNING public.fn_deletion_marker(deletion_key) INTO marker;
            IF marker IS NULL THEN RETURN false; END IF;
            INSERT INTO public.deletion_ledger(user_hash) VALUES (marker)
                ON CONFLICT(user_hash) DO UPDATE SET deleted_at=now();
            UPDATE public.sessions SET revoked_at=now() WHERE user_id=p_user AND revoked_at IS NULL;
            UPDATE public.data_requests SET archive=NULL WHERE user_id=p_user;
            RETURN true;
        END $$;
        CREATE FUNCTION public.fn_restore_account(p_sub text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        DECLARE marker text;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtext(p_sub));
            UPDATE public.users SET deleted_at=NULL, last_login=now()
                WHERE google_sub=p_sub AND deleted_at > now()-interval '30 days'
                RETURNING public.fn_deletion_marker(deletion_key) INTO marker;
            IF marker IS NULL THEN RETURN false; END IF;
            DELETE FROM public.deletion_ledger WHERE user_hash=marker;
            RETURN true;
        END $$;
        CREATE FUNCTION public.fn_account_deletion_pending(p_sub text) RETURNS boolean
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
            SELECT EXISTS (SELECT 1 FROM public.users WHERE google_sub=p_sub
                           AND deleted_at > now()-interval '30 days')
        $$;
        CREATE FUNCTION public.fn_remember_hard_deletion() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        BEGIN
            INSERT INTO public.deletion_ledger(user_hash,deleted_at)
                VALUES (public.fn_deletion_marker(OLD.deletion_key),coalesce(OLD.deleted_at,now()))
                ON CONFLICT(user_hash) DO NOTHING;
            IF OLD.deleted_at IS NOT NULL THEN
                INSERT INTO public.consent_proofs(type,version,accepted_at,deleted_at)
                    SELECT type,version,accepted_at,OLD.deleted_at FROM public.consents WHERE user_id=OLD.id;
            END IF;
            DELETE FROM public.support_requests WHERE user_id=OLD.id;
            UPDATE public.data_requests SET archive=NULL WHERE user_id=OLD.id;
            RETURN OLD;
        END $$;
        CREATE TRIGGER remember_hard_deletion BEFORE DELETE ON public.users
            FOR EACH ROW EXECUTE FUNCTION public.fn_remember_hard_deletion();
        CREATE FUNCTION public.fn_privacy_export(p_user uuid) RETURNS jsonb
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
            SELECT jsonb_build_object(
                'profile', to_jsonb(p) || jsonb_build_object('email',u.email,'created_at',u.created_at,'last_login',u.last_login),
                'consents', coalesce((SELECT jsonb_agg(to_jsonb(c)) FROM public.consents c WHERE c.user_id=p_user),'[]'),
                'parental_consent', (SELECT jsonb_build_object('status',c.status,'requested_at',c.requested_at,
                    'verified_at',c.verified_at) FROM public.parental_consents c WHERE c.user_id=p_user),
                'wallets', coalesce((SELECT jsonb_agg(to_jsonb(w)) FROM public.wallets w WHERE w.user_id=p_user),'[]'),
                'orders', coalesce((SELECT jsonb_agg(to_jsonb(o) - ARRAY['idem_key','idem_body_hash','submit_result'])
                    FROM public.orders o WHERE o.user_id=p_user),'[]'),
                'fills', coalesce((SELECT jsonb_agg(to_jsonb(f)) FROM public.fills f WHERE f.user_id=p_user),'[]'),
                'trades', coalesce((SELECT jsonb_agg(to_jsonb(t)) FROM public.trades t WHERE t.user_id=p_user),'[]'),
                'positions', coalesce((SELECT jsonb_agg(to_jsonb(v)) FROM public.positions v WHERE v.user_id=p_user),'[]'),
                'ledger', coalesce((SELECT jsonb_agg(to_jsonb(l)) FROM public.ledger l JOIN public.wallets w
                    ON w.id=l.wallet_id WHERE w.user_id=p_user),'[]'),
                'risk_acks', coalesce((SELECT jsonb_agg(to_jsonb(a)) FROM public.risk_acks a WHERE a.user_id=p_user),'[]'),
                'notifications', coalesce((SELECT jsonb_agg(to_jsonb(n)) FROM public.notifications n WHERE n.user_id=p_user),'[]'),
                'support_requests', coalesce((SELECT jsonb_agg(to_jsonb(s)) FROM public.support_requests s WHERE s.user_id=p_user),'[]'),
                'usage_summary', coalesce((SELECT jsonb_agg(jsonb_build_object('event',event,'count',total)) FROM
                    (SELECT event,count(*) AS total FROM public.usage_events WHERE user_id=p_user GROUP BY event) counts),'[]'),
                'journal','[]'::jsonb
            ) FROM public.users u JOIN public.profiles p ON p.user_id=u.id
            WHERE u.id=p_user AND u.deleted_at IS NULL AND u.id=nullif(current_setting('app.user_id',true),'')::uuid
        $$;
        CREATE FUNCTION public.fn_privacy_retention() RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        DECLARE purged integer;
        BEGIN
            WITH due AS (
                UPDATE public.users SET inactivity_notice_at=now()
                    WHERE deleted_at IS NULL AND last_login<=now()-interval '12 months'
                    AND (inactivity_notice_at IS NULL OR inactivity_notice_at < last_login)
                RETURNING id
            )
            INSERT INTO public.notifications(user_id,type,payload)
                SELECT id,'account_inactive','{}'::jsonb FROM due;
            UPDATE public.data_requests SET archive=NULL WHERE expires_at<=now() AND archive IS NOT NULL;
            DELETE FROM public.data_requests WHERE requested_at<=now()-interval '12 months';
            DELETE FROM public.users WHERE deleted_at<=now()-interval '30 days';
            GET DIAGNOSTICS purged = ROW_COUNT;
            DELETE FROM public.sessions WHERE expires_at<=now()-interval '7 days';
            DELETE FROM public.tick_sequences WHERE observed_at<=now()-interval '30 days';
            DELETE FROM public.support_requests WHERE created_at<=now()-interval '12 months';
            DELETE FROM public.usage_events WHERE created_at<=now()-interval '90 days';
            DELETE FROM public.notifications WHERE created_at<=now()-interval '90 days';
            DELETE FROM public.usage_counters WHERE day<=(now() AT TIME ZONE 'UTC')::date-interval '13 months';
            DELETE FROM public.deletion_ledger WHERE deleted_at<=now()-interval '35 days';
            DELETE FROM public.consent_proofs WHERE deleted_at<=now()-interval '3 years';
            RETURN purged;
        END $$;
        CREATE FUNCTION public.fn_touch_account_activity() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        BEGIN
            UPDATE public.users SET last_login=now() WHERE id IN (
                SELECT id FROM public.users WHERE id=NEW.user_id AND deleted_at IS NULL
                    AND last_login<now()-interval '1 day' FOR UPDATE SKIP LOCKED
            );
            RETURN NEW;
        END $$;
        CREATE TRIGGER touch_account_activity AFTER UPDATE OF refresh_hash ON public.sessions
            FOR EACH ROW WHEN (OLD.refresh_hash IS DISTINCT FROM NEW.refresh_hash)
            EXECUTE FUNCTION public.fn_touch_account_activity();
        REVOKE ALL ON FUNCTION public.fn_deletion_marker(uuid),public.fn_privacy_identity(uuid,text),
            public.fn_account_deletion(uuid),public.fn_restore_account(text),public.fn_account_deletion_pending(text),
            public.fn_remember_hard_deletion(),public.fn_privacy_export(uuid),public.fn_privacy_retention(),
            public.fn_touch_account_activity() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.fn_privacy_identity(uuid,text),public.fn_account_deletion(uuid),
            public.fn_restore_account(text),public.fn_account_deletion_pending(text),public.fn_privacy_export(uuid)
            TO app_server_ops;
    """)


def downgrade() -> None:
    op.execute("""
        DROP TRIGGER remember_hard_deletion ON public.users;
        DROP TRIGGER touch_account_activity ON public.sessions;
        DROP FUNCTION public.fn_touch_account_activity();
        DROP FUNCTION public.fn_privacy_retention(),public.fn_privacy_export(uuid),public.fn_remember_hard_deletion(),
            public.fn_account_deletion_pending(text),public.fn_restore_account(text),public.fn_account_deletion(uuid),
            public.fn_privacy_identity(uuid,text),public.fn_deletion_marker(uuid);
        DROP TABLE public.data_requests,public.consent_proofs;
        DROP POLICY privacy_notice_insert ON public.consents;
        REVOKE INSERT (user_id,type,version) ON public.consents FROM app_server_ops;
        ALTER TABLE public.users DROP COLUMN deletion_key,DROP COLUMN inactivity_notice_at;
        UPDATE public.orders SET source='reset' WHERE source='account_delete';
        ALTER TABLE public.orders DROP CONSTRAINT orders_source_check,
            ADD CONSTRAINT orders_source_check CHECK (source IN
                ('manual','bracket','square_off','stop_out','reset','ai'));
    """)

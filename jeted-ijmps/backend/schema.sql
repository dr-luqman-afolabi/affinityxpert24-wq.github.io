-- JETED IJMPS — PostgreSQL 16 schema (DRAFT v0.1). Source of truth for rules: policy.json.
-- Principles: tenant-scoped (journal_id), append-only audit, immutable files, identity firewall at the data layer.
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;

CREATE TYPE ms_state AS ENUM ('DRAFT','SUBMITTED','TECHNICAL_CHECK','EDITORIAL_SCREENING','EDITOR_ASSIGNED','REVIEWERS_INVITED','IN_REVIEW','DECISION_PENDING','MINOR_REVISION','MAJOR_REVISION','REVISION_SUBMITTED','ACCEPTED','IN_PRODUCTION','PROOFING','SCHEDULED','PUBLISHED','REJECTED','WITHDRAWN');
CREATE TYPE journal_role AS ENUM ('author','reviewer','editor','eic','office','production','admin','integrity');
CREATE TYPE review_status AS ENUM ('invited','accepted','declined','expired','submitted','cancelled');
CREATE TYPE file_kind AS ENUM ('manuscript','titlepage','cover','dataset','supplementary','response','galley_pdf','galley_html','galley_xml');
CREATE TYPE decision_type AS ENUM ('accept','minor','major','reject','desk_reject');
CREATE TYPE scan_status AS ENUM ('pending','clean','infected','error');
CREATE TYPE mail_status AS ENUM ('queued','sent','failed','bounced');

-- ---------- tenancy and identity ----------
CREATE TABLE journals (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code text NOT NULL UNIQUE CHECK (code ~ '^[A-Z]{2,8}$'),
  name text NOT NULL,
  settings jsonb NOT NULL DEFAULT '{}',          -- deadlines, review_mode, automation, branding
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email citext NOT NULL UNIQUE,
  name text NOT NULL,
  affiliation text NOT NULL,
  ror_id text,
  orcid text CHECK (orcid ~ '^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$'),
  orcid_verified boolean NOT NULL DEFAULT false,   -- true only after ORCID OAuth, never from free text
  password_hash text,                              -- argon2id; NULL for SSO-only accounts
  email_verified_at timestamptz,
  mfa_secret_enc bytea,                            -- envelope-encrypted TOTP secret
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','anonymised')),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE journal_roles (
  user_id uuid NOT NULL REFERENCES users(id),
  journal_id uuid NOT NULL REFERENCES journals(id),
  role journal_role NOT NULL,
  granted_by uuid REFERENCES users(id),
  granted_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, journal_id, role)
);
CREATE TABLE reviewer_profiles (
  user_id uuid PRIMARY KEY REFERENCES users(id),
  keywords text[] NOT NULL DEFAULT '{}',
  languages text[] NOT NULL DEFAULT '{en}',
  available boolean NOT NULL DEFAULT true,
  max_active int NOT NULL DEFAULT 3,
  cooldown_until date
);
CREATE TABLE email_tokens (                        -- verification / reset / one-click reviewer links
  token_hash bytea PRIMARY KEY,                    -- store only a hash of the token
  user_id uuid REFERENCES users(id),
  purpose text NOT NULL CHECK (purpose IN ('verify_email','reset_password','review_invite')),
  expires_at timestamptz NOT NULL,
  used_at timestamptz
);

-- ---------- manuscripts ----------
CREATE TABLE tracking_sequences (                  -- race-safe numbering: UPDATE ... RETURNING under row lock
  journal_id uuid NOT NULL REFERENCES journals(id),
  year int NOT NULL,
  last_value int NOT NULL DEFAULT 0,
  PRIMARY KEY (journal_id, year)
);
CREATE TABLE manuscripts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  journal_id uuid NOT NULL REFERENCES journals(id),
  tracking_no text,                                -- immutable once set, never reused
  title text NOT NULL DEFAULT '',
  abstract text NOT NULL DEFAULT '',
  keywords text[] NOT NULL DEFAULT '{}',
  subject text,
  jel text[] NOT NULL DEFAULT '{}',
  funding text,
  state ms_state NOT NULL DEFAULT 'DRAFT',
  state_entered_at timestamptz NOT NULL DEFAULT now(),
  round int NOT NULL DEFAULT 1 CHECK (round >= 1),
  submitter_id uuid NOT NULL REFERENCES users(id),
  handling_editor_id uuid REFERENCES users(id),
  received_at timestamptz,
  screening jsonb,
  tech_check jsonb,
  excluded_reviewers text,
  suggested_reviewers text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (journal_id, tracking_no),
  CHECK (state = 'DRAFT' OR tracking_no IS NOT NULL)
);
CREATE INDEX manuscripts_queue ON manuscripts (journal_id, state, handling_editor_id);
CREATE TABLE manuscript_authors (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  manuscript_id uuid NOT NULL REFERENCES manuscripts(id) ON DELETE CASCADE,
  position int NOT NULL,
  name text NOT NULL, affiliation text NOT NULL, email text, orcid text,
  corresponding boolean NOT NULL DEFAULT false,
  credit_roles text[] NOT NULL DEFAULT '{}',
  UNIQUE (manuscript_id, position)
);
CREATE TABLE declarations (
  manuscript_id uuid NOT NULL REFERENCES manuscripts(id) ON DELETE CASCADE,
  key text NOT NULL, accepted boolean NOT NULL, at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (manuscript_id, key, at)             -- versioned: every change is a new row
);
CREATE TABLE manuscript_files (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  manuscript_id uuid NOT NULL REFERENCES manuscripts(id),
  kind file_kind NOT NULL,
  round int NOT NULL DEFAULT 1,
  version int NOT NULL,
  original_name text NOT NULL,
  size_bytes bigint NOT NULL CHECK (size_bytes > 0),
  sha256 char(64) NOT NULL,
  storage_key text NOT NULL UNIQUE,                -- object key in private bucket; served via short-lived signed URL only
  scan scan_status NOT NULL DEFAULT 'pending',
  reviewer_visible boolean NOT NULL DEFAULT false, -- only anonymised, metadata-stripped copies
  uploaded_by uuid NOT NULL REFERENCES users(id),
  uploaded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (manuscript_id, kind, version)
);
CREATE TABLE timeline_events (
  id bigserial PRIMARY KEY,
  manuscript_id uuid NOT NULL REFERENCES manuscripts(id),
  at timestamptz NOT NULL DEFAULT now(),
  from_state ms_state, to_state ms_state NOT NULL,
  actor_id uuid REFERENCES users(id), actor_role text NOT NULL,
  note text NOT NULL DEFAULT ''
);

-- ---------- peer review ----------
CREATE TABLE review_assignments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  manuscript_id uuid NOT NULL REFERENCES manuscripts(id),
  round int NOT NULL,
  reviewer_id uuid NOT NULL REFERENCES users(id),
  status review_status NOT NULL DEFAULT 'invited',
  invited_at timestamptz NOT NULL DEFAULT now(),
  accepted_at timestamptz, responded_at timestamptz, due_at timestamptz, submitted_at timestamptz,
  decline_reason text,
  UNIQUE (manuscript_id, round, reviewer_id)
);
CREATE TABLE review_reports (
  assignment_id uuid PRIMARY KEY REFERENCES review_assignments(id),
  scores jsonb NOT NULL,
  comments_to_author text NOT NULL,
  comments_to_editor text,                         -- confidential: never exposed to authors/office/admin
  recommendation decision_type NOT NULL CHECK (recommendation <> 'desk_reject'),
  submitted_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE editorial_decisions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  manuscript_id uuid NOT NULL REFERENCES manuscripts(id),
  round int NOT NULL, type decision_type NOT NULL, letter text NOT NULL,
  decided_by uuid NOT NULL REFERENCES users(id), decided_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE messages (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  manuscript_id uuid NOT NULL REFERENCES manuscripts(id),
  sender_id uuid NOT NULL REFERENCES users(id), body text NOT NULL, sent_at timestamptz NOT NULL DEFAULT now()
);

-- ---------- deadlines and notifications ----------
CREATE TABLE deadline_extensions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  manuscript_id uuid NOT NULL REFERENCES manuscripts(id),
  item_key text NOT NULL, days int NOT NULL, reason text NOT NULL CHECK (length(reason) > 0),
  granted_by uuid NOT NULL REFERENCES users(id), at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE reminders_sent (                      -- idempotency: the scheduler INSERTs ... ON CONFLICT DO NOTHING
  manuscript_id uuid NOT NULL REFERENCES manuscripts(id),
  item_key text NOT NULL, ladder_step text NOT NULL, sent_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (manuscript_id, item_key, ladder_step)
);
CREATE TABLE email_outbox (
  id bigserial PRIMARY KEY,
  to_user_id uuid REFERENCES users(id), to_address text NOT NULL,
  template text NOT NULL, subject text NOT NULL, body text NOT NULL,
  status mail_status NOT NULL DEFAULT 'queued', attempts int NOT NULL DEFAULT 0,
  provider_message_id text, queued_at timestamptz NOT NULL DEFAULT now(), sent_at timestamptz, bounced_at timestamptz
);
CREATE TABLE notifications (
  id bigserial PRIMARY KEY, user_id uuid NOT NULL REFERENCES users(id),
  text text NOT NULL, link text, read_at timestamptz, at timestamptz NOT NULL DEFAULT now()
);

-- ---------- publication ----------
CREATE TABLE issues (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), journal_id uuid NOT NULL REFERENCES journals(id),
  volume int NOT NULL, number int NOT NULL, year int NOT NULL,
  status text NOT NULL DEFAULT 'in_preparation' CHECK (status IN ('in_preparation','published')),
  published_at timestamptz, UNIQUE (journal_id, volume, number)
);
CREATE TABLE articles (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  manuscript_id uuid NOT NULL UNIQUE REFERENCES manuscripts(id),
  issue_id uuid NOT NULL REFERENCES issues(id),
  doi text UNIQUE, pages text, license text NOT NULL DEFAULT 'CC-BY-4.0',
  published_at timestamptz NOT NULL DEFAULT now(),
  correction_of uuid REFERENCES articles(id), retracted_at timestamptz, retraction_notice text
);
CREATE TABLE doi_deposits (
  id bigserial PRIMARY KEY, article_id uuid NOT NULL REFERENCES articles(id),
  deposit_xml text NOT NULL, status text NOT NULL DEFAULT 'pending', response text, at timestamptz NOT NULL DEFAULT now()
);

-- ---------- integrity, AI, break-glass ----------
CREATE TABLE integrity_cases (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), manuscript_id uuid NOT NULL REFERENCES manuscripts(id),
  opened_by uuid REFERENCES users(id), source text NOT NULL, summary text NOT NULL,
  owner_id uuid REFERENCES users(id), status text NOT NULL DEFAULT 'open', outcome text, opened_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE ai_invocations (
  id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), purpose text NOT NULL,
  model text NOT NULL, external boolean NOT NULL DEFAULT false, manuscript_id uuid REFERENCES manuscripts(id),
  actor_id uuid REFERENCES users(id), accepted_by_human boolean,
  CHECK (NOT external OR manuscript_id IS NULL OR purpose <> 'manuscript_text')   -- external services never get manuscript text by default
);
CREATE TABLE break_glass_access (
  id bigserial PRIMARY KEY, admin_id uuid NOT NULL REFERENCES users(id), manuscript_id uuid NOT NULL REFERENCES manuscripts(id),
  reason text NOT NULL CHECK (length(trim(reason)) >= 10), at timestamptz NOT NULL DEFAULT now(), eic_notified_at timestamptz
);

-- ---------- append-only, hash-chained audit trail ----------
CREATE TABLE audit_events (
  seq bigint PRIMARY KEY,
  at timestamptz NOT NULL DEFAULT now(),
  journal_id uuid REFERENCES journals(id),
  actor_id uuid, actor_role text NOT NULL, action text NOT NULL, entity text NOT NULL, detail jsonb NOT NULL DEFAULT '{}',
  ip inet, user_agent text,
  prev_hash char(64) NOT NULL, hash char(64) NOT NULL
);
CREATE FUNCTION audit_chain() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE last_seq bigint; last_hash char(64);
BEGIN
  PERFORM pg_advisory_xact_lock(727001);                         -- serialise appends so the chain has no forks
  SELECT seq, hash INTO last_seq, last_hash FROM audit_events ORDER BY seq DESC LIMIT 1;
  NEW.seq := COALESCE(last_seq, 0) + 1;
  NEW.prev_hash := COALESCE(last_hash, repeat('0', 64));
  NEW.hash := encode(digest(NEW.prev_hash || NEW.seq::text || (extract(epoch from NEW.at))::text || COALESCE(NEW.actor_id::text,'') || NEW.actor_role || NEW.action || NEW.entity || NEW.detail::text, 'sha256'), 'hex');
  RETURN NEW;
END $$;
-- Returns NULL when the chain is intact, else the first sequence number that fails verification.
CREATE FUNCTION verify_audit_chain() RETURNS bigint LANGUAGE plpgsql STABLE AS $$
DECLARE r audit_events; expected_prev char(64) := repeat('0', 64); expected_seq bigint := 1;
BEGIN
  FOR r IN SELECT * FROM audit_events ORDER BY seq LOOP
    IF r.seq <> expected_seq OR r.prev_hash <> expected_prev OR r.hash <> encode(digest(r.prev_hash || r.seq::text || (extract(epoch from r.at))::text || COALESCE(r.actor_id::text,'') || r.actor_role || r.action || r.entity || r.detail::text, 'sha256'), 'hex')
    THEN RETURN r.seq; END IF;
    expected_prev := r.hash; expected_seq := r.seq + 1;
  END LOOP;
  RETURN NULL;
END $$;
CREATE TRIGGER audit_chain_ins BEFORE INSERT ON audit_events FOR EACH ROW EXECUTE FUNCTION audit_chain();
CREATE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '% is append-only / immutable', TG_TABLE_NAME; END $$;
CREATE TRIGGER audit_no_update BEFORE UPDATE OR DELETE ON audit_events FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER timeline_no_update BEFORE UPDATE OR DELETE ON timeline_events FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
-- files are immutable except the scan result
CREATE FUNCTION files_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'files cannot be deleted by the application role'; END IF;
  IF (NEW.sha256, NEW.storage_key, NEW.size_bytes, NEW.version, NEW.kind) IS DISTINCT FROM (OLD.sha256, OLD.storage_key, OLD.size_bytes, OLD.version, OLD.kind)
  THEN RAISE EXCEPTION 'file versions are immutable'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER files_guard BEFORE UPDATE OR DELETE ON manuscript_files FOR EACH ROW EXECUTE FUNCTION files_immutable();
-- tracking number never changes once set
CREATE FUNCTION tracking_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN IF OLD.tracking_no IS NOT NULL AND NEW.tracking_no IS DISTINCT FROM OLD.tracking_no THEN RAISE EXCEPTION 'tracking_no is immutable'; END IF; RETURN NEW; END $$;
CREATE TRIGGER tracking_guard BEFORE UPDATE ON manuscripts FOR EACH ROW EXECUTE FUNCTION tracking_immutable();

-- Race-safe, gap-free-per-year tracking numbers: JETED-2027-00001. Call inside the submit transaction.
CREATE FUNCTION next_tracking_no(p_journal uuid, p_year int) RETURNS text LANGUAGE plpgsql AS $$
DECLARE n int; c text;
BEGIN
  INSERT INTO tracking_sequences AS t (journal_id, year, last_value) VALUES (p_journal, p_year, 1)
  ON CONFLICT (journal_id, year) DO UPDATE SET last_value = t.last_value + 1 RETURNING t.last_value INTO n;
  SELECT code INTO STRICT c FROM journals WHERE id = p_journal;
  RETURN c || '-' || p_year || '-' || lpad(n::text, 5, '0');
END $$;

-- ---------- identity firewall at the data layer ----------
-- Authors query ONLY this view for review progress: counts, never identities or per-reviewer timestamps.
CREATE VIEW v_author_review_progress AS
SELECT m.id AS manuscript_id, m.submitter_id,
       count(*) FILTER (WHERE r.status IN ('accepted','submitted')) AS reviewers_confirmed,
       count(*) FILTER (WHERE r.status = 'invited')                 AS invitations_pending,
       count(*) FILTER (WHERE r.status = 'submitted')               AS reports_received
FROM manuscripts m LEFT JOIN review_assignments r ON r.manuscript_id = m.id AND r.round = m.round
GROUP BY m.id, m.submitter_id;

-- ---------- row-level security (tenant isolation; the app sets app.journal_id per request) ----------
ALTER TABLE manuscripts ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON manuscripts USING (journal_id = current_setting('app.journal_id', true)::uuid);
ALTER TABLE issues ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON issues USING (journal_id = current_setting('app.journal_id', true)::uuid);
-- Roles: jeted_app (no UPDATE/DELETE on audit_events, timeline_events), jeted_migrator (DDL), jeted_readonly (analytics replica).

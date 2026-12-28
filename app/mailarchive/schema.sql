CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_ts_config WHERE cfgname = 'archive') THEN
    CREATE TEXT SEARCH CONFIGURATION archive (COPY = simple);
    ALTER TEXT SEARCH CONFIGURATION archive
      ALTER MAPPING FOR hword, hword_part, word, asciiword, asciihword, hword_asciipart
      WITH unaccent, simple;
  END IF;
EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$;

CREATE TABLE IF NOT EXISTS meta (key text PRIMARY KEY, value text);

-- Contenuti decodificati (allegati, corpi) indirizzati per hash: deduplicati
CREATE TABLE IF NOT EXISTS blobs (
  sha256 text PRIMARY KEY,
  size   bigint NOT NULL,
  data   bytea  NOT NULL
);

CREATE TABLE IF NOT EXISTS emails (
  id              bigserial PRIMARY KEY,
  raw_sha256      text NOT NULL UNIQUE,
  raw_size        bigint NOT NULL,
  raw_fallback    text REFERENCES blobs(sha256),
  message_id      text,
  msgid_norm      text,
  date            timestamptz,
  date_header     text,
  subject         text NOT NULL DEFAULT '',
  from_addr       text NOT NULL DEFAULT '',
  to_addrs        text NOT NULL DEFAULT '',
  cc_addrs        text NOT NULL DEFAULT '',
  bcc_addrs       text NOT NULL DEFAULT '',
  reply_to        text NOT NULL DEFAULT '',
  in_reply_to     text,
  references_hdr  text,
  attachments     text NOT NULL DEFAULT '',
  attachment_count int NOT NULL DEFAULT 0,
  body_text       text NOT NULL DEFAULT '',
  lang            text,
  seen            boolean NOT NULL DEFAULT false,
  flagged         boolean NOT NULL DEFAULT false,
  imported_at     timestamptz NOT NULL DEFAULT now(),
  tsv             tsvector,
  body_tsv        tsvector
);
CREATE INDEX IF NOT EXISTS emails_date_idx ON emails (date DESC NULLS LAST, id DESC);
CREATE INDEX IF NOT EXISTS emails_msgid_idx ON emails (msgid_norm);
CREATE INDEX IF NOT EXISTS emails_tsv_idx ON emails USING gin (tsv);
CREATE INDEX IF NOT EXISTS emails_body_tsv_idx ON emails USING gin (body_tsv);
CREATE INDEX IF NOT EXISTS emails_from_trgm ON emails USING gin (from_addr gin_trgm_ops);
CREATE INDEX IF NOT EXISTS emails_to_trgm ON emails USING gin (to_addrs gin_trgm_ops);
CREATE INDEX IF NOT EXISTS emails_cc_trgm ON emails USING gin (cc_addrs gin_trgm_ops);
CREATE INDEX IF NOT EXISTS emails_bcc_trgm ON emails USING gin (bcc_addrs gin_trgm_ops);
CREATE INDEX IF NOT EXISTS emails_subject_trgm ON emails USING gin (subject gin_trgm_ops);
CREATE INDEX IF NOT EXISTS emails_att_trgm ON emails USING gin (attachments gin_trgm_ops);

-- Albero MIME: ogni nodo con i byte esatti necessari alla ricostruzione
CREATE TABLE IF NOT EXISTS mime_parts (
  id             bigserial PRIMARY KEY,
  email_id       bigint NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
  path           text NOT NULL,
  parent_path    text,
  kind           text NOT NULL,          -- leaf | multipart | message
  header_raw     bytea NOT NULL,
  sep            bytea NOT NULL,
  lead           bytea NOT NULL,
  preamble       bytea,
  tail           bytea,
  body_raw       bytea,                  -- foglia non compattabile
  blob_sha256    text REFERENCES blobs(sha256),
  enc_params     jsonb,
  content_type   text,
  charset        text,
  filename       text,
  disposition    text,
  content_id     text,
  cte            text,
  size           bigint,                 -- dimensione decodificata
  is_attachment  boolean NOT NULL DEFAULT false,
  extract_status text NOT NULL DEFAULT 'none',  -- none|pending|running|done|error|skipped
  extract_method text,
  extract_error  text,
  text_content   text,
  text_lang      text,
  ocr            boolean NOT NULL DEFAULT false,
  tsv            tsvector,
  UNIQUE (email_id, path)
);
CREATE INDEX IF NOT EXISTS parts_email_idx ON mime_parts (email_id);
CREATE INDEX IF NOT EXISTS parts_pending_idx ON mime_parts (id) WHERE extract_status = 'pending';
CREATE INDEX IF NOT EXISTS parts_tsv_idx ON mime_parts USING gin (tsv);
CREATE INDEX IF NOT EXISTS parts_blob_idx ON mime_parts (blob_sha256);

CREATE TABLE IF NOT EXISTS accounts (
  id             serial PRIMARY KEY,
  name           text NOT NULL UNIQUE,
  provider       text NOT NULL DEFAULT 'generic',  -- gmail | office365 | generic
  host           text NOT NULL,
  port           int  NOT NULL DEFAULT 993,
  use_ssl        boolean NOT NULL DEFAULT true,
  username       text NOT NULL,
  auth_type      text NOT NULL DEFAULT 'password',  -- password | oauth2_ms
  secret_enc     text,
  oauth_enc      text,
  folders_exclude text NOT NULL DEFAULT '',
  enabled        boolean NOT NULL DEFAULT true,
  last_sync_at   timestamptz,
  last_error     text,
  created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS account_folders (
  account_id   int NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  name         text NOT NULL,
  uidvalidity  bigint,
  last_uid     bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (account_id, name)
);

-- Provenienza: cartella virtuale (usata anche dal server IMAP) e posizione sul server remoto
CREATE TABLE IF NOT EXISTS email_locations (
  id            bigserial PRIMARY KEY,
  email_id      bigint NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
  vfolder       text NOT NULL,
  source_type   text NOT NULL,           -- imap | file | export
  source_path   text,
  account_id    int REFERENCES accounts(id) ON DELETE SET NULL,
  folder        text,
  uidvalidity   bigint,
  uid           bigint,
  internal_date timestamptz,
  remote_deleted_at timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS locations_uniq ON email_locations
  (email_id, vfolder, coalesce(account_id, 0), coalesce(folder, ''), coalesce(uid, 0));
CREATE INDEX IF NOT EXISTS locations_vfolder_idx ON email_locations (vfolder, id);
CREATE INDEX IF NOT EXISTS locations_email_idx ON email_locations (email_id);
CREATE INDEX IF NOT EXISTS locations_remote_idx ON email_locations (account_id, folder, uid);

CREATE TABLE IF NOT EXISTS jobs (
  id               bigserial PRIMARY KEY,
  type             text NOT NULL,
  params           jsonb NOT NULL DEFAULT '{}',
  status           text NOT NULL DEFAULT 'queued',  -- queued|running|done|error|cancelled
  progress         bigint NOT NULL DEFAULT 0,
  total            bigint,
  message          text,
  result           jsonb,
  log              text NOT NULL DEFAULT '',
  cancel_requested boolean NOT NULL DEFAULT false,
  created_at       timestamptz NOT NULL DEFAULT now(),
  started_at       timestamptz,
  finished_at      timestamptz
);
CREATE INDEX IF NOT EXISTS jobs_status_idx ON jobs (status, id);

CREATE OR REPLACE FUNCTION safe_tsv(t text) RETURNS tsvector LANGUAGE plpgsql STABLE AS $$
BEGIN
  RETURN to_tsvector('archive', coalesce(t, ''));
EXCEPTION WHEN others THEN
  BEGIN
    RETURN to_tsvector('archive', left(t, 100000));
  EXCEPTION WHEN others THEN
    RETURN ''::tsvector;
  END;
END $$;

-- Cartelle create dal client di posta sul server IMAP di deposito
CREATE TABLE IF NOT EXISTS imap_folders (
  name       text PRIMARY KEY,
  created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE accounts ADD COLUMN IF NOT EXISTS tls_verify boolean NOT NULL DEFAULT true;

-- Cestino locale: email ridotte ai soli dati identificativi (allegati e testo eliminati)
ALTER TABLE emails ADD COLUMN IF NOT EXISTS purged_at timestamptz;
ALTER TABLE emails ADD COLUMN IF NOT EXISTS purged_headers bytea;
ALTER TABLE emails ADD COLUMN IF NOT EXISTS preview text;
CREATE INDEX IF NOT EXISTS emails_purged_idx ON emails (purged_at) WHERE purged_at IS NOT NULL;

-- Avanzamento dell'indicizzazione: momento di fine estrazione (per velocità e tempo stimato)
ALTER TABLE mime_parts ADD COLUMN IF NOT EXISTS extracted_at timestamptz;
CREATE INDEX IF NOT EXISTS parts_extracted_at_idx ON mime_parts (extracted_at) WHERE extracted_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS parts_error_idx ON mime_parts (id) WHERE extract_status = 'error';
CREATE INDEX IF NOT EXISTS parts_running_idx ON mime_parts (id) WHERE extract_status = 'running';

-- Cartelle create dall'utente (anche vuote) e assegnazioni nascoste.
-- hidden=true: la provenienza resta (serve a non riscaricare e a cancellare dal server),
-- ma l'email non compare più in quella cartella.
CREATE TABLE IF NOT EXISTS folders (
  path       text PRIMARY KEY,
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE email_locations ADD COLUMN IF NOT EXISTS hidden boolean NOT NULL DEFAULT false;
-- SHA-256 of the server message, when the archived copy was identical to it. UID contents never change.
ALTER TABLE email_locations ADD COLUMN IF NOT EXISTS verified_sha text;
CREATE INDEX IF NOT EXISTS locations_visible_idx ON email_locations (vfolder, email_id) WHERE NOT hidden;

-- Cartelle spostate/rinominate: le email che arrivano dopo (sincronizzazioni, import) con il vecchio
-- percorso vengono messe nel nuovo.
CREATE TABLE IF NOT EXISTS folder_moves (
  src        text PRIMARY KEY,
  dst        text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- Filtri: regole applicate in ordine alle email nuove
CREATE TABLE IF NOT EXISTS filters (
  id              serial PRIMARY KEY,
  name            text NOT NULL,
  position        int NOT NULL DEFAULT 0,
  enabled         boolean NOT NULL DEFAULT true,
  criteria        jsonb NOT NULL DEFAULT '{}',
  action          text NOT NULL DEFAULT 'none',
  action_params   jsonb NOT NULL DEFAULT '{}',
  matched_total   bigint NOT NULL DEFAULT 0,
  last_matched_at timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now()
);
-- le email già presenti risultano già esaminate; quelle nuove no
ALTER TABLE emails ADD COLUMN IF NOT EXISTS filters_applied boolean NOT NULL DEFAULT true;
ALTER TABLE emails ALTER COLUMN filters_applied SET DEFAULT false;
CREATE INDEX IF NOT EXISTS emails_filters_pending_idx ON emails (id) WHERE NOT filters_applied;

-- Filtri: coda di azioni (sostituisce action/action_params, che restano per compatibilità)
ALTER TABLE filters ADD COLUMN IF NOT EXISTS actions jsonb NOT NULL DEFAULT '[]';
UPDATE filters SET actions = jsonb_build_array(jsonb_build_object('type', action, 'params', action_params)),
                   action = 'none', action_params = '{}'
 WHERE action <> 'none';

ALTER TABLE accounts ADD COLUMN IF NOT EXISTS sync_minutes integer NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS sync_days integer NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS retention_days integer NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS retention_mode text NOT NULL DEFAULT 'trash';
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_check_at timestamptz;

ALTER TABLE emails ADD COLUMN IF NOT EXISTS addresses_indexed boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS emails_address_queue ON emails(id) WHERE NOT addresses_indexed AND purged_at IS NULL;
CREATE TABLE IF NOT EXISTS address_book (
    email_id bigint REFERENCES emails(id) ON DELETE CASCADE,
    role text NOT NULL,
    address text NOT NULL,
    domain text NOT NULL,
    PRIMARY KEY (email_id,role,address)
);
CREATE INDEX IF NOT EXISTS addr_by_name ON address_book(role,address,email_id);
CREATE INDEX IF NOT EXISTS addr_by_domain ON address_book(role,domain,email_id);

ALTER TABLE accounts ADD COLUMN IF NOT EXISTS auto_filters boolean NOT NULL DEFAULT false;
ALTER TABLE emails ADD COLUMN IF NOT EXISTS intake bigint REFERENCES jobs(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS emails_intake ON emails(intake) WHERE intake IS NOT NULL;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS pause_requested boolean NOT NULL DEFAULT false;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS metrics jsonb NOT NULL DEFAULT '{}';
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS retention_scope text NOT NULL DEFAULT 'automatic';
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS plain_imap boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS address_dirty (id bigint PRIMARY KEY);
CREATE TABLE IF NOT EXISTS address_counts (
    role text NOT NULL, domains boolean NOT NULL, value text NOT NULL,
    domain text NOT NULL, n bigint NOT NULL, PRIMARY KEY(role,domains,value)
);
CREATE INDEX IF NOT EXISTS addr_rank ON address_counts(role,domains,n DESC,value);
CREATE INDEX IF NOT EXISTS addr_rank_asc ON address_counts(role,domains,n,value);
CREATE INDEX IF NOT EXISTS addr_domain_lookup ON address_counts(role,domain,value);
CREATE OR REPLACE FUNCTION invalidate_address_counts() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO address_dirty VALUES (txid_current()) ON CONFLICT DO NOTHING;
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER addr_delete AFTER DELETE ON address_book FOR EACH STATEMENT EXECUTE FUNCTION invalidate_address_counts();
CREATE OR REPLACE TRIGGER addr_purge AFTER UPDATE OF purged_at ON emails FOR EACH STATEMENT EXECUTE FUNCTION invalidate_address_counts();
WITH first_run AS (
    INSERT INTO meta(key,value) VALUES('incremental_addresses','1')
    ON CONFLICT DO NOTHING RETURNING key
)
INSERT INTO address_dirty SELECT 0 FROM first_run ON CONFLICT DO NOTHING;

ALTER TABLE accounts ADD COLUMN IF NOT EXISTS sync_cursor timestamptz;
CREATE TABLE IF NOT EXISTS batch_work (
  job_id bigint PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  snapshot jsonb,
  planned jsonb
);

ALTER TABLE accounts ADD COLUMN IF NOT EXISTS takeout_at timestamptz;

ALTER TABLE jobs ADD COLUMN IF NOT EXISTS light_history_key text;
CREATE UNIQUE INDEX IF NOT EXISTS imported_history ON jobs(light_history_key);

ALTER TABLE jobs ADD COLUMN IF NOT EXISTS resume_state jsonb;

-- Original wire bodies of oversized MIME leaves. Keep each bytea below the
-- PostgreSQL field limit. Purging a part also removes all its chunks.
CREATE TABLE IF NOT EXISTS mime_body_chunks (
  email_id bigint NOT NULL, path text NOT NULL, seq integer NOT NULL,
  data bytea NOT NULL, PRIMARY KEY(email_id,path,seq),
  FOREIGN KEY(email_id,path) REFERENCES mime_parts(email_id,path) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS auto_copies(name text PRIMARY KEY);

CREATE TABLE IF NOT EXISTS smart_folders (name TEXT PRIMARY KEY, criteria TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS restore_plan(
 job_id bigint REFERENCES jobs(id) ON DELETE CASCADE,
 mid bigint NOT NULL, sha text NOT NULL, destination text NOT NULL, identity_key text NOT NULL,
 done integer NOT NULL DEFAULT 0, PRIMARY KEY(job_id,destination,mid));
CREATE TABLE IF NOT EXISTS stripped_messages (
 email_id bigint REFERENCES emails(id) ON DELETE CASCADE, original_sha text PRIMARY KEY);

CREATE INDEX IF NOT EXISTS stripped_email ON stripped_messages(email_id);

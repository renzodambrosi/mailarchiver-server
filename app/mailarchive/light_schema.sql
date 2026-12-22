-- Mail Archiver Light 1.2.26, src/db.cpp

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

-- Allegati (contenuto decodificato) deduplicati per hash
CREATE TABLE IF NOT EXISTS blobs (
  sha256 TEXT PRIMARY KEY,
  size   INTEGER NOT NULL,
  data   BLOB NOT NULL
) WITHOUT ROWID;

-- Messaggi: "scheletro" compresso (il messaggio originale senza gli allegati estratti in blobs) + segmenti.
-- Ricostruzione byte per byte identica, verificata con raw_sha256 al momento dell'archiviazione.
CREATE TABLE IF NOT EXISTS emails (
  id               INTEGER PRIMARY KEY,
  raw_sha256       TEXT NOT NULL UNIQUE,
  raw_size         INTEGER NOT NULL,
  skel             BLOB,
  segs             TEXT,
  message_id       TEXT,
  msgid_norm       TEXT,
  date             INTEGER,
  date_header      TEXT,
  subject          TEXT NOT NULL DEFAULT '',
  from_addr        TEXT NOT NULL DEFAULT '',
  to_addrs         TEXT NOT NULL DEFAULT '',
  cc_addrs         TEXT NOT NULL DEFAULT '',
  bcc_addrs        TEXT NOT NULL DEFAULT '',
  reply_to         TEXT NOT NULL DEFAULT '',
  in_reply_to      TEXT,
  references_hdr   TEXT,
  attachments      TEXT NOT NULL DEFAULT '',
  attachment_count INTEGER NOT NULL DEFAULT 0,
  lang             TEXT,
  preview          TEXT,
  seen             INTEGER NOT NULL DEFAULT 0,
  flagged          INTEGER NOT NULL DEFAULT 0,
  imported_at      INTEGER NOT NULL,
  purged_at        INTEGER,
  purged_headers   BLOB,
  filters_applied  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS emails_date_idx ON emails (date DESC, id DESC);
CREATE INDEX IF NOT EXISTS emails_msgid_idx ON emails (msgid_norm);
CREATE INDEX IF NOT EXISTS emails_purged_idx ON emails (purged_at) WHERE purged_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS emails_filters_idx ON emails (id) WHERE filters_applied = 0;

CREATE TABLE IF NOT EXISTS email_blobs (
  email_id INTEGER NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
  sha256   TEXT NOT NULL,
  PRIMARY KEY (email_id, sha256)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS email_blobs_sha_idx ON email_blobs (sha256);

-- Parti foglia del MIME (corpi e allegati): metadati e testo estratto
CREATE TABLE IF NOT EXISTS parts (
  id             INTEGER PRIMARY KEY,
  email_id       INTEGER NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
  path           TEXT NOT NULL,
  content_type   TEXT,
  charset        TEXT,
  filename       TEXT,
  disposition    TEXT,
  content_id     TEXT,
  size           INTEGER,
  is_attachment  INTEGER NOT NULL DEFAULT 0,
  is_body        INTEGER NOT NULL DEFAULT 0,
  extract_status TEXT NOT NULL DEFAULT 'none',   -- none|pending|running|done|error|skipped
  extract_method TEXT,
  extract_error  TEXT,
  text_content   TEXT,
  text_lang      TEXT,
  ocr            INTEGER NOT NULL DEFAULT 0,
  extracted_at   INTEGER,
  UNIQUE (email_id, path)
);
CREATE INDEX IF NOT EXISTS parts_ocr_idx ON parts(id DESC,content_type) WHERE ocr=1;
CREATE INDEX IF NOT EXISTS parts_pending_idx ON parts (id) WHERE extract_status = 'pending';
CREATE INDEX IF NOT EXISTS parts_running_idx ON parts (id) WHERE extract_status = 'running';
CREATE INDEX IF NOT EXISTS parts_error_idx ON parts (id) WHERE extract_status = 'error';
CREATE INDEX IF NOT EXISTS parts_extracted_idx ON parts (extracted_at) WHERE extracted_at IS NOT NULL;

-- Ricerca a parole (accenti ignorati): testo del corpo per email, testo degli allegati per parte
CREATE VIRTUAL TABLE IF NOT EXISTS body_fts USING fts5(hdr, body, content='', contentless_delete=1,
  tokenize='unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE IF NOT EXISTS parts_fts USING fts5(text, content='', contentless_delete=1,
  tokenize='unicode61 remove_diacritics 2');
-- Ricerca "contiene" (trigrammi) su intestazioni e nomi degli allegati
CREATE VIRTUAL TABLE IF NOT EXISTS hdr_fts USING fts5(subject, from_addr, to_addrs, cc_addrs, bcc_addrs, attachments,
  content='emails', content_rowid='id', tokenize='trigram remove_diacritics 1');
CREATE TRIGGER IF NOT EXISTS emails_ai AFTER INSERT ON emails BEGIN
  INSERT INTO hdr_fts(rowid, subject, from_addr, to_addrs, cc_addrs, bcc_addrs, attachments)
  VALUES (new.id, new.subject, new.from_addr, new.to_addrs, new.cc_addrs, new.bcc_addrs, new.attachments);
END;
CREATE TRIGGER IF NOT EXISTS emails_ad AFTER DELETE ON emails BEGIN
  INSERT INTO hdr_fts(hdr_fts, rowid, subject, from_addr, to_addrs, cc_addrs, bcc_addrs, attachments)
  VALUES ('delete', old.id, old.subject, old.from_addr, old.to_addrs, old.cc_addrs, old.bcc_addrs, old.attachments);
END;

CREATE TABLE IF NOT EXISTS accounts (
  id              INTEGER PRIMARY KEY,
  name            TEXT NOT NULL UNIQUE,
  provider        TEXT NOT NULL DEFAULT 'generic',
  host            TEXT NOT NULL,
  port            INTEGER NOT NULL DEFAULT 993,
  use_ssl         INTEGER NOT NULL DEFAULT 1,
  tls_verify      INTEGER NOT NULL DEFAULT 1,
  username        TEXT NOT NULL,
  auth_type       TEXT NOT NULL DEFAULT 'password',
  secret_enc      TEXT,
  oauth_enc       TEXT,
  folders_exclude TEXT NOT NULL DEFAULT '',
  enabled         INTEGER NOT NULL DEFAULT 1,
  last_sync_at    INTEGER,
  last_error      TEXT,
  created_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS account_folders (
  account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  name        TEXT NOT NULL,
  uidvalidity INTEGER,
  last_uid    INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (account_id, name)
);

CREATE TABLE IF NOT EXISTS email_locations (
  id                INTEGER PRIMARY KEY,
  email_id          INTEGER NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
  vfolder           TEXT NOT NULL,
  source_type       TEXT NOT NULL,
  source_path       TEXT,
  account_id        INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
  folder            TEXT,
  uidvalidity       INTEGER,
  uid               INTEGER,
  internal_date     INTEGER,
  remote_deleted_at INTEGER,
  hidden            INTEGER NOT NULL DEFAULT 0,
  created_at        INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS locations_uniq ON email_locations
  (email_id, vfolder, coalesce(account_id, 0), coalesce(folder, ''), coalesce(uid, 0));
CREATE INDEX IF NOT EXISTS locations_vfolder_idx ON email_locations (vfolder, email_id) WHERE hidden = 0;
CREATE INDEX IF NOT EXISTS locations_email_idx ON email_locations (email_id);
CREATE INDEX IF NOT EXISTS locations_remote_idx ON email_locations (account_id, folder, uid);

CREATE TABLE IF NOT EXISTS smart_folders (name TEXT PRIMARY KEY, criteria TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS folders (path TEXT PRIMARY KEY, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS imap_folders (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS folder_moves (src TEXT PRIMARY KEY, dst TEXT NOT NULL, created_at INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS jobs (
  id               INTEGER PRIMARY KEY,
  type             TEXT NOT NULL,
  params           TEXT NOT NULL DEFAULT '{}',
  status           TEXT NOT NULL DEFAULT 'queued',
  progress         INTEGER NOT NULL DEFAULT 0,
  total            INTEGER,
  message          TEXT,
  result           TEXT,
  log              TEXT NOT NULL DEFAULT '',
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  created_at       INTEGER NOT NULL,
  started_at       INTEGER,
  finished_at      INTEGER
);
CREATE INDEX IF NOT EXISTS jobs_status_idx ON jobs (status, id);

CREATE TABLE IF NOT EXISTS sync_members (
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  email_id INTEGER NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
  matched INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(job_id,email_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS sync_members_email ON sync_members(email_id);

CREATE TABLE IF NOT EXISTS filters (
  id              INTEGER PRIMARY KEY,
  name            TEXT NOT NULL,
  position        INTEGER NOT NULL DEFAULT 0,
  enabled         INTEGER NOT NULL DEFAULT 1,
  criteria        TEXT NOT NULL DEFAULT '{}',
  actions         TEXT NOT NULL DEFAULT '[]',
  matched_total   INTEGER NOT NULL DEFAULT 0,
  last_matched_at INTEGER,
  created_at      INTEGER NOT NULL
);
ALTER TABLE accounts ADD COLUMN starttls INTEGER NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN cert_path TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN sync_minutes INTEGER NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN sync_range TEXT NOT NULL DEFAULT 'last';
ALTER TABLE accounts ADD COLUMN retention_mode TEXT NOT NULL DEFAULT 'trash';
ALTER TABLE accounts ADD COLUMN retention_days INTEGER NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN retention_scope TEXT NOT NULL DEFAULT 'automatic';
ALTER TABLE accounts ADD COLUMN sync_cursor INTEGER;
ALTER TABLE accounts ADD COLUMN auto_filters INTEGER NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN next_check INTEGER NOT NULL DEFAULT 0;
INSERT INTO meta VALUES('schema_version','1'),('boolean_filters','1');

ALTER TABLE accounts ADD COLUMN takeout_at INTEGER;
ALTER TABLE accounts ADD COLUMN certificate_enc TEXT;

CREATE TABLE IF NOT EXISTS stripped_messages (
 email_id bigint REFERENCES emails(id) ON DELETE CASCADE, original_sha text PRIMARY KEY);
CREATE INDEX IF NOT EXISTS stripped_email ON stripped_messages(email_id);

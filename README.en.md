# Mail Archiver Server

[Italiano](README.md) · [English manual](Manual.en.rtf) · [Changes](CHANGELOG.md)

A multi-user mail archive for small groups and families. Each user has a PostgreSQL database and role, a Linux process with its own UID and private storage. A Python gateway serves desktop, mobile (PWA) and admin interfaces on a single port. Background jobs keep running while the browser is closed. Changes in each version are listed in CHANGELOG.md.

Mail Archiver Server is the multi-user sibling of [Mail Archiver Light](https://github.com/renzodambrosi/mailarchiver-light): archives move in both directions through SQLite.

Original code is licensed under [AGPL-3.0-only](LICENSE). Third-party components retain their own licenses.

## Features

- Import EML, EMLX, MSG, mbox, Google Takeout, PST/OST, ZIP, TAR and Thunderbird folders, recursively, with chunked browser uploads of up to 150 GiB per file.
- Sync IMAP accounts (Gmail, Microsoft 365 with OAuth2, any server) with schedules, automatic filters and verified server cleanup.
- Keep every message identical to the original with SHA-256 verification and deduplicated attachments.
- Boolean and RE2 search including attachments, with OCR of images and scanned PDFs (Tika, Tesseract, Poppler, Ghostscript, LibreOffice and readpst included).
- Conversations, smart folders, a sender and recipient directory, dashboard, duplicates and attachment removal.
- IMAP deposit to copy mail from a client, restore to IMAP, exports, verified native and remote backups.
- Local login with TOTP or Keycloak (OIDC), per-user quotas, Italian and English interface.

Language and theme follow the browser unless overridden in the menu. Application diagnostics and job history follow the selected language. Docker log labels and IMAP deposit protocol replies use English; external tools and providers may return messages in their own language.

## Installation and startup

Install Docker Engine, Docker Compose v2 and OpenSSL on the machine that prepares the configuration. Run from a clone or an unpacked release directory.

```sh
git clone https://github.com/renzodambrosi/mailarchiver-server.git
cd mailarchiver-server
./setup.sh
docker compose up -d --build
docker compose logs -f server
```

Open http://localhost:8080 with user `admin` and the password printed by setup. The first start may take a few seconds after signing in. Click the username to change the password. Initial credentials in `.env` apply only when the registry is created, and the script never overwrites an existing file. The default bind address is loopback.

**Container restart** — `RESTART_POLICY` in `.env` applies to all containers: `unless-stopped` (default), `always`, `on-failure` or `no`. After changing it run `docker compose up -d`.

- `/` chooses a layout by device. `/desktop` offers full management, `/mobile` search, folders, reading and attachments, `/admin` user management.
- Local sessions last up to 12 hours. Cookies are HttpOnly and become Secure with an HTTPS PUBLIC_URL. Password changes revoke the user’s sessions.
- Each user has `import`, `export`, `work` and `data` under `storage/<id>/`. To copy files from the host, use the ID shown in Users and give the files UID and GID 20000 plus the ID (20001 for the first admin on Linux Docker without remapping). Never publish these directories.
- Stop with `docker compose down`. Adding `-v` would remove the databases.

## Remote access

Always set `PUBLIC_URL` to the exact public URL including any port and path, without a trailing slash. Writes from other origins are rejected. Choose one of the following setups.

### Certificates managed by the application

Put the PEM chain in `certs/fullchain.pem` and the PEM key in `certs/privkey.pem`, with restrictive permissions on the key. Example for `.env`:

```ini
BIND_ADDR=0.0.0.0
WEB_PORT=8443
PUBLIC_URL=https://mail.example.org:8443
TLS_ENABLED=true
CERT_DIR=./certs
```

After changes run `docker compose up -d --force-recreate server`. Restart after certificate renewal and configure the firewall before exposing the service.

### Nginx at the domain root

These examples assume Nginx on the Docker host and an existing HTTPS virtual host. Use one example only: put the first block in `.env` and the second inside the Nginx server block, adapting hostname and public port. The 10 MiB limit applies per request; large files are uploaded in 8 MiB chunks.

For https://mail.example.org/ use the domain root.

```ini
BIND_ADDR=127.0.0.1
WEB_PORT=8080
TLS_ENABLED=false
PUBLIC_URL=https://mail.example.org
```

```nginx
location ^~ / {
    proxy_pass http://127.0.0.1:8080/;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 10m;
    proxy_request_buffering off;
    proxy_buffering off;
    proxy_read_timeout 610s;
}
```

### Nginx under a subpath

For https://mail.example.org/mailarchiver/ use these values. The trailing slash on proxy_pass makes Nginx strip /mailarchiver/ before forwarding. The application derives the prefix from PUBLIC_URL for links, cookie paths and redirects, so X-Forwarded-Prefix is unnecessary. The exact location adds a trailing slash and preserves query parameters.

```ini
BIND_ADDR=127.0.0.1
WEB_PORT=8080
TLS_ENABLED=false
PUBLIC_URL=https://mail.example.org/mailarchiver
```

```nginx
location = /mailarchiver {
    absolute_redirect off;
    return 308 /mailarchiver/$is_args$args;
}

location ^~ /mailarchiver/ {
    proxy_pass http://127.0.0.1:8080/;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 10m;
    proxy_request_buffering off;
    proxy_buffering off;
    proxy_read_timeout 610s;
}
```

Use /mailarchiver/desktop, /mailarchiver/mobile or /mailarchiver/admin; /mailarchiver/ selects the layout by device. Subpaths share a browser origin, so only host trusted applications on the same domain. Sign in again after changing paths.

Register https://mail.example.org/mailarchiver/auth/callback for Keycloak. For your own Entra client with automatic return register https://mail.example.org/mailarchiver/api/oauth/ms/callback and set MS_REDIRECT_URI to that value. Omit /mailarchiver at the domain root. The Thunderbird profile keeps https://localhost for manual completion.

### Apply and verify

```sh
docker compose up -d --build --force-recreate server
sudo nginx -t && sudo systemctl reload nginx
```

Visit /health or /mailarchiver/health on the HTTPS host and check that the JSON reports ok and the version. For Nginx in a container on the same Docker network use http://server:8080/ as the upstream and reload Nginx after recreating the server. If origin checks fail, compare the public scheme, hostname and port with PUBLIC_URL.

### Security and capacity

The model targets known users: they share the host, containers and Tika, and host administrators can access the data. Rate-limit logins at the proxy, configure the firewall and monitor disk, memory and access. Processes and connections grow with enabled users: check `DB_POOL_SIZE` and `EXTRACT_WORKERS` before adding many users and set per-user quotas (see below).

## Users and sign-in

### Administration

`/admin` creates users, changes passwords and roles, links Keycloak identities, sets quotas and disables users. Disabling a user closes their sessions and stops their process within seconds; data stays on the server.

**Quotas** — Edit a user in Admin to set a quota in MiB (0 = unlimited). The limit counts PostgreSQL and the user’s files, blocks uploads and deposit, and checks jobs and indexing periodically. Active writes can temporarily exceed it. After deletions the database may need compaction before physical usage drops.

**TOTP** — Local users open their profile, enter the current password, choose Enable TOTP and add the key to an authenticator (SHA1, six digits, 30 seconds). Confirm a code within five minutes and wait for the next code before signing in. Other sessions are revoked. Another administrator can reset TOTP: keep a second local administrator for recovery.

### Optional Keycloak

The example uses the domain root; for a subpath use PUBLIC_URL and the callback from the previous section. Create a confidential OpenID Connect client using Standard Flow, RS256 signatures and S256 PKCE, and register the exact redirect URI `https://mail.example.org/auth/callback`. The issuer is the realm URL. The provider certificate must also be trusted inside the container.

```ini
PUBLIC_URL=https://mail.example.org
OIDC_ISSUER=https://sso.example.org/realms/family
OIDC_CLIENT_ID=mailarchiver
OIDC_CLIENT_SECRET=replace-with-the-client-secret
OIDC_AUTO_CREATE=false
```

Recreate the server. **Sign in with Keycloak** appears next to the local login. In Users, link the exact `sub` value of the ID token to a profile: linking uses issuer and subject, a matching email is not enough. Keep a local password or choose **Keycloak only**. Keep a local emergency administrator. Keycloak handles its own second factor.

With `OIDC_AUTO_CREATE=true` every identity admitted by the client creates a regular user archive on first sign-in: restrict client access in Keycloak first. Signing out ends the local session but not the realm’s SSO session. To revoke access at once, disable the profile in Users.

## Mail accounts and IMAP sync

### Detection and connection

In IMAP accounts, discovery checks known providers, domain HTTPS Autoconfig, Thunderbird ISPDB and DNS SRV/MX, and suggests authentication methods from Autoconfig or the server over TLS. For public hosts it can verify IMAPS on 993 and STARTTLS on 143; an explicit hostname limits the check to that host. Lookups use the domain without sending email addresses or passwords. Configure private hosts manually. Check hostname, method and username before saving and use Test.

Choose TLS on 993 or STARTTLS on 143 and keep `ALLOW_INSECURE_IMAP=false` to require TLS. SCRAM-SHA-256 and EXTERNAL with a PKCS#12 client certificate are available.

### Microsoft 365 and Outlook.com

Microsoft uses OAuth2, separate from Keycloak sign-in. The default MS_CLIENT_ID and MS_REDIRECT_URI follow Light’s Thunderbird profile: if the browser stops at https://localhost, paste the entire URL into the authorization dialog. For organizational use, register a permitted Entra client with delegated IMAP.AccessAsUser.All and its own redirect. MS_TENANT accepts organizations, consumers, common or a tenant ID. Organizations can restrict which clients are allowed.

Known Microsoft 365 calendar roots and their subfolders are skipped before sync. Exclude a custom root with `Company calendar/*` in Excluded folders; `+Calendar` turns detection off for that account. Exchange placeholder messages “Retrieval using the IMAP4 protocol failed” are not archived.

### Gmail and Google Takeout

For Gmail use an [app password](https://myaccount.google.com/apppasswords).

**Takeout or direct sync?**

- **You want the program to remove old messages from Gmail:** start with a direct sync. Cleanup deletes a message only after downloading it from Gmail and comparing it with the archived copy, so Takeout does not avoid the download.
- **You only want a copy of your mail, or to browse it as soon as possible:** use Takeout. It fills the archive without Gmail’s IMAP traffic limits, but Google alters some messages, for example certain accented letters; a direct sync keeps the exact original.
- **The account is about to be closed or IMAP access is not available:** use Takeout.
- **You already imported a Takeout and want to enable cleanup:** do not delete or reimport anything. Run **Sync** once with **All**: it links the messages already in the archive to Gmail, without creating duplicates, and downloads the missing ones. After that normal syncs are enough, with no further Takeout.

The first full sync of a large mailbox can take several days. If it stops, run **All** again: messages already linked are not downloaded again.

To resume Gmail sync after Google Takeout:

1. Create a **Gmail** account and leave scheduled sync off for the first import.
2. Under **Import**, select the account in **Google Takeout** and confirm only if the export covers the entire mailbox. Put all volumes in one dedicated folder and import it in a single job. For partial exports, leave the account unlinked.
3. If known, enter the export start time in the browser’s time zone, not the download date. Otherwise the app uses the most recent Google delivery timestamp on messages with X-Gmail-Labels and goes back 48 hours, ignoring the sender’s Date header. The checkpoint stays unchanged if no usable date is available, no messages were imported or recognized as duplicates, or the importer reported errors.
4. Check the job log and sync from the suggested date or select **Since last sync** for scheduled checks. An extra hour is included for overlap; explicit scheduled ranges take precedence.

Takeout checks numbered volume sequences, read errors and skipped files before advancing the checkpoint, but without a manifest it cannot detect a missing final volume: always confirm completeness. Linking does not infer IMAP UIDs, and incremental sync can miss older gaps or backdated additions. Choose **All** to check the entire mailbox, especially before enabling server cleanup. A successful open-ended manual Gmail sync advances the checkpoint even with a custom start.

**Takeout already imported** — In IMAP accounts, next to Gmail, choose **Link existing Takeout archive**, select a folder including subfolders and preview. Imported files with X-Gmail-Labels are counted once, excluding local trash. Headers cannot prove ownership: check the account and completeness. The suggested date is the latest Google receipt minus 48 hours, editable in local time; confirm within one hour. No IMAP UIDs are created and no messages are downloaded or deleted. Use separate folders for different accounts and wait for any active sync to finish.

**Reconcile Gmail** — Checks All Mail via Message-ID and X-GM-MSGID and links UIDs only after byte-exact SHA-256 and local verification, without deleting or changing the sync date. UID + shows verified links versus candidates. Even minor differences between Takeout and Gmail leave a message unlinked.

### Schedules

Enable scheduling on the account and set the minutes under **Automation** (zero disables it). The scheduler checks every 30 seconds and skips accounts with a queued or running sync; the first check waits for the interval and accounts with missing credentials are skipped. One sync at a time is allowed per account. The default range restarts one hour before the previous successful run began; 1, 7 and 30 days and All are also available. A queued manual sync resets the timer. With only a start date, a successful sync makes the next one resume from the time that run started; an end date or an error leaves the checkpoint unchanged.

Date fields without a time set From to 00:00:00 and Until to 23:59:59 in the browser time zone; bounds are inclusive to the second and an empty field leaves that side open. Automatic checks with no changes, errors or cleanup disappear from history; for the others see the automatic list cleanup under Filters and jobs.

### IMAP server cleanup

Cleanup stays off while the number of days is zero. It runs after a successful manual, scheduled or either sync, according to your choice, and can include messages outside the sync range, using server receipt time. Candidates are fetched in groups of up to 25 and each is verified by folder, UIDVALIDITY, UID, receipt date and remote and local hash. If rules change between queueing and execution, cleanup is skipped. Trash needs MOVE. Permanent removal needs UIDPLUS, and Gmail verifies identity and content again after moving to Trash. The summary separates moves, permanent deletions and skipped messages. **Permanent deletion can be irreversible.** Test with a disposable mailbox first and keep a separate backup.

Sync compares every message it downloads with the archived copy and remembers the identical ones. Cleanup removes those in groups of up to 100 without downloading them again: it rechecks the rules, the server date and the integrity of the local copy, then verifies that the server really removed them and retries if they are still there. The others are first downloaded and compared, then removed in groups too. Only on Gmail are those to delete permanently handled one at a time.

Cleanup only acts on messages that a sync has linked to the server. Those only imported from Google Takeout are not linked, even though they are in the archive: the job log gives their number and the account shows a warning. To link them press **Sync** next to the account and choose **All**. Messages are downloaded once, without creating duplicates; if you interrupt it, those already linked are not downloaded again.

If the archived copy comes from Google Takeout and differs from the server copy only in line endings, the X-GM-THRID and X-Gmail-Labels headers and mbox quoting, or because Takeout replaced non-UTF-8 characters with � (for example accented letters in old messages), it is replaced with the exact server original before deletion; extracted text, OCR and folders are kept.

The server can hold several messages with the same Message-ID but different content, for example copied from another mail program. Sync keeps only one. Before removing a version missing from the archive, cleanup stores it as a separate message in the same folders and verifies it; the job log gives their number. Automatic filters are not applied to these copies. If it cannot be stored, for example because you deleted it from the archive, the message stays on the server.

For safety cleanup stops if the messages to remove exceed **Maximum messages deleted at a time** (100 by default), in IMAP accounts below the account list. The job log shows how many there are: raise the value to proceed, then lower it again. The limit applies to all accounts and to automatic filters that delete. The preliminary count can include messages that would later be excluded.

If the server refuses a command or closes the connection during a sync or a cleanup, the job waits and resumes by itself where it was: after 5 seconds, then 1, 5, 15 and 30 minutes, then every hour for about a day. It can be cancelled while waiting. To prevent interruptions the connection is renewed every 30 minutes: change the value with `IMAP_RECONNECT_MINUTES` in `.env` (0 to never renew it) and run `docker compose up -d`.

## Import

- Import EML, EMLX, MSG, mbox, Takeout, PST/OST, ZIP and TAR, recursively. Extensionless mbox files, Maildir `cur` and `new` folders and single message files are also read.
- For Thunderbird import the root with mbox files and .sbd or Maildir directories. An .msf index alone does not contain messages; messages marked as deleted are skipped.
- TGZ streams with mbox, mbox.gz, EML, EMLX and MSG are read sequentially and show the current file path. ZIP, PST and formats that need a path may use extra temporary space; ZIP extraction reports progress.
- Pause and cancel take effect at the next checkpoint, even after a long read. Resume in the same instance; an IMAP session may time out during a pause. Rates and remaining time are estimates when the total is known.
- After a restart, interrupted path imports and syncs resume, excluding destructive operations. Direct mbox files resume from the saved block; folders and compressed archives replay a verified prefix without storing it again. Keep the input unchanged.
- **Fast recovery** (optional, for a single compressed archive): the first stage writes decompressed messages to the work directory, so allow space for all messages and metadata. After a crash during the second stage, processing resumes at the committed block; an interrupted first stage starts again.

**Uploads** — Uploads use 8 MiB blocks, up to 150 GiB per file by default (`UPLOAD_MAX_GB`). After a pause or disconnection select the same unchanged file again and click Upload and import. Uploaded files stay in `import`: after checking the result use **Delete file** in your folder; confirming permanently removes the source file and keeps archived messages. Files in active or paused imports are protected. Allow space for files, database and indexes.

**Additional folders** — Each user has `import` and up to eight folders `import2`…`import9`. Administrators can create them under `storage/<id>` or mount them read-only with a Compose override; the process must read the files as UID 20000 plus the ID. For example, for user 3 add the following line to the server service volumes and recreate the container. Uploads and file removal are limited to the first folder.

```yaml
- /mnt/nas/posta:/srv/archives/3/import2:ro
```

**Indexing and OCR** — The server includes Tika, Tesseract, Poppler, Ghostscript, LibreOffice and readpst, with OLE and ZIP container detection. OCR also reads images embedded in OOXML, OpenDocument, templates and converted documents, within `OCR_MIN_IMAGE_BYTES` and `OCR_MAX_OFFICE_IMAGES`. `OCR_IMAGE_TIMEOUT=30` gives Tesseract 30 seconds per image or page, including language retries. Image decoding runs in an isolated process with `IMAGE_DECODE_TIMEOUT=30`: if it hangs or finds corrupt data, the part is marked as failed and processing continues. Overall extraction uses `EXTRACT_TIMEOUT=600` and `MAX_EXTRACT_BYTES`. Indexing workers advance independently and logs identify the affected part and message. In Maintenance click the counts to review errors, parts without text and OCR by MIME type, retry a type or reindex Office files.

**Previews** — Select a PDF, Office, RTF or OpenDocument attachment to download the original or browse a page preview. The renderer runs without network or archive volumes and produces one image per page; `MAX_PREVIEW_MB=200` sets the limit. For PDFs you can also choose **Open PDF in browser** for the built-in viewer’s search, selection and zoom. Download files above the limit, protected documents or unsupported formats instead. Quoted-printable and uuencoded attachments are also decoded in blocks during download.

## Optional IMAP deposit

Supply PEM certificates even with an HTTPS proxy. Use this command for startup and updates:

```sh
docker compose -f docker-compose.yml -f compose.deposit.yml up -d --build
```

Enable the deposit in Import and copy the dedicated password immediately. Connect to the certificate hostname with the indicated username, using TLS on 1993 or STARTTLS on 1143. You can set `DEPOSIT_TLS_PORT`, `DEPOSIT_STARTTLS_PORT` and `IMAP_MAX_APPEND_MB` (default 100); ports follow BIND_ADDR. Folders appear empty to avoid downloading the archive to the client. Copy a sample message and check it on the web first. Disable the deposit in your profile to revoke the password.

The IMAP deposit section can enable automatic filters for new messages, which normally wait for confirmation. When enabled, even deletions run without preview. Turning it off returns messages still waiting for indexing to confirmation and does not cancel actions already queued.

## Search and organization

- Search with `invoice & (paid | settled)` or enable RE2 Regex: up to 2048 bytes per expression, case-insensitive unless `(?-i)`, no lookaround or backreferences. Searching all attachments may take time. PostgreSQL may tokenize differently from SQLite: older Light filters predating Boolean search keep their original handling, but check matches before enabling destructive actions.
- Advanced search, also on phones, combines fields, dates and exclusions. **Extension** accepts `pdf` or `.pdf`, **MIME type** an exact type such as `image/jpeg`. Size limits are inclusive, in KiB. By default each attachment condition needs at least one matching attachment, possibly a different one per condition; with **Match conditions on the same attachment**, extension, MIME type, size and attachment name or indexed content form a group evaluated per attachment. Searching for PDF with a 10240 KiB minimum excludes mail with only a small PDF and a large JPEG.
- In the reader choose **Conversation**: search follows Message-ID, References and In-Reply-To. On the desktop **Conversations** groups the whole search before pagination using a private temporary index on disk; each page needs temporary space and a scan of matching headers. Expand a row to select individual messages.
- **Save search** above the folder tree creates a smart folder that reruns the query when opened (the × removes only the saved search). Use `Group/Name` for subfolders or drag a search onto a group or another search to nest it, and onto Save search to return it to the root. **Count and edit** shows current counts and lets you reorder or rename; **Use current search** updates the criteria.
- The **Addresses** tab indexes in the background and counts distinct messages per sender, recipient, address and domain; a domain shared by several recipients counts once per message. Imports update counts in batches and the screen refreshes every five seconds; deletions trigger a background rebuild. CSV export follows the selection. Load tests are described in [BENCHMARK.md](BENCHMARK.md).

## Filters and jobs

With active filters, file imports and syncs with new messages wait for confirmation. In Jobs choose **Apply filters** to preview counts and actions, then confirm or finish without filters. The first matching rule wins, even without actions. Wait for indexing if needed. Automatic runs freeze the rules before waiting for indexing; manual runs use a confirmed preview. Scheduled syncs can opt into automatic processing per account, deletions included. The job keeps its ID while filters run. A failure stops the batch without rolling back earlier actions.

After a crash during filtering, check the held batch and any remote actions already performed before confirming further actions. In-app alerts refresh every minute and list up to ten jobs; no external messages are sent.

**List cleanup** — **Clear completed** and **Clear failed** remove entries from the list without touching messages, exports or indexing; running and queued jobs stay. With **Automatically clear completed** choose after how many days (1, 7, 30 or 90) completed or cancelled jobs leave the list on their own, which helps with frequent automatic syncs. The check runs every ten minutes and the setting is per user. Failed jobs stay until you clear them.

## Dashboard, duplicates and storage

**Dashboard** shows the last 12 active months by message date, original EML size, database size and IMAP account totals (a message in several folders counts once per account). Estimated savings count repeated references to shared data, excluding compression.

**Duplicates** — Find duplicates groups active messages by nonempty Message-ID and sender; different SHA-256 values indicate different originals and copies merged during import cannot appear separately. **All groups** ranks duplicates by size, attachment count or date and **Auto-select** suggests copies to remove: review the IDs and uncheck exceptions before local deletion. Nothing is deleted without confirmation.

**Largest attachments** — Open the message or choose **Delete email**, which removes the whole message. **Remove attachment**, in the viewer or from the selection and results menus, permanently rewrites the local EML while keeping its body and shared data. The preview lists all eligible attachments of matching messages, including those unrelated to the search term: uncheck files to keep. Each message is committed separately, so keep the tab open; cancellation or an error does not undo prior changes. Signatures can break. Back up first. Shared data is reclaimable after its last copy is removed and database space may need compaction.

## Export, backup and restore

### Exports

For the archive, a selection, results or filter actions you can create mbox, mbox.gz, EML TGZ and folder ZIPs with EML or mbox. Messages in several folders can repeat in per-folder formats. These formats omit indexes and OCR text. MBOX, ZIP and TAR.GZ exports process messages in blocks; TAR.GZ may need temporary space for one message at a time.

### Portable and native backups

To migrate a user, use the complete portable backup. Without credentials you must enter them again; to include them choose a separate password of at least 12 characters and supply it when restoring. **Only credentials are encrypted; mail content stays readable.** Protect the file. Restore from Import into an empty profile and review accounts and filters before enabling them.

Native TAR.GZ backups are read back to verify gzip, TAR, message counts and EML hashes. They include history of completed, failed and cancelled jobs and filter statistics; rules are restored only if the destination has no filters. Optionally they include pending jobs: restoring does not run them, so review messages and actions in Jobs before confirming. Portable parameters exclude absolute paths, credentials and deletion requests; still treat logs and backups as sensitive. Large EMLs are restored in 1 MiB chunks with a temporary file for each message above 8 MiB.

Under Export choose **Verify archive integrity** to check EML and attachments with SHA-256 and download a CSV.

### Data protection and schedules

Under **Export → Data protection and schedules**, with independent settings per user:

- **Backups and SHA-256 checks** of messages and attachments: intervals in hours, disabled (0) by default. One maintenance task is queued at a time; intervals count from the last scheduled start. Each backup is reopened to check structure and references, which does not replace the SHA-256 check. Automatic backups exclude credentials. Only registered automatic copies beyond the configured count (3 by default) are removed after a new copy passes verification.
- **Free space reserve** (256 MiB by default): below it, operations may stop and indexing waits. The PostgreSQL container publishes only free space in KiB to a separate volume.

An import with CRC or truncation errors may have committed some messages: repair the source and retry.

### Remote backup

The optional service copies completed native backups, including scheduled ones, keeping user IDs separate, with independent retention. Schedule backups in Export first. For a NAS mount the share on the host and set `BACKUP_DEST=/nas/mailarchiver` and `NAS_DIR`; the rclone config file can be empty. For SFTP or S3 configure a dedicated rclone remote named `vault`, restrict access to its bucket or directory, verify the SFTP host key and set `BACKUP_DEST=vault:mailarchiver`. Keep `rclone.conf` private and outside Git. Start the service and check its logs; the first run also copies existing backups.

```sh
docker compose -f docker-compose.yml -f compose.remote.yml up -d remote-backup
```

### Restore to IMAP

Configure a destination under IMAP accounts and create the remote mailbox first. From the selection or results actions choose **Restore to IMAP**, enter the account ID and mailbox and check the destination. Restore sends the original bytes, including line endings, after SHA-256 verification, with seen and flagged status. A destination followed by `/*` recreates the tree (`/*` alone starts at the root) from the local tree or the source IMAP folders, including hidden ones; older messages without IMAP data use the archive path. Messages in several folders can be copied to each. Reception time is the original one, otherwise the message date and finally server time.

Byte-identical copies with matching IMAP size are skipped. Optional tolerant comparison uses Message-ID and ignores line endings and the Received, Return-Path, Delivered-To and X-Original-To headers; choose exact comparison for forensic copies. Neither comparison ever authorizes remote deletion. Providers that rewrite messages can cause duplicates. **Resume IMAP** in Jobs continues the saved plan; clearing the job discards its checkpoint.

### Service backup

Keep `.env` (including SERVER_SECRET), the STORAGE directory and the complete PostgreSQL volume together and private. Stop Compose before a cold copy of the volumes, or use a PostgreSQL backup that includes roles, the registry and all archive_N databases. Never regenerate SERVER_SECRET for an existing database: it derives profile keys and role passwords. Test restores on an isolated network without connections to IMAP servers.

## Migration to and from Light

### From Light to Server

1. Export a consistent SQLite copy from Light, choosing whether to include credentials. Keep the original and never copy only the file of a database open in WAL mode.
2. Sign in as the target user, preferably empty. Under **Import** choose the SQLite file, or copy it to `storage/<id>/import/` and enter the relative path in the Migration box.
3. For Linux and macOS sb1 secrets choose the original 32-byte binary `credentials.key` **before** starting the upload, over HTTPS. The key is encrypted for the hand-off to the worker and removed once claimed. For client certificates of older archives also select the original uniquely named PKCS#12 files. Without a key, with backups lacking secrets or without Windows conversion, enter passwords again or repeat OAuth. For credentials protected by a portable password, enter the password during migration.
4. Review both options: **Include unfinished jobs without running them** (default) and **Restore which filters were active in Light** (requires confirmation; otherwise filters stay disabled and existing filters with the same name are kept).
5. Check Jobs. The worker processes batches of 100, verifies message sizes and SHA-256, rebuilds parts and PostgreSQL indexes and restores extracted text, folders, flags, local trash, accounts, rules, smart folders, deposit folders, filter dates, schedules, retention settings, folder UID state and completed job history. Running parts return to pending; failed and skipped parts keep their status. Committed batches survive interruptions: repeat the import into the same archive to deduplicate by hash.

New accounts stay disabled. Review rules, permanent deletions, export modes and intervals before enabling them; some Light action formats may need the rule to be recreated. Configure paths and external files separately. Conflicting smart folder names get a numeric suffix, and conversation and duplicate references are remapped through the original message hash, which survives migration in both directions.

Pending jobs received from Light are reviewed in Jobs: confirm the filters of recovered batches, restart a file import by selecting its path on the server again or a sync after enabling the account, or close them. Deletions and exports never restart automatically. To resume an mbox choose Restart and select the same uncompressed file in the import folder: with a saved checkpoint the server verifies size, message count and a digest of the processed prefix before continuing at the next byte. Folders, compressed streams and backups without a checkpoint start again from the beginning.

**Large messages** — Each reconstructed EML is limited to 4096 MiB (`MAX_LIGHT_MESSAGE_MB`; if your `.env` still contains 900, raise it explicitly). Above 32 MiB reconstruction uses a temporary file: allow space in the work directory and the database. SQLite limits for individual values still apply.

### From Server to Light

Under **Export** choose SQLite for Light. You can include pending jobs and preserve active filters: both options are independent of credentials and off by default. By default only completed job history is included, and its messages and logs may be sensitive. Active queues stay on the server. Messages above 32 MiB are spooled to a compressed temporary file and written in blocks. Reconstructable Base64 attachments of at least 2048 bytes are deduplicated by SHA-256.

In an empty portable Light profile, with Light closed, place the file at `dati/archivio.sqlite` and keep existing data separately. Accounts are disabled.

**Credentials for Light on Linux and macOS** — Connect over HTTPS, select Include encrypted credentials, generate a fresh key in the browser and select the downloaded file before starting the export. The key is not in the SQLite file: keep it separately and install it in the new Light profile as `dati/credentials.key` with mode `0600`, never overwriting an existing key. To restore client certificates too, with Light closed and Python 3 and PyNaCl installed, run on your own backup:

```sh
python3 tools/light_certificates.py dati/archivio.sqlite dati/credentials.key
```

The command writes private PKCS#12 files beside the database and sets their paths, leaving accounts disabled. Protect the directory. For Light on Windows, export without credentials and authorize accounts again.

**Credentials from Light on Windows to Server** — Use only your own offline Light backup exported with credentials. In the original Windows profile install recent Python with Tk and SQLite 3.43 or later and run from the project root:

```sh
py -m pip install pywin32 pynacl
py tools/windows_migration.py
```

Choose the backup and separate folders for the encrypted copy and the key. In Import over HTTPS select `credentials.key` first, then upload `migration.sqlite`. Protect the key and remove temporary copies after verification.

## Mobile version

`/mobile` offers search (including advanced search), folders, smart folders, reading and attachments. With a message open, the **Back** button or the phone’s back button returns to the list.

To install it as an app, open /mobile over HTTPS under the configured public path and sign in. Use **Install Mail Archiver** when available or the browser install menu; in Safari use Share and Add to Home Screen. A connection is required: the service worker stores no mail or attachments.

## Updates

Back up first. For a clone run `git pull --ff-only` and `docker compose up -d --build` with your usual overrides, keeping the same Compose project name and paths. Check the version at the top left and preview filters before resuming destructive automation.

Signed updates use GPG key `D4FE FC84 A0C6 428B 9466 CBE3 C4AC BDC0 E367 5DF2` and need Python 3.12+, GnuPG and GitHub access. Use the updater only on standard Compose installations with `.env`: it rebuilds and restarts the stack and keeps the previous app and Compose file; reapply custom overrides separately.

```sh
python3 tools/update.py
python3 tools/update.py --requested ./storage/update.request
```

The first command checks for a release; schedule it with `--apply` using cron to install automatically. Dashboard can check GitHub daily while open (off by default) and offers release files and checksums. **Request signed upgrade** records only the selected version: an administrator installs it with the second command on the Docker host, using the actual STORAGE directory. The latest version, signature and checksum are verified before installation; if the latest version changes, confirm again.

## Tests

Unit tests need pytest and the libraries in `app/requirements.txt`:

```sh
PYTHONPATH=app python3 -m pytest -q tests
```

On a test stack run `python3 tests/instance.py` with PUBLIC_URL, ADMIN_USER and ADMIN_PASSWORD in the environment and requests installed: it creates a profile, checks isolation, upload, TGZ and revocation and leaves the profile disabled. Run `tests/clean_jobs.py` and the other integration checks only against an empty, disposable database.

## Releases and publishing

Run `python3 tools/release.py patch` (or minor or major). Update CHANGELOG.md, run `python3 tools/manuals.py` to regenerate the RTF manuals from the READMEs and test the new image. Stage the changes and run `python3 tools/release.py` without arguments to package the staged Compose sources and checksum in `dist/vX.Y.Z`. Add the new directory to the commit, tag vX.Y.Z and publish. Previous versions remain in dist.

For maintainers, the `origin` remote points to Gitea over HTTPS and `github` to the public repository. Use Python 3.10+, `requests` and an authenticated GitHub CLI. Provide the Gitea token at the prompt or via `GITEA_TOKEN`; keep credentials out of URLs. After building packages and tagging the current commit on `main`, check the files and publish with release notes stored outside the repository. The first command only checks local files; if an upload stops, repeat the second with the same files and notes. The two hosts are updated separately.

```sh
python3 tools/publish.py
python3 tools/publish.py --publish ../notes.md
python3 tools/publish.py --verify
```

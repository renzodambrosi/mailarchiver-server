# Mail Archiver Server

[Italiano](README.md) · [English manual](Manual.en.rtf) · [Releases](CHANGELOG.md)

Original Mail Archiver Server code is licensed under [AGPL-3.0-only](LICENSE). Third-party components retain their own licenses.

A multi-user mail archive for trusted groups. Each profile has a PostgreSQL database and role, a Linux process with its own UID and private storage. Background jobs run while the browser is closed. Users share the host, containers and Tika. There are no disk quotas. Host administrators have access to the data.

## Start and update

Install Docker Engine, Compose v2 and OpenSSL. Run from a clone or unpacked release directory.

```sh
git clone https://github.com/renzodambrosi/mailarchiver-server.git
cd mailarchiver-server
./setup.sh
docker compose up -d --build
docker compose logs -f server
```

Open http://localhost:8080 with admin and the password printed by setup. Click the username to change it. Initial credentials apply only when the registry is created. Password changes revoke sessions. The default bind address is loopback. Update a clone with git pull --ff-only and repeat the Compose command. Stop with docker compose down. Adding -v removes databases. Keep the same Compose project name and storage paths when upgrading a release.

The root page chooses a layout by device. Use /desktop for full management, /mobile for folders, search and reading, /admin to manage users, roles and identity links. Disabling users closes sessions and stops their processes while retaining data. Language and theme follow the browser unless overridden in the menu. Application diagnostics and job history follow the selected language. Docker log labels and IMAP deposit protocol replies use English. External tools and providers may return messages in their own language.

## Resume Gmail sync after Google Takeout

1. Create a **Gmail** account. Leave scheduled sync off for the first import.
2. Under **Import**, select the account in **Google Takeout** and confirm only if the export covers the entire mailbox. Put all volumes in one dedicated folder and import the folder in a single job. For partial exports, leave the account unlinked.
3. If known, enter the export start time in the browser’s local time zone. Avoid using the download date. Otherwise the app uses the most recent Google delivery timestamp on messages with X-Gmail-Labels and goes back 48 hours. The sender’s Date header is ignored. The checkpoint stays unchanged if no usable date is available, no messages were imported or recognized as duplicates, or the importer reported errors.
4. Check the job log. Use the suggested sync date or select **Since last sync** for scheduled checks. An extra hour is included for overlap. Explicit scheduled ranges take precedence.

Linking applies to this import only. It cannot certify completeness or infer IMAP UIDs. Incremental sync can miss older gaps or backdated additions. Choose **All** to check the entire mailbox, especially before enabling remote cleanup.

By default SQLite exports include only closed jobs. Their messages and logs may be sensitive even when credentials are excluded. Active queues stay on the server. On import from Light, running parts return to pending. Failed and skipped parts retain their status.

## HTTPS and reverse proxy

Set PUBLIC_URL to the exact public URL including any port and path, without a trailing slash. The default rejects writes from other origins. For direct TLS put the certificate chain and private key in certs/fullchain.pem and certs/privkey.pem. Restrict key permissions and set the following values in .env before recreating the server. Restart after certificate renewal.

```ini
BIND_ADDR=0.0.0.0
WEB_PORT=8443
PUBLIC_URL=https://mail.example.org:8443
TLS_ENABLED=true
CERT_DIR=./certs
```

### Nginx at the domain root

Use one of these examples with Nginx on the Docker host and an existing HTTPS virtual host. Put the first block in .env and the second inside the Nginx server block. Replace the example hostname and include the public port if needed. The 10 MiB limit applies per request. Large files are uploaded in 8 MiB chunks.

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

For https://mail.example.org/mailarchiver/ keep the trailing slash on proxy_pass so Nginx strips the prefix. The application uses PUBLIC_URL for links, cookie paths and redirects. X-Forwarded-Prefix is unnecessary. The exact location adds a trailing slash and preserves query parameters.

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

Use /mailarchiver/desktop, /mailarchiver/mobile or /mailarchiver/admin. The /mailarchiver/ landing page selects the layout by device. Only host trusted applications on the same domain. Subpaths share a browser origin. Sign in again after changing paths.

Register https://mail.example.org/mailarchiver/auth/callback for Keycloak. For your own Entra client with an automatic callback register https://mail.example.org/mailarchiver/api/oauth/ms/callback and set MS_REDIRECT_URI to that value. Omit /mailarchiver at the domain root. The Thunderbird profile keeps https://localhost for manual completion.

### Apply and verify

```sh
docker compose up -d --build --force-recreate server
sudo nginx -t && sudo systemctl reload nginx
```

Visit /health or /mailarchiver/health on the HTTPS host. Check the JSON response for ok and the version. For Nginx in a container on the same Docker network use http://server:8080/ as the upstream and reload Nginx after recreating the server. If origin checks fail, compare the public scheme, hostname and port with PUBLIC_URL. Configure login rate limits, firewall and monitoring.

## Optional Keycloak

For a subpath use the callback shown above. The following example uses the domain root. Create a confidential OpenID Connect client using Standard Flow, RS256 and S256 PKCE. Register https://mail.example.org/auth/callback exactly. Set OIDC_ISSUER to the realm URL, OIDC_CLIENT_ID and OIDC_CLIENT_SECRET to the client settings. Recreate the server. Keep OIDC_AUTO_CREATE=false to link users manually in /admin. Setting it to true lets each admitted identity create a regular user archive. Restrict client access first. Local logout leaves the SSO session active.

## Import and migration

Upload in 8 MiB blocks, up to 150 GiB by default (UPLOAD_MAX_GB). Select the unchanged file again to resume. Uploaded files remain under storage/<id>/import. After verification, choose Delete file and confirm to permanently remove a source file while keeping archived messages. Files in active or paused imports are protected. On standard Linux Docker the owner UID and GID are 20000 plus the profile ID. Allow space for indexes, exports and temporary files. TGZ mail streams are read sequentially. ZIP and PST extraction may need more space.

Import EML, EMLX, MSG, mbox, Takeout, PST/OST, ZIP, TAR, Thunderbird profiles with extensionless mailboxes and .sbd trees or Maildir cur/new. MSF indexes alone cannot restore mail. Deleted messages are skipped.

Export a consistent SQLite backup from Light. In an empty profile choose the SQLite file in Import. For Linux or macOS sb1 credentials select the original 32-byte credentials.key first over HTTPS. For unconverted Windows DPAPI, backups without secrets or a missing key, enter credentials again. See section 1.10.0 for message size limits. Committed batches survive interruptions. The importer verifies hashes and restores messages, folders, flags, extracted text and supported settings. Completed job history is included. Configure paths and external files separately.

## Synchronization and migration in 1.1.0

Discovery checks known providers, domain HTTPS Autoconfig, Thunderbird ISPDB and DNS SRV/MX. It can verify IMAPS on 993 and STARTTLS on 143 for public hosts. An explicit hostname limits the check to that host. Lookups use the domain without sending email addresses or passwords. Configure private hosts manually and use Test.

One sync at a time is allowed per account. Incremental sync starts one hour before the previous successful run began. The original job runs the entire batch of filters. Automatic runs freeze the rules before waiting for indexing. Manual runs use a confirmed preview. Failures stop the batch without rolling back earlier actions.

Light migration and portable backups preserve schedules, retention settings, automatic filter preferences and folder UID state. New accounts remain disabled. See section 1.10.0 for Light filter settings. Review permanent deletion settings and provide any external Light client certificates before enabling accounts.

## Updating to 1.2.0

Back up first, update the sources and run `docker compose up -d --build` with your usual overrides. Check the version at the top left. Preview saved regex filters before resuming destructive automation. RE2 accepts expressions of up to 2048 bytes, defaults to case-insensitive matching and does not support lookaround or backreferences. Scanning attachments may take time.

Choose SQLite in Export for Light. With Light closed, place the file in `dati/archivio.sqlite` in an empty portable profile. Keep existing data separately. Accounts are disabled. You can preserve filter state. Credentials are excluded by default. Without them, enter passwords again or repeat OAuth. Reversible Base64 bodies of at least 2048 bytes are deduplicated by SHA-256.

**Credentials for Light on Linux and macOS**. Connect over HTTPS. Select Include encrypted credentials, generate a fresh key in the browser, then select the downloaded key file before starting the export. The server encrypts passwords and tokens using that key. The key is not stored in SQLite. Protect it separately. Install it as `dati/credentials.key` with mode `0600` in the new Light profile. Never overwrite an existing key. Mail and attachments remain readable. Client certificates are excluded. For Light on Windows, export without credentials and authorize accounts again. Use the native backup to restore Server.

To migrate credentials from Windows, use only a trusted offline Light backup containing your credentials. In the original Windows profile install recent Python with Tk and SQLite 3.43 or later. Run `py -m pip install pywin32 pynacl` then `py tools/windows_migration.py` from the project root. Choose the backup and separate folders for the encrypted copy and key. In Import over HTTPS select `credentials.key` first, then upload `migration.sqlite`. Protect the key separately and remove temporary copies after verification.

Use Advanced search on mobile to combine fields, dates and exclusions. Select PDF, Office, RTF or OpenDocument attachments in either interface to download the original or preview individual pages. The renderer runs without network or archive volumes. Download files above the preview limit, protected documents or unsupported formats instead.

## IMAP checks and activity

Discovery suggests authentication methods from Autoconfig or IMAP over TLS. Check the hostname, method and username before saving. The first automatic check waits for the configured interval. Accounts with missing credentials are skipped. The account list shows the interval. Automatic checks with no changes, errors or cleanup disappear from history. Cleanup reports moves, permanent deletions and skipped messages separately. TAR imports display the current file path.

Older Light filters marked as predating Boolean search retain their handling of parentheses and operators. SQLite and PostgreSQL may tokenize differently. Check results before enabling destructive actions.

## Mail and automation

Check the detected DNS or provider settings before connecting. Use TLS on 993 or STARTTLS on 143. Keep ALLOW_INSECURE_IMAP=false. SCRAM-SHA-256 and EXTERNAL with a PKCS#12 client certificate are available. For Gmail generate an app password at https://myaccount.google.com/apppasswords. Microsoft OAuth is separate from Keycloak. The default client ID and redirect follow the Thunderbird profile. If redirected to https://localhost paste the entire URL in the authorization dialog. For an organizational app register a permitted Entra client with delegated IMAP.AccessAsUser.All and configure MS_CLIENT_ID and MS_REDIRECT_URI. MS_TENANT accepts organizations, consumers, common or a tenant ID. Known Microsoft calendar trees are skipped. Exclude custom trees with a pattern like Agenda/*.

Choose a schedule in Automation. Zero minutes disables polling. Select since last sync (one hour overlap), 1, 7 or 30 days or all mail. Retention uses server receipt time and can include older messages outside that window. Choose manual runs, scheduled runs or both. Zero days disables deletion. Trash needs MOVE, permanent removal needs UIDPLUS. Gmail retention verifies the message again in Trash. Back up first. Permanent deletion can be irreversible.

When new messages arrive and filters have actions, preview matches in Jobs and confirm or finish without applying. The first matching rule wins. Actions run in order and earlier actions cannot be rolled back. Scheduled runs can opt into automatic batch processing including deletions. Pause and cancel take effect at checkpoints. Long pauses may time out an IMAP session. Rates and remaining time are estimates.

Search with invoice & (paid | settled) or RE2 regex. Addresses and domains count distinct messages and support CSV. Maintenance lists errors, empty text and OCR by MIME type. Reindex Office files to include embedded images. Tools include Tika, LibreOffice, Poppler, Ghostscript, Tesseract and readpst.

## Export and recovery

Select mbox, mbox.gz, EML TGZ or folder ZIP with EML or mbox for searches, selections, filters or all mail. Multiple folders can repeat messages. These formats omit indexing and OCR. To migrate a profile choose the portable backup. Without credentials you must re-enter them. To include credentials provide a separate password of at least 12 characters and supply it when importing. Only credentials are encrypted. Protect the entire backup.

For server recovery keep .env including SERVER_SECRET, storage and the complete PostgreSQL volume together. Stop Compose before a cold copy and test restores offline. Check DB_POOL_SIZE and EXTRACT_WORKERS as the user count grows.

## Optional IMAP deposit

Supply PEM certificates even with an HTTPS proxy. Use this command for startup and updates.

```sh
docker compose -f docker-compose.yml -f compose.deposit.yml up -d --build
```

Enable deposit in Import and copy the dedicated password immediately. Connect to the certificate hostname using the indicated username, TLS on 1993 or STARTTLS on 1143. Configure DEPOSIT_TLS_PORT, DEPOSIT_STARTTLS_PORT and IMAP_MAX_APPEND_MB (default 100). Ports follow BIND_ADDR. Folders appear empty to avoid downloading archived messages. Copy a sample and check it on the web before moving any mail. Disable deposit to revoke the password.

IMAP deposit settings allow automatic filters on new messages. Confirmation is the default. When enabled, even deletions run without preview for each new message. Disabling restores confirmation for deposits still waiting for indexing. It does not cancel actions already queued.

## Release process

Run python3 tools/release.py patch (or minor or major). Update CHANGELOG.md, run python3 tools/manuals.py and test the image. Stage the sources. Run python3 tools/release.py without arguments to package the staged Compose sources and checksum in dist/vX.Y.Z. Stage the new directory, commit, tag vX.Y.Z and attach both files to the Gitea release. Previous versions remain in dist.

## Since 1.4.0

Cleanup fetches up to 25 candidates together and verifies each before remote actions. Changed retention rules cancel cleanup for queued syncs. Manual sync requests reset the timer. ZIP extraction reports progress and supports pause and cancellation between blocks. Address counts refresh every five seconds while indexing.

Admins can add up to eight folders named import2 to import9 under storage/<id> alongside import. Alternatively mount read-only sources under server volumes in a Compose override. For example, user 3 needs read access as UID 20003. Recreate the container. Only the first folder accepts uploads and file removal.

    - /mnt/nas/posta:/srv/archives/3/import2:ro

### 1.5.1

Import Maildir folders or individual messages, check MSF stores and document OCR options. Successful open-ended Gmail sync advances the Takeout checkpoint even with a custom start.

### 1.6.0

Extended LibreOffice fallback and Office selection. OLE and ZIP detection and OCR for embedded media in templates and converted documents, subject to converter support.

### 1.7.0

Migrate closed jobs, deposit folders, filter dates and client certificates. For legacy profiles select the original uniquely named PKCS#12 files and credentials key before upload. See section 1.10.0 for migration limits.

To restore client certificates in Light 1.2.27 on Linux/macOS, export SQLite with credentials over HTTPS. With Light closed, place the database and key in the final data directory and run `python3 tools/light_certificates.py dati/archivio.sqlite dati/credentials.key` with Python 3 and PyNaCl. Only use your own trusted offline backup. This creates private PKCS#12 files beside the database and sets their paths, leaving accounts disabled. Protect this directory and check server settings before enabling accounts. Without a key or with an older paths-only archive you need the original files.

### 1.8.0

In IMAP accounts choose Reconcile Gmail. It checks All Mail via Message-ID and X-GM-MSGID and links UIDs only after byte-exact SHA-256 and local verification, without deleting or changing the sync date. UID + shows verified links versus candidates. Even minor Takeout differences prevent linking. Takeout checks numbered volume sequences, read errors and skipped files before advancing the checkpoint. Without a manifest it cannot detect a missing final volume. Always confirm completeness.

### 1.9.0

Interrupted path imports and syncs resume after restart, excluding destructive operations. Direct mbox files resume from the saved block. Folders and compressed archives replay a verified prefix without storing it again. Keep input unchanged. Under Export, verify EML and blob integrity via SHA-256 and download a CSV. Avoid concurrent changes. SQLite credentials support a portable password of at least 12 characters across Light 1.4 and Server 1.9. Mail remains unencrypted. Protect the file and only use trusted copies. Enter the password in Server migration or open the offline database in Light and unlock credentials under Export. Review accounts before enabling them.

### 1.9.1

In IMAP accounts choose “Link existing Takeout archive” for Gmail. Select a folder including subfolders and preview. Imported files with X-Gmail-Labels are counted once, excluding local trash. Check ownership and completeness as headers cannot prove ownership. The suggested date is the latest Google receipt minus 48 hours. Edit in local time and confirm within one hour to replace the sync cursor. Earlier messages will be excluded from incremental sync. No IMAP UIDs are created and no messages are downloaded or deleted. Use separate folders for different accounts. Wait for any active sync to finish. Fixed activity cleanup and PostgreSQL pool contention.

### 1.9.2

OCR image decoding runs in an isolated process. IMAGE_DECODE_TIMEOUT sets the limit in seconds (default 30). If the decoder hangs or detects corrupt data, the part is marked as failed and processing continues. Indexing workers advance independently. Logs identify the affected part and message. Original attachments remain unchanged.

### 1.9.3

IMAP sync. Leaving a date field with no time sets From to 00:00:00 and Until to 23:59:59 in the browser time zone. Explicit times are preserved. Bounds are inclusive to the second. Leave both date and time empty on either side for an open bound.

## Publishing to Gitea and GitHub

For maintainers, the `origin` remote points to Gitea over HTTPS and `github` points to the public GitHub repository. Use Python 3.10+, `requests` and an authenticated GitHub CLI. Provide the Gitea token at the prompt or via `GITEA_TOKEN`. Keep credentials out of URLs.

After building packages and tagging the current commit on `main`, check the files and publish with release notes stored outside the repository. The first command only checks local files. If an upload stops, repeat the second command with the same files and notes. The two hosts are updated separately.

```sh
python3 tools/publish.py
python3 tools/publish.py --publish ../notes.md
python3 tools/publish.py --verify
```

### 1.10.0

**IMAP sync.** When you specify only a start date and the sync succeeds, the next incremental sync resumes from the time that run started. An end date or a sync error leaves the previous checkpoint unchanged.

**Migration from Light.** Choose the SQLite backup under Import and review both options.

- Importing pending jobs without starting them is selected by default. In Jobs, preview matching messages in recovered batches before confirming the filters. To restart a file import, select its path on the server again. Enable the corresponding account before restarting a sync. Restarting creates a new job. Version 1.11.0 can resume compatible mbox files as described below. You can close other suspended jobs. Deletions and exports never restart automatically.
- Restoring active Light filters requires confirmation. Leave the option unchecked to import disabled filters. Review deletion rules before enabling them. Existing filters with the same name are preserved. New accounts remain disabled.

**Large messages.** Each reconstructed EML defaults to a 4096 MiB limit. If your `.env` still contains `MAX_LIGHT_MESSAGE_MB=900`, change it explicitly to raise the limit. Reconstruction above 32 MiB uses a temporary file. Reserve space in the user’s work directory and in the database. SQLite limits for individual values still apply. `MAX_EXTRACT_BYTES` separately limits indexing.

**OCR.** `OCR_IMAGE_TIMEOUT=30` gives Tesseract 30 seconds per image or page, including language retries. Decoding uses `IMAGE_DECODE_TIMEOUT=30` and overall extraction uses `EXTRACT_TIMEOUT=600`. After updating, run `docker compose up -d --build`.

### 1.10.1

XLSB and PPS previews, configurable preview size, job history and filter statistics in native backups.

Set `MAX_PREVIEW_MB=200` in .env to adjust the preview limit. TAR.GZ backups include completed job history and statistics. Review automatic deletions before reactivating filters.

### 1.11.0

Optional native PDF preview, two-way job and filter migration, verified mbox resume and streamed EML restore.

**Attachments.** Choose Open PDF in browser for text search, selection and native zoom when the browser supports PDF viewing. The page preview remains available.

**SQLite export for Light 1.6.0.** Under Export, choose whether to include pending jobs and preserve active filters. Both options are off by default and independent of credentials. Review automatic deletions first. Batches waiting for confirmation keep their message links. Other operations remain on hold. In-progress deletions are never replayed.

**Resume from Light.** In Jobs choose Restart and select the original uncompressed mbox in the import directory. With a saved checkpoint the server verifies file size, message count and a digest of the processed prefix before continuing at the next byte. If verification fails, check the file or start a fresh import with deduplication. Folders, compressed streams and files without a checkpoint restart from the beginning. IMAP sync uses available folder checkpoints.

**Native backup.** Large EMLs are restored in 1 MiB chunks using a temporary file for each message above 8 MiB. Reserve space in the work directory. History includes completed, failed and cancelled jobs. Filters are restored only if the destination has no existing rules.

### Resuming imports and transferring batches

Under Export you can include pending jobs in native TAR.GZ backups and in SQLite exports for Light. This is off by default. Restoring jobs does not run them. In Jobs, review the batch and actions before confirming. Check the account for a sync or select the original source again for a file import. Portable parameters exclude absolute paths, credentials and deletion requests. Treat backups and logs as sensitive.

With Light 1.6.1 or later, a transferred MBOX checkpoint lets the application verify the preceding messages before continuing at the saved position. Select the same original file. Temporary compressed archive data stays on the original installation.

Under Import, fast recovery is optional for a single compressed archive. The first stage writes decompressed messages to the working directory. Allow space for all messages and metadata. After a crash during the second stage, processing can resume at the committed block. Interrupted preparation must start again. Direct streaming remains the default.

MBOX, ZIP and TAR.GZ exports process messages in blocks. TAR.GZ may need temporary space for one message at a time. Downloads also decode quoted-printable and uuencoded attachments in blocks.

### 1.11.1

Job recovery and transfer, optional pending batches in native backups, bounded exports and MIME attachment decoding.

### 1.12.0

Backup verification, schedules, safety limits and alerts.

## Data protection and schedules

In Export open Data protection and schedules. Set intervals in hours for backups and SHA-256 checks of messages and attachments. Both default to disabled (0). The scheduler queues one maintenance task at a time. Leave the program running. Intervals count from the last scheduled start.

Each SQLite backup is reopened to check its structure and references. Schedule separate SHA-256 checks for message and attachment data. Automatic backups exclude credentials. Only registered automatic copies beyond the configured count (default 3) are removed after a new copy passes verification. Keep an independent copy on another device.

Below the free space reserve (default 256 MiB) operations may stop with an error. Indexing waits until space is available. The threshold is checked periodically and does not allocate space. Allow additional temporary space for large transfers.

The default limit of 100 messages applies per IMAP cleanup and per automatic batch with deletion rules. The preliminary count can include messages that would later be excluded. If blocked, review the jobs before proceeding manually. Manual operations remain under your control.

After a crash during filtering, check the held batch and any remote actions already performed before confirming further actions. An import with CRC or truncation errors may have committed some messages. Repair the source and retry. In-app alerts refresh every minute and list up to ten jobs. No external messages are sent.

Native TAR.GZ backups are read back to verify gzip, TAR, message counts and EML hashes. The PostgreSQL container publishes only free space in KiB to a separate volume. Each user has independent settings.

### 1.12.1

Address indexes, load testing and user isolation.

Sorting by increasing message count now uses a dedicated index with alphabetical tie breaking. After upgrading, the first startup may need additional disk space and time to create this index. See BENCHMARK.md in the repository for the synthetic workload and measurement conditions. Exact address and domain lookups across both roles can now use the existing sender and recipient indexes.

Imports update directory counts in batches. Multiple recipients sharing a domain count once per message. Deletion or purging triggers a background rebuild. Counts are also refreshed on the first migration. See [load tests](BENCHMARK.md).

### 1.13.0

Dashboard, duplicate review, attachment search and mobile PWA.

### Dashboard and attachment search

Open Dashboard for the last 12 active months by message date, original EML size, database size and IMAP account totals. A message in several folders counts once per account. Estimated savings count repeated references to shared data, excluding compression.

Find duplicates groups active messages by nonempty Message-ID and sender. Review opens the group in Archive. Different SHA-256 values indicate different originals. Compare the messages and select individual copies before using local deletion. There is no automatic deletion. Copies merged during import cannot appear separately.

In advanced search, enter pdf or .pdf under Extension, or an exact MIME type such as image/jpeg. Matching ignores case. Each condition applies to the message, so two conditions may match different attachments.

To install on your phone, open /mobile over HTTPS under the configured public path and sign in. Use Install Mail Archiver when available or the browser install menu. In Safari use Share and Add to Home Screen. The app requires a connection. The service worker stores no mail or attachments.

### 1.14.0

Attachments, threads, smart folders, IMAP restore, remote backup, quotas, TOTP and updates.

## 1.14.0 – Storage, conversations and restore

In Dashboard open Largest attachments. Inspect the message or choose Delete email and confirm the deletion mode. This removes the whole message. Shared data is reclaimable only after its last copy is removed. Database space may be reused internally.

In advanced search set inclusive size limits in KiB (1 KiB = 1024 bytes). Each attachment condition checks for at least one match. Different conditions may match different attachments.

In the reader choose Conversation. Search follows Message-ID, References and In-Reply-To across indirect replies. Choose Save search above the folder tree to create a smart folder. Opening it reruns the query. The × removes only the saved search.

Configure a destination under IMAP accounts and create the remote mailbox first. Choose Restore to IMAP for selected messages or all results, enter the account ID and mailbox name and check the destination. APPEND copies messages with seen and flagged status. The server receipt date may change. Interrupted transfers leave completed copies in place. Repeating may create duplicates.

Dashboard can check GitHub daily while the application is open. This is off by default. See README for signed updates.

Local users can open their profile, enter their current password, choose Enable TOTP and enter the key into an authenticator (SHA1, six digits, 30 seconds). Confirm a code within five minutes. Wait for the next code before logging in. Other sessions are revoked. Another administrator can reset TOTP. Keep a second local administrator for recovery. Keycloak uses its own MFA.

Edit a user in Admin to set a quota in MiB (0 = unlimited). This application limit counts PostgreSQL and tenant files, blocks uploads and deposit, and checks jobs and indexing periodically. Active writes can temporarily exceed the limit. Deleting database rows may require vacuuming before physical usage drops.

Remote backup copies completed native backups, including scheduled backups, keeping user IDs separate. Remote copies are retained independently. Schedule backups in Export first. For NAS mount the share on the host. For SFTP or S3 configure a dedicated rclone remote named vault, restrict access to its bucket or directory and verify the SFTP host key. Keep rclone.conf private outside Git. Set BACKUP_DEST=vault:mailarchiver or /nas/mailarchiver and set NAS_DIR for NAS. Use a valid config file, empty for NAS. Start the optional service with the following command and check its logs. It copies existing backups on first run.



    docker compose -f docker-compose.yml -f compose.remote.yml up -d remote-backup



GPG · D4FE FC84 A0C6 428B 9466 CBE3 C4AC BDC0 E367 5DF2

Run python3 tools/update.py to check for a release. Schedule it with --apply using cron or Task Scheduler to install automatically. Requires Python 3.12+, GnuPG and GitHub access. Updates verify the signed manifest with the pinned key. Back up first. Use only on standard Compose installations with .env. The updater rebuilds and restarts the stack and keeps the previous app and Compose file. Reapply custom overrides separately.

### 1.14.1

Exact IMAP literals, streaming SQLite export, smart folders and same-attachment search.

### Matching a single attachment

Enable Match conditions on the same attachment in advanced search to combine extension, MIME type, size and attachment name or indexed content. The attachment rules form one group at the position of the first such rule. AND, OR and NOT within this group apply to each attachment. At least one attachment must match the group. Searching for PDF and a minimum size of 10240 KiB excludes mail with only a small PDF and a large JPEG. Leave the option off for independent matches. Filters and smart folders retain this setting.

IMAP restore sends the original message bytes, including line endings, after SHA-256 verification. The remote provider can still rewrite the stored copy. SQLite exports of messages over 32 MiB spool compressed data to temporary disk and write it into SQLite incrementally. Allow temporary space for the largest compressed message. SQLite row limits still apply. Smart folders travel in both directions with Light. Conflicting names receive a numeric suffix. Conversation and duplicate references from Light are remapped by the original message hash.

### 1.15.0

IMAP restore, smart folders, conversations, duplicates and attachments.

### Restore and organize mail

On the desktop, Conversations groups the whole search before pagination using Message-ID, References and In-Reply-To. Expand a row to select individual messages. Actions on all results still apply to every matching message. Grouping very large searches needs additional memory.

Save a search as Group/Name to create a smart subfolder. Expand Count and edit to see its current count, reorder or rename it. Open a saved search, change the criteria and choose Use current search to update it.

Restore to IMAP accepts one destination or a prefix followed by /* to recreate the visible archive tree. Use /* alone for the root. Messages in several folders can be copied to each. Original reception time falls back to the message date and finally server time. Only byte-identical copies with matching IMAP size are skipped. Providers that rewrite messages can cause duplicates. Resume IMAP in Jobs continues the saved plan after cancellation or failure. Clearing the job discards its checkpoint.

In Overview, Auto-select suggests which copies to remove in a duplicate group by size, attachment count or date. Review before confirming because copies can differ. Remove attachment permanently rewrites the local EML, preserving its body and retaining shared data. Signatures can break. Export originals first. Busy parts and root messages cannot be stripped. Database space is reused internally until compaction.

### 1.16.0

Disk-backed conversations, IMAP restore and bulk management.

### Storage, IMAP and updates

Conversations uses a private temporary index on disk for message links. Only groups on the requested page are returned with their member IDs. Allow temporary space and time to scan matching headers on each page. Drag a saved search onto a group or another search to nest it. Drop it on Save search to return to the root. Counts refresh on load and every five minutes while visible.

IMAP restore with /* offers the local tree or source IMAP folders, including hidden source locations. New syncs remember source paths and label names. For older messages the stored mailbox may lack the original delimiter or labels. Without IMAP data the archive path is used. Optional tolerant comparison checks Message-ID candidates and ignores line endings and changes to Received, Return-Path, Delivered-To and X-Original-To. This can skip messages differing only in those fields. Choose exact comparison for forensic copies. Neither comparison is used to authorize remote deletion.

In Dashboard choose All groups to rank duplicates by size, attachment count or date, review the proposed IDs and uncheck exceptions before local deletion. Copies may differ. The viewer can remove individual attachments. The selection and results menus preview all eligible attachments of matching messages, including those unrelated to the search term. Uncheck files to keep. Each message is committed separately. Keep the tab open. Cancellation or an error does not undo prior changes. Original EMLs and signatures are affected permanently. Back up first. Original message hashes now survive migration in both directions so the same originals are recognized on reimport.

Dashboard offers release files and checksums from GitHub. Request signed upgrade records only the selected version. Configure the external updater on the host if desired. It checks the latest version, signature and checksum before installation. If the latest version changes, confirm again. Back up before upgrading.

Administrators only. Run on the Docker host with the correct STORAGE directory, for example python3 tools/update.py --requested ./storage/update.request

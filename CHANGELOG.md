# Mail Archiver Server

## 1.16.13

- La pulizia IMAP controlla sul server che ogni email sia stata davvero tolta, anche quando il comando risulta riuscito, e riprova se è rimasta.
- IMAP cleanup checks on the server that every message was actually removed, even when the command succeeded, and retries if it is still there.
- Le email segnate come tolte ma ancora presenti sul server vengono riprese alla pulizia successiva.
- Messages marked as removed but still on the server are processed again by the next cleanup.

## 1.16.12

- Se sul server ci sono più email con lo stesso Message-ID ma contenuto diverso, la pulizia IMAP archivia a parte le versioni mancanti e le verifica prima di toglierle. Prima restavano sul server.
- If the server holds several messages with the same Message-ID but different content, IMAP cleanup archives the missing versions separately and verifies them before removing them. Previously they stayed on the server.

## 1.16.11

- La pulizia IMAP toglie a gruppi anche le email non ancora confrontate con l’archivio, per esempio dopo una sincronizzazione eseguita con una versione precedente o con la conservazione disattivata.
- IMAP cleanup also removes in groups the messages not yet compared with the archive, for example after a sync run with an earlier version or with retention turned off.
- La sincronizzazione sostituisce le copie Google Takeout con l’originale del server anche se la conservazione è disattivata.
- Sync replaces Google Takeout copies with the server original even when retention is turned off.
- I manuali spiegano quando conviene Google Takeout e quando la sincronizzazione diretta con Gmail, e come attivare la pulizia dopo un Takeout.
- The manuals explain when to use Google Takeout or a direct Gmail sync, and how to enable cleanup after a Takeout.

## 1.16.10

- La pulizia IMAP non scarica più una seconda volta le email che la sincronizzazione ha già confrontato con l’archivio e le toglie a gruppi. Prima ricontrolla la copia locale, la data sul server e le regole.
- IMAP cleanup no longer downloads a second time the messages the sync already compared with the archive, and removes them in groups. It first rechecks the local copy, the server date and the rules.
- La sincronizzazione sostituisce subito le copie Google Takeout più vecchie del limite di conservazione con l’originale del server, quando differiscono solo per ciò che Takeout altera.
- Sync immediately replaces Google Takeout copies older than the retention limit with the server original, when they differ only by what Takeout alters.
- La pulizia IMAP avvisa se sul server restano email vecchie non collegate all’archivio, per esempio importate solo da Google Takeout, e indica come collegarle.
- IMAP cleanup warns when old messages not linked to the archive remain on the server, for example those only imported from Google Takeout, and explains how to link them.

## 1.16.9

- L’interfaccia mobile usa tutta la larghezza dello schermo. Su PC e tablet ogni email occupa una riga; sul telefono l’elenco è più compatto.
- The mobile interface uses the full screen width. On PCs and tablets each message takes one row; on phones the list is more compact.
- Nell’interfaccia mobile in italiano gli operatori della ricerca avanzata sono E, O e non, come su desktop.
- In the Italian mobile interface the advanced search operators are now in Italian, as on desktop.

## 1.16.8

- La restart policy dei container si imposta con `RESTART_POLICY` nel `.env`. Senza la variabile resta `unless-stopped`.
- The container restart policy is set with `RESTART_POLICY` in `.env`. Without the variable it stays `unless-stopped`.

## 1.16.7

- Sincronizzazione e pulizia IMAP riprendono da sole se il server rifiuta un comando o chiude la connessione, con attese crescenti e per circa un giorno. Il registro riporta la risposta del server.
- IMAP sync and cleanup resume by themselves if the server refuses a command or closes the connection, with increasing waits and for about a day. The job log shows the server response.
- La connessione IMAP viene rinnovata ogni 30 minuti per evitare interruzioni. Il valore si cambia con `IMAP_RECONNECT_MINUTES`.
- The IMAP connection is renewed every 30 minutes to avoid interruptions. Change the value with `IMAP_RECONNECT_MINUTES`.
- Eliminazione definitiva su Gmail: se la connessione cade dopo lo spostamento nel cestino, l’eliminazione viene completata alla ripresa.
- Permanent deletion on Gmail: if the connection drops after the move to trash, deletion is completed on resume.

## 1.16.6

- La pulizia IMAP recupera dal server le lettere accentate che Google Takeout ha sostituito con � nelle vecchie email: prima salva l’originale e aggiorna testo e ricerca, poi cancella. Finora queste email venivano saltate.
- IMAP cleanup recovers from the server the accented letters Google Takeout replaced with � in old messages: it first stores the original and updates text and search, then deletes. Until now these messages were skipped.

## 1.16.5

- Il registro spiega perché la pulizia IMAP salta un’email già mentre lavora, e i totali restano anche se annulli l’attività.
- The job log explains why IMAP cleanup skips a message while it is still running, and the totals are kept even if you cancel.

## 1.16.4

- La pulizia IMAP funziona anche per le email importate prima da Google Takeout: se differiscono solo per le modifiche di Takeout, l’archivio salva l’originale esatto del server e poi lo cancella.
- IMAP cleanup also works for messages first imported from Google Takeout: if they differ only by what Takeout alters, the archive stores the exact server original and then deletes it.
- La pulizia IMAP chiede prima al server quali email ha ancora: quelle non più visibili non vengono controllate né contate nella soglia.
- IMAP cleanup first asks the server which messages it still has: those no longer visible are neither checked nor counted towards the limit.
- L’avanzamento indica quante email vengono saltate e il registro spiega il motivo, con alcuni ID di esempio.
- Progress shows how many messages are skipped and the job log explains why, with a few sample IDs.

## 1.16.3

- Attività mostra l’avanzamento reale quando pulisce o cancella email dal server IMAP: email controllate, email tolte e percentuale. Prima la barra restava ferma fino alla fine.
- Jobs shows real progress while cleaning or deleting messages on the IMAP server: messages checked, messages removed and percentage. The bar used to stand still until the end.
- Se annulli una cancellazione a metà, l’archivio ricorda le email già tolte dal server.
- If you cancel a deletion halfway, the archive remembers the messages already removed from the server.

## 1.16.2

- Quando la pulizia IMAP o un filtro automatico supera la soglia di cancellazioni, il messaggio indica quante email ha trovato, la soglia e dove cambiarla. Un’email con più etichette Gmail conta una volta sola.
- When IMAP cleanup or an automatic filter exceeds the deletion limit, the message shows how many messages were found, the limit and where to change it. A message with several Gmail labels counts once.
- La soglia di cancellazioni passa da Esporta ad Account IMAP, sotto l’elenco degli account, e si chiama «Massimo email da cancellare per volta». Il valore già impostato resta valido.
- The deletion limit moves from Export to IMAP accounts, below the account list, and is now “Maximum messages deleted at a time”. Your current value is kept.

## 1.16.1

- Vista mobile: il pulsante per tornare all’elenco si chiama Indietro e anche il tasto indietro del telefono chiude l’email aperta. Il corpo dell’email non aggiunge più passi alla cronologia del browser, anche sul desktop.
- Mobile view: the button that returns to the list is now Back, and the phone’s back button also closes the open message. The message body no longer adds browser history entries, on the desktop too.
- Attività: pulizia automatica, per utente, delle attività completate o annullate più vecchie di 1, 7, 30 o 90 giorni. Quelle in errore restano finché non le pulisci.
- Jobs: per-user automatic cleanup of completed or cancelled jobs older than 1, 7, 30 or 90 days. Failed jobs stay until you clear them.
- README riorganizzati per argomento, note di versione spostate in questo file e manuali RTF rigenerati. Corretta la vecchia indicazione «senza quote disco individuali».
- READMEs reorganized by topic, version notes moved to this file and RTF manuals regenerated. Removed the outdated “no individual disk quotas” statement.

## 1.16.0

- Conversazioni su disco, ripristino IMAP e gestione massiva.
- Disk-backed conversations, IMAP restore and bulk management.

## 1.15.0

- Ripristino IMAP, cartelle dinamiche, conversazioni, duplicati e allegati.
- IMAP restore, smart folders, conversations, duplicates and attachments.

## 1.14.1

- Ripristino IMAP fedele, esportazione SQLite a blocchi, cartelle dinamiche e ricerca sullo stesso allegato.
- Exact IMAP literals, streaming SQLite export, smart folders and same-attachment search.

## 1.14.0

- Allegati, conversazioni, cartelle dinamiche, ripristino IMAP, backup remoto, quote, TOTP e aggiornamenti.
- Attachments, threads, smart folders, IMAP restore, remote backup, quotas, TOTP and updates.

## 1.13.0

- Dashboard, duplicati, ricerca allegati e PWA mobile.
- Dashboard, duplicate review, attachment search and mobile PWA.

## 1.12.1

- Indici e conteggi incrementali per indirizzi, test di carico e isolamento utenti.
- Address indexes and incremental counts, load testing and user isolation.

## 1.12.0

- Verifica backup, pianificazione, soglie di sicurezza e avvisi.
- Backup verification, schedules, safety limits and alerts.

## 1.11.1

- Ripresa e trasferimento delle attività, backup nativi con lotti facoltativi, esportazione a blocchi e allegati MIME.
- Job recovery and transfer, optional pending batches in native backups, bounded exports and MIME attachment decoding.

## 1.11.0

- Anteprima PDF nativa facoltativa, migrazione bidirezionale di attività e filtri, ripresa MBOX verificata e ripristino EML a blocchi.
- Optional native PDF preview, two-way job and filter migration, verified mbox resume and streamed EML restore.

## 1.10.1

- Anteprime XLSB e PPS, limite configurabile, storico attività e statistiche dei filtri nei backup nativi.
- XLSB and PPS previews, configurable preview size, job history and filter statistics in native backups.

## 1.10.0

- Ripresa IMAP allineata a Light, importazione SQLite di grandi messaggi a blocchi, recupero delle attività in sospeso e ripristino facoltativo dello stato dei filtri. Timeout OCR per immagine configurabile.
- Aligned IMAP cursors, chunked migration of large Light messages, recovery of unfinished jobs and optional filter state restoration. Configurable per-image OCR timeout.

## 1.9.3

- Sincronizzazione IMAP. Quando lasci il campo data, se manca l’ora, Da assume 00:00:00 e Fino a assume 23:59:59 nel fuso del browser. Gli orari espliciti vengono mantenuti. Gli estremi sono inclusivi al secondo. Un campo data e ora interamente vuoto lascia aperto quel lato dell’intervallo.
- IMAP sync. Leaving a date field with no time sets From to 00:00:00 and Until to 23:59:59 in the browser time zone. Explicit times are preserved. Bounds are inclusive to the second. Leave both date and time empty on either side for an open bound.

## 1.9.2

- La decodifica delle immagini per l’OCR avviene in un processo isolato. IMAGE_DECODE_TIMEOUT imposta il limite in secondi (30 di default). Se il decoder si blocca o rileva dati corrotti, la parte viene segnalata in errore e la coda prosegue. I worker di indicizzazione avanzano in modo indipendente. I log riportano gli identificativi della parte e del messaggio. Gli allegati originali restano invariati.
- OCR image decoding runs in an isolated process. IMAGE_DECODE_TIMEOUT sets the limit in seconds (default 30). If the decoder hangs or detects corrupt data, the part is marked as failed and processing continues. Indexing workers advance independently. Logs identify the affected part and message. Original attachments remain unchanged.

## 1.9.1

- In Account IMAP, accanto a Gmail, scegli «Associa archivio Takeout esistente». Seleziona una cartella, incluse le sottocartelle, e avvia Anteprima. Vengono contati una sola volta i messaggi importati da file con X-Gmail-Labels, escluso il cestino locale. Controlla account e completezza: le intestazioni non provano a chi appartiene la posta. La data proposta è l’ultima ricezione Google meno 48 ore. Puoi correggerla in ora locale. Conferma entro un’ora per sostituire il punto di ripresa. I messaggi più vecchi saranno esclusi dalla sincronizzazione incrementale. Non vengono creati UID IMAP, scaricate email o eseguite cancellazioni. Per account diversi usa cartelle separate. Se hai una sincronizzazione attiva attendi che finisca. Corrette la pulizia delle attività e la gestione delle connessioni PostgreSQL.
- In IMAP accounts choose “Link existing Takeout archive” for Gmail. Select a folder including subfolders and preview. Imported files with X-Gmail-Labels are counted once, excluding local trash. Check ownership and completeness as headers cannot prove ownership. The suggested date is the latest Google receipt minus 48 hours. Edit in local time and confirm within one hour to replace the sync cursor. Earlier messages will be excluded from incremental sync. No IMAP UIDs are created and no messages are downloaded or deleted. Use separate folders for different accounts. Wait for any active sync to finish. Fixed activity cleanup and PostgreSQL pool contention.

## 1.9.0

- Dopo un arresto ripartono importazioni da percorso e sincronizzazioni interrotte, escluse le operazioni distruttive. Gli mbox diretti ripartono dal blocco salvato. Per cartelle e archivi compressi si rilegge il prefisso verificato senza archiviare due volte. Conserva invariata la sorgente. In Esporta scegli Verifica integrità archivio per controllare EML e allegati SHA-256 e ottenere un CSV. Durante il controllo evita modifiche. Esportando SQLite con credenziali scegli una password portabile di almeno 12 caratteri per Light 1.4 e Server 1.9. La posta resta in chiaro. Usa solo copie fidate e proteggi il file. Su Server inserisci la password nella migrazione, su Light apri la copia offline come archivio e sblocca le credenziali da Esporta. Controlla gli account prima di riattivarli.
- Interrupted path imports and syncs resume after restart, excluding destructive operations. Direct mbox files resume from the saved block. Folders and compressed archives replay a verified prefix without storing it again. Keep input unchanged. Under Export, verify EML and blob integrity via SHA-256 and download a CSV. Avoid concurrent changes. SQLite credentials support a portable password of at least 12 characters across Light 1.4 and Server 1.9. Mail remains unencrypted. Protect the file and only use trusted copies. Enter the password in Server migration or open the offline database in Light and unlock credentials under Export. Review accounts before enabling them.

## 1.8.0

- In Account IMAP scegli Riconcilia Gmail. Cerca in Tutti i messaggi tramite Message-ID e X-GM-MSGID. Collega gli UID solo con SHA-256 identico e copia locale verificata, senza cancellare o spostare la data di sincronizzazione. Nel riepilogo UID + indica i collegamenti verificati rispetto ai candidati. Differenze anche minime tra Takeout e Gmail lasciano il messaggio scollegato. La verifica Takeout controlla sequenza dei volumi numerati, errori di lettura e file ignorati prima di aggiornare la data. Senza un manifesto non può rilevare un ultimo volume assente. Conferma sempre la completezza.
- In IMAP accounts choose Reconcile Gmail. It checks All Mail via Message-ID and X-GM-MSGID and links UIDs only after byte-exact SHA-256 and local verification, without deleting or changing the sync date. UID + shows verified links versus candidates. Even minor Takeout differences prevent linking. Takeout checks numbered volume sequences, read errors and skipped files before advancing the checkpoint. Without a manifest it cannot detect a missing final volume. Always confirm completeness.

## 1.7.0

- Migrazione Light con storico concluso, cartelle del deposito, date dei filtri e certificati. Per i vecchi archivi seleziona i file PKCS#12 originali con nomi univoci e la chiave delle credenziali prima del caricamento. MAX_LIGHT_MESSAGE_MB regola la dimensione degli EML (900 MiB, massimo 950). Prevedi RAM adeguata.
- Migrate closed jobs, deposit folders, filter dates and client certificates. For legacy profiles select the original uniquely named PKCS#12 files and credentials key before upload. MAX_LIGHT_MESSAGE_MB controls the EML limit (900 MiB, maximum 950). Allow sufficient RAM.

## 1.6.0

- Estesi il recupero LibreOffice e la selezione Office. Riconoscimento da contenitori OLE e ZIP. OCR dei media anche nei modelli e nei documenti convertiti, secondo i filtri di conversione installati.
- Extended LibreOffice fallback and Office selection. OLE and ZIP detection and OCR for embedded media in templates and converted documents, subject to converter support.

## 1.5.1

- Importazione Maildir anche da cur, new o singolo file. Verifica degli archivi MSF. Impostazioni OCR documentate. Una sincronizzazione Gmail manuale riuscita senza data finale avanza la ripresa Takeout anche con un intervallo personalizzato.
- Import Maildir folders or individual messages, check MSF stores and document OCR options. Successful open-ended Gmail sync advances the Takeout checkpoint even with a custom start.

## 1.5.0

- Guida interattiva a ricerca e regex, pagine per gli indirizzi di ciascun dominio e riepilogo degli avvisi IMAP.
- SQLite per Light con storico concluso. Al ritorno su Server vengono conservati gli stati di indicizzazione.
- Google Takeout completo associabile a Gmail. Ripresa dalla data indicata o stimata con margine, con verifica completa sempre disponibile.
- Interactive search and regex help, per-domain paging, IMAP warning summaries, closed job history in SQLite, restored indexing states and Gmail sync checkpoints for complete Takeout imports.

## 1.4.0

- Verifica IMAP per gruppi, timer riprogrammato dopo la richiesta manuale e verifica delle regole di pulizia alla partenza e durante il lavoro.
- Estrazione ZIP con progresso, pausa e annullamento. Percentuale e aggiornamento della rubrica. Fino a nove cartelle di importazione per profilo.
- Batched cleanup checks, manual timer reset, queued retention policy safeguards, interruptible ZIP extraction, live address progress and additional per-user import roots.

## 1.3.1

- Riconnessione IMAP alla ripresa e verifica di UIDVALIDITY. Le bozze e le cartelle cestino contrassegnate sono escluse dalla pulizia automatica.
- Recupero Exchange con due letture alternative. Avvisi preesistenti spostati in Exchange/IMAP4 per il controllo manuale, senza eliminare la copia locale.
- Un errore di pulizia viene segnalato separatamente senza invalidare una sincronizzazione riuscita.
- IMAP reconnect and UID checks, Exchange retries and quarantine, draft protection and separate cleanup warnings.

## 1.3.0

- Barra mobile compatta con pulsanti per tema, lingua, desktop e uscita.
- Sincronizzazione IMAP dopo l’intervallo configurato, verifica delle credenziali disponibili e rimozione dei controlli automatici senza novità.
- Rilevamento dei metodi di autenticazione, indicazioni di accesso e controlli aggiuntivi sulla pulizia remota. Conteggi separati per spostamenti, eliminazioni e messaggi saltati.
- Filtri automatici facoltativi per il deposito IMAP, disattivati per impostazione predefinita. Compatibilità con i filtri storici di Light e percorso del file corrente durante le importazioni TAR e TGZ.
- SQLite per Light con deduplicazione degli allegati e credenziali cifrate facoltative per Linux e macOS. Conserva credentials.key separatamente. Su Windows autorizza di nuovo gli account.
- Compact mobile controls, IMAP scheduling and authentication improvements, safer cleanup, optional automatic deposit filters, legacy filter support, TAR progress and deduplicated SQLite exports with optional encrypted credentials for Light on Linux and macOS.

## 1.2.0

- Esportazione SQLite per Light senza segreti, ricerca RE2, lettura diretta di EMLX, MSG e mbox.gz nei TAR e riepilogo delle azioni. Conversione locale facoltativa delle credenziali Windows.
- Ricerca avanzata mobile, anteprime PDF e Office isolate, cambio password in tema scuro e versione su entrambe le interfacce.
- Eliminazione con conferma dei file di importazione e stime in minuti interi. Risolto un conflitto fra indicizzazione e conclusione senza filtri.
- Light SQLite export, Windows migration helper, streaming imports, RE2, mobile advanced search, document previews and source file removal.
- Aggiorna con docker compose up -d --build. Review existing regex filters before running destructive actions.

## 1.1.0

- Rilevamento Autoconfig e Thunderbird ISPDB, controllo IMAP e sincronizzazione esclusiva per account.
- Cursore incrementale riferito all’avvio, filtri nella stessa attività e regole automatiche fissate prima dell’indicizzazione.
- Ripristino della pianificazione, pulizia e stato UID da Light e backup portabili.
- Provider discovery, serialized syncs, single-job filter batches and portable automation settings.

## 1.0.2

- Supporto ai sottopercorsi Nginx tramite PUBLIC_URL, inclusi cookie, reindirizzamenti, callback e immagini incorporate.
- Esempi con e senza sottopercorso nei README e nei manuali RTF in entrambe le lingue.
- Nginx subpath hosting through PUBLIC_URL with scoped cookies, redirects, callback URLs and inline images. Both guides include root and subpath configurations.

## 1.0.1

- La diagnostica, gli errori API e lo storico delle attività seguono la lingua selezionata, anche per le attività precedenti.
- Completate le traduzioni degli avvisi IMAP, dei filtri e dell'indicizzazione. Aggiornati i manuali italiano e inglese.
- Diagnostics, API errors and job history now follow the selected language. Updated IMAP warnings, filter and indexing messages and both manuals.

## 1.0.0

- Filtri in blocco con anteprima e conferma, pausa e statistiche di importazione.
- Automazione IMAP, pulizia Gmail verificata, autodetect, SCRAM e certificati client.
- Thunderbird, Maildir, esportazioni per cartella e backup portabili con credenziali facoltative.
- Indirizzi preaggregati, OCR Office, interfaccia italiana e inglese, temi e deposito IMAP facoltativo.
- First packaged Compose release with batch filtering, portable backups, mailbox discovery, Office OCR and optional multi-user IMAP deposit.

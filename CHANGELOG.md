# Mail Archiver Server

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

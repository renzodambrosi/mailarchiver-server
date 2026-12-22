# Mail Archiver Server

[English](README.en.md) · [Manuale RTF](Manuale.it.rtf) · [Versioni](CHANGELOG.md)

Il codice originale di Mail Archiver Server è distribuito con licenza [AGPL-3.0-only](LICENSE). I componenti di terze parti mantengono le rispettive licenze.

Per piccoli gruppi e famiglie. Il menu permette di scegliere tema e lingua, oppure di seguire il browser. Anche i messaggi diagnostici e lo storico delle attività seguono la lingua scelta. Le diciture dei log Docker e le risposte del deposito IMAP sono in inglese. I messaggi di strumenti esterni e provider mantengono la lingua originale. Ogni utente ha un archivio PostgreSQL, un ruolo database, un processo Linux con UID dedicato e cartelle private. Il gateway Python espone una sola porta. L'archivio continua a sincronizzarsi anche quando il browser è chiuso.

## Avvio

Servono Docker Engine, Docker Compose v2 e OpenSSL sul computer che prepara la configurazione.

```sh
git clone https://github.com/renzodambrosi/mailarchiver-server.git
cd mailarchiver-server
./setup.sh
docker compose up -d --build
docker compose logs -f server
```

Apri [localhost](http://localhost:8080) con utente `admin` e la password mostrata da setup. Il primo avvio può richiedere qualche secondo dopo il login. Clicca sul nome per cambiare password. Le credenziali iniziali in `.env` vengono lette solo alla creazione del registro. Lo script non sovrascrive un file esistente.

- `/` sceglie la vista in base al dispositivo. Usa `/desktop` per tutte le operazioni e `/mobile` per ricerca, cartelle, lettura e allegati.
- `/admin` permette di creare utenti, cambiare password e ruolo, collegare identità Keycloak e disattivare utenti. Disattivando un utente chiudi le sessioni e arresti il processo entro pochi secondi. I dati restano sul server.
- Le sessioni locali durano fino a 12 ore. I cookie sono HttpOnly e diventano Secure con PUBLIC_URL HTTPS. Il cambio password revoca le sessioni dell'utente.
- In `storage/<id>/` ogni utente ha `import`, `export`, `work` e `data`. Per copiare file dal sistema host usa l'ID indicato in Utenti e assegna i file all'UID e GID 20000 + ID. Per il primo admin sono 20001 su Docker Linux senza rimappatura. Non rendere pubbliche queste directory.
- Per aggiornare esegui `git pull` e `docker compose up -d --build`. Per arrestare usa `docker compose down`. Il parametro `-v` cancellerebbe i database.

## Riprendere la sincronizzazione Gmail dopo Google Takeout

1. Crea l’account scegliendo **Gmail**. Per la prima importazione lascia disattivata la sincronizzazione automatica.
2. In **Importa**, scegli l’account sotto **Google Takeout** e conferma solo se l’esportazione contiene tutta la posta di quell’account. Per più volumi metti tutti i file in una cartella dedicata e importa la cartella in una sola attività. Per esportazioni parziali lascia **Nessuna associazione**.
3. Se conosci l’inizio dell’esportazione, indica quella data e ora nel fuso del browser. Evita la data del download. Altrimenti il programma stima il punto di ripresa dalla ricezione Google più recente nei messaggi con X-Gmail-Labels e torna indietro di 48 ore. Non usa la data dichiarata dal mittente. Senza una data attendibile, se non ci sono messaggi importati o riconosciuti come duplicati, oppure in caso di errori di importazione rilevati, il punto resta invariato.
4. Al termine verifica il log dell’attività. Avvia la sincronizzazione con la data proposta oppure scegli **Dall’ultima sincronizzazione** per i controlli automatici. Si ricontrolla un’ora in più per sicurezza. Un intervallo automatico esplicito ha la precedenza.

Il collegamento vale per questa importazione. Non dimostra la completezza dell’archivio e non assegna UID IMAP ipotetici. La verifica incrementale può saltare messaggi più vecchi mancanti o aggiunti in seguito con data arretrata. Scegli **Tutto** per ricontrollare l’intera casella, soprattutto prima di attivare la pulizia del server remoto.

Per impostazione predefinita le esportazioni SQLite includono solo lo storico delle attività concluse, con messaggi e log potenzialmente sensibili anche se escludi le credenziali. Le code attive restano sul server. Al rientro da Light, le parti in elaborazione tornano in attesa. Gli errori e le parti ignorate conservano il loro stato.

## Accesso da remoto

La configurazione iniziale ascolta solo su loopback. Imposta sempre `PUBLIC_URL` con l'URL pubblico esatto, compresi eventuale porta e sottopercorso, senza barra finale. Le scritture da altre origini sono rifiutate. Scegli una delle due modalità seguenti.

### Certificati gestiti dall'applicazione

Monta la catena PEM in `certs/fullchain.pem` e la chiave PEM in `certs/privkey.pem`. Proteggi la chiave con permessi restrittivi. Esempio per `.env`:

```ini
BIND_ADDR=0.0.0.0
WEB_PORT=8443
PUBLIC_URL=https://posta.example.org:8443
TLS_ENABLED=true
CERT_DIR=./certs
```

Dopo le modifiche usa `docker compose up -d --force-recreate server`. Riavvia il servizio dopo il rinnovo del certificato. Configura il firewall prima di esporlo.

### Nginx senza sottopercorso

Gli esempi presuppongono Nginx sullo stesso host del server Docker e un virtual host HTTPS già configurato. Scegli un solo esempio. Copia il primo blocco in .env e il secondo dentro il blocco server di Nginx. Adatta il dominio e la porta pubblica. Il limite di 10 MiB vale per ogni richiesta. Anche i file molto grandi vengono caricati in blocchi da 8 MiB.

Per aprire https://posta.example.org/ usa la radice del dominio.

```ini
BIND_ADDR=127.0.0.1
WEB_PORT=8080
TLS_ENABLED=false
PUBLIC_URL=https://posta.example.org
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

### Nginx con sottopercorso

Per aprire https://posta.example.org/mailarchiver/ usa questi valori. La barra finale in proxy_pass permette a Nginx di rimuovere /mailarchiver/ prima di inoltrare la richiesta. L'applicazione ricava il prefisso da PUBLIC_URL e lo aggiunge a link, cookie e reindirizzamenti. Non serve X-Forwarded-Prefix. Il primo blocco location conserva anche i parametri quando aggiunge la barra finale.

```ini
BIND_ADDR=127.0.0.1
WEB_PORT=8080
TLS_ENABLED=false
PUBLIC_URL=https://posta.example.org/mailarchiver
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

Sono disponibili /mailarchiver/desktop, /mailarchiver/mobile e /mailarchiver/admin. La pagina /mailarchiver/ sceglie la vista in base al dispositivo. Usa soltanto applicazioni fidate sullo stesso dominio. I sottopercorsi condividono l'origine del browser. Se cambi percorso accedi nuovamente.

Con Keycloak registra https://posta.example.org/mailarchiver/auth/callback. Se usi una tua app Entra con ritorno automatico, registra https://posta.example.org/mailarchiver/api/oauth/ms/callback e imposta MS_REDIRECT_URI allo stesso valore. Senza sottopercorso ometti /mailarchiver in entrambi gli indirizzi. Il profilo Thunderbird mantiene https://localhost per il ritorno manuale.

### Applicare e verificare

```sh
docker compose up -d --build --force-recreate server
sudo nginx -t && sudo systemctl reload nginx
```

Apri /health oppure /mailarchiver/health sul sito HTTPS e controlla che il JSON riporti ok e la versione. Se Nginx gira in un container sulla stessa rete Docker usa http://server:8080/ come destinazione e ricarica Nginx dopo la ricreazione del server. Se ricevi un errore di origine controlla schema, hostname e porta pubblica in PUBLIC_URL.

Usa un limite sulle richieste di login e monitora spazio, memoria e accessi. Gli utenti condividono l'host, il container e Tika. Questo modello è pensato per utenti conosciuti, senza quote disco individuali. L'amministratore del sistema host ha accesso ai dati. Il numero di processi e di connessioni cresce con gli utenti abilitati. Controlla `DB_POOL_SIZE` e `EXTRACT_WORKERS` prima di aumentare la popolazione.

## Keycloak facoltativo

L'esempio seguente usa la radice del dominio. Con un sottopercorso mantieni PUBLIC_URL e callback dell'esempio precedente. Configura nel realm un client OpenID Connect con autenticazione client attiva, Standard Flow, firma RS256 e PKCE S256. Inserisci l'URI di ritorno preciso `https://posta.example.org/auth/callback` tra quelli validi. L'issuer è l'URL del realm. Il certificato del provider deve essere attendibile anche dentro al container.

```ini
PUBLIC_URL=https://posta.example.org
OIDC_ISSUER=https://sso.example.org/realms/famiglia
OIDC_CLIENT_ID=mailarchiver
OIDC_CLIENT_SECRET=sostituisci-con-il-segreto-del-client
OIDC_AUTO_CREATE=false
```

Ricrea il servizio server. Il pulsante **Accedi con Keycloak** affianca il login locale. In Utenti associa il valore esatto di `sub` del token ID al profilo desiderato. Il collegamento è basato su issuer e soggetto. Non basta avere la stessa email. Puoi mantenere una password locale o scegliere **Solo accesso Keycloak**. Conserva un amministratore locale di emergenza.

Con `OIDC_AUTO_CREATE=true` ogni identità accettata dal client può creare al primo accesso un archivio senza privilegi amministrativi. Limita prima l'accesso al client in Keycloak. Uscire dall'applicazione chiude la sessione locale. Non revoca la sessione SSO del realm. Per revocare subito l'accesso locale disattiva il profilo nel pannello Utenti.

## Migrazione da Mail Archiver Light

1. Da Light esporta una copia SQLite coerente, scegliendo se includere le credenziali. Conserva l'originale. Evita la copia del solo file di un database aperto in modalità WAL.
2. Entra con l'utente di destinazione. In **Importa** scegli il file SQLite. In alternativa copialo in `storage/<id>/import/` e indica il percorso relativo nel riquadro Migrazione.
3. Per ripristinare anche i segreti in formato sb1 di Linux e macOS scegli il file binario originale `credentials.key` di 32 byte nella sezione Migrazione **prima** di avviare il caricamento. Usa HTTPS. La chiave viene cifrata per il passaggio al worker e rimossa alla presa in carico. Senza chiave, con backup senza segreti o senza conversione Windows, importa solo SQLite e reinserisci le password o ripeti OAuth.
4. Controlla Attività. Il worker verifica dimensioni e SHA-256 delle email, ricostruisce le parti e gli indici PostgreSQL e recupera i testi già estratti, i riferimenti alle cartelle, i flag, il cestino locale, gli account e le regole. I nuovi account sono disattivati. Puoi scegliere se ripristinare lo stato dei filtri. Rivedi le regole, le modalità di esportazione e gli intervalli prima di attivarli. I formati di azione specifici di Light potrebbero richiedere di ricreare la regola.
5. Il trasferimento lavora a lotti di 100. In caso di interruzione, i lotti già salvati restano disponibili. Ripeti l'importazione nello stesso archivio per deduplicare per hash. Usa preferibilmente un profilo vuoto. La cronologia delle attività concluse viene importata. Configura separatamente i percorsi e i file esterni.

I caricamenti sono divisi in blocchi da 8 MiB. Il limite predefinito per file è 150 GiB, configurabile con `UPLOAD_MAX_GB`. Dopo una pausa o una disconnessione seleziona di nuovo lo stesso file e premi Carica e importa. Evita modifiche al file tra i tentativi. I file caricati restano in import. Usa **Elimina file** nella cartella personale dopo aver controllato l’esito. La conferma rimuove definitivamente il file sorgente e conserva le email archiviate. I file in uso sono protetti anche durante la pausa. Servono spazio per i file, il database e gli indici. I TGZ con mbox, mbox.gz, EML, EMLX e MSG si leggono in sequenza. ZIP, PST e formati che richiedono un percorso possono usare spazio temporaneo aggiuntivo.

## Sincronizzazione e migrazione dalla 1.1.0

Il rilevamento prova i profili noti, Autoconfig HTTPS del dominio, Thunderbird ISPDB e DNS SRV/MX. Per i servizi pubblici può verificare IMAPS su 993 e STARTTLS su 143. Con un host esplicito controlla solo quello. Le richieste automatiche usano il dominio senza indirizzo completo o password. Per host locali compila i campi a mano e usa Prova.

Ogni account ammette una sincronizzazione alla volta. Il controllo incrementale riparte un’ora prima dell’inizio dell’ultima sincronizzazione riuscita. L’attività mantiene lo stesso identificativo durante i filtri. Le sincronizzazioni automatiche memorizzano le regole prima dell’attesa per l’indicizzazione. Con esecuzione manuale controlla l’anteprima. Un errore interrompe il lotto senza annullare le azioni già svolte.

Migrazione Light e backup portabile conservano intervalli, regole di pulizia, impostazioni dei filtri automatici e stato UID delle cartelle. I nuovi account restano disattivati. Per i filtri di Light vedi la sezione 1.10.0. Controlla in particolare le eliminazioni definitive e ricarica eventuali certificati esterni di Light. L’aggiornamento non modifica le impostazioni degli account già presenti.

## Aggiornamento alla 1.2.0

Dopo un backup aggiorna i sorgenti e avvia `docker compose up -d --build` con gli eventuali override abituali. Verifica la versione in alto a sinistra. Prima di riattivare automazioni distruttive verifica i filtri Regex con l’anteprima. RE2 usa al massimo 2048 byte per espressione, ignora normalmente le maiuscole e non supporta lookaround o riferimenti all’indietro. Una ricerca su tutti gli allegati può richiedere tempo.

Da **Esporta** scegli SQLite per Light. In un profilo portatile vuoto di Light, a programma chiuso, colloca il file in `dati/archivio.sqlite`. Conserva una copia separata dei dati esistenti. Gli account sono disattivati. Puoi scegliere di conservare lo stato dei filtri. Le credenziali sono escluse per impostazione predefinita. Senza credenziali reinserisci le password o ripeti OAuth. Gli allegati Base64 di almeno 2048 byte che si possono ricostruire esattamente vengono deduplicati per SHA-256.

**Credenziali per Light Linux e macOS**. Collegati via HTTPS. Seleziona Includi credenziali cifrate e genera una chiave nuova nel browser. Seleziona il file scaricato prima di avviare l’esportazione. Il server usa la chiave per cifrare le password e i token. La chiave non è nel file SQLite. Conservala separatamente. Nel nuovo profilo di Light installala in `dati/credentials.key` con permessi `0600`. Non sovrascrivere una chiave esistente. Messaggi e allegati rimangono leggibili. I certificati client sono esclusi. Per Light Windows esporta senza credenziali e autorizza nuovamente gli account. Per ripristinare Server usa il backup nativo.

Per trasferire anche le credenziali da Windows usa soltanto una tua copia offline di Light esportata con credenziali. Nel profilo Windows originale installa Python recente con Tk e SQLite 3.43 o successivo. Dalla radice del progetto esegui `py -m pip install pywin32 pynacl` e poi `py tools/windows_migration.py`. Seleziona il backup e due cartelle distinte per la copia cifrata e la chiave. In Importa, tramite HTTPS, seleziona prima `credentials.key` e poi carica `migration.sqlite`. Proteggi la chiave separatamente e rimuovi le copie temporanee dopo la verifica.

Su smartphone apri Ricerca avanzata per combinare campi, date ed eventuali esclusioni. Su entrambe le interfacce seleziona un PDF, un documento Office, RTF o OpenDocument per scaricare l’originale o sfogliare l’anteprima. Il servizio renderer, senza rete e senza volumi dell’archivio, genera un’immagine per pagina. Per allegati oltre il limite di anteprima, protetti o non convertibili scarica l’originale.

## Controlli IMAP e attività

Il rilevamento propone i metodi di autenticazione indicati da Autoconfig o dal server via TLS. Prima di salvare verifica host, metodo e utente. Dopo la configurazione il primo controllo automatico attende l’intervallo indicato. Gli account privi delle credenziali necessarie vengono ignorati. La tabella mostra la frequenza e le attività automatiche senza novità, errori o pulizia spariscono dalla cronologia. Il riepilogo della pulizia distingue spostamenti, eliminazioni definitive e messaggi saltati. Durante la lettura TAR compare il percorso del file in corso.

I vecchi filtri di Light contrassegnati come precedenti alla ricerca booleana conservano il trattamento delle parentesi e degli operatori. PostgreSQL può interpretare termini e punteggiatura diversamente da SQLite. Verifica le corrispondenze prima di attivare azioni distruttive.

## Posta e manutenzione

- Importa EML, EMLX, MSG, mbox, Takeout, PST/OST, ZIP e TAR anche ricorsivamente. L'importazione legge anche mbox senza estensione e file di posta nelle cartelle cur e new. Gli indici MSF non contengono i messaggi completi.
- In Account IMAP scegli TLS su 993 oppure STARTTLS su 143. Per Gmail usa la [password per le app](https://myaccount.google.com/apppasswords). Microsoft usa OAuth2, separato dal login Keycloak. I valori iniziali di MS_CLIENT_ID e MS_REDIRECT_URI riprendono il profilo Thunderbird di Light. Se il browser si ferma su https://localhost copia l'intero URL nella finestra di autorizzazione. Per uso aziendale configura un client Entra autorizzato con delega IMAP.AccessAsUser.All e il proprio redirect. MS_TENANT accetta organizations per aziende, consumers per account personali, common per entrambi o l'ID del tenant. L'organizzazione può limitare i client ammessi.
- Microsoft 365 esclude le radici calendario conosciute e le loro sottocartelle prima della sincronizzazione. Per una radice personalizzata indica `Agenda aziendale/*` in Cartelle escluse. `+Calendar` disabilita il rilevamento su quell'account.
- Per attivare i controlli abilita la pianificazione nell'account e imposta i minuti in **Automazione**. Zero disattiva. Il pianificatore controlla ogni 30 secondi e salta gli account con sincronizzazione in coda o in corso. L'intervallo predefinito riparte dall'ultima sincronizzazione con un'ora di sovrapposizione. Sono disponibili anche 1, 7 e 30 giorni e Tutto.
- La pulizia è disattivata finché il numero di giorni è zero. Agisce dopo una sincronizzazione riuscita, manuale, programmata o entrambe secondo la scelta, anche sulle email fuori dall'intervallo. Verifica cartella, UIDVALIDITY, UID, data di ricezione e hash remoto e locale. Per il cestino serve MOVE. L'eliminazione definitiva automatica richiede UIDPLUS e su Gmail verifica di nuovo identità e contenuto dopo lo spostamento nel cestino. **Una cancellazione definitiva può essere irreversibile.** Prova prima con una casella di test e tieni un backup separato.
- Con filtri attivi, le attività di importazione dei file e sincronizzazione con nuovi messaggi restano in attesa. In Attività scegli Applica filtri per vedere conteggi e azioni, poi conferma oppure concludi senza filtri. Vince il primo filtro corrispondente anche se privo di azioni. Attendi l'indicizzazione se richiesta. Per le sincronizzazioni pianificate puoi abilitare l'esecuzione automatica per account. Le azioni già eseguite, comprese le cancellazioni, non vengono annullate se un'azione successiva fallisce.
- Pausa e annullamento hanno effetto al prossimo controllo, anche dopo una lettura lunga. Riprendi nella stessa istanza. Una connessione IMAP può scadere durante la pausa. Velocità e tempo residuo sono stime quando il totale è noto.
- Il rilevamento propone profili e record DNS. Verifica l'host prima di collegarti. Sono disponibili anche SCRAM-SHA-256 e autenticazione EXTERNAL con certificato PKCS#12. Lascia ALLOW_INSECURE_IMAP=false per richiedere TLS.
- Per Thunderbird importa la radice con i file mbox e le directory .sbd o Maildir. Un indice .msf da solo non basta. I messaggi marcati come eliminati sono ignorati.
- Cerca con `fattura & (pagata | saldata)` o usa Regex RE2. La scheda Indirizzi indicizza in background e conta messaggi distinti per mittente, destinatario, indirizzo e dominio. Il CSV segue la selezione.
- Il server include Tika, Tesseract, Poppler, Ghostscript, LibreOffice e readpst. Usa OCR anche sulle immagini incorporate nei documenti OOXML e OpenDocument, con limiti OCR_MIN_IMAGE_BYTES e OCR_MAX_OFFICE_IMAGES. In Manutenzione clicca sui conteggi per consultare le pagine e riprovare un tipo MIME.

## Backup del servizio e prove

Conserva in modo riservato `.env`, la directory STORAGE e il volume PostgreSQL completo. Per una copia a freddo ferma Compose prima di acquisire i volumi. In alternativa usa un backup PostgreSQL che includa ruoli, registro e tutti i database archive_N. Non rigenerare SERVER_SECRET sul database esistente. Determina le chiavi dei profili e le password dei ruoli. Testa il ripristino in una rete isolata, senza connessioni ai server IMAP.

Su uno stack di prova usa `python3 tests/instance.py` con PUBLIC_URL, ADMIN_USER e ADMIN_PASSWORD nell'ambiente e requests installato. Lo script crea un profilo, verifica isolamento, upload, TGZ e revoca e lascia il profilo disabilitato. I test unitari richiedono pytest e le librerie in app/requirements.txt.

```sh
PYTHONPATH=app python3 -m pytest -q tests
```

## Esportazioni e ripristino

Per archivio, selezione, risultati o azioni dei filtri puoi creare mbox, mbox.gz, TGZ di EML e ZIP di EML o mbox per cartella. I messaggi in più cartelle possono comparire più volte nei formati per cartella. Questi formati perdono gli indici e i testi OCR.

Per migrare un utente usa il backup portabile completo. Se escludi le credenziali dovrai reinserirle. Per includerle scegli una password separata di almeno 12 caratteri, da fornire al ripristino. **Sono cifrate le credenziali. Il contenuto delle email resta leggibile.** Proteggi il file. Ripristina da Importa su un profilo vuoto e controlla account e filtri prima di riattivarli.

## Deposito IMAP facoltativo

Prepara i certificati PEM anche se Nginx gestisce HTTPS. Avvia con il comando seguente anche per gli aggiornamenti.

```sh
docker compose -f docker-compose.yml -f compose.deposit.yml up -d --build
```

In Importa attiva il deposito e copia subito la password dedicata. Usa il nome utente indicato e il nome host del certificato. Scegli TLS diretto su 1993 o STARTTLS su 1143. Personalizza DEPOSIT_TLS_PORT, DEPOSIT_STARTTLS_PORT e IMAP_MAX_APPEND_MB (100 di default). Le porte seguono BIND_ADDR. Le cartelle appaiono vuote per evitare la sincronizzazione dell'archivio sul client. Copia prima un messaggio e verificalo sul web. Per revocare la password disattiva il deposito nel profilo.

Nella sezione Deposito IMAP puoi attivare i filtri automatici per i nuovi messaggi. Normalmente restano in attesa di conferma. Attivandoli, anche le cancellazioni verranno eseguite senza anteprima per ogni nuovo messaggio. Disattivare l’opzione riporta in attesa quelli ancora in indicizzazione e non annulla le azioni già accodate.

## Preparare una nuova release

Esegui python3 tools/release.py patch (oppure minor o major). Aggiorna CHANGELOG.md, esegui python3 tools/manuals.py e verifica la nuova immagine. Aggiungi le modifiche all'indice Git. Esegui python3 tools/release.py senza argomenti per generare il pacchetto Compose dai sorgenti in indice e il checksum in dist/vX.Y.Z. Aggiungi la nuova directory al commit. Crea il tag vX.Y.Z e pubblica entrambi i file nella release Gitea. Le versioni precedenti restano in dist.

## Dalla 1.4.0

La pulizia confronta i messaggi in gruppi di massimo 25, mantenendo i controlli individuali prima delle operazioni remote. Se cambiano le regole tra accodamento ed esecuzione la pulizia viene saltata. Una sincronizzazione manuale accodata riprogramma il controllo automatico. Gli ZIP mostrano l’avanzamento della decompressione e accettano pausa e annullamento tra blocchi. Indirizzi aggiorna il conteggio ogni cinque secondi mentre è in corso l’indicizzazione.

Per ogni utente sono disponibili la cartella personale import e fino a otto cartelle aggiuntive, da import2 a import9. L’amministratore può creare le directory sotto storage/<id> oppure montarle in sola lettura tramite un override di Compose. Per esempio per l’utente 3 aggiungi ai volumi del servizio server la voce seguente. Il processo deve poter leggere i file come UID 20003. Ricrea il container dopo la modifica. Upload ed eliminazione restano limitati alla prima cartella.

    - /mnt/nas/posta:/srv/archives/3/import2:ro

### 1.5.1

Importazione Maildir anche da cur, new o singolo file. Verifica degli archivi MSF. Impostazioni OCR documentate. Una sincronizzazione Gmail manuale riuscita senza data finale avanza la ripresa Takeout anche con un intervallo personalizzato.

### 1.6.0

Estesi il recupero LibreOffice e la selezione Office. Riconoscimento da contenitori OLE e ZIP. OCR dei media anche nei modelli e nei documenti convertiti, secondo i filtri di conversione installati.

### 1.7.0

Migrazione Light con storico concluso, cartelle del deposito, date dei filtri e certificati. Per i vecchi archivi seleziona i file PKCS#12 originali con nomi univoci e la chiave delle credenziali prima del caricamento. Per i limiti di migrazione vedi la sezione 1.10.0.

Per riportare i certificati in Light 1.2.27 su Linux/macOS, esporta SQLite con credenziali su HTTPS. Dopo aver copiato database e chiave nella cartella dati definitiva, a programma chiuso, con Python 3 e PyNaCl esegui `python3 tools/light_certificates.py dati/archivio.sqlite dati/credentials.key`. Usa solo una tua copia di backup. Il comando estrae file PKCS#12 privati accanto al database e imposta i percorsi mantenendo gli account disattivati. Proteggi la cartella e controlla i server prima di riattivare gli account. Senza chiave o con un vecchio archivio che contiene solo percorsi, servono i file originali.

### 1.8.0

In Account IMAP scegli Riconcilia Gmail. Cerca in Tutti i messaggi tramite Message-ID e X-GM-MSGID. Collega gli UID solo con SHA-256 identico e copia locale verificata, senza cancellare o spostare la data di sincronizzazione. Nel riepilogo UID + indica i collegamenti verificati rispetto ai candidati. Differenze anche minime tra Takeout e Gmail lasciano il messaggio scollegato. La verifica Takeout controlla sequenza dei volumi numerati, errori di lettura e file ignorati prima di aggiornare la data. Senza un manifesto non può rilevare un ultimo volume assente. Conferma sempre la completezza.

### 1.9.0

Dopo un arresto ripartono importazioni da percorso e sincronizzazioni interrotte, escluse le operazioni distruttive. Gli mbox diretti ripartono dal blocco salvato. Per cartelle e archivi compressi si rilegge il prefisso verificato senza archiviare due volte. Conserva invariata la sorgente. In Esporta scegli Verifica integrità archivio per controllare EML e allegati SHA-256 e ottenere un CSV. Durante il controllo evita modifiche. Esportando SQLite con credenziali scegli una password portabile di almeno 12 caratteri per Light 1.4 e Server 1.9. La posta resta in chiaro. Usa solo copie fidate e proteggi il file. Su Server inserisci la password nella migrazione, su Light apri la copia offline come archivio e sblocca le credenziali da Esporta. Controlla gli account prima di riattivarli.

### 1.9.1

In Account IMAP, accanto a Gmail, scegli «Associa archivio Takeout esistente». Seleziona una cartella, incluse le sottocartelle, e avvia Anteprima. Vengono contati una sola volta i messaggi importati da file con X-Gmail-Labels, escluso il cestino locale. Controlla account e completezza: le intestazioni non provano a chi appartiene la posta. La data proposta è l’ultima ricezione Google meno 48 ore. Puoi correggerla in ora locale. Conferma entro un’ora per sostituire il punto di ripresa. I messaggi più vecchi saranno esclusi dalla sincronizzazione incrementale. Non vengono creati UID IMAP, scaricate email o eseguite cancellazioni. Per account diversi usa cartelle separate. Se hai una sincronizzazione attiva attendi che finisca. Corrette la pulizia delle attività e la gestione delle connessioni PostgreSQL.

### 1.9.2

La decodifica delle immagini per l’OCR avviene in un processo isolato. IMAGE_DECODE_TIMEOUT imposta il limite in secondi (30 di default). Se il decoder si blocca o rileva dati corrotti, la parte viene segnalata in errore e la coda prosegue. I worker di indicizzazione avanzano in modo indipendente. I log riportano gli identificativi della parte e del messaggio. Gli allegati originali restano invariati.

### 1.9.3

Sincronizzazione IMAP. Quando lasci il campo data, se manca l’ora, Da assume 00:00:00 e Fino a assume 23:59:59 nel fuso del browser. Gli orari espliciti vengono mantenuti. Gli estremi sono inclusivi al secondo. Un campo data e ora interamente vuoto lascia aperto quel lato dell’intervallo.

## Pubblicazione su Gitea e GitHub

Per i manutentori, il remote `origin` punta a Gitea via HTTPS e `github` al repository pubblico su GitHub. Servono Python 3.10+, `requests` e GitHub CLI autenticato. Per Gitea usa il prompt o la variabile d’ambiente `GITEA_TOKEN`. Non inserire credenziali negli URL.

Dopo aver creato i pacchetti e il tag sul commit corrente di `main`, controlla i file e pubblica con le note salvate fuori dal repository. Il primo comando verifica solo i file locali. Se un invio si interrompe, ripeti il secondo comando mantenendo gli stessi file e le stesse note. Le due piattaforme vengono aggiornate separatamente.

```sh
python3 tools/publish.py
python3 tools/publish.py --publish ../notes.md
python3 tools/publish.py --verify
```

### 1.10.0

**Sincronizzazione IMAP.** Se indichi solo la data iniziale e la sincronizzazione termina senza errori, la prossima sincronizzazione incrementale riparte dall’ora di avvio di quella appena conclusa. Se imposti anche una data finale o si verifica un errore, il punto di ripresa resta invariato.

**Migrazione da Light.** In Importa scegli il backup SQLite. Prima di procedere controlla le due opzioni.

- **Importa anche le attività in sospeso senza avviarle** è selezionata per impostazione predefinita. In Attività puoi esaminare le corrispondenze dei lotti recuperati e confermare i filtri. Per riavviare un’importazione da file seleziona di nuovo il percorso sul server. Per la sincronizzazione abilita prima l’account corrispondente. Il riavvio crea una nuova attività. Dalla 1.11.0 è possibile riprendere gli MBOX compatibili come descritto sotto. Puoi chiudere le altre attività sospese. Le cancellazioni e le esportazioni non ripartono automaticamente.
- **Ripristina lo stato attivo dei filtri di Light** richiede una conferma. Se lasci la casella vuota i filtri importati restano disattivati. Controlla le regole di cancellazione prima di riattivarle. I filtri già presenti con lo stesso nome non vengono sovrascritti. I nuovi account restano disattivati.

**Messaggi grandi.** Il limite predefinito per singolo EML ricostruito è di 4096 MiB. Se il tuo file `.env` contiene ancora `MAX_LIGHT_MESSAGE_MB=900`, cambia esplicitamente il valore per aumentarlo. Oltre 32 MiB la ricostruzione usa un file temporaneo. Prevedi spazio libero nella cartella di lavoro dell’utente e nel database. Restano i limiti di SQLite per i singoli valori e il limite separato `MAX_EXTRACT_BYTES` per l’indicizzazione.

**OCR.** `OCR_IMAGE_TIMEOUT=30` assegna a Tesseract 30 secondi per immagine o pagina, compresi i tentativi in lingue diverse. La decodifica usa `IMAGE_DECODE_TIMEOUT=30` e l’estrazione complessiva usa `EXTRACT_TIMEOUT=600`. Dopo l’aggiornamento esegui `docker compose up -d --build`.

### 1.10.1

Anteprime XLSB e PPS, limite configurabile, storico attività e statistiche dei filtri nei backup nativi.

Imposta `MAX_PREVIEW_MB=200` nel file .env per regolare il limite di anteprima. I backup TAR.GZ includono lo storico concluso e le statistiche. Riattiva le regole solo dopo aver verificato le cancellazioni automatiche.

### 1.11.0

Anteprima PDF nativa facoltativa, migrazione bidirezionale di attività e filtri, ripresa MBOX verificata e ripristino EML a blocchi.

**Allegati.** Per un PDF scegli Apri PDF nel browser per usare ricerca, selezione del testo e zoom del lettore integrato. In alternativa usa le anteprime per pagina. La visualizzazione nativa dipende dalle impostazioni del browser.

**Esportazione SQLite per Light 1.6.0.** In Esporta scegli se includere le attività in sospeso e se conservare i filtri attivi. Le due opzioni sono indipendenti dalle credenziali e inizialmente disattivate. Se riattivi le regole, verifica prima eventuali cancellazioni automatiche. I lotti in attesa di conferma mantengono le associazioni con le email. Le altre operazioni rimangono sospese. Le cancellazioni in corso non vengono ripetute.

**Ripresa da Light.** In Attività seleziona Riavvia e indica lo stesso file MBOX non compresso nella cartella di importazione. Con un punto di ripresa salvato, il server controlla dimensione, numero di messaggi e impronta della parte già elaborata prima di riprendere dal byte successivo. Se il controllo fallisce, verifica il file. Puoi avviare una nuova importazione con deduplicazione. Per le cartelle, i flussi compressi e i backup senza punto di ripresa si ricomincia dall’inizio. Le sincronizzazioni ripartono dai riferimenti IMAP disponibili.

**Backup nativo.** Il ripristino degli EML grandi usa blocchi da 1 MiB e un file temporaneo per messaggio oltre 8 MiB. Riserva spazio nella cartella di lavoro. Lo storico comprende le attività concluse, in errore e annullate. Le regole vengono ripristinate solo se la destinazione non contiene già filtri.

### Ripresa delle importazioni e trasferimento dei lotti

In Esporta puoi includere le attività in sospeso sia nel backup TAR.GZ sia nel file SQLite per Light. La scelta è disattivata per impostazione predefinita. Il ripristino non avvia le operazioni. In Attività controlla i messaggi del lotto e le azioni prima di confermare. Per una sincronizzazione verifica l’account. Per i file seleziona di nuovo la sorgente. I parametri portabili escludono percorsi assoluti, credenziali e richieste di cancellazione. Tratta comunque come riservati i log e il backup.

Con Light 1.6.1 o successivo, il trasferimento di un punto di ripresa MBOX permette di verificare i messaggi precedenti prima di continuare dal punto salvato. Serve lo stesso file originale. La copia temporanea di un archivio compresso resta locale.

In Importa la ripresa rapida è facoltativa per un singolo archivio compresso. La prima fase scrive i messaggi decompressi nella cartella di lavoro. Riserva spazio per tutti i messaggi e i metadati. Dopo un arresto improvviso durante la seconda fase, il programma può riprendere dal blocco salvato. Se la prima fase viene interrotta deve ripartire. Senza questa opzione il programma legge direttamente il flusso.

Le esportazioni MBOX, ZIP e TAR.GZ elaborano i messaggi a blocchi. TAR.GZ può usare spazio temporaneo per un messaggio alla volta. Anche gli allegati quoted-printable e uuencode vengono decodificati a blocchi durante il download.

### 1.11.1

Ripresa e trasferimento delle attività, backup nativi con lotti facoltativi, esportazione a blocchi e allegati MIME.

### 1.12.0

Verifica backup, pianificazione, soglie di sicurezza e avvisi.

## Protezione dati e pianificazione

In Esporta apri Protezione dati e pianificazione. Imposta gli intervalli in ore per backup e verifica SHA-256 di messaggi e allegati. Entrambi sono inizialmente disattivati (0). Al primo avvio della pianificazione il programma accoda una attività alla volta. Lascia il programma in esecuzione. Gli intervalli decorrono dall’ultimo avvio programmato.

Ogni backup SQLite viene riaperto per controllare la struttura e i riferimenti. Questo controllo non sostituisce la verifica periodica SHA-256. I backup automatici escludono le credenziali. Dopo la verifica di una nuova copia vengono rimosse solo le copie automatiche registrate in eccesso (3 da conservare per impostazione iniziale). Conserva una copia separata su un altro supporto.

Sotto la riserva di spazio (256 MiB iniziali) le operazioni controllate possono fermarsi con errore. L’indicizzazione attende che torni spazio disponibile. La riserva è una soglia di controllo, non una prenotazione. Per importare o esportare file grandi considera anche il volume temporaneo.

La soglia iniziale di 100 messaggi vale per ciascuna pulizia IMAP e per i lotti con filtri di eliminazione automatica. Il conteggio preventivo può includere messaggi che verrebbero poi esclusi. Se la soglia è superata controlla le attività prima di procedere manualmente. Le operazioni manuali restano sotto il tuo controllo.

Dopo un arresto durante i filtri controlla il lotto sospeso e le operazioni già effettuate sul server remoto prima di confermare altre azioni. Una importazione con errori CRC o troncamenti può aver già salvato alcuni messaggi. Correggi la sorgente e riprova. Gli avvisi nella pagina principale si aggiornano ogni minuto e mostrano fino a dieci attività. Non vengono inviati messaggi esterni.

Il backup nativo TAR.GZ viene riletto per verificare gzip, TAR, conteggi e hash EML. Il container PostgreSQL comunica solo lo spazio libero in KiB tramite un volume separato. Ogni utente ha impostazioni indipendenti.

### 1.12.1

Indici per indirizzi, test di carico e isolamento utenti.

L’ordinamento per numero di messaggi crescente usa un indice dedicato, con indirizzo in ordine alfabetico in caso di parità. Dopo l’aggiornamento la creazione dell’indice può richiedere spazio e tempo al primo avvio. Il file BENCHMARK.md nel repository descrive le prove con messaggi sintetici e le condizioni di misura. La ricerca esatta di indirizzi e domini nella scheda Tutti può ora usare gli indici esistenti di mittenti e destinatari.

Durante le importazioni i conteggi della rubrica vengono aggiornati per lotto. Per uno stesso messaggio un dominio comune a più destinatari viene contato una sola volta. Dopo eliminazioni o spostamenti nel cestino il ricalcolo avviene in background. Alla prima migrazione viene eseguito anche un riallineamento dei conteggi. Vedi [prove di carico](BENCHMARK.md).

### 1.13.0

Dashboard, duplicati, ricerca allegati e PWA mobile.

### Dashboard e ricerca allegati

Apri Dashboard per consultare gli ultimi 12 mesi con messaggi per data della mail, la dimensione degli EML originali, quella del database e i totali per account IMAP. Una mail in più cartelle conta una volta per account. La stima del risparmio considera i riferimenti ripetuti a contenuti condivisi ed esclude la compressione.

Cerca duplicati raggruppa i messaggi attivi con lo stesso Message-ID non vuoto e lo stesso mittente. Confronta apre il gruppo in Archivio. SHA-256 diversi indicano originali diversi. Verifica le mail e seleziona le singole copie prima di eliminarle localmente. La ricerca non cancella nulla. Le copie già unite in fase di importazione non compaiono separatamente.

In ricerca avanzata inserisci pdf o .pdf in Estensione, oppure un tipo MIME esatto come image/jpeg. La ricerca ignora maiuscole e minuscole. Due condizioni sulla stessa mail possono corrispondere ad allegati diversi.

Per installare sul telefono apri /mobile in HTTPS sotto il percorso pubblico configurato ed entra nel tuo account. Usa Installa Mail Archiver se disponibile oppure il menu di installazione del browser. In Safari scegli Condividi e Aggiungi alla schermata Home. Serve una connessione. Il service worker non salva email o allegati.

### 1.14.0

Allegati, conversazioni, cartelle dinamiche, ripristino IMAP, backup remoto, quote, TOTP e aggiornamenti.

## 1.14.0 – Spazio, conversazioni e ripristino

In Dashboard apri Allegati più grandi. Apri l’email per controllarla oppure scegli Elimina email e conferma la modalità. Viene rimosso l’intero messaggio. Lo spazio dei contenuti condivisi è recuperabile solo dopo l’ultima copia e quello del database può essere riutilizzato internamente.

In Ricerca avanzata imposta limiti inclusivi in KiB (1 KiB = 1024 byte). Ogni criterio sugli allegati verifica se almeno un allegato lo soddisfa. Criteri diversi possono riferirsi ad allegati diversi.

Dal lettore scegli Conversazione. La ricerca segue Message-ID, References e In-Reply-To anche per risposte indirette. Con Salva ricerca sopra l’albero crei una cartella dinamica. Ogni apertura ripete la ricerca. La × elimina solo la ricerca.

Per il ripristino configura l’account di destinazione in Account IMAP e crea prima la cartella sul server remoto. Da Azioni sui selezionati o su tutti i risultati scegli Ripristina su IMAP, indica l’ID account e il nome della cartella e controlla la destinazione. APPEND copia i messaggi con i flag letto e speciale. La data di ricezione sul server può cambiare. Se interrompi, le copie già caricate rimangono. Ripetere può creare duplicati.

La Dashboard può controllare GitHub una volta al giorno mentre resta aperta l’applicazione. L’opzione è disattivata all’inizio. Per installare gli aggiornamenti firmati consulta il README.

Per gli utenti locali apri il profilo, inserisci la password attuale, scegli Attiva TOTP e inserisci la chiave nell’app di autenticazione (SHA1, sei cifre, 30 secondi). Conferma un codice entro cinque minuti e attendi il codice successivo prima di accedere. Le altre sessioni vengono revocate. Un altro amministratore può azzerare TOTP. Mantieni un secondo amministratore locale per il recupero. Keycloak gestisce autonomamente il secondo fattore.

Modifica l’utente in Admin per impostare la quota in MiB (0 = illimitata). Il limite applicativo conteggia PostgreSQL e i file dell’utente, blocca upload e deposito e controlla periodicamente attività e indicizzazione. Le scritture in corso possono superare temporaneamente il limite. Dopo le eliminazioni può essere necessario compattare il database.

Il backup remoto copia i backup nativi completi, anche programmati, separandoli per ID utente. Le copie remote hanno conservazione indipendente. Pianifica prima i backup in Esporta. Per NAS monta la condivisione sull’host. Per SFTP o S3 configura in rclone un remoto dedicato chiamato vault, limita l’accesso al bucket o alla directory e verifica la chiave host SFTP. Mantieni rclone.conf riservato fuori da Git. Imposta BACKUP_DEST=vault:mailarchiver oppure /nas/mailarchiver e NAS_DIR per NAS. Il file di configurazione può essere vuoto per il NAS. Avvia il servizio opzionale con il comando seguente e controlla i log. Al primo avvio copia anche i backup esistenti.



    docker compose -f docker-compose.yml -f compose.remote.yml up -d remote-backup



GPG · D4FE FC84 A0C6 428B 9466 CBE3 C4AC BDC0 E367 5DF2

Esegui python3 tools/update.py per controllare le release. Pianifica lo stesso comando con --apply tramite cron o Utilità di pianificazione per installare automaticamente. Servono Python 3.12+, GnuPG e accesso a GitHub. Gli aggiornamenti verificano la firma del manifesto con la chiave prevista. Prima esegui un backup. Usa solo su installazioni Compose standard con .env. La procedura ricostruisce e riavvia lo stack e conserva la precedente app e il file Compose. Riapplica le personalizzazioni separatamente.

### 1.14.1

Ripristino IMAP fedele, esportazione SQLite a blocchi, cartelle dinamiche e ricerca sullo stesso allegato.

### Ricerca sullo stesso allegato

In ricerca avanzata attiva Condizioni sullo stesso allegato per combinare estensione, tipo MIME, dimensione e nome o testo indicizzato. I criteri sugli allegati formano un gruppo nella posizione del primo criterio di questo tipo. AND, OR e NOT interni al gruppo si applicano a ciascun allegato. Almeno un allegato deve soddisfare il gruppo. Cercando PDF e dimensione minima 10240 KiB, una mail con un piccolo PDF e un JPEG grande viene esclusa. Lascia disattivata l’opzione per mantenere le corrispondenze indipendenti. Filtri e cartelle dinamiche conservano la scelta.

Il ripristino IMAP invia i byte originali, comprese le terminazioni di riga, dopo aver verificato SHA-256. Il provider remoto può comunque modificare la copia salvata. Per messaggi oltre 32 MiB l’esportazione SQLite usa un file temporaneo compresso e scrive nel database a blocchi. Riserva spazio temporaneo per il messaggio compresso più grande. Restano i limiti di SQLite sulla singola riga. Le cartelle dinamiche vengono trasferite da e verso Light. I conflitti di nome ricevono un suffisso numerico. I riferimenti a conversazioni e duplicati provenienti da Light vengono riallineati tramite l’impronta dell’email originale.

### 1.15.0

Ripristino IMAP, cartelle dinamiche, conversazioni, duplicati e allegati.

### Ripristino e organizzazione della posta

Sul desktop, Conversazioni raggruppa tutta la ricerca prima di suddividerla in pagine, usando Message-ID, References e In-Reply-To. Espandi una riga per selezionare singole email. Le azioni su tutti i risultati riguardano ogni email corrispondente. Su ricerche molto grandi il raggruppamento richiede memoria aggiuntiva.

Salva la ricerca come Gruppo/Nome per creare una sottocartella dinamica. Apri Conteggio e modifica per vedere il conteggio aggiornato, riordinare o rinominare. Per cambiare i criteri apri la cartella, modifica la ricerca e scegli Usa ricerca corrente.

Ripristina su IMAP accetta una destinazione unica o un prefisso seguito da /* per ricreare la struttura visibile in archivio. Usa /* da solo per partire dalla radice. Una mail in più cartelle può essere copiata in ciascuna. In assenza della data di ricezione viene usata la data del messaggio e infine quella del server. Si saltano solo copie di pari dimensione IMAP e identiche byte per byte. I provider che riscrivono i messaggi possono generare duplicati. Riprendi IMAP in Attività continua il piano salvato dopo annullamento o errore. Pulire l’attività elimina il punto di ripresa.

In Panoramica, Scegli automaticamente propone le copie da eliminare in un gruppo di duplicati secondo dimensione, numero di allegati o data. Controlla prima di confermare perché le copie possono differire. Rimuovi allegato modifica definitivamente l’EML locale conservando testo e dati condivisi. Le firme possono perdere validità. Esporta prima gli originali. Sono escluse le parti in elaborazione e quelle che costituiscono l’intero messaggio. Lo spazio è riutilizzabile internamente fino alla compattazione.

### 1.16.0

Conversazioni su disco, ripristino IMAP e gestione massiva.

### Spazio, IMAP e aggiornamenti

Conversazioni usa un indice temporaneo privato su disco per collegare i messaggi. Solo i gruppi della pagina richiesta vengono restituiti con gli ID dei membri. Ogni pagina richiede spazio temporaneo e una scansione delle intestazioni corrispondenti. Trascina una ricerca salvata sopra un gruppo o una ricerca per annidarla. Trascinala su Salva ricerca per tornare alla radice. I conteggi si aggiornano all’apertura e ogni cinque minuti con la pagina visibile.

Nel ripristino IMAP con /* puoi usare l’albero locale o le cartelle di origine IMAP, anche se nascoste. Le nuove sincronizzazioni ricordano percorsi ed etichette. Per le vecchie email la cartella registrata può non conservare il separatore originale o le etichette. Senza dati IMAP si usa il percorso in archivio. Il confronto facoltativo per Message-ID ignora differenze di fine riga e nelle intestazioni Received, Return-Path, Delivered-To e X-Original-To. Può quindi saltare messaggi distinti solo per questi dati. Scegli il confronto esatto per copie fedeli. Questi confronti non autorizzano cancellazioni remote.

Nella Dashboard scegli Tutti i gruppi per classificare i duplicati per dimensione, numero di allegati o data. Controlla gli ID proposti e deseleziona le eccezioni prima della cancellazione locale. Le copie possono differire. Il lettore permette di rimuovere un allegato. I menu di selezione e risultati mostrano in anteprima tutti gli allegati idonei dei messaggi corrispondenti, anche quelli estranei al termine cercato. Deseleziona i file da conservare. Ogni email viene salvata separatamente. Tieni aperta la pagina. Annullamenti ed errori non annullano le modifiche già applicate. L’EML cambia definitivamente e le firme possono perdere validità. Fai prima un backup. Gli hash delle email originali ora sopravvivono alle migrazioni in entrambe le direzioni per riconoscerle quando vengono reimportate.

La Dashboard offre file e checksum della release GitHub. Richiedi aggiornamento firmato registra solo la versione scelta. Se desideri installarla configura il programma di aggiornamento esterno sul computer. Prima di installare verifica versione più recente, firma e checksum. Se cambia la versione disponibile occorre confermare di nuovo. Fai prima un backup.

Solo amministratori. Esegui sul computer che ospita Docker indicando la cartella STORAGE effettiva, ad esempio python3 tools/update.py --requested ./storage/update.request

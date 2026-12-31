# Mail Archiver Server

[English](README.en.md) · [Manuale RTF](Manuale.it.rtf) · [Novità](CHANGELOG.md)

Archivio di posta multiutente per piccoli gruppi e famiglie. Ogni utente ha un archivio PostgreSQL, un ruolo database, un processo Linux con UID dedicato e cartelle private. Un gateway Python espone una sola porta con interfaccia desktop, mobile (PWA) e amministrazione. L’archivio continua a sincronizzarsi anche quando il browser è chiuso. Le novità di ogni versione sono in CHANGELOG.md.

Mail Archiver Server è il fratello multiutente di [Mail Archiver Light](https://github.com/renzodambrosi/mailarchiver-light): gli archivi si trasferiscono nei due sensi tramite SQLite.

Il codice originale è distribuito con licenza [AGPL-3.0-only](LICENSE). I componenti di terze parti mantengono le rispettive licenze.

## Funzioni principali

- Importa EML, EMLX, MSG, mbox, Google Takeout, PST/OST, ZIP, TAR e cartelle Thunderbird, anche ricorsivamente, con caricamento a blocchi dal browser fino a 150 GiB per file.
- Sincronizza account IMAP (Gmail, Microsoft 365 con OAuth2, qualsiasi server) con pianificazione, filtri automatici e pulizia verificata del server.
- Conserva ogni email identica all’originale con verifica SHA-256 e allegati deduplicati.
- Ricerca booleana e RE2 anche dentro gli allegati, con OCR di immagini e PDF scansionati (Tika, Tesseract, Poppler, Ghostscript, LibreOffice e readpst inclusi).
- Conversazioni, cartelle dinamiche, rubrica di mittenti e destinatari, dashboard, duplicati e rimozione di allegati.
- Deposito IMAP per copiare la posta dal client, ripristino su IMAP, esportazioni, backup nativi e remoti verificati.
- Login locale con TOTP o Keycloak (OIDC), quote per utente, interfaccia in italiano e inglese.

Il menu permette di scegliere tema e lingua oppure di seguire il browser. Anche messaggi diagnostici e storico delle attività seguono la lingua scelta. Le diciture dei log Docker e le risposte del deposito IMAP sono in inglese; i messaggi di strumenti esterni e provider mantengono la lingua originale.

## Installazione e avvio

Servono Docker Engine, Docker Compose v2 e OpenSSL sul computer che prepara la configurazione. Esegui da un clone o da un pacchetto di release scompattato.

```sh
git clone https://github.com/renzodambrosi/mailarchiver-server.git
cd mailarchiver-server
./setup.sh
docker compose up -d --build
docker compose logs -f server
```

Apri http://localhost:8080 con utente `admin` e la password mostrata da setup. Il primo avvio può richiedere qualche secondo dopo il login. Clicca sul nome per cambiare password. Le credenziali iniziali in `.env` vengono lette solo alla creazione del registro e lo script non sovrascrive un file esistente. La configurazione iniziale ascolta solo su loopback.

**Riavvio dei container** — `RESTART_POLICY` nel `.env` vale per tutti i container: `unless-stopped` (predefinito), `always`, `on-failure` oppure `no`. Dopo la modifica esegui `docker compose up -d`.

- `/` sceglie la vista in base al dispositivo. `/desktop` offre tutte le operazioni, `/mobile` ricerca, cartelle, lettura e allegati, `/admin` la gestione degli utenti.
- Le sessioni locali durano fino a 12 ore. I cookie sono HttpOnly e diventano Secure con PUBLIC_URL HTTPS. Il cambio password revoca le sessioni dell’utente.
- In `storage/<id>/` ogni utente ha `import`, `export`, `work` e `data`. Per copiare file dal sistema host usa l’ID indicato in Utenti e assegna i file all’UID e GID 20000 + ID (20001 per il primo admin su Docker Linux senza rimappatura). Non rendere pubbliche queste directory.
- Per arrestare usa `docker compose down`. Il parametro `-v` cancellerebbe i database.

## Accesso da remoto

Imposta sempre `PUBLIC_URL` con l’URL pubblico esatto, compresi eventuale porta e sottopercorso, senza barra finale. Le scritture da altre origini sono rifiutate. Scegli una delle modalità seguenti.

### Certificati gestiti dall’applicazione

Monta la catena PEM in `certs/fullchain.pem` e la chiave PEM in `certs/privkey.pem`, con permessi restrittivi sulla chiave. Esempio per `.env`:

```ini
BIND_ADDR=0.0.0.0
WEB_PORT=8443
PUBLIC_URL=https://posta.example.org:8443
TLS_ENABLED=true
CERT_DIR=./certs
```

Dopo le modifiche usa `docker compose up -d --force-recreate server`. Riavvia il servizio dopo il rinnovo del certificato e configura il firewall prima di esporlo.

### Nginx alla radice del dominio

Gli esempi presuppongono Nginx sullo stesso host di Docker e un virtual host HTTPS già configurato. Scegli un solo esempio: copia il primo blocco in `.env` e il secondo dentro il blocco server di Nginx, adattando dominio e porta pubblica. Il limite di 10 MiB vale per ogni richiesta; i file grandi vengono caricati in blocchi da 8 MiB.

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

Per aprire https://posta.example.org/mailarchiver/ usa questi valori. La barra finale in proxy_pass fa rimuovere a Nginx /mailarchiver/ prima di inoltrare la richiesta. L’applicazione ricava il prefisso da PUBLIC_URL e lo aggiunge a link, cookie e reindirizzamenti, quindi non serve X-Forwarded-Prefix. Il primo blocco location conserva anche i parametri quando aggiunge la barra finale.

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

Sono disponibili /mailarchiver/desktop, /mailarchiver/mobile e /mailarchiver/admin; /mailarchiver/ sceglie la vista in base al dispositivo. I sottopercorsi condividono l’origine del browser: usa soltanto applicazioni fidate sullo stesso dominio. Se cambi percorso accedi nuovamente.

Con Keycloak registra https://posta.example.org/mailarchiver/auth/callback. Se usi una tua app Entra con ritorno automatico registra https://posta.example.org/mailarchiver/api/oauth/ms/callback e imposta MS_REDIRECT_URI allo stesso valore. Alla radice del dominio ometti /mailarchiver in entrambi. Il profilo Thunderbird mantiene https://localhost per il ritorno manuale.

### Applicare e verificare

```sh
docker compose up -d --build --force-recreate server
sudo nginx -t && sudo systemctl reload nginx
```

Apri /health oppure /mailarchiver/health sul sito HTTPS e controlla che il JSON riporti ok e la versione. Se Nginx gira in un container sulla stessa rete Docker usa http://server:8080/ come destinazione e ricarica Nginx dopo la ricreazione del server. Se ricevi un errore di origine controlla schema, hostname e porta pubblica in PUBLIC_URL.

### Sicurezza e capacità

Il modello è pensato per utenti conosciuti: condividono host, container e Tika, e l’amministratore del sistema host ha accesso ai dati. Limita i tentativi di login sul proxy, configura il firewall e monitora spazio, memoria e accessi. Il numero di processi e connessioni cresce con gli utenti abilitati: controlla `DB_POOL_SIZE` e `EXTRACT_WORKERS` prima di aumentare la popolazione e imposta le quote per utente (vedi sotto).

## Utenti e accesso

### Amministrazione

`/admin` permette di creare utenti, cambiare password e ruolo, collegare identità Keycloak, impostare quote e disattivare utenti. Disattivando un utente chiudi le sessioni e arresti il suo processo entro pochi secondi; i dati restano sul server.

**Quote** — Modifica l’utente in Admin per impostare la quota in MiB (0 = illimitata). Il limite conteggia PostgreSQL e i file dell’utente, blocca upload e deposito e controlla periodicamente attività e indicizzazione. Le scritture in corso possono superare temporaneamente il limite. Dopo le eliminazioni può servire compattare il database prima che lo spazio fisico cali.

**TOTP** — Gli utenti locali aprono il profilo, inseriscono la password attuale, scelgono Attiva TOTP e inseriscono la chiave nell’app di autenticazione (SHA1, sei cifre, 30 secondi). Conferma un codice entro cinque minuti e attendi il codice successivo prima di accedere. Le altre sessioni vengono revocate. Un altro amministratore può azzerare TOTP: mantieni un secondo amministratore locale per il recupero.

### Keycloak facoltativo

L’esempio usa la radice del dominio; con un sottopercorso usa PUBLIC_URL e callback della sezione precedente. Configura nel realm un client OpenID Connect con autenticazione client attiva, Standard Flow, firma RS256 e PKCE S256, e inserisci l’URI di ritorno esatto `https://posta.example.org/auth/callback`. L’issuer è l’URL del realm. Il certificato del provider deve essere attendibile anche dentro al container.

```ini
PUBLIC_URL=https://posta.example.org
OIDC_ISSUER=https://sso.example.org/realms/famiglia
OIDC_CLIENT_ID=mailarchiver
OIDC_CLIENT_SECRET=sostituisci-con-il-segreto-del-client
OIDC_AUTO_CREATE=false
```

Ricrea il servizio server. Il pulsante **Accedi con Keycloak** affianca il login locale. In Utenti associa il valore esatto di `sub` del token ID al profilo: il collegamento si basa su issuer e soggetto, non basta la stessa email. Puoi mantenere una password locale o scegliere **Solo accesso Keycloak**. Conserva un amministratore locale di emergenza. Keycloak gestisce autonomamente il secondo fattore.

Con `OIDC_AUTO_CREATE=true` ogni identità accettata dal client crea al primo accesso un archivio senza privilegi amministrativi: limita prima l’accesso al client in Keycloak. Uscire dall’applicazione chiude la sessione locale ma non quella SSO del realm. Per revocare subito l’accesso disattiva il profilo in Utenti.

## Account di posta e sincronizzazione IMAP

### Rilevamento e connessione

In Account IMAP il rilevamento prova i profili noti, Autoconfig HTTPS del dominio, Thunderbird ISPDB e DNS SRV/MX, e propone i metodi di autenticazione indicati da Autoconfig o dal server via TLS. Per i servizi pubblici può verificare IMAPS su 993 e STARTTLS su 143; con un host esplicito controlla solo quello. Le richieste automatiche usano il dominio, senza indirizzo completo o password. Per host locali compila i campi a mano. Verifica host, metodo e utente prima di salvare e usa Prova.

Scegli TLS su 993 oppure STARTTLS su 143 e lascia `ALLOW_INSECURE_IMAP=false` per richiedere TLS. Sono disponibili anche SCRAM-SHA-256 e autenticazione EXTERNAL con certificato client PKCS#12.

### Microsoft 365 e Outlook.com

Microsoft usa OAuth2, separato dal login Keycloak. I valori iniziali di MS_CLIENT_ID e MS_REDIRECT_URI riprendono il profilo Thunderbird di Light: se il browser si ferma su https://localhost, copia l’intero URL nella finestra di autorizzazione. Per uso aziendale configura un client Entra autorizzato con delega IMAP.AccessAsUser.All e il proprio redirect. MS_TENANT accetta organizations per aziende, consumers per account personali, common per entrambi o l’ID del tenant. L’organizzazione può limitare i client ammessi.

Le radici calendario conosciute di Microsoft 365 e le loro sottocartelle sono escluse prima della sincronizzazione. Per una radice personalizzata indica `Agenda aziendale/*` in Cartelle escluse; `+Calendar` disabilita il rilevamento su quell’account. I messaggi sostitutivi di Exchange «Retrieval using the IMAP4 protocol failed» non vengono archiviati.

### Gmail e Google Takeout

Per Gmail usa una [password per le app](https://myaccount.google.com/apppasswords).

**Takeout o sincronizzazione diretta?**

- **Vuoi che il programma tolga le email vecchie da Gmail:** parti dalla sincronizzazione diretta. La pulizia elimina un’email solo dopo averla scaricata da Gmail e confrontata con la copia in archivio, quindi il Takeout non evita di scaricarla.
- **Vuoi solo una copia della posta, o consultarla prima possibile:** usa il Takeout. Riempie l’archivio senza i limiti di traffico IMAP di Gmail, ma Google altera alcune email, per esempio certe lettere accentate; la sincronizzazione diretta conserva invece l’originale esatto.
- **L’account sta per essere chiuso o l’accesso IMAP non è disponibile:** usa il Takeout.
- **Hai già importato un Takeout e vuoi attivare la pulizia:** non cancellare né reimportare nulla. Avvia una volta **Sincronizza** con **Tutto**: collega a Gmail le email già in archivio, senza creare doppioni, e scarica quelle mancanti. Poi bastano le sincronizzazioni normali, senza altri Takeout.

La prima sincronizzazione completa di una casella grande può durare più giorni. Se si interrompe, rilancia **Tutto**: le email già collegate non si riscaricano.

Per riprendere la sincronizzazione dopo Google Takeout:

1. Crea l’account scegliendo **Gmail** e lascia disattivata la sincronizzazione automatica per la prima importazione.
2. In **Importa** scegli l’account sotto **Google Takeout** e conferma solo se l’esportazione contiene tutta la posta di quell’account. Per più volumi metti tutti i file in una cartella dedicata e importala in una sola attività. Per esportazioni parziali lascia **Nessuna associazione**.
3. Se conosci l’inizio dell’esportazione indica data e ora nel fuso del browser, non la data del download. Altrimenti il programma stima il punto di ripresa dalla ricezione Google più recente nei messaggi con X-Gmail-Labels e torna indietro di 48 ore, ignorando la data dichiarata dal mittente. Senza una data attendibile, senza messaggi importati o riconosciuti come duplicati, oppure con errori di importazione, il punto resta invariato.
4. Al termine controlla il log dell’attività e sincronizza dalla data proposta oppure scegli **Dall’ultima sincronizzazione** per i controlli automatici. Si ricontrolla un’ora in più per sicurezza; un intervallo automatico esplicito ha la precedenza.

La verifica Takeout controlla sequenza dei volumi numerati, errori di lettura e file ignorati prima di aggiornare la data, ma senza un manifesto non può rilevare un ultimo volume assente: conferma sempre la completezza. Il collegamento non assegna UID IMAP ipotetici e la verifica incrementale può saltare messaggi più vecchi mancanti o aggiunti con data arretrata. Scegli **Tutto** per ricontrollare l’intera casella, soprattutto prima di attivare la pulizia del server. Una sincronizzazione Gmail manuale riuscita senza data finale fa avanzare la ripresa anche con un intervallo personalizzato.

**Takeout già importato** — In Account IMAP, accanto a Gmail, scegli **Associa archivio Takeout esistente**, seleziona una cartella (incluse le sottocartelle) e avvia Anteprima. I messaggi importati da file con X-Gmail-Labels sono contati una volta, escluso il cestino locale. Le intestazioni non provano a chi appartiene la posta: controlla account e completezza. La data proposta è l’ultima ricezione Google meno 48 ore, modificabile in ora locale; conferma entro un’ora. Non vengono creati UID IMAP, scaricate email o eseguite cancellazioni. Usa cartelle separate per account diversi e attendi la fine di una sincronizzazione attiva.

**Riconcilia Gmail** — Cerca in Tutti i messaggi tramite Message-ID e X-GM-MSGID e collega gli UID solo con SHA-256 identico e copia locale verificata, senza cancellare o spostare la data di sincronizzazione. UID + indica i collegamenti verificati rispetto ai candidati. Differenze anche minime tra Takeout e Gmail lasciano il messaggio scollegato.

### Pianificazione

Abilita la pianificazione nell’account e imposta i minuti in **Automazione** (zero disattiva). Il pianificatore controlla ogni 30 secondi e salta gli account con sincronizzazione in coda o in corso; il primo controllo attende l’intervallo indicato e gli account senza le credenziali necessarie vengono ignorati. Ogni account ammette una sincronizzazione alla volta. L’intervallo predefinito riparte un’ora prima dell’inizio dell’ultima sincronizzazione riuscita; sono disponibili anche 1, 7 e 30 giorni e Tutto. Una sincronizzazione manuale accodata riprogramma il controllo automatico. Se indichi solo la data iniziale e la sincronizzazione riesce, la successiva riparte dall’ora di avvio di quella conclusa; una data finale o un errore lasciano invariato il punto di ripresa.

Quando lasci un campo data senza ora, Da assume 00:00:00 e Fino a 23:59:59 nel fuso del browser; gli estremi sono inclusivi al secondo e un campo vuoto lascia aperto quel lato. Le attività automatiche senza novità, errori o pulizia spariscono dalla cronologia; per le altre vedi la pulizia automatica dell’elenco in Filtri e attività.

### Pulizia del server IMAP

La pulizia è disattivata finché il numero di giorni è zero. Agisce dopo una sincronizzazione riuscita, manuale, programmata o entrambe secondo la scelta, anche sulle email fuori dall’intervallo, usando la data di ricezione sul server. Confronta i candidati in gruppi di massimo 25 e verifica per ciascuno cartella, UIDVALIDITY, UID, data di ricezione e hash remoto e locale. Se le regole cambiano tra accodamento ed esecuzione la pulizia viene saltata. Per il cestino serve MOVE. L’eliminazione definitiva richiede UIDPLUS e su Gmail verifica di nuovo identità e contenuto dopo lo spostamento nel cestino. Il riepilogo distingue spostamenti, eliminazioni definitive e messaggi saltati. **Una cancellazione definitiva può essere irreversibile.** Prova prima con una casella di test e tieni un backup separato.

La sincronizzazione confronta ogni email che scarica con la copia in archivio e ricorda quelle identiche. La pulizia le toglie a gruppi, al massimo 100 per volta, senza scaricarle di nuovo: ricontrolla regole, data sul server e integrità della copia locale, poi verifica che il server le abbia davvero tolte e riprova se sono rimaste. Le altre vengono prima scaricate e confrontate, poi tolte anch’esse a gruppi. Solo su Gmail quelle da eliminare definitivamente sono gestite una alla volta.

La pulizia agisce solo sulle email che una sincronizzazione ha collegato al server. Quelle importate soltanto da Google Takeout non lo sono, anche se si trovano in archivio: il registro ne indica il numero e l’account mostra un avviso. Per collegarle premi **Sincronizza** accanto all’account e scegli **Tutto**. Le email vengono scaricate una volta, senza creare doppioni; se interrompi, quelle già collegate non si riscaricano.

Se la copia in archivio arriva da Google Takeout e differisce da quella sul server solo per fine riga, intestazioni X-GM-THRID e X-Gmail-Labels e marcatura mbox, oppure perché Takeout ha sostituito con � i caratteri non UTF-8 (per esempio le lettere accentate di vecchie email), prima della cancellazione viene sostituita con l’originale esatto del server; testi estratti, OCR e cartelle restano.

Sul server possono esserci più email con lo stesso Message-ID ma contenuto diverso, per esempio copiate da un altro programma di posta. La sincronizzazione ne conserva una sola. Prima di togliere una versione che manca nell’archivio, la pulizia la salva come email separata nelle stesse cartelle e la verifica; il registro ne indica il numero. I filtri automatici non vengono applicati a queste copie. Se non può salvarla, per esempio perché l’hai eliminata dall’archivio, l’email resta sul server.

Per sicurezza la pulizia si ferma se le email da togliere superano **Massimo email da cancellare per volta** (100 iniziali), in Account IMAP sotto l’elenco degli account. Il registro dell’attività indica quante sono: per procedere alza il valore e poi riportalo basso. Il limite vale per tutti gli account e per i filtri automatici che cancellano. Il conteggio preventivo può includere messaggi poi esclusi.

Se il server rifiuta un comando o chiude la connessione durante una sincronizzazione o una pulizia, l’attività aspetta e riprende da sola dal punto in cui era: dopo 5 secondi, poi 1, 5, 15 e 30 minuti, infine ogni ora per circa un giorno. Si può annullare anche durante l’attesa. Per prevenire le interruzioni la connessione viene rinnovata ogni 30 minuti: cambia il valore con `IMAP_RECONNECT_MINUTES` in `.env` (0 per non rinnovarla) ed esegui `docker compose up -d`.

## Importazione

- Importa EML, EMLX, MSG, mbox, Takeout, PST/OST, ZIP e TAR anche ricorsivamente. Sono letti anche mbox senza estensione e file di posta nelle cartelle Maildir `cur` e `new`, o un singolo file.
- Per Thunderbird importa la radice con i file mbox e le directory .sbd o Maildir. Un indice .msf da solo non contiene i messaggi; i messaggi marcati come eliminati sono ignorati.
- I TGZ con mbox, mbox.gz, EML, EMLX e MSG si leggono in sequenza e mostrano il percorso del file in corso. ZIP, PST e formati che richiedono un percorso possono usare spazio temporaneo aggiuntivo; gli ZIP mostrano l’avanzamento della decompressione.
- Pausa e annullamento hanno effetto al prossimo controllo, anche dopo una lettura lunga. Riprendi nella stessa istanza; una connessione IMAP può scadere durante la pausa. Velocità e tempo residuo sono stime quando il totale è noto.
- Dopo un arresto ripartono importazioni da percorso e sincronizzazioni interrotte, escluse le operazioni distruttive. Gli mbox diretti ripartono dal blocco salvato; per cartelle e archivi compressi si rilegge il prefisso verificato senza archiviare due volte. Conserva invariata la sorgente.
- **Ripresa rapida** (facoltativa, per un singolo archivio compresso): la prima fase scrive i messaggi decompressi nella cartella di lavoro, quindi riserva spazio per tutti i messaggi e i metadati. Dopo un arresto durante la seconda fase si riprende dal blocco salvato; se la prima fase si interrompe deve ripartire.

**Caricamenti** — I caricamenti sono divisi in blocchi da 8 MiB. Il limite predefinito per file è 150 GiB (`UPLOAD_MAX_GB`). Dopo una pausa o una disconnessione seleziona di nuovo lo stesso file, senza modificarlo, e premi Carica e importa. I file caricati restano in `import`: usa **Elimina file** nella cartella personale dopo aver controllato l’esito; la conferma rimuove definitivamente il file sorgente e conserva le email archiviate. I file in uso sono protetti anche durante la pausa. Servono spazio per i file, il database e gli indici.

**Cartelle aggiuntive** — Per ogni utente sono disponibili `import` e fino a otto cartelle `import2`…`import9`. L’amministratore può crearle sotto `storage/<id>` oppure montarle in sola lettura con un override di Compose; il processo deve poter leggere i file come UID 20000 + ID. Per esempio, per l’utente 3 aggiungi ai volumi del servizio server la riga seguente e ricrea il container. Upload ed eliminazione restano limitati alla prima cartella.

```yaml
- /mnt/nas/posta:/srv/archives/3/import2:ro
```

**Indicizzazione e OCR** — Il server include Tika, Tesseract, Poppler, Ghostscript, LibreOffice e readpst, con riconoscimento da contenitori OLE e ZIP. L’OCR legge anche le immagini incorporate in OOXML, OpenDocument, modelli e documenti convertiti, con i limiti `OCR_MIN_IMAGE_BYTES` e `OCR_MAX_OFFICE_IMAGES`. `OCR_IMAGE_TIMEOUT=30` assegna a Tesseract 30 secondi per immagine o pagina, comprese le lingue diverse. La decodifica delle immagini avviene in un processo isolato con `IMAGE_DECODE_TIMEOUT=30`: se si blocca o trova dati corrotti, la parte è segnalata in errore e la coda prosegue. L’estrazione complessiva usa `EXTRACT_TIMEOUT=600` e `MAX_EXTRACT_BYTES`. I worker di indicizzazione avanzano in modo indipendente e i log riportano gli identificativi di parte e messaggio. In Manutenzione clicca sui conteggi per consultare errori, parti senza testo e OCR per tipo MIME, riprovare un tipo o reindicizzare i file Office.

**Anteprime** — Seleziona un PDF, un documento Office, RTF o OpenDocument per scaricare l’originale o sfogliare l’anteprima. Il servizio renderer, senza rete e senza volumi dell’archivio, genera un’immagine per pagina; `MAX_PREVIEW_MB=200` regola il limite. Per un PDF puoi anche scegliere **Apri PDF nel browser** per usare ricerca, selezione e zoom del lettore integrato. Per allegati oltre il limite, protetti o non convertibili scarica l’originale. Anche gli allegati quoted-printable e uuencode sono decodificati a blocchi durante il download.

## Deposito IMAP facoltativo

Prepara i certificati PEM anche se Nginx gestisce HTTPS. Avvia con questo comando, anche per gli aggiornamenti:

```sh
docker compose -f docker-compose.yml -f compose.deposit.yml up -d --build
```

In Importa attiva il deposito e copia subito la password dedicata. Usa il nome utente indicato e il nome host del certificato, con TLS diretto su 1993 o STARTTLS su 1143. Puoi personalizzare `DEPOSIT_TLS_PORT`, `DEPOSIT_STARTTLS_PORT` e `IMAP_MAX_APPEND_MB` (100 di default); le porte seguono BIND_ADDR. Le cartelle appaiono vuote per evitare la sincronizzazione dell’archivio sul client. Copia prima un messaggio e verificalo sul web. Per revocare la password disattiva il deposito nel profilo.

Nella sezione Deposito IMAP puoi attivare i filtri automatici per i nuovi messaggi, che normalmente restano in attesa di conferma. Attivandoli anche le cancellazioni vengono eseguite senza anteprima. Disattivare l’opzione riporta in attesa i messaggi ancora in indicizzazione e non annulla le azioni già accodate.

## Ricerca e organizzazione

- Cerca con `fattura & (pagata | saldata)` oppure attiva Regex RE2: al massimo 2048 byte per espressione, maiuscole ignorate salvo `(?-i)`, niente lookaround o riferimenti all’indietro. Una ricerca su tutti gli allegati può richiedere tempo. PostgreSQL può interpretare termini e punteggiatura diversamente da SQLite: i vecchi filtri di Light precedenti alla ricerca booleana conservano il trattamento originale, ma verifica le corrispondenze prima di attivare azioni distruttive.
- In Ricerca avanzata, anche su smartphone, combina campi, date ed esclusioni. **Estensione** accetta `pdf` o `.pdf`, **Tipo MIME** un tipo esatto come `image/jpeg`. I limiti di dimensione sono inclusivi, in KiB. Di norma ogni criterio sugli allegati è soddisfatto da almeno un allegato, anche diverso per ogni criterio; con **Condizioni sullo stesso allegato** estensione, tipo MIME, dimensione e nome o testo indicizzato formano un gruppo valutato su ciascun allegato. Cercando PDF e minimo 10240 KiB una mail con un piccolo PDF e un JPEG grande viene esclusa.
- Dal lettore scegli **Conversazione**: la ricerca segue Message-ID, References e In-Reply-To. Sul desktop **Conversazioni** raggruppa tutta la ricerca prima della paginazione con un indice temporaneo privato su disco; ogni pagina richiede spazio temporaneo e una scansione delle intestazioni. Espandi una riga per selezionare singole email.
- **Salva ricerca** sopra l’albero crea una cartella dinamica che ripete la ricerca a ogni apertura (la × elimina solo la ricerca). Usa `Gruppo/Nome` per le sottocartelle oppure trascina una ricerca su un gruppo o un’altra ricerca per annidarla, e su Salva ricerca per riportarla alla radice. **Conteggio e modifica** mostra i conteggi aggiornati e permette di riordinare o rinominare; **Usa ricerca corrente** aggiorna i criteri.
- La scheda **Indirizzi** indicizza in background e conta messaggi distinti per mittente, destinatario, indirizzo e dominio; un dominio comune a più destinatari conta una volta per messaggio. Durante le importazioni i conteggi si aggiornano per lotto e ogni cinque secondi a schermo; dopo eliminazioni il ricalcolo avviene in background. Il CSV segue la selezione. Le prove di carico sono in [BENCHMARK.md](BENCHMARK.md).

## Filtri e attività

Con filtri attivi, le importazioni di file e le sincronizzazioni con nuovi messaggi restano in attesa. In Attività scegli **Applica filtri** per vedere conteggi e azioni, poi conferma oppure concludi senza filtri. Vince il primo filtro corrispondente, anche se privo di azioni. Attendi l’indicizzazione se richiesta. Le sincronizzazioni automatiche memorizzano le regole prima dell’attesa per l’indicizzazione; con esecuzione manuale controlla l’anteprima. Per le sincronizzazioni pianificate puoi abilitare l’esecuzione automatica per account, cancellazioni comprese. L’attività mantiene lo stesso identificativo durante i filtri. Un errore interrompe il lotto senza annullare le azioni già svolte.

Dopo un arresto durante i filtri controlla il lotto sospeso e le operazioni già effettuate sul server remoto prima di confermare altre azioni. Gli avvisi nella pagina principale si aggiornano ogni minuto e mostrano fino a dieci attività; non vengono inviati messaggi esterni.

**Pulizia dell’elenco** — **Pulisci completate** e **Pulisci quelle in errore** tolgono le voci dall’elenco senza toccare email, esportazioni e indicizzazione; le attività in corso o in coda restano. Con **Pulizia automatica delle completate** scegli dopo quanti giorni (1, 7, 30 o 90) le attività completate o annullate escono da sole dall’elenco, utile con sincronizzazioni automatiche frequenti. Il controllo avviene ogni dieci minuti e l’impostazione è per utente. Le attività in errore restano finché non le pulisci.

## Dashboard, duplicati e spazio

**Dashboard** mostra gli ultimi 12 mesi con messaggi per data della mail, dimensione degli EML originali e del database e totali per account IMAP (una mail in più cartelle conta una volta per account). La stima del risparmio considera i riferimenti ripetuti a contenuti condivisi ed esclude la compressione.

**Duplicati** — Cerca duplicati raggruppa i messaggi attivi con lo stesso Message-ID non vuoto e lo stesso mittente; SHA-256 diversi indicano originali diversi e le copie unite in importazione non compaiono separatamente. **Tutti i gruppi** classifica i duplicati per dimensione, numero di allegati o data e **Scegli automaticamente** propone le copie da eliminare: controlla gli ID e deseleziona le eccezioni prima della cancellazione locale. Non viene cancellato nulla senza conferma.

**Allegati più grandi** — Apri l’email oppure scegli **Elimina email**, che rimuove l’intero messaggio. **Rimuovi allegato**, dal lettore o dai menu di selezione e risultati, modifica definitivamente l’EML locale conservando testo e dati condivisi. L’anteprima mostra tutti gli allegati idonei dei messaggi corrispondenti, anche estranei al termine cercato: deseleziona i file da conservare. Ogni email è salvata separatamente, quindi tieni aperta la pagina; annullamenti ed errori non disfano le modifiche già applicate. Le firme possono perdere validità. Fai prima un backup. Lo spazio dei contenuti condivisi si libera dopo l’ultima copia e quello del database può richiedere la compattazione.

## Esportazione, backup e ripristino

### Esportazioni

Per archivio, selezione, risultati o azioni dei filtri puoi creare mbox, mbox.gz, TGZ di EML e ZIP di EML o mbox per cartella. I messaggi in più cartelle possono comparire più volte nei formati per cartella. Questi formati perdono indici e testi OCR. Le esportazioni MBOX, ZIP e TAR.GZ elaborano i messaggi a blocchi; TAR.GZ può usare spazio temporaneo per un messaggio alla volta.

### Backup portabile e backup nativo

Per migrare un utente usa il backup portabile completo. Se escludi le credenziali dovrai reinserirle; per includerle scegli una password separata di almeno 12 caratteri da fornire al ripristino. **Sono cifrate le credenziali, il contenuto delle email resta leggibile.** Proteggi il file. Ripristina da Importa su un profilo vuoto e controlla account e filtri prima di riattivarli.

Il backup nativo TAR.GZ viene riletto per verificare gzip, TAR, conteggi e hash EML. Include lo storico delle attività concluse, in errore e annullate e le statistiche dei filtri; le regole sono ripristinate solo se la destinazione non contiene già filtri. Facoltativamente include le attività in sospeso: il ripristino non le avvia, controlla in Attività messaggi e azioni prima di confermare. I parametri portabili escludono percorsi assoluti, credenziali e richieste di cancellazione; tratta comunque log e backup come riservati. Il ripristino degli EML grandi usa blocchi da 1 MiB e un file temporaneo per messaggio oltre 8 MiB.

In Esporta scegli **Verifica integrità archivio** per controllare EML e allegati con SHA-256 e ottenere un CSV.

### Protezione dati e pianificazione

In **Esporta → Protezione dati e pianificazione**, con impostazioni indipendenti per ogni utente:

- **Backup e verifica SHA-256** di messaggi e allegati: intervalli in ore, inizialmente disattivati (0). Il programma accoda una attività alla volta; gli intervalli decorrono dall’ultimo avvio programmato. Ogni backup viene riaperto per controllarne struttura e riferimenti, senza sostituire la verifica SHA-256. I backup automatici escludono le credenziali. Dopo la verifica di una nuova copia vengono rimosse solo le copie automatiche registrate in eccesso (3 da conservare inizialmente).
- **Riserva di spazio** (256 MiB iniziali): sotto questa soglia le operazioni controllate possono fermarsi e l’indicizzazione attende. Il container PostgreSQL comunica solo lo spazio libero in KiB tramite un volume separato.

Un’importazione con errori CRC o troncamenti può aver già salvato alcuni messaggi: correggi la sorgente e riprova.

### Backup remoto

Il servizio facoltativo copia i backup nativi completi, anche programmati, separandoli per ID utente, con conservazione indipendente. Pianifica prima i backup in Esporta. Per un NAS monta la condivisione sull’host e imposta `BACKUP_DEST=/nas/mailarchiver` e `NAS_DIR`; il file di configurazione di rclone può essere vuoto. Per SFTP o S3 configura in rclone un remoto dedicato chiamato `vault`, limita l’accesso al bucket o alla directory, verifica la chiave host SFTP e imposta `BACKUP_DEST=vault:mailarchiver`. Mantieni `rclone.conf` riservato fuori da Git. Avvia il servizio e controlla i log; al primo avvio copia anche i backup esistenti.

```sh
docker compose -f docker-compose.yml -f compose.remote.yml up -d remote-backup
```

### Ripristino su IMAP

Configura l’account di destinazione in Account IMAP e crea prima la cartella sul server. Da Azioni sui selezionati o su tutti i risultati scegli **Ripristina su IMAP**, indica l’ID account e la cartella e controlla la destinazione. Il ripristino invia i byte originali, comprese le terminazioni di riga, dopo la verifica SHA-256, con i flag letto e speciale. Una destinazione seguita da `/*` ricrea la struttura (da sola parte dalla radice), usando l’albero locale o le cartelle IMAP di origine, anche nascoste; per le email più vecchie senza dati IMAP si usa il percorso in archivio. Una mail in più cartelle può essere copiata in ciascuna. La data di ricezione è quella originale, altrimenti la data del messaggio e infine quella del server.

Si saltano le copie di pari dimensione IMAP e identiche byte per byte. Il confronto tollerante facoltativo usa il Message-ID e ignora fine riga e le intestazioni Received, Return-Path, Delivered-To e X-Original-To; per copie fedeli scegli il confronto esatto. Questi confronti non autorizzano mai cancellazioni remote. I provider che riscrivono i messaggi possono generare duplicati. **Riprendi IMAP** in Attività continua il piano salvato; pulire l’attività elimina il punto di ripresa.

### Backup del servizio

Conserva in modo riservato `.env` (compreso SERVER_SECRET), la directory STORAGE e il volume PostgreSQL completo. Per una copia a freddo ferma Compose prima di acquisire i volumi. In alternativa usa un backup PostgreSQL che includa ruoli, registro e tutti i database archive_N. Non rigenerare SERVER_SECRET su un database esistente: determina le chiavi dei profili e le password dei ruoli. Prova il ripristino in una rete isolata, senza connessioni ai server IMAP.

## Migrazione da e verso Light

### Da Light a Server

1. Da Light esporta una copia SQLite coerente, scegliendo se includere le credenziali. Conserva l’originale ed evita di copiare il solo file di un database aperto in modalità WAL.
2. Entra con l’utente di destinazione, preferibilmente vuoto. In **Importa** scegli il file SQLite oppure copialo in `storage/<id>/import/` e indica il percorso relativo nel riquadro Migrazione.
3. Per i segreti in formato sb1 di Linux e macOS scegli il file binario originale `credentials.key` di 32 byte **prima** di avviare il caricamento, via HTTPS. La chiave viene cifrata per il passaggio al worker e rimossa alla presa in carico. Per i certificati client dei vecchi archivi seleziona anche i file PKCS#12 originali con nomi univoci. Senza chiave, con backup senza segreti o senza conversione Windows, reinserisci le password o ripeti OAuth. Per le credenziali con password portabile inserisci la password nella migrazione.
4. Controlla le due opzioni: **Importa anche le attività in sospeso senza avviarle** (predefinita) e **Ripristina lo stato attivo dei filtri di Light** (richiede conferma; altrimenti i filtri restano disattivati e quelli già presenti con lo stesso nome non vengono sovrascritti).
5. Controlla Attività. Il worker lavora a lotti di 100, verifica dimensioni e SHA-256 delle email, ricostruisce parti e indici PostgreSQL e recupera testi estratti, cartelle, flag, cestino locale, account, regole, cartelle dinamiche, cartelle del deposito, date dei filtri, intervalli, regole di pulizia, stato UID delle cartelle e storico delle attività concluse. Le parti in elaborazione tornano in attesa, errori e parti ignorate conservano il loro stato. In caso di interruzione i lotti salvati restano: ripeti l’importazione nello stesso archivio per deduplicare per hash.

I nuovi account restano disattivati. Rivedi regole, eliminazioni definitive, modalità di esportazione e intervalli prima di attivarli; alcuni formati di azione di Light potrebbero richiedere di ricreare la regola. Configura separatamente percorsi e file esterni. I conflitti di nome delle cartelle dinamiche ricevono un suffisso numerico e i riferimenti a conversazioni e duplicati sono riallineati tramite l’impronta dell’email originale, che sopravvive alle migrazioni nei due sensi.

Le attività in sospeso ricevute da Light si esaminano in Attività: puoi confermare i filtri dei lotti recuperati, riavviare un’importazione selezionando di nuovo il percorso sul server o una sincronizzazione dopo aver abilitato l’account, oppure chiuderle. Cancellazioni ed esportazioni non ripartono mai automaticamente. Per riprendere un MBOX scegli Riavvia e indica lo stesso file non compresso nella cartella di importazione: con un punto di ripresa salvato il server controlla dimensione, numero di messaggi e impronta della parte già elaborata prima di continuare dal byte successivo. Cartelle, flussi compressi e backup senza punto di ripresa ricominciano dall’inizio.

**Messaggi grandi** — Il limite per singolo EML ricostruito è 4096 MiB (`MAX_LIGHT_MESSAGE_MB`; se il tuo `.env` contiene ancora 900, aumentalo esplicitamente). Oltre 32 MiB la ricostruzione usa un file temporaneo: prevedi spazio nella cartella di lavoro e nel database. Restano i limiti di SQLite per i singoli valori.

### Da Server a Light

Da **Esporta** scegli SQLite per Light. Puoi includere le attività in sospeso e conservare i filtri attivi: le due opzioni sono indipendenti dalle credenziali e inizialmente disattivate. Per impostazione predefinita viene incluso solo lo storico delle attività concluse, che può contenere messaggi e log sensibili. Le code attive restano sul server. Oltre 32 MiB per messaggio l’esportazione usa un file temporaneo compresso e scrive a blocchi. Gli allegati Base64 di almeno 2048 byte ricostruibili esattamente vengono deduplicati per SHA-256.

In un profilo portatile vuoto di Light, a programma chiuso, colloca il file in `dati/archivio.sqlite` e conserva una copia separata dei dati esistenti. Gli account sono disattivati.

**Credenziali per Light su Linux e macOS** — Collegati via HTTPS, seleziona Includi credenziali cifrate, genera una chiave nuova nel browser e seleziona il file scaricato prima di avviare l’esportazione. La chiave non è nel file SQLite: conservala separatamente e installala nel nuovo profilo di Light in `dati/credentials.key` con permessi `0600`, senza sovrascrivere una chiave esistente. Per riportare anche i certificati client, a Light chiuso e con Python 3 e PyNaCl, esegui sul tuo backup:

```sh
python3 tools/light_certificates.py dati/archivio.sqlite dati/credentials.key
```

Il comando estrae file PKCS#12 privati accanto al database e imposta i percorsi lasciando gli account disattivati. Proteggi la cartella. Per Light su Windows esporta senza credenziali e autorizza di nuovo gli account.

**Credenziali da Light su Windows a Server** — Usa solo una tua copia offline di Light esportata con credenziali. Nel profilo Windows originale installa Python recente con Tk e SQLite 3.43 o successivo e, dalla radice del progetto, esegui:

```sh
py -m pip install pywin32 pynacl
py tools/windows_migration.py
```

Seleziona il backup e due cartelle distinte per la copia cifrata e la chiave. In Importa, via HTTPS, seleziona prima `credentials.key` e poi carica `migration.sqlite`. Proteggi la chiave e rimuovi le copie temporanee dopo la verifica.

## Versione mobile

`/mobile` offre ricerca (anche avanzata), cartelle, cartelle dinamiche, lettura e allegati. Aprendo un’email, il pulsante **Indietro** o il tasto indietro del telefono riportano all’elenco.

Per installarla come app apri /mobile in HTTPS sotto il percorso pubblico configurato ed entra nel tuo account. Usa **Installa Mail Archiver** se disponibile oppure il menu di installazione del browser; in Safari scegli Condividi e Aggiungi alla schermata Home. Serve una connessione: il service worker non salva email o allegati.

## Aggiornamenti

Fai prima un backup. Per un clone esegui `git pull --ff-only` e `docker compose up -d --build` con gli eventuali override abituali, mantenendo lo stesso nome di progetto Compose e gli stessi percorsi. Verifica la versione in alto a sinistra e, prima di riattivare automazioni distruttive, controlla i filtri con l’anteprima.

Gli aggiornamenti firmati usano la chiave GPG `D4FE FC84 A0C6 428B 9466 CBE3 C4AC BDC0 E367 5DF2`. Servono Python 3.12+, GnuPG e accesso a GitHub. Usa lo strumento solo su installazioni Compose standard con `.env`: ricostruisce e riavvia lo stack, conserva la precedente app e il file Compose; riapplica separatamente le personalizzazioni.

```sh
python3 tools/update.py
python3 tools/update.py --requested ./storage/update.request
```

Il primo comando controlla se c’è una nuova release; pianificalo con `--apply` tramite cron per installare automaticamente. La Dashboard può controllare GitHub una volta al giorno mentre è aperta (opzione inizialmente disattivata) e offre file e checksum della release. **Richiedi aggiornamento firmato** registra solo la versione scelta: un amministratore la installa con il secondo comando sul computer che ospita Docker, indicando la cartella STORAGE effettiva. Prima di installare vengono verificati versione più recente, firma e checksum; se cambia la versione disponibile occorre confermare di nuovo.

## Prove

I test unitari richiedono pytest e le librerie in `app/requirements.txt`:

```sh
PYTHONPATH=app python3 -m pytest -q tests
```

Su uno stack di prova usa `python3 tests/instance.py` con PUBLIC_URL, ADMIN_USER e ADMIN_PASSWORD nell’ambiente e requests installato: lo script crea un profilo, verifica isolamento, upload, TGZ e revoca e lascia il profilo disabilitato. `tests/clean_jobs.py` e gli altri controlli di integrazione vanno eseguiti solo su un database vuoto e usa e getta.

## Release e pubblicazione

Esegui `python3 tools/release.py patch` (oppure minor o major). Aggiorna CHANGELOG.md, esegui `python3 tools/manuals.py` per rigenerare i manuali RTF da questo README e verifica la nuova immagine. Aggiungi le modifiche all’indice Git ed esegui `python3 tools/release.py` senza argomenti per generare il pacchetto Compose dai sorgenti in indice e il checksum in `dist/vX.Y.Z`. Aggiungi la nuova directory al commit, crea il tag vX.Y.Z e pubblica. Le versioni precedenti restano in dist.

Per i manutentori il remote `origin` punta a Gitea via HTTPS e `github` al repository pubblico. Servono Python 3.10+, `requests` e GitHub CLI autenticato. Per Gitea usa il prompt o la variabile `GITEA_TOKEN`, mai credenziali negli URL. Dopo aver creato i pacchetti e il tag sul commit corrente di `main`, controlla i file e pubblica con le note salvate fuori dal repository. Il primo comando verifica solo i file locali; se un invio si interrompe ripeti il secondo con gli stessi file e note. Le due piattaforme sono aggiornate separatamente.

```sh
python3 tools/publish.py
python3 tools/publish.py --publish ../notes.md
python3 tools/publish.py --verify
```

# Server · Prove di carico / Load tests

## Metodo / Method

Linux x86_64, 12 CPU logiche, 15 GiB RAM. Light e Server in parallelo per la prima parte della prova. Messaggi sintetici con ID e mittente univoci, 100 domini, corpo breve, un destinatario comune, 10% con oggetto invoice. Nessun allegato o OCR. Le dimensioni sono cumulative. Il cronometro parte dopo la richiesta di acquisizione del file caricato e termina alla prima osservazione del completamento (polling 10 s). Sono esclusi upload e creazione dei file. I tempi comprendono la contesa per le risorse.

Linux x86_64, 12 logical CPUs, 15 GiB RAM. Light and Server ran concurrently during the first part. Each message has a unique ID and sender, one of 100 domains, a common recipient and short text. One in ten subjects is invoice. No attachments or OCR. Counts are cumulative. Times include contention and polling (10 s), from the upload import response until completion is detected. Upload and data generation are excluded.

## 1.12.0 · API

Tre richieste per prova, prima pagina con conteggio per le ricerche. / Three requests per test, first page including result count for search.

|Messaggi / messages|Lotto / batch s|invoice ms|report & (invoice &#124; missing) ms|invo[i]ce regex ms|Mittenti / senders ms|d33.test ms|
|---:|---:|---:|---:|---:|---:|---:|
|100000|241.06|127.24|193.46|2898.0|57.92|66.55|
|500000|1087.05|594.38|889.0|15673.31|108.17|109.3|
|1000000|2406.68|925.28|1521.75|29021.42|153.16|148.74|

Filtro di assegnazione su 100.000 email in 16,4 s, conteggio verificato. Esportazione MBOX di 1.000.000 messaggi in 277.4 s. Picco osservato durante l’ultimo lotto di importazione 187.3 MiB. Durante l’export il picco è stato di 183.8 MiB sommando RSS dei processi Python del gateway e del profilo ogni 3 secondi. Sono esclusi PostgreSQL, Tika, il client e il campionatore. Le pagine condivise possono essere contate più volte. Non confrontare direttamente con la memoria di Light. L’ultima importazione include circa 222 s dopo la lettura del messaggio finale. In quella fase sono stati osservati il ricalcolo degli indirizzi e l’aggiornamento dello stato dei filtri.

The folder filter assigned exactly 100,000 messages in 16.4 s. Export of one million messages to MBOX took 277.4 s. Peak for the final import batch 187.3 MiB. Peak sampled sum of Python gateway and profile RSS during export was 183.8 MiB (3 s sampling). Excludes PostgreSQL, Tika, client and sampler. Shared pages may be counted multiple times. Not directly comparable with Light memory. The final batch includes about 222 s after the last message was read. Both directory rebuilding and filter state updates were observed in that phase.

## 1.12.1 · Verifica separata / Separate check

I nuovi conteggi incrementali sono stati provati su 100.000 email durante il benchmark precedente. Importazione 427,51 s, filtro su 10.000 email in 2,24 s, export 41,29 s. I carichi simultanei differiscono. Questi tempi non misurano il guadagno netto della modifica. Verifiche aggiuntive con indirizzi ripetuti in più ruoli, domini comuni, duplicati, cestino e cancellazione definitiva.

The incremental implementation was tested on 100,000 messages while the previous run was active. Import 427.51 s, filter assigning 10,000 messages 2.24 s, export 41.29 s. The concurrent workload differs, so these timings do not establish the speedup of the change. Additional tests cover repeated addresses across roles, shared domains, duplicates, purge and deletion.

## 1.12.1 · Indici / Indexes

500.000 indirizzi con uguale frequenza, primi 101 in ordine crescente, EXPLAIN ANALYZE. L’indice addr_rank_asc evita l’ordinamento. Da 155,785 a 0,078 ms. In Tutti, indicando entrambi i ruoli, la ricerca di un indirizzo esatto è passata da scansione sequenziale a Index Only Scan (da 6,12 a 0,24 ms su un archivio di 100.000 messaggi). Sono misure SQL, non tempi di risposta del browser.

500,000 equal-frequency addresses, first 101 in ascending order, EXPLAIN ANALYZE. The addr_rank_asc index avoids sorting. From 155.785 to 0.078 ms. Specifying both roles for exact address lookup in All allowed an index-only scan instead of a sequential scan (6.12 to 0.24 ms on a 100,000-message archive). SQL timings only.

## Isolamento e guasti / Isolation and failures

Tre utenti simultanei hanno importato ciascuno 1.000 messaggi, con lo stesso nome file e gli stessi Message-ID nei tre archivi. Tutte le 60 ricerche hanno trovato il conteggio previsto (1.000 messaggi propri o zero altrui). Mediane per utente tra 97 e 101 ms. Questa prova riguarda l’isolamento della ricerca per profilo.

Three users simultaneously imported 1,000 messages each with the same file name and message IDs across profiles. All 60 searches returned the expected counts (1,000 own messages or zero foreign messages). Per-user medians ranged from 97 to 101 ms. This checks search isolation for this workload.

Prova su uno stack separato. Arresto SIGKILL del container applicativo con PostgreSQL ancora attivo dopo 869 messaggi segnalati. Dopo il riavvio, 5.000 messaggi senza duplicati. Endpoint IMAP chiuso rilevato. Esportazione MBOX su tmpfs da 512 KiB, riserva disattivata solo per il test: errore ENOSPC, successiva verifica dei 5.000 hash senza errori.

On a separate stack, SIGKILL stopped the application container with PostgreSQL still running after 869 reported messages. The restarted import completed with 5,000 messages and no duplicates. A closed IMAP endpoint was detected. With the reserve disabled for this test only, MBOX export to a 512 KiB tmpfs failed with ENOSPC. All 5,000 hashes then passed verification. This does not simulate loss of hardware write caches or a PostgreSQL outage.

## Riproduzione / Reproduction

Solo su uno stack locale di prova, con PUBLIC_URL, ADMIN_USER e ADMIN_PASSWORD già nell’ambiente. Gli account sintetici vengono disabilitati al termine. I dati restano nei volumi di prova. Partire da uno stack nuovo per ciascuna campagna.

Use only a disposable local stack with PUBLIC_URL, ADMIN_USER and ADMIN_PASSWORD in the environment. Synthetic accounts are disabled at the end. Data remains in the test volumes. Use a fresh stack for each run.

```sh
export ALLOW_BENCHMARK=yes
python3 tests/bench_load.py 100000 500000 1000000
python3 tests/users_load.py
docker compose exec -T db psql -U postgres -d registry < tests/bench_index.sql
```

MBOX · 1.000.000 email / 1,000,000 messages · Light 1.7.1 + Server 1.12.0 · 195,788,890 bytes · SHA-256 `5f1be50a0a6d2395407be7b8683c9225a969ddb042158d00b613388b1ac1b609`.

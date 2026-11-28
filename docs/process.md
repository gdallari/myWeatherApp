# Processo: dalla issue alla produzione

Come una modifica attraversa il ciclo, chi decide a ogni passaggio e cosa lo dimostra.
I comandi sono nel `Makefile`; le regole per gli agenti in `FACTORY_RULES.md`.

## La sequenza

| # | Fase | Chi | Cosa succede | Prova |
|---|---|---|---|---|
| 1 | Plan | Persona | Issue *Factory task* con criteri `ACn: GIVEN … WHEN … THEN …`, poi label `factory:ready` | Controllo del formato, intake, rischio |
| 2 | Code | Factory | Implementazione in un worktree isolato, test prima del codice | Diff e test che nominano ogni criterio |
| 3 | Test | Factory + CI | `make gates` (lint, tipi, test, copertura, sicurezza del codice, browser), review, validazione | 7 job verdi sulla PR |
| 4 | Merge | Persona | Revisione e merge della PR su `main` | PR unita, issue con `factory:done` |
| 5 | Build | CI | `deliver.yml` costruisce l'immagine del commit e la mette nel registry con SBOM e provenienza | `ghcr.io/<owner>/<repo>:<commit>` |
| 6 | Staging | CI | La stessa immagine va in staging e viene verificata | Deployment `staging` riuscito |
| 7 | Release | Persona | `make release VERSION=X.Y.Z`: tag e note di rilascio | Release `vX.Y.Z` su GitHub |
| 8 | Produzione | CI + persona | `release.yml` dà all'immagine il nome della versione; il deploy aspetta l'approvazione, poi viene verificato | Deployment `production` riuscito |
| 9 | Esercizio | Persona | Log, health, versione; un problema diventa una issue *Incidente* | Issue `incident`, metriche DORA |

L'immagine si costruisce una volta sola, al passo 5. Staging e produzione eseguono gli stessi
byte: quello che è stato provato è quello che viene rilasciato.

## Pronta (Definition of Ready)

Una issue può ricevere `factory:ready` quando:

- descrive un solo risultato, verificabile da fuori;
- nomina l'obiettivo di `MISSION.md` a cui serve (sezione *Objective*, obbligatoria quando la
  missione elenca gli obiettivi);
- ogni criterio di accettazione si può dimostrare con un test automatico;
- dice cosa resta fuori (*Out of scope*);
- non lascia aperte decisioni su dati, sicurezza, dipendenze o architettura: quelle si prendono
  prima, con una decisione scritta in `docs/adr/`;
- se il rischio è alto, ha l'analisi delle minacce (`docs/threat-model.md`).

## Finita (Definition of Done)

Una modifica è finita quando:

- la PR è unita su `main` con tutti i controlli verdi e ogni criterio ha un test che lo nomina;
- nessun commit della PR contiene una credenziale (job `guards`);
- l'immagine del commit è nel registry (job `image` di `deliver.yml` verde);
- se il deploy è configurato, staging esegue quel commit (`GET /api/version`);
- le decisioni prese sono in `docs/adr/`.

"Rilasciata" è un passo distinto: lo decide una persona con `make release`.

## Rilascio

```bash
git checkout main && git pull
make release VERSION=1.2.0
```

Lo script si ferma se non sei su `main` aggiornato, se la versione esiste già, se un controllo
del commit non è verde o se l'immagine non è ancora nel registry. Poi crea il tag `v1.2.0` e la
release con le note generate dalle PR unite. In testa alle note c'è la parte della factory:
per ogni PR issue, obiettivo, rischio e costo, e il totale della versione. Il costo di una
issue comprende le esecuzioni fermate prima di aprire la PR. Il tag avvia `release.yml`.

Prima del merge: una PR deve essere aggiornata a `main`. `make factory-sync` riallinea quelle
della factory rimaste indietro (lo fa anche ogni `make factory-drain`); `make deps-merge`
unisce in ordine quelle di Dependabot. Dettagli nel README.

Versioni: `X.Y.Z`. Z per correzioni, Y per funzioni nuove compatibili, X per cambi che
richiedono un'azione a chi usa l'app.

## Deploy

Il template non sceglie la piattaforma. Per attivare il deploy in un progetto:

1. scrivi `deploy_remote()` in `scripts/deploy.sh` (una riga per la tua piattaforma);
2. `make environments` crea gli ambienti `staging` e `production` su GitHub, il secondo con
   l'approvazione obbligatoria;
3. in ogni ambiente imposta `APP_ENV` (`staging` o `production`) per l'app, la variabile
   `APP_URL` e i segreti della piattaforma, e passali al
   passo di deploy nei workflow (`env:`); preferisci credenziali a breve durata (OIDC);
4. imposta la variabile di repository `DEPLOY_ENABLED=true`.

Finché `DEPLOY_ENABLED` non è `true`, i job di deploy risultano saltati: l'immagine viene
comunque costruita, pubblicata e rinominata a ogni release.

Dopo ogni deploy `scripts/verify-deploy.sh` controlla che l'app risponda, sia pronta, esegua
il commit atteso e serva il frontend. Se fallisce, il job è rosso.

In locale: `make deploy-local` costruisce l'immagine e la avvia su `http://127.0.0.1:8080`.

### Firma dell'immagine

Spenta di partenza. Con la variabile di repository `SIGN_IMAGE=true`, `deliver.yml` firma
l'immagine con cosign usando l'identità a breve durata del workflow (nessuna chiave da
custodire) e `release.yml` rifiuta di dare un nome di versione a un'immagine che non porta
quella firma: in produzione arriva solo ciò che ha costruito `deliver.yml` su `main`.

Prima di accenderla: la firma viene scritta in un registro pubblico (Rekor) insieme al nome
del repository e del workflow, anche se il repository è privato. È una decisione di una
persona. La prima esecuzione va guardata: questa parte non è stata provata nel template.

## Chi può unire (separazione dei compiti)

| Impostazione | Di partenza | Con un secondo maintainer |
|---|---|---|
| Approvazioni richieste su una PR | 0 | 1: chi apre la PR non può unirla da solo |
| Regole valide per gli amministratori | no | sì: nessuno scrive su `main` senza PR verde e approvata |
| Revisione dei CODEOWNERS sui percorsi protetti | no | sì |

`make protect-main APPROVALS=1 ADMINS=true`. Con un solo account resta la configurazione di
partenza: GitHub non lascia approvare la propria PR, e le PR della factory sono aperte con
l'account di chi la lancia. In quel caso la separazione è tra la factory, che scrive, e la
persona, che rivede e unisce.

## Rollback

Actions > **release** > *Run workflow*, con la versione buona (per esempio `v1.1.0`).
Rimette in produzione l'immagine già esistente di quella versione, con la stessa approvazione
e la stessa verifica. Non ricostruisce nulla e non tocca `main`: la correzione arriva dopo, come
una issue normale.

Attenzione ai dati: un rollback riporta il codice, non lo schema del database. Le migrazioni
devono restare compatibili con la versione precedente (prima si aggiunge, si toglie una
versione dopo).

## Dati

Regole e motivi: `docs/adr/0002-dati-sqlite-e-migrazioni.md`.

- Il database esiste dove `APP_DB_PATH` indica il file. Nell'immagine è `/data/app.db`: monta
  un volume su `/data`, altrimenti i dati finiscono con il container. `make deploy-local` usa
  il volume `app-local-data`; `make dev-backend` usa `data/app.db`, ignorato da git.
- Lo schema cambia con un file nuovo in `backend/app/migrations/`, applicato all'avvio. Un
  file già unito non si tocca più.
- Backup: `APP_DB_PATH=<file> make db-backup TO=<copia>`, anche con l'app accesa. Frequenza,
  luogo e durata della conservazione li decide il progetto.
- Ripristino: ferma l'app, rimetti la copia al posto del file, riavvia, controlla
  `GET /api/ready`. Provalo una volta prima di averne bisogno.

## Configurazione

Regole e motivi: `docs/adr/0003-configurazione-e-registri.md`.

- L'elenco di ciò che un ambiente deve fornire è `backend/app/settings.py`. Una variabile
  nuova è una riga lì, con gli ambienti in cui è obbligatoria.
- Prima di un deploy: `APP_ENV=production make config-check`, con le variabili di
  quell'ambiente, dice cosa manca. Se manca qualcosa l'app non parte e la verifica dopo il
  deploy è rossa.
- `GET /api/version` riporta l'ambiente in esecuzione.

## Esercizio

- `GET /api/health`: il processo risponde (usato dall'immagine e dalla piattaforma).
- `GET /api/ready`: l'app può servire richieste; qui vanno i controlli sulle dipendenze.
  Risponde 503 se il database non si apre o ha migrazioni non applicate.
- `GET /api/version`: versione e commit in esecuzione.
- Log: una riga JSON per richiesta su stderr (`request_id`, metodo, percorso, stato, durata).
  L'header `X-Request-ID` della risposta permette di ritrovare la riga. Nel codice dell'app usa
  `logging.getLogger("app.<modulo>")`, mai `print`; la query string non viene registrata.
- Metriche e allarmi dipendono dalla piattaforma scelta: collega lì i log e l'health check.

## Incidenti

1. Ripristina il servizio (rollback).
2. Apri una issue con il template *Incidente*: riceve la label `incident`.
3. Chiudila quando il servizio è tornato normale: apertura e chiusura danno il tempo di ripristino.
4. Apri una *Factory task* con i criteri di accettazione che impediscono il ripetersi.

## Misura

`make factory-dora` (opzione `DAYS=90`) calcola da GitHub le quattro metriche di consegna:

| Metrica | Come è calcolata |
|---|---|
| Frequenza di deploy | Deploy riusciti in produzione a settimana |
| Tempo dal commit al deploy | Mediana, per ogni commit arrivato in produzione per la prima volta |
| Quota di rilasci falliti | (deploy falliti + incidenti aperti) / deploy tentati |
| Tempo di ripristino | Mediana tra apertura e chiusura delle issue `incident` |

`make factory-report` resta la misura di costi e tempi della factory.

## Registri

I registri della factory (`.factory/ledger.jsonl`, `runs.jsonl`, `gates.jsonl`) sono la prova
di cosa è stato eseguito e a che costo.

- `make factory-export TO=<cartella>` ne copia le righe nuove fuori dalla macchina; con
  `export_dir` in `factory.toml` lo fa ogni `make factory-drain`.
- `make factory-export-verify TO=<cartella>` controlla che nessuna copia sia stata cambiata,
  tolta o messa fuori ordine. Eseguilo prima di usare i registri come evidenza.
- Se l'esportazione si ferma perché il registro locale è stato riscritto, non forzarla:
  capisci prima cosa è cambiato.
- Chi può scrivere e cancellare nella destinazione, e per quanto si conserva, lo decide il
  progetto.

# sf-template: software factory deterministica

Template per avviare un nuovo progetto con:

- uno scheletro di app **FastAPI + React/TypeScript** con test, lint e controlli di tipo già funzionanti;
- una **software factory** che porta una issue GitHub fino a una PR usando Claude Code in modalità non interattiva.

Il flusso è deciso da codice deterministico e i costi hanno un **tetto massimo noto prima di partire**.

## Principi

1. **Il flusso è codice, non un LLM.** `factory/dispatcher.py` è una macchina a stati. Il modello lavora solo dentro uno stage, con modello, strumenti e budget fissati in `factory/factory.toml`.
2. **Controlli deterministici prima del giudizio dell'AI.** `make gates` esegue lint, typecheck e test: sono gli stessi comandi in locale, nella factory e in CI. I gate (backend, frontend, interfaccia) girano insieme; quando uno fallisce, lo stage di fix riceve il suo nome e il suo output. Tempi ed esiti di ogni gate sono in `.factory/gates.jsonl`.
3. **Tre livelli di difesa sui file protetti:**
   - i permessi di Claude Code (`.claude/settings.json`);
   - i guard del dispatcher (`factory/rules.py`);
   - la CI (`factory/ci_guards.py`).
4. **Costi certi.** Ogni esecuzione ha un tetto (`--max-budget-usd`). Il dispatcher non **avvia** un lavoro il cui caso peggiore supererebbe il budget giornaliero rimasto. Ogni stage viene registrato in `.factory/ledger.jsonl`.
5. **Il merge lo decide una persona.** Il merge automatico esiste ma è spento, ed è previsto solo per il rischio basso nella fase 4.

## Il flusso di una issue

```
issue + label factory:ready
  │
  ├─ 0. controlli formato issue (gratis, deterministici)   ── KO → factory:needs-human
  ├─ 1. controllo budget giornaliero                       ── KO → resta factory:ready
  ├─ 2. INTAKE (read-only, JSON): accept/reject/needs_info + rischio
  │      rischio = max(label risk:*, risk hint dell'issue, intake)
  │      rischio alto + allow_high_risk=false              ──────→ factory:needs-human
  ├─ 3. controllo budget sul caso peggiore al rischio reale
  ├─ 4. IMPLEMENT in git worktree isolato (TDD, solo comandi make)
  │      └─ GATES `make gates` ── KO → FIX (max N) → GATES
  ├─ 5. GUARD sul diff: file protetti (blocca), dipendenze / diff grande (→ umano)
  ├─ 6. REVIEW indipendente (contesto pulito, modello in base al rischio) → max 1 giro di fix
  ├─ 7. VALIDATORE HOLDOUT: ogni AC verificato contro diff e test, senza vedere il piano
  └─ 8. commit + push + PR "Closes #N" con criteri, review, guard e tabella costi
         → factory:pr-open  (oppure factory:needs-human se qualcosa non torna)
```

| Stage | Strumenti | Modello di default (low / medium / high) |
|---|---|---|
| intake | Read, Grep, Glob | sonnet |
| implement / fix | Read/Edit/Write e solo i comandi `make`, `uv run`, `npm run` | sonnet / sonnet / opus |
| review | Read, Grep, Glob | haiku / sonnet / opus |
| validate | Read, Grep, Glob | sonnet |

## Costi: come funziona la certezza

```bash
make factory-budget
```

```
rischio   caso peggiore/issue   modelli (implement/review)
low                  18.00 USD   sonnet/haiku
medium               28.00 USD   sonnet/sonnet
high                 42.50 USD   opus/opus  (bloccato: allow_high_risk=false)
```

- Il **caso peggiore** assume che ogni stage arrivi al suo tetto, che tutti i retry vengano usati e che ogni esecuzione sfori di un turno. `--max-budget-usd` infatti viene controllato tra un turno e l'altro: per questo esiste `per_run_overshoot_usd`.
- Il costo **reale** è molto più basso. Un intake di prova su questo repo è costato 0,014 USD con Haiku. Dopo le prime 10-20 issue, `make factory-report` ti dà medie e massimi per stage e potrai abbassare i tetti con dati reali.
- Con **abbonamento** (`billing.mode = "subscription"`) gli importi sono *USD equivalenti*. Servono a misurare il consumo rispetto ai limiti del piano: i tetti fermano comunque le esecuzioni.

## Primo avvio

Gli step 1, 2 e 3 si fanno una volta per progetto.

### 1. Crea il repository dal template

1. Carica questo template su GitHub come repo `sf-template`.
2. Vai in **Settings → General** e spunta **Template repository**.
3. Per ogni nuovo progetto usa **Use this template → Create a new repository**.

### 2. Configura l'ambiente (WSL/Ubuntu)

```bash
git clone git@github.com:gdallari/<progetto>.git && cd <progetto>
make setup            # uv sync + npm ci
make gates            # deve essere tutto verde
gh auth login         # se non l'hai già fatto
make factory-init ARGS="--frontend-port 5174 --backend-port 8001 --protect"
```

`make factory-init` fa in un solo passo, sempre nello stesso ordine, quello che prima era manuale:

- mette il proprietario reale del repository in `.github/CODEOWNERS`;
- scrive le porte dell'app in `factory/factory.toml` (quelle dei test nel browser sono le stesse + 100); senza `--frontend-port` e `--backend-port` le lascia come sono. Dai porte diverse a ogni progetto sulla stessa macchina;
- crea le label `factory:*` e `risk:*`;
- con `--protect` protegge il branch main (sui repo privati serve GitHub Pro; senza, la protezione è data dal fatto che la factory non fa mai merge);
- esegue `make factory-check` e dice cosa manca ancora. Il controllo si ferma se il repository non ha un'identità git (`git config user.name` e `user.email`: servono ai commit della factory) e avvisa, senza fermarsi, se `main` non è protetto.

Si può rilanciare quando vuoi: un passo già fatto non cambia nulla, uno fallito non ferma gli altri. Modifica file protetti, quindi lo lancia una persona e il risultato va committato.

### 3. Scrivi le regole

1. Compila **MISSION.md**: `make factory-check` segnala i TODO rimasti.
2. Rileggi **FACTORY_RULES.md** e `[guards]` in `factory/factory.toml`.

### 4. Lavora: una issue alla volta

1. **Scrivi la issue.** Usa il template *Factory task*, oppure da Claude Code interattivo `/factory-issue <idea>`, che ti aiuta a scrivere i criteri `AC1: GIVEN … WHEN … THEN …`.
2. **Aggiungi la label `factory:ready`.**
3. Lancia `make factory-run ISSUE=12`, oppure `make factory-next` per prendere la più vecchia.
4. **Rivedi la PR su GitHub e fai tu il merge.**
5. `make factory-report` mostra costi e tempi per issue, stage e giorno.

Per non lanciarla a mano: `make factory-schedule` (vedi *Avvio schedulato*).

## Dashboard di monitoraggio

```bash
make factory-dashboard-serve   # http://127.0.0.1:8765, si aggiorna ogni 30s (PORT=... per cambiarla)
make factory-dashboard         # scrive .factory/dashboard.html, da aprire nel browser
```

Una pagina HTML unica, senza dipendenze né risorse esterne, costruita da `.factory/ledger.jsonl`, `factory/factory.toml` e le label delle issue lette con `gh`:

- **KPI:** speso oggi rispetto al budget giornaliero, budget rimasto, run totali, costo medio per run.
- **Stato delle issue:** colonne Ready, In lavorazione, Serve una persona, PR aperta, Rifiutate, Chiuse.
- **Costo per giorno** degli ultimi 14 giorni, con la linea del budget.
- **Run recenti:** ogni stage con costo ed esito (in rosso se è andato in errore), durata e token.
- **Stage:** media, massimo e uso del tetto. Serve a capire quando abbassare i `budget_usd`.
- **Caso peggiore per issue** per livello di rischio, da `factory.toml`.

La dashboard è in sola lettura e il server ascolta solo su `127.0.0.1`. Se `gh` non è disponibile mostra solo i dati del ledger (`--no-github` per escluderlo di proposito). Da WSL la pagina si apre dal browser di Windows allo stesso indirizzo.

**In attesa di te.** In cima alla dashboard un riquadro dice se qualcosa aspetta una persona e cosa: le issue con `factory:needs-human` (una domanda a cui rispondere), le PR della factory ancora da unire e le richieste esplicite fatte fuori da GitHub (per esempio da un assistente in chat), gestite con `python -m factory waiting set "Unisci la PR #23" --link …`, `waiting clear` e `waiting show`. Il titolo della scheda del browser mostra quante sono, per esempio "(1) Factory dashboard".

**Colonna Waiting.** La prima colonna della board mostra le issue aperte senza label `factory:*`: è il backlog non ancora affidato alla factory, dalla più vecchia.

**Uso del piano Claude (facoltativo).** Il riquadro "Claude plan usage" mostra la percentuale usata della finestra di 5 ore e di quella settimanale, con l'orario di reset. L'unica fonte documentata di questi dati è il payload della status line di Claude Code: `scripts/usage_capture.py` salva solo `rate_limits` in `~/.claude/usage-snapshot.json` (oppure `$CLAUDE_USAGE_SNAPSHOT`) e stampa una riga di status. Per attivarlo aggiungi a `~/.claude/settings.json`:

```json
{"statusLine": {"type": "command", "command": "python3 /percorso/usage_capture.py", "refreshInterval": 60}}
```

La dashboard legge lo snapshot (`$FACTORY_USAGE_FILE` per un altro percorso). Il dato si aggiorna solo mentre una sessione interattiva di Claude Code è aperta: oltre 30 minuti viene segnato come vecchio.

**Journal (facoltativo).** Se il progetto ha `docs/JOURNAL.md` con una tabella `| # | Time (UTC) | Task | Detail |` (una riga per attività), in fondo alla dashboard compaiono le ultime 5 voci e un pannello con il journal completo. Ogni voce ha un colore in base al tipo, ricavato dalla colonna *Task*: Setup, Planning, Issue, Factory run, Review, Merge, Problem.

## Interfaccia: design system e controlli UI/UX

Il frontend usa **shadcn/ui** (componenti in `frontend/src/components/ui`, tema neutro in
`frontend/src/index.css`, modificabile per progetto) con Tailwind CSS v4. I controlli UI/UX sono
deterministici e bloccanti, e fanno parte di `make gates` e della CI (job `ui`):

| Controllo | Comando | Cosa blocca |
|---|---|---|
| Regole del design system | `make ui-rules` (`scripts/ui_rules.py`) | controlli scritti a mano (`<button>`, `<input>`...), colori fissi, fogli di stile diversi da `index.css` |
| Test nel browser | `make ui-e2e` (Playwright, `frontend/e2e/`) | criteri di accettazione non rispettati nell'app vera |
| Accessibilità | `expectAccessible` (axe-core) | violazioni WCAG 2.1 A/AA gravi o critiche |
| Layout | `expectNoOverlap`, `expectInViewport`, `expectTargetSize`, `expectNoHorizontalScroll`, `expectHoverKeeps` | elementi sovrapposti o tagliati, controlli troppo piccoli, scroll orizzontale, hover che cambia colore |

I test nel browser avviano backend e frontend su porte proprie (`e2e_*_port` in `factory.toml`)
con un database temporaneo (`db_env`), quindi non toccano i server di sviluppo né i dati.
Prima volta in WSL: `cd frontend && npx playwright install chromium`, più (una volta, come root)
`npx playwright install-deps chromium` per le librerie di sistema.

Per un'app esistente da migrare, elenca i file vecchi in `[ui] legacy_paths` di `factory.toml`:
vengono segnalati ma non bloccano. Toglili dalla lista quando la migrazione è finita.

## Build, rilascio, deploy, esercizio

Dopo il merge la modifica prosegue da sola fino a staging; versione e produzione le decide una
persona. La sequenza completa, con le definizioni di "pronta" e "finita", è in
[`docs/process.md`](docs/process.md).

| Fase | Cosa | Dove |
|---|---|---|
| Build | Una sola immagine container: API e frontend compilato. Su ogni PR viene costruita e avviata (job `build`) | `Dockerfile`, `make build smoke` |
| Registry | Dopo il merge l'immagine del commit va su `ghcr.io/<owner>/<repo>:<commit>` con SBOM e provenienza; firmata se `SIGN_IMAGE=true` | `.github/workflows/deliver.yml` |
| Staging | La stessa immagine va in staging e viene verificata | `scripts/deploy.sh`, `scripts/verify-deploy.sh` |
| Release | Tag `vX.Y.Z` e note di rilascio dalle PR unite, con issue, obiettivo e costo della factory, solo con tutto verde | `make release VERSION=1.2.0` |
| Produzione | L'immagine prende il nome della versione, senza essere ricostruita; il deploy aspetta l'approvazione | `.github/workflows/release.yml` |
| Rollback | Stesso workflow, lanciato a mano con una versione precedente | Actions > release > Run workflow |
| Esercizio | `/api/health`, `/api/ready`, `/api/version`, una riga di log JSON per richiesta; configurazione dichiarata, l'app non parte se manca una variabile obbligatoria | `backend/app/observability.py`, `backend/app/settings.py` |
| Incidenti e misura | Template *Incidente*; quattro metriche DORA da deploy e incidenti | `make factory-dora` |

Il template non sceglie dove gira l'app: `scripts/deploy.sh` contiene il deploy locale
(`make deploy-local`, serve Docker) e una funzione da scrivere per la piattaforma del progetto.
Finché la variabile di repository `DEPLOY_ENABLED` non è `true`, i job di deploy sono saltati e
la pipeline si ferma all'immagine nel registry. Per attivarli: `docs/process.md`, sezione Deploy.

`make environments` crea gli ambienti GitHub `staging` e `production`; l'approvazione
obbligatoria della produzione dipende dal piano GitHub sui repository privati.

## Superpowers e la factory

Puoi usare **obra/superpowers** in modalità interattiva per ragionare con Claude: brainstorm, scrittura della issue, lavori fuori factory. La factory serve all'esecuzione ripetibile. Le due cose convivono: la factory usa Claude Code in modalità non interattiva con le regole del progetto (`CLAUDE.md`, `.claude/settings.json`).

## Roadmap

| Fase | Cosa cambia | Quando |
|---|---|---|
| 1 | Una issue alla volta, avvio manuale, merge umano | Subito |
| 2 | Risk routing già attivo; valuti review/validate sui dati del ledger | Dopo 10-20 issue |
| 3 | `max_parallel > 1` e avvio schedulato di `factory-drain` (già disponibili, vedi sotto) | Quando il tasso di PR accettate senza modifiche è alto |
| 4 | `auto_merge = true`, solo per `risk:low` tutto verde | Con almeno 20 PR consecutive senza rilavorazione |

### Più issue insieme

Con `max_parallel = N` in `[limits]` di `factory/factory.toml`, `make factory-drain` lavora fino
a N issue nello stesso momento. Il valore di partenza resta 1.

- Ogni issue ha il suo processo, il suo worktree e il suo "posto" (`.factory/run.lock`,
  `run-2.lock`, ...). La stessa issue non può essere lavorata due volte insieme.
- Il budget giornaliero è riservato per run: quando una issue parte, il suo caso peggiore viene
  tolto da quanto resta alle altre. Due run insieme non possono superare il budget.
- I test nel browser di ogni posto usano porte proprie (quelle configurate + 10 per posto).
- L'output di ogni issue va in `.factory/logs/issue-N.log`; a schermo restano avvio ed esito.
- Se il budget finisce, le issue in corso terminano e non ne partono altre.

Cosa non risolve: i limiti del piano Claude si raggiungono prima, e due PR nate insieme che
toccano le stesse righe vanno in conflitto (vedi sotto). Per questo conviene alzare il valore
solo con issue piccole e indipendenti.

### PR allineate a `main` e aggiornamenti delle dipendenze

`main` accetta solo PR aggiornate all'ultimo commit: ogni merge lascia indietro le altre PR
aperte. Due comandi, senza LLM (`factory/pulls.py`):

- `make factory-sync` riallinea le PR della factory rimaste indietro: GitHub unisce `main` nel
  loro ramo e la CI riparte. Lo fa da solo anche ogni `make factory-drain`, quindi con l'avvio
  schedulato le PR in attesa restano unibili. Non unisce mai nulla. Subito dopo un merge GitHub
  impiega qualche secondo a ricalcolare lo stato delle altre PR: il comando aspetta, e se non
  basta dice quali PR non ha potuto leggere.
- Tutto questo vale se `main` è protetto (`make protect-main`). Senza protezione GitHub non
  segnala le PR rimaste indietro e una PR può essere unita con i controlli fatti sul `main` di
  prima: in quel caso rilancia `make gates` su `main` dopo ogni merge.
- Anche le label hanno qualche secondo di ritardo: una issue appena marcata `factory:ready` può
  non comparire subito a `make factory-next`.
- Una PR della factory in conflitto con `main` non si può riallineare: riceve la label
  `factory:needs-human` e un commento, una volta sola. Si risolve a mano, oppure si chiude la PR
  e si rimette `factory:ready` sulla issue, che riparte dal `main` di adesso.
- `make deps-merge` unisce le PR di Dependabot aperte, una alla volta: riallinea, aspetta che i
  controlli tornino verdi, unisce, passa alla successiva. Si ferma alla prima che non è verde
  o è in conflitto. `make deps-merge PRS="12 11"` sceglie quali e in che ordine. Lo lancia una
  persona: è la decisione di unire.
- Quando il comando unisce la PR di una issue della factory (`make deps-merge PRS="23"`), la
  issue passa da `factory:pr-open` a `factory:done`. Una PR unita dalla pagina di GitHub lascia
  la label di prima: rilancia il comando su quella PR per aggiornarla. In un progetto nato
  prima di questa label, creala con `make labels`.

Ogni riallineamento fa ripartire la CI di quella PR: con molte PR aperte i minuti di Actions
crescono.

### Avvio schedulato

`make factory-schedule CRON="0 7 * * 1-5"` aggiunge una riga al crontab del tuo utente: a
quell'ora parte `make factory-drain` su questa macchina, con gli stessi accessi a Claude Code
e a GitHub di un avvio a mano. Senza `CRON` vale 07:00 dal lunedì al venerdì.

- Prima di lavorare controlla i prerequisiti (`make factory-check`): se mancano non parte.
- Se l'avvio precedente sta ancora lavorando, quello nuovo viene saltato.
- Budget e limiti restano quelli di `factory/factory.toml`.
- L'output va in `.factory/logs/schedule.log`; `make factory-schedule-status` mostra la riga
  installata e le ultime righe del log; `make factory-unschedule` la toglie.

La macchina deve essere accesa a quell'ora (con WSL: la distribuzione deve essere avviata).
Nessuna credenziale va su GitHub o altrove: per questo l'avvio non è un workflow di Actions.

### Segreti

Una credenziale scritta in un file viene cercata in tre punti, senza LLM e senza rete
(`factory/secret_scan.py`):

- nel dispatcher, sulle righe aggiunte da una issue: torna allo stage di fix, e se resta la
  issue si ferma prima della review;
- in CI (job `guards`), sulle righe aggiunte da ogni commit di ogni PR, anche umana: una
  credenziale tolta da un commit successivo conta lo stesso, perché resta nella storia;
- con `make gates-secrets` (parte di `make gates-all`), su tutti i file tracciati.

Riconosce i formati noti (chiavi private, AWS, GitHub, Anthropic, OpenAI, Slack, Google,
Stripe) e i valori dall'aspetto casuale assegnati a nomi come `password` o `token`, o dentro
un URL. Il messaggio nomina file e tipo, mai il valore. Un falso positivo lo esclude una
persona, per percorso, in `[guards] secret_scan_exclude`.

`make secret-scanning` attiva in più la scansione di GitHub con blocco al push: gratuita sui
repository pubblici, a pagamento su quelli privati.

### Dati

L'app ha un database solo dove la variabile `APP_DB_PATH` indica un file SQLite
(`backend/app/db.py`, libreria standard). Decisione e limiti:
[`docs/adr/0002`](docs/adr/0002-dati-sqlite-e-migrazioni.md).

- Dove sta il file: in sviluppo `data/app.db` (`make dev-backend`, ignorato da git);
  nell'immagine `/data/app.db`, su cui la piattaforma monta un volume (`make deploy-local` usa
  il volume `app-local-data`); nei test un file temporaneo.
- Lo schema cambia con i file `backend/app/migrations/NNNN_nome.sql`, applicati all'avvio.
  Una migrazione già unita non si modifica: lo bloccano il dispatcher e la CI.
- `/api/ready` risponde 503 se il database non si apre o ha migrazioni non applicate.
- `APP_DB_PATH=data/app.db make db-backup TO=backup.db` fa una copia coerente, anche con l'app
  accesa. Pianificarla e conservarla spetta al progetto.

### Configurazione per ambiente

Ogni variabile d'ambiente che l'app legge è dichiarata in `backend/app/settings.py`; il resto
dell'app chiede `settings.get("NOME")`. `APP_ENV` dice l'ambiente (`development` di partenza,
`staging`, `production`) e compare in `GET /api/version`.

- Una variabile può essere obbligatoria in alcuni ambienti:
  `Setting("PAYMENTS_API_KEY", "...", required_in=DEPLOYED, secret=True)`. Se manca, l'app non
  parte e dice quali nomi mancano, mai un valore.
- `APP_ENV=production make config-check` elenca cosa l'app legge e cosa manca in
  quell'ambiente.
- I valori stanno nell'ambiente, mai in un file del repository.

### Registri fuori dalla macchina

Costi, esiti e gate stanno in `.factory/`, sulla macchina di chi lancia la factory.
`make factory-export TO=/percorso/condiviso` ne copia fuori le righe nuove, ogni copia legata
alla precedente con un'impronta; `make factory-export-verify TO=...` segnala una copia
cambiata, tolta o fuori ordine. Con `export_dir` in `[audit]` di `factory/factory.toml` (o la
variabile `FACTORY_EXPORT_DIR`) la copia parte da sola dopo ogni `make factory-drain`.

La catena rende visibile una modifica, non la impedisce: scegli una destinazione dove solo
l'account della factory può scrivere. Decisione e limiti:
[`docs/adr/0003`](docs/adr/0003-configurazione-e-registri.md).

### Ogni issue serve un obiettivo

Quando `MISSION.md` elenca gli obiettivi numerati, ogni issue dichiara nella sezione
`Objective` il numero di quello a cui serve: senza, il dispatcher la ferma prima di spendere.
Il numero finisce nella PR e nelle note di rilascio, che riportano per ogni versione cosa ha
costruito la factory, per quale obiettivo e a che costo (`python3 -m factory release-notes`).

### Chi può unire

Di partenza `main` chiede PR e controlli verdi ma nessuna approvazione, e gli amministratori
possono scavalcare le regole. Con un secondo maintainer:
`make protect-main APPROVALS=1 ADMINS=true` rende obbligatoria l'approvazione di un'altra
persona e applica le regole a tutti. Con un solo account non usarlo: GitHub non lascia
approvare la propria PR e le PR della factory, aperte con il tuo account, resterebbero bloccate.

## Struttura

```
backend/                FastAPI + pytest + ruff + mypy (strict)
frontend/               React + TS + Vite + Vitest + Biome
factory/
  factory.toml          modelli, budget, limiti, guard (l'unico file da tarare)
  dispatcher.py         macchina a stati (nessun LLM)
  rules.py              controlli formato issue + guard sul diff
  runner.py             git / gh / claude -p / gates
  ledger.py             registro costi JSONL + report
  export.py             copia dei registri fuori dalla macchina, con catena di impronte
  dashboard.py          dashboard HTML di monitoraggio (sola lettura)
  ci_guards.py          stessi guard, in GitHub Actions
  secret_scan.py        ricerca di credenziali nei file e nel diff
  slots.py              posti per le issue in parallelo e budget riservato
  pulls.py              PR riallineate a main e unite in ordine
  release_notes.py      cosa ha costruito la factory in una versione, e a che costo
  dora.py               metriche di consegna da deploy e incidenti
  prompts/ schemas/     prompt e JSON Schema di ogni stage
  tests/                test end-to-end con claude e gh finti (zero token)
Dockerfile              immagine dell'app (API + frontend)
scripts/                deploy, verifica, rilascio, protezione di main, label
docs/                   processo, decisioni di architettura, analisi delle minacce
.claude/settings.json   deny list per tutti gli agenti
.claude/commands/       /factory-issue
.github/                CI, deliver, release, template issue, CODEOWNERS
CLAUDE.md MISSION.md FACTORY_RULES.md
```

## Personalizzare

- **Modelli e tetti:** `factory/factory.toml`, sezione `[stages.*]`. Ogni modifica si vede subito con `make factory-budget`.
- **Gate:** aggiungi controlli in `Makefile` (es. coverage minima, `pip-audit`, `npm audit`). Valgono sia in CI sia nella factory. Un gate nuovo va aggiunto in tre posti, e un test fallisce se non coincidono: `GATES` nel `Makefile`, `commands` in `[gates]` di `factory/factory.toml`, un job in `.github/workflows/ci.yml`.
- **Copertura:** `coverage_min` in `[quality]` di `factory/factory.toml` (80% delle righe) vale per pytest e per Vitest; `frontend/vitest.config.ts` porta lo stesso numero e un test fallisce se sono diversi.
- **Sicurezza:** il codice dell'app è controllato a ogni issue dalle regole `S` di ruff, dentro `make gates-backend`. Le vulnerabilità note delle dipendenze sono controllate da `make gates-security` (`pip-audit`, `npm audit --audit-level=high`): gira in CI su ogni PR e ogni lunedì, e in `make gates-all`. Non è un gate della factory, perché il suo esito cambia quando esce un nuovo avviso e non quando cambia il codice, e una issue non potrebbe risolverlo: le dipendenze le aggiorna una persona.
- **Prompt:** `factory/prompts/*.md`. Gli output strutturati sono vincolati da `factory/schemas/*.json`.
- Dopo ogni modifica alla factory: `make gates-factory` (oppure `make gates-all`: `make gates` da solo controlla l'app, non la factory). I test usano un `claude` e un `gh` finti e non consumano token.

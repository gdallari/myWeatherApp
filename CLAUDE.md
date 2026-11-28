# CLAUDE.md

Istruzioni per Claude Code, sia interattivo sia dentro la software factory.

## Stack
- backend/: Python 3.12, FastAPI, gestito con uv. Test: pytest. Lint/format: ruff. Tipi: mypy strict.
- frontend/: React + TypeScript, Vite. Test: Vitest + Testing Library (unit), Playwright + axe-core
  (browser, `frontend/e2e/`). Lint/format: Biome. UI: shadcn/ui + Tailwind CSS v4 (vedi sotto).
- factory/: dispatcher della software factory (NON modificare, vedi FACTORY_RULES.md).

## Comandi (usa solo questi)
- `make gates` – tutti i controlli dell'app (gli stessi della CI), eseguiti insieme. Deve essere
  verde prima di finire.
- `make gates-backend` / `make gates-frontend` / `make gates-ui` – controlli parziali
  (`gates-ui` = regole del design system + test nel browser). Mentre lavori usa quello della
  parte che hai toccato; `make gates` completo alla fine.
- `make format` – formatta backend e frontend.
- `make build smoke` – costruisce l'immagine dell'app e la prova (serve Docker; in CI è il job
  `build`). Rilascio e deploy li lancia una persona.

## Convenzioni
- Test-first. Ogni criterio di accettazione ACn ha almeno un test che lo nomina
  (`test_acN_...` in Python, `it("ACN: ...")` in TypeScript).
- API sotto `/api/...`; il frontend chiama il backend via proxy Vite.
- Copertura dei test unitari: almeno l'80% delle righe, backend e frontend (`coverage_min` in
  `factory/factory.toml`). Sotto la soglia `make gates-backend` / `make gates-frontend` falliscono:
  aggiungi i test che mancano, non escludere file dalla misura.
- Il gate del backend controlla anche la sicurezza del codice dell'app (regole `S` di ruff):
  niente `eval`/`exec`, comandi di shell costruiti da input, SQL composto con stringhe,
  segreti scritti nel codice.
- Nessuna credenziale in nessun file (codice, test, configurazione, documenti): il valore si
  legge da una variabile d'ambiente. Nei test usa valori chiaramente finti (`"test-token"`).
  Il dispatcher e la CI rifiutano il diff che ne contiene una.
- Esercizio: nel backend i messaggi si scrivono con `logging.getLogger("app.<modulo>")`, mai
  con `print`; i campi strutturati vanno in `extra={"fields": {...}}`. Niente dati personali
  nei log. `/api/health` non deve dipendere da nulla; i controlli sulle dipendenze dell'app
  (database, servizi) vanno in `/api/ready`.
- Configurazione: ogni variabile d'ambiente che l'app legge è dichiarata in
  `backend/app/settings.py` e si legge con `settings.get("NOME")`; mai `os.environ` altrove.
  Una variabile nuova è una riga in `SETTINGS`, con `required_in` se un ambiente non può
  farne a meno e `secret=True` se è una credenziale.
- Dati: il database è SQLite tramite `app.db` (`db.connect(db.database_path())`), solo
  libreria standard. Ogni cambio di schema è un file nuovo `backend/app/migrations/NNNN_nome.sql`
  (senza `BEGIN`/`COMMIT`, solo aggiunte compatibili con la versione precedente); un file già
  presente non si modifica e non si cancella. SQL sempre con parametri `?`. I test usano un
  database in `tmp_path`.
- `Dockerfile`, script di deploy e rilascio sono percorsi protetti: gli agenti non rilasciano
  e non fanno deploy. Il processo completo è in `docs/process.md`; le decisioni di
  architettura si scrivono in `docs/adr/`.
- Funzioni piccole, nomi espliciti, niente codice morto, niente TODO lasciati nel codice.
- Nessuna nuova dipendenza senza approvazione umana.

## Interfaccia: design system (shadcn/ui)
Controllato in modo deterministico da `make gates-ui` (scripts/ui_rules.py + frontend/e2e/).
- Ogni controllo interattivo (pulsanti, campi, select, dialog, ...) viene da
  `frontend/src/components/ui` (`import { Button } from "@/components/ui/button"`).
  Mai `<button>`, `<input>`, `<select>`, `<textarea>`, `<dialog>` diretti nel codice dell'app.
- Per una select semplice usa `NativeSelect` (testabile con `selectOptions`); per conferme
  distruttive `AlertDialog`; per finestre `Dialog`.
- Colori, raggi e spaziature solo con i token del tema (`bg-primary`, `text-muted-foreground`,
  `border-border`, ...). Nessun colore scritto a mano (#hex, rgb(), `bg-red-500`) fuori da
  `src/index.css`. Colori di dominio (es. i colori dei post-it) = nuovi token in `src/index.css`
  (`--note-yellow` + `--color-note-yellow` in `@theme inline`).
- Un solo foglio di stile: `src/index.css`. Stile nei componenti con classi Tailwind.
- Non modificare i file in `src/components/ui` salvo che la issue lo chieda; un componente
  shadcn nuovo è una nuova dipendenza: deve essere nominato nella issue.
- Ogni criterio di accettazione visibile nell'interfaccia ha anche un test nel browser
  (`frontend/e2e/*.spec.ts`, `test("ACn: ...")`) che chiama `expectGoodUi(page)` negli stati che
  mostra; usa `expectNoOverlap` / `expectHoverKeeps` quando l'AC riguarda layout o stati.
- I test nel browser creano i propri dati tramite l'API: il database è nuovo a ogni esecuzione.

# FACTORY RULES

Regole non negoziabili per ogni agente che lavora in questo repository.
Sono applicate in tre punti indipendenti: permessi Claude Code (`.claude/settings.json`),
guard del dispatcher (`factory/rules.py`) e CI (`factory/ci_guards.py`).

## Percorsi protetti (mai modificare)
`.github/`, `.claude/`, `factory/`, `scripts/`, `Makefile`, `CLAUDE.md`, `MISSION.md`,
`FACTORY_RULES.md`, `.env*`.

Configurazione dei controlli (allentarla farebbe passare qualsiasi modifica):
`frontend/biome.json`, `frontend/tsconfig.json`, `frontend/vitest.config.ts`,
`frontend/playwright.config.ts`, `frontend/e2e/ui-rules.ts`, `frontend/src/test-setup.ts`.

Ciò che viene costruito e distribuito (gli script di rilascio e deploy sono in `scripts/`):
`Dockerfile`, `.dockerignore`.

## Percorsi sensibili (consentiti ma forzano revisione umana)
File di dipendenze: `backend/pyproject.toml`, `backend/uv.lock`, `frontend/package.json`,
`frontend/package-lock.json`.
Design system e build: `frontend/src/components/ui/`, `frontend/components.json`,
`frontend/vite.config.ts`.

## Percorsi dove si può solo aggiungere
`backend/app/migrations/`: una migrazione dello schema già unita non si modifica e non si
cancella; una correzione è un file nuovo (`NNNN_nome.sql`). Violarlo blocca la run.

## Issue pronta
Quando `MISSION.md` elenca obiettivi numerati, la issue nomina nella sezione `Objective` quello
a cui serve. Senza, non parte.

## Regole sul diff (deterministiche, valgono come un gate fallito)
- Ogni criterio di accettazione ACn ha un test aggiunto che lo nomina (`test_acN_...`,
  `it("ACN: ...")`, `test("ACN: ...")`).
- Nessun controllo disattivato: niente `# noqa`, `# type: ignore`, `@ts-ignore`,
  `@ts-expect-error`, `biome-ignore`, `eslint-disable`, test `skip`/`only`/`xfail`.
- Nessuna credenziale scritta in un file (chiavi, token, password): si leggono da variabili
  d'ambiente. I test usano valori chiaramente finti.
- Un diff oltre `max_diff_lines` ferma la run prima della review: la issue va divisa.

## Cosa fanno gli agenti
- Lavorano solo nel worktree assegnato. Niente commit, push, branch: li fa il dispatcher.
- Eseguono controlli solo tramite `make`.
- Niente accesso a rete, a `gh`, a segreti.
- Una issue = una PR piccola. Se lo scope cresce, si fermano e lo dicono.

## Cosa decide sempre una persona
- Il merge (fino alla fase 4, solo rischio basso, solo con metriche a supporto).
- Ogni issue a rischio alto (`allow_high_risk = false`).
- Ogni modifica a dipendenze, sicurezza, dati.
- Le esclusioni dalla ricerca di credenziali (`secret_scan_exclude`).
- Il merge delle PR di Dependabot (`make deps-merge`). La factory riallinea a `main` le proprie
  PR rimaste indietro, ma non ne unisce nessuna.
- Chi può unire: approvazioni richieste e regole per gli amministratori (`make protect-main`).
- La firma dell'immagine (`SIGN_IMAGE`) e ogni cancellazione o trasformazione di dati esistenti.
- Dove vanno i registri della factory (`export_dir`) e chi può scrivere lì.
- Quando la factory parte da sola (`make factory-schedule`): budget e limiti non cambiano.
- Il rilascio di una versione (`make release`) e l'approvazione del deploy in produzione.
  Gli agenti non rilasciano e non fanno deploy.

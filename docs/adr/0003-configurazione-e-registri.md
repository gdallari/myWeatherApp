# 0003. Configurazione per ambiente e registri della factory fuori dalla macchina

- Stato: Accettata
- Data: 2026-11-22
- Decisa da: proprietario del template

## Contesto

L'app leggeva le variabili d'ambiente in più file, senza un elenco: un ambiente a cui ne
mancava una si scopriva alla prima richiesta fallita. I registri della factory (costi, esiti,
gate) stavano solo in `.factory/` sulla macchina di chi la lancia: un disco perso o un file
ritoccato non lasciavano traccia.

## Decisione

Configurazione:

- Ogni variabile che l'app legge è dichiarata in `backend/app/settings.py`. Il resto dell'app
  chiede `settings.get("NOME")`; un test impedisce di leggere l'ambiente altrove.
- `APP_ENV` dice l'ambiente: `development` (di partenza), `staging`, `production`.
- Una variabile può essere obbligatoria in alcuni ambienti (`required_in`). Se manca, l'app
  non parte e dice quali nomi mancano. I valori non compaiono mai; quelli segnati `secret`
  nemmeno in `make config-check`.
- I valori stanno nell'ambiente (piattaforma, segreti dell'ambiente GitHub), mai in un file
  del repository.

Registri:

- `make factory-export TO=<cartella>` copia fuori dalla macchina le righe nuove di
  `ledger.jsonl`, `runs.jsonl` e `gates.jsonl`, in una cartella numerata con un manifesto:
  impronta SHA-256 delle righe, del registro intero fino a lì e del manifesto precedente.
- `make factory-export-verify` rilegge tutto e segnala una copia cambiata, tolta o fuori
  ordine.
- Se il registro locale non comincia più con ciò che è già stato esportato, l'esportazione si
  ferma: lo guarda una persona.
- Con `export_dir` in `[audit]` di `factory.toml` (o `FACTORY_EXPORT_DIR`) la copia parte da
  sola dopo ogni `make factory-drain`. Un errore della copia non cambia l'esito del drain.
- Solo libreria standard. Ogni macchina ha la sua catena, in una cartella con il suo nome.

## Conseguenze

- Un ambiente incompleto fallisce al deploy (la verifica dopo il deploy è rossa), non davanti
  a un utente.
- Aggiungere una variabile è una riga in `settings.py`: lo può fare una issue, e la revisione
  vede cosa cambia per chi gestisce gli ambienti.
- La catena rende visibile una modifica, non la impedisce, e non vede la cancellazione delle
  ultime copie. Impedire scritture e cancellazioni è compito della destinazione: una cartella
  condivisa scrivibile solo dall'account della factory, o uno storage con conservazione
  obbligatoria. Quale, lo decide il progetto.
- La configurazione del frontend resta fuori: oggi non legge variabili.

## Alternative scartate

- Una libreria per la configurazione (pydantic-settings): è una nuova dipendenza per un
  bisogno che la libreria standard copre.
- Un file `.env` per ambiente nel repository: mette i valori, e prima o poi un segreto, sotto
  controllo di versione.
- Registri in un branch del repository o in una release: chi può scrivere su `main` potrebbe
  riscriverli, e crescerebbero nella storia del codice.

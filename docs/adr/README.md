# Decisioni di architettura

Una decisione che un agente non può prendere da solo (dati, sicurezza, dipendenze, struttura,
piattaforma) si scrive qui prima della issue che la applica. Un file per decisione, numerato:
`NNNN-titolo-breve.md`, copiando `0000-template.md`.

Una decisione non si riscrive: se cambia, se ne aggiunge una nuova che dichiara di sostituire
la precedente, e nella vecchia si aggiorna solo lo stato.

| # | Decisione | Stato |
|---|---|---|
| [0001](0001-una-immagine-per-tutta-la-app.md) | Una sola immagine container per API e frontend | Accettata |
| [0002](0002-dati-sqlite-e-migrazioni.md) | Dati dell'app: SQLite, migrazioni in file, backup con un comando | Accettata |
| [0003](0003-configurazione-e-registri.md) | Configurazione per ambiente e registri della factory fuori dalla macchina | Accettata |

# Migrazioni dello schema

Ogni cambio allo schema del database è un file `NNNN_nome.sql` in questa cartella
(`0001_notes.sql`, `0002_notes_color.sql`, ...). L'app li applica all'avvio, in ordine di nome,
una volta sola, e ricorda quali ha applicato nella tabella `schema_migrations`.

Regole:

- Un file già unito su `main` non si modifica e non si cancella: una correzione è un file
  nuovo. Lo controllano il dispatcher e la CI (`append_only_paths` in `factory/factory.toml`).
- Ogni file viene applicato tutto o per niente: non scrivere `BEGIN` o `COMMIT` nel file.
- Solo cambi che lasciano funzionare la versione precedente dell'app (aggiungere tabelle e
  colonne): così un rollback dell'immagine non richiede di toccare i dati.
- Cancellare o trasformare dati esistenti è una decisione di una persona, non una issue della
  factory.

Finché qui non c'è nessun file `.sql` l'app non ha dati. Il database esiste solo quando la
variabile `APP_DB_PATH` indica il suo file.

Questo file descrive le regole, non lo stato dello schema: aggiungere una migrazione non
richiede di cambiarlo. Come tutta la cartella, una issue della factory non può modificarlo.

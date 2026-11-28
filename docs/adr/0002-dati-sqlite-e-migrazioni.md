# 0002. Dati dell'app: SQLite, migrazioni in file, backup con un comando

- Stato: Accettata
- Data: 2026-11-22
- Decisa da: proprietario del template

## Contesto

Il template non aveva un posto per i dati: ogni progetto avrebbe scelto da sé come creare le
tabelle, come cambiarle e come copiarle, e la factory non avrebbe avuto regole da rispettare.
`/api/ready` non controllava nulla. Serve una base che funzioni senza nuove dipendenze e che
un progetto possa sostituire quando cresce.

## Decisione

- Il database è un file SQLite, usato con il modulo `sqlite3` della libreria standard
  (`backend/app/db.py`). Nessuna nuova dipendenza.
- Esiste solo dove la variabile `APP_DB_PATH` indica il file: senza, l'app non ha dati e nulla
  cambia. Nell'immagine il file va su un volume montato, scrivibile dall'utente `10001`.
- Lo schema cambia solo con i file `backend/app/migrations/NNNN_nome.sql`, applicati
  all'avvio dell'app, in ordine, una volta sola, ciascuno tutto o per niente.
- Un file di migrazione già unito non si modifica e non si cancella
  (`append_only_paths`): lo bloccano il dispatcher e la CI.
- Le migrazioni devono lasciare funzionare la versione precedente dell'app (si aggiunge, non
  si toglie): il rollback resta "rimetti l'immagine di prima", senza toccare i dati.
- `/api/ready` risponde 503 quando il database non si apre o ha migrazioni non applicate.
- Il backup è `make db-backup`: una copia coerente anche con l'app accesa. Quando farlo, dove
  tenerlo e per quanto lo decide ogni progetto.
- Il codice dell'app scrive SQL solo con parametri (`?`), mai componendo stringhe: lo
  controlla il gate di sicurezza del backend.

## Alternative scartate

- Un ORM con uno strumento di migrazione (SQLAlchemy e Alembic): due dipendenze e molto codice
  generato per un'app che parte con poche tabelle. Si può introdurre dopo con una nuova ADR.
- PostgreSQL da subito: obbliga ogni progetto ad avere un servizio in più in sviluppo, nei test
  e in CI prima di sapere se serve.
- Migrazioni scritte in Python: più libertà di quella che serve, più difficile da rivedere di
  un file SQL.
- Migrazione come passo separato del deploy: più sicura con molte istanze, ma richiede un
  passo in più in ogni piattaforma. Con una sola istanza l'avvio è il momento giusto.

## Conseguenze

- Una sola istanza dell'app scrive sul database: SQLite non è adatto a più repliche. Quando
  serviranno, questa decisione va sostituita (database a parte, migrazione nel deploy).
- I test nel browser partono ogni volta da un database nuovo (`db_env` in
  `factory/factory.toml`).
- Cancellare o trasformare dati esistenti resta una decisione di una persona, non una issue
  della factory.
- Il ripristino è manuale: fermare l'app, rimettere il file copiato, riavviare. Va provato da
  ogni progetto prima di averne bisogno.

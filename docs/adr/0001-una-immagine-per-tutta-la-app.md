# 0001. Una sola immagine container per API e frontend

- Stato: Accettata
- Data: 2026-11-22
- Decisa da: proprietario del template

## Contesto

La factory si fermava alla PR unita: non esisteva nulla di distribuibile. Serve un artefatto
identificabile per ogni commit di `main`, uguale in staging e in produzione, senza legare il
template a una piattaforma.

## Decisione

- Costruiamo una sola immagine container (`Dockerfile`): il backend FastAPI serve anche il
  frontend già compilato. Un processo, una porta, un health check.
- L'immagine si costruisce una volta per commit di `main` e va nel GitHub Container Registry
  con il commit come etichetta, insieme a SBOM e provenienza della build.
- Una release non ricostruisce: dà all'immagine del commit il nome della versione.
- Il deploy è un solo script (`scripts/deploy.sh`) che ogni progetto scrive per la propria
  piattaforma; staging e produzione sono ambienti GitHub, il secondo con approvazione.
- Rilascio e approvazione del deploy sono sempre decisioni di una persona.

## Alternative scartate

- Due immagini (API e sito statico): due artefatti da tenere allineati e un proxy in più, senza
  vantaggi per un'app di queste dimensioni.
- Scegliere una piattaforma nel template (Azure, Kubernetes, server): lega ogni progetto a una
  scelta che dipende dall'azienda e dal progetto.
- Ricostruire a ogni ambiente: quello che va in produzione non sarebbe quello provato.

## Conseguenze

- Ogni commit di `main` ha un artefatto immutabile e si può tornare a una versione precedente
  senza ricostruire.
- Frontend e backend si rilasciano sempre insieme.
- Se il frontend dovrà stare su una CDN o scalare separatamente, questa decisione va sostituita.
- `Dockerfile` e script di deploy sono percorsi protetti: li cambia una persona.

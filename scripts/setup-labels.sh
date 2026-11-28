#!/usr/bin/env bash
# Creates/updates the labels used as factory state. Idempotent.
set -euo pipefail
mk() { gh label create "$1" --color "$2" --description "$3" --force; }
mk "factory:ready"        "0E8A16" "Pronta per la factory (formato verificato dal dispatcher)"
mk "factory:in-progress"  "FBCA04" "La factory ci sta lavorando"
mk "factory:pr-open"      "1D76DB" "PR aperta dalla factory, in attesa di merge umano"
mk "factory:needs-human"  "D93F0B" "Serve una decisione o un intervento umano"
mk "factory:rejected"     "6A737D" "Rifiutata dall'intake o fuori scope"
mk "factory:done"         "5319E7" "PR unita: lavoro concluso"
mk "risk:low"            "C2E0C6" "Rischio basso"
mk "risk:medium"          "FEF2C0" "Rischio medio"
mk "risk:high"            "F9D0C4" "Rischio alto"
mk "incident"             "B60205" "Problema in produzione (conta nelle metriche DORA)"
echo "Label pronte."

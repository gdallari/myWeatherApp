---
description: Trasforma un'idea in una issue pronta per la factory (criteri GIVEN/WHEN/THEN)
argument-hint: <idea in poche parole>
---
Aiutami a trasformare questa idea in una issue per la software factory: $ARGUMENTS

1. Leggi MISSION.md e FACTORY_RULES.md. Se l'idea è fuori scope dimmelo e fermati.
2. Fammi al massimo 3 domande mirate se qualcosa è ambiguo (una alla volta).
3. Se è troppo grande per una PR (> ~400 righe o più di un comportamento), proponi come dividerla.
4. Scrivi la bozza con ESATTAMENTE queste sezioni:
   ### Context
   ### Objective            (il numero dell'obiettivo di MISSION.md a cui serve; se non serve a
                            nessuno dimmelo e fermati)
   ### Acceptance criteria   (righe `AC1: GIVEN ... WHEN ... THEN ...`, ognuna testabile)
   ### Out of scope
   ### Risk hint            (low | medium | high, con una riga di motivazione)
5. Mostrami la bozza e aspetta il mio OK. Non creare la issue tu: dopo l'OK dammi il comando
   `gh issue create --title "..." --body-file -` pronto da incollare, e ricordami di aggiungere
   la label `factory:ready` quando voglio che parta.

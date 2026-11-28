# Analisi delle minacce (per le issue a rischio alto)

Si compila prima di dare `factory:ready` a una issue a rischio alto, e si allega alla issue.
Le issue a rischio alto vanno comunque a una persona (`allow_high_risk = false`).
Una pagina basta: serve a decidere i criteri di accettazione di sicurezza, non a descrivere tutto.

## 1. Cosa cambia

Quali dati, quali ingressi (endpoint, form, file, integrazioni) e quali permessi tocca la modifica.

## 2. Cosa può andare storto

| Domanda | Risposta per questa modifica |
|---|---|
| Qualcuno può fingersi un altro? (identità) | |
| Qualcuno può modificare dati che non sono suoi? (integrità) | |
| Un'azione può essere negata da chi l'ha fatta? (tracciabilità) | |
| Possono uscire dati che devono restare riservati? (riservatezza) | |
| Il servizio può essere reso indisponibile? (disponibilità) | |
| Qualcuno può ottenere più permessi del dovuto? (autorizzazione) | |

## 3. Cosa facciamo

Per ogni rischio reale: il controllo scelto e il criterio di accettazione che lo verifica
(`ACn: GIVEN … WHEN … THEN …`). Un rischio accettato si scrive con chi lo ha accettato.

## 4. Cosa resta fuori

Rischi noti non trattati in questa issue, con la issue che li tratterà.

# Decisioni: flussi dati

Collegate: [Energy-Charts](fonte-energy-charts.md), [GME](fonte-gme.md), [Gas](fonte-gas.md), [Meteo per zona](decisioni-meteo-zone.md).

- **2026-11-17** — L'utente vuole solo dati pubblici, senza credenziali e senza violare termini d'uso. Il repo contiene solo codice, mai dati (`data/` è in `.gitignore`).
- **2026-11-17** — Due flussi con lo stesso codice:
  - *Pubblico* (GitHub Actions + Pages, deploy diretto, nessun branch gh-pages): Energy-Charts zona IT-North (CC BY 4.0), etichetta "Prezzo Nord ≈ PUN"; meteo Milano; nessun gas.
  - *Locale* (PC utente, on demand): Energy-Charts 7 zone (consentito solo uso privato) → PUN stimato con pesi di domanda; file GME scaricati a mano in `data/gme/` facoltativi e prevalenti; gas TTF da yfinance.
- **2026-11-17** — Scartate: download automatico da GME (vietato dai termini, §6-bis) e API GME (l'utente non la vuole, richiede registrazione).
- **2026-11-17** — "Domani" mostra i prezzi definitivi quando l'asta è pubblicata (~13:00); la previsione parte da dopodomani. *Orari superati (vedi 2026-12-03):* il workflow gira alle 13:00 e 15:30 UTC.
- **2026-11-17** — Errore della stima rispetto al PUN ufficiale su 360 ore (3–17 nov 2026, file GME dell'utente): solo Nord 5,91 €/MWh; 7 zone pesate 0,55 €/MWh (95° percentile 38,8 contro 3,6).
- **2026-11-17** — Orizzonti: orario fino a 30 giorni; aggiunta su richiesta dell'utente una previsione a 3 mesi su medie giornaliere (storico dal 2015 per la stagionalità annuale).
- **2026-12-03** — Richiesta dell'utente: la pagina pubblica deve aggiornare il modello ogni giorno appena i dati sono disponibili. Al 2026-12-03 la pagina pubblicata era ferma al 2026-12-01: GitHub non aveva lanciato i run pianificati del 2 dicembre (13:00 e 15:30 UTC) né quello del 3 dicembre alle 13:00 UTC (workflow attivo, nessun run in elenco). Nuovo schema di `.github/workflows/daily.yml`: job `check` ogni 10 minuti, 10:02–15:52 UTC, con `pun/freshness.py` (solo libreria standard, python3 del runner); il build (dati, previsione, deploy) parte solo se serve. Regole: pagina pubblicata (`data.json`) già con i prezzi reali di domani → niente, senza chiamare Energy-Charts; prima delle 12:30 italiane → niente; prezzi di domani IT-North completi su Energy-Charts (tutte le ore del giorno, 23/25 nei cambi d'ora) → build; dalle 16:00 italiane con pagina di ieri → build con la previsione. Lancio manuale → build sempre. Indirizzo della pagina: variabile `PAGE_URL` o `https://<utente>.github.io/<repo>/`. Scelta dell'agente: i run frequenti rendono il flusso robusto anche ai run pianificati saltati da GitHub.
- **2026-12-03** — Limite noto: il giorno in cui il backtest ha più di 7 giorni il build lo rifà prima della previsione (~47 min), quindi quel giorno la pagina esce più tardi.

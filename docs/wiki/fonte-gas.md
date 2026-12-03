# Fonte: gas

Collegate: [GME](fonte-gme.md), [Flussi dati](decisioni-flussi-dati.md).

- **2026-11-17** — Nessuna fonte pubblica, giornaliera e ridistribuibile trovata per TTF o PSV (Energy-Charts non ha il gas; API commerciali; LEBA/EOSE licenza non chiara). Quindi niente gas nella pagina pubblica.
- **2026-11-17** — yfinance `TTF=F` funziona senza chiave, storico dal 2017-10-23. È uno scraper non ufficiale di Yahoo (dati ICE): solo uso personale nel flusso locale, mai su GitHub Actions.
- **2026-11-17** — TTF circa 3–6 €/MWh sotto il PSV GME nei primi giorni di novembre 2026.
- **2026-11-17** — Il gas è una covariata solo "passata" (il prezzo futuro non è noto); il meteo è "nota nel futuro".
- **2026-11-17** — Su richiesta dell'utente ("attenzione che sia in euro") `ttf_daily` legge la valuta da `history_metadata`. Quel giorno Yahoo dava `TTF=F` in **EUR** (borsa NYM): chiusura del 16 novembre 84,75 €/MWh. Se un giorno risultasse in USD, il prezzo viene diviso per `EURUSD=X` del giorno (o dell'ultimo noto); con altre valute la covariata gas viene saltata con un avviso (`to_eur`, 5 test).
- **2026-11-17** — L'utente ha chiesto futures energetici (yfinance o investing.com) e il costo della CO2 per il flusso locale. investing.com escluso: i suoi termini vietano l'estrazione automatica (vincolo "senza violazione"). Prove su Yahoo dal PC dell'utente:
  - TTF a scadenza: esistono solo i prossimi mesi quotati (`TTFZ26.NYM`, `TTFF27.NYM`, `TTFG27.NYM`; da `TTFH27` in poi vuoti) e nessun contratto scaduto (`TTFZ25`, `TTFF26` vuoti). Senza lo storico della curva forward non si può fare il backtest, quindi niente curva forward nel modello. Nessun future elettrico italiano su Yahoo.
  - CO2: `CO2.L` (SparkChange Physical Carbon EUA ETC, LSE, in EUR, dal 2021-10-18, 83,73 il 2026-11-17) segue il prezzo della quota EUA. Scartati `CARB.L` e `KRBN` (in USD, panieri globali), `KEUA` (vuoto).
  - Brent `BZ=F` disponibile ma non usato: in Italia il petrolio pesa poco sul prezzo elettrico (vedi [Orizzonti e modelli](decisioni-orizzonti.md)).
- **2026-11-17** — CO2 aggiunta come covariata "passata" come il gas, solo locale, varianti `+co2`, `+meteo+co2`, `+meteo+gas+co2` (209M solo `+meteo+gas+co2`), tenute solo se il backtest migliora. Codice: albero non committato al 2026-11-17.

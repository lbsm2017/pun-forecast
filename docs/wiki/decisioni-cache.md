# Decisioni: cache incrementale

Collegate: [Energy-Charts](fonte-energy-charts.md), [Open-Meteo](fonte-open-meteo.md), [Gas](fonte-gas.md), [Preferenze](preferenze-utente.md).

- **2026-11-17** — Richiesta dell'utente: "ad ogni make run possiamo scaricare solo i dati nuovi". Prima la cache teneva solo i periodi chiusi e a ogni lancio si riscaricava il mese in corso (prezzi, ~47 s per 7 zone) e l'anno in corso (meteo, ~25 s). Codice: albero non committato al 2026-11-17.
- **2026-11-17** — Prezzi (`sources.energy_charts`): file per mese/anno con `fetched`; si chiede solo la coda dall'ultimo giorno in cache, e nulla se la cache arriva all'ultimo giorno pubblicabile (`published_until`: domani dopo le 12:30 ora italiana, altrimenti oggi). I file senza `fetched` (vecchio formato) erano salvati solo a periodo chiuso e restano validi.
- **2026-11-17** — Meteo osservato (`covariates.city_history`): anno in corso al massimo una volta al giorno, chiedendo dagli ultimi 10 giorni in cache (l'archivio completa i giorni recenti in ritardo). Previsione meteo (`city_forecast`) e gas TTF (`ttf_daily`, solo locale, chiusure in valuta originale) in cache per un'ora; il gas poi chiede solo le ultime due settimane.
- **2026-11-17** — In console ogni fonte riporta le richieste fatte ("tutto in cache" se nessuna).

# Decisioni: orizzonti e modelli

Collegate: [Timestral](modello-timestral.md), [Backtest 2026-11-17](risultati-backtest-2026-11-17.md), [Dashboard](decisioni-dashboard.md).

- **2026-11-17** — *Il settimanale a 12 mesi è superato (vedi sotto).* L'utente ha deciso le previsioni utili e la loro risoluzione: 7 giorni orario, 30 giorni giornaliero, 3 mesi giornaliero, 12 mesi settimanale. Si usa un modello per orizzonte, ciascuno scelto dal proprio backtest (`backtest.pick`):
  - 7 giorni: backtest orario con orizzonte 7 giorni (prima 30), scelta su `mae_7`; candidati naive-week, mean-4w, Timestral 28M/209M e varianti con covariate;
  - 30 giorni e 3 mesi: un solo backtest giornaliero a 90 giorni, scelta su `mae_30` e su `mae_90` (possono uscire modelli diversi); candidati flat-28d, seasonal-ratio, Timestral 28M e, fuori da `--quick`, 209M;
  - 12 mesi: nuovo backtest settimanale (settimane lunedì-domenica complete, 52 settimane di orizzonte, emissioni ogni 4 settimane, contesto minimo 3 anni), scelta su `mae_52`; candidati flat-8w, seasonal-week, Timestral 28M e 209M.
- **2026-11-17** — Motivo, dal backtest locale completo del 2026-11-17: sulla media giornaliera a 30 giorni il modello giornaliero (Timestral 28M, 15,1 €/MWh) sbagliava meno delle medie del modello orario (209M + meteo, 18,5 €/MWh; emissioni diverse, quindi confronto indicativo).
- **2026-11-17** — Formato del backtest con `version: 2` e `models: {h7, d30, d90, w52}`; un file di versione precedente viene ignorato e il backtest rifatto (`build.load_backtest`). Codice: albero non committato al 2026-11-17.
- **2026-11-17** — Fasce F1 e F2/F3 calcolate sui 7 giorni da domani (prezzi definitivi dove ci sono), perché la previsione oraria ora arriva a 7 giorni. Decisione dell'agente, da confermare con l'utente.
- **2026-11-17** — La nota del grafico a 12 mesi non dice più "non verificata dal backtest": riporta l'errore medio settimanale del backtest a 12 mesi.

## Altri fattori valutati (2026-11-17, domanda dell'utente)

Già misurati: meteo utile (−9% di errore a 7 giorni con 28M), gas TTF passato inutile sopra il meteo. Valutazione dell'agente, non ancora misurata:

- petrolio: in Italia quasi nessun impianto a olio e contratti gas ormai poco indicizzati al petrolio; atteso nessun guadagno;
- calendario festivi (covariata nota nel futuro, dati pubblici): candidato più semplice, utile su ponti e feste;
- curva forward del gas e futures elettrici italiani: il segnale più forte per 3–12 mesi, ma senza fonte libera e senza credenziali nota;
- CO2 (EUA): incide sul costo delle centrali a gas; *superata lo stesso giorno*: trovata `CO2.L` su Yahoo e aggiunta in locale (vedi [Gas](fonte-gas.md));
- *Superata lo stesso giorno (vedi sotto): l'utente li ha voluti provare.* inflazione e tassi BCE (domanda dell'utente): muovono le azioni delle utility (valutazione, costo del debito), non il prezzo orario all'ingrosso, che segue il costo marginale di gas e CO2; l'inflazione è in buona parte conseguenza del prezzo dell'energia, non causa; dati mensili con ritardo di pubblicazione. Non aggiunti; si possono misurare se l'utente lo chiede;
- carico e produzione rinnovabile previsti (ENTSO-E, Terna): richiedono registrazione o termini da verificare; il meteo li approssima già.

## Covariate lente, classifica e CPU (2026-11-17)

- **2026-11-17** — L'utente ha fermato il backtest: si rifà una volta sola quando ci sono tutti i dati. Ha chiesto anche inflazione e tassi BCE; l'agente si aspetta zero guadagno ma li mette tra i candidati e decide il backtest (regola di `CLAUDE.md`).
- **2026-11-17** — Fonte: ECB Data Portal, pubblico e senza chiave (`pun/macro.py`): tasso sui depositi `FM/D.U2.EUR.4F.KR.DFR.LEV` (giornaliero) e inflazione armonizzata Italia `HICP/M.IT.N.000000.4D0.ANR` (mensile, dal 1988). La vecchia serie `ICP/M.IT.N.000000.4.ANR` si ferma a 2025-12 e Eurostat `prc_hicp_manr` non ha il 2026: per questo il flusso `HICP`. Il dato del mese m si considera noto dalla fine di m+1. Solo flusso locale per ora, anche se la licenza permetterebbe la pagina pubblica: il backtest su GitHub Actions resterebbe più lungo.
- **2026-11-17** — Le covariate lente (gas, CO2, `macro` = tasso + inflazione) entrano anche nei modelli giornaliero e settimanale (`forecast.timestral_slow`, `Covariates.slow`): ogni punto vede l'ultimo valore noto a min(punto, emissione). Varianti provate: `SLOW_VARIANTS` in `pun/build.py` (28M con gas, CO2, macro, gas+CO2, gas+CO2+macro). Nel modello orario `macro` non entra: in 7 giorni non cambia.
- **2026-11-17** — Classifica dei modelli per orizzonte salvata nel backtest (`ranking`) e stampata da `pun backtest` e `pun ranking` (`make ranking`), con il guadagno sulla baseline di riferimento (naive-week, seasonal-ratio, seasonal-week).
- **2026-11-17** — Richiesta dell'utente "riduci il carico sulla CPU, meno core": Timestral usa metà dei core (`forecast.threads`, `PUN_THREADS`), processo a priorità bassa; il workflow pubblico usa tutti i core (`PUN_THREADS: "0"`). Prova sui dati veri: 6 core su 12; previsione giornaliera 90 giorni con tutte le covariate lente ≈ 16 s, settimanale ≈ 3 s.

## 12 mesi giornaliero (2026-11-17)

- **2026-11-17** — Col backtest rapido (8 emissioni) a 12 mesi vinceva la baseline "media 8 settimane": in pagina una linea piatta. L'utente: "questo è terribile, usiamo 12m daily". Tolto il modello settimanale (`WEEKLY`, `run_weekly`, `weekly_mean`, `flat_8w`, `seasonal_week`); i 12 mesi vengono da un modello giornaliero a 365 giorni, scelto da un backtest giornaliero dedicato (`daily365`: 12 emissioni ogni 28 giorni, 6 con `--quick`, metrica `mae_365`, più errore per trimestre). Il grafico a 12 mesi torna sui valori giornalieri. Backtest `version: 3`.
- **2026-11-17** — A 12 mesi la media costante (`flat-28d`) resta in classifica come riferimento ma non può essere scelta (`NOT_ELIGIBLE` in `pun/build.py`): può avere l'errore più basso ma non dice nulla sulla stagione. Deroga dichiarata alla regola "vince l'errore più basso", motivata dalla richiesta dell'utente.
- **2026-11-17** — Tempi (misure dell'agente sul PC dell'utente, 6 core): una previsione oraria a 8 giorni con contesto 32.768 ore richiede 18 s con 28M, 57 s con 28M + meteo + gas + CO2, 226 s con 209M + meteo + gas + CO2 (120 s con contesto 16.384, 70 s con 8.760). Ogni covariata è una serie in più che il modello legge insieme al prezzo: il lavoro cresce con contesto × numero di serie. Prima misura per la RAM: un solo modello Timestral in memoria alla volta (`forecast._load`) e modelli del backtest raggruppati per taglia (`forecast.load_order`).
- **2026-12-03** — L'utente conferma gli orizzonti giornalieri: "30 giorni, 3 mesi e 12 mesi vanno benissimo".

## Durata del backtest locale (2026-12-03)

- **2026-12-03** — `make run` ha rifatto da solo il backtest locale (quello del 2026-11-17 aveva 16 giorni, oltre il limite di 7): dopo 123 minuti era a 286 previsioni su 312 del solo orario, con l'ultimo modello (`timestral-209m+meteo+gas+co2`) ancora da fare. L'utente: "ci sta mettendo troppo tempo". Più lento del 2026-11-17 (71 min in tutto) perché nel frattempo Timestral usa metà dei core.
- **2026-12-03** — Decisioni dell'agente: (1) nel profilo locale `pun build` non rifà più da solo un backtest esistente, lo fa solo se manca o è di una versione precedente, e avvisa quando ha più di 7 giorni (`cli.MAX_AGE`: pubblico 7, locale mai; `--max-backtest-age` per cambiare). Il profilo pubblico resta a 7 giorni: su GitHub Actions nessuno lo lancerebbe a mano. (2) Backtest con punto di ripresa: ogni modello finito si salva in `data/backtest-<profilo>.partial.json` (`build.Checkpoint`); un lancio successivo con gli stessi prezzi (stesso ultimo timestamp) salta i modelli già fatti; con prezzi nuovi riparte da zero, perché le emissioni simulate cambiano e il confronto non sarebbe alla pari. Il file si cancella a backtest finito.
- **2026-12-03** — *Decisa, vedi sotto.* Proposta da decidere con l'utente: nel backtest del 2026-11-17 `timestral-209m+meteo+gas+co2` (15,66 €/MWh a 7 giorni, 2.943 s) batteva `timestral-209m+meteo` (15,69, 2.189 s) di 0,2%, a fronte di un terzo di tempo in più; le varianti orarie 28M con gas o CO2 non battevano 28M + meteo. Toglierle dai candidati orari accorcerebbe molto il backtest locale.
- **2026-12-03** — Dopo la tabella del [backtest locale del 2026-12-03](risultati-backtest-2026-12-03.md) l'utente ha approvato la proposta ("usa proposta"): candidati orari solo 28M, 28M + meteo, 209M, 209M + meteo e le due baseline (`HOURLY_CANDIDATES` in `pun/build.py`); giornaliero invariato, scelta automatica. Deroga dichiarata alla regola "vince l'errore più basso": 209M + meteo + gas + CO2 aveva 16,79 €/MWh contro 16,83 (−0,2%, nel rumore) ed è tolto per il tempo. Un backtest salvato con i vecchi candidati non va rifatto: `load_backtest` tiene solo i candidati attuali e risceglie il modello orario (in pagina locale ora 209M + meteo).

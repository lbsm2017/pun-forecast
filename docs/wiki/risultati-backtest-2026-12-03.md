# Risultati: backtest locale del 2026-12-03

Collegate: [Backtest 2026-11-17](risultati-backtest-2026-11-17.md), [Orizzonti e modelli](decisioni-orizzonti.md), [Timestral](modello-timestral.md).

Backtest completo del profilo locale (PUN ufficiale GME + stima 7 zone), rifatto da `make run` il 2026-12-03 e finito alle 19:21; da `data/backtest-local.json`. Metà dei core (6 su 12). Errori in €/MWh (1 €/MWh = 0,001 €/kWh). Tempo = secondi per una previsione (totale del backtest / numero di emissioni). Con 26 emissioni (12 a 12 mesi) differenze sotto il 2–3% non sono affidabili: il backtest non salva gli errori per emissione, quindi non c'è un intervallo di confidenza.

## 7 giorni orario (26 emissioni settimanali; riferimento: settimana precedente)
| Modello | MAE 1° g | MAE 7 gg | vs riferimento | Copertura 90% | Ore economiche giuste | s/previsione |
|---|---|---|---|---|---|---|
| Timestral 209M + meteo + gas + CO2 (scelto) | 14,1 | 16,79 | −28,8% | 0,89 | 0,88 | 167 |
| Timestral 209M + meteo | 14,2 | 16,83 | −28,6% | 0,89 | 0,88 | 127 |
| Timestral 28M + meteo | 15,1 | 18,01 | −23,7% | 0,89 | 0,85 | 26 |
| Timestral 28M + meteo + gas | 15,0 | 18,02 | −23,6% | 0,89 | 0,85 | 26 |
| Timestral 28M + meteo + CO2 | 15,1 | 18,06 | −23,4% | 0,89 | 0,85 | 26 |
| Timestral 28M + meteo + gas + CO2 | 15,0 | 18,07 | −23,4% | 0,89 | 0,85 | 30 |
| Timestral 209M | 14,8 | 18,39 | −22,0% | 0,89 | 0,86 | 13 |
| Timestral 28M + gas | 15,5 | 19,01 | −19,4% | 0,89 | 0,84 | 18 |
| Timestral 28M | 15,8 | 19,23 | −18,5% | 0,88 | 0,83 | 2 |
| Timestral 28M + CO2 | 15,6 | 19,31 | −18,2% | 0,88 | 0,84 | 10 |
| settimana precedente | 24,8 | 23,59 | — | 0,87 | 0,83 | 0 |
| media 4 settimane | 25,3 | 24,53 | +4,0% | 0,64 | 0,85 | 0 |

Durata della parte oraria: 192 min (contro 71 min per l'intero backtest del 2026-11-17 con tutti i core).

## 30 giorni e 3 mesi giornaliero (24 emissioni ogni 14 giorni; riferimento: profilo stagionale)
| Modello | MAE 30 gg | MAE 90 gg | Copertura 90% |
|---|---|---|---|
| Timestral 28M + gas (scelto a 30 gg) | 13,59 | 21,46 | 0,94 |
| Timestral 28M + gas + CO2 | 13,97 | 21,92 | 0,96 |
| Timestral 28M | 14,05 | 21,66 | 0,94 |
| Timestral 28M + gas + CO2 + tassi e inflazione | 14,05 | 21,26 | 0,94 |
| Timestral 28M + tassi e inflazione (scelto a 3 mesi) | 14,07 | 21,21 | 0,93 |
| Timestral 28M + CO2 | 14,25 | 21,76 | 0,95 |
| Timestral 209M | 14,29 | 22,03 | 0,94 |
| profilo stagionale | 17,86 | 24,58 | 0,86 |
| media 28 giorni | 19,53 | 27,93 | 0,70 |

Ogni previsione giornaliera richiede da 0,2 a 1,3 s.

## 12 mesi giornaliero (12 emissioni ogni 28 giorni)
| Modello | MAE 365 gg | Copertura 90% |
|---|---|---|
| Timestral 28M + gas (scelto) | 25,34 | 0,97 |
| Timestral 28M + gas + CO2 | 26,22 | 0,98 |
| media 28 giorni (solo riferimento, non sceglibile) | 27,20 | 0,75 |
| Timestral 28M | 27,85 | 0,94 |
| Timestral 28M + gas + CO2 + tassi e inflazione | 27,95 | 0,97 |
| Timestral 28M + CO2 | 28,15 | 0,97 |
| Timestral 28M + tassi e inflazione | 28,42 | 0,94 |
| Timestral 209M | 28,60 | 0,95 |
| profilo stagionale | 31,81 | 0,92 |

## Lettura dell'agente (2026-12-03)
- Orario: il meteo è la covariata che conta (28M −6,4%, 209M −8,5%). Gas e CO2 sopra il meteo cambiano l'errore dello 0,1–0,4%, dentro il rumore, e costano tempo: 209M + meteo + gas + CO2 è più lento del 31% rispetto a 209M + meteo per lo 0,2% di errore in meno.
- 209M + meteo sbaglia il 6,5% meno di 28M + meteo, ma è 5 volte più lento (127 s contro 26 s a previsione). Nella pagina di ogni giorno è una sola previsione: il costo pesa solo nel backtest.
- Giornaliero: 209M è peggio di 28M su tutti gli orizzonti. Le differenze tra le varianti 28M a 30 giorni e 3 mesi sono del 2–4%, al limite del rumore; a 12 mesi il gas toglie il 9% di errore (12 emissioni: indicativo). Le bande giornaliere coprono il 93–98%: più larghe del necessario.
- Proposta all'utente, approvata il 2026-12-03 (vedi [Orizzonti e modelli](decisioni-orizzonti.md)): tenere come candidati orari solo 28M, 28M + meteo, 209M, 209M + meteo (più le baseline). La parte oraria del backtest locale passerebbe da 192 a circa 73 minuti; il modello in pagina diventerebbe 209M + meteo, lo stesso della pagina pubblica. Giornaliero invariato: costa pochi secondi.

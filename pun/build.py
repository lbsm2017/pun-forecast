"""Costruisce data.json e la pagina HTML per un profilo (pubblico o locale)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from . import backtest as B
from . import console as K
from . import covariates as C
from . import forecast as F
from . import macro as M
from . import solar as SO
from . import sources as S

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "web" / "index.html"
HOURLY_START = date(2023, 1, 1)   # contesto orario (prima c'è la crisi 2022)
DAILY_START = date(2015, 1, 1)    # contesto giornaliero: più anni per la stagionalità
BT_VERSION = 3  # 2026-11-17: un modello per orizzonte (7 giorni orario; 30 giorni, 3 mesi e 12 mesi giornaliero)
# orizzonte → (backtest, metrica di scelta); modello di riserva se il backtest manca
HORIZONS = {"h7": ("hourly", "mae_7"), "d30": ("daily", "mae_30"), "d90": ("daily", "mae_90"),
            "d365": ("daily365", "mae_365")}
# a 12 mesi una media costante può vincere sull'errore ma non dice nulla sulla stagione:
# resta in classifica come riferimento, non si sceglie (richiesta dell'utente, 2026-11-17)
NOT_ELIGIBLE = {"d365": {"flat-28d"}}
DEFAULT_MODELS = {"h7": "timestral-28m", "d30": "timestral-28m", "d90": "timestral-28m", "d365": "timestral-28m"}
HOURLY_DAYS = 8  # previsione oraria: copre sempre fino a oggi+7, anche senza i prezzi di domani
# varianti con covariate provate nel backtest orario (solo quelle con dati disponibili).
# 2026-12-03, decisione dell'utente: nell'orario solo il meteo. Gas e CO2 sopra il meteo
# cambiavano l'errore a 7 giorni dello 0,1-0,4% (rumore) e allungavano il backtest locale
# da ~73 a 192 minuti (docs/wiki/risultati-backtest-2026-12-03.md)
COV_VARIANTS = ["timestral-28m+meteo"]
COV_VARIANTS_FULL = ["timestral-209m+meteo"]  # lente: non con --quick
# tutti i candidati orari: un backtest salvato prima con altri modelli si rilegge solo su questi
HOURLY_CANDIDATES = ["naive-week", "mean-4w", "timestral-28m", "timestral-209m"] + COV_VARIANTS + COV_VARIANTS_FULL
# giornaliero e settimanale: covariate lente, solo locale; veloci, si provano anche con --quick
SLOW_VARIANTS = ["timestral-28m+gas", "timestral-28m+co2", "timestral-28m+macro", "timestral-28m+gas+co2",
                 "timestral-28m+gas+co2+macro"]
COV_ATTRIBUTION = {"macro": M.ATTRIBUTION,
                   "meteo": "Meteo: Open-Meteo.com (CC BY 4.0)",
                   "gas": "Gas TTF: Yahoo Finance (uso personale)",
                   "co2": "CO2: SparkChange Physical Carbon EUA ETC, Yahoo Finance (uso personale)"}


@dataclass
class Profile:
    name: str
    zones: dict[str, float]
    label: str
    attribution: list[str]
    out_dir: Path
    gme_dir: Path | None = None
    solar_config: Path | None = None  # "Rete o sole?": solo profilo locale
    extra: dict = field(default_factory=dict)


def profile(name: str, data_dir: Path, out: Path | None = None) -> Profile:
    if name == "public":
        return Profile(
            name="public",
            zones={"IT-North": 1.0},
            label="Prezzo Nord ≈ PUN",
            attribution=["Prezzi: Energy-Charts / Fraunhofer ISE (CC BY 4.0), zona Nord"],
            out_dir=out or ROOT / "site",
        )
    if name == "local":
        return Profile(
            name="local",
            zones=S.ZONE_WEIGHTS,
            label="PUN stimato (7 zone)",
            attribution=["Prezzi zonali: Energy-Charts / Fraunhofer ISE (uso privato)",
                         "Fonte PUN ufficiale: Gestore dei Mercati Energetici S.p.A."],
            out_dir=out or data_dir / "out",
            gme_dir=data_dir / "gme",
            solar_config=data_dir / "impianto.toml",
        )
    raise ValueError(f"profilo sconosciuto: {name}")


# ------------------------------------------------------------- calendario F1

def _easter(y: int) -> date:
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(y, month, day + 1)


def holidays_it(y: int) -> set[date]:
    fixed = [(1, 1), (1, 6), (4, 25), (5, 1), (6, 2), (8, 15), (11, 1), (12, 8), (12, 25), (12, 26)]
    return {date(y, m, d) for m, d in fixed} | {_easter(y) + timedelta(days=1)}


def is_f1(ts: pd.Timestamp) -> bool:
    """F1: lunedì-venerdì 8-19, festivi esclusi. Tutto il resto è F2/F3."""
    d = ts.date()
    return ts.weekday() < 5 and 8 <= ts.hour < 19 and d not in holidays_it(d.year)


# ---------------------------------------------------------------- helpers

def kwh(x):
    """€/MWh → €/kWh, arrotondato a 4 decimali (la pagina ne mostra 3)."""
    if isinstance(x, (list, tuple, np.ndarray, pd.Series)):
        return [round(float(v) / 1000, 4) for v in x]
    return round(float(x) / 1000, 4)


def windows(hours: list[int]) -> list[list[int]]:
    """Ore (0-23) → finestre contigue [inizio, fine) es. [[0, 5], [21, 24]]."""
    out: list[list[int]] = []
    for h in sorted(set(hours)):  # set: nel giorno di 25 ore l'ora 02 compare due volte
        if out and out[-1][1] == h:
            out[-1][1] = h + 1
        else:
            out.append([h, h + 1])
    return out


def day_block(values: pd.Series, kind: str, band: pd.DataFrame | None = None) -> dict:
    v = values.to_numpy()
    order = np.argsort(v)
    block = {
        "date": values.index[0].date().isoformat(),
        "kind": kind,
        "hours": kwh(v),
        # etichette dai timestamp reali: nei giorni di 23/25 ore l'indice non coincide con l'ora
        "labels": [f"{t.hour:02d}" for t in values.index],
        "mean": kwh(v.mean()),
        "cheap": windows([values.index[i].hour for i in order[:6]]),
        "dear": windows([values.index[i].hour for i in order[-6:]]),
        "min": {"v": kwh(v[order[0]]), "h": values.index[order[0]].hour},
        "max": {"v": kwh(v[order[-1]]), "h": values.index[order[-1]].hour},
    }
    if band is not None:
        b = band.loc[values.index]
        block["q05"], block["q95"] = kwh(b["q05"]), kwh(b["q95"])
        block["min"]["band"] = [kwh(b["q05"].iloc[order[0]]), kwh(b["q95"].iloc[order[0]])]
        block["max"]["band"] = [kwh(b["q05"].iloc[order[-1]]), kwh(b["q95"].iloc[order[-1]])]
    return block


# ------------------------------------------------------------------ dati

def load_prices(p: Profile, cache: Path, start: date, progress=None) -> tuple[pd.Series, str]:
    """Prezzi orari €/MWh del profilo e etichetta della fonte.

    `progress(fatti, totale, dettaglio)`: una tacca per zona (e una per i file GME).
    Le zone si scaricano una dopo l'altra: Energy-Charts limita il traffico."""
    end = date.today() + timedelta(days=1)
    gme = bool(p.gme_dir and p.gme_dir.exists())
    total = len(p.zones) + gme
    tick = progress or (lambda *a: None)
    s = S.weighted_pun(start, end, cache, p.zones, progress=lambda i, n, z: tick(i, total, z))
    label = p.label
    if gme:
        tick(len(p.zones), total, "file GME")
        g = S.gme_pun(p.gme_dir)
        g = g[g.index >= pd.Timestamp(start, tz=S.TZ)]
        if len(g):
            s = g.combine_first(s)  # il PUN ufficiale prevale dove c'è
            label = gme_label(g.index, s.index)
    tick(total, total, "")
    return s.sort_index(), label


def gme_label(gme_idx: pd.DatetimeIndex, all_idx: pd.DatetimeIndex, days: int = 90) -> str:
    """"PUN ufficiale GME" solo se i file GME coprono tutto il periodo mostrato in pagina
    (ultimi `days` giorni di storico fino all'ultima ora); altrimenti la fonte è mista."""
    end = all_idx.max()
    if gme_idx.max() >= end and gme_idx.min() <= end - pd.Timedelta(days=days):
        return "PUN ufficiale GME"
    return "PUN ufficiale GME + stima 7 zone"


def load_backtest(path: Path) -> dict | None:
    """Ultimo backtest, o None se manca o è di una versione precedente (va rifatto).

    Se contiene modelli orari non più candidati (backtest fatto prima del 2026-12-03),
    si tengono solo i candidati attuali e il modello orario si risceglie tra questi:
    non serve rifare il backtest."""
    if path.exists():
        bt = json.loads(path.read_text(encoding="utf-8"))
        if bt.get("version") == BT_VERSION:
            return only_candidates(bt)
    return None


def only_candidates(bt: dict) -> dict:
    hourly = bt.get("hourly") or {}
    keep = {m: r for m, r in hourly.items() if m in HOURLY_CANDIDATES}
    if keep and len(keep) < len(hourly):
        bt = dict(bt, hourly=keep)
        bt["models"] = dict(bt["models"], h7=B.pick(keep, HORIZONS["h7"][1]))
        bt["ranking"] = ranking(bt)
    return bt


def load_covariates(p: Profile, cache: Path, weather: bool = True, market: bool = False,
                    backtest: bool = False) -> C.Covariates | None:
    """Scarica le covariate richieste; se una fonte fallisce si prosegue senza (con avviso).

    backtest=True: solo meteo osservato (usato come previsione perfetta per 16 giorni);
    altrimenti osservato + previsione Open-Meteo, emissione = adesso.
    """
    wx = load_weather(p, cache, forecast=not backtest) if weather else None
    return make_covariates(wx, load_market(p, cache) if market else None, backtest)


def load_weather(p: Profile, cache: Path, forecast: bool = True, progress=None) -> pd.DataFrame | None:
    try:
        return C.zone_weather(p.zones, cache_dir=cache, forecast=forecast, progress=progress)
    except Exception as e:  # noqa: BLE001 - rete, formato, limiti: si va avanti senza meteo
        C.warn(f"meteo Open-Meteo non disponibile ({e})")
        return None


def load_market(p: Profile, cache: Path | None = None) -> dict | None:
    """Gas TTF (€/MWh) e CO2 EUA (€/t), solo profilo locale (yfinance: uso personale)."""
    if p.name != "local":
        return None
    start = HOURLY_START - timedelta(days=60)
    return {"gas": C.ttf_daily(start, cache), "co2": C.co2_daily(start, cache)}


def load_macro(p: Profile, cache: Path | None = None) -> pd.DataFrame | None:
    """Tasso BCE sui depositi e inflazione Italia (BCE), solo profilo locale per ora."""
    if p.name != "local":
        return None
    try:
        return M.macro(cache)
    except Exception as e:  # noqa: BLE001 - rete o formato: si va avanti senza
        C.warn(f"tassi e inflazione BCE non disponibili ({e})")
        return None


def make_covariates(wx, market: dict | None, backtest: bool = False, macro=None) -> C.Covariates | None:
    market = market or {}
    g, co2 = market.get("gas"), market.get("co2")
    if wx is None and g is None and co2 is None and macro is None:
        return None
    return C.Covariates(weather=wx, gas=g, co2=co2, macro=macro,
                        weather_known_days=C.FORECAST_DAYS if backtest else None,
                        issue=None if backtest else pd.Timestamp.now(tz=S.TZ))


def fetch_inputs(p: Profile, cache: Path, con: K.Console, weather: bool, market: bool,
                 forecast_weather: bool = True, pv_cfg=None) -> dict:
    """Scarica in parallelo le fonti indipendenti (siti diversi, nessun carico in più su
    ciascuno): prezzi, meteo, gas e CO2, produzione fotovoltaica. Solo i prezzi sono indispensabili."""
    n_city = len({C.ZONE_CITY[z] for z in p.zones})
    ec, om, yf = _counted(lambda: S.CALLS), _counted(lambda: C.CALLS["open-meteo"]), _counted(lambda: C.CALLS["yfinance"])
    jobs = [K.Job("prices", f"Prezzi energia · {len(p.zones)} zon{'a' if len(p.zones) == 1 else 'e'}",
                  ec(lambda t: load_prices(p, cache, DAILY_START, progress=t.update)),
                  required=True, summary=lambda r: f"{r[1]} · fino al {_dm(r[0].index[-1])} · {ec.text()}")]
    if weather:
        jobs.append(K.Job("weather", f"Meteo · {n_city} città",
                          om(lambda t: load_weather(p, cache, forecast_weather, progress=t.update)),
                          summary=lambda w: "Open-Meteo" + (" · previsione 16 giorni" if forecast_weather else "")
                                            + f" · {om.text()}"))
    if market and p.name == "local":
        ecb = _counted(lambda: M.CALLS)
        jobs.append(K.Job("market", "Gas TTF e CO2", yf(lambda t: load_market(p, cache)),
                          summary=lambda m: _market_text(m) + f" · {yf.text()}"))
        jobs.append(K.Job("macro", "BCE · tassi e inflazione", ecb(lambda t: load_macro(p, cache)),
                          summary=lambda m: _macro_text(m) + f" · {ecb.text()}"))
    if pv_cfg is not None:
        jobs.append(K.Job("pv", "Produzione fotovoltaica", lambda t: load_pv(pv_cfg, cache),
                          summary=lambda pv: f"{_it(_pv_day(pv, 1), 1)} kWh previsti domani"))
    return con.run(jobs)


def _market_text(m: dict | None) -> str:
    parts = []
    for k, unit in (("gas", "€/MWh"), ("co2", "€/t")):
        s = (m or {}).get(k)
        if s is not None and len(s):
            parts.append(f"{'gas' if k == 'gas' else 'CO2'} {_it(s.iloc[-1], 2)} {unit} ({_dm(s.index[-1])})")
    return " · ".join(parts) or "non disponibili"


def _macro_text(m: pd.DataFrame | None) -> str:
    if m is None or m.empty:
        return "non disponibili"
    last = m.iloc[-1]
    return f"tasso sui depositi {_it(last['dfr'], 2)}% · inflazione Italia {_it(last['hicp'], 1)}%"


class _counted:
    """Conta le richieste di rete fatte da un job (per dire in console se tutto veniva dalla cache)."""

    def __init__(self, read):
        self.read, self.n = read, 0

    def __call__(self, fn):
        def run(t):
            n0 = self.read()
            try:
                return fn(t)
            finally:
                self.n = self.read() - n0
        return run

    def text(self) -> str:
        return "tutto in cache" if self.n == 0 else f"{self.n} richiest{'a' if self.n == 1 else 'e'}"


def _it(x: float, nd: int) -> str:
    return f"{x:,.{nd}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def _dm(ts) -> str:
    months = "gen feb mar apr mag giu lug ago set ott nov dic".split()
    return f"{ts.day} {months[ts.month - 1]}"


def _pv_day(pv: pd.DataFrame, k: int) -> float:
    d = date.today() + timedelta(days=k)
    return float(pv["pv_kwh"][pv.index.date == d].sum())


def run_backtest(p: Profile, cache: Path, path: Path, quick: bool = False,
                 con: K.Console | None = None) -> dict:
    con = con or K.get()
    con.step("Dati per il backtest")
    got = fetch_inputs(p, cache, con, weather=True, market=p.name == "local", forecast_weather=False)
    longrun, _ = got["prices"]
    hourly = longrun[longrun.index >= pd.Timestamp(HOURLY_START, tz=S.TZ)]
    daily = B.daily_mean(longrun)
    n_h, n_d, n_y = (8, 8, 6) if quick else (26, 24, 12)
    big = [] if quick else ["timestral-209m"]
    h_models = ["naive-week", "mean-4w", "timestral-28m"] + big
    d_models = ["flat-28d", "seasonal-ratio", "timestral-28m"] + big
    cov = make_covariates(got.get("weather"), got.get("market"), backtest=True, macro=got.get("macro"))
    regs = {"hourly": F.hourly_models(cov), "daily": F.daily_models(cov)}

    def add(models: list[str], kind: str, variants: list[str]) -> list[str]:
        wanted = [m for m in variants if p.name == "local" or not F.split_name(m)[1] & F.MARKET_TAGS]
        skipped = [m for m in wanted if m not in regs[kind]]
        if skipped:
            C.warn(f"varianti senza dati, saltate: {', '.join(skipped)}")
        return models + [m for m in wanted if m in regs[kind]]

    h_models = add(h_models, "hourly", COV_VARIANTS + ([] if quick else COV_VARIANTS_FULL))
    d_models = add(d_models, "daily", SLOW_VARIANTS)
    # raggruppati per taglia: un solo modello Timestral in memoria, caricato una volta per orizzonte
    h_models, d_models = (sorted(ms, key=F.load_order) for ms in (h_models, d_models))

    con.step("Backtest" + (" rapido" if quick else ""))
    # punto di ripresa: ogni modello finito si salva subito; se il backtest si interrompe,
    # il lancio successivo sugli stessi dati riparte dai modelli mancanti
    ck = Checkpoint(path.with_name(path.stem + ".partial.json"),
                    {"version": BT_VERSION, "quick": quick, "prices_until": longrun.index[-1].isoformat()})
    if ck.n:
        con.warn(f"riprendo il backtest interrotto: {ck.n} risultati già pronti")
    # in fila: Timestral usa già i core che gli lasciamo (forecast.threads)
    r = con.run([
        K.Job("hourly", f"7 giorni orario · {len(h_models)} modelli",
              lambda t: B.run_hourly(hourly, h_models, n_origins=n_h, registry=regs["hourly"], progress=t.update,
                                     **ck.hooks("hourly")),
              required=True, summary=lambda h: f"migliore: {model_name(B.pick(h, 'mae_7'))}"),
        K.Job("daily", f"30 giorni e 3 mesi giornaliero · {len(d_models)} modelli",
              lambda t: B.run_daily(daily, d_models, n_origins=n_d, progress=t.update, registry=regs["daily"],
                                    **ck.hooks("daily")),
              required=True, summary=lambda d: f"migliori: {model_name(B.pick(d, 'mae_30'))} · "
                                               f"{model_name(B.pick(d, 'mae_90'))}"),
        # 12 mesi: emissioni ogni 28 giorni, meno numerose (ogni previsione copre un anno)
        K.Job("daily365", f"12 mesi giornaliero · {len(d_models)} modelli",
              lambda t: B.run_daily(daily, d_models, n_origins=n_y, step_days=28, horizon=365,
                                    progress=t.update, registry=regs["daily"], **ck.hooks("daily365")),
              required=True, summary=lambda y: "migliore: " + model_name(
                  B.pick(y, "mae_365", NOT_ELIGIBLE["d365"]))),
    ], parallel=False)
    res = {"version": BT_VERSION, "as_of": date.today().isoformat(), "quick": quick,
           "hourly": r["hourly"], "daily": r["daily"], "daily365": r["daily365"]}
    res["models"] = {h: B.pick(res[kind], metric, NOT_ELIGIBLE.get(h, ()))
                     for h, (kind, metric) in HORIZONS.items()}
    res["ranking"] = ranking(res)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(res, indent=2), encoding="utf-8")
    ck.clear()
    return res


class Checkpoint:
    """Risultati parziali del backtest, modello per modello, in un file accanto al backtest.

    Valgono solo per gli stessi dati e le stesse impostazioni (`key`): con prezzi nuovi
    le emissioni simulate cambiano e il confronto tra modelli non sarebbe più alla pari."""

    def __init__(self, path: Path, key: dict):
        self.path, self.key = path, key
        self.parts: dict = {"hourly": {}, "daily": {}, "daily365": {}}
        if path.exists():
            try:
                old = json.loads(path.read_text(encoding="utf-8"))
                if old.get("key") == key:
                    self.parts.update(old["parts"])
            except (ValueError, KeyError, OSError):
                pass  # file rovinato: si riparte da zero

    @property
    def n(self) -> int:
        return sum(len(v) for v in self.parts.values())

    def hooks(self, kind: str) -> dict:
        """Argomenti `done` e `on_model` per run_hourly / run_daily."""
        def save(name: str, res: dict) -> None:
            self.parts[kind][name] = res
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"key": self.key, "parts": self.parts}), encoding="utf-8")
            tmp.replace(self.path)
        return {"done": dict(self.parts[kind]), "on_model": save}

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


# baseline di riferimento per ogni orizzonte (per dire di quanto migliora ciascun modello)
REFERENCE = {"h7": "naive-week", "d30": "seasonal-ratio", "d90": "seasonal-ratio", "d365": "seasonal-ratio"}


def ranking(res: dict) -> dict:
    """Classifica dei modelli per ogni orizzonte, dal migliore: errore (€/MWh), copertura
    dell'intervallo 90% e guadagno rispetto alla baseline di riferimento (positivo = meglio)."""
    out = {}
    for h, (kind, metric) in HORIZONS.items():
        rows = res[kind]
        ref = rows.get(REFERENCE[h], {}).get(metric)
        out[h] = [{"model": m, metric: round(r[metric], 2), "coverage90": round(r["coverage90"], 3),
                   "vs_ref": round(1 - r[metric] / ref, 3) if ref else None, "seconds": r.get("seconds"),
                   "eligible": m not in NOT_ELIGIBLE.get(h, ())}
                  for m, r in sorted(rows.items(), key=lambda kv: kv[1][metric])]
    return out


def reliability(bt: dict | None, used: str | None = None) -> dict | None:
    """Risultati del backtest per il modello orario effettivamente usato (`used`).

    Se build() è tornato al modello base perché le covariate mancavano, si riportano le
    cifre di quel modello (se è nel backtest), non quelle del modello scelto dal backtest.
    model: modello usato; figures_of: modello a cui si riferiscono le cifre; picked: scelta del backtest."""
    if not bt:
        return None
    models = bt["models"]
    picked = models["h7"]
    used = used or picked
    hm = used if used in bt["hourly"] else picked
    m, base = bt["hourly"][hm], bt["hourly"]["naive-week"]
    d30, d90, y = bt["daily"][models["d30"]], bt["daily"][models["d90"]], bt["daily365"][models["d365"]]
    return {
        "as_of": bt["as_of"],
        "model": used,
        "figures_of": hm,
        "picked": picked,  # diverso da model se oggi le covariate non erano disponibili
        "models": models | {"h7": used},
        "is_baseline": used in F.BASELINES,
        "hit6": m["hit6"],
        "coverage90": m["coverage90"],
        "mae_1": kwh(m["mae_1"]),
        "mae_7": kwh(m["mae_7"]),
        "gain_vs_naive": round(1 - m["mae_7"] / base["mae_7"], 3),
        "n": int(m["n"]),
        "mae_30_daily": kwh(d30["mae_30"]),
        "month_mae": kwh([d90[f"month{i}_mae"] for i in (1, 2, 3)]),
        "coverage90_daily": d90["coverage90"],
        "n_daily": int(d90["n"]),
        "mae_365_daily": kwh(y["mae_365"]),
        "quarter_mae": kwh([y[f"quarter{i}_mae"] for i in (1, 2, 3, 4)]),
        "coverage90_365": y["coverage90"],
        "n_365": int(y["n"]),
    }


# ------------------------------------------------------------------ build

def build(p: Profile, cache: Path, backtest_path: Path, con: K.Console | None = None) -> dict:
    con = con or K.get()
    bt = load_backtest(backtest_path)
    models = dict(bt["models"]) if bt else dict(DEFAULT_MODELS)
    tags = frozenset().union(*(F.split_name(m)[1] for m in models.values()))
    pv_cfg = load_solar_config(p)

    # 1) dati: fonti indipendenti in parallelo. Il meteo solo se un modello lo usa; gas, CO2,
    # tassi e inflazione sempre nel profilo locale (si vedono in console), nei modelli solo se servono
    con.step("Dati")
    got = fetch_inputs(p, cache, con, weather="meteo" in tags, market=p.name == "local", pv_cfg=pv_cfg)
    prices, label = got["prices"]
    hourly = B.regular_hourly(prices[prices.index >= pd.Timestamp(HOURLY_START, tz=S.TZ)])
    now = pd.Timestamp.now(tz=S.TZ)
    today = now.date()

    # ultimo giorno completo di prezzi reali (domani, se l'asta è già pubblicata)
    complete = hourly.groupby(hourly.index.date).size()
    last_day = max(d for d, n in complete.items() if n >= 23)
    hourly = hourly[hourly.index.date <= last_day]

    # se le covariate di un modello mancano, per quell'orizzonte si torna al modello base
    cov = make_covariates(got.get("weather"), got.get("market"), macro=got.get("macro")) if tags else None
    daily_regs = F.daily_models(cov)
    regs = {"h7": F.hourly_models(cov), "d30": daily_regs, "d90": daily_regs, "d365": daily_regs}
    for k, m in models.items():
        if m not in regs[k]:
            base = F.split_name(m)[0]
            C.warn(f"covariate per {m} non disponibili: uso {base}")
            models[k] = base
    used = frozenset().union(*(F.split_name(m)[1] for m in models.values()))
    cov_credits = [COV_ATTRIBUTION[k] for k in F.TAGS if k in used]
    h_model = models["h7"]
    registry = regs["h7"]
    daily_real = B.daily_mean(prices[prices.index.date <= last_day])

    # 2) previsioni, un modello per orizzonte, in fila: Timestral usa già tutti i core della CPU
    con.step("Previsione")
    d30_m, d90_m, y_m = models["d30"], models["d90"], models["d365"]
    jobs = [K.Job("hourly", f"7 giorni orario · {model_name(h_model)}",
                  lambda t: registry[h_model](hourly, HOURLY_DAYS * 24), required=True)]
    if d30_m == d90_m:
        jobs.append(K.Job("d90", f"30 giorni e 3 mesi giornaliero · {model_name(d90_m)}",
                          lambda t: regs["d90"][d90_m](daily_real, 90), required=True))
    else:
        jobs += [K.Job("d30", f"30 giorni giornaliero · {model_name(d30_m)}",
                       lambda t: regs["d30"][d30_m](daily_real, 30), required=True),
                 K.Job("d90", f"3 mesi giornaliero · {model_name(d90_m)}",
                       lambda t: regs["d90"][d90_m](daily_real, 90), required=True)]
    jobs.append(K.Job("d365", f"12 mesi giornaliero · {model_name(y_m)}",
                      lambda t: regs["d365"][y_m](daily_real, 365), required=True))
    fc = con.run(jobs, parallel=False)
    fc_h, fc_d, fc_y = fc["hourly"], fc["d90"], fc["d365"]
    fc_30 = fc.get("d30", fc_d).iloc[:30]

    def hours_of(d: date, frame):
        return frame[frame.index.date == d]

    tomorrow, after = today + timedelta(days=1), today + timedelta(days=2)
    blocks = {}
    for key, d in (("tomorrow", tomorrow), ("day_after", after)):
        real = hours_of(d, hourly)
        if len(real) >= 23:
            blocks[key] = day_block(real, "actual")
        else:
            f = hours_of(d, fc_h)
            blocks[key] = day_block(f["q50"], "forecast", f)

    # 7 giorni da domani: reale se c'è, altrimenti previsione oraria
    week = []
    for i in range(1, 8):
        d = today + timedelta(days=i)
        real = hours_of(d, hourly)
        if len(real) >= 23:
            v, kind = real, "actual"
        else:
            v, kind = hours_of(d, fc_h)["q50"], "forecast"
        week.append({"date": d.isoformat(), "kind": kind, "mean": kwh(v.mean()),
                     "min": kwh(v.min()), "max": kwh(v.max())})

    # 30 giorni, 3 mesi e 12 mesi: medie giornaliere
    def rows(frame):
        return [{"d": d.date().isoformat(), "q05": kwh(r.q05), "q50": kwh(r.q50), "q95": kwh(r.q95)}
                for d, r in frame.iterrows()]

    f30, f90, f365 = rows(fc_30), rows(fc_d), rows(fc_y)
    months = []
    for i in range(3):
        blk = fc_d.iloc[i * 30:(i + 1) * 30]
        months.append({"from": blk.index[0].date().isoformat(), "to": blk.index[-1].date().isoformat(),
                       "q05": kwh(blk.q05.mean()), "q50": kwh(blk.q50.mean()), "q95": kwh(blk.q95.mean())})

    hist = daily_real[daily_real.index.date <= min(last_day, today)].iloc[-365:]
    history = [{"d": d.date().isoformat(), "v": kwh(v)} for d, v in hist.items()]

    # grafico 7 giorni: prezzi orari reali degli ultimi 3 giorni + previsione fino a oggi+7
    recent = hourly[hourly.index.date >= today - timedelta(days=3)]
    ahead = fc_h[fc_h.index.date <= today + timedelta(days=7)]
    # fasce F1 e F2/F3 sui 7 giorni da domani: prezzi reali dove ci sono, altrimenti previsione
    real7 = hourly[(hourly.index.date > today) & (hourly.index.date <= today + timedelta(days=7))]
    f7 = pd.concat([pd.DataFrame({"q05": real7, "q50": real7, "q95": real7}),
                    ahead[ahead.index > (real7.index[-1] if len(real7) else hourly.index[-1])]])
    hourly7 = {
        "actual": [{"t": t.isoformat(), "v": kwh(v)} for t, v in recent.items()],
        "forecast": [{"t": t.isoformat(), "q05": kwh(r.q05), "q50": kwh(r.q50), "q95": kwh(r.q95)}
                     for t, r in ahead.iterrows()],
    }
    today_real = hours_of(today, hourly)
    today_mean = kwh(today_real.mean()) if len(today_real) else history[-1]["v"]

    mask = np.array([is_f1(t) for t in f7.index])
    fasce = {
        "F1": {k: kwh(f7.loc[mask, k].mean()) for k in ("q05", "q50", "q95")},
        "F23": {k: kwh(f7.loc[~mask, k].mean()) for k in ("q05", "q50", "q95")},
    }

    data = {
        "title": "Previsione PUN",
        "profile": p.name,
        "generated_at": now.isoformat(timespec="minutes"),
        "today": today.isoformat(),
        "source_label": label,
        "attribution": p.attribution + cov_credits + ["Previsione: Timestral (Mistral AI)"],
        "today_mean": today_mean,
        "history": history,
        "forecast30": f30,
        "forecast90": f90,
        "forecast365": f365,
        "hourly7": hourly7,
        "months": months,
        "tomorrow": blocks["tomorrow"],
        "day_after": blocks["day_after"],
        "week": week,
        "fasce": fasce,
        "model": models,
        "reliability": reliability(bt, h_model),
    }
    mk = got.get("market") or {}  # solo profilo locale: ultime chiusure di gas TTF e CO2
    for k, key, unit in (("gas", "gas_ttf", "eur_mwh"), ("co2", "co2_eua", "eur_t")):
        s = mk.get(k)
        if s is not None and len(s):
            data[key] = {unit: round(float(s.iloc[-1]), 2), "date": s.index[-1].date().isoformat()}
    if p.name == "local" and got.get("pv") is not None:
        sol = solar_section(p, cache, hourly, fc_h, today, now, cfg=pv_cfg, pv=got["pv"])
        if sol:
            data["solar"] = sol
            data["attribution"].insert(-1, sol["attribution"])
    return data


def model_name(m: str) -> str:
    """"timestral-28m+meteo" → "Timestral 28M + meteo"."""
    base, tags = F.split_name(m)
    name = {"timestral-28m": "Timestral 28M", "timestral-209m": "Timestral 209M",
            "naive-week": "settimana precedente", "mean-4w": "media 4 settimane",
            "flat-28d": "media 28 giorni", "seasonal-ratio": "profilo stagionale"}.get(base, base)
    words = {"co2": "CO2", "macro": "tassi e inflazione"}
    return name + "".join(f" + {words.get(t, t)}" for t in F.TAGS if t in tags)


def load_solar_config(p: Profile):
    """Configurazione "Rete o sole?" (data/impianto.toml) o None; errori come avvisi."""
    if p.name != "local" or p.solar_config is None or not p.solar_config.exists():
        return None
    try:
        return SO.load_config(p.solar_config)
    except (SO.SolarError, ValueError, OSError) as e:  # TOMLDecodeError è un ValueError
        C.warn(f"fotovoltaico non disponibile ({e}): sezione omessa")
        return None


def load_pv(cfg, cache: Path) -> pd.DataFrame | None:
    try:
        return SO.fetch_pv_forecast(cfg, cfg.max_wait_days, cache)
    except (SO.SolarError, ValueError, OSError) as e:
        C.warn(f"fotovoltaico non disponibile ({e}): sezione omessa")
        return None


def solar_price_series(hourly: pd.Series, fc_h: pd.DataFrame, today: date) -> pd.Series:
    """Prezzi orari €/MWh da oggi: reali (oggi/domani) e poi q50 della previsione."""
    real = hourly[hourly.index.date >= today]
    fc = fc_h["q50"]
    if len(real):
        fc = fc[fc.index > real.index[-1]]
    return pd.concat([real, fc]).sort_index()


def solar_section(p: Profile, cache: Path, hourly: pd.Series, fc_h: pd.DataFrame,
                  today: date, now: pd.Timestamp, cfg=None, pv=None) -> dict | None:
    """Blocco "Rete o sole?" se esiste data/impianto.toml; mai nel profilo pubblico.
    `cfg`/`pv` già caricati (in parallelo con gli altri dati) se disponibili."""
    if p.name != "local":
        return None
    cfg = cfg or load_solar_config(p)
    if cfg is None:
        return None
    try:
        return SO.solar_block(cfg, solar_price_series(hourly, fc_h, today), now, cache_dir=cache, pv=pv)
    except (SO.SolarError, ValueError, OSError) as e:  # TOMLDecodeError è un ValueError
        C.warn(f"fotovoltaico non disponibile ({e}): sezione omessa")
        return None


def render(data: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False)
    (out_dir / "data.json").write_text(payload, encoding="utf-8")
    html = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", payload.replace("</", "<\\/"))
    page = out_dir / "index.html"
    page.write_text(html, encoding="utf-8")
    return page

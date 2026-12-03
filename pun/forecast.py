"""Modelli di previsione: Timestral (zero-shot) e baseline semplici per confronto.

Tutte le funzioni ricevono la serie storica fino all'istante di emissione e
restituiscono un DataFrame con colonne q05, q50, q95 (intervallo 90%).
Un modello per orizzonte (decisione dell'utente, 2026-11-17):
- Orario: 7 giorni, risoluzione oraria.
- Giornaliero: 30 giorni, 3 mesi e 12 mesi sulle medie giornaliere, con storico
  lungo (dal 2015) per cogliere la stagionalità annuale. Il settimanale per i 12 mesi
  è stato provato e tolto il 2026-11-17: la scelta cadeva sulla media piatta.
"""

from __future__ import annotations

import os
from itertools import combinations

import numpy as np
import pandas as pd

QUANTILES = (0.05, 0.5, 0.95)
COLS = ("q05", "q50", "q95")
MAX_CONTEXT = 32768


def threads() -> int:
    """Core usati da Timestral: metà della CPU (il PC resta usabile durante il backtest).
    PUN_THREADS=n per sceglierne n; PUN_THREADS=0 per usarli tutti (es. su GitHub Actions)."""
    n = os.cpu_count() or 2
    want = os.environ.get("PUN_THREADS", "").strip()
    if want.isdigit():
        return n if int(want) == 0 else max(1, min(n, int(want)))
    return max(1, n // 2)


_LOADED: dict = {}


def _load(model_id: str):
    """Un solo modello in memoria alla volta: il 209M pesa ~840 MB, il 28M ~110 MB.
    Il backtest prova i modelli raggruppati per taglia (`load_order`), così ognuno si carica una volta."""
    if model_id not in _LOADED:
        import gc

        import torch
        from timestral import TimestralForecaster  # import lento: solo se serve

        _LOADED.clear()
        gc.collect()
        torch.set_num_threads(threads())
        _LOADED[model_id] = TimestralForecaster.from_pretrained(model_id)
    return _LOADED[model_id]


def load_order(name: str) -> int:
    """Chiave per ordinare i modelli: baseline, poi 28M, poi 209M."""
    base = name.partition("+")[0]
    return list(TIMESTRAL_IDS).index(base) + 1 if base in TIMESTRAL_IDS else 0


def _quantiles(fc, index) -> pd.DataFrame:
    levels = list(fc.quantile_levels)
    q = np.asarray(fc.quantiles)[0, 0]  # (steps, n_levels)
    return pd.DataFrame({c: q[:, levels.index(lv)] for c, lv in zip(COLS, QUANTILES)}, index=index)


def _future_index(last: pd.Timestamp, steps: int, freq: str) -> pd.DatetimeIndex:
    if freq == "h":
        # passo in UTC per attraversare correttamente i cambi d'ora
        start = last.tz_convert("UTC") + pd.Timedelta(hours=1)
        return pd.date_range(start, periods=steps, freq="h").tz_convert(last.tz)
    return pd.date_range(last + pd.Timedelta(days=1), periods=steps, freq="D")


def timestral(history: pd.Series, steps: int, freq: str, model_id: str) -> pd.DataFrame:
    """Previsione probabilistica zero-shot. `history` deve essere regolare (senza buchi)."""
    ctx = history.to_numpy(dtype="float64")[-MAX_CONTEXT:]
    fc = _load(model_id).forecast(ctx, prediction_length=steps)
    return _quantiles(fc, _future_index(history.index[-1], steps, freq))


def timestral_cov(history: pd.Series, steps: int, model_id: str, cov, tags: frozenset[str]) -> pd.DataFrame:
    """Timestral orario con covariate: meteo noto anche nel futuro, gas e CO2 solo passati.

    `cov` è un `covariates.Covariates`; le covariate sono costruite sul contesto
    effettivamente usato (ultimi MAX_CONTEXT valori) e standardizzate lì.
    """
    hist = history.iloc[-MAX_CONTEXT:]
    kw = {}
    if "meteo" in tags:
        kw["known_covariates"] = cov.known(hist.index, steps)[None]
    past = [t for t in PAST_TAGS if t in tags]
    if past:
        kw["past_covariates"] = cov.past(hist.index, past)[None]
    fc = _load(model_id).forecast(hist.to_numpy(dtype="float64"), prediction_length=steps, **kw)
    return _quantiles(fc, _future_index(history.index[-1], steps, "h"))


def timestral_slow(history: pd.Series, steps: int, freq: str, model_id: str, cov, tags: frozenset[str]) -> pd.DataFrame:
    """Timestral giornaliero con covariate lente e solo passate (gas, CO2, tassi e inflazione
    BCE), note fino all'emissione: il giorno prima dell'ultimo del contesto (D, con i prezzi
    di D+1 già noti)."""
    hist = history.iloc[-MAX_CONTEXT:]
    points = pd.DatetimeIndex(hist.index)
    cutoff = points[-1] - pd.Timedelta(days=1)
    past = cov.slow(points, cutoff, [t for t in SLOW_TAGS if t in tags])
    fc = _load(model_id).forecast(hist.to_numpy(dtype="float64"), prediction_length=steps, past_covariates=past[None])
    return _quantiles(fc, _future_index(history.index[-1], steps, freq))


def _band_from_errors(point: np.ndarray, errors: np.ndarray, index) -> pd.DataFrame:
    lo, hi = np.nanquantile(errors, [0.05, 0.95])
    return pd.DataFrame({"q05": point + lo, "q50": point, "q95": point + hi}, index=index)


def naive_week(history: pd.Series, steps: int) -> pd.DataFrame:
    """Orario: "uguale alla settimana scorsa", ripetuto per tutto l'orizzonte."""
    last_week = history.to_numpy()[-168:]
    point = np.resize(last_week, steps)
    y = history.to_numpy()[-24 * 180:]
    errors = y[168:] - y[:-168]
    return _band_from_errors(point, errors, _future_index(history.index[-1], steps, "h"))


def mean_4w(history: pd.Series, steps: int) -> pd.DataFrame:
    """Orario: media delle ultime 4 settimane per la stessa ora della settimana."""
    y = history.to_numpy()[-168 * 4:].reshape(4, 168)
    profile = y.mean(axis=0)
    point = np.resize(profile, steps)
    hist = history.to_numpy()[-24 * 180:]
    # errore "in campione": il profilo va allineato alla fase settimanale della
    # fine della serie (il profilo inizia 168*4 ore prima dell'ultima ora + 1)
    n = len(hist) - 168 * 4
    phase = (-n) % 168
    errors = hist[168 * 4:] - np.resize(np.roll(profile, -phase), n)
    return _band_from_errors(point, errors, _future_index(history.index[-1], steps, "h"))


def flat_28d(history: pd.Series, steps: int) -> pd.DataFrame:
    """Giornaliero: la media degli ultimi 28 giorni resta costante."""
    point = np.full(steps, history.iloc[-28:].mean())
    y = history.to_numpy()
    roll = pd.Series(y).rolling(28).mean().to_numpy()
    # errore storico di "media 28 giorni" a orizzonte medio (45 giorni)
    errors = y[28 + 45:] - roll[27:-46]
    return _band_from_errors(point, errors[-730:], _future_index(history.index[-1], steps, "D"))


def seasonal_ratio(history: pd.Series, steps: int) -> pd.DataFrame:
    """Giornaliero: media degli ultimi 28 giorni x profilo stagionale medio degli anni passati.

    Il profilo è il rapporto tra il prezzo del giorno dell'anno e la media dei 28
    giorni precedenti la data di emissione, mediato sugli anni disponibili.
    """
    last = history.index[-1]
    base = history.iloc[-28:].mean()
    idx = _future_index(last, steps, "D")
    ratios = []
    for years_back in range(1, 11):
        origin = last - pd.DateOffset(years=years_back)
        past_base = history[(history.index > origin - pd.Timedelta(days=28)) & (history.index <= origin)]
        fut = history.reindex(idx - pd.DateOffset(years=years_back))
        if len(past_base) < 20 or fut.isna().mean() > 0.1:
            continue
        ratios.append(fut.to_numpy() / past_base.mean())
    profile = np.nanmedian(np.vstack(ratios), axis=0) if ratios else np.ones(steps)
    point = base * profile
    spread = np.nanquantile(np.vstack(ratios), [0.05, 0.95], axis=0) * base if len(ratios) >= 3 else None
    df = pd.DataFrame({"q05": point * 0.75, "q50": point, "q95": point * 1.25}, index=idx)
    if spread is not None:
        df["q05"], df["q95"] = np.minimum(spread[0], point), np.maximum(spread[1], point)
    return df


HOURLY = {
    "timestral-28m": lambda h, n: timestral(h, n, "h", "mistralai/Timestral-28M"),
    "timestral-209m": lambda h, n: timestral(h, n, "h", "mistralai/Timestral-209M"),
    "naive-week": naive_week,
    "mean-4w": mean_4w,
}

DAILY = {
    "timestral-28m": lambda h, n: timestral(h, n, "D", "mistralai/Timestral-28M"),
    "timestral-209m": lambda h, n: timestral(h, n, "D", "mistralai/Timestral-209M"),
    "flat-28d": flat_28d,
    "seasonal-ratio": seasonal_ratio,
}

BASELINES = {"naive-week", "mean-4w", "flat-28d", "seasonal-ratio"}

# Varianti con covariate: "<modello>+meteo", "+gas", "+co2", "+macro" e combinazioni, in quest'ordine.
TIMESTRAL_IDS = {"timestral-28m": "mistralai/Timestral-28M", "timestral-209m": "mistralai/Timestral-209M"}
TAGS = ("meteo", "gas", "co2", "macro")
HOURLY_TAGS = ("meteo", "gas", "co2")  # tassi e inflazione cambiano troppo piano per 7 giorni
PAST_TAGS = ("gas", "co2")  # orario: note solo fino all'emissione
SLOW_TAGS = ("gas", "co2", "macro")  # giornaliero: solo covariate passate
MARKET_TAGS = frozenset(SLOW_TAGS)  # yfinance e BCE: solo profilo locale (per ora)


def split_name(name: str) -> tuple[str, frozenset[str]]:
    """"timestral-28m+meteo+gas" → ("timestral-28m", {"meteo", "gas"})."""
    base, _, rest = name.partition("+")
    return base, frozenset(rest.split("+")) if rest else frozenset()


def _variants(models: dict, cov, tags: tuple[str, ...], make) -> dict:
    """`models` più tutte le combinazioni dei `tags` di cui `cov` ha i dati."""
    models = dict(models)
    if cov is None:
        return models
    have = [t for t in tags if cov.has(t)]
    for base, model_id in TIMESTRAL_IDS.items():
        for k in range(1, len(have) + 1):
            for combo in combinations(have, k):
                models[base + "+" + "+".join(combo)] = (lambda h, n, mid=model_id, tg=frozenset(combo):
                                                        make(h, n, mid, tg))
    return models


def hourly_models(cov=None) -> dict:
    """HOURLY più le varianti con meteo, gas e CO2 disponibili in `cov` (covariates.Covariates)."""
    return _variants(HOURLY, cov, HOURLY_TAGS, lambda h, n, mid, tg: timestral_cov(h, n, mid, cov, tg))


def daily_models(cov=None) -> dict:
    """DAILY più le varianti con gas, CO2, tassi e inflazione disponibili in `cov`."""
    return _variants(DAILY, cov, SLOW_TAGS, lambda h, n, mid, tg: timestral_slow(h, n, "D", mid, cov, tg))


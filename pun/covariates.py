"""Covariate opzionali per Timestral: meteo (Open-Meteo) e gas TTF (yfinance, solo locale).

Si usano solo se il backtest dice che migliorano la previsione (vedi build.run_backtest).

- Meteo: Open-Meteo, senza chiave, CC BY 4.0, gratuito per uso non commerciale.
  Storico dall'archivio (una richiesta per città e anno, anni chiusi in cache),
  futuro dalla previsione a 16 giorni; oltre, climatologia (media per giorno
  dell'anno e ora degli anni passati). Una città ("capoluogo") per zona di mercato.
- Gas e CO2: chiusure giornaliere da yfinance, solo flusso locale e uso personale;
  covariate "passate" (note solo fino all'emissione). Gas: TTF (`TTF=F`, €/MWh).
  CO2: ETC SparkChange Physical Carbon EUA (`CO2.L`, in euro, dal 2021-10), coperto da
  quote EUA: segue il prezzo della quota (circa €/t).

Tutte le covariate sono standardizzate (z-score sul contesto) prima di passarle al modello.
"""

from __future__ import annotations

import json
import sys
import time
import warnings
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
USER_AGENT = "pun-forecast/0.1"
VARS = ("temperature_2m", "shortwave_radiation", "wind_speed_100m")
WEATHER_START = date(2019, 1, 1)  # contesto orario dal 2023 + qualche anno per la climatologia
FORECAST_DAYS = 16
PAUSE = 3.0  # un anno di 3 variabili "pesa" ~26 chiamate: 3 s restano sotto il limite di 600/minuto
FORECAST_MAX_AGE_S = 3600  # previsione meteo e chiusure gas: in cache per un'ora
CALLS = {"open-meteo": 0, "yfinance": 0}  # richieste fatte (per il riepilogo in console)
TZ = "Europe/Rome"

CITIES = {  # (latitudine, longitudine)
    "milano": (45.4642, 9.1900),
    "bologna": (44.4949, 11.3426),
    "roma": (41.9028, 12.4964),
    "napoli": (40.8518, 14.2681),
    "catanzaro": (38.9098, 16.5877),
    "palermo": (38.1157, 13.3615),
    "cagliari": (39.2238, 9.1217),
}

# Un capoluogo per zona di mercato (scelta dell'utente, 2026-11-17).
ZONE_CITY = {
    "IT-North": "milano",
    "IT-Centre-North": "bologna",
    "IT-Centre-South": "roma",
    "IT-South": "napoli",        # ASSUNZIONE: l'utente non ha indicato la città per il Sud
    "IT-Calabria": "catanzaro",  # ASSUNZIONE: l'utente non ha indicato la città per la Calabria
    "IT-Sicily": "palermo",
    "IT-Sardinia": "cagliari",
}


class CovariateError(RuntimeError):
    pass


def warn(msg: str) -> None:
    from . import console
    console.warn(msg)


# ------------------------------------------------------------------ Open-Meteo

def _get_json(url: str, params: dict, retries: int = 5, wait: float = 5.0) -> dict:
    """GET con retry e backoff su errori di rete, 429/5xx e risposte che non sono JSON.

    L'archivio a volte risponde HTTP 200 con un testo d'errore
    ("Unexpected error while streaming data"): si riprova.
    """
    err = "nessun tentativo"
    CALLS["open-meteo"] += 1
    for _ in range(retries):
        try:
            r = requests.get(url, params=params, timeout=90, headers={"User-Agent": USER_AGENT})
        except requests.RequestException as e:
            err = str(e)
        else:
            if r.status_code == 200:
                try:
                    payload = r.json()
                except ValueError:
                    err = f"risposta non JSON: {r.text[:80]!r}"
                else:
                    if isinstance(payload, dict) and "hourly" in payload:
                        return payload
                    err = f"risposta senza dati orari: {str(payload)[:80]}"
            elif r.status_code in (429, 500, 502, 503, 504):
                err = f"HTTP {r.status_code}"
            else:  # errore della richiesta (es. 400 con {"error": true, "reason": ...}): inutile riprovare
                raise CovariateError(f"Open-Meteo HTTP {r.status_code}: {r.text[:200]}")
        time.sleep(wait)
        wait = min(wait * 2, 120)
    raise CovariateError(f"Open-Meteo {url}: {err}")


def _frame(payload: dict) -> pd.DataFrame:
    h = payload["hourly"]
    idx = pd.to_datetime(h["time"]).tz_localize("UTC")
    df = pd.DataFrame({v: pd.to_numeric(pd.Series(h.get(v, [None] * len(idx))), errors="coerce").to_numpy()
                       for v in VARS}, index=idx, dtype="float64")
    return df[~df.index.duplicated(keep="last")]


def _params(city: str) -> dict:
    lat, lon = CITIES[city]
    return {"latitude": lat, "longitude": lon, "hourly": ",".join(VARS), "timezone": "UTC"}


def _last_valid_day(payload: dict) -> date | None:
    h = payload.get("hourly") or {}
    t = [x for i, x in enumerate(h.get("time") or []) if any((h.get(v) or [None] * (i + 1))[i] is not None
                                                             for v in VARS)]
    return date.fromisoformat(t[-1][:10]) if t else None


def _merge_hourly(old: dict, new: dict) -> dict:
    """Unisce due risposte orarie: valgono le ore nuove con almeno un valore."""
    rows = {}
    for payload, skip_empty in ((old, False), (new, True)):
        h = payload.get("hourly") or {}
        for i, t in enumerate(h.get("time") or []):
            vals = [(h.get(v) or [None] * (i + 1))[i] for v in VARS]
            if not (skip_empty and all(x is None for x in vals)):
                rows[t] = vals
    ts = sorted(rows)
    return {"hourly": {"time": ts} | {v: [rows[t][j] for t in ts] for j, v in enumerate(VARS)}}


def city_history(city: str, start: date, cache_dir: Path | None, pause: float = PAUSE,
                 today: date | None = None) -> pd.DataFrame:
    """Meteo osservato orario (UTC) di una città, da `start` a oggi.

    Cache incrementale per anno: un anno chiuso non si scarica più; per l'anno in corso
    si chiede al massimo una volta al giorno la coda (ultimi 10 giorni già in cache,
    perché l'archivio completa i giorni recenti con qualche giorno di ritardo)."""
    today = today or date.today()
    parts = []
    for y in range(start.year, today.year + 1):
        y1 = date(y, 12, 31)
        cache = cache_dir / "open-meteo" / city / f"{y}.json" if cache_dir else None
        cached = json.loads(cache.read_text()) if cache and cache.exists() else None
        fetched = cached.get("fetched") if cached else None
        # file senza "fetched": vecchio formato, salvato solo ad anno chiuso
        if cached is not None and (fetched is None or date.fromisoformat(fetched) > y1 + timedelta(days=10)
                                   or fetched == today.isoformat()):
            payload = cached
        else:
            last = _last_valid_day(cached) if cached else None
            since = max(date(y, 1, 1), last - timedelta(days=10)) if last else date(y, 1, 1)
            p = _params(city) | {"start_date": since.isoformat(), "end_date": min(y1, today).isoformat()}
            payload = _merge_hourly(cached or {}, _get_json(ARCHIVE_URL, p))
            if cache:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(payload | {"fetched": today.isoformat()}))
            time.sleep(pause)
        parts.append(_frame(payload))
    df = pd.concat(parts)
    return df[~df.index.duplicated(keep="last")].sort_index()


def city_forecast(city: str, cache_dir: Path | None = None, pause: float = PAUSE) -> pd.DataFrame:
    """Previsione Open-Meteo (16 giorni) più gli ultimi 14 giorni, che l'archivio non ha ancora.
    In cache per un'ora: i modelli meteo si aggiornano poche volte al giorno."""
    cache = cache_dir / "open-meteo" / city / "forecast.json" if cache_dir else None
    if cache and cache.exists() and time.time() - cache.stat().st_mtime < FORECAST_MAX_AGE_S:
        return _frame(json.loads(cache.read_text()))
    payload = _get_json(FORECAST_URL, _params(city) | {"forecast_days": FORECAST_DAYS, "past_days": 14})
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(payload))
    time.sleep(pause)
    return _frame(payload)


def city_weather(city: str, start: date, cache_dir: Path | None, forecast: bool = False,
                 pause: float = PAUSE) -> pd.DataFrame:
    wx = city_history(city, start, cache_dir, pause)
    if forecast:
        wx = wx.combine_first(city_forecast(city, cache_dir, pause))  # l'osservato prevale
    return wx.dropna(how="all")


def weighted_mean(frames: dict[str, pd.DataFrame], weights: dict[str, float]) -> pd.DataFrame:
    """Media pesata delle città; i pesi si rinormalizzano dove un valore manca."""
    keys = list(frames)
    idx = frames[keys[0]].index
    for k in keys[1:]:
        idx = idx.union(frames[k].index)
    out = {}
    for v in VARS:
        m = pd.DataFrame({k: frames[k][v].reindex(idx) for k in keys})
        w = pd.Series({k: weights[k] for k in keys})
        present = m.notna()
        out[v] = (m.fillna(0) * w).sum(axis=1) / (present * w).sum(axis=1).replace(0, np.nan)
    return pd.DataFrame(out, index=idx)


def zone_weather(zones: dict[str, float], start: date = WEATHER_START, cache_dir: Path | None = None,
                 forecast: bool = False, pause: float = PAUSE, progress=None) -> pd.DataFrame:
    """Meteo del profilo: media dei capoluoghi delle zone, pesata come le zone.
    `progress(fatti, totale, città)` prima di ogni città."""
    weights: dict[str, float] = {}
    for zone, w in zones.items():
        weights[ZONE_CITY[zone]] = weights.get(ZONE_CITY[zone], 0.0) + w
    frames = {}
    for i, city in enumerate(weights):
        if progress:
            progress(i, len(weights), city.capitalize())
        frames[city] = city_weather(city, start, cache_dir, forecast, pause)
    if progress:
        progress(len(weights), len(weights), "")
    return weighted_mean(frames, weights)


def climatology(wx: pd.DataFrame, smooth_days: int = 7) -> pd.DataFrame:
    """Media per (giorno dell'anno, ora UTC) sugli anni disponibili, lisciata su ±smooth_days."""
    g = wx.groupby([wx.index.day_of_year, wx.index.hour]).mean()
    full = pd.MultiIndex.from_product([range(1, 367), range(24)])
    g = g.reindex(full)
    out = {}
    for c in wx.columns:
        a = g[c].to_numpy().reshape(366, 24)
        padded = np.concatenate([a[-smooth_days:], a, a[:smooth_days]])
        win = np.lib.stride_tricks.sliding_window_view(padded, 2 * smooth_days + 1, axis=0)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # finestre tutte vuote → NaN
            out[c] = np.nanmean(win, axis=-1).ravel()
    return pd.DataFrame(out, index=full)


def _clim_at(clim: pd.DataFrame, idx: pd.DatetimeIndex) -> np.ndarray:
    pos = (idx.day_of_year.to_numpy() - 1) * 24 + idx.hour.to_numpy()
    return clim.to_numpy()[pos]


# ------------------------------------------------------------------- gas TTF

def _ser(d: dict | None) -> pd.Series:
    d = d or {}
    return pd.Series(list(d.values()), index=pd.DatetimeIndex(list(d.keys())).as_unit("ns"),
                     dtype="float64").sort_index()


def _dict(s: pd.Series | None) -> dict:
    return {} if s is None else {k.date().isoformat(): float(v) for k, v in s.items()}


YF_SYMBOLS = {"ttf": ("TTF=F", "gas TTF"), "co2": ("CO2.L", "CO2 (EUA)")}


def ttf_daily(start: date, cache_dir: Path | None = None) -> pd.Series | None:
    """Chiusure giornaliere TTF (€/MWh); None se non disponibili."""
    return yf_daily("ttf", start, cache_dir)


def co2_daily(start: date, cache_dir: Path | None = None) -> pd.Series | None:
    """Chiusure giornaliere della quota CO2 EUA (via ETC, circa € per tonnellata); None se non disponibili."""
    return yf_daily("co2", start, cache_dir)


def yf_daily(key: str, start: date, cache_dir: Path | None = None) -> pd.Series | None:
    """Chiusure giornaliere in euro indicizzate per data di contrattazione; None se non disponibili.

    Cache incrementale (data/cache/yfinance/<key>.json, chiusure in valuta originale): per
    un'ora non si chiede nulla, poi solo le ultime due settimane."""
    symbol, what = YF_SYMBOLS[key]
    cache = cache_dir / "yfinance" / f"{key}.json" if cache_dir else None
    cached = json.loads(cache.read_text()) if cache and cache.exists() else None
    if cached and cached.get("start") == start.isoformat() \
            and time.time() - cache.stat().st_mtime < FORECAST_MAX_AGE_S:
        return to_eur(_ser(cached["ttf"]), cached["currency"], _ser(cached.get("eurusd")))
    try:
        import yfinance as yf  # opzionale: extra "local"
    except ImportError:
        warn(f"yfinance non installato (uv sync --extra local): niente {what}")
        return None
    try:
        ok = cached is not None and cached.get("start") == start.isoformat() and cached.get("ttf")
        since = (max(_ser(cached["ttf"]).index).date() - timedelta(days=14)) if ok else start
        CALLS["yfinance"] += 1
        t = yf.Ticker(symbol)
        s = _daily(t.history(start=since.isoformat(), interval="1d"))
        currency = (t.history_metadata or {}).get("currency")
        eurusd = None
        if currency == "USD":  # EURUSD=X = dollari per 1 euro
            CALLS["yfinance"] += 1
            eurusd = _daily(yf.Ticker("EURUSD=X").history(start=since.isoformat(), interval="1d"))
        if ok and cached.get("currency") != currency:  # valuta cambiata: la cache non vale più
            return yf_daily(key, start, None)
        if ok:  # si aggiunge la coda; le chiusure nuove prevalgono
            s = s.combine_first(_ser(cached["ttf"]))
            if eurusd is not None:
                eurusd = eurusd.combine_first(_ser(cached.get("eurusd")))
        out = to_eur(s, currency, eurusd)
        if cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"start": start.isoformat(), "currency": currency,
                                         "ttf": _dict(s), "eurusd": _dict(eurusd)}))
        return out
    except Exception as e:  # noqa: BLE001 - qualsiasi errore di yfinance: si procede senza gas
        warn(f"{what} non disponibile ({e})")
        return None


def _daily(h: pd.DataFrame) -> pd.Series:
    """Chiusure di yfinance -> serie per data (senza fuso), senza duplicati."""
    close = h["Close"].dropna()
    if close.empty:
        raise ValueError("serie vuota")
    s = pd.Series(close.to_numpy(dtype="float64"), index=pd.DatetimeIndex(close.index.date).as_unit("ns"))
    return s[~s.index.duplicated(keep="last")].sort_index()


def to_eur(price: pd.Series, currency: str | None, eurusd: pd.Series | None = None) -> pd.Series:
    """Prezzo del gas in €/MWh. EUR: invariato; USD: diviso per il cambio EUR/USD del giorno
    (o dell'ultimo giorno noto prima). Altre valute o valuta ignota: errore, niente gas."""
    if currency == "EUR":
        return price
    if currency == "USD":
        if eurusd is None or eurusd.empty:
            raise ValueError("prezzo in USD ma cambio EUR/USD non disponibile")
        fx = eurusd.reindex(eurusd.index.union(price.index)).ffill().bfill().reindex(price.index)
        return price / fx
    raise ValueError(f"valuta inattesa: {currency!r}")


def gas_hourly(daily: pd.Series, index: pd.DatetimeIndex, issue: pd.Timestamp) -> np.ndarray:
    """Gas per ogni ora di `index`, usando solo chiusure note all'emissione.

    La chiusura del giorno d si considera nota da d+1 alle 00:00 (ora italiana); ogni
    ora prende l'ultima chiusura nota a min(ora, emissione): niente sguardi al futuro.
    """
    avail = pd.DatetimeIndex(daily.index).tz_localize(None).normalize() + pd.Timedelta(days=1)
    avail = avail.tz_localize(TZ).tz_convert("UTC").as_unit("ns").asi8
    t = np.minimum(index.tz_convert("UTC").as_unit("ns").asi8, issue.tz_convert("UTC").as_unit("ns").value)
    pos = np.searchsorted(avail, t, side="right") - 1
    vals = daily.to_numpy(dtype="float64")
    out = np.where(pos >= 0, vals[np.clip(pos, 0, None)], np.nan)
    if np.isnan(out).all():
        return out
    first = out[~np.isnan(out)][0]
    return np.where(np.isnan(out), first, out)  # inizio contesto prima del primo dato noto


def asof(known: pd.Series, points: pd.DatetimeIndex, cutoff: pd.Timestamp) -> np.ndarray:
    """Per ogni punto, l'ultimo valore di `known` (indice = data da cui è noto) a min(punto, cutoff).
    Prima del primo valore noto si usa il primo: il contesto lungo inizia prima di alcune serie."""
    k = pd.DatetimeIndex(known.index).as_unit("ns").asi8
    t = np.minimum(pd.DatetimeIndex(points).as_unit("ns").asi8, pd.Timestamp(cutoff).as_unit("ns").value)
    pos = np.searchsorted(k, t, side="right") - 1
    vals = known.to_numpy(dtype="float64")
    return np.where(pos >= 0, vals[np.clip(pos, 0, None)], vals[0] if len(vals) else np.nan)


# ------------------------------------------------------------- per il modello

def standardize(rows: np.ndarray, n_ctx: int) -> np.ndarray:
    """z-score di ogni riga con media e deviazione standard del contesto (primi n_ctx valori)."""
    mu = np.nanmean(rows[:, :n_ctx], axis=1, keepdims=True)
    sd = np.nanstd(rows[:, :n_ctx], axis=1, keepdims=True)
    z = (rows - mu) / np.where(sd > 1e-9, sd, 1.0)
    return np.nan_to_num(z, nan=0.0)


def _future_utc(last: pd.Timestamp, steps: int) -> pd.DatetimeIndex:
    return pd.date_range(last.tz_convert("UTC") + pd.Timedelta(hours=1), periods=steps, freq="h")


@dataclass
class Covariates:
    """Dati delle covariate e regole su cosa è noto al momento dell'emissione.

    weather: meteo orario UTC (osservato; in produzione anche la previsione Open-Meteo).
    gas, co2: chiusure giornaliere TTF e CO2 EUA (indice = data di contrattazione).
    weather_known_days: solo backtest. Le previsioni meteo archiviate non sono
        disponibili: si usa il meteo osservato fino al giorno di emissione + 15
        (come i 16 giorni di previsione Open-Meteo), poi la climatologia. È ottimistico:
        una previsione reale sbaglia, l'osservato no. In produzione (None) si usa
        quello che c'è in `weather` (osservato + previsione), poi la climatologia.
    issue: istante di emissione; se None si ricava dal contesto (fine contesto =
        D+1 23:00 → emissione D 14:00, come nel backtest).
    """

    weather: pd.DataFrame | None = None
    gas: pd.Series | None = None
    co2: pd.Series | None = None
    macro: pd.DataFrame | None = None  # tassi e inflazione BCE per data di disponibilità (macro.py)
    weather_known_days: int | None = None
    issue: pd.Timestamp | None = None
    _clim: dict = field(default_factory=dict, repr=False)

    def has(self, tag: str) -> bool:
        return {"meteo": self.weather, "gas": self.gas, "co2": self.co2, "macro": self.macro}[tag] is not None

    def issue_time(self, ctx_index: pd.DatetimeIndex) -> pd.Timestamp:
        if self.issue is not None:
            return self.issue
        last = ctx_index[-1].tz_convert(TZ)
        return last.normalize() - pd.Timedelta(days=1) + pd.Timedelta(hours=14)

    def _climatology(self, issue: pd.Timestamp) -> pd.DataFrame:
        key = issue.floor("D")
        if key not in self._clim:
            self._clim[key] = climatology(self.weather[self.weather.index <= issue])
        return self._clim[key]

    def known(self, ctx_index: pd.DatetimeIndex, steps: int) -> np.ndarray:
        """Meteo noto su contesto + orizzonte, forma (variabili, T + steps), standardizzato."""
        if self.weather is None:
            raise CovariateError("meteo non disponibile")
        issue = self.issue_time(ctx_index)
        ctx = ctx_index.tz_convert("UTC")
        full = ctx.append(_future_utc(ctx_index[-1], steps))
        v = self.weather.reindex(full)
        if self.weather_known_days is not None:
            known_until = issue.tz_convert(TZ).normalize() + pd.Timedelta(days=self.weather_known_days)
            v.loc[v.index >= known_until.tz_convert("UTC")] = np.nan
        v = v.interpolate(limit=6, limit_area="inside")
        clim = _clim_at(self._climatology(issue), full)
        arr = np.where(np.isnan(v.to_numpy()), clim, v.to_numpy())
        return standardize(arr.T, len(ctx))

    def past(self, ctx_index: pd.DatetimeIndex, which=("gas",)) -> np.ndarray:
        """Gas e/o CO2 noti all'emissione, forma (len(which), T), standardizzati."""
        rows = []
        for k in which:
            daily = {"gas": self.gas, "co2": self.co2}[k]
            if daily is None:
                raise CovariateError(f"{k} non disponibile")
            rows.append(gas_hourly(daily, ctx_index, self.issue_time(ctx_index)))
        return standardize(np.vstack(rows), len(ctx_index))

    def slow(self, points: pd.DatetimeIndex, cutoff: pd.Timestamp, which) -> np.ndarray:
        """Covariate lente per i modelli giornalieri, forma (righe, T), standardizzate.

        Ogni punto (data senza fuso) prende l'ultimo
        valore noto a min(punto, cutoff). Gas e CO2: chiusura del giorno d nota da d+1;
        macro: due righe (tasso BCE e inflazione), già indicizzate per data di disponibilità."""
        rows = []
        for k in which:
            if k == "macro":
                if self.macro is None:
                    raise CovariateError("tassi e inflazione non disponibili")
                rows += [asof(self.macro[c].dropna(), points, cutoff) for c in self.macro.columns]
                continue
            daily = {"gas": self.gas, "co2": self.co2}[k]
            if daily is None:
                raise CovariateError(f"{k} non disponibile")
            idx = pd.DatetimeIndex(daily.index)
            idx = (idx.tz_localize(None) if idx.tz is not None else idx).normalize() + pd.Timedelta(days=1)
            rows.append(asof(pd.Series(daily.to_numpy(dtype="float64"), index=idx), points, cutoff))
        return standardize(np.vstack(rows), len(points))

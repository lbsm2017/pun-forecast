"""Tassi e inflazione dalla BCE (ECB Data Portal: pubblico, senza chiave, riuso libero citando la fonte).

- dfr: tasso sui depositi presso la BCE (giornaliero, in vigore dalla data indicata);
- hicp: inflazione armonizzata Italia, variazione annua % (mensile). Il dato del mese m
  si considera noto dalla fine del mese m+1 (stima prudente: la stima rapida esce prima).

Ogni serie è restituita "per data di disponibilità": il valore vale da quella data in poi.
Cache in data/cache/ecb/: al massimo una richiesta al giorno per serie.
"""

from __future__ import annotations

import io
import json
import time
from datetime import date
from pathlib import Path

import pandas as pd
import requests

URL = "https://data-api.ecb.europa.eu/service/data/{key}"
USER_AGENT = "pun-forecast/0.1"
SERIES = {
    "dfr": "FM/D.U2.EUR.4F.KR.DFR.LEV",
    "hicp": "HICP/M.IT.N.000000.4D0.ANR",
}
ATTRIBUTION = "Tassi e inflazione: Banca Centrale Europea, ECB Data Portal"
CALLS = 0  # richieste fatte (per il riepilogo in console)


class MacroError(RuntimeError):
    pass


def _fetch(key: str, retries: int = 4, wait: float = 5.0) -> str:
    global CALLS
    CALLS += 1
    err = ""
    for _ in range(retries):
        try:
            r = requests.get(URL.format(key=key), params={"format": "csvdata", "detail": "dataonly"},
                             timeout=90, headers={"User-Agent": USER_AGENT})
        except requests.RequestException as e:
            err = str(e)
        else:
            if r.status_code == 200 and r.text.strip():
                return r.text
            err = f"HTTP {r.status_code}"
            if r.status_code not in (429, 500, 502, 503, 504):
                break
        time.sleep(wait)
        wait = min(wait * 2, 60)
    raise MacroError(f"BCE {key}: {err}")


def parse(csv_text: str) -> pd.Series:
    df = pd.read_csv(io.StringIO(csv_text), usecols=["TIME_PERIOD", "OBS_VALUE"])
    s = pd.Series(pd.to_numeric(df["OBS_VALUE"], errors="coerce").to_numpy(), index=df["TIME_PERIOD"].astype(str))
    return s.dropna()


def known_from(name: str, s: pd.Series) -> pd.Series:
    """Indice = data da cui il valore è noto."""
    if name == "hicp":  # "2026-10" → noto dal 30/11/2026
        idx = pd.PeriodIndex(s.index, freq="M").to_timestamp(how="end").normalize() + pd.offsets.MonthEnd(1)
    else:
        idx = pd.DatetimeIndex(pd.to_datetime(s.index))
    out = pd.Series(s.to_numpy(dtype="float64"), index=idx.as_unit("ns").rename(None))
    return out[~out.index.duplicated(keep="last")].sort_index()


def series(name: str, cache_dir: Path | None = None, today: date | None = None, pause: float = 1.0) -> pd.Series:
    today = today or date.today()
    cache = cache_dir / "ecb" / f"{name}.json" if cache_dir else None
    if cache and cache.exists():
        c = json.loads(cache.read_text())
        if c.get("fetched") == today.isoformat():
            return known_from(name, pd.Series(c["values"]))
    raw = parse(_fetch(SERIES[name]))
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"fetched": today.isoformat(), "values": raw.to_dict()}))
    time.sleep(pause)
    return known_from(name, raw)


def macro(cache_dir: Path | None = None) -> pd.DataFrame:
    """Colonne dfr e hicp per data di disponibilità (righe dove una delle due cambia)."""
    cols = {name: series(name, cache_dir) for name in SERIES}
    return pd.DataFrame(cols).sort_index().ffill()

"""Cache incrementale: a ogni lancio si scaricano solo i dati nuovi (offline, fonti finte)."""

from __future__ import annotations

import os
import sys
import time
import types
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from pun import covariates as C
from pun import sources as S

TZ = "Europe/Rome"


def rome(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz=TZ)


def test_published_until_switches_at_half_past_noon():
    assert S.published_until(rome("2026-11-17 12:29")) == date(2026, 11, 17)
    assert S.published_until(rome("2026-11-17 12:30")) == date(2026, 11, 18)
    assert S.published_until(datetime(2026, 11, 17, 23, 0)) == date(2026, 11, 18)


# ------------------------------------------------------------- Energy-Charts

class FakeEC:
    """Energy-Charts finto: prezzi a 15 minuti fino all'ultimo giorno pubblicato a `now`."""

    def __init__(self):
        self.calls: list[tuple[date, date]] = []
        self.now = rome("2026-11-17 14:00")

    def __call__(self, bzn, start, end, retries=6):
        self.calls.append((start, end))
        last = min(end, S.published_until(self.now))
        idx = pd.date_range(rome(str(start)), rome(str(last + timedelta(days=1))), freq="15min", inclusive="left")
        secs = [int(t.timestamp()) for t in idx]
        return {"unix_seconds": secs, "price": [100.0 + (s // 3600) % 24 for s in secs]}


@pytest.fixture
def ec(monkeypatch):
    fake = FakeEC()
    monkeypatch.setattr(S, "_ec_request", fake)
    return fake


def _get(ec, tmp_path):
    return S.energy_charts("IT-North", date(2026, 10, 1), date(2026, 11, 20), tmp_path, pause=0, now=ec.now)


def test_energy_charts_downloads_only_new_data(ec, tmp_path):
    first = _get(ec, tmp_path)
    assert [c[0] for c in ec.calls] == [date(2026, 10, 1), date(2026, 11, 1)]
    assert first.index[-1].date() == date(2026, 11, 18)  # domani, già pubblicato

    ec.calls.clear()
    pd.testing.assert_series_equal(_get(ec, tmp_path), first)
    assert ec.calls == []  # niente di nuovo può esistere: nessuna richiesta

    ec.now = rome("2026-11-18 11:00")  # prima delle 12:30 domani non c'è ancora
    _get(ec, tmp_path)
    assert ec.calls == []

    ec.now = rome("2026-11-18 14:00")  # esiti pubblicati: solo la coda del mese in corso
    out = _get(ec, tmp_path)
    assert [c[0] for c in ec.calls] == [date(2026, 11, 18)]
    assert out.index[-1].date() == date(2026, 11, 19)
    assert not out.index.duplicated().any()
    assert out[: first.index[-1]].equals(first)


def test_energy_charts_next_month_waits_for_publication(ec, tmp_path):
    ec.now = rome("2026-11-30 10:00")
    S.energy_charts("IT-North", date(2026, 11, 1), date(2026, 12, 1), tmp_path, pause=0, now=ec.now)
    assert all(c[0] < date(2026, 12, 1) for c in ec.calls)  # dicembre non ancora pubblicato
    ec.calls.clear()
    ec.now = rome("2026-11-30 14:00")
    out = S.energy_charts("IT-North", date(2026, 11, 1), date(2026, 12, 1), tmp_path, pause=0, now=ec.now)
    assert date(2026, 12, 1) in {c[0] for c in ec.calls}
    assert out.index[-1].date() == date(2026, 12, 1)


def test_old_cache_files_of_closed_periods_are_kept(ec, tmp_path):
    f = tmp_path / "energy-charts" / "IT-North" / "2026-10.json"
    f.parent.mkdir(parents=True)
    f.write_text('{"unix_seconds": [1790000000], "price": [50.0]}')  # vecchio formato, senza "fetched"
    S.energy_charts("IT-North", date(2026, 10, 1), date(2026, 10, 31), tmp_path, pause=0, now=ec.now)
    assert ec.calls == []


# ---------------------------------------------------------------- Open-Meteo

def _archive(start: str, end: str, lag_days: int = 3, today: date = date(2026, 11, 17)) -> dict:
    """Archivio finto: ore fino a `end`, valori null negli ultimi `lag_days` giorni."""
    idx = pd.date_range(start, pd.Timestamp(end) + pd.Timedelta(hours=23), freq="h")
    ok = idx < pd.Timestamp(today - timedelta(days=lag_days))
    vals = [1.0 if o else None for o in ok]
    return {"hourly": {"time": [t.strftime("%Y-%m-%dT%H:%M") for t in idx],
                       "temperature_2m": vals, "shortwave_radiation": vals, "wind_speed_100m": vals}}


def test_city_history_current_year_is_incremental(monkeypatch, tmp_path):
    calls = []
    state = {"today": date(2026, 11, 17)}

    def fake(url, params):
        calls.append(params["start_date"])
        return _archive(params["start_date"], params["end_date"], today=state["today"])

    monkeypatch.setattr(C, "_get_json", fake)
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    first = C.city_history("roma", date(2026, 1, 1), tmp_path, today=state["today"])
    assert calls == ["2026-01-01"]
    C.city_history("roma", date(2026, 1, 1), tmp_path, today=state["today"])
    assert calls == ["2026-01-01"]  # stesso giorno: dalla cache

    state["today"] = date(2026, 11, 18)
    out = C.city_history("roma", date(2026, 1, 1), tmp_path, today=state["today"])
    # ultimo giorno valido 13/11 (ritardo di 3 giorni): si richiedono solo gli ultimi 10 giorni prima
    assert calls[-1] == "2026-11-03"
    assert out["temperature_2m"].notna().sum() == first["temperature_2m"].notna().sum() + 24
    assert out.index[0] == first.index[0]


def test_city_forecast_cached_for_an_hour(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(C, "_get_json", lambda url, p: calls.append(url) or _archive("2026-11-17", "2026-11-18"))
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    C.city_forecast("roma", tmp_path)
    C.city_forecast("roma", tmp_path)
    assert len(calls) == 1
    f = tmp_path / "open-meteo" / "roma" / "forecast.json"
    old = time.time() - 2 * C.FORECAST_MAX_AGE_S
    os.utime(f, (old, old))
    C.city_forecast("roma", tmp_path)
    assert len(calls) == 2


# ------------------------------------------------------------------- gas TTF

def test_ttf_cache_fetches_only_the_tail(monkeypatch, tmp_path):
    starts = []

    class Ticker:
        def __init__(self, sym):
            self.sym = sym
            self.history_metadata = {"currency": "EUR"}

        def history(self, start, interval):
            starts.append((self.sym, start))
            idx = pd.date_range(start, "2026-11-16", freq="B", tz="Europe/Amsterdam")
            return pd.DataFrame({"Close": [40.0 + t.day % 5 for t in idx]}, index=idx)  # stesso giorno, stesso prezzo

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=Ticker))
    full = C.ttf_daily(date(2026, 1, 1), tmp_path)
    assert starts == [("TTF=F", "2026-01-01")]
    pd.testing.assert_series_equal(C.ttf_daily(date(2026, 1, 1), tmp_path), full, check_freq=False)
    assert len(starts) == 1  # entro un'ora: dalla cache

    f = tmp_path / "yfinance" / "ttf.json"
    old = time.time() - 2 * C.FORECAST_MAX_AGE_S
    os.utime(f, (old, old))
    again = C.ttf_daily(date(2026, 1, 1), tmp_path)
    assert starts[-1] == ("TTF=F", "2026-11-02")  # ultima chiusura (16/11) meno 14 giorni
    pd.testing.assert_series_equal(again, full, check_freq=False)

"""Tassi e inflazione BCE, covariate lente (giornaliero e settimanale), classifica, core usati. Offline."""

from __future__ import annotations

import io
from datetime import date

import numpy as np
import pandas as pd
import pytest

from pun import build as B
from pun import cli
from pun import console as K
from pun import covariates as C
from pun import forecast as F
from pun import macro as M

DFR_CSV = """KEY,FREQ,REF_AREA,CURRENCY,PROVIDER_FM,INSTRUMENT_FM,PROVIDER_FM_ID,DATA_TYPE_FM,TIME_PERIOD,OBS_VALUE
FM.D.U2.EUR.4F.KR.DFR.LEV,D,U2,EUR,4F,KR,DFR,LEV,2026-11-15,2.5
FM.D.U2.EUR.4F.KR.DFR.LEV,D,U2,EUR,4F,KR,DFR,LEV,2026-11-16,2.5
"""
HICP_CSV = """KEY,FREQ,REF_AREA,ADJUSTMENT,ICP_ITEM,DATA_PROVIDER,ICP_SUFFIX,TIME_PERIOD,OBS_VALUE
HICP.M.IT.N.000000.4D0.ANR,M,IT,N,000000,4D0,ANR,2026-09,4.2
HICP.M.IT.N.000000.4D0.ANR,M,IT,N,000000,4D0,ANR,2026-10,5.6
"""


def test_hicp_known_only_at_end_of_next_month():
    s = M.known_from("hicp", M.parse(HICP_CSV))
    assert list(s.index.date) == [date(2026, 10, 31), date(2026, 11, 30)]
    assert s.tolist() == [4.2, 5.6]
    d = M.known_from("dfr", M.parse(DFR_CSV))
    assert d.index[0] == pd.Timestamp("2026-11-15")


def test_macro_series_cached_for_the_day(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(M, "_fetch", lambda key: calls.append(key) or (HICP_CSV if "HICP" in key else DFR_CSV))
    monkeypatch.setattr(M.time, "sleep", lambda s: None)
    a = M.series("hicp", tmp_path, today=date(2026, 11, 17))
    b = M.series("hicp", tmp_path, today=date(2026, 11, 17))
    assert len(calls) == 1
    pd.testing.assert_series_equal(a, b)
    M.series("hicp", tmp_path, today=date(2026, 11, 18))
    assert len(calls) == 2
    df = M.macro(tmp_path)
    assert list(df.columns) == ["dfr", "hicp"]


def test_slow_covariates_have_no_look_ahead():
    days = pd.date_range("2026-03-01", "2026-03-31", freq="D")
    gas = pd.Series(np.arange(len(days), dtype=float), index=days)  # valore = giorno - 1 marzo
    cov = C.Covariates(gas=gas)
    points = pd.date_range("2026-03-05", "2026-03-20", freq="D")
    cutoff = pd.Timestamp("2026-03-12")
    raw = C.asof(pd.Series(gas.to_numpy(), index=days + pd.Timedelta(days=1)), points, cutoff)
    # ogni giorno vede la chiusura del giorno prima; dopo il cutoff resta quella dell'11 marzo
    assert raw[0] == 3.0 and raw[points <= cutoff][-1] == 10.0
    assert set(raw[points > cutoff]) == {10.0}
    later = gas.copy()
    later[later.index >= "2026-03-12"] = 999.0
    np.testing.assert_array_equal(C.Covariates(gas=later).slow(points, cutoff, ["gas"]),
                                  cov.slow(points, cutoff, ["gas"]))


def test_slow_macro_two_rows_and_missing_data_errors():
    mac = pd.DataFrame({"dfr": [2.0, 2.5], "hicp": [4.2, 5.6]},
                       index=pd.to_datetime(["2026-10-31", "2026-11-30"]))
    cov = C.Covariates(macro=mac)
    points = pd.date_range("2026-10-01", "2026-12-10", freq="D")
    rows = cov.slow(points, points[-1], ["macro"])
    assert rows.shape == (2, len(points))
    with pytest.raises(C.CovariateError):
        cov.slow(points, points[-1], ["gas"])


def test_daily_variants_only_with_data():
    s = pd.Series([1.0], index=pd.to_datetime(["2026-01-01"]))
    mac = pd.DataFrame({"dfr": [2.0], "hicp": [1.0]}, index=pd.to_datetime(["2026-01-01"]))
    assert F.daily_models(None) == F.DAILY
    d = F.daily_models(C.Covariates(gas=s, co2=s, macro=mac))
    assert set(B.SLOW_VARIANTS) <= set(d)
    assert not any("meteo" in m for m in d)
    assert not any("macro" in m for m in F.hourly_models(C.Covariates(gas=s, macro=mac)))
    only_gas = F.daily_models(C.Covariates(gas=s))
    assert "timestral-28m+gas" in only_gas and "timestral-28m+macro" not in only_gas


@pytest.mark.parametrize("env,cpus,expected", [("", 8, 4), ("", 1, 1), ("2", 8, 2), ("0", 8, 8), ("99", 8, 8)])
def test_threads_default_half_the_cores(monkeypatch, env, cpus, expected):
    monkeypatch.setenv("PUN_THREADS", env)
    monkeypatch.setattr(F.os, "cpu_count", lambda: cpus)
    assert F.threads() == expected


def _res():
    m = lambda **kw: {"coverage90": 0.9, "n": 8, "seconds": 1.0, **kw}  # noqa: E731
    return {
        "as_of": "2026-11-17", "quick": True,
        "hourly": {"naive-week": m(mae_7=20.0), "timestral-28m": m(mae_7=16.0), "timestral-28m+meteo": m(mae_7=15.0)},
        "daily": {"seasonal-ratio": m(mae_30=17.0, mae_90=23.0), "timestral-28m+gas": m(mae_30=15.0, mae_90=24.0)},
        "daily365": {"flat-28d": m(mae_365=28.0), "seasonal-ratio": m(mae_365=30.0),
                     "timestral-28m+macro": m(mae_365=33.0)},
    }


def test_ranking_sorted_with_gain_over_reference():
    r = B.ranking(_res())
    assert [x["model"] for x in r["h7"]] == ["timestral-28m+meteo", "timestral-28m", "naive-week"]
    assert r["h7"][0]["vs_ref"] == 0.25
    assert r["d90"][0]["model"] == "seasonal-ratio" and r["d90"][1]["vs_ref"] < 0
    # a 12 mesi la media costante resta in classifica ma non è scelta
    assert r["d365"][0]["model"] == "flat-28d" and not r["d365"][0]["eligible"]
    from pun import backtest as BT
    assert BT.pick(_res()["daily365"], "mae_365", B.NOT_ELIGIBLE["d365"]) == "seasonal-ratio"


def test_print_ranking(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", buf)
    cli.print_ranking(K.Console(stream=buf), _res())
    out = buf.getvalue()
    assert "Classifica dei modelli" in out and "(rapido)" in out
    assert "Timestral 28M + meteo" in out and "−25% errore" in out
    assert "Timestral 28M + tassi e inflazione" in out and "(riferimento)" in out


def test_load_order_groups_models_by_size():
    ms = ["timestral-209m", "naive-week", "timestral-28m+meteo", "timestral-209m+meteo", "timestral-28m"]
    assert sorted(ms, key=F.load_order) == ["naive-week", "timestral-28m+meteo", "timestral-28m",
                                            "timestral-209m", "timestral-209m+meteo"]


def test_only_one_model_kept_in_memory(monkeypatch):
    import types
    loaded = []
    fake = types.SimpleNamespace(TimestralForecaster=types.SimpleNamespace(
        from_pretrained=lambda mid: loaded.append(mid) or object()))
    monkeypatch.setitem(__import__("sys").modules, "timestral", fake)
    monkeypatch.setattr(F, "_LOADED", {})
    F._load("a"), F._load("a"), F._load("b")
    assert loaded == ["a", "b"] and list(F._LOADED) == ["b"]

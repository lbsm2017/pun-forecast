"""`pun build` e l'età del backtest: il pubblico lo rifà dopo 7 giorni, il locale mai da solo."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from pun import build as Bd
from pun import cli


class Stop(Exception):
    pass


@pytest.fixture
def run(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "low_priority", lambda: None)
    monkeypatch.setattr(Bd, "run_backtest", lambda *a, **k: calls.append("backtest"))

    def fake_build(*a, **k):
        calls.append("build")
        raise Stop  # basta sapere se il backtest è stato rifatto prima del build

    monkeypatch.setattr(Bd, "build", fake_build)

    def _run(profile: str, age_days: int | None, *extra: str) -> list[str]:
        calls.clear()
        if age_days is not None:
            as_of = (date.today() - timedelta(days=age_days)).isoformat()
            (tmp_path / f"backtest-{profile}.json").write_text(
                json.dumps({"version": Bd.BT_VERSION, "as_of": as_of}), encoding="utf-8")
        with pytest.raises(Stop):
            cli.main(["build", "--profile", profile, "--data-dir", str(tmp_path),
                      "--out", str(tmp_path / "out"), *extra])
        return list(calls)

    return _run


def test_public_redoes_backtest_after_a_week(run):
    assert run("public", 3) == ["build"]
    assert run("public", 8) == ["backtest", "build"]


def test_local_never_redoes_an_existing_backtest(run):
    assert run("local", 30) == ["build"]
    assert run("local", 30, "--max-backtest-age", "7") == ["backtest", "build"]


def test_missing_backtest_is_always_made(run):
    assert run("local", None) == ["backtest", "build"]

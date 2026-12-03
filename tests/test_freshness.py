"""Controllo "serve rifare la pagina pubblica?" (offline, fonti finte)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from pun import freshness as FR

TODAY, TOMORROW = "2026-12-03", "2026-12-04"


def rome(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=FR.TZ)


def page(today=TODAY, tomorrow=TOMORROW, kind="actual") -> dict:
    return {"today": today, "tomorrow": {"date": tomorrow, "kind": kind}}


class Source:
    """Energy-Charts finto: conta le richieste."""

    def __init__(self, ready=True, error=None):
        self.ready, self.error, self.calls = ready, error, []

    def __call__(self, day):
        self.calls.append(day)
        if self.error:
            raise self.error
        return self.ready


def test_up_to_date_page_skips_without_asking_energy_charts():
    src = Source()
    build, why = FR.decide(rome("2026-12-03 13:10"), page(), src)
    assert not build and "già aggiornata" in why
    assert src.calls == []


def test_before_half_past_noon_nothing_is_asked():
    src = Source()
    build, _ = FR.decide(rome("2026-12-03 12:20"), page(today="2026-12-02", tomorrow=TODAY), src)
    assert not build and src.calls == []


def test_builds_as_soon_as_tomorrow_prices_are_out():
    src = Source(ready=True)
    build, why = FR.decide(rome("2026-12-03 13:12"), page(kind="forecast"), src)
    assert build and "disponibili" in why
    assert src.calls == [date(2026, 12, 4)]


def test_waits_while_prices_are_missing_then_falls_back_at_16():
    old = page(today="2026-12-02", tomorrow=TODAY)
    assert FR.decide(rome("2026-12-03 13:12"), old, Source(ready=False)) == \
        (False, "prezzi di domani non ancora disponibili")
    build, why = FR.decide(rome("2026-12-03 16:02"), old, Source(ready=False))
    assert build and "ritardo" in why
    # la pagina di oggi (con la previsione) c'è già: si aspetta solo i prezzi veri
    assert not FR.decide(rome("2026-12-03 16:12"), page(kind="forecast"), Source(ready=False))[0]


def test_unreadable_page_builds_once_prices_are_out():
    assert FR.decide(rome("2026-12-03 13:12"), None, Source(ready=True))[0]
    assert not FR.decide(rome("2026-12-03 13:12"), None, Source(ready=False))[0]


def test_energy_charts_error_means_wait():
    build, _ = FR.decide(rome("2026-12-03 13:12"), page(kind="forecast"), Source(error=OSError("HTTP 503")))
    assert not build


def test_decide_uses_italian_time_even_from_utc():
    # 11:40 UTC = 12:40 in Italia d'inverno: si può già chiedere
    src = Source(ready=True)
    assert FR.decide(datetime(2026, 12, 3, 11, 40, tzinfo=timezone.utc), page(kind="forecast"), src)[0]


def payload(day: str, hours: int, step_min: int = 15, missing_last: bool = False) -> dict:
    start = rome(f"{day} 00:00").astimezone(timezone.utc)
    n = hours * 60 // step_min
    ts = [int((start + timedelta(minutes=step_min * i)).timestamp()) for i in range(n)]
    price = [100.0] * n
    if missing_last:
        price[-60 // step_min:] = [None] * (60 // step_min)
    return {"unix_seconds": ts, "price": price}


@pytest.mark.parametrize("day,hours", [("2026-12-04", 24), ("2027-03-28", 23), ("2026-10-25", 25)])
def test_complete_hours_counts_italian_hours(day, hours):
    assert FR.complete_hours(payload(day, hours), date.fromisoformat(day)) == hours


@pytest.mark.parametrize("day,hours", [("2026-12-04", 24), ("2027-03-28", 23), ("2026-10-25", 25)])
def test_day_hours_follows_daylight_saving(day, hours):
    assert FR.day_hours(date.fromisoformat(day)) == hours


def test_prices_published_needs_every_hour(monkeypatch):
    monkeypatch.setattr(FR, "_get_json", lambda url, retries: payload("2026-12-04", 24, missing_last=True))
    assert not FR.prices_published(date(2026, 12, 4))
    monkeypatch.setattr(FR, "_get_json", lambda url, retries: payload("2026-12-04", 24))
    assert FR.prices_published(date(2026, 12, 4))


def test_complete_hours_ignores_missing_prices_and_other_days():
    p = payload("2026-12-04", 24, missing_last=True)
    assert FR.complete_hours(p, date(2026, 12, 4)) == 23
    assert FR.complete_hours(p, date(2026, 12, 5)) == 0
    assert FR.complete_hours({}, date(2026, 12, 4)) == 0


def test_main_writes_github_output(tmp_path, monkeypatch, capsys):
    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert FR.main(["--page-url", "https://example.invalid/", "--force"]) == 0
    assert "build=true" in out.read_text(encoding="utf-8")
    assert "lancio manuale" in capsys.readouterr().out

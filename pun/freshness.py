"""Serve rifare la pagina pubblica? Controllo leggero per GitHub Actions.

Il workflow lo lancia ogni 10 minuti nella finestra in cui escono gli esiti del
mercato del giorno prima. Si rifà la pagina (dati nuovi + previsione) appena i
prezzi di domani della zona Nord sono su Energy-Charts; poi i controlli
successivi trovano la pagina già aggiornata e non fanno nulla.

Solo libreria standard: gira con il python3 del runner, senza installare
Timestral né pandas. Richieste gentili: prima si legge la pagina pubblicata
(GitHub Pages) e Energy-Charts si interroga solo se la pagina non è aggiornata,
con una richiesta per controllo.

    python3 -m pun.freshness --page-url https://utente.github.io/pun-forecast/
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Rome")
EC_URL = "https://api.energy-charts.info/price"
USER_AGENT = "pun-forecast/0.1"
BZN = "IT-North"            # unica zona della pagina pubblica (CC BY 4.0)
PUBLISH_HOUR = 12.5         # come sources.PUBLISH_HOUR: prima delle 12:30 domani non c'è
FALLBACK_HOUR = 16          # da qui, se i prezzi tardano, la pagina si rifà comunque con la previsione


def complete_hours(payload: dict, day: date) -> int:
    """Ore (ora italiana) del giorno `day` con almeno un prezzo nella risposta di Energy-Charts."""
    hours = Counter()
    for t, v in zip(payload.get("unix_seconds") or [], payload.get("price") or []):
        if v is None:
            continue
        ts = datetime.fromtimestamp(t, tz=timezone.utc).astimezone(TZ)
        if ts.date() == day:
            hours[(ts.hour, ts.utcoffset())] += 1  # offset: nel giorno di 25 ore le 02 sono due
    return len(hours)


def day_hours(day: date) -> int:
    """Ore del giorno in Italia: 24, oppure 23 e 25 nei giorni del cambio d'ora."""
    start = datetime(day.year, day.month, day.day, tzinfo=TZ)
    nxt = day + timedelta(days=1)
    end = datetime(nxt.year, nxt.month, nxt.day, tzinfo=TZ)
    return round((end.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds() / 3600)


def prices_published(day: date, retries: int = 3) -> bool:
    """True se Energy-Charts ha già tutti i prezzi di `day` per la zona Nord."""
    q = urllib.parse.urlencode({"bzn": BZN, "start": day.isoformat(),
                                "end": (day + timedelta(days=1)).isoformat()})
    payload = _get_json(f"{EC_URL}?{q}", retries=retries)
    return complete_hours(payload, day) >= day_hours(day)


def page_state(page_url: str) -> dict | None:
    """data.json della pagina pubblicata, o None se non si legge (prima pubblicazione, rete)."""
    url = urllib.parse.urljoin(page_url.rstrip("/") + "/", "data.json")
    try:  # parametro sempre diverso: evita la copia in cache della CDN di GitHub Pages
        return _get_json(f"{url}?t={int(time.time())}", retries=2)
    except (OSError, ValueError) as e:
        _log(f"pagina pubblicata non leggibile ({e})")
        return None


def decide(now: datetime, page: dict | None, published) -> tuple[bool, str]:
    """(rifare la pagina?, motivo). `published(giorno)` dice se i prezzi di quel giorno ci sono;
    si chiama solo quando serve (una richiesta a Energy-Charts)."""
    now = now.astimezone(TZ)
    today = now.date()
    tomorrow = today + timedelta(days=1)
    page = page or {}
    page_today = page.get("today")
    tm = page.get("tomorrow") or {}
    if page_today == today.isoformat() and tm.get("date") == tomorrow.isoformat() \
            and tm.get("kind") == "actual":
        return False, "pagina già aggiornata con i prezzi di domani"
    if now.hour + now.minute / 60 < PUBLISH_HOUR:
        return False, "prezzi di domani non ancora pubblicati (prima delle 12:30)"
    try:
        ready = published(tomorrow)
    except (OSError, ValueError) as e:
        _log(f"Energy-Charts non risponde ({e})")
        ready = False
    if ready:
        return True, "prezzi di domani disponibili"
    if now.hour >= FALLBACK_HOUR and page_today != today.isoformat():
        return True, "prezzi di domani in ritardo: pagina di oggi con la previsione"
    return False, "prezzi di domani non ancora disponibili"


def _get_json(url: str, retries: int) -> dict:
    wait = 10.0
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except OSError as e:  # HTTPError e URLError sono OSError
            if attempt == retries - 1 or getattr(e, "code", 500) not in (429, 500, 502, 503, 504):
                raise
        time.sleep(wait)
        wait *= 2
    raise OSError(f"{url}: nessuna risposta")


def _log(msg: str) -> None:
    print(msg, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m pun.freshness",
                                 description="Dice se la pagina pubblica va rifatta (output build=true/false)")
    ap.add_argument("--page-url", required=True, help="indirizzo della pagina pubblicata")
    ap.add_argument("--force", action="store_true", help="rifai comunque (lancio manuale)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # console Windows: accenti
        sys.stdout.reconfigure(encoding="utf-8")
    if a.force:
        build, why = True, "lancio manuale"
    else:
        build, why = decide(datetime.now(TZ), page_state(a.page_url), prices_published)
    print(f"{'si rifà la pagina' if build else 'niente da fare'}: {why}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"build={'true' if build else 'false'}\nreason={why}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

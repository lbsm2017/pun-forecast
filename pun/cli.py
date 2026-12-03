"""Riga di comando: `pun build`, `pun backtest`, `pun ranking`.

Esempi:
    uv run pun backtest --profile public
    uv run pun build --profile public            # pagina in site/
    uv run pun build --profile local             # pagina in data/out/
    uv run pun ranking --profile local           # classifica dei modelli dell'ultimo backtest
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import warnings
from datetime import date, datetime
from pathlib import Path

# niente barre di download di Hugging Face sopra le nostre
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")

from . import build as Bd  # noqa: E402
from . import console as K  # noqa: E402

PROFILE_IT = {"public": "pagina pubblica", "local": "pagina locale"}


def main(argv: list[str] | None = None) -> int:
    warnings.filterwarnings("ignore")
    for stream in (sys.stdout, sys.stderr):  # console Windows: evita errori su "≈", "€"
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="pun", description="Previsione del PUN con Timestral")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "backtest", "ranking"):
        sp = sub.add_parser(name)
        sp.add_argument("--profile", choices=["public", "local"], default="public")
        sp.add_argument("--data-dir", type=Path, default=Bd.ROOT / "data")
        sp.add_argument("--out", type=Path, default=None)
        sp.add_argument("--quick", action="store_true", help="backtest ridotto (poche emissioni)")
    sub.choices["build"].add_argument("--max-backtest-age", type=int, default=None,
                                      help="giorni dopo cui il backtest viene rifatto (pubblico: 7; "
                                           "locale: mai, si rifà con `pun backtest`)")
    a = ap.parse_args(argv)

    p = Bd.profile(a.profile, a.data_dir, a.out)
    cache = a.data_dir / "cache"
    bt_path = a.data_dir / f"backtest-{p.name}.json"
    con = K.get()
    if a.cmd == "ranking":
        bt = Bd.load_backtest(bt_path)
        if not bt:
            con.warn(f"nessun backtest valido in {bt_path}: lancia prima `pun backtest --profile {p.name}`")
            return 1
        print_ranking(K.Console(stream=sys.stdout), bt)
        return 0
    low_priority()
    t0 = time.monotonic()
    try:
        return _run(a, p, cache, bt_path, con, t0)
    except KeyboardInterrupt:
        con.print()
        con.print("  interrotto")
        return 130


def _run(a, p, cache: Path, bt_path: Path, con: K.Console, t0: float) -> int:
    when = datetime.now().strftime("%d/%m/%Y %H:%M")
    if a.cmd == "backtest":
        con.header("Previsione PUN", f"backtest · {PROFILE_IT[p.name]} · {when}")
        con.plan(2)
        res = Bd.run_backtest(p, cache, bt_path, quick=a.quick, con=con)
        rows = []
        for key, (label, what) in HORIZON_IT.items():
            kind, metric = Bd.HORIZONS[key]
            m = res["models"][key]
            rows.append((label, f"{Bd.model_name(m)} · {what} {Bd._it(res[kind][m][metric] / 1000, 3)} €/kWh"))
        print_ranking(K.Console(stream=sys.stdout), res)
        _done(con, t0, rows, bt_path)
        return 0

    bt = Bd.load_backtest(bt_path)
    age = (date.today() - date.fromisoformat(bt["as_of"])).days if bt else None
    # locale: il backtest completo dura ore, `pun build` non lo rifà da solo se ce n'è già uno
    limit = a.max_backtest_age if a.max_backtest_age is not None else MAX_AGE[p.name]
    stale = age is None or (limit is not None and age > limit)
    con.header("Previsione PUN", f"{PROFILE_IT[p.name]} · {when}")
    con.plan(3 + 2 * stale)
    if not stale and age > 7:
        con.warn(f"backtest di {age} giorni fa: per rifarlo `make backtest` "
                 "(lungo; se lo interrompi, riparte dai modelli mancanti)")
    if stale:
        con.warn("backtest assente o di una versione precedente: lo rifaccio" if age is None
                 else f"backtest di {age} giorni fa: lo rifaccio")
        Bd.run_backtest(p, cache, bt_path, quick=a.quick, con=con)
    data = Bd.build(p, cache, bt_path, con=con)
    con.step("Pagina")
    page = Bd.render(data, p.out_dir)
    con.print("    " + con.paint("✓", K.LIME) + " " + str(page))
    tm = data["tomorrow"]
    cheap = ", ".join(f"{a:02d}–{b:02d}" for a, b in tm["cheap"])
    rows = [
        ("Domani", f"media {Bd._it(tm['mean'], 3)} €/kWh · ore più economiche {cheap}"
                   + ("" if tm["kind"] == "actual" else " (previsione)")),
        ("Fonte", data["source_label"]),
        ("Modelli", " · ".join(f"{lab} {Bd.model_name(data['model'][k])}" for k, lab in
                               (("h7", "7 gg"), ("d30", "30 gg"), ("d90", "3 mesi"), ("d365", "12 mesi")))),
    ]
    if "co2_eua" in data:
        c = data["co2_eua"]
        rows.insert(1, ("CO2 EUA", f"{Bd._it(c['eur_t'], 2)} €/t · chiusura del "
                                   f"{Bd._dm(date.fromisoformat(c['date']))}"))
    if "gas_ttf" in data:
        g = data["gas_ttf"]
        rows.insert(1, ("Gas TTF", f"{Bd._it(g['eur_mwh'], 2)} €/MWh · chiusura del "
                                   f"{Bd._dm(date.fromisoformat(g['date']))}"))
    _done(con, t0, rows, page)
    return 0


# giorni dopo cui `pun build` rifà da solo il backtest (None: mai, solo se manca)
MAX_AGE = {"public": 7, "local": None}

HORIZON_IT = {"h7": ("7 giorni", "errore orario"), "d30": ("30 giorni", "errore giornaliero"),
              "d90": ("3 mesi", "errore giornaliero"), "d365": ("12 mesi", "errore giornaliero")}


def print_ranking(con: K.Console, bt: dict) -> None:
    """Classifica dei modelli per orizzonte: errore medio in €/kWh, guadagno sulla baseline
    di riferimento, copertura dell'intervallo 90%. Il primo è quello usato."""
    rank = bt.get("ranking") or Bd.ranking(bt)
    out = sys.stdout
    con.print(stream=out)
    con.print("  " + con.paint("Classifica dei modelli", K.INK, bold=True) + con.paint(
        f"  · backtest del {bt['as_of']}" + (" (rapido)" if bt.get("quick") else ""), K.DIM), stream=out)
    for key, (label, what) in HORIZON_IT.items():
        kind, metric = Bd.HORIZONS[key]
        con.print(stream=out)
        con.print("    " + con.paint(f"{label} · {what}", K.INK, bold=True) +
                  con.paint(f"  rispetto a {Bd.model_name(Bd.REFERENCE[key])}", K.DIM), stream=out)
        for i, r in enumerate(rank[key], 1):
            vs = r["vs_ref"]
            vs_txt = "" if vs is None else ("−" if vs > 0 else "+") + f"{abs(vs) * 100:.0f}% errore"
            name = Bd.model_name(r["model"]) + ("" if r.get("eligible", True) else " (riferimento)")
            line = (f"{i:>2}. {name:<44} {Bd._it(r[metric] / 1000, 4)} €/kWh  {vs_txt:<13} "
                    f"copertura {r['coverage90'] * 100:.0f}%")
            con.print("    " + (con.paint(line, K.LIME) if i == 1 else line), stream=out)


def low_priority() -> None:
    """Priorità bassa al processo: il backtest non rallenta il resto del PC."""
    try:
        if sys.platform == "win32":
            import ctypes
            k = ctypes.windll.kernel32
            k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
        else:
            os.nice(10)
    except Exception:  # noqa: BLE001 - è solo una cortesia: se non si può, si prosegue
        pass


def _done(con: K.Console, t0: float, rows: list[tuple[str, str]], target: Path) -> None:
    """Riepilogo finale su stdout, con il link cliccabile al file."""
    out = sys.stdout
    con = K.Console(stream=out)  # colori e link solo se stdout è un terminale
    con.print(stream=out)
    con.print("  " + con.paint("✓", K.LIME, bold=True) + " " +
              con.paint(f"Fatto in {K.secs(time.monotonic() - t0)}", K.INK, bold=True), stream=out)
    con.print(stream=out)
    for k, v in rows:
        con.print("    " + con.paint(k.ljust(8), K.DIM) + " " + v, stream=out)
    url = K.file_uri(target)
    con.print(stream=out)
    con.print("    " + con.paint("→", K.LIME) + " " + con.paint(con.link(url), K.LIME), stream=out)
    con.print(stream=out)


if __name__ == "__main__":
    raise SystemExit(main())

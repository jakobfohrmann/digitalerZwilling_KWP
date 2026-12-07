"""Dashboard-Anbindung für Zensus-Baualtersklassen: einmaliges bundesweites Caching
(fetch_zensus_bundesweit.py) + Gemeinde-Zuschnitt (preprocess_zensus_baualter.py
--boundary) als Teil des AGS-Gemeinde-Ladens, siehe ags_fetch.py."""

from __future__ import annotations

import subprocess
import sys

import pipelines

ZENSUS_DIR = pipelines.ETL_DIR / "input" / "zensus_baualtersklassen"
FETCH_SCRIPT = ZENSUS_DIR / "fetch_zensus_bundesweit.py"
PREPROCESS_SCRIPT = ZENSUS_DIR / "preprocess_zensus_baualter.py"
CSV_CACHE = ZENSUS_DIR / "Zensus2022_Baujahr_JZ_100m-Gitter.csv"
OUTPUT_GPKG = ZENSUS_DIR / "zensus_baualter.gpkg"


def is_cached() -> bool:
    return CSV_CACHE.is_file()


def cache_bundesweit(force: bool = False) -> dict:
    args = [sys.executable, str(FETCH_SCRIPT)]
    if force:
        args.append("--force")
    proc = subprocess.run(args, capture_output=True, text=True, cwd=str(ZENSUS_DIR))
    return {"ok": proc.returncode == 0, "log": (proc.stdout or "") + (proc.stderr or "")}


def filter_fuer_boundary(boundary_gpkg: str, gemeinde_name: str) -> dict:
    """Schneidet den gecachten bundesweiten Zensus-CSV-Bestand auf eine Gemeindegrenze
    zu und schreibt zensus_baualter.gpkg (ETL-Schritt-4-Standardpfad) -- überschreibt
    eine vorherige Gemeinde, da das Projekt ohnehin Gebäude nur je eine aktive Gemeinde
    gleichzeitig verarbeitet (siehe compute_main.py: 'zuletzt geänderte .gpkg')."""
    if not is_cached():
        return {"ok": False, "log": "Zensus-Rohdaten noch nicht gecacht -- zuerst 'Zensus cachen' ausführen."}

    proc = subprocess.run(
        [
            sys.executable, str(PREPROCESS_SCRIPT),
            "--boundary", boundary_gpkg,
            "--output", str(OUTPUT_GPKG),
        ],
        capture_output=True, text=True, cwd=str(ZENSUS_DIR),
    )
    log = (proc.stdout or "") + (proc.stderr or "")
    return {"ok": proc.returncode == 0, "log": f"Zensus-Zuschnitt für {gemeinde_name}:\n{log}"}

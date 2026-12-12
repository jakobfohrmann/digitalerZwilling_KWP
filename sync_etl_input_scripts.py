#!/usr/bin/env python3
"""Kopiert bei jedem Container-Start Referenzdateien aus zur Build-Zeit gebackenen
Kopien (außerhalb jedes Volume-Mounts) in die tatsächlichen, per Docker-Volume
persistenten Pfade.

Hintergrund: mehrere Pfade unter 1_ETL/input/ und 2_COMPUTE/computing_inputs/ sind in
docker-compose.yml als named volumes gemountet (Upload-Ziele bzw. Compute-Inputs,
siehe pipeline_dashboard/uploads.py). Docker befüllt ein named volume nur beim
ALLERERSTEN Start aus dem Image -- jedes spätere Image-Update an Dateien unter diesen
Pfaden (neue/geänderte Skripte, neue Referenzdaten wie anlagenkennwerte_groeger.CSV)
bliebe sonst stillschweigend vom alten, bereits im Volume liegenden Stand verdeckt und
käme nie an. Dieses Skript gleicht das bei jedem Container-Start wieder an.

Jeder SYNC_JOBS-Eintrag ist (ref_dir, live_dir, pattern) -- nur Dateien, die zum
Pattern passen, werden überschrieben, alles andere im live_dir (Uploads/Caches/
Gemeinde-Ausgaben) bleibt unberührt:
  - 1_ETL/input/**/*.py   -- Preprocessing-/Fetch-Skripte (siehe Dockerfile)
  - params_klima_gebäudetypologie/*  -- generische DIN/TABULA-Referenzdaten (CSV/XLSX),
    liegen unter dem volume-gemounteten computing_inputs/, sind aber Code-Begleitdaten,
    keine Gemeinde-spezifischen Compute-Ergebnisse -- deshalb hier komplett (nicht nur
    *.py) synchronisiert."""

from __future__ import annotations

import shutil
from pathlib import Path

SYNC_JOBS: list[tuple[Path, Path, str]] = [
    (Path("/opt/etl_input_ref"), Path("/app/1_ETL/input"), "*.py"),
    (Path("/opt/params_klima_ref"), Path("/app/2_COMPUTE/computing_inputs/params_klima_gebäudetypologie"), "*"),
]


def main() -> int:
    for ref_dir, live_dir, pattern in SYNC_JOBS:
        if not ref_dir.is_dir():
            continue
        n = 0
        for src in ref_dir.rglob(pattern):
            if not src.is_file():
                continue
            rel = src.relative_to(ref_dir)
            dest = live_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            n += 1
        print(f"[sync_etl_input_scripts] {n} Datei(en) ({pattern}) nach {live_dir} synchronisiert.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

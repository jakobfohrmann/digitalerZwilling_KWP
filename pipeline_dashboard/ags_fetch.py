"""Dashboard-Anbindung für fetch_gebaeude_wfs.py (ALKIS-Gebäude per AGS/Gemeindename
vom GeoSN-WFS statt manuellem Download+Upload, siehe dortiger Docstring) -- schneidet
bei Erfolg zusätzlich den gecachten Zensus-Bestand auf dieselbe Gemeindegrenze zu
(siehe zensus.py), sofern bereits gecacht.

WICHTIG: Alles läuft über subprocess.run(), NIE per direktem Python-Import von
geopandas/fetch_gebaeude_wfs in diesem Modul (auch nicht lazy/innerhalb einer
Funktion) -- ein früherer Versuch, die Gemeindegrenze per In-Prozess-Import zu holen,
hat geopandas/GDAL in den Dashboard-Prozess geladen; der NÄCHSTE von runner.py aus
einem Hintergrund-Thread gestartete Pipeline-Subprozess schlug danach reproduzierbar
sofort fehl (leeres stdout/stderr, nicht-null Exitcode) -- klassisches fork()-Hazard
bei nativen C-Erweiterungen in einem Multithread-Prozess. Deshalb exportiert
fetch_gebaeude_wfs.py --export-boundary die Gemeindegrenze selbst als eigener
Subprozess, statt dass wir sie hier importieren."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import pipelines
import zensus

ALKIS_DIR = pipelines.ETL_DIR / "input" / "grundkarte_liegenschaftskataster"
FETCH_SCRIPT = ALKIS_DIR / "fetch_gebaeude_wfs.py"


def _run(args: list[str]) -> tuple[bool, str]:
    proc = subprocess.run(
        [sys.executable, str(FETCH_SCRIPT), *args],
        capture_output=True, text=True, cwd=str(ALKIS_DIR),
    )
    return proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")


def fetch_gemeinde(ags: str | None, name: str | None) -> dict:
    if not ags and not name:
        raise ValueError("Entweder 'ags' oder 'name' angeben.")
    id_args = ["--ags", str(ags)] if ags else ["--name", str(name)]

    ok, log = _run(id_args)
    if not ok:
        return {"ok": False, "log": log}

    if not zensus.is_cached():
        log += "\n[Hinweis] Zensus-Rohdaten noch nicht gecacht -- lade einmalig das bundesweite " \
               "100m-Gitter (ca. 23 MB), das kann beim ersten Mal etwas dauern..."
        cache_result = zensus.cache_bundesweit()
        log += "\n" + cache_result["log"]
        if not cache_result["ok"]:
            log += "\n[WARNUNG] Zensus-Cache fehlgeschlagen -- Schritt 4 (Baujahr) läuft ohne Zensus-Gitter " \
                   "weiter (nur Flächendenkmal-Treffer bekommen dann ein Baujahr)."
            return {"ok": True, "log": log}

    try:
        with tempfile.TemporaryDirectory() as tmp:
            boundary_path = str(Path(tmp) / "gemeinde_boundary.gpkg")
            ok2, log2 = _run([*id_args, "--export-boundary", boundary_path])
            if not ok2:
                log += f"\n[WARNUNG] Gemeindegrenze für Zensus-Zuschnitt nicht ermittelbar:\n{log2}"
                return {"ok": True, "log": log}

            gemeinde_name = str(ags or name)
            for zeile in log2.splitlines():
                if zeile.startswith("AGS=") and "NAME=" in zeile:
                    gemeinde_name = zeile.split("NAME=", 1)[1]
                    break
            zensus_result = zensus.filter_fuer_boundary(boundary_path, gemeinde_name)
        log += "\n" + zensus_result["log"]
        return {"ok": zensus_result["ok"], "log": log}
    except Exception as e:
        log += f"\n[WARNUNG] Zensus-Zuschnitt fehlgeschlagen: {e}"
        return {"ok": True, "log": log}  # ALKIS-Fetch selbst war erfolgreich

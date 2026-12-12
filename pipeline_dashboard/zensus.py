"""Dashboard-Anbindung für Zensus-Gitterdaten: einmaliges bundesweites Caching +
Gemeinde-Zuschnitt als Teil des AGS-Gemeinde-Ladens, siehe ags_fetch.py.

Zwei Datensätze, identischer Mechanismus (Destatis 100m-Gitter, bundesweites CSV
einmalig cachen, pro Gemeinde auf die jeweilige Grenze zuschneiden):
- Baualtersklassen (ETL-Schritt 4, zensus_baualtersklassen/)
- Heiztraeger/Energieträger der Heizung (ETL-Schritt 6, zensus_heiztraeger/)

is_cached()/cache_bundesweit()/filter_fuer_boundary() wirken auf ALLE registrierten
Datensätze gleichzeitig -- Aufrufer (ags_fetch.py, app.py) müssen dadurch nichts von
der Mehrzahl an Datensätzen wissen, ein neuer Zensus-Datensatz hier einzuhängen reicht."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pipelines


@dataclass(frozen=True)
class _Dataset:
    name: str
    dir_: Path
    fetch_script: str
    preprocess_script: str
    csv_cache: str
    output_gpkg: str


_DATASETS: list[_Dataset] = [
    _Dataset(
        name="Baualtersklassen",
        dir_=pipelines.ETL_DIR / "input" / "zensus_baualtersklassen",
        fetch_script="fetch_zensus_bundesweit.py",
        preprocess_script="preprocess_zensus_baualter.py",
        csv_cache="Zensus2022_Baujahr_JZ_100m-Gitter.csv",
        output_gpkg="zensus_baualter.gpkg",
    ),
    _Dataset(
        name="Heiztraeger",
        dir_=pipelines.ETL_DIR / "input" / "zensus_heiztraeger",
        fetch_script="fetch_zensus_heiztraeger_bundesweit.py",
        preprocess_script="preprocess_zensus_heiztraeger.py",
        csv_cache="Zensus2022_Gebaeude_nach_Energietraeger_der_Heizung_100m-Gitter.csv",
        output_gpkg="zensus_heiztraeger.gpkg",
    ),
]


def is_cached() -> bool:
    """True nur, wenn ALLE registrierten Zensus-Datensätze bereits gecacht sind."""
    return all((ds.dir_ / ds.csv_cache).is_file() for ds in _DATASETS)


def cache_bundesweit(force: bool = False) -> dict:
    """Cacht alle registrierten Datensätze nacheinander, bricht beim ersten Fehler ab."""
    log = ""
    for ds in _DATASETS:
        if (ds.dir_ / ds.csv_cache).is_file() and not force:
            log += f"[{ds.name}] bereits gecacht.\n"
            continue
        args = [sys.executable, ds.fetch_script]
        if force:
            args.append("--force")
        proc = subprocess.run(args, capture_output=True, text=True, cwd=str(ds.dir_))
        log += f"[{ds.name}]\n" + (proc.stdout or "") + (proc.stderr or "") + "\n"
        if proc.returncode != 0:
            return {"ok": False, "log": log}
    return {"ok": True, "log": log}


def filter_fuer_boundary(boundary_gpkg: str, gemeinde_name: str) -> dict:
    """Schneidet jeden gecachten bundesweiten Zensus-Bestand auf eine Gemeindegrenze zu
    und schreibt die jeweilige Ausgabe-GPKG (ETL-Standardpfad) -- überschreibt eine
    vorherige Gemeinde, da das Projekt ohnehin Gebäude nur je eine aktive Gemeinde
    gleichzeitig verarbeitet."""
    if not is_cached():
        return {"ok": False, "log": "Zensus-Rohdaten noch nicht vollständig gecacht -- zuerst cachen."}

    log = ""
    all_ok = True
    for ds in _DATASETS:
        proc = subprocess.run(
            [
                sys.executable, ds.preprocess_script,
                "--boundary", boundary_gpkg,
                "--output", str(ds.dir_ / ds.output_gpkg),
            ],
            capture_output=True, text=True, cwd=str(ds.dir_),
        )
        log += f"[{ds.name}] Zuschnitt für {gemeinde_name}:\n" + (proc.stdout or "") + (proc.stderr or "") + "\n"
        all_ok = all_ok and proc.returncode == 0
    return {"ok": all_ok, "log": log}

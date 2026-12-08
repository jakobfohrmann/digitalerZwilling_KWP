"""Drag-and-Drop-Uploads für ETL-Inputs -- ersetzt das manuelle Ablegen von Dateien unter
1_ETL/input/..., siehe 1_ETL/WORKFLOW.md für die Original-Ordnerkonvention.

ALKIS-Gebäude laufen NICHT über Upload, sondern über fetch_gebaeude_wfs.py (AGS ->
GeoSN-WFS, siehe app.py /api/ags/fetch) -- es gibt deshalb absichtlich KEINEN
Gebäude-GPKG-Upload-Slot mehr. LOD1 ist aus dem Dashboard-Flow komplett raus -- LOD2
deckt ganz Sachsen ab und wird als alleinige Höhenquelle genutzt. Der LOD2-Upload hier
akzeptiert sowohl einzelne .gml-Kacheln als auch ein ZIP (wird serverseitig entpackt,
siehe _extract_zip), braucht KEINEN Gemeinde-Namen -- alle Kacheln landen zunächst flach
in input/lod2_eingang/ und werden danach automatisch per räumlichem Abgleich den
input/lod2/<Gemeinde>/-Ordnern zugeordnet (siehe _run_lod2_sortierung/sort_lod2_tiles.py),
bevor preprocessing_lod2_sachsen.py läuft (siehe _run_lod2_preprocessing) -- kein manueller
Zwischenschritt mehr. Zensus bleibt separat (einmaliger Cache-Button, siehe
app.py /api/zensus/*), da es kein Gemeinde-spezifischer Upload ist.
"""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

from werkzeug.utils import secure_filename

import pipelines

ETL_INPUT = pipelines.ETL_DIR / "input"
LOD2_DIR = ETL_INPUT / "lod2"
LOD2_EINGANG_DIR = ETL_INPUT / "lod2_eingang"
LOD2_PREPROCESS_SCRIPT = LOD2_DIR / "preprocessing_lod2_sachsen.py"
LOD2_SORT_SCRIPT = LOD2_DIR / "sort_lod2_tiles.py"

LOD2_DOWNLOAD_PAGE = "https://www.geodaten.sachsen.de/batch-download-4719.html"

UPLOAD_SPEC: list[dict] = [
    {
        "key": "lod2",
        "label": "LOD2-CityGML (.gml oder .zip)",
        "hint": f"ZIP(s) oder einzelne .gml-Kacheln -- einfach ALLE hier heruntergeladenen "
                f"Kacheln reinwerfen, egal für welche Gemeinde(n): {LOD2_DOWNLOAD_PAGE}. Kein "
                f"Gemeinde-Name nötig -- landen zunächst in input/lod2_eingang/, werden danach "
                f"automatisch anhand ihrer tatsächlichen Lage den passenden "
                f"input/lod2/<Gemeinde>/-Ordnern zugeordnet (sort_lod2_tiles.py, räumlicher "
                f"Abgleich gegen die sächsischen Gemeindegrenzen) und preprocessing_lod2_sachsen.py "
                f"läuft anschließend automatisch, um lod2_traufhoehe.gpkg neu zu erzeugen.",
        "accept": [".gml", ".zip"],
        "multiple": True,
        "needs_gemeinde": False,
        "target": "lod2_eingang",
    },
    {
        "key": "zensus",
        "label": "Zensus-Baualtersklassen-GPKG",
        "hint": "Ergebnis von Vorbereitung 2 (preprocess_zensus_baualter.py), typisch zensus_baualter.gpkg. "
                "Landet in input/zensus_baualtersklassen/. Nötig für ETL-Schritt 4 (Baujahr), außer mit --no-gitter.",
        "accept": [".gpkg"],
        "multiple": False,
        "needs_gemeinde": False,
        "target": "zensus_baualtersklassen",
    },
    {
        "key": "flaechendenkmal",
        "label": "Flächendenkmal-GPKG -- optional",
        "hint": "Nur falls vorhanden. Landet in input/flaechendenkmal/ -- ETL-Schritt 4 nutzt es automatisch, "
                "wenn der Ordner existiert, sonst wird dieser Teil übersprungen.",
        "accept": [".gpkg"],
        "multiple": False,
        "needs_gemeinde": False,
        "target": "flaechendenkmal",
    },
]

_SPEC_BY_KEY = {s["key"]: s for s in UPLOAD_SPEC}


def get_spec() -> list[dict]:
    return UPLOAD_SPEC


def save_upload(kind: str, files, gemeinde: str | None) -> dict:
    if kind not in _SPEC_BY_KEY:
        raise ValueError(f"Unbekannter Upload-Typ: {kind!r}")
    spec = _SPEC_BY_KEY[kind]

    if spec["needs_gemeinde"] and not (gemeinde or "").strip():
        raise ValueError(f"'{spec['label']}' braucht einen Gemeinde-Namen.")

    target_rel = spec["target"].format(gemeinde=secure_filename((gemeinde or "").strip()))
    target_dir = ETL_INPUT / target_rel
    target_dir.mkdir(parents=True, exist_ok=True)

    if not spec["multiple"] and len(files) > 1:
        raise ValueError(f"'{spec['label']}' akzeptiert nur eine Datei.")

    saved = []
    for f in files:
        filename = secure_filename(f.filename or "")
        ext = Path(filename).suffix.lower()
        if ext not in spec["accept"]:
            raise ValueError(
                f"'{filename}' hat die falsche Endung für '{spec['label']}' "
                f"(erwartet: {', '.join(spec['accept'])})."
            )
        dest = target_dir / filename
        f.save(str(dest))
        if ext == ".zip":
            saved.extend(_extract_zip(dest, target_dir))
            dest.unlink()
        else:
            saved.append(str(dest.relative_to(ETL_INPUT)))

    result = {"kind": kind, "target_dir": str(target_dir.relative_to(ETL_INPUT)), "saved": saved}

    if kind == "lod2":
        result["lod2_sortierung"] = _run_lod2_sortierung()
        result["lod2_preprocessing"] = _run_lod2_preprocessing()

    return result


def _extract_zip(zip_path: Path, target_dir: Path) -> list[str]:
    """Entpackt nur *.gml aus dem ZIP direkt nach target_dir (flach, ohne Unterordner
    aus dem ZIP zu übernehmen) -- GeoSN liefert die Kacheln oft mit Pfaden/Begleitdateien
    (Metadaten, Lizenztexte), die wir hier nicht brauchen."""
    extracted = []
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir() or not info.filename.lower().endswith(".gml"):
                continue
            name = secure_filename(Path(info.filename).name)
            dest = target_dir / name
            with zf.open(info) as src, open(dest, "wb") as out:
                out.write(src.read())
            extracted.append(str(dest.relative_to(ETL_INPUT)))
    return extracted


def _run_lod2_sortierung() -> dict:
    """Ordnet die in input/lod2_eingang/ liegenden Kacheln per räumlichem Abgleich den
    input/lod2/<Gemeinde>/-Ordnern zu (siehe sort_lod2_tiles.py) -- läuft vor der eigentlichen
    Preprocessing, die genau dieses Gemeinde-Unterordner-Layout erwartet."""
    proc = subprocess.run(
        [sys.executable, str(LOD2_SORT_SCRIPT)],
        cwd=str(LOD2_DIR),
        capture_output=True,
        text=True,
    )
    return {
        "ok": proc.returncode == 0,
        "log": (proc.stdout or "") + (proc.stderr or ""),
    }


def _run_lod2_preprocessing() -> dict:
    """Erzeugt lod2_traufhoehe.gpkg neu aus ALLEN bisher hochgeladenen Gemeinden unter
    input/lod2/<Gemeinde>/*.gml -- das Skript ist dafuer ausgelegt (kein Einzel-Gemeinde-
    Modus), daher synchron nach jedem Upload neu laufen lassen statt inkrementell zu
    pflegen. Bei vielen Gemeinden kann das spuerbar dauern; dann waere ein asynchroner
    Run-ueber-das-Dashboard (wie bei den Pipelines) die bessere Loesung als diese
    synchrone Variante im Request-Handler."""
    proc = subprocess.run(
        [sys.executable, str(LOD2_PREPROCESS_SCRIPT)],
        cwd=str(LOD2_DIR),
        capture_output=True,
        text=True,
    )
    return {
        "ok": proc.returncode == 0,
        "log": (proc.stdout or "") + (proc.stderr or ""),
    }

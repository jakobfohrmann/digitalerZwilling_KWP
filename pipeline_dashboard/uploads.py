"""Drag-and-Drop-Uploads für ETL-Inputs -- ersetzt das manuelle Ablegen von Dateien unter
1_ETL/input/..., siehe 1_ETL/WORKFLOW.md für die Original-Ordnerkonvention.

Bewusst NICHT abgedeckt: die drei Vorbereitungsskripte (preprocess_filter_gemeinde.py,
preprocess_zensus_baualter.py, preprocessing_lod2_sachsen.py) bleiben CLI-only -- die
Upload-Slots hier nehmen jeweils deren FERTIGES Ergebnis entgegen (gefiltertes GPKG,
Zensus-GPKG, LOD2-Traufhöhe-GPKG), nicht die Rohdaten davor. Das deckt den Dashboard-
Workflow ab ("ETL + Compute laufen lassen"), nicht die Rohdatenbeschaffung.
"""

from __future__ import annotations

from pathlib import Path

from werkzeug.utils import secure_filename

import pipelines

ETL_INPUT = pipelines.ETL_DIR / "input"

UPLOAD_SPEC: list[dict] = [
    {
        "key": "gpkg_filtered",
        "label": "Gefiltertes Gebäude-GPKG",
        "hint": "Ergebnis von Vorbereitung 1 (preprocess_filter_gemeinde.py) -- eine .gpkg-Datei, "
                "z. B. gebaeude_borsdorf.gpkg. Landet in input/grundkarte_liegenschaftskataster/gpkg_filtered/.",
        "accept": [".gpkg"],
        "multiple": False,
        "needs_gemeinde": False,
        "target": "grundkarte_liegenschaftskataster/gpkg_filtered",
    },
    {
        "key": "lod1",
        "label": "LOD1-CityGML (.gml)",
        "hint": "Eine oder mehrere .gml-Kacheln für EINE Gemeinde (Name unten angeben). "
                "Landet in input/lod1/<Gemeinde>/.",
        "accept": [".gml"],
        "multiple": True,
        "needs_gemeinde": True,
        "target": "lod1/{gemeinde}",
    },
    {
        "key": "lod2",
        "label": "LOD2-CityGML (.gml) -- optional",
        "hint": "Nur falls vorhanden (Vorbereitung 3, optional). Eine oder mehrere .gml-Kacheln "
                "für EINE Gemeinde. Landet in input/lod2/<Gemeinde>/ -- preprocessing_lod2_sachsen.py "
                "danach manuell ausführen, um lod2_traufhoehe.gpkg zu erzeugen.",
        "accept": [".gml"],
        "multiple": True,
        "needs_gemeinde": True,
        "target": "lod2/{gemeinde}",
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
        saved.append(str(dest.relative_to(ETL_INPUT)))

    return {"kind": kind, "target_dir": str(target_dir.relative_to(ETL_INPUT)), "saved": saved}

"""Deklarative Pipeline-Konfiguration für das Dashboard.

Spiegelt 1_ETL/run_etl.py (5 Schritte) und 2_COMPUTE/compute_main.py als Konfiguration --
anders als beim Energiezwilling-Pendant übernimmt run_etl.py hier KEINE Resume-Logik und
compute_main.py nimmt gar keine CLI-Argumente (verarbeitet immer automatisch die zuletzt
geänderte .gpkg in computing_inputs/), entsprechend schlanker ist diese Konfiguration.
Neue/geänderte Schritte in run_etl.py/compute_main.py -> hier nachziehen.
"""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ETL_DIR = PROJECT_ROOT / "1_ETL"
COMPUTE_DIR = PROJECT_ROOT / "2_COMPUTE"
COMPUTE_INPUTS = COMPUTE_DIR / "computing_inputs"

ETL_STEPS: list[tuple[str, str]] = [
    ("etl_schritt1_spatial_join.py", "1 · Spatial Join (LOD1)"),
    ("etl_schritt2_filter_gebaeudefunktion.py", "2 · Filter Wohngebäude"),
    ("etl_schritt3_hoehe_flaeche_geschosse.py", "3 · Höhe/Fläche/Geschosse"),
    ("etl_schritt4_baujahr.py", "4 · Baujahr"),
    ("etl_schritt5_gebaeudetyp.py", "5 · Gebäudetyp"),
    ("etl_schritt6_energietraeger.py", "6 · Energieträger"),
    ("etl_schritt7_overrides.py", "7 · Overrides"),
]

COMPUTE_STEPS: list[tuple[str, str]] = [
    ("compute_main.py", "Energiebilanz"),
    ("compute_endenergie.py", "Endenergie/CO₂"),
]

PUSH_STEPS: list[tuple[str, str]] = [
    ("push_to_db.py", "PostGIS-Import"),
]


def _etl_build_args(params: dict, step_index: int, from_step: int) -> list[str]:
    """step_index ist 0-basiert. Ruft jeden Schritt direkt auf (wie run_etl.py selbst es
    tut, nur ohne dessen Wrapper). LOD1 ist bewusst nicht Teil des Dashboard-Flows (siehe
    uploads.py) -- Schritt 1 bekommt kein --lod1 und läuft daher automatisch im
    LOD2-only-Modus, sofern input/lod2/lod2_traufhoehe.gpkg vorhanden ist (siehe
    etl_schritt1_spatial_join.py). Für die 5 ursprünglichen Gemeinden mit bereits
    vorhandenen LOD1-Daten ändert das nichts an deren Ergebnis, wenn LOD2 zusätzlich
    vorliegt (wird ohnehin bevorzugt)."""
    gpkg = params.get("gpkg", "")
    base = Path(gpkg).stem if gpkg else ""

    if step_index == 0:
        return ["--gpkg", gpkg]

    prev_output = ETL_DIR / "output" / f"output_step{step_index}" / f"{base}_schritt{step_index}.gpkg"
    return [str(prev_output)]


def _no_args(params: dict, step_index: int, from_step: int) -> list[str]:
    return []


def _push_build_args(params: dict, step_index: int, from_step: int) -> list[str]:
    return ["--force"] if params.get("force") else []


def _compute_build_args(params: dict, step_index: int, from_step: int) -> list[str]:
    """Nur Schritt 1 (compute_main.py) bekommt die explizite Eingabedatei-Auswahl --
    Schritt 2 (compute_endenergie.py) läuft ohne --input und löst dadurch automatisch
    die *_mit_energiebilanz.gpkg auf, die Schritt 1 gerade erst geschrieben hat (gleicher
    'zuletzt geändert'-Mechanismus wie compute_main.py selbst); ein von hier
    durchgereichter --input-Wert würde den ETL-Eingabedateinamen (ohne
    '_mit_energiebilanz'-Suffix) an compute_endenergie.py weitergeben, der dort nicht
    existiert."""
    if step_index != 0:
        return []
    input_gpkg = params.get("input_gpkg", "")
    return ["--input", input_gpkg] if input_gpkg else []


PIPELINES: dict[str, dict] = {
    "etl": {
        "label": "ETL-Pipeline (1_ETL, 5 Schritte)",
        "cwd": ETL_DIR,
        "steps": ETL_STEPS,
        "params": [
            {"name": "gpkg", "label": "Gefiltertes Gebäude-GPKG", "type": "file_select",
             "upload_kind": "gpkg_filtered", "required": True},
        ],
        "build_args": _etl_build_args,
    },
    "compute": {
        "label": "Compute (2_COMPUTE, Energiebilanz)",
        "cwd": COMPUTE_DIR,
        "steps": COMPUTE_STEPS,
        "params": [
            {"name": "input_gpkg", "label": "Eingabe-GPKG (Compute)", "type": "file_select",
             "upload_kind": "compute_inputs", "required": False},
        ],
        "build_args": _compute_build_args,
    },
    "push_to_db": {
        "label": "PostGIS-Import (push_to_db.py)",
        "cwd": PROJECT_ROOT,
        "steps": PUSH_STEPS,
        "params": [
            {"name": "force", "label": "Vorhandene Tabellen überschreiben", "type": "checkbox",
             "default": False},
        ],
        "build_args": _push_build_args,
    },
}


def get_pipeline(key: str) -> dict:
    if key not in PIPELINES:
        raise ValueError(f"Unbekannte Pipeline: {key!r} (erlaubt: {list(PIPELINES)})")
    return PIPELINES[key]


def public_pipeline_config() -> dict:
    out = {}
    for key, cfg in PIPELINES.items():
        out[key] = {
            "label": cfg["label"],
            "steps": [{"script": s, "label": l} for s, l in cfg["steps"]],
            "params": cfg["params"],
        }
    return out


def available_gpkgs() -> list[str]:
    """Gefilterte Gebäude-GPKGs unter 1_ETL/input/grundkarte_liegenschaftskataster/gpkg_filtered/."""
    d = ETL_DIR / "input" / "grundkarte_liegenschaftskataster" / "gpkg_filtered"
    if not d.is_dir():
        return []
    return sorted(str(p.relative_to(ETL_DIR)) for p in d.glob("*.gpkg"))


def available_compute_inputs() -> list[str]:
    """Dateinamen (nicht Pfade) aller .gpkg unter 2_COMPUTE/computing_inputs/ -- mehrere
    Gemeinden können dort gleichzeitig liegen (jede ETL-Lauf legt per Schritt 5 eine
    weitere ab, ohne vorherige zu löschen), compute_main.py würde ohne explizite Auswahl
    sonst stillschweigend die zuletzt geänderte verarbeiten."""
    if not COMPUTE_INPUTS.is_dir():
        return []
    return sorted(p.name for p in COMPUTE_INPUTS.glob("*.gpkg"))

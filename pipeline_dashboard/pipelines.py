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

ETL_STEPS: list[tuple[str, str]] = [
    ("etl_schritt1_spatial_join.py", "1 · Spatial Join (LOD1)"),
    ("etl_schritt2_filter_gebaeudefunktion.py", "2 · Filter Wohngebäude"),
    ("etl_schritt3_hoehe_flaeche_geschosse.py", "3 · Höhe/Fläche/Geschosse"),
    ("etl_schritt4_baujahr.py", "4 · Baujahr"),
    ("etl_schritt5_gebaeudetyp.py", "5 · Gebäudetyp"),
]

COMPUTE_STEPS: list[tuple[str, str]] = [
    ("compute_main.py", "Energiebilanz"),
]

PUSH_STEPS: list[tuple[str, str]] = [
    ("push_to_db.py", "PostGIS-Import"),
]


def _etl_build_args(params: dict, step_index: int, from_step: int) -> list[str]:
    """step_index ist 0-basiert. Spiegelt run_etl.py:run_step-Aufrufe exakt --
    im Unterschied zu Energiezwilling übergibt jeder Folgeschritt hier den konkret
    erwarteten Dateipfad des Vorgängerschritts (kein Auto-Discovery innerhalb
    run_etl.py), weil run_etl.py selbst das schon genauso macht."""
    gpkg = params.get("gpkg", "")
    base = Path(gpkg).stem if gpkg else ""
    lod1_dir = params.get("lod1", "")

    if step_index == 0:
        # lod1_dir kommt vom Frontend als relativer Pfad (z.B. "input/lod1/Borsdorf"),
        # gedacht relativ zu ETL_DIR -- hier selbst aufloesen, bevor glob() lokal im
        # Dashboard-Prozess (dessen cwd NICHT ETL_DIR ist) suchen wuerde.
        gml_path = Path(lod1_dir)
        gml_dir = gml_path if gml_path.is_absolute() else ETL_DIR / gml_path
        gmls = sorted(str(g) for g in gml_dir.glob("*.gml")) if gml_dir.is_dir() else []
        return [*gmls, "--gpkg", gpkg]

    prev_output = ETL_DIR / "output" / f"output_step{step_index}" / f"{base}_schritt{step_index}.gpkg"
    return [str(prev_output)]


def _no_args(params: dict, step_index: int, from_step: int) -> list[str]:
    return []


def _push_build_args(params: dict, step_index: int, from_step: int) -> list[str]:
    return ["--force"] if params.get("force") else []


PIPELINES: dict[str, dict] = {
    "etl": {
        "label": "ETL-Pipeline (1_ETL, 5 Schritte)",
        "cwd": ETL_DIR,
        "steps": ETL_STEPS,
        "params": [
            {"name": "gpkg", "label": "Gefiltertes Gebäude-GPKG", "type": "file_select",
             "upload_kind": "gpkg_filtered", "required": True},
            {"name": "lod1", "label": "LOD1-Ordner (Gemeinde)", "type": "folder_select",
             "upload_kind": "lod1", "required": True},
        ],
        "build_args": _etl_build_args,
    },
    "compute": {
        "label": "Compute (2_COMPUTE, Energiebilanz)",
        "cwd": COMPUTE_DIR,
        "steps": COMPUTE_STEPS,
        "params": [],
        "build_args": _no_args,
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


def available_lod1_dirs() -> list[str]:
    """Gemeinde-Unterordner mit LOD1-*.gml unter 1_ETL/input/lod1/."""
    d = ETL_DIR / "input" / "lod1"
    if not d.is_dir():
        return []
    return sorted(
        str(p.relative_to(ETL_DIR)) for p in d.iterdir() if p.is_dir() and list(p.glob("*.gml"))
    )

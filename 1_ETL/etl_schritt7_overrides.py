#!/usr/bin/env python3
"""
ETL-Schritt 7: Manuelle Korrekturen ('Ortskenntnis') anwenden.

Liest die fortlaufende Override-Historie der Gemeinde (siehe shared/overrides.py,
input/overrides/<AGS>.csv) und überschreibt die betroffenen Attribute (Baualter,
Gebäudetyp, Geschossanzahl, Bezugsfläche, Energieträger) je Gebäude -- Join über die
Spalte `OI` (GeoSN-ALKIS-Objektidentifikator, stabil über wiederholte WFS-Abrufe).

Diese Korrekturen kommen aus der Karte (3_VISUALIZE, siehe dortige
/api/building/<id>/override-Route) -- Nutzer mit besserem Wissen über ein konkretes
Gebäude können dort einzelne Attribute direkt editieren. Weil dieser Schritt VOR allen
Compute-Schritten läuft, kaskadiert eine Korrektur automatisch weiter: eine geänderte
Bezugsfläche oder ein geänderter Gebäudetyp ändert dadurch auch den berechneten
Heizwärmebedarf (TABULA-Referenz) und alles, was darauf aufbaut (Endenergie, CO₂).
Energiebedarf selbst ist bewusst NICHT editierbar -- das ist eine Compute-Ausgabe,
keine ETL-Eingabe (siehe shared/overrides.py EDITABLE_ATTRS).

Jetzt letzter ETL-Schritt: kopiert die Ausgabe nach ../2_COMPUTE/computing_inputs/
(Eingabe für die Berechnung).

Eingabe: Standard erste *_schritt6.gpkg unter output/output_step6/
Ausgabe: output/output_step7/<Basis>_schritt7.gpkg sowie Kopie unter
../2_COMPUTE/computing_inputs/

Beispiele:
  python etl_schritt7_overrides.py
  python etl_schritt7_overrides.py output/output_step6/gebaeude_borsdorf_schritt6.gpkg
"""

from __future__ import annotations

import argparse
import glob
import os
import shutil
import sys
from pathlib import Path

import geopandas as gpd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)
COMPUTE_INPUTS_DIR = os.path.join(PROJECT_ROOT, "2_COMPUTE", "computing_inputs")

sys.path.insert(0, PROJECT_ROOT)
from shared.overrides import apply_overrides  # noqa: E402


def _base_stem_from_step6(stem: str) -> str:
    if stem.endswith("_schritt6"):
        return stem[: -len("_schritt6")]
    return stem


def _resolve_input_schritt6(path_arg: str | None) -> str | None:
    if path_arg:
        return path_arg if os.path.isfile(path_arg) else None
    step6 = os.path.join(SCRIPT_DIR, "output", "output_step6", "*_schritt6.gpkg")
    cands = sorted(glob.glob(step6))
    if not cands:
        cands = sorted(glob.glob(os.path.join(SCRIPT_DIR, "output", "output_step6", "*.gpkg")))
    if len(cands) > 1:
        print(
            f"Mehrere GPKG in output/output_step6/ — verwende: {cands[0]} (oder Eingabepfad angeben).",
            file=sys.stderr,
        )
    return cands[0] if cands else None


def _default_output_path(input_path: str) -> str:
    stem = Path(input_path).stem
    base = _base_stem_from_step6(stem)
    return os.path.join(SCRIPT_DIR, "output", "output_step7", f"{base}_schritt7.gpkg")


def _compute_inputs_copy_path(out_path: str) -> str:
    return os.path.join(COMPUTE_INPUTS_DIR, os.path.basename(out_path))


def _pick_layer(gpkg_path: str, layer: str | None) -> str | None:
    if layer:
        return layer
    raw = gpd.list_layers(gpkg_path).name.values
    layers = [n for n in raw if not str(n).startswith(("gpkg_", "rtree_"))]
    return layers[0] if layers else None


def _ensure_parent_dir(path: str) -> None:
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Manuelle Overrides auf Schritt-6-GPKG anwenden und nach Schritt 7 schreiben",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument(
        "input_gpkg", nargs="?", default=None,
        help="Eingabe-GPKG (Standard: erste *_schritt6.gpkg unter output/output_step6/)",
    )
    ap.add_argument("-o", "--output", default=None, help="Ausgabe-GPKG (Standard: output/output_step7/<Basis>_schritt7.gpkg)")
    ap.add_argument("--layer-in", default=None, help="Layer der Eingabe (Standard: erster sinnvoller Layer)")
    ap.add_argument("--layer-out", default=None, help="Layer in der Ausgabe-GPKG (Standard: wie Eingabe)")
    args = ap.parse_args()

    in_path = _resolve_input_schritt6(args.input_gpkg)
    if not in_path:
        print(
            "Keine Eingabe-GPKG: Pfad angeben oder *_schritt6.gpkg unter output/output_step6/ ablegen.",
            file=sys.stderr,
        )
        return 1

    layer_in = _pick_layer(in_path, args.layer_in)
    if not layer_in:
        print("Kein lesbarer Layer in der GPKG.", file=sys.stderr)
        return 1

    gdf = gpd.read_file(in_path, layer=layer_in)

    if "AGS" not in gdf.columns or gdf.empty:
        print("Keine AGS-Spalte oder leerer Datensatz — Overrides übersprungen.", file=sys.stderr)
        n_applied = 0
    else:
        ags = str(gdf["AGS"].iloc[0])
        gdf, n_applied = apply_overrides(gdf, ags)
        print(f"Overrides für AGS {ags}: {n_applied} Attribut-Korrekturen angewendet", file=sys.stderr)

    out_path = args.output or _default_output_path(in_path)
    layer_out = args.layer_out or layer_in
    _ensure_parent_dir(out_path)
    gdf.to_file(out_path, driver="GPKG", layer=layer_out)

    copy_path = _compute_inputs_copy_path(out_path)
    out_abs = os.path.abspath(out_path)
    copy_abs = os.path.abspath(copy_path)
    if os.path.normcase(out_abs) != os.path.normcase(copy_abs):
        _ensure_parent_dir(copy_path)
        shutil.copy2(out_path, copy_path)

    print(f"Overrides: {len(gdf)} Gebäude | {out_path} (Layer: {layer_out})", file=sys.stderr)
    if os.path.normcase(out_abs) != os.path.normcase(copy_abs):
        print(f"Kopie für Compute: {copy_path}", file=sys.stderr)
    else:
        print(f"Bereits unter Compute-Inputs: {copy_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

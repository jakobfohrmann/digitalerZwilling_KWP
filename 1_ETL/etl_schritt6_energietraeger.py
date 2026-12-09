#!/usr/bin/env python3
"""
ETL-Schritt 6: Energieträger der Heizung aus Zensus-Gitter-Häufigkeiten.

ENEKA Karl hat (anders als das Energiezwilling-Pendant) keine Schornsteinfeger-Daten
für beliebige sächsische Gemeinden -- es gibt deshalb keine Tier-1-Quelle. Jedes
Gebäude bekommt seinen Energieträger stochastisch aus den Häufigkeiten der Zensus-
Gitterzelle, in der es liegt (gewichtete Zufallsziehung je Zelle, identisches Verfahren
zu Schritt 4/Baujahr). Kategorien direkt aus dem Destatis-100m-Gitter: Gas, Heizoel,
Holz_Holzpellets, Biomasse_Biogas, Solar_Geothermie_Waermepumpen, Strom, Kohle,
Fernwaerme, kein_Energietraeger.

Datenquelle: input/zensus_heiztraeger/ -- bevorzugt zensus_heiztraeger.gpkg, sonst
erstes *.gpkg (siehe fetch_zensus_heiztraeger_bundesweit.py + preprocess_zensus_heiztraeger.py,
automatisiert über pipeline_dashboard/zensus.py als Teil von "Gemeinde laden").

Jede Zuweisung wird in `energietraeger_quelle` = "zensus_gitter" markiert,
`energietraeger_zensus_gewicht` enthält die normierte Wahrscheinlichkeit der
gezogenen Kategorie -- fehlt die Gitter-Datei oder hat ein Gebäude keine
Gitterzuordnung, bleiben beide Spalten leer (NaN), kein Fallback.

Letzter ETL-Schritt: kopiert die Ausgabe zusätzlich nach ../2_COMPUTE/computing_inputs/
(Eingabe für die Berechnung) -- Schritt 5 (Gebäudetyp) tut das bewusst nicht mehr.

Eingabe: Standard erste *_schritt5.gpkg unter output/output_step5/
Ausgabe: output/output_step6/<Basis>_schritt6.gpkg sowie Kopie unter
../2_COMPUTE/computing_inputs/

Beispiele:
  python etl_schritt6_energietraeger.py
  python etl_schritt6_energietraeger.py output/output_step5/gebaeude_borsdorf_schritt5.gpkg
"""

from __future__ import annotations

import argparse
import glob
import os
import shutil
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)
COMPUTE_INPUTS_DIR = os.path.join(PROJECT_ROOT, "2_COMPUTE", "computing_inputs")
DIR_ZENSUS_HEIZTRAEGER = os.path.join(SCRIPT_DIR, "input", "zensus_heiztraeger")

_HEIZTRAEGER_KATEGORIEN: tuple[str, ...] = (
    "Gas",
    "Heizoel",
    "Holz_Holzpellets",
    "Biomasse_Biogas",
    "Solar_Geothermie_Waermepumpen",
    "Strom",
    "Kohle",
    "Fernwaerme",
    "kein_Energietraeger",
)
_HEIZTRAEGER_TOTAL_COL = "Insgesamt_Energietraeger"


def _list_gpkg_sorted(directory: str) -> list[str]:
    if not os.path.isdir(directory):
        return []
    return sorted(glob.glob(os.path.join(directory, "*.gpkg")))


def resolve_zensus_heiztraeger_gpkg(directory: str | None = None) -> str | None:
    """Bevorzugt zensus_heiztraeger.gpkg, sonst erstes *.gpkg im Ordner."""
    d = directory if directory is not None else DIR_ZENSUS_HEIZTRAEGER
    preferred = os.path.join(d, "zensus_heiztraeger.gpkg")
    if os.path.isfile(preferred):
        return preferred
    files = _list_gpkg_sorted(d)
    return files[0] if files else None


def _base_stem_from_step5(stem: str) -> str:
    if stem.endswith("_schritt5"):
        return stem[: -len("_schritt5")]
    return stem


def _resolve_input_schritt5(path_arg: str | None) -> str | None:
    if path_arg:
        return path_arg if os.path.isfile(path_arg) else None
    step5 = os.path.join(SCRIPT_DIR, "output", "output_step5", "*_schritt5.gpkg")
    cands = sorted(glob.glob(step5))
    if not cands:
        cands = sorted(glob.glob(os.path.join(SCRIPT_DIR, "output", "output_step5", "*.gpkg")))
    if len(cands) > 1:
        print(
            f"Mehrere GPKG in output/output_step5/ — verwende: {cands[0]} (oder Eingabepfad angeben).",
            file=sys.stderr,
        )
    return cands[0] if cands else None


def _default_output_path(input_path: str) -> str:
    stem = Path(input_path).stem
    base = _base_stem_from_step5(stem)
    return os.path.join(SCRIPT_DIR, "output", "output_step6", f"{base}_schritt6.gpkg")


def _compute_inputs_copy_path(out_path: str) -> str:
    """Gleicher Dateiname wie Schritt-6-Ausgabe, unter 2_COMPUTE/computing_inputs/."""
    return os.path.join(COMPUTE_INPUTS_DIR, os.path.basename(out_path))


def _pick_layer(gpkg_path: str, layer: str | None) -> str | None:
    if layer:
        return layer
    raw = gpd.list_layers(gpkg_path).name.values
    layers = [n for n in raw if not str(n).startswith(("gpkg_", "rtree_"))]
    return layers[0] if layers else None


def assign_energietraeger_from_gitter(gdf_gebaeude, gpkg_gitter_path: str | None = None):
    """Weist jedem Gebäude per gewichteter Zufallsziehung aus den Zensus-Gitter-
    Häufigkeiten einen Energieträger zu -- identisches Verfahren zu
    etl_schritt4_baujahr.py:assign_baujahr_from_gitter, nur ohne Mittelwert-Mapping
    (die Kategorie-Bezeichnung selbst ist der Zielwert, kein numerischer Jahreswert)."""
    if gpkg_gitter_path is None:
        gpkg_gitter_path = resolve_zensus_heiztraeger_gpkg()

    gdf_gebaeude["energietraeger"] = None
    gdf_gebaeude["energietraeger_quelle"] = None
    gdf_gebaeude["energietraeger_zensus_gewicht"] = np.nan

    if not gpkg_gitter_path or not os.path.isfile(gpkg_gitter_path):
        print(
            f"Zensus-Heiztraeger-Gitter: keine Datei in {DIR_ZENSUS_HEIZTRAEGER} — überspringe.",
            file=sys.stderr,
        )
        return gdf_gebaeude

    print(f"Lade Zensus-Heiztraeger-Gitter: {gpkg_gitter_path} …", file=sys.stderr)
    try:
        gdf_gitter = gpd.read_file(gpkg_gitter_path)
        print(f"{len(gdf_gitter)} Gitterzellen geladen", file=sys.stderr)
    except Exception as e:
        print(f"Fehler beim Einlesen der Gitter-Datei: {e}", file=sys.stderr)
        return gdf_gebaeude

    missing_cols = [c for c in _HEIZTRAEGER_KATEGORIEN if c not in gdf_gitter.columns]
    if missing_cols or _HEIZTRAEGER_TOTAL_COL not in gdf_gitter.columns:
        print(
            f"Warnung: Erwartete Spalten fehlen in der Gitter-Datei: "
            f"{missing_cols + ([] if _HEIZTRAEGER_TOTAL_COL in gdf_gitter.columns else [_HEIZTRAEGER_TOTAL_COL])}. "
            f"Vorhanden: {list(gdf_gitter.columns)}",
            file=sys.stderr,
        )
        return gdf_gebaeude

    gdf_gebaeude_work = gdf_gebaeude.copy()
    if gdf_gebaeude_work.crs != gdf_gitter.crs:
        print(
            f"Konvertiere CRS: Gebäude {gdf_gebaeude_work.crs} -> Gitter {gdf_gitter.crs}",
            file=sys.stderr,
        )
        gdf_gebaeude_work = gdf_gebaeude_work.to_crs(gdf_gitter.crs)

    for col in _HEIZTRAEGER_KATEGORIEN:
        gdf_gitter[col] = pd.to_numeric(gdf_gitter[col], errors="coerce").fillna(0)
    gdf_gitter[_HEIZTRAEGER_TOTAL_COL] = pd.to_numeric(
        gdf_gitter[_HEIZTRAEGER_TOTAL_COL], errors="coerce"
    ).fillna(0)

    print("Räumlicher Join Gebäude ↔ Gitter …", file=sys.stderr)
    gdf_joined = gpd.sjoin(
        gdf_gebaeude_work[["geometry"]],
        gdf_gitter[["geometry"] + list(_HEIZTRAEGER_KATEGORIEN) + [_HEIZTRAEGER_TOTAL_COL]],
        how="left",
        predicate="intersects",
    )

    gitter_count = 0
    gitter_eindeutig_count = 0
    gitter_mehrdeutig_count = 0
    keine_gitter_count = 0
    mehrfach_gitter_count = 0

    print("Weise Energieträger aus Gitter-Häufigkeiten zu …", file=sys.stderr)

    for idx in gdf_gebaeude.index:
        joined_rows = gdf_joined[gdf_joined.index == idx]
        if len(joined_rows) == 0:
            keine_gitter_count += 1
            continue

        if len(joined_rows) > 1:
            mehrfach_gitter_count += 1
            gebaeude_geom = gdf_gebaeude_work.loc[idx, "geometry"]
            gebaeude_flaeche = gebaeude_geom.area
            max_overlap_ratio = 0
            best_gitter_idx = joined_rows.index[0]

            for i, gitter_row in joined_rows.iterrows():
                gitter_geom = gitter_row.geometry
                intersection = gebaeude_geom.intersection(gitter_geom)
                overlap_ratio = 0 if intersection.is_empty else intersection.area / gebaeude_flaeche
                if overlap_ratio > max_overlap_ratio:
                    max_overlap_ratio = overlap_ratio
                    best_gitter_idx = i

            gitter_row = joined_rows.loc[best_gitter_idx]
            if isinstance(gitter_row, pd.DataFrame):
                gitter_row = gitter_row.iloc[0]
        else:
            gitter_row = joined_rows.iloc[0]

        total = gitter_row[_HEIZTRAEGER_TOTAL_COL]
        try:
            total = float(total)
        except (ValueError, TypeError):
            total = np.nan

        if pd.isna(total) or total == 0:
            keine_gitter_count += 1
            continue

        probs = []
        kategorien = []
        for kategorie in _HEIZTRAEGER_KATEGORIEN:
            anzahl = gitter_row[kategorie]
            try:
                anzahl = float(anzahl) if pd.notna(anzahl) else 0
            except (ValueError, TypeError):
                anzahl = 0
            if anzahl > 0:
                wahrscheinlichkeit = min(anzahl / total, 1.0)
                probs.append(wahrscheinlichkeit)
                kategorien.append(kategorie)

        if not kategorien:
            keine_gitter_count += 1
            continue

        max_prob = max(probs)
        ist_eindeutig = max_prob == 1.0

        probs = np.array(probs)
        probs = probs / probs.sum()

        chosen_idx = np.random.choice(len(kategorien), p=probs)
        gdf_gebaeude.loc[idx, "energietraeger"] = kategorien[chosen_idx]
        gdf_gebaeude.loc[idx, "energietraeger_quelle"] = "zensus_gitter"
        gdf_gebaeude.loc[idx, "energietraeger_zensus_gewicht"] = probs[chosen_idx]
        gitter_count += 1

        if ist_eindeutig:
            gitter_eindeutig_count += 1
        else:
            gitter_mehrdeutig_count += 1

    print(
        f"{gitter_count} Gebäude: Energieträger aus Zensus-Gitter "
        f"({gitter_eindeutig_count} eindeutig, {gitter_mehrdeutig_count} mehrdeutig)",
        file=sys.stderr,
    )
    if mehrfach_gitter_count > 0:
        print(f"  {mehrfach_gitter_count} Gebäude in mehreren Gitterzellen (größte Überlappung)", file=sys.stderr)
    if keine_gitter_count > 0:
        print(f"  {keine_gitter_count} Gebäude ohne Gitterzuordnung / leere Zelle", file=sys.stderr)

    return gdf_gebaeude


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Energieträger (Zensus-Gitter) aus Schritt-5-GPKG berechnen und nach Schritt 6 schreiben",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument(
        "input_gpkg", nargs="?", default=None,
        help="Eingabe-GPKG (Standard: erste *_schritt5.gpkg unter output/output_step5/)",
    )
    ap.add_argument("-o", "--output", default=None, help="Ausgabe-GPKG (Standard: output/output_step6/<Basis>_schritt6.gpkg)")
    ap.add_argument("--layer-in", default=None, help="Layer der Eingabe (Standard: erster sinnvoller Layer)")
    ap.add_argument("--layer-out", default=None, help="Layer in der Ausgabe-GPKG (Standard: wie Eingabe)")
    ap.add_argument(
        "--zensus", default=None,
        help="Zensus-Heiztraeger-GPKG (Standard: zensus_heiztraeger.gpkg oder erstes *.gpkg unter input/zensus_heiztraeger/)",
    )
    ap.add_argument("--zensus-dir", default=DIR_ZENSUS_HEIZTRAEGER, help="Ordner für Zensus-Heiztraeger-*.gpkg")
    args = ap.parse_args()

    in_path = _resolve_input_schritt5(args.input_gpkg)
    if not in_path:
        print(
            "Keine Eingabe-GPKG: Pfad angeben oder *_schritt5.gpkg unter output/output_step5/ ablegen.",
            file=sys.stderr,
        )
        return 1

    layer_in = _pick_layer(in_path, args.layer_in)
    if not layer_in:
        print("Kein lesbarer Layer in der GPKG.", file=sys.stderr)
        return 1

    gdf = gpd.read_file(in_path, layer=layer_in)

    zensus_path = args.zensus
    if not zensus_path:
        preferred = os.path.join(args.zensus_dir, "zensus_heiztraeger.gpkg")
        zensus_path = preferred if os.path.isfile(preferred) else None
        if not zensus_path:
            files = _list_gpkg_sorted(args.zensus_dir)
            zensus_path = files[0] if files else None

    gdf = assign_energietraeger_from_gitter(gdf, gpkg_gitter_path=zensus_path)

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

    print(f"Energieträger: {len(gdf)} Gebäude | {out_path} (Layer: {layer_out})", file=sys.stderr)
    if os.path.normcase(out_abs) != os.path.normcase(copy_abs):
        print(f"Kopie für Compute: {copy_path}", file=sys.stderr)
    else:
        print(f"Bereits unter Compute-Inputs: {copy_path}", file=sys.stderr)
    return 0


def _ensure_parent_dir(path: str) -> None:
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())

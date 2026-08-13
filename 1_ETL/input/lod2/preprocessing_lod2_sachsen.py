#!/usr/bin/env python3
"""
Pre-Processing: Traufhöhe und Firsthöhe aus Sachsen-LoD2-CityGML extrahieren.

Liest alle GML-Dateien aus den Gemeinde-Unterordnern von input/lod2/ (z. B.
input/lod2/Borsdorf/*.gml) und extrahiert für jedes bldg:Building
(BuildingParts werden ignoriert) die Gebäudefußabdrucks-Geometrie aus der
GroundSurface sowie Trauf- und Firsthöhe aus den RoofSurface-Z-Koordinaten.

Methode ("Dach wegschneiden", identisch zum Energiezwilling-Ansatz für
Leipzig, siehe input/3D_Modelle_cityGML/preprocessing_lod2_leipzig.py dort):
  traufhoehe_m = min(Z aller RoofSurface-Koordinaten) − min(Z der GroundSurface)
  firsthoehe_m = max(Z aller RoofSurface-Koordinaten) − min(Z der GroundSurface)

Unterschied zu Leipzig: Die sächsischen LoD2-Kacheln (GeoSN-Batchdownload)
führen kein generisches Attribut "Dachform", sondern "Dachtyp_tdc" (wie schon
bei den LOD1-Kacheln in input/lod1/ genutzt) — deshalb wird hier
"Dachtyp_tdc" statt "Dachform" gelesen.

Ausgabe: input/lod2/lod2_traufhoehe.gpkg (EPSG:25833)

Verwendung:
  python input/lod2/preprocessing_lod2_sachsen.py
  python input/lod2/preprocessing_lod2_sachsen.py --output /pfad/ausgabe.gpkg
"""

from __future__ import annotations

import argparse
import glob
import os
import sys

import geopandas as gpd
import numpy as np
from shapely.geometry import Polygon

try:
    import lxml.etree as ET
except ImportError:
    print("lxml nicht installiert: pip install lxml", file=sys.stderr)
    sys.exit(1)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUTPUT = os.path.join(SCRIPT_DIR, "lod2_traufhoehe.gpkg")
CRS = "EPSG:25833"

_BLDG = "http://www.opengis.net/citygml/building/1.0"
_GML = "http://www.opengis.net/gml"
_GEN = "http://www.opengis.net/citygml/generics/1.0"

TAG_BUILDING = f"{{{_BLDG}}}Building"
TAG_BOUNDED_BY = f"{{{_BLDG}}}boundedBy"
TAG_GROUND = f"{{{_BLDG}}}GroundSurface"
TAG_ROOF = f"{{{_BLDG}}}RoofSurface"
TAG_POSLIST = f"{{{_GML}}}posList"
TAG_STR_ATTR = f"{{{_GEN}}}stringAttribute"
TAG_VALUE = f"{{{_GEN}}}value"
ATTR_GML_ID = f"{{{_GML}}}id"


def _parse_poslist_z(text: str) -> list[float]:
    """'x y z x y z ...' → Liste der Z-Werte."""
    vals = np.fromstring(text.strip(), sep=" ").reshape(-1, 3)
    return vals[:, 2].tolist()


def _parse_poslist_xy(text: str) -> np.ndarray:
    """'x y z x y z ...' → Array shape (n, 2) der XY-Koordinaten."""
    vals = np.fromstring(text.strip(), sep=" ").reshape(-1, 3)
    return vals[:, :2]


def _extract_buildings(gml_path: str, gemeinde: str) -> list[dict]:
    rows: list[dict] = []

    context = ET.iterparse(gml_path, events=("end",), tag=TAG_BUILDING)
    for _, elem in context:
        gml_id = elem.get(ATTR_GML_ID, "")

        # Attribut Dachtyp_tdc aus direkten Kindelementen (Sachsen-Pendant zu Leipzigs "Dachform")
        dachtyp: str | None = None
        for attr_el in elem.iterchildren(TAG_STR_ATTR):
            name = attr_el.get("name", "")
            val_el = attr_el.find(TAG_VALUE)
            if val_el is None or not val_el.text:
                continue
            if name == "Dachtyp_tdc":
                dachtyp = val_el.text.strip()

        # Nur bldg:boundedBy als direkte Kinder — BuildingParts werden damit übersprungen
        ground_z: list[float] = []
        ground_xy: np.ndarray | None = None
        roof_z_min: list[float] = []
        roof_z_max: list[float] = []

        for bounded in elem.iterchildren(TAG_BOUNDED_BY):
            for surface in bounded:
                stype = surface.tag
                if stype not in (TAG_GROUND, TAG_ROOF):
                    continue

                z_vals: list[float] = []
                first_xy: np.ndarray | None = None
                for poslist_el in surface.iter(TAG_POSLIST):
                    txt = poslist_el.text
                    if not txt or not txt.strip():
                        continue
                    z_vals.extend(_parse_poslist_z(txt))
                    if first_xy is None:
                        first_xy = _parse_poslist_xy(txt)

                if not z_vals:
                    continue

                if stype == TAG_GROUND:
                    ground_z.extend(z_vals)
                    if ground_xy is None and first_xy is not None:
                        ground_xy = first_xy
                else:
                    roof_z_min.append(min(z_vals))
                    roof_z_max.append(max(z_vals))

        # Speicher freigeben
        elem.clear()
        parent = elem.getparent()
        if parent is not None:
            parent.remove(elem)

        if not ground_z or not roof_z_min:
            continue

        terrain = min(ground_z)
        traufe = min(roof_z_min)
        first = max(roof_z_max)

        geom: Polygon | None = None
        if ground_xy is not None and len(ground_xy) >= 3:
            try:
                geom = Polygon(ground_xy)
                if not geom.is_valid:
                    geom = geom.buffer(0)
            except Exception:
                geom = None

        grundriss_m2 = round(geom.area, 1) if geom is not None else None

        rows.append({
            "lod2_gml_id": gml_id,
            "lod2_gemeinde": gemeinde,
            "lod2_dachtyp_tdc": dachtyp,
            "lod2_grundriss_m2": grundriss_m2,
            "lod2_traufhoehe_m": round(traufe - terrain, 3),
            "lod2_firsthoehe_m": round(first - terrain, 3),
            "lod2_terrain_abs_m": round(terrain, 3),
            "geometry": geom,
        })

    return rows


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Traufhöhe + Firsthöhe aus Sachsen-LoD2-CityGML → GPKG",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument(
        "-o", "--output",
        default=DEFAULT_OUTPUT,
        help=f"Ausgabe-GPKG (Standard: {DEFAULT_OUTPUT})",
    )
    args = ap.parse_args()

    gemeinde_dirs = sorted(
        d for d in glob.glob(os.path.join(SCRIPT_DIR, "*"))
        if os.path.isdir(d)
    )
    gml_files = [
        (path, os.path.basename(d))
        for d in gemeinde_dirs
        for path in sorted(glob.glob(os.path.join(d, "*.gml")))
    ]
    if not gml_files:
        print(f"Keine GML-Dateien gefunden unter: {SCRIPT_DIR}/<Gemeinde>/*.gml", file=sys.stderr)
        return 1

    print(f"Verarbeite {len(gml_files)} GML-Dateien …", file=sys.stderr)

    all_rows: list[dict] = []
    for i, (gml_path, gemeinde) in enumerate(gml_files, 1):
        name = os.path.basename(gml_path)
        rows = _extract_buildings(gml_path, gemeinde)
        all_rows.extend(rows)
        print(f"  [{i:3d}/{len(gml_files)}] {gemeinde}/{name}: {len(rows)} Gebäude", file=sys.stderr)

    print(f"Gesamt extrahiert: {len(all_rows)} Gebäude", file=sys.stderr)

    if not all_rows:
        print("Keine Gebäude extrahiert — Ausgabe wird nicht geschrieben.", file=sys.stderr)
        return 1

    gdf = gpd.GeoDataFrame(all_rows, crs=CRS)
    n_before = len(gdf)
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    n_dropped = n_before - len(gdf)
    if n_dropped:
        print(f"  {n_dropped} Gebäude ohne gültige Geometrie übersprungen.", file=sys.stderr)

    out_path = args.output
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    if os.path.isfile(out_path):
        os.remove(out_path)
    gdf.to_file(out_path, driver="GPKG", layer="lod2_traufhoehe")

    trauf_ok = int(gdf["lod2_traufhoehe_m"].notna().sum())
    print(
        f"Gespeichert: {out_path}\n"
        f"  {len(gdf):,} Gebäude, {trauf_ok:,} mit Traufhöhe",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

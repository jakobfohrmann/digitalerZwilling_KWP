#!/usr/bin/env python3
"""
LOD2-Kacheln aus dem Eingangsordner (input/lod2_eingang/) automatisch anhand
ihrer tatsächlichen räumlichen Lage den passenden Gemeinde-Unterordnern unter
input/lod2/<Gemeinde>/ zuordnen -- damit man einfach ALLE vom
GeoSN-Batch-Download heruntergeladenen Kacheln ungesichtet in einen einzigen
Ordner werfen kann, ganz ohne sie vorher nach Gemeinde zu trennen.
preprocessing_lod2_sachsen.py erwartet genau dieses Gemeinde-Unterordner-Layout
und bleibt unveraendert.

input/lod2_eingang/ liegt bewusst NEBEN (nicht unter) input/lod2/, da
preprocessing_lod2_sachsen.py jeden Unterordner von input/lod2/ als Gemeinde
interpretiert (glob SCRIPT_DIR/*) -- ein Eingangsordner dort wuerde faelschlich
mitverarbeitet.

Liest je Kachel nur die gml:Envelope am Dateianfang (kein voller
Geometrie-Parse -- die Kacheln koennen mehrere zehntausend Gebaeude enthalten)
und schneidet das gegen die sachsenweiten Gemeindegrenzen (Cache aus
fetch_gebaeude_wfs.py, WFS-Dienst des GeoSN, siehe dortiger Docstring). Eine
Kachel kann mehrere Gemeinden ueberlappen (Grenzkacheln) -- landet dann in
jedem betroffenen Gemeinde-Ordner (kopiert, nicht verschoben: Original bleibt
im Eingangsordner, erneutes Sortieren nach weiteren Uploads bleibt dadurch
idempotent, ueberspringt bereits einsortierte Dateien).

Verwendung:
  python input/lod2/sort_lod2_tiles.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import lxml.etree as ET
from shapely.geometry import box

SCRIPT_DIR = Path(__file__).resolve().parent
EINGANG_DIR = SCRIPT_DIR.parent / "lod2_eingang"
ALKIS_DIR = SCRIPT_DIR.parent / "grundkarte_liegenschaftskataster"

sys.path.insert(0, str(ALKIS_DIR))
from fetch_gebaeude_wfs import _slugify, load_verwaltungseinheiten  # noqa: E402

_GML_NS = "http://www.opengis.net/gml"
TAG_ENVELOPE = f"{{{_GML_NS}}}Envelope"
TAG_LOWER = f"{{{_GML_NS}}}lowerCorner"
TAG_UPPER = f"{{{_GML_NS}}}upperCorner"


def _read_envelope(gml_path: Path) -> tuple[float, float, float, float] | None:
    """Gesamt-Bbox der Kachel aus ALLEN gml:Envelope-Elementen (nicht nur dem ersten!) --
    diese Sachsen-Kacheln haben keine Wurzel-boundedBy fürs ganze Tile, nur je eine
    Envelope pro Gebäude; die erste allein wäre nur die Bbox des ersten Gebäudes (ein
    paar Meter), nicht der Kachel (hunderte Meter). Union über alle Envelopes ist
    weiterhin viel billiger als ein voller Geometrie-Parse."""
    minx = miny = float("inf")
    maxx = maxy = float("-inf")
    found = False
    for _, elem in ET.iterparse(str(gml_path), events=("end",), tag=TAG_ENVELOPE):
        lower = elem.find(TAG_LOWER)
        upper = elem.find(TAG_UPPER)
        if lower is None or upper is None or not lower.text or not upper.text:
            continue
        lx, ly = (float(v) for v in lower.text.split()[:2])
        ux, uy = (float(v) for v in upper.text.split()[:2])
        minx, miny = min(minx, lx), min(miny, ly)
        maxx, maxy = max(maxx, ux), max(maxy, uy)
        found = True
        elem.clear()
    return (minx, miny, maxx, maxy) if found else None


def main() -> int:
    if not EINGANG_DIR.is_dir():
        print(f"Kein Eingangsordner: {EINGANG_DIR}", file=sys.stderr)
        return 0

    tiles = sorted(EINGANG_DIR.glob("*.gml"))
    if not tiles:
        print("Keine .gml-Dateien im Eingangsordner -- nichts zu sortieren.", file=sys.stderr)
        return 0

    gemeinden = load_verwaltungseinheiten().to_crs("EPSG:25833")

    n_sortiert = 0
    for tile in tiles:
        bbox = _read_envelope(tile)
        if bbox is None:
            print(f"[WARNUNG] {tile.name}: keine gml:Envelope gefunden, übersprungen.", file=sys.stderr)
            continue
        treffer = gemeinden[gemeinden.intersects(box(*bbox))]
        if treffer.empty:
            print(f"[WARNUNG] {tile.name}: Kachel-Bbox {bbox} liegt in keiner sächsischen Gemeinde.", file=sys.stderr)
            continue

        ziele = sorted(treffer["name"].tolist())
        for name in ziele:
            dest_dir = SCRIPT_DIR / _slugify(name)
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / tile.name
            if dest.is_file():
                continue
            shutil.copy2(tile, dest)
        print(f"{tile.name} -> {', '.join(_slugify(n) for n in ziele)}", file=sys.stderr)
        n_sortiert += 1

    print(f"\n✓ {n_sortiert}/{len(tiles)} Kacheln sortiert.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

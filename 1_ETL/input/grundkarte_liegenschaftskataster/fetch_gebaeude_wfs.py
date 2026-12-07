#!/usr/bin/env python3
"""
Gebäude für eine Gemeinde vom offenen ALKIS-WFS (vereinfachtes Schema) des GeoSN laden --
ersetzt preprocess_filter_gemeinde.py für alle Gemeinden, bei denen man nicht mehr auf
den manuell heruntergeladenen gpkg_raw-Gesamtdatensatz angewiesen sein will.

Dienst: https://geodienste.sachsen.de/aaa/public_alkis/vereinf/wfs (WFS 2.0.0, kostenfrei,
Quellenangabe "Landesamt für Geobasisinformation Sachsen (GeoSN)" erforderlich).
FeatureTypes: ave:VerwaltungsEinheit (Gemeindegrenzen, Attribut 'ags'), ave:GebaeudeBauwerk
(Gebäude, Attribut 'gmdschl' = identischer Gemeindeschlüssel direkt am Gebäude -- kein
räumlicher Clip gegen die Gemeindegrenze nötig, reines Attribut-Filtern reicht und ist
exakter als Bbox+Clip).

WICHTIG: Server-WAF blockt sowohl GET mit FILTER= als auch POST mit XML-Filter-Body
(HTTP 400, Sachsen-Atlas-Fehlerseite statt WFS-Exception) -- deshalb wird NICHT
serverseitig nach ags/name gefiltert. Stattdessen:
  1. ave:VerwaltungsEinheit einmalig komplett laden (nur 435 Features sachsenweit,
     passt ohne Kachelung in ein Request) und lokal cachen
     (verwaltungseinheiten_sachsen.gpkg neben diesem Skript).
  2. Die gesuchte Gemeinde lokal per ags nachschlagen, ihre Bounding-Box als
     räumlichen Suchraum für GebaeudeBauwerk nutzen (Bbox-Filter funktioniert beim
     WAF einwandfrei, nur Attribut-Filter ist das Problem).
  3. Die zurückgegebenen Gebäude lokal nach gmdschl == ags filtern (nicht nach der
     ungenaueren räumlichen Gemeindegrenze).

Spalten-Mapping auf das bestehende gpkg_filtered-Schema (AGS/OI/GFK/geometry), damit
etl_schritt1_spatial_join.py / etl_schritt2_filter_gebaeudefunktion.py unverändert
funktionieren: gmdschl->AGS, oid (ohne "BL"-Suffix)->OI, gfkzshh->GFK.

Verwendung:
  cd <Projektroot>
  python 1_ETL/input/grundkarte_liegenschaftskataster/fetch_gebaeude_wfs.py --ags 14729060
  python 1_ETL/input/grundkarte_liegenschaftskataster/fetch_gebaeude_wfs.py --name Borsdorf
"""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import geopandas as gpd
import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent.parent.parent

WFS_URL = "https://geodienste.sachsen.de/aaa/public_alkis/vereinf/wfs"
CRS = "EPSG:25833"
MAX_FEATURES = 20_000
USER_AGENT = "Mozilla/5.0 (compatible; ENEKA-Karl-ETL/1.0)"

VERWALTUNGSEINHEITEN_CACHE = SCRIPT_DIR / "verwaltungseinheiten_sachsen.gpkg"
GPKG_FILTERED_DIR = SCRIPT_DIR / "gpkg_filtered"


def _wfs_get(typename: str, extra: str = "") -> gpd.GeoDataFrame:
    url = (
        f"{WFS_URL}?service=WFS&version=2.0.0&request=GetFeature&typenames={typename}"
        f"&count={MAX_FEATURES}{extra}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = resp.read()
    with tempfile.NamedTemporaryFile(suffix=".gml", delete=False) as tmp:
        tmp.write(body)
        tmp_path = tmp.name
    try:
        gdf = gpd.read_file(tmp_path)
    finally:
        Path(tmp_path).unlink(missing_ok=True)
    return gdf


def load_verwaltungseinheiten(force_refresh: bool = False) -> gpd.GeoDataFrame:
    """Gemeindegrenzen sachsenweit -- einmalig laden, danach aus dem Cache lesen.
    435 Features gesamt (418 Gemeinden + Kreise/Regierungsbezirke/Land), passt in
    ein Request ohne Kachelung."""
    if VERWALTUNGSEINHEITEN_CACHE.is_file() and not force_refresh:
        return gpd.read_file(VERWALTUNGSEINHEITEN_CACHE)

    print("Lade Verwaltungseinheiten (einmalig, sachsenweit) …", file=sys.stderr)
    gdf = _wfs_get("ave:VerwaltungsEinheit")
    gdf = gdf[gdf["art"] == "Gemeinde"].copy()
    gdf["ags"] = gdf["ags"].astype("Int64")
    gdf.to_file(VERWALTUNGSEINHEITEN_CACHE, driver="GPKG", layer="verwaltungseinheiten")
    print(f"  {len(gdf)} Gemeinden gecacht: {VERWALTUNGSEINHEITEN_CACHE}", file=sys.stderr)
    return gdf


def _fetch_gebaeude_tile(bbox: tuple[float, float, float, float], depth: int = 0) -> list[gpd.GeoDataFrame]:
    minx, miny, maxx, maxy = bbox
    indent = "  " * depth
    print(f"{indent}Kachel {bbox} …", file=sys.stderr)
    gdf = _wfs_get(
        "ave:GebaeudeBauwerk",
        extra=f"&bbox={minx},{miny},{maxx},{maxy},urn:ogc:def:crs:EPSG::25833",
    )
    print(f"{indent}  -> {len(gdf)} Gebäude", file=sys.stderr)
    time.sleep(0.5)

    if len(gdf) < MAX_FEATURES:
        return [gdf] if len(gdf) > 0 else []
    if depth >= 6:
        sys.exit(f"[FEHLER] Kachel {bbox} erreicht bei Tiefe {depth} immer noch das Limit -- Abbruch.")
    midx, midy = (minx + maxx) / 2, (miny + maxy) / 2
    quadranten = [
        (minx, miny, midx, midy), (midx, miny, maxx, midy),
        (minx, midy, midx, maxy), (midx, midy, maxx, maxy),
    ]
    out: list[gpd.GeoDataFrame] = []
    for q in quadranten:
        out.extend(_fetch_gebaeude_tile(q, depth + 1))
    return out


def get_gemeinde_boundary(ags: int) -> gpd.GeoDataFrame:
    """Eine Zeile (Gemeindegrenze) aus dem Verwaltungseinheiten-Cache, EPSG:25833 --
    wiederverwendet u.a. von der Dashboard-Zensus-Filterung (ags_fetch.py), damit die
    Gemeindegrenze nicht zweimal vom WFS geholt werden muss."""
    ve = load_verwaltungseinheiten()
    gemeinde = ve[ve["ags"] == ags]
    if gemeinde.empty:
        sys.exit(f"[FEHLER] AGS {ags} nicht unter den {len(ve)} sächsischen Gemeinden gefunden.")
    return gemeinde.to_crs(CRS)


def fetch_gebaeude_fuer_gemeinde(ags: int) -> gpd.GeoDataFrame:
    gemeinde = get_gemeinde_boundary(ags)
    name = str(gemeinde.iloc[0]["name"])
    bbox = tuple(gemeinde.total_bounds)
    print(f"Gemeinde: {name} (AGS {ags}) | BBox: {bbox}", file=sys.stderr)

    teile = _fetch_gebaeude_tile(bbox)
    if not teile:
        sys.exit(f"[FEHLER] Keine Gebäude im BBox-Bereich von {name} gefunden.")
    gdf = gpd.GeoDataFrame(pd.concat(teile, ignore_index=True), crs=teile[0].crs)
    gdf = gdf.drop_duplicates(subset="gml_id").reset_index(drop=True)
    gdf = gdf.to_crs(CRS)

    # Attribut-Filter statt räumlichem Clip: gmdschl ist der Gemeindeschlüssel direkt
    # am Gebäude, exakter als ein Clip gegen die (ggf. leicht generalisierte) Grenze.
    gdf["gmdschl"] = pd.to_numeric(gdf["gmdschl"], errors="coerce").astype("Int64")
    vor = len(gdf)
    gdf = gdf[gdf["gmdschl"] == ags].copy()
    print(f"Nach gmdschl-Filter: {len(gdf)}/{vor} Gebäude gehören zu {name}.", file=sys.stderr)

    out = gpd.GeoDataFrame(
        {
            "AGS": gdf["gmdschl"].astype(str),
            "OI": gdf["oid"].astype(str).str.removesuffix("BL"),
            "GFK": gdf["gfkzshh"],
            "geometry": gdf.geometry,
        },
        crs=CRS,
    )
    out.attrs["gemeinde_name"] = name
    return out


def _slugify(name: str) -> str:
    """Dateiname-/Layer-sicher: Gemeindenamen koennen '/' enthalten (z.B. 'Trebsen/Mulde'),
    was sonst als Pfadtrenner missverstanden wuerde -- alles ausser a-z0-9 wird zu '_'."""
    s = name.strip().lower()
    for src, dst in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(src, dst)
    s = re.sub(r"[^a-z0-9]+", "_", s)
    return s.strip("_")


def resolve_ags(ags: int | None, name: str | None) -> int:
    """Wie die CLI-Namensauflösung unten, aber als importierbare Funktion (siehe
    pipeline_dashboard/ags_fetch.py, das denselben Mechanismus braucht)."""
    if ags is not None:
        return int(ags)
    ve = load_verwaltungseinheiten()
    needle = (name or "").casefold()
    matches = ve[ve["name"].str.casefold() == needle]
    if matches.empty:
        matches = ve[ve["name"].str.casefold().str.contains(needle, regex=False)]
    if matches.empty:
        sys.exit(f"[FEHLER] Keine Gemeinde mit Namen {name!r} gefunden.")
    if len(matches) > 1:
        treffer = list(zip(matches["name"], matches["ags"]))
        sys.exit(f"[FEHLER] Name {name!r} ist nicht eindeutig: {treffer} -- --ags nutzen.")
    return int(matches.iloc[0]["ags"])


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Gebäude einer sächsischen Gemeinde vom ALKIS-WFS (GeoSN) laden.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--ags", type=int, help="Amtlicher Gemeindeschlüssel, z.B. 14729060")
    group.add_argument("--name", help="Gemeindename, z.B. Borsdorf (muss eindeutig sein)")
    ap.add_argument(
        "-o", "--output", default=None,
        help=f"Ausgabe-GPKG (Standard: {GPKG_FILTERED_DIR}/<gemeinde>.gpkg)",
    )
    ap.add_argument(
        "--refresh-verwaltungseinheiten", action="store_true",
        help="Gemeindegrenzen-Cache neu vom WFS laden statt lokale Kopie zu nutzen",
    )
    ap.add_argument(
        "--export-boundary", default=None, metavar="PFAD",
        help="Nur die Gemeindegrenze (kein Gebäude-Fetch) als GPKG exportieren -- für "
             "Aufrufer wie pipeline_dashboard/ags_fetch.py, die geopandas NICHT im "
             "eigenen (Multithread-)Prozess laden wollen (siehe dortiger Docstring: "
             "fork()+natives-GDAL-Hazard, wenn ein Hintergrund-Thread danach Subprozesse startet).",
    )
    args = ap.parse_args()

    if args.refresh_verwaltungseinheiten:
        load_verwaltungseinheiten(force_refresh=True)

    ags = resolve_ags(args.ags, args.name)

    if args.export_boundary:
        boundary = get_gemeinde_boundary(ags)
        Path(args.export_boundary).parent.mkdir(parents=True, exist_ok=True)
        boundary.to_file(args.export_boundary, driver="GPKG")
        print(f"AGS={ags} NAME={boundary.iloc[0]['name']}")
        return 0

    gdf = fetch_gebaeude_fuer_gemeinde(ags)
    name = gdf.attrs.get("gemeinde_name", str(ags))

    out_path = Path(args.output) if args.output else GPKG_FILTERED_DIR / f"{_slugify(name)}.gpkg"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.is_file():
        out_path.unlink()
    gdf.drop(columns=[]).to_file(out_path, driver="GPKG", layer=_slugify(name))
    print(f"\n✓ {len(gdf)} Gebäude -> {out_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

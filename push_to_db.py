"""
Importiert alle GPKG aus computing_outputs in PostGIS — jeweils als eigene Tabelle.
Bereits vorhandene Tabellen werden übersprungen (--force überschreibt sie).

Verwendung:
  python push_to_db.py           # alle neuen GPKG importieren
  python push_to_db.py --force   # alle GPKG importieren, auch wenn Tabelle schon existiert
"""

import sys
from pathlib import Path
from typing import Set

_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "2_COMPUTE" / "computing_functions"))

import geopandas as gpd
from sqlalchemy import text
from shared.paths import COMPUTE_OUTPUTS
from shared.db import get_engine


def existing_tables(engine) -> Set[str]:
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public'"
        ))
        return {row[0] for row in rows}


def push_all(force: bool = False) -> None:
    candidates = sorted(COMPUTE_OUTPUTS.glob("*.gpkg"))
    if not candidates:
        print(f"Keine GPKG in {COMPUTE_OUTPUTS} gefunden.")
        sys.exit(1)

    engine = get_engine()
    already_in_db = existing_tables(engine)

    for gpkg_path in candidates:
        table = gpkg_path.stem
        if table in already_in_db and not force:
            print(f"⏭  {gpkg_path.name} → Tabelle '{table}' existiert bereits, wird übersprungen")
            continue

        print(f"📥 {gpkg_path.name} → PostGIS '{table}'...")
        gdf = gpd.read_file(str(gpkg_path))
        if gdf.geometry.name != "geom":
            gdf = gdf.rename_geometry("geom")
        gdf.to_postgis(table, engine, if_exists="replace", index=False)
        print(f"   ✓ {len(gdf)} Gebäude importiert")

    print("Fertig.")


if __name__ == "__main__":
    push_all(force="--force" in sys.argv)

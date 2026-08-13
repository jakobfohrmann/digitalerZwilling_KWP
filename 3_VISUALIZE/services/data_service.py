"""Gebäudedaten laden, cachen und Energiebilanz berechnen."""

import json
import os
from pathlib import Path
from typing import Optional, List

import geopandas as gpd
import numpy as np
import pandas as pd
from sqlalchemy import text

from shared.paths import VISUALIZE_DIR

GPKG_EXPORT_COLUMNS_FILE = VISUALIZE_DIR / "gpkg_export_columns.json"
from energy.calculator import create_energie_instanzen, get_default_energy_parameters
from typology.loader import load_gebaeudetypologie
from shared.helpers import baujahr_to_baualtersklasse, find_matching_referenz_and_gebaeude, scale_energie_values, ENERGIE_SPALTEN

# --- Globaler Zustand ---
buildings_data: Optional[gpd.GeoDataFrame] = None
current_data_filename: Optional[str] = None
energy_parameters = get_default_energy_parameters()


def _get_engine():
    from shared.db import get_engine
    return get_engine()


def list_available_tables() -> List[str]:
    """Gibt alle Gebäude-Tabellen aus PostGIS zurück."""
    try:
        engine = _get_engine()
        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' "
                "AND table_type = 'BASE TABLE' "
                "AND table_name NOT IN ('spatial_ref_sys') "
                "ORDER BY table_name"
            ))
            return [row[0] for row in rows]
    except Exception:
        return []


def load_data(table: str = "buildings") -> gpd.GeoDataFrame:
    """Lädt Gebäude aus PostGIS und aktualisiert den globalen Cache."""
    global buildings_data, current_data_filename

    engine = _get_engine()
    gdf = gpd.read_postgis(f'SELECT * FROM "{table}"', engine, geom_col="geom")
    print(f"[OK] {len(gdf)} Gebäude geladen aus PostGIS {table}")

    if 'baujahr' in gdf.columns and 'baualtersklasse' not in gdf.columns:
        gdf['baualtersklasse'] = gdf['baujahr'].apply(baujahr_to_baualtersklasse)

    buildings_data = gdf
    current_data_filename = table
    return gdf


def add_energiebilanz_to_gebaeude(
    gdf: gpd.GeoDataFrame,
    params: Optional[dict] = None,
) -> gpd.GeoDataFrame:
    """Fügt Energiebilanzwerte zu Gebäuden hinzu basierend auf Referenzgebäuden."""
    energie_liste = create_energie_instanzen(energy_params=params)
    gebaeude_liste = load_gebaeudetypologie()

    for col in ENERGIE_SPALTEN:
        if col not in gdf.columns:
            gdf[col] = np.nan

    matched, unmatched = 0, 0
    for idx, row in gdf.iterrows():
        bal = baujahr_to_baualtersklasse(row.get('baujahr'))
        e_ref, ref_g = find_matching_referenz_and_gebaeude(
            row.get('gebaeudetyp'), bal, energie_liste, gebaeude_liste
        )
        if e_ref is None or ref_g is None:
            unmatched += 1
            continue
        for col, wert in scale_energie_values(e_ref, row.get('bezugsflaeche'), ref_g.AN).items():
            gdf.loc[idx, col] = wert
        matched += 1

    print(f"✓ {matched} Gebäude mit Energiebilanz, {unmatched} nicht zugeordnet")
    return gdf


def get_preferred_sim_value(record: dict, base_col: str):
    """Gibt bevorzugten Simulationswert zurück: Klima > Sanierung > Basis."""
    for suffix in ('_sim_klima', '_sim_saniert'):
        v = record.get(f"{base_col}{suffix}")
        if pd.notna(v):
            return v
    return record.get(base_col)


# --- GPKG-Export ---

def load_gpkg_export_column_names() -> List[str]:
    """Spaltenliste für Webbrowser-Export; Datei editierbar ohne Codeänderung."""
    if GPKG_EXPORT_COLUMNS_FILE.is_file():
        with open(GPKG_EXPORT_COLUMNS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [str(x) for x in data]
        if isinstance(data, dict) and isinstance(data.get("columns"), list):
            return [str(x) for x in data["columns"]]
    return []


def build_export_geodataframe(gdf: gpd.GeoDataFrame, requested_columns: List[str]) -> gpd.GeoDataFrame:
    """Reduziert gdf auf gewünschte Attribute + Geometrie."""
    geo_name = gdf.geometry.name
    attr_requested = [c for c in requested_columns if c not in ("geom", "geometry")]
    present_attrs = [c for c in attr_requested if c in gdf.columns]
    if present_attrs:
        return gdf[present_attrs + [geo_name]].copy()
    return gdf[[geo_name]].copy()


def normalize_export_download_stem(table_name: str) -> str:
    base = os.path.splitext(table_name)[0]
    if base.lower().endswith("_export"):
        return base
    return f"{base}_export"

"""Hilfsfunktionen für die Stundenlast-Berechnung EINES Gebäudes (live, für die
Kartenansicht) -- Teilportierung aus dem Energiezwilling-Pendant
(2_COMPUTE/heat_load_profile/compute_stundenlast.py). Hier bewusst NUR die vier
Hilfsfunktionen, die 3_VISUALIZE/services/stundenlast_service.py für die Live-
Berechnung braucht -- der dortige Batch-Export (ganzer Gebäudebestand -> Parquet/CSV)
ist für ENEKA Karl nicht portiert, da aktuell nur die Kartenansicht gebraucht wird.

Unterschiede zum Original (siehe dort für die volle Herleitung/Annahmen):
- Nur zwei Szenarien (unsaniert/saniert) -- ENEKA Karl hat kein Scanergy-Ist-Zustand.
- _height_ag/_surface_volume_ratio nutzen ENEKA Karls eigene Spaltennamen
  (trauf_hoehe_m statt gml_le_traufhoehe_m) als bevorzugte Quelle -- fallen aber genauso
  auf anzahl_geschosse*3m bzw. geom.area zurück, wenn die Spalte fehlt/leer ist.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_EPW = SCRIPT_DIR / "weather" / "leipzig_holzhausen_tmyx.epw"
DEFAULT_WINDOW_AREA_FRACTION = 0.25

SZENARIEN = ("unsaniert", "saniert")

# Baualtersklasse -> thermische Speicherfaehigkeit (siehe heat_load_model.THERMAL_CAPACITY_CLASSES).
# 1:1 aus Energiezwilling uebernommen (vereinfachende Annahme, nicht aus echten Bauteil-Massen
# abgeleitet): massive Altbauten (Vollziegel) vor 1948 = "heavy", alles danach = "medium".
_THERMAL_CAPACITY_BY_BAUALTERSKLASSE = {
    "vor 1919": "heavy",
    "1919-1948": "heavy",
}
_DEFAULT_THERMAL_CAPACITY = "medium"


def _thermal_capacity(baualtersklasse: str | None) -> str:
    return _THERMAL_CAPACITY_BY_BAUALTERSKLASSE.get(baualtersklasse, _DEFAULT_THERMAL_CAPACITY)


def _height_ag(row: pd.Series) -> float:
    """Traufhöhe (ETL-Schritt 3, trauf_hoehe_m) falls plausibel (>=2m), sonst
    Geschossanzahl * 3m als Näherung."""
    traufhoehe = row.get("trauf_hoehe_m")
    if pd.notna(traufhoehe) and float(traufhoehe) >= 2.0:
        return float(traufhoehe)
    floors = row.get("anzahl_geschosse") or 1
    return max(2.0, float(floors) * 3.0)


def _surface_volume_ratio(row: pd.Series, height_ag: float, geom=None) -> float:
    """A/V aus echter Grundrissfläche (geom.area -- ENEKA Karl hat keine separate
    LOD2-Grundrissflächen-Spalte, die tatsächliche Polygonfläche ist aber ohnehin
    genauer als eine LOD2-Schätzung) + echtem Polygon-Umfang (geometry.length).

    geom explizit uebergeben statt aus row.geometry zu lesen: row ist nur eine
    pandas.Series (eine Zeile aus iterrows()), kein GeoDataFrame -- row.geometry
    funktioniert dort nur zufaellig, wenn die Geometriespalte "geometry" heisst
    (GPKG-Standard). Bei aus Postgres gelesenen GeoDataFrames (siehe
    3_VISUALIZE/services/data_service.py, geom_col="geom") heisst sie "geom" und
    row.geometry wirft AttributeError."""
    if geom is None:
        geom = row.get("geometry")
    footprint_area = geom.area
    perimeter_m = geom.length

    volume_m3 = footprint_area * height_ag
    envelope_area_m2 = 2 * footprint_area + perimeter_m * height_ag  # Boden+Dach + Waende
    if volume_m3 <= 0:
        return 0.55  # reference_av_ratio_m_inv Default aus heat_load_model, nur Fallback
    return envelope_area_m2 / volume_m3


def _resolve_annual_energy(row: pd.Series, szenario: str) -> tuple[float, float] | None:
    """Liefert (annual_energy_kwh, dhw_annual_kwh) fuer das gewaehlte Szenario, oder
    None wenn Daten fehlen (z.B. Gebaeude ohne bezugsflaeche/qh)."""
    total = row.get(f"endenergie_kwh_{szenario}")
    ww = row.get("endenergie_ww_kwh")

    if pd.isna(total) or total <= 0:
        return None
    if pd.isna(ww) or ww < 0:
        return total, None  # heat_load_model faellt auf dhw_specific_kwh_m2a zurueck
    ww = min(float(ww), float(total))  # Kappen, falls Naeherung bei saniert > Gesamtsumme landet
    return float(total), ww

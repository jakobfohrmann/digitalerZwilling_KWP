"""Stundenlastprofil fuer EIN Gebaeude, live fuer die Kartenansicht berechnet.

Portiert aus dem Energiezwilling-Pendant (siehe dort docs/stundenlast.html fuer die
volle Herleitung) -- wrapped heat_load_model.py (vendored von EnergyMap Berlin/UdK
Berlin, BSD-3-Clause) + stundenlast_helpers.py (hier nur die vier fuer die Live-
Berechnung noetigen Funktionen, kein Batch-Export). Rechenzeit ca. 10-15 ms pro
Gebaeude (reine NumPy/Pandas-Operationen) -- die Wetterdatei wird einmal pro Prozess
geladen und gecacht, nicht pro Request.

Einzige Wetterdatei: Leipzig-Holzhausen TMYx (dieselbe Einschraenkung wie im
Energiezwilling-Original) -- fuer die bisherigen Test-Gemeinden (Borsdorf, Trebsen,
Delitzsch, Eilenburg, Geithain) alle im Leipziger Umland, als regionale Naeherung
vertretbar. Fuer weiter entfernte saechsische Gemeinden waere eine eigene/naehere
Wetterstation genauer -- aktuell nicht umgesetzt."""

from __future__ import annotations

import hashlib

import pandas as pd

import heat_load_model as hlm
import stundenlast_helpers as sh
from shared.helpers import baujahr_to_baualtersklasse

_weather_cache = None
_weeks_cache = None  # (winter_start: pd.Timestamp, summer_start: pd.Timestamp)


def _get_weather():
    global _weather_cache
    if _weather_cache is None:
        _weather_cache = hlm.read_epw_weather(sh.DEFAULT_EPW)
    return _weather_cache


def _find_extreme_weeks(weather: pd.DataFrame) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Kaelteste/waermste volle 7-Tage-Periode im Referenzjahr, anhand der
    Aussentemperatur (gebaeudeunabhaengig -- dieselben zwei Wochen fuer alle Gebaeude,
    damit Vergleiche uebers Portal hinweg konsistent bleiben)."""
    rolling = weather["T_a"].rolling("7D").mean().iloc[7 * 24:]
    winter_start = (rolling.idxmin() - pd.Timedelta(days=7) + pd.Timedelta(hours=1)).normalize()
    summer_start = (rolling.idxmax() - pd.Timedelta(days=7) + pd.Timedelta(hours=1)).normalize()
    return winter_start, summer_start


def _get_weeks(weather: pd.DataFrame) -> tuple[pd.Timestamp, pd.Timestamp]:
    global _weeks_cache
    if _weeks_cache is None:
        _weeks_cache = _find_extreme_weeks(weather)
    return _weeks_cache


def _week_slice(series: pd.Series, start: pd.Timestamp) -> list[float]:
    end = start + pd.Timedelta(days=7) - pd.Timedelta(hours=1)
    return series.loc[start:end].round(2).tolist()


def compute_building_stundenlast(row: pd.Series, szenario: str, geom=None) -> dict | None:
    """Liefert Winter-/Sommerwoche (je 168 Stundenwerte, kW) + Kennzahlen fuer EIN
    Gebaeude, oder None wenn nicht berechenbar (fehlende Flaeche/Energie).

    geom: Geometrie explizit uebergeben (siehe stundenlast_helpers._surface_volume_ratio
    -- row ist nur eine pandas.Series, die Geometriespalte heisst je nach Quelle
    unterschiedlich, bei aus Postgres gelesenen GeoDataFrames z.B. 'geom' statt
    'geometry')."""
    try:
        annual = sh._resolve_annual_energy(row, szenario)
        if annual is None:
            return None
        annual_energy_kwh, dhw_annual_kwh = annual

        heated_floor_area_m2 = row.get("bezugsflaeche")
        if pd.isna(heated_floor_area_m2) or heated_floor_area_m2 <= 0:
            return None

        weather = _get_weather()
        winter_start, summer_start = _get_weeks(weather)

        height_ag = sh._height_ag(row)
        av = sh._surface_volume_ratio(row, height_ag, geom=geom)
        thermal_capacity = sh._thermal_capacity(baujahr_to_baualtersklasse(row.get("baujahr")))

        building_key = str(row.get("OI") or row.get("identifikator") or row.get("lod1_gml_id") or "")
        seed = int(hashlib.md5(building_key.encode("utf-8")).hexdigest(), 16) % (2**32)

        load = hlm.calculate_hourly_heat_load_advanced(
            annual_energy_kwh=annual_energy_kwh,
            outdoor_temp_C=weather["T_a"],
            global_irradiance_W_m2=weather["GHI"],
            heated_floor_area_m2=float(heated_floor_area_m2),
            surface_volume_ratio_m_inv=av,
            window_area_fraction=sh.DEFAULT_WINDOW_AREA_FRACTION,
            thermal_capacity=thermal_capacity,
            dhw_annual_kwh=dhw_annual_kwh,
            dhw_specific_kwh_m2a=12.5 if dhw_annual_kwh is None else None,
            use_random_user_behavior=True,
            random_seed=seed,
        )
        total = load["total_heat_load_kW"]
        heizung = load["space_heating_load_kW"]
        warmwasser = load["dhw_load_kW"]

        def _season(start):
            return {
                "start": start.strftime("%Y-%m-%d"),
                "heizung": _week_slice(heizung, start),
                "warmwasser": _week_slice(warmwasser, start),
            }

        return {
            "winter": _season(winter_start),
            "summer": _season(summer_start),
            "peak_kw": round(float(total.max()), 2),
            "annual_check_kwh": round(float(load.attrs["annual_total_kWh"]), 1),
            "thermal_capacity": thermal_capacity,
        }
    except Exception:
        return None

"""Routen für Gebäudedaten, Layer, Statistiken und GPKG-Export."""

import os
import tempfile

import pandas as pd
from flask import Blueprint, jsonify, request, render_template, Response

from climate.loader import load_climate_solar_scenarios
from services.data_service import (
    load_data, list_available_tables, get_preferred_sim_value,
    load_gpkg_export_column_names, build_export_geodataframe, normalize_export_download_stem,
)
from services.color_service import (
    prepare_geojson_for_layer, normalize_spez_scenario, get_spez_waermebedarf_value,
    get_spez_scenario_availability, get_color_for_waermebedarf, get_color_for_gebaeudetyp,
    get_color_for_baualtersklasse, get_color_for_co2, normalize_endenergie_scenario,
    SPEZ_SCENARIO_COLUMN_MAP, ENDENERGIE_SCENARIOS,
)
from shared.helpers import baujahr_to_baualtersklasse
from shared.overrides import EDITABLE_ATTRS, record_override
from services.stundenlast_service import compute_building_stundenlast

import services.data_service as ds

buildings_bp = Blueprint('buildings', __name__)

_VALID_LAYERS = ['waermebedarf', 'spez_waermebedarf', 'gebaeudetyp', 'baualtersklasse', 'endenergie', 'co2']


@buildings_bp.route('/')
def index():
    return render_template("map.html", dashboard_url=os.environ.get("DASHBOARD_URL", ""))


@buildings_bp.route('/api/klima-options', methods=['GET'])
def klima_options():
    try:
        df = load_climate_solar_scenarios()
        scenarios = sorted(df['scenario'].astype(str).str.lower().unique().tolist())
        years_by_scenario = {
            s: sorted(df[df['scenario'].astype(str).str.lower() == s]['year'].astype(int).unique().tolist())
            for s in scenarios
        }
        return jsonify({'scenarios': scenarios, 'years': sorted(df['year'].astype(int).unique().tolist()),
                        'years_by_scenario': years_by_scenario})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@buildings_bp.route('/api/layer/<layer_type>')
def get_layer(layer_type: str):
    try:
        if ds.buildings_data is None:
            load_data()
        if layer_type not in _VALID_LAYERS:
            return jsonify({'error': f'Ungültiger Layer. Erlaubt: {_VALID_LAYERS}'}), 400
        spez_scenario = normalize_spez_scenario(request.args.get('spez_scenario'))
        endenergie_scenario = normalize_endenergie_scenario(request.args.get('endenergie_scenario'))
        return jsonify(prepare_geojson_for_layer(
            ds.buildings_data, layer_type, spez_scenario=spez_scenario, endenergie_scenario=endenergie_scenario,
        ))
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@buildings_bp.route('/api/endenergie-scenarios', methods=['GET'])
def get_endenergie_scenarios():
    try:
        if ds.buildings_data is None:
            load_data()
        gdf = ds.buildings_data
        options = []
        for sid in ENDENERGIE_SCENARIOS:
            col = f'endenergie_kwh_{sid}'
            available = bool(col in gdf.columns and gdf[col].notna().any())
            options.append({'id': sid, 'available': available, 'reason': None if available else f'Spalte {col} fehlt oder leer'})
        return jsonify({'options': options, 'default': 'unsaniert'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@buildings_bp.route('/api/spez-waermebedarf-scenarios', methods=['GET'])
def get_spez_waermebedarf_scenarios():
    try:
        if ds.buildings_data is None:
            load_data()
        return jsonify({'options': get_spez_scenario_availability(ds.buildings_data), 'default': 'unsaniert'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@buildings_bp.route('/api/data-files', methods=['GET'])
def get_data_files():
    try:
        tables = list_available_tables()
        current = ds.current_data_filename or (tables[0] if tables else None)
        return jsonify({'files': tables, 'current_file': current})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@buildings_bp.route('/api/data-select', methods=['POST'])
def select_data_file():
    try:
        table = str((request.json or {}).get('filename', '')).strip()
        if not table:
            return jsonify({'error': 'Tabellenname fehlt'}), 400
        load_data(table=table)
        return jsonify({'message': 'Datensatz geladen', 'current_file': ds.current_data_filename})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@buildings_bp.route('/api/building/<building_id>')
def get_building(building_id: str):
    try:
        if ds.buildings_data is None:
            load_data()
        gdf = ds.buildings_data

        id_col = next((c for c in ['OI', 'lod1_gml_id', 'identifikator', 'id', 'fid', 'objectid'] if c in gdf.columns), None)
        if id_col is None:
            return jsonify({'error': 'Keine ID-Spalte gefunden'}), 400

        building = gdf[gdf[id_col].astype(str) == str(building_id)]
        if building.empty:
            try:
                building = gdf[gdf[id_col] == int(building_id)]
            except (ValueError, TypeError):
                pass
        if building.empty:
            return jsonify({'error': f'Gebäude {building_id} nicht gefunden'}), 404

        row = building.iloc[0]
        spez_scenario = normalize_spez_scenario(request.args.get('spez_scenario'))
        ga_qh_sim = get_spez_waermebedarf_value(row, spez_scenario)
        g_qh_sim = get_preferred_sim_value(row, 'g_QH')

        stundenlast_scenario = normalize_endenergie_scenario(request.args.get('stundenlast_szenario'))
        stundenlast = compute_building_stundenlast(row, stundenlast_scenario, geom=row.get(gdf.geometry.name))

        geschossanzahl = None
        for col in ['anzahl_geschosse', 'anzahlDOberirdischenGeschosse', 'anzahl_oberirdische_geschosse']:
            if col in row and pd.notna(row.get(col)):
                try:
                    v = float(row[col])
                    geschossanzahl = int(round(v)) if abs(v - round(v)) < 1e-6 else v
                    break
                except (TypeError, ValueError):
                    continue

        return jsonify({
            'id': str(row.get(id_col, '')),
            'baujahr': int(row['baujahr']) if pd.notna(row.get('baujahr')) else None,
            'gebaeudetyp': str(row['gebaeudetyp']) if pd.notna(row.get('gebaeudetyp')) else None,
            'bezugsflaeche': float(row['bezugsflaeche']) if pd.notna(row.get('bezugsflaeche')) else None,
            'geschossanzahl': geschossanzahl,
            'energietraeger': str(row['energietraeger']) if pd.notna(row.get('energietraeger')) and str(row.get('energietraeger')) else None,
            'baualtersklasse': str(row['baualtersklasse']) if pd.notna(row.get('baualtersklasse')) else None,
            'spez_waermebedarf_unsaniert': float(row['ga_qH']) if pd.notna(row.get('ga_qH')) else None,
            'spez_waermebedarf_saniert': float(row['ga_qH_saniert']) if pd.notna(row.get('ga_qH_saniert')) else None,
            'spez_waermebedarf': float(ga_qh_sim) if pd.notna(ga_qh_sim) else (float(row['ga_qH']) if pd.notna(row.get('ga_qH')) else None),
            'waermebedarf': float(g_qh_sim) if pd.notna(g_qh_sim) else (float(row['g_QH']) if pd.notna(row.get('g_QH')) else None),
            'endenergie_kwh_unsaniert': float(row['endenergie_kwh_unsaniert']) if pd.notna(row.get('endenergie_kwh_unsaniert')) else None,
            'endenergie_kwh_saniert': float(row['endenergie_kwh_saniert']) if pd.notna(row.get('endenergie_kwh_saniert')) else None,
            'co2_kg_unsaniert': float(row['co2_kg_unsaniert']) if pd.notna(row.get('co2_kg_unsaniert')) else None,
            'co2_kg_saniert': float(row['co2_kg_saniert']) if pd.notna(row.get('co2_kg_saniert')) else None,
            'erzeuger_code': str(row['erzeuger_code']) if pd.notna(row.get('erzeuger_code')) and str(row.get('erzeuger_code')) else None,
            'stundenlast': stundenlast,
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


_ENERGIETRAEGER_OPTIONS = [
    "Gas", "Heizoel", "Holz_Holzpellets", "Biomasse_Biogas",
    "Solar_Geothermie_Waermepumpen", "Strom", "Kohle", "Fernwaerme", "kein_Energietraeger",
]
_GEBAEUDETYP_OPTIONS = ["EFH", "RH", "MFH", "GMH", "HH"]


@buildings_bp.route('/api/building-override-options')
def get_override_options():
    return jsonify({
        'editable_attrs': list(EDITABLE_ATTRS.keys()),
        'gebaeudetyp_options': _GEBAEUDETYP_OPTIONS,
        'energietraeger_options': _ENERGIETRAEGER_OPTIONS,
    })


@buildings_bp.route('/api/building/<building_id>/override', methods=['POST'])
def override_building(building_id: str):
    """Schreibt eine manuelle Korrektur (Ortskenntnis) in die fortlaufende Override-
    Historie der Gemeinde (siehe shared/overrides.py) und aktualisiert den In-Memory-
    Gebäudebestand sofort, damit die Karte die Änderung ohne Neuladen zeigt. Die
    eigentliche Neuberechnung (TABULA-Referenz etc.) passiert erst beim nächsten
    ETL-Lauf (Schritt 7) -- bis dahin zeigt die Karte den rohen Override-Wert, nicht
    neu berechnete Folgewerte."""
    try:
        if ds.buildings_data is None:
            load_data()
        gdf = ds.buildings_data

        payload = request.json or {}
        attribut = str(payload.get('attribut', '')).strip()
        neuer_wert = payload.get('neuer_wert')
        bearbeiter = payload.get('bearbeiter')
        notiz = payload.get('notiz')

        if attribut not in EDITABLE_ATTRS:
            return jsonify({'error': f"Attribut '{attribut}' ist nicht editierbar (erlaubt: {list(EDITABLE_ATTRS)})"}), 400

        id_col = next((c for c in ['OI', 'lod1_gml_id', 'identifikator', 'id', 'fid', 'objectid'] if c in gdf.columns), None)
        if id_col is None:
            return jsonify({'error': 'Keine ID-Spalte gefunden'}), 400

        mask = gdf[id_col].astype(str) == str(building_id)
        if not mask.any():
            return jsonify({'error': f'Gebäude {building_id} nicht gefunden'}), 404
        if 'AGS' not in gdf.columns:
            return jsonify({'error': 'Keine AGS-Spalte -- Gemeinde nicht bestimmbar'}), 400

        ags = str(gdf.loc[mask, 'AGS'].iloc[0])
        alter_wert = gdf.loc[mask, attribut].iloc[0] if attribut in gdf.columns else None

        record_override(ags, str(building_id), attribut, alter_wert, neuer_wert, bearbeiter=bearbeiter, notiz=notiz)

        if attribut in gdf.columns:
            gdf.loc[mask, attribut] = neuer_wert
        else:
            gdf[attribut] = None
            gdf.loc[mask, attribut] = neuer_wert

        return jsonify({'ok': True, 'ags': ags, 'attribut': attribut, 'neuer_wert': neuer_wert}), 201
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@buildings_bp.route('/api/export-gpkg', methods=['GET'])
def export_gpkg():
    """Liefert den aktuellen Datensatz gefiltert nach gpkg_export_columns.json als GPKG-Download."""
    try:
        requested = load_gpkg_export_column_names()
        if not requested:
            return jsonify({'error': 'Keine Export-Spalten konfiguriert. Bitte 3_VISUALIZE/gpkg_export_columns.json befüllen.'}), 400

        if ds.buildings_data is None:
            load_data()

        export_gdf = build_export_geodataframe(ds.buildings_data, requested)
        download_name = f"{normalize_export_download_stem(ds.current_data_filename or 'buildings')}.gpkg"

        fd, tmp_path = tempfile.mkstemp(suffix=".gpkg")
        os.close(fd)
        try:
            export_gdf.to_file(tmp_path, driver="GPKG", layer="export")
            with open(tmp_path, "rb") as f:
                raw = f.read()
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

        return Response(
            raw,
            mimetype="application/geopackage+sqlite3",
            headers={
                "Content-Disposition": f'attachment; filename="{download_name}"',
                "Content-Length": str(len(raw)),
            },
        )
    except Exception as e:
        import traceback
        print(f"Fehler bei GPKG-Export: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


@buildings_bp.route('/api/export-csv', methods=['GET'])
def export_csv():
    """Liefert den aktuellen Datensatz gefiltert nach gpkg_export_columns.json als CSV-Download."""
    try:
        requested = load_gpkg_export_column_names()
        if not requested:
            return jsonify({'error': 'Keine Export-Spalten konfiguriert. Bitte 3_VISUALIZE/gpkg_export_columns.json befüllen.'}), 400

        if ds.buildings_data is None:
            load_data()

        export_gdf = build_export_geodataframe(ds.buildings_data, requested)
        download_name = f"{normalize_export_download_stem(ds.current_data_filename or 'buildings')}.csv"

        df = export_gdf.copy()
        geo_col = df.geometry.name
        df[geo_col] = df[geo_col].apply(lambda g: g.wkt if g is not None else None)
        df = df.rename(columns={geo_col: 'geometry_wkt'})

        csv_bytes = df.to_csv(index=False).encode('utf-8')

        return Response(
            csv_bytes,
            mimetype="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="{download_name}"',
                "Content-Length": str(len(csv_bytes)),
            },
        )
    except Exception as e:
        import traceback
        print(f"Fehler bei CSV-Export: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


@buildings_bp.route('/api/legend-colors')
def get_legend_colors():
    try:
        bal_classes = ['vor 1919', '1919-1948', '1949-1957', '1958-1968', '1969-1978',
                       '1979-1983', '1984-1994', '1995-2001', '2002-2009', 'nach 2009']
        wb_samples = [(250, None), (200, 250), (160, 200), (130, 160), (100, 130),
                      (75, 100), (50, 75), (30, 50), (0, 30)]
        spez_samples = [(250, None), (200, 250), (160, 200), (130, 160), (100, 130),
                        (75, 100), (50, 75), (30, 50), (0, 30)]

        return jsonify({
            'baualtersklasse': {c: get_color_for_baualtersklasse(c) for c in bal_classes},
            'gebaeudetyp': {t: get_color_for_gebaeudetyp(t) for t in ['EFH', 'RH', 'MFH', 'GMH', 'HH']},
            'waermebedarf': {
                f"klasse_{i}": {'min': mn * 1000, 'max': mx * 1000 if mx else None,
                                'color': get_color_for_waermebedarf((mn + (mx or mn + 50)) / 2 * 1000, is_spezific=False)}
                for i, (mn, mx) in enumerate([(0, 50), (50, 80), (80, 120), (120, 150), (150, 200), (200, None)])
            },
            'spez_waermebedarf': {
                f"klasse_{name}": {'min': mn, 'max': mx,
                                   'color': get_color_for_waermebedarf((mn + (mx or mn + 50)) / 2, is_spezific=True)}
                for name, mn, mx in [
                    ('a_plus', 0, 30), ('a', 30, 50), ('b', 50, 75), ('c', 75, 100),
                    ('d', 100, 130), ('e', 130, 160), ('f', 160, 200), ('g', 200, 250), ('h', 250, None),
                ]
            },
            'co2': {
                f"klasse_{i}": {'min': mn, 'max': mx,
                                'color': get_color_for_co2((mn + (mx or mn + 2000)) / 2)}
                for i, (mn, mx) in enumerate([(0, 1000), (1000, 3000), (3000, 6000), (6000, 10000), (10000, 15000), (15000, None)])
            },
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@buildings_bp.route('/api/stats')
def get_stats():
    try:
        if ds.buildings_data is None:
            load_data()
        gdf = ds.buildings_data
        stats = {'total_buildings': len(gdf)}

        if 'bezugsflaeche' in gdf.columns:
            stats['total_area'] = float(gdf['bezugsflaeche'].sum())

        for col in ['g_QH_sim_klima', 'g_QH_sim_saniert', 'g_QH']:
            if col in gdf.columns and gdf[col].notna().any():
                stats['waermebedarf_total'] = float(gdf[col].sum())
                stats['waermebedarf_mean'] = float(gdf[col].mean())
                break

        spez_col = SPEZ_SCENARIO_COLUMN_MAP[normalize_spez_scenario(request.args.get('spez_scenario'))]
        src_col = spez_col if (spez_col in gdf.columns and gdf[spez_col].notna().any()) else 'ga_qH'
        if src_col in gdf.columns and gdf[src_col].notna().any():
            stats['spez_waermebedarf_mean'] = float(gdf[src_col].mean())

        if 'gebaeudetyp' in gdf.columns:
            stats['building_types'] = gdf['gebaeudetyp'].value_counts().to_dict()
        if 'baualtersklasse' in gdf.columns:
            stats['baualtersklassen'] = gdf['baualtersklasse'].value_counts().to_dict()

        endenergie_scenario = normalize_endenergie_scenario(request.args.get('endenergie_scenario'))
        ee_col = f'endenergie_kwh_{endenergie_scenario}'
        co2_col = f'co2_kg_{endenergie_scenario}'
        if ee_col in gdf.columns and gdf[ee_col].notna().any():
            stats['endenergie_total'] = float(gdf[ee_col].sum())
        if co2_col in gdf.columns and gdf[co2_col].notna().any():
            stats['co2_total'] = float(gdf[co2_col].sum())
        if 'erzeuger_code' in gdf.columns:
            stats['erzeuger_codes'] = gdf['erzeuger_code'].value_counts().to_dict()

        return jsonify(stats)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

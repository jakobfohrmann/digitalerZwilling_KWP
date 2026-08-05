"""Routen für Klima- und Sanierungssimulationen."""

import traceback

from flask import Blueprint, jsonify, request

from sanierung import (
    load_sanierung_assumptions, save_sanierung_assumptions,
    normalize_sanierung_assumption, apply_sanierung_simulation,
    get_available_sanierungszyklen,
)
from climate.simulator import apply_klima_simulation
from services.data_service import load_data
from services.scenario_service import (
    load_klima_assumptions, save_klima_assumptions, normalize_klima_assumption,
    upsert_assumption, build_simulation_output_filename,
)

import services.data_service as ds

simulations_bp = Blueprint('simulations', __name__)


@simulations_bp.route('/api/sanierung-zyklen', methods=['GET'])
def sanierung_zyklen():
    try:
        return jsonify(get_available_sanierungszyklen())
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@simulations_bp.route('/api/sanierung-assumptions', methods=['GET', 'POST'])
def sanierung_assumptions():
    if request.method == 'GET':
        return jsonify(load_sanierung_assumptions())

    normalized, error = normalize_sanierung_assumption(request.json or {})
    if error:
        return jsonify({'error': error}), 400

    assumptions, _ = upsert_assumption(load_sanierung_assumptions(), normalized)
    if not save_sanierung_assumptions(assumptions):
        return jsonify({'error': 'Konnte nicht gespeichert werden'}), 500
    return jsonify(assumptions)


@simulations_bp.route('/api/klima-assumptions', methods=['GET', 'POST'])
def klima_assumptions():
    if request.method == 'GET':
        return jsonify(load_klima_assumptions())

    normalized, error = normalize_klima_assumption(request.json or {})
    if error:
        return jsonify({'error': error}), 400

    assumptions, _ = upsert_assumption(load_klima_assumptions(), normalized)
    if not save_klima_assumptions(assumptions):
        return jsonify({'error': 'Konnte nicht gespeichert werden'}), 500
    return jsonify(assumptions)


@simulations_bp.route('/api/sanierung-simulate', methods=['POST'])
def sanierung_simulate():
    try:
        data = request.json or {}
        if ds.buildings_data is None:
            load_data()

        assumption = _resolve_sanierung_assumption(data)
        if isinstance(assumption, tuple):
            return assumption

        base_table = ds.current_data_filename or "buildings"
        gdf = ds.buildings_data.copy()
        gdf, stats = apply_sanierung_simulation(gdf, assumption, energy_params=ds.energy_parameters)

        output_table = build_simulation_output_filename(base_table, 'sanierung')
        from shared.db import get_engine
        engine = get_engine()
        if gdf.geometry.name != "geom":
            gdf = gdf.rename_geometry("geom")
        gdf.to_postgis(output_table, engine, if_exists="replace", index=False)

        ds.buildings_data = gdf
        ds.current_data_filename = output_table

        return jsonify({'message': 'Sanierungssimulation abgeschlossen', 'input_file': base_table,
                        'output_file': output_table, 'statistics': stats, 'assumption_used': assumption})
    except Exception as e:
        return jsonify({'error': str(e), 'traceback': traceback.format_exc()}), 500


@simulations_bp.route('/api/klima-simulate', methods=['POST'])
def klima_simulate():
    try:
        data = request.json or {}
        if ds.buildings_data is None:
            load_data()

        assumption = _resolve_klima_assumption(data)
        if isinstance(assumption, tuple):
            return assumption

        base_table = ds.current_data_filename or "buildings"
        gdf = ds.buildings_data.copy()
        gdf, stats = apply_klima_simulation(gdf, scenario=assumption['scenario'],
                                             year=assumption['year'], energy_params=ds.energy_parameters)

        output_table = build_simulation_output_filename(base_table, 'klima')
        from shared.db import get_engine
        engine = get_engine()
        if gdf.geometry.name != "geom":
            gdf = gdf.rename_geometry("geom")
        gdf.to_postgis(output_table, engine, if_exists="replace", index=False)

        ds.buildings_data = gdf
        ds.current_data_filename = output_table

        return jsonify({'message': 'Klima-Simulation abgeschlossen', 'input_file': base_table,
                        'output_file': output_table, 'statistics': stats, 'assumption_used': assumption})
    except Exception as e:
        return jsonify({'error': str(e), 'traceback': traceback.format_exc()}), 500


def _resolve_sanierung_assumption(data: dict):
    """Lädt oder normalisiert + persistiert eine Sanierungsannahme."""
    if data.get('assumption_id'):
        for item in load_sanierung_assumptions():
            if item.get('id') == data['assumption_id']:
                return item

    normalized, error = normalize_sanierung_assumption(data.get('assumption', {}))
    if error:
        return jsonify({'error': error}), 400

    assumptions, used = upsert_assumption(load_sanierung_assumptions(), normalized)
    save_sanierung_assumptions(assumptions)
    return used


def _resolve_klima_assumption(data: dict):
    """Lädt oder normalisiert + persistiert eine Klimaannahme."""
    if data.get('assumption_id'):
        for item in load_klima_assumptions():
            if item.get('id') == data['assumption_id']:
                return item

    normalized, error = normalize_klima_assumption(data.get('assumption', {}))
    if error:
        return jsonify({'error': error}), 400

    assumptions, used = upsert_assumption(load_klima_assumptions(), normalized)
    save_klima_assumptions(assumptions)
    return used

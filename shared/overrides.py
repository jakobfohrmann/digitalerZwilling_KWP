"""Manuelle Korrekturen ('Ortskenntnis') an ETL-Attributen -- eine fortlaufende
(append-only) CSV-Historie pro Gemeinde (Dateiname = AGS, nicht Gemeindename, da AGS
bereits eindeutig und dateinamensicher ist, kein Slugify nötig).

Jede Änderung wird als NEUE Zeile angehängt, nie überschrieben -- so bleibt die
vollständige Historie erhalten. Beim Anwenden gewinnt je (building_id, attribut) die
Zeile mit dem neuesten timestamp.

Editierbare Attribute sind bewusst auf ETL-Ausgaben beschränkt (Baualter, Gebäudetyp,
Geschossanzahl, Bezugsfläche, Energieträger) -- NICHT Energiebedarf, der ist eine
Compute-Ausgabe (TABULA-Lookup) und bleibt unveränderlich.

Join-Schlüssel ist die Spalte 'OI' (GeoSN-ALKIS-Objektidentifikator, siehe
1_ETL/input/grundkarte_liegenschaftskataster/fetch_gebaeude_wfs.py) -- empirisch
geprüft stabil über wiederholte WFS-Abrufe derselben Gemeinde (siehe Commit-Message),
deshalb kein eigenes UUID-Schema nötig.

Re-Einbindung in den ETL-Lauf: siehe 1_ETL/etl_schritt7_overrides.py (letzter Schritt,
wendet die Overrides auf die frisch geladenen/berechneten Gebäude an -- kaskadiert
dadurch automatisch in alle nachfolgenden Compute-Schritte, z.B. ändert eine
Gebäudetyp-Korrektur auch die TABULA-Referenz für den Heizwärmebedarf)."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

from shared.paths import ETL_INPUT

OVERRIDE_DIR: Path = ETL_INPUT / "overrides"

# Attribut -> Typ-Koerzierung beim Anwenden (apply_overrides)
EDITABLE_ATTRS: dict[str, str] = {
    "baujahr": "int",
    "gebaeudetyp": "str",
    "anzahl_geschosse": "int",
    "bezugsflaeche": "float",
    "energietraeger": "str",
}

_CSV_FIELDS = ["timestamp", "building_id", "attribut", "alter_wert", "neuer_wert", "bearbeiter", "notiz"]


def _override_path(ags: str) -> Path:
    return OVERRIDE_DIR / f"{ags}.csv"


def record_override(
    ags: str,
    building_id: str,
    attribut: str,
    alter_wert,
    neuer_wert,
    bearbeiter: Optional[str] = None,
    notiz: Optional[str] = None,
) -> None:
    """Hängt eine einzelne Attribut-Änderung an die Override-Historie der Gemeinde an."""
    if attribut not in EDITABLE_ATTRS:
        raise ValueError(f"Attribut {attribut!r} ist nicht editierbar (erlaubt: {list(EDITABLE_ATTRS)})")

    path = _override_path(ags)
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.is_file()

    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_CSV_FIELDS)
        if is_new:
            writer.writeheader()
        writer.writerow({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "building_id": building_id,
            "attribut": attribut,
            "alter_wert": "" if alter_wert is None else str(alter_wert),
            "neuer_wert": "" if neuer_wert is None else str(neuer_wert),
            "bearbeiter": bearbeiter or "",
            "notiz": notiz or "",
        })


def load_latest_overrides(ags: str) -> pd.DataFrame:
    """Liest die Override-Historie einer Gemeinde und reduziert sie auf je einen Eintrag
    pro (building_id, attribut) -- die Zeile mit dem neuesten timestamp gewinnt. Leeres
    DataFrame (gleiche Spalten) wenn noch keine Overrides für diese Gemeinde existieren."""
    path = _override_path(ags)
    if not path.is_file():
        return pd.DataFrame(columns=_CSV_FIELDS)

    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    if df.empty:
        return df
    df["_ts"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df = df.sort_values("_ts").drop_duplicates(subset=["building_id", "attribut"], keep="last")
    return df.drop(columns=["_ts"])


def _coerce(attribut: str, wert: str):
    if wert == "" or wert is None:
        return None
    typ = EDITABLE_ATTRS.get(attribut, "str")
    try:
        if typ == "int":
            return int(float(wert))
        if typ == "float":
            return float(wert)
    except (ValueError, TypeError):
        return None
    return str(wert)


def apply_overrides(
    gdf, ags: str, id_col: str = "OI", attrs: Optional[tuple[str, ...]] = None
) -> tuple[object, int]:
    """Wendet die neuesten Overrides einer Gemeinde auf gdf an (in-place je Zeile über
    .loc). Gibt (gdf, anzahl_angewendet) zurück -- Overrides für Gebäude, die in gdf
    nicht (mehr) vorkommen (z.B. abgerissen), oder für Attribute, die in diesem gdf
    noch nicht existieren, werden übersprungen, nicht als Fehler behandelt.

    attrs: optionaler Filter auf bestimmte Attribute -- z.B. nutzt
    etl_schritt5_gebaeudetyp.py das, um Geschossanzahl/Bezugsflaeche-Overrides VOR der
    Gebäudetyp-Klassifikation anzuwenden (die davon abhängt), statt erst in Schritt 7
    (zu spät, Gebäudetyp wäre dann schon aus den unkorrigierten Werten berechnet).
    Schritt 7 wendet am Ende trotzdem nochmal ALLE Attribute an (kein attrs-Filter) --
    das ist idempotent/billig (derselbe Wert wird einfach erneut gesetzt) und fängt
    ab, falls ein Zwischenschritt eine bereits korrigierte Spalte doch nochmal anfasst."""
    latest = load_latest_overrides(ags)
    if latest.empty or id_col not in gdf.columns:
        return gdf, 0

    n_applied = 0
    for _, row in latest.iterrows():
        attribut = row["attribut"]
        if attrs is not None and attribut not in attrs:
            continue
        if attribut not in gdf.columns:
            continue
        wert = _coerce(attribut, row["neuer_wert"])
        if wert is None:
            continue
        mask = gdf[id_col].astype(str) == str(row["building_id"])
        if not mask.any():
            continue
        gdf.loc[mask, attribut] = wert
        n_applied += 1

    return gdf, n_applied

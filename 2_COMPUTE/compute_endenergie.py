#!/usr/bin/env python3
"""
Endenergiebedarf Raumheizung + Warmwasserbereitung nach DIN V 4701-10.

Vereinfachte Portierung aus dem Energiezwilling-Pendant (siehe dort
2_COMPUTE/ENDENERGIE_LOGIK.md für die ausführliche Herleitung). ENEKA Karl hat
KEINE Schornsteinfeger-Daten (SSF) für beliebige sächsische Gemeinden -- die dortige
Tier-1-SSF-Erzeugerermittlung entfällt deshalb komplett. Jedes Gebäude läuft über
genau den Pfad, den Energiezwilling dort "Zensus-Fallback" nennt: Erzeugercode aus
energietraeger (ETL-Schritt 6, Zensus-Heiztraeger-Gitter) + Baujahr-Heuristik für
Brennwert vs. Niedertemperaturkessel. Ebenfalls entfällt die Wärmeplanungs-
Plausibilitätsprüfung (Tier 3) -- keine Bestandsgebiet-Polygone für beliebige
Gemeinden verfügbar.

Quellen:
  - Anlagenkennwerte: Gröger, anlagenkennwerte_groeger.CSV (generische DIN-V-4701-10-
    Referenzwerte, nicht gemeinde-/Leipzig-spezifisch -- 1:1 aus Energiezwilling kopiert)
  - Heizwärmebedarf: ga_qH / ga_qH_saniert aus compute_main.py (muss zuvor gelaufen sein)
  - Energieträger: energietraeger-Spalte aus ETL-Schritt 6 (Zensus-Heiztraeger-Gitter)

Neue Ausgabespalten:
  endenergie_heizung_kwh / endenergie_ww_kwh   Endenergie je Komponente [kWh/a]
  energietraeger          Interner Schlüssel für ENERGIETRAEGER_PARAMS (erdgas/heizoel/…)
  erzeuger_code           NK/BK/LWW/eS/FW/P (siehe ERZEUGER_COLS)
  uebergabe_typ           P (Plattenheizkörper) / F (Fußboden) / eS (Elektro)
  datenquelle             "Zensus" oder "Fallback" (kein SSF-Pfad in ENEKA Karl)
  mapping_hinweis         Erklärung der Mapping-Entscheidung
  endenergie_kwh_unsaniert / primaerenergie_kwh_unsaniert / co2_kg_unsaniert
  endenergie_kwh_saniert / primaerenergie_kwh_saniert / co2_kg_saniert
  (kein _ist_zustand -- ENEKA Karl hat kein Scanergy/Teilsanierungs-Szenario)

Annahmen (siehe Energiezwilling ENDENERGIE_LOGIK.md für A1-A10, hier zusätzlich):
  A-ENEKA1  Erzeugercode ausschließlich aus Zensus-Heiztraeger + Baujahr-Heuristik
            (Gas/Heizoel: Baujahr ≥ 1995 → BK, sonst NK) -- kein SSF-Tier.
  A-ENEKA2  Keine Wärmeplanungs-Validierung (Tier 3) -- Zensus-Fernwärme wird
            ungeprüft übernommen, auch außerhalb eines evtl. Bestandsgebiets.

Verwendung:
  python 2_COMPUTE/compute_endenergie.py
  python 2_COMPUTE/compute_endenergie.py --input borsdorf_mit_energiebilanz.gpkg
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

import geopandas as gpd
import numpy as np
import pandas as pd

_COMPUTE_DIR = Path(__file__).resolve().parent
_ROOT = _COMPUTE_DIR.parent
sys.path.insert(0, str(_ROOT))

from shared.paths import COMPUTE_INPUTS, COMPUTE_OUTPUTS  # noqa: E402

PARAMS_DIR = COMPUTE_INPUTS / "params_klima_gebäudetypologie"
ANLAGENKENNWERTE_CSV = PARAMS_DIR / "anlagenkennwerte_groeger.CSV"

# ---------------------------------------------------------------------------
# Annahmen A2/A4 (siehe Energiezwilling ENDENERGIE_LOGIK.md)
# ---------------------------------------------------------------------------
UEBERGABE_CUTOFF_EFH_RH = 2000
UEBERGABE_CUTOFF_SONST = 2002
QTW_STANDARD = 12.5  # kWh/(m²a)

# ---------------------------------------------------------------------------
# Primärenergie- und CO₂-Faktoren [A10] -- GEG Anlage 4 (fP) / Anlage 9 (CO₂),
# 1:1 aus Energiezwilling uebernommen (generisch, nicht Leipzig-spezifisch
# ausser Fernwaerme, siehe dort).
# ---------------------------------------------------------------------------
ENERGIETRAEGER_PARAMS: dict[str, dict] = {
    "erdgas":      {"fP": 1.1, "co2": 0.240},
    "fluessiggas": {"fP": 1.1, "co2": 0.270},
    "heizoel":     {"fP": 1.1, "co2": 0.310},
    "biogas":      {"fP": 1.1, "co2": 0.140},
    "holz":        {"fP": 0.2, "co2": 0.020},
    "steinkohle":  {"fP": 1.1, "co2": 0.400},
    "braunkohle":  {"fP": 1.2, "co2": 0.430},
    "strom":       {"fP": 1.8, "co2": 0.560},
    "fernwaerme":  {"fP": 0.7, "co2": 0.300},
    # Statischer Platzhalter fuer Gebaeude ohne jeden Zensus-Treffer (kein
    # dynamisch berechneter Durchschnitt) -- Werte identisch zu "erdgas", dem
    # bei weitem haeufigsten Energietraeger im Bestand.
    "unbekannt":   {"fP": 1.1, "co2": 0.240},
}

FALLBACK_ERZEUGER_CODE = "unbekannt"
FALLBACK_ENERGIETRAEGER = "unbekannt"

# Brennstoff-Freitext (aus dem Zensus-Fallback-Label) → Energieträger-Schlüssel.
_ENERGIETRAEGER_STICHWORTE: list[tuple[tuple[str, ...], str]] = [
    (("holz", "pellet", "hackschnitzel"),          "holz"),
    (("flüssiggas", "fluessiggas"),                "fluessiggas"),
    (("biogas", "klärgas", "klaergas"),            "biogas"),
    (("erdgas", "erdölgas", "erdoelgas"),          "erdgas"),
    (("heizöl", "heizoel"),                        "heizoel"),
    (("braunkohle",),                              "braunkohle"),
    (("steinkohle", "koks"),                       "steinkohle"),
    (("fernwärme", "fernwaerme", "nahwärme"),      "fernwaerme"),
    (("strom", "elektr"),                          "strom"),
]


def _energietraeger(brennstoff) -> Optional[str]:
    """Ordnet einen Brennstoff-Text einem Schlüssel aus ENERGIETRAEGER_PARAMS zu (None = unbekannt)."""
    if brennstoff is None or pd.isna(brennstoff):
        return None
    b = str(brennstoff).strip().lower()
    for stichworte, traeger in _ENERGIETRAEGER_STICHWORTE:
        if any(k in b for k in stichworte):
            return traeger
    return None


def _to_bool(val) -> bool:
    if pd.isna(val):
        return False
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val == 1
    return str(val).strip().lower() in ("true", "1", "ja", "yes")


# ---------------------------------------------------------------------------
# Zensus-Heiztraeger (ETL-Schritt 6) → (erzeuger_code, brennstoff_label_für_fP)
# ---------------------------------------------------------------------------
_ZENSUS_ERZEUGER: dict[str, tuple[str, str]] = {
    "Fernwaerme":                    ("FW",  "Fernwärme"),
    "Holz_Holzpellets":              ("P",   "Holzpellets"),
    "Biomasse_Biogas":               ("P",   "Holzpellets"),
    "Solar_Geothermie_Waermepumpen": ("LWW", "Strom"),
    "Strom":                         ("eS",  "elektrisch"),
    "Kohle":                         ("NK",  "Braunkohlenbriketts"),
}

_ZENSUS_BRENNWERT_CUTOFF = 1995  # Gebäude ab diesem Baujahr → BK statt NK


def _zensus_fallback_erzeuger(energietraeger: str, baujahr) -> Optional[tuple[str, str, str]]:
    """Mappt energietraeger (ETL-Schritt-6-Zensus-Kategorie) + Baujahr auf
    (erzeuger_code, brennstoff, hinweis). None = kein Mapping möglich.

    Für Gas/Öl: Baujahr als Brennwert-Schätzer (≥1995 → BK, sonst NK) -- das ist
    in ENEKA Karl der EINZIGE Weg, BK/NK zu unterscheiden (kein SSF)."""
    zt = str(energietraeger).strip() if pd.notna(energietraeger) else ""
    if not zt or zt in ("None", "nan", "kein_Energietraeger"):
        return None

    if zt in ("Gas", "Heizoel"):
        brenn = "Erdgas (öffentliche Gasversorgung)" if zt == "Gas" else "Heizöl EL"
        try:
            bj = int(float(baujahr))
            ist_bk = bj >= _ZENSUS_BRENNWERT_CUTOFF
        except (ValueError, TypeError):
            ist_bk = False
        code = "BK" if ist_bk else "NK"
        return code, brenn, f"Zensus: {zt} | Baujahr {baujahr} → {code}"

    if zt in _ZENSUS_ERZEUGER:
        code, brenn = _ZENSUS_ERZEUGER[zt]
        return code, brenn, f"Zensus: {zt} → {code}"

    return None


# ---------------------------------------------------------------------------
# Anlagenkennwerte-Tabelle (Gröger-CSV) -- 1:1 aus Energiezwilling, generische
# DIN-V-4701-10-Referenzwerte, siehe dort für die Spaltenpositions-Herleitung.
# ---------------------------------------------------------------------------
AK_COLS: dict[str, int] = {
    "qTW_ce":     2,
    "qTW_d_wz":   3,
    "qTW_d_ib":   4,
    "qTW_s_ib":   5,
    "qTW_s_gTW":  9,
    "eTW_g_NK":   10,
    "eTW_g_BK":   11,
    "eTW_g_GS":   12,
    "eTW_g_EWW":  13,
    "eTW_g_LWW":  14,
    "eTW_g_FW":   15,
    "eTW_g_eS":   17,
    "qH_ce_P":    48,
    "qH_ce_F":    49,
    "qH_ce_eS":   50,
    "qH_d_P":     51,
    "qH_d_F":     52,
    "qH_s_P":     53,
    "qH_s_F":     54,
    "qH_s_F_Bio": 55,
    "eH_g_NK":    56,
    "eH_g_BK":    57,
    "eH_g_EWW":   58,
    "eH_g_LWW":   59,
    "eH_g_eS":    60,
    "eH_g_FW":    61,
    "eH_g_P":     62,
    "eH_g_SH":    63,
    "aH_g_SoS":   64,
}

ERZEUGER_COLS: dict[str, tuple[str, str]] = {
    "NK":  ("eH_g_NK",  "eTW_g_NK"),
    "BK":  ("eH_g_BK",  "eTW_g_BK"),
    "EWW": ("eH_g_EWW", "eTW_g_EWW"),
    "LWW": ("eH_g_LWW", "eTW_g_LWW"),
    "FW":  ("eH_g_FW",  "eTW_g_FW"),
    "P":   ("eH_g_P",   "eTW_g_NK"),
    "SH":  ("eH_g_SH",  "eTW_g_NK"),
    "eS":  ("eH_g_eS",  "eTW_g_eS"),
    "GS":  ("eH_g_NK",  "eTW_g_GS"),
}


def _load_anlagenkennwerte(csv_path: Path) -> pd.DataFrame:
    raw = None
    for enc in ("cp1252", "latin-1", "utf-8-sig", "utf-8"):
        try:
            raw = pd.read_csv(csv_path, header=None, encoding=enc, low_memory=False)
            if len(raw.columns) > 50:
                break
        except Exception:
            continue

    if raw is None or len(raw.columns) < 64:
        raise ValueError(f"Anlagenkennwerte konnten nicht gelesen werden: {csv_path}")

    def _to_num(val):
        if pd.isna(val):
            return np.nan
        s = str(val).strip().replace(",", ".")
        try:
            return float(s)
        except ValueError:
            return np.nan

    rows = []
    for _, row in raw.iterrows():
        an_val = _to_num(row.iloc[1])
        if pd.isna(an_val) or an_val < 50:
            continue
        record = {"AN": an_val}
        for name, idx in AK_COLS.items():
            record[name] = _to_num(row.iloc[idx]) if idx < len(row) else np.nan
        rows.append(record)

    df = pd.DataFrame(rows).sort_values("AN").reset_index(drop=True)
    if df.empty:
        raise ValueError("Keine Datenzeilen in Anlagenkennwerte gefunden.")
    print(f"Anlagenkennwerte geladen: {len(df)} Zeilen (AN = {df['AN'].tolist()})", file=sys.stderr)
    return df


def _interpolate_ak(ak_df: pd.DataFrame, an_val: float) -> pd.Series:
    an_val = max(ak_df["AN"].min(), min(ak_df["AN"].max(), float(an_val)))
    if an_val in ak_df["AN"].values:
        return ak_df[ak_df["AN"] == an_val].iloc[0]
    lo = ak_df[ak_df["AN"] <= an_val].iloc[-1]
    hi = ak_df[ak_df["AN"] >= an_val].iloc[0]
    if lo["AN"] == hi["AN"]:
        return lo
    t = (an_val - lo["AN"]) / (hi["AN"] - lo["AN"])
    return lo + t * (hi - lo)


def _uebergabe_typ(gebaeudetyp: str, baujahr, erzeuger_code: str) -> str:
    if erzeuger_code == "eS":
        return "eS"
    typ = str(gebaeudetyp).strip().upper() if pd.notna(gebaeudetyp) else "MFH"
    try:
        bj = int(float(baujahr))
    except (ValueError, TypeError):
        return "P"
    cutoff = UEBERGABE_CUTOFF_EFH_RH if typ in ("EFH", "RH") else UEBERGABE_CUTOFF_SONST
    return "F" if bj >= cutoff else "P"


def _endenergie_heizung(ak: pd.Series, qh: float, uebergabe: str, erzeuger: str) -> float:
    eH_col = ERZEUGER_COLS.get(erzeuger, ("eH_g_NK", "eTW_g_NK"))[0]
    eH_g = ak.get(eH_col, np.nan)
    aH_g = ak.get("aH_g_SoS", 1.0)

    if uebergabe == "P":
        qH_ce = ak.get("qH_ce_P", 0.0)
        qH_d = ak.get("qH_d_P", 0.0)
        qH_s = ak.get("qH_s_F_Bio", 0.0) if erzeuger in ("P", "SH") else ak.get("qH_s_P", 0.0)
    elif uebergabe == "F":
        qH_ce = ak.get("qH_ce_F", 0.0)
        qH_d = ak.get("qH_d_F", 0.0)
        qH_s = ak.get("qH_s_F_Bio", 0.0) if erzeuger in ("P", "SH") else ak.get("qH_s_F", 0.0)
    elif uebergabe == "eS":
        qH_ce = ak.get("qH_ce_eS", 0.0)
        qH_d = 0.0
        qH_s = 0.0
    else:
        qH_ce, qH_d, qH_s = 0.0, 0.0, 0.0

    if pd.isna(eH_g):
        return np.nan
    return (qh + qH_ce + qH_d + qH_s) * eH_g * aH_g


def _endenergie_ww(ak: pd.Series, erzeuger: str) -> float:
    eTW_col = ERZEUGER_COLS.get(erzeuger, ("eH_g_NK", "eTW_g_NK"))[1]
    eTW_g = ak.get(eTW_col, np.nan)
    if pd.isna(eTW_g):
        return np.nan

    qtw = QTW_STANDARD
    qTW_ce = ak.get("qTW_ce", 0.0)
    qTW_d = ak.get("qTW_d_wz", 0.0)
    qTW_s = ak.get("qTW_s_gTW", 0.0) if erzeuger == "GS" else ak.get("qTW_s_ib", 0.0)
    return (qtw + qTW_ce + qTW_d + qTW_s) * eTW_g


def _endenergie_pe_co2_for_qh(ak, qh_spez, an, uebergabe, erzeuger_code, use_ww, ep):
    if qh_spez is None or pd.isna(qh_spez) or float(qh_spez) <= 0:
        return np.nan, np.nan, np.nan
    qh_end = _endenergie_heizung(ak, float(qh_spez), uebergabe, erzeuger_code)
    if pd.isna(qh_end):
        return np.nan, np.nan, np.nan
    QH_end = qh_end * an
    QTW_end = 0.0
    if use_ww:
        qtw_end = _endenergie_ww(ak, erzeuger_code)
        if not pd.isna(qtw_end):
            QTW_end = qtw_end * an
    Q_gesamt = QH_end + QTW_end
    pe = round(Q_gesamt * ep["fP"], 1) if ep else np.nan
    co2 = round(Q_gesamt * ep["co2"], 1) if ep else np.nan
    return round(Q_gesamt, 1), pe, co2


def _resolve_input_gpkg(path_arg: Optional[str]) -> Path:
    if path_arg:
        p = Path(path_arg)
        return p if p.is_absolute() else COMPUTE_OUTPUTS / p
    candidates = sorted(
        COMPUTE_OUTPUTS.glob("*_mit_energiebilanz.gpkg"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        sys.exit(f"[FEHLER] Keine *_mit_energiebilanz.gpkg in {COMPUTE_OUTPUTS} -- compute_main.py zuerst ausführen.")
    if len(candidates) > 1:
        print(f"[INFO] Mehrere Eingabe-Dateien gefunden, verwende zuletzt geändert: {candidates[0].name}", file=sys.stderr)
    return candidates[0]


def compute(gpkg_path: Path, output_path: Path, anlagenkennwerte_csv: Path = ANLAGENKENNWERTE_CSV) -> None:
    print(f"Lade Gebäude-GPKG: {gpkg_path}", file=sys.stderr)
    gdf = gpd.read_file(str(gpkg_path))
    print(f"  {len(gdf)} Gebäude", file=sys.stderr)

    ak_df = _load_anlagenkennwerte(anlagenkennwerte_csv)

    hat_qh = "ga_qH" in gdf.columns
    if not hat_qh:
        print("Warnung: ga_qH nicht gefunden — bitte compute_main.py zuerst ausführen.", file=sys.stderr)

    # ETL-Eingabespalte sichern, BEVOR sie unten als Ausgabespalte überschrieben wird --
    # beide heißen "energietraeger", haben aber unterschiedliches Vokabular (ETL:
    # Zensus-Kategorien wie "Gas"/"Fernwaerme"; hier: interne ENERGIETRAEGER_PARAMS-
    # Schlüssel wie "erdgas"/"fernwaerme").
    energietraeger_input = (
        gdf["energietraeger"].copy() if "energietraeger" in gdf.columns else pd.Series(None, index=gdf.index)
    )

    gdf["endenergie_heizung_kwh"] = np.nan
    gdf["endenergie_ww_kwh"] = np.nan
    gdf["energietraeger"] = ""
    gdf["erzeuger_code"] = ""
    gdf["uebergabe_typ"] = ""
    gdf["datenquelle"] = ""
    gdf["mapping_hinweis"] = ""
    for szenario in ("unsaniert", "saniert"):
        gdf[f"endenergie_kwh_{szenario}"] = np.nan
        gdf[f"primaerenergie_kwh_{szenario}"] = np.nan
        gdf[f"co2_kg_{szenario}"] = np.nan

    n_ok = n_skip = n_kein_qh = n_fallback = n_zensus = 0

    for idx, row in gdf.iterrows():
        an = row.get("bezugsflaeche", np.nan)
        if pd.isna(an) or an <= 0:
            gdf.at[idx, "mapping_hinweis"] = "bezugsflaeche fehlt oder 0"
            n_skip += 1
            continue

        qh = None
        if hat_qh:
            v = row.get("ga_qH")
            if pd.notna(v) and float(v) > 0:
                qh = float(v)
        if qh is None or qh <= 0:
            gdf.at[idx, "mapping_hinweis"] = "kein ga_qH — compute_main.py zuerst ausführen"
            n_kein_qh += 1
            continue

        fb = _zensus_fallback_erzeuger(energietraeger_input.get(idx), row.get("baujahr"))
        if fb is None:
            erzeuger_code = FALLBACK_ERZEUGER_CODE
            ssf_brenn = None
            hinweis = (
                "kein Energietraeger (Zensus-Luecke oder kein_Energietraeger) — "
                f"energieträger-unabhängiger Fallback-Wert verwendet (erzeuger_code="
                f"'{FALLBACK_ERZEUGER_CODE}', energietraeger='{FALLBACK_ENERGIETRAEGER}')"
            )
            use_ww = True
            n_fallback += 1
        else:
            erzeuger_code, ssf_brenn, hinweis = fb
            use_ww = True
            hinweis += " | WW angenommen"
            n_zensus += 1

        uebergabe = _uebergabe_typ(row.get("gebaeudetyp"), row.get("baujahr"), erzeuger_code)
        ak = _interpolate_ak(ak_df, an)

        qh_end = _endenergie_heizung(ak, qh, uebergabe, erzeuger_code)
        if pd.isna(qh_end):
            gdf.at[idx, "mapping_hinweis"] = f"kein eH,g für Erzeuger {erzeuger_code}"
            n_skip += 1
            continue
        QH_end = qh_end * an

        QTW_end = 0.0
        if use_ww:
            qtw_end = _endenergie_ww(ak, erzeuger_code)
            if not pd.isna(qtw_end):
                QTW_end = qtw_end * an

        ist_fallback = erzeuger_code == FALLBACK_ERZEUGER_CODE
        traeger = FALLBACK_ENERGIETRAEGER if ist_fallback else _energietraeger(ssf_brenn)
        ep = ENERGIETRAEGER_PARAMS.get(traeger)
        if ep is None:
            hinweis += f" | kein fP/CO₂ für Brennstoff '{ssf_brenn}'"

        gdf.at[idx, "endenergie_heizung_kwh"] = round(QH_end, 1)
        gdf.at[idx, "endenergie_ww_kwh"] = round(QTW_end, 1)
        gdf.at[idx, "energietraeger"] = traeger or ""
        gdf.at[idx, "erzeuger_code"] = erzeuger_code
        gdf.at[idx, "uebergabe_typ"] = uebergabe
        gdf.at[idx, "datenquelle"] = "Fallback" if ist_fallback else "Zensus"
        gdf.at[idx, "mapping_hinweis"] = hinweis

        for szenario, qh_col in (("unsaniert", "ga_qH"), ("saniert", "ga_qH_saniert")):
            e, pe, c = _endenergie_pe_co2_for_qh(ak, row.get(qh_col), an, uebergabe, erzeuger_code, use_ww, ep)
            gdf.at[idx, f"endenergie_kwh_{szenario}"] = e
            gdf.at[idx, f"primaerenergie_kwh_{szenario}"] = pe
            gdf.at[idx, f"co2_kg_{szenario}"] = c

        n_ok += 1

    print("\nErgebnis:", file=sys.stderr)
    print(f"  Berechnet (Zensus):       {n_zensus:>6,}", file=sys.stderr)
    print(f"  Berechnet (Fallback-Wert):{n_fallback:>6,}", file=sys.stderr)
    print(f"  Berechnet gesamt:         {n_ok:>6,}", file=sys.stderr)
    print(f"  Kein qh (Typologie):      {n_kein_qh:>6,}", file=sys.stderr)
    print(f"  Übersprungen:             {n_skip:>6,}", file=sys.stderr)

    berechnet = gdf[gdf["endenergie_kwh_unsaniert"].notna()]
    if len(berechnet) > 0:
        print(f"\n  --- Gesamt (n={len(berechnet)}) ---", file=sys.stderr)
        print(f"  Heizung ∅  {berechnet['endenergie_heizung_kwh'].mean():>8,.0f} kWh/a", file=sys.stderr)
        print(f"  WW      ∅  {berechnet['endenergie_ww_kwh'].mean():>8,.0f} kWh/a", file=sys.stderr)
        print(f"  Gesamt  ∅  {berechnet['endenergie_kwh_unsaniert'].mean():>8,.0f} kWh/a", file=sys.stderr)
        print(f"  CO₂     ∅  {berechnet['co2_kg_unsaniert'].mean():>8,.0f} kg/a", file=sys.stderr)
        print(f"  Erzeuger: {dict(berechnet['erzeuger_code'].value_counts())}", file=sys.stderr)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_file(str(output_path), driver="GPKG")
    print(f"\nGespeichert: {output_path}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Endenergiebedarf Heizung + WW nach DIN V 4701-10 (vereinfacht, ohne SSF)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument(
        "--input", default=None, metavar="DATEI",
        help="Dateiname einer *_mit_energiebilanz.gpkg unter computing_outputs/ (Standard: zuletzt geändert)",
    )
    ap.add_argument("-o", "--output", default=None, help="Ausgabe-GPKG (Standard: computing_outputs/<stem>_endenergie.gpkg)")
    ap.add_argument("--anlagenkennwerte", default=str(ANLAGENKENNWERTE_CSV), help="Pfad zur Anlagenkennwerte-CSV")
    args = ap.parse_args()

    in_path = _resolve_input_gpkg(args.input)
    out_path = Path(args.output) if args.output else COMPUTE_OUTPUTS / f"{in_path.stem}_endenergie.gpkg"

    compute(gpkg_path=in_path, output_path=out_path, anlagenkennwerte_csv=Path(args.anlagenkennwerte))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

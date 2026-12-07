#!/usr/bin/env python3
"""
Zensus-2022-Baujahresgitter (bundesweit) bei Destatis holen und das 100m-CSV neben
dieses Skript legen -- Vorbereitung 2 aus 1_ETL/WORKFLOW.md automatisiert, Schritt 1
("Rohdaten beschaffen"). Nur EINMAL nötig, nicht pro Gemeinde: preprocess_zensus_baualter.py
liest danach aus dieser CSV und schneidet pro Lauf auf die gewünschte Region zu
(--boundary/--bbox).

Quelle: https://www.destatis.de/ , Produkt "Gebäude nach Baujahr (Jahrzehnte) in
Gitterzellen" -- offene Daten, Datenlizenz Deutschland (Namensnennung: Statistisches
Bundesamt, Zensus 2022). ZIP enthält 10km-/1km-/100m-Gitter + Datensatzbeschreibung;
hier wird nur die 100m-CSV extrahiert (die anderen sind fürs ETL irrelevant, 1km bleibt
ungenutzt im Verzeichnis-- das 100m-Gitter deckt alle benötigten Fälle ab).

Download ist mit ~23 MB (zip) / ~210 MB (entpackte 100m-CSV) nicht winzig -- deshalb
idempotent: läuft ein zweites Mal nichts, wenn die CSV schon da ist (--force zum
erneuten Laden, z.B. nach einer neuen Zensus-Veröffentlichung).

Verwendung:
  python 1_ETL/input/zensus_baualtersklassen/fetch_zensus_bundesweit.py
  python 1_ETL/input/zensus_baualtersklassen/fetch_zensus_bundesweit.py --force
"""

from __future__ import annotations

import argparse
import sys
import urllib.request
import zipfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ZIP_URL = "https://www.destatis.de/static/DE/zensus/gitterdaten/Gebaeude_nach_Baujahr_Jahrzehnte.zip"
CSV_NAME_IN_ZIP = "Gebaeude_nach_Baujahr/Zensus2022_Baujahr_JZ_100m-Gitter.csv"
TARGET_CSV = SCRIPT_DIR / "Zensus2022_Baujahr_JZ_100m-Gitter.csv"
USER_AGENT = "Mozilla/5.0 (compatible; ENEKA-Karl-ETL/1.0)"


def fetch(force: bool = False) -> Path:
    if TARGET_CSV.is_file() and not force:
        print(f"Bereits vorhanden: {TARGET_CSV} -- nichts zu tun (--force zum Neuladen).", file=sys.stderr)
        return TARGET_CSV

    print(f"Lade {ZIP_URL} …", file=sys.stderr)
    req = urllib.request.Request(ZIP_URL, headers={"User-Agent": USER_AGENT})
    zip_path = SCRIPT_DIR / "_zensus_download.zip"
    with urllib.request.urlopen(req, timeout=300) as resp, open(zip_path, "wb") as f:
        f.write(resp.read())
    print(f"  {zip_path.stat().st_size:,} Bytes geladen.", file=sys.stderr)

    print(f"Entpacke {CSV_NAME_IN_ZIP} …", file=sys.stderr)
    with zipfile.ZipFile(zip_path) as zf:
        with zf.open(CSV_NAME_IN_ZIP) as src, open(TARGET_CSV, "wb") as dst:
            dst.write(src.read())
    zip_path.unlink()
    print(f"✓ Gespeichert: {TARGET_CSV} ({TARGET_CSV.stat().st_size:,} Bytes)", file=sys.stderr)
    return TARGET_CSV


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="Erneut laden, auch wenn CSV schon vorhanden ist")
    args = ap.parse_args()
    fetch(force=args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

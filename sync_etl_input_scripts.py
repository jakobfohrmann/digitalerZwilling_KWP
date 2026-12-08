#!/usr/bin/env python3
"""Kopiert bei jedem Container-Start alle *.py-Dateien aus der zur Build-Zeit gebackenen
Referenzkopie (REF_DIR, außerhalb jedes Volume-Mounts) in den tatsächlichen,
per Docker-Volume persistenten 1_ETL/input/-Baum.

Hintergrund: docker-compose.yml mountet 1_ETL/input/ als named volume (Upload-Ziel für
LOD2/Zensus/Flächendenkmal/ALKIS-Fetch, siehe pipeline_dashboard/uploads.py). Docker
befüllt ein named volume nur beim ALLERERSTEN Start aus dem Image -- jedes spätere
Image-Update mit geändertem/neuem Code unter 1_ETL/input/ (z.B. ein neues
Preprocessing-Skript) würde sonst stillschweigend vom alten, bereits im Volume
liegenden Stand verdeckt und nie ankommen. Dieses Skript gleicht das bei jedem
Container-Start wieder an -- nur *.py wird überschrieben, alle Daten/Uploads/Caches
bleiben unberührt."""

from __future__ import annotations

import shutil
from pathlib import Path

REF_DIR = Path("/opt/etl_input_ref")
LIVE_DIR = Path("/app/1_ETL/input")


def main() -> int:
    if not REF_DIR.is_dir():
        return 0

    n = 0
    for src in REF_DIR.rglob("*.py"):
        rel = src.relative_to(REF_DIR)
        dest = LIVE_DIR / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        n += 1
    print(f"[sync_etl_input_scripts] {n} *.py-Dateien nach {LIVE_DIR} synchronisiert.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

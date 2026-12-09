FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# System dependencies (for geopandas stack if wheels need build tooling)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
  && rm -rf /var/lib/apt/lists/*

# Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt flask gunicorn numpy

# Application code
COPY . .

# Referenzkopien außerhalb jedes Volume-Mounts (siehe docker-entrypoint.sh/
# sync_etl_input_scripts.py) -- sowohl 1_ETL/input/ als auch computing_inputs/ sind in
# docker-compose.yml als named volumes gemountet und werden von Docker nur beim
# allerersten Start aus dem Image befüllt; ohne diese Referenzen blieben spätere
# Image-Updates an Skripten (1_ETL/input/) oder Referenzdaten (params_klima_*,
# z.B. anlagenkennwerte_groeger.CSV) vom alten Volume-Inhalt verdeckt.
RUN cp -r 1_ETL/input /opt/etl_input_ref
RUN cp -r "2_COMPUTE/computing_inputs/params_klima_gebäudetypologie" /opt/params_klima_ref

RUN chmod +x docker-entrypoint.sh
ENTRYPOINT ["./docker-entrypoint.sh"]

# Zwei Dienste aus demselben Image (siehe docker-compose.yml: Services 'web' und
# 'dashboard' überschreiben command/working_dir jeweils) -- Standard-CMD bleibt die
# Visualize-App für Abwärtskompatibilität, falls der Container ohne compose gestartet wird.
CMD ["gunicorn", "-b", "0.0.0.0:8000", "--chdir", "3_VISUALIZE", "app:app", "--workers=2", "--threads=4", "--timeout=120"]

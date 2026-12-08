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

# Referenzkopie der 1_ETL/input/-Skripte außerhalb jedes Volume-Mounts (siehe
# docker-entrypoint.sh/sync_etl_input_scripts.py) -- 1_ETL/input/ wird in
# docker-compose.yml als named volume gemountet und von Docker nur beim allerersten
# Start aus dem Image befüllt; ohne diese Referenz würde jedes spätere Image-Update
# an Skripten unter 1_ETL/input/ vom alten Volume-Inhalt verdeckt bleiben.
RUN cp -r 1_ETL/input /opt/etl_input_ref

RUN chmod +x docker-entrypoint.sh
ENTRYPOINT ["./docker-entrypoint.sh"]

# Zwei Dienste aus demselben Image (siehe docker-compose.yml: Services 'web' und
# 'dashboard' überschreiben command/working_dir jeweils) -- Standard-CMD bleibt die
# Visualize-App für Abwärtskompatibilität, falls der Container ohne compose gestartet wird.
CMD ["gunicorn", "-b", "0.0.0.0:8000", "--chdir", "3_VISUALIZE", "app:app", "--workers=2", "--threads=4", "--timeout=120"]

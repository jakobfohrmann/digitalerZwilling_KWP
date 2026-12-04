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

# Zwei Dienste aus demselben Image (siehe docker-compose.yml: Services 'web' und
# 'dashboard' überschreiben command/working_dir jeweils) -- Standard-CMD bleibt die
# Visualize-App für Abwärtskompatibilität, falls der Container ohne compose gestartet wird.
CMD ["gunicorn", "-b", "0.0.0.0:8000", "--chdir", "3_VISUALIZE", "app:app", "--workers=2", "--threads=4", "--timeout=120"]

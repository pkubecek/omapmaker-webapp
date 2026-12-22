# Systémový GDAL/GEOS/PROJ není potřeba — rasterio, fiona, pyogrio, shapely
# i pyproj si je nesou ve svých balíčcích (wheels).
FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# Výpis z podprocesů jobů hned do logu Railway (jinak se bufferuje a při
# zabití jobu ztratí)
ENV PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
#rebuild
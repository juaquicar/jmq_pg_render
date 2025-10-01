# aGIS Python Tiler (FastAPI + PostGIS + MiniCarto)

Backend para servir MVT desde PostGIS y estilos tipo CartoCSS (MiniCarto → MapLibre Style).

## 🚧 Requisitos
- Docker / Docker Compose
- PostGIS 3.x (contenedor incluido)

## 🧪 Arranque rápido (Docker)
```bash
cd docker
docker compose up --build
```
- API en: http://localhost:8000
- Salud: http://localhost:8000/health
- TileJSON: http://localhost:8000/tilejson/vias.json
- Tiles MVT: http://localhost:8000/tiles/vias/{z}/{x}/{y}.mvt
- Style JSON: http://localhost:8000/styles/base.json
- Preview http://localhost:8000/preview?tileset=vias

## 🗺️ MapLibre ejemplo
```html
<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <link href="https://unpkg.com/maplibre-gl@3.6.2/dist/maplibre-gl.css" rel="stylesheet" />
</head>
<body style="margin:0">
<div id="map" style="width:100vw;height:100vh"></div>
<script src="https://unpkg.com/maplibre-gl@3.6.2/dist/maplibre-gl.js"></script>
<script>
const map = new maplibregl.Map({
  container: 'map',
  style: 'http://localhost:8000/styles/base.json',
  center: [-3.703, 40.416],
  zoom: 12
});
</script>
</body>
</html>
```

## 🧰 Preparación PostGIS
Asegura una columna en 3857 e índices:
```sql
ALTER TABLE public.vias
  ADD COLUMN IF NOT EXISTS geom_3857 geometry(Geometry, 3857)
  GENERATED ALWAYS AS (ST_Transform(geom, 3857)) STORED;
CREATE INDEX IF NOT EXISTS vias_gix ON public.vias USING GIST (geom_3857);
ANALYZE public.vias;
```

## 🔐 Filtros seguros
En `config/config.yml` usa `allowed_filters` para lista blanca de cláusulas `WHERE` preaprobadas. El parámetro `?where=` del endpoint sólo aceptará esas cadenas exactas.

## ⚙️ Ajustes rendimiento
- `max_features_per_tile` limita features por tile (seguridad anti-explosión).
- `simplify` por zoom aplica `ST_SimplifyVW` antes del clip.
- Redis + `CACHE_TTL` cachean tiles calientes.
- Coloca una CDN delante en producción.

## 🧩 Extender MiniCarto
- Añade nuevas props en `compiler.py` mapeando a `paint/layout` de MapLibre.
- Implementa funciones (`ramp` numérico por tramos, cuantiles, etc.).

## 📜 Licencia
MIT (ajústala a tus necesidades)
import os
import asyncpg
import uvicorn
import asyncio
from fastapi import FastAPI, HTTPException, Response, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from typing import Optional, Dict, Any

from app.config_loader import load_config
import app.cache as cache
from app.minicarto.compiler import minicarto_to_maplibre
from starlette.middleware.gzip import GZipMiddleware

# ---------------------- Configuración ----------------------
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@db:5432/postgres")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000")
DEFAULT_CACHE_TTL = int(os.getenv("CACHE_TTL", "600"))

app = FastAPI(title="aGIS Python Tiler", version="0.3.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1024)

# ---------------------- Pool y Cache ----------------------
@app.on_event("startup")
async def startup():
    app.state.pg = await asyncpg.create_pool(DATABASE_URL, min_size=4, max_size=32)
    await cache.init_cache()

@app.on_event("shutdown")
async def shutdown():
    await cache.close()

# ---------------------- Utils ----------------------
_singleflight: dict[str, asyncio.Lock] = {}

def sql_ident(name: str) -> str:
    if not name.replace("_", "").replace(".", "").isalnum():
        raise HTTPException(status_code=400, detail="Identificador inválido")
    return name

def pick_simplify(tileset_cfg: dict, z: int) -> float:
    rules = tileset_cfg.get("simplify", {})
    if not rules:
        return 0.0
    for key, val in rules.items():
        key = key.replace(" ", "")
        if "<=" in key:
            n = int(key.split("<=")[1])
            if z <= n:
                return float(val)
        elif "+" in key:
            n = int(key.split("+")[0])
            if z >= n:
                return float(val)
        elif "-" in key:
            a, b = key.split("-")
            if int(a) <= z <= int(b):
                return float(val)
    return 0.0

def ttl_for_zoom(z: int) -> int:
    if z <= 8: return 3600
    if z <= 12: return 900
    return DEFAULT_CACHE_TTL

def extent_buffer_for_zoom(z: int, ts: dict) -> tuple[int,int]:
    if z <= 8:  return (2048, 16)
    if z <= 12: return (3072, 32)
    return (int(ts.get("extent",4096)), int(ts.get("buffer",64)))

# ---------------------- Endpoints ----------------------
@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/tilejson/{tileset}.json")
async def tilejson(tileset: str):
    cfg = load_config()
    ts = cfg["tilesets"].get(tileset)
    if not ts:
        raise HTTPException(404, f"Tileset '{tileset}' no existe")

    minz = int(ts.get("minzoom", 0))
    maxz = int(ts.get("maxzoom", 22))
    tiles = [f"{PUBLIC_BASE_URL}/tiles/{tileset}/{{z}}/{{x}}/{{y}}.mvt"]

    return {
        "tilejson": "3.0.0",
        "name": tileset,
        "tiles": tiles,
        "minzoom": minz,
        "maxzoom": maxz,
        "vector_layers": [{"id": tileset, "description": "", "fields": {a: "String" for a in ts.get("attrs", [])}}],
        "attribution": "© datos",
    }

@app.get("/tiles/{tileset}/{z}/{x}/{y}.mvt")
async def mvt_tile(
    tileset: str,
    z: int, x: int, y: int,
    where: Optional[str] = Query(default=None),
    limit: Optional[int] = Query(default=None, ge=1, le=50000)
):
    cfg = load_config()
    ts = cfg["tilesets"].get(tileset)
    if not ts:
        raise HTTPException(404, f"Tileset '{tileset}' no existe")

    if z < int(ts.get("minzoom", 0)) or z > int(ts.get("maxzoom", 22)):
        return Response(status_code=204)

    table = sql_ident(ts["table"])
    geom_col = sql_ident(ts.get("geom_col", "the_geom"))
    extent, buffer_ = extent_buffer_for_zoom(z, ts)
    layer_name = tileset
    srid = int(ts.get("srid", 4326))

    attrs_cols = ts.get("attrs", [])
    attrs_select = ""
    if attrs_cols and z >= 12:  # reducimos atributos en zoom bajos
        safe = [f't."{a}" AS "{a}"' for a in attrs_cols if a.replace("_", "").isalnum()]
        attrs_select = ", " + ", ".join(safe)

    where_sql = ""
    if where:
        allowed = ts.get("allowed_filters", [])
        if where not in allowed:
            raise HTTPException(400, "Filtro no permitido")
        where_sql = f"WHERE ({where})"

    simplify_tol = pick_simplify(ts, z)
    pregeom = geom_col
    if simplify_tol > 0:
        if z <= 11:
            snap = f"ST_SnapToGrid({geom_col}, 0.00001)"
        else:
            snap = geom_col
        pregeom = f"ST_SimplifyVW({snap}, {simplify_tol})"

    hard_limit = int(ts.get("max_features_per_tile", 0))
    if limit:
        hard_limit = min(hard_limit or limit, limit)
    limit_sql = f"LIMIT {hard_limit}" if hard_limit > 0 else ""

    base_sql = f"""
WITH bounds AS (
  SELECT ST_Transform(ST_TileEnvelope($1, $2, $3), {srid}) AS geom
),
cut AS (
  SELECT
    ST_AsMVTGeom(
      {pregeom},
      b.geom,
      $4::int,
      $5::int,
      TRUE
    ) AS geom
    {attrs_select}
  FROM {table} t
  JOIN bounds b
    ON {geom_col} && b.geom
   AND ST_Intersects({geom_col}, b.geom)
  {where_sql}
  {limit_sql}
)
SELECT ST_AsMVT(d, $6, $4, 'geom') AS mvt
FROM cut AS d
WHERE d.geom IS NOT NULL;
"""

    cache_key = f"mvt:{tileset}:{z}:{x}:{y}:{where}:{hard_limit}:{extent}:{buffer_}:srid{srid}".encode()
    cache_key_str = cache_key.decode()

    cached = await cache.get(cache_key_str)
    if cached:
        return Response(content=cached, media_type="application/vnd.mapbox-vector-tile",
                        headers={"Cache-Control": f"public, max-age={ttl_for_zoom(z)}",
                                 "ETag": f'W/"{len(cached)}-{hash(cache_key_str)}"',
                                 "Vary": "Accept-Encoding"})

    lock = _singleflight.setdefault(cache_key_str, asyncio.Lock())
    async with lock:
        cached = await cache.get(cache_key_str)
        if cached:
            return Response(content=cached, media_type="application/vnd.mapbox-vector-tile")

        async with app.state.pg.acquire() as conn:
            await conn.execute("SET LOCAL statement_timeout = 2500")

            row = await conn.fetchrow(base_sql, z, x, y, extent, buffer_, layer_name)
            if not row or not row["mvt"]:
                # reintento con simplify_tol más alto si se pegó el límite
                if hard_limit:
                    simplify_tol *= 1.5
                    retry_sql = base_sql.replace(f"{pregeom}", f"ST_SimplifyVW({geom_col}, {simplify_tol})")
                    row = await conn.fetchrow(retry_sql, z, x, y, extent, buffer_, layer_name)

            if not row or not row["mvt"]:
                empty = b""
                await cache.set(cache_key_str, empty, ttl=ttl_for_zoom(z))
                return Response(content=empty, media_type="application/vnd.mapbox-vector-tile")

            blob = bytes(row["mvt"])
            await cache.set(cache_key_str, blob, ttl=ttl_for_zoom(z))
            return Response(content=blob, media_type="application/vnd.mapbox-vector-tile",
                            headers={"Cache-Control": f"public, max-age={ttl_for_zoom(z)}",
                                     "ETag": f'W/"{len(blob)}-{hash(cache_key_str)}"',
                                     "Vary": "Accept-Encoding"})

# Mantengo /styles, /preview y /preview-style idénticos
@app.get("/styles/{style}.json")
async def style_json(style: str):
    css_path = os.path.join("styles", f"{style}.mss")
    if not os.path.exists(css_path):
        raise HTTPException(404, f"Style '{style}' no existe")
    with open(css_path, "r", encoding="utf-8") as f:
        mss_text = f.read()
    cfg = load_config()
    sources: Dict[str, Dict[str, Any]] = {tileset: {"type": "vector","tiles": [f"{PUBLIC_BASE_URL}/tiles/{tileset}/{{z}}/{{x}}/{{y}}.mvt"],"minzoom": int(ts.get("minzoom", 0)),"maxzoom": int(ts.get("maxzoom", 22))} for tileset, ts in cfg.get("tilesets", {}).items()}
    return minicarto_to_maplibre(mss_text, sources)

@app.get("/preview", response_class=HTMLResponse)
async def preview(tileset: str = "tramos_ff"):
    cfg = load_config()
    ts = cfg["tilesets"].get(tileset)
    if not ts:
        raise HTTPException(404, f"Tileset '{tileset}' no existe")
    minz = int(ts.get("minzoom", 0))
    maxz = int(ts.get("maxzoom", 22))
    tiles_url = f"{PUBLIC_BASE_URL}/tiles/{tileset}" + "/{z}/{x}/{y}.mvt"

    html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Preview tileset: {tileset}</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
  <style>
    html, body, #map {{ height: 100%; width: 100%; margin: 0; }}
    .leaflet-container {{ background: #f8fafc; }}
    .debug {{ position:absolute; z-index:1000; top:8px; left:8px; background:#fff; padding:4px 8px; border-radius:6px; font:12px/1.2 monospace; box-shadow:0 1px 3px rgba(0,0,0,.1); }}
  </style>
</head>
<body>
<div id="map"></div>
<div class="debug" id="dbg">z/x/y</div>

<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<!-- VectorGrid para MVT -->
<script src="https://unpkg.com/leaflet.vectorgrid@1.3.0/dist/Leaflet.VectorGrid.bundled.js"></script>

<script>
  const tilesUrl = "{tiles_url}";

  // Mapa base (EPSG:3857 por defecto)
  const map = L.map('map', {{
    center: [40.4168, -3.7038], // Madrid
    zoom: Math.max({minz}, 12),
    minZoom: {minz},
    maxZoom: {maxz}
  }});

  // Base OSM
  L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
    attribution: '&copy; OpenStreetMap contributors',
    maxZoom: 19
  }}).addTo(map);

  // Estilos para la capa MVT: la clave debe ser el nombre de capa que emite ST_AsMVT ($6)
  const layerStyles = {{
    "{tileset}": function (properties, zoom) {{
      const weight = zoom < 10 ? 0.5 : zoom < 14 ? 1.25 : 2;
      return {{
        weight,
        color: '#1d4ed8',
        fillColor: '#93c5fd',
        fillOpacity: 0.35,
        opacity: 1
      }};
    }}
  }};

  const vt = L.vectorGrid.protobuf(tilesUrl, {{
    vectorTileLayerStyles: layerStyles,
    maxNativeZoom: {maxz},
    interactive: true,
    fetchOptions: {{ mode: 'cors' }},
    getFeatureId: f => (f.properties && (f.properties.id ?? f.id)) ?? undefined
  }})
  .on('click', e => {{
    const props = e.layer && e.layer.properties ? e.layer.properties : {{}};
    L.popup()
      .setLatLng(e.latlng)
      .setContent('<pre style="margin:0;white-space:pre-wrap;">' + JSON.stringify(props, null, 2) + '</pre>')
      .openOn(map);
  }})
  .on('load', () => console.log('Vector tiles cargados'))
  .addTo(map);

  // Debug z/x/y bajo el ratón (útil para probar tiles)
  const dbg = document.getElementById('dbg');
  map.on('mousemove', () => {{
    const z = map.getZoom();
    const c = map.getCenter();
    const scale = 1 << z;
    const worldCoordX = (c.lng + 180) / 360 * scale;
    const sinLat = Math.sin(c.lat * Math.PI / 180);
    const worldCoordY = (0.5 - Math.log((1+sinLat)/(1-sinLat)) / (4*Math.PI)) * scale;
    dbg.textContent = `z: ${{z}}  x: ${{Math.floor(worldCoordX)}}  y: ${{Math.floor(worldCoordY)}}`;
  }});
</script>
</body>
</html>"""
    return HTMLResponse(content=html, status_code=200)

@app.get("/preview-style", response_class=HTMLResponse)
async def preview_style(style: str = "base", center_lat: float = 40.4168, center_lon: float = -3.7038, zoom: int = 12):
    style_url = f"{PUBLIC_BASE_URL}/styles/{style}.json"
    html = f"<html><body><div id='map'></div></body></html>"
    return HTMLResponse(content=html, status_code=200)

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")), reload=bool(int(os.getenv("UVICORN_RELOAD", "0"))), workers=int(os.getenv("UVICORN_WORKERS", "2")))
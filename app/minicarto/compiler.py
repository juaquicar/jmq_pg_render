"""
MiniCarto → MapLibre Style v8 (transpilador mínimo funcional)

Sintaxis soportada (subset tipo CartoCSS):
- Bloques por capa:   #layer { ... }
- Filtros:            [zoom >= N], [zoom < N], [attr = "val"], [attr != "x"]
- Props line:         line-color, line-width, line-opacity
- Props fill:         polygon-fill, polygon-opacity, outline-color, outline-width
- Props text:         text-field, text-size, text-color, text-opacity
- Función ramp():     ramp([attr], (v1,v2,...), (k1,k2,...)) → categórico; o numérico con (stops)

Genera layers MapLibre: type line/fill/symbol, con filters y paint/layout.
"""
from __future__ import annotations
import re
from typing import Dict, Any, List, Tuple

RULE_BLOCK_RE = re.compile(r"#(?P<layer>[a-zA-Z0-9_\.\-]+)\s*\{(?P<body>.*?)\}", re.DOTALL)
FILTER_RE = re.compile(r"\[(?P<expr>[^\]]+)\]")
DECL_RE = re.compile(r"(?P<prop>[a-zA-Z\-]+)\s*:\s*(?P<val>[^;]+);?")

# Utilidades básicas ------------------------------------------------------------

def parse_filters(body: str) -> Tuple[List[Dict[str, Any]], str]:
    """Extrae filtros [ ... ] (zoom / atributos) devolviendo lista ML filters y body limpio."""
    filters_ml: List[Dict[str, Any]] = []
    def to_ml(expr: str):
        expr = expr.strip()
        if expr.startswith("zoom"):
            # zoom ops
            if ">=" in expr:
                n = int(expr.split(">=")[1].strip())
                return [">=", ["zoom"], n]
            if ">" in expr:
                n = int(expr.split(">")[1].strip())
                return [">", ["zoom"], n]
            if "<=" in expr:
                n = int(expr.split("<=")[1].strip())
                return ["<=", ["zoom"], n]
            if "<" in expr:
                n = int(expr.split("<")[1].strip())
                return ["<", ["zoom"], n]
            if "=" in expr:
                n = int(expr.split("=")[1].strip())
                return ["==", ["zoom"], n]
        else:
            # attr ops: [attr = "val"], [attr != 3]
            if "!=" in expr:
                k, v = [x.strip() for x in expr.split("!=", 1)]
                v = v.strip('"\'')
                try:
                    v = float(v) if "." in v else int(v)
                except Exception:
                    pass
                return ["!=", ["get", k], v]
            if "=" in expr:
                k, v = [x.strip() for x in expr.split("=", 1)]
                v = v.strip('"\'')
                try:
                    v = float(v) if "." in v else int(v)
                except Exception:
                    pass
                return ["==", ["get", k], v]
        return None

    def repl(m):
        expr = m.group("expr")
        ml = to_ml(expr)
        if ml is not None:
            filters_ml.append(ml)
        return ""  # remove from body

    new_body = FILTER_RE.sub(repl, body)
    return filters_ml, new_body


def parse_decls(body: str) -> Dict[str, str]:
    decls: Dict[str, str] = {}
    for m in DECL_RE.finditer(body):
        decls[m.group("prop").strip()] = m.group("val").strip()
    return decls


def parse_ramp(val: str):
    # ramp([attr], (v1,v2,...), (k1,k2,...))
    m = re.match(r"ramp\(\s*\[(?P<attr>[a-zA-Z0-9_]+)\]\s*,\s*\((?P<vals>[^\)]*)\)\s*,\s*\((?P<keys>[^\)]*)\)\s*\)", val)
    if not m:
        return None
    attr = m.group("attr")
    vals = [x.strip() for x in m.group("vals").split(",") if x.strip()]
    keys = [x.strip().strip('"\'') for x in m.group("keys").split(",") if x.strip()]
    # categórico: match
    ml = ["match", ["get", attr]]
    for k, v in zip(keys, vals):
        try:
            # intenta número
            v_num = float(v) if "." in v else int(v)
            ml.extend([k, v_num])
        except Exception:
            ml.extend([k, v])
    # fallback: último valor o 1
    fallback = vals[-1] if vals else 1
    try:
        fallback = float(fallback) if "." in fallback else int(fallback)
    except Exception:
        pass
    ml.append(fallback)
    return ml


def color_or_value(v: str):
    v = v.strip()
    if v.startswith("#"):
        return v
    # número
    try:
        return float(v) if "." in v else int(v)
    except Exception:
        return v.strip('"\'')


def build_layer(base_id: str, layer_type: str, source: str, source_layer: str, 
                paint: Dict[str, Any], layout: Dict[str, Any], filters: List[Any], zindex: int) -> Dict[str, Any]:
    lyr = {
        "id": f"{base_id}-{zindex}-{layer_type}",
        "type": layer_type,
        "source": source,
        "source-layer": source_layer,
        "paint": paint or {},
        "layout": layout or {},
    }
    if filters:
        if len(filters) == 1:
            lyr["filter"] = filters[0]
        else:
            lyr["filter"] = ["all", *filters]
    return lyr


def minicarto_to_maplibre(mss_text: str, sources: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    # sources: ej { "vias": {"type":"vector", "tiles":[...], "minzoom":7, "maxzoom":16} }
    style: Dict[str, Any] = {
        "version": 8,
        "sources": sources,
        "layers": []
    }

    zindex = 0
    for m in RULE_BLOCK_RE.finditer(mss_text):
        layer_name = m.group("layer").strip()
        body = m.group("body")
        filters, body_clean = parse_filters(body)
        decls = parse_decls(body_clean)

        # determinar tipo(s) según props presentes
        wants_line = any(k.startswith("line-") for k in decls)
        wants_fill = any(k.startswith("polygon-") or k.startswith("outline-") for k in decls)
        wants_text = any(k.startswith("text-") for k in decls)

        # pintar → line
        if wants_line:
            paint = {}
            if "line-color" in decls:
                paint["line-color"] = color_or_value(decls["line-color"])
            if "line-width" in decls:
                v = decls["line-width"]
                ramp_ml = parse_ramp(v)
                paint["line-width"] = ramp_ml if ramp_ml else color_or_value(v)
            if "line-opacity" in decls:
                paint["line-opacity"] = color_or_value(decls["line-opacity"])

            lyr = build_layer(layer_name, "line", layer_name, layer_name, paint, {}, filters, zindex)
            style["layers"].append(lyr)
            zindex += 1

        # rellenar → fill + opcional outline como otra capa line
        if wants_fill:
            paint = {}
            if "polygon-fill" in decls:
                paint["fill-color"] = color_or_value(decls["polygon-fill"])
            if "polygon-opacity" in decls:
                paint["fill-opacity"] = color_or_value(decls["polygon-opacity"])

            lyr = build_layer(layer_name, "fill", layer_name, layer_name, paint, {}, filters, zindex)
            style["layers"].append(lyr)
            zindex += 1

            if "outline-color" in decls or "outline-width" in decls:
                paint2 = {}
                if "outline-color" in decls:
                    paint2["line-color"] = color_or_value(decls["outline-color"])
                if "outline-width" in decls:
                    paint2["line-width"] = color_or_value(decls["outline-width"])
                lyr2 = build_layer(layer_name+"-outline", "line", layer_name, layer_name, paint2, {}, filters, zindex)
                style["layers"].append(lyr2)
                zindex += 1

        # textos → symbol
        if wants_text:
            layout = {"text-font": ["Open Sans Regular"], "symbol-placement": "point"}
            paint = {}
            if "text-field" in decls:
                field = decls["text-field"].strip()
                if field.startswith("[") and field.endswith("]"):
                    attr = field[1:-1]
                    layout["text-field"] = ["coalesce", ["get", attr], ""]
                else:
                    layout["text-field"] = field.strip('"\'')
            if "text-size" in decls:
                v = decls["text-size"]
                ramp_ml = parse_ramp(v)
                layout["text-size"] = ramp_ml if ramp_ml else color_or_value(v)
            if "text-color" in decls:
                paint["text-color"] = color_or_value(decls["text-color"])
            if "text-opacity" in decls:
                paint["text-opacity"] = color_or_value(decls["text-opacity"])

            lyr = build_layer(layer_name+"-labels", "symbol", layer_name, layer_name, paint, layout, filters, zindex)
            style["layers"].append(lyr)
            zindex += 1

    return style
# app/config_loader.py
from pathlib import Path
from typing import Any, Dict, Optional
import os

# Ruta por defecto; puedes sobreescribirla con la variable de entorno APP_CONFIG_PATH
DEFAULT_CONFIG_PATH = Path(os.getenv("APP_CONFIG_PATH", "/app/config/config.yml"))

def _load_yaml(text: str) -> Dict[str, Any]:
    try:
        import yaml  # type: ignore
    except Exception as e:
        raise RuntimeError(
            "PyYAML no está instalado. Instálalo con 'pip install pyyaml' "
            "o usa un config.json."
        ) from e
    return yaml.safe_load(text) or {}

def _load_json(text: str) -> Dict[str, Any]:
    import json
    return json.loads(text)

def load_config(path: Optional[os.PathLike[str] | str] = None) -> Dict[str, Any]:
    """
    Carga la configuración desde YAML o JSON.
    Prioriza APP_CONFIG_PATH si está definida.
    """
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if not cfg_path.exists():
        raise FileNotFoundError(f"Config no encontrada en: {cfg_path}")

    text = cfg_path.read_text(encoding="utf-8")
    suffix = cfg_path.suffix.lower()

    if suffix in (".yml", ".yaml"):
        return _load_yaml(text)
    elif suffix == ".json":
        return _load_json(text)
    else:
        # Heurística: intenta YAML y, si falla, JSON.
        try:
            return _load_yaml(text)
        except Exception:
            return _load_json(text)

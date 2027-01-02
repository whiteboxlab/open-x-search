"""Cross-platform config & secret management (zero plaintext leaks)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

APP_DIR_NAME = "open-x-search"

MANAGED_KEYS: tuple[str, ...] = (
    "TWITTERAPI_IO_KEY",
    "KEENABLE_API_KEY",
    "MONID_API_KEY",
    "TREG_API_KEY",
    "ATEVE_API_KEY",
    "TINYFISH_API_KEY",
    "CONTEXT_DEV_API_KEY",
    "EPOCHAL_API_KEY",
    "GAINFLOW_API_KEY",
    "EXA_API_KEY",
    "TAVILY_API_KEY",
    "SERPER_API_KEY",
    "FIRECRAWL_API_KEY",
    "JINA_API_KEY",
    "LINKUP_API_KEY",
    "LANGSEARCH_API_KEY",
    "SEARXNG_URL",
)


def get_config_dir() -> Path:
    override = os.environ.get("OPEN_X_SEARCH_HOME", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_DIR_NAME
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / APP_DIR_NAME
    return Path.home() / ".config" / APP_DIR_NAME


def get_cache_dir() -> Path:
    override = os.environ.get("OPEN_X_SEARCH_HOME", "").strip()
    if override:
        return Path(override).expanduser() / "cache"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_DIR_NAME
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        return Path(xdg) / APP_DIR_NAME
    return Path.home() / ".cache" / APP_DIR_NAME


def get_config_file() -> Path:
    return get_config_dir() / "config.json"


def _read_win_user_env(name: str) -> str:
    if sys.platform != "win32":
        return ""
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            val, _ = winreg.QueryValueEx(key, name)
            return val.strip() if isinstance(val, str) else ""
    except OSError:
        return ""


def load_config_file(path: Path | None = None) -> dict[str, Any]:
    fp = path or get_config_file()
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_config_file(data: dict[str, Any], path: Path | None = None) -> Path:
    fp = path or get_config_file()
    fp.parent.mkdir(parents=True, exist_ok=True)
    tmp = fp.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(fp)
    if sys.platform != "win32":
        try:
            os.chmod(fp, 0o600)
        except OSError:
            pass
    return fp


def get_secret(name: str, *, config_path: Path | None = None) -> str:
    """Resolve a key in priority order: process ENV -> local config.json -> Windows HKCU\\Environment."""
    v = os.environ.get(name, "").strip()
    if v:
        return v
    cfg = load_config_file(config_path)
    keys = cfg.get("keys") if isinstance(cfg.get("keys"), dict) else {}
    v2 = str(keys.get(name) or "").strip()
    if v2:
        return v2
    return _read_win_user_env(name)


def set_secret(name: str, value: str, *, config_path: Path | None = None) -> Path:
    norm = name.strip().upper()
    if norm not in MANAGED_KEYS:
        raise ValueError(f"Unsupported key {norm!r}. Allowed: {', '.join(MANAGED_KEYS)}")
    cfg = load_config_file(config_path)
    keys = cfg.get("keys") if isinstance(cfg.get("keys"), dict) else {}
    cleaned = value.strip()
    if cleaned:
        keys[norm] = cleaned
    else:
        keys.pop(norm, None)
    cfg["keys"] = keys
    return save_config_file(cfg, config_path)


def mask_value(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "*" * len(val)
    return f"{val[:4]}...{val[-3:]} (len={len(val)})"


def list_configured_keys(*, config_path: Path | None = None) -> dict[str, str]:
    result: dict[str, str] = {}
    for k in MANAGED_KEYS:
        val = get_secret(k, config_path=config_path)
        if val:
            result[k] = mask_value(val)
    return result

"""Configuration loading: YAML file + environment variable overrides."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "config.yaml"

# Environment variables that override config values (useful for GitHub Actions).
ENV_OVERRIDES: dict[str, tuple[str, ...]] = {
    "AMAZON_AFFILIATE_TAG": ("amazon", "affiliate_tag"),
    "AMAZON_MARKETPLACE": ("amazon", "marketplace"),
    "YOUTUBE_CLIENT_SECRET_FILE": ("youtube", "client_secret_file"),
    "YOUTUBE_TOKEN_FILE": ("youtube", "token_file"),
}


class ConfigError(RuntimeError):
    pass


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _set_nested(cfg: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    node = cfg
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = value


def load_config(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Load config YAML, apply env overrides, resolve relative paths."""
    cfg_path = Path(path) if path else Path(os.environ.get("PRODUCTVID_CONFIG", DEFAULT_CONFIG_PATH))
    if not cfg_path.exists():
        raise ConfigError(f"Config file not found: {cfg_path}")

    with cfg_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    defaults_path = REPO_ROOT / "config" / "config.example.yaml"
    if defaults_path.exists() and defaults_path.resolve() != cfg_path.resolve():
        with defaults_path.open("r", encoding="utf-8") as fh:
            defaults = yaml.safe_load(fh) or {}
        cfg = _deep_merge(defaults, raw)
    else:
        cfg = raw

    for env_name, path_keys in ENV_OVERRIDES.items():
        value = os.environ.get(env_name)
        if value:
            _set_nested(cfg, path_keys, value)

    cfg["_config_path"] = str(cfg_path)
    cfg["_repo_root"] = str(REPO_ROOT)
    return cfg


def resolve_path(cfg: dict[str, Any], value: str | os.PathLike[str]) -> Path:
    """Resolve a possibly-relative path against the repo root."""
    p = Path(value).expanduser()
    if p.is_absolute():
        return p
    return Path(cfg.get("_repo_root", REPO_ROOT)) / p


def get(cfg: dict[str, Any], *keys: str, default: Any = None) -> Any:
    node: Any = cfg
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node

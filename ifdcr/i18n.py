"""Tiny translation helper. English is the default and the fallback."""
from __future__ import annotations

import json
import logging

from .paths import resource_dir

log = logging.getLogger(__name__)

LANGUAGES = {"en": "English", "th": "ไทย", "zh": "中文"}
DEFAULT = "en"

_tables: dict[str, dict[str, str]] = {}
_current = DEFAULT


class _Missing(dict):
    def __missing__(self, key):
        return "?"


def _load(lang: str) -> dict[str, str]:
    if lang not in _tables:
        path = resource_dir() / "locales" / f"{lang}.json"
        try:
            _tables[lang] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            log.error("cannot load locale %s: %s", lang, e)
            _tables[lang] = {}
    return _tables[lang]


def set_language(lang: str) -> None:
    global _current
    _current = lang if lang in LANGUAGES else DEFAULT


def get_language() -> str:
    return _current


def has(key: str) -> bool:
    return key in _load(_current) or key in _load(DEFAULT)


def t(key: str, **params) -> str:
    text = _load(_current).get(key) or _load(DEFAULT).get(key) or key
    if params:
        try:
            text = text.format_map(_Missing(params))
        except (ValueError, IndexError):
            pass
    return text

"""文案查表。

语言文件位于 src/lang/<语言码>.json（产物布局为 <dist>/lang/<语言码>.json），
扁平 JSON：{"键": "文案"}，占位符使用 str.format 的具名形式（{name}）。

查表顺序：当前语言 -> 英文 -> 键名本身。
最后一级返回键名而非空串，是为了让漏翻译在输出里直接可见。

本模块不依赖任何其他 mio_cli 模块，属最底层。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Tuple

# 与 config.config_path() 同一套定位规则：
# 源码树 = <Cli>/src/lang，产物布局 = <dist>/lang
LANG_DIR: Path = Path(__file__).resolve().parents[1] / "lang"

FALLBACK_CODE = "en"

_code: str | None = None
_catalog: Dict[str, str] = {}
_fallback: Dict[str, str] = {}


def _load(code: str) -> Dict[str, str]:
    """读取单个语言文件；缺失或损坏时返回空字典（不抛异常）。"""
    path = LANG_DIR / f"{code}.json"
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def available_languages() -> Tuple[str, ...]:
    """返回 src/lang/ 下真实存在的语言码，按字母序。"""
    try:
        return tuple(sorted(p.stem for p in LANG_DIR.glob("*.json") if p.is_file()))
    except OSError:
        return ()


def set_language(code: str) -> None:
    """切换到指定语言；同时确保英文兜底目录已加载。"""
    global _code, _catalog, _fallback
    _code = code
    _catalog = _load(code)
    if code == FALLBACK_CODE:
        _fallback = _catalog
    elif not _fallback:
        _fallback = _load(FALLBACK_CODE)


def current_language() -> str:
    """返回当前语言码；未初始化时按系统环境惰性初始化。"""
    if _code is None:
        from . import language  # noqa: PLC0415 - 保持模块级零依赖

        set_language(language.resolve(None))
    return _code or FALLBACK_CODE


def t(key: str, **kwargs: Any) -> str:
    """取文案并填充占位符。

    当前语言缺该键时回落英文；英文也缺则原样返回键名。
    """
    if _code is None:
        current_language()
    text = _catalog.get(key)
    if text is None:
        text = _fallback.get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            # 占位符与实参不匹配时保留原文，避免因文案问题让主流程崩掉
            return text
    return text

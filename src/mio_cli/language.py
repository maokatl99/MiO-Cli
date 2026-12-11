"""语言检测与路由表。

只做一件事：把「运行环境」（命令行参数、环境变量、系统 locale）翻译成一个
受支持的语言码。不读语言文件、不做格式化——那是 i18n 的职责。

新增语言的完整步骤：
1. 在 src/lang/ 下放 <语言码>.json，键集合与基准文件 zh-CN.json 一致（en.json 是 zh-CN.json 的翻译，不是基准）
2. 在下方 ROUTES 里加对应条目，并写清楚它为什么落到这个语言
3. 在 SUPPORTED 里追加语言码
"""
from __future__ import annotations

import os

# 当前真实提供的语言码（与 src/lang/ 下的文件名一一对应）
SUPPORTED = ("en", "zh-CN")

# 所有检测手段都失败时的兜底语言
DEFAULT = "en"

# 路由表：归一化后的 locale 标签 -> 受支持的语言码
#
# 归一化规则（见 normalize()）：
#   小写 → 下划线转连字符 → 去掉 ".UTF-8" 之类编码后缀 → 去掉 "@euro" 之类修饰符
# 因此这里只写小写、连字符形式。
#
# 只列当前真实提供的两种语言。新增语言时在此加条目，并在 src/lang/ 放同名 .json。
ROUTES = {
    # ---- 英文 ----
    # 主标签与常见地区变体都直接对应 en.json（zh-CN.json 的英文翻译）
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "en-au": "en",
    "en-ca": "en",
    # ---- 中文 ----
    # 简体：中国大陆、新加坡、以及显式声明 Hans 脚本的标签
    "zh": "zh-CN",
    "zh-cn": "zh-CN",
    "zh-sg": "zh-CN",
    "zh-hans": "zh-CN",
    # 繁体：当前没有 zh-TW.json。这里刻意落到 zh-CN 而不是回落英文，
    # 因为「同语种优先」对使用者比「简繁严格区分」更重要；
    # 将来补上 zh-TW.json 时，把这四行改指向 "zh-TW" 即可。
    "zh-tw": "zh-CN",
    "zh-hk": "zh-CN",
    "zh-mo": "zh-CN",
    "zh-hant": "zh-CN",
}


def normalize(tag: str) -> str:
    """把任意 locale 标签归一化为路由表使用的键。

    "zh_CN.UTF-8" -> "zh-cn"，"en_US@euro" -> "en-us"，"EN" -> "en"。
    """
    text = tag.strip().lower()
    # 去掉 @modifier（如 en_US@euro）
    text = text.split("@", 1)[0]
    # 去掉编码后缀（如 zh_CN.UTF-8 / zh_CN.utf8）
    text = text.split(".", 1)[0]
    return text.replace("_", "-")


def route(tag: str) -> str | None:
    """查路由表；命中返回语言码，未命中返回 None。

    先按完整标签查一次（zh-hant-tw），再退到主语言段查一次（zh-hant-tw -> zh）。
    """
    if not tag:
        return None
    key = normalize(tag)
    if key in ROUTES:
        return ROUTES[key]
    primary = key.split("-", 1)[0]
    return ROUTES.get(primary)


def _from_env() -> str | None:
    """按优先级读环境变量。

    LANGUAGE 可能是冒号分隔的列表（GNU gettext 约定，如 "zh_CN:en"），取第一个。
    """
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(name)
        if not value:
            continue
        first = value.split(":", 1)[0]
        code = route(first)
        if code:
            return code
    return None


def _from_windows_ui() -> str | None:
    """读 Windows 用户默认 UI 语言（LANGID），经 locale 模块反查标签。"""
    if os.name != "nt":
        return None
    try:
        import ctypes  # noqa: PLC0415 - 仅 Windows 需要
        import locale as _locale  # noqa: PLC0415

        langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        tag = _locale.windows_locale.get(langid)
    except (AttributeError, OSError, ImportError):
        return None
    return route(tag) if tag else None


def _from_locale() -> str | None:
    """读 Python 自身的 locale 设置。"""
    import locale as _locale  # noqa: PLC0415

    try:
        tag = _locale.getlocale()[0]
    except (ValueError, TypeError):
        return None
    return route(tag) if tag else None


def detect_system_language() -> str:
    """检测系统语言，返回受支持的语言码；全部失败返回 DEFAULT。

    检测顺序：
    1. 环境变量 LANGUAGE / LC_ALL / LC_MESSAGES / LANG
    2. Windows 用户默认 UI 语言
    3. Python locale 设置
    4. DEFAULT
    """
    for probe in (_from_env, _from_windows_ui, _from_locale):
        code = probe()
        if code:
            return code
    return DEFAULT


def resolve(explicit: str | None) -> str:
    """确定本次运行使用的语言码。

    explicit 来自 -lang/--lang：
    - 命中路由表（大小写不敏感）时返回规范语言码
    - 为 None 或无法识别时退回系统检测
    """
    if explicit:
        code = route(explicit)
        if code:
            return code
    return detect_system_language()

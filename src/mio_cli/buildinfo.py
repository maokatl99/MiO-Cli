"""构建元数据：版本号、构建模式、调试开关、引擎路径解析。

版本号唯一来源是仓库内的 build-config.json；构建产物中会额外生成
mio_cli/_version.py（构建期派生物），供发行包在脱离 build-config.json 后仍能取到版本。

解析优先级：
- 版本/模式/构建时间/引擎标识：_version.py（产物） > build-config.json（源码树） > 兜底
- 引擎路径：环境变量（engine.sourceEnvVar） > build-config.json engine.sourcePath > 同级 MIO-KITCHEN-SOURCE

引擎自身不带版本号，其标识取上游 tag（`NIGHTLY_BUILD_<n>` / `CI_BUILD_<n>` / `HUM_BUILD_<n>`），
无 tag 时回退短 commit；同时保留 `engineCommit` 便于精确定位。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

CLI_ROOT: Path = Path(__file__).resolve().parents[2]   # Cli/（src/mio_cli/buildinfo.py 上溯两级）
CONFIG_PATH: Path = CLI_ROOT / "scripts" / "build-config.json"


def _detect_cli_root() -> Path:
    """识别 CLI 根目录。

    - 源码树布局：<Cli>/src/mio_cli/buildinfo.py -> <Cli>，配置在 <Cli>/scripts/build-config.json
    - 产物布局：<dist>/mio_cli/buildinfo.py -> <dist>，配置内嵌在 <dist>/（若有）
    """
    pkg_dir = Path(__file__).resolve().parent          # .../mio_cli
    root = pkg_dir.parent                             # <Cli>/src 或 <dist>
    if root.name == "src":
        return root.parent                            # 源码树：<Cli>
    return root                                       # 产物：<dist>


CLI_ROOT = _detect_cli_root()
CONFIG_PATH = CLI_ROOT / "scripts" / "build-config.json"
if not CONFIG_PATH.is_file():
    # 产物布局可能不带 scripts/，回退到根目录
    CONFIG_PATH = CLI_ROOT / "build-config.json"

FALLBACK_VERSION = "0.0.0+unknown"
FALLBACK_MODE = "dev"


def _load_generated() -> Dict[str, Any]:
    """读取构建产物内的 _version.py。"""
    try:
        from . import _version  # noqa: PLC0415
    except ImportError:
        return {}
    keys = ("version", "mode", "debug", "buildTime", "engineCommit", "engineTag")
    data: Dict[str, Any] = {}
    for key in keys:
        value = getattr(_version, key.upper(), None)
        if value is not None:
            data[key] = value
    return data


def _load_config() -> Dict[str, Any]:
    """读取仓库内的 build-config.json。"""
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


_CONFIG: Dict[str, Any] = _load_config()
_GENERATED: Dict[str, Any] = _load_generated()


def _config_get(section: str, key: str, default: Any = None) -> Any:
    block = _CONFIG.get(section)
    if isinstance(block, dict):
        return block.get(key, default)
    return default


# ---- 构建元数据 ----
VERSION: str = str(
    _GENERATED.get("version")
    or _config_get("product", "version")
    or FALLBACK_VERSION
)
BUILD_MODE: str = str(
    _GENERATED.get("mode")
    or _config_get("build", "defaultMode")
    or FALLBACK_MODE
)
DEBUG: bool = bool(_GENERATED.get("debug", BUILD_MODE == "dev"))
BUILD_TIME: str = str(_GENERATED.get("buildTime") or "")
ENGINE_COMMIT: str = str(_GENERATED.get("engineCommit") or "")
ENGINE_TAG: str = str(_GENERATED.get("engineTag") or "")

PRODUCT_NAME: str = str(_config_get("product", "name") or "mio-cli")


def resolve_engine_path() -> Path:
    """解析引擎根目录（含 src/ 与 bin/）。

    优先级：
    1. 产物布局：CLI_ROOT 自带 src/core/utils.py 时，引擎即 CLI_ROOT
    2. 环境变量（engine.sourceEnvVar）
    3. build-config.json engine.sourcePath
    4. 同级 MIO-KITCHEN-SOURCE
    """
    if (CLI_ROOT / "src" / "core" / "utils.py").is_file():
        return CLI_ROOT

    env_var = str(_config_get("engine", "sourceEnvVar") or "MIO_SOURCE_PATH")
    override = os.environ.get(env_var)
    if override:
        return Path(override).expanduser().resolve()

    configured = _config_get("engine", "sourcePath")
    if configured:
        path = Path(str(configured)).expanduser()
        if not path.is_absolute():
            path = CLI_ROOT / path
        return path.resolve()

    return (CLI_ROOT.parent / "MIO-KITCHEN-SOURCE").resolve()


def bin_subdir() -> str:
    return str(_config_get("engine", "binSubdir") or "bin/Windows/AMD64")


def describe() -> str:
    """探针横幅：版本 / 模式 / 引擎路径 / 引擎版本标识。"""
    parts = [f"{PRODUCT_NAME} {VERSION} ({BUILD_MODE})"]
    parts.append(f"engine={resolve_engine_path()}")
    if ENGINE_TAG:
        parts.append(f"engineTag={ENGINE_TAG}")
    if ENGINE_COMMIT:
        parts.append(f"commit={ENGINE_COMMIT}")
    if BUILD_TIME:
        parts.append(f"built={BUILD_TIME}")
    return " | ".join(parts)

"""配置读写：Cli/mio-cli.json。

字段名与 MIO-KITCHEN 的 cfg 保持语义一致（cpioImpl/selinuxPatch/projectStructure），
但不依赖 qfluentwidgets。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

DEFAULT_CONFIG: Dict[str, Any] = {
    "cacheDir": None,
    "cacheQuotaGB": 20,
    "cacheTTLDays": 7,
    "minFreeGB": 2,
    "cpioImpl": "Python",
    "selinuxPatch": False,
    "projectStructure": "Single",
    "jobs": 0,
}


def config_path() -> Path:
    """配置文件与包同级：源码树 <Cli>/src/mio-cli.json，产物布局 <dist>/mio-cli.json。"""
    return Path(__file__).resolve().parents[1] / "mio-cli.json"


class CliConfig:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else config_path()
        self.data: Dict[str, Any] = dict(DEFAULT_CONFIG)
        self.load()

    def load(self) -> None:
        if not self.path.is_file():
            return
        try:
            with open(self.path, "r", encoding="utf-8") as fp:
                loaded = json.load(fp)
        except (OSError, ValueError):
            return
        if isinstance(loaded, dict):
            for key, value in loaded.items():
                if key in DEFAULT_CONFIG:
                    self.data[key] = value

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "w", encoding="utf-8", newline="\n") as fp:
                json.dump(self.data, fp, indent=4, ensure_ascii=False)
        except OSError:
            pass

    # ---- 便捷访问 ----
    @property
    def cache_dir(self) -> str | None:
        env = os.environ.get("MIO_CACHE_DIR")
        if env:
            return env
        value = self.data.get("cacheDir")
        return str(value) if value else None

    @property
    def cache_quota_bytes(self) -> int:
        return int(float(self.data.get("cacheQuotaGB") or 0) * 1024 ** 3)

    @property
    def cache_ttl_days(self) -> int:
        return int(self.data.get("cacheTTLDays") or 0)

    @property
    def min_free_bytes(self) -> int:
        return int(float(self.data.get("minFreeGB") or 0) * 1024 ** 3)

    @property
    def cpio_impl(self) -> str:
        return str(self.data.get("cpioImpl") or "Python")

    @property
    def selinux_patch(self) -> bool:
        return bool(self.data.get("selinuxPatch"))

    @property
    def project_structure(self) -> str:
        return str(self.data.get("projectStructure") or "Single")

    @property
    def jobs(self) -> int:
        value = int(self.data.get("jobs") or 0)
        return value if value > 0 else (os.cpu_count() or 2)


CONFIG = CliConfig()

"""项目元数据：parts_info 读写、分区类型表。

parts_info 位于 <project>/config/parts_info，格式为 {分区名: 类型}，
类型值来自 utils.gettype()（boot/vendor_boot/dtbo/ext/erofs/f2fs/...）。

super 元数据有两种存法，读取时都要认：
- mio-cli 自身：独立文件 config/super_info
- 原版 GUI：parts_info 内的 "super_info" 键
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List

PARTS_INFO = Path("config") / "parts_info"

# 需要目录形态（解包后是目录）的类型
DIR_TYPES = {"ext", "erofs", "f2fs", "romfs"}
# 需要单文件形态的类型
FILE_TYPES = {"boot", "vendor_boot", "dtbo", "logo", "splash", "guoke_logo", "vbmeta"}

# extract.erofs 导出的 <name>_fs_options 中的关键字段（宽松匹配，格式不稳定）
_FS_OPT_PATTERNS = {
    "uuid": re.compile(r"-U\s*([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"),
    "utc": re.compile(r"(?:^|\s)-T\s*(\d{1,12})(?:\s|$)"),
    "mount_point": re.compile(r"--mount-point=(\S+)"),
    "compress": re.compile(r"-z([a-z0-9]+)"),
}


def strip_slot(name: str) -> str:
    """去掉 A/B 槽后缀：system_a -> system，odm_b -> odm。"""
    return name[:-2] if name.endswith(("_a", "_b")) else name


class Project:
    def __init__(self, root: Path, structure: str = "Single") -> None:
        self.root = Path(root)
        self.structure = structure

    @property
    def work_path(self) -> Path:
        return self.root / "Source" if self.structure == "Split" else self.root

    @property
    def output_path(self) -> Path:
        return self.root / "Output" if self.structure == "Split" else self.root

    @property
    def parts_info_path(self) -> Path:
        return self.work_path / PARTS_INFO

    def exists(self) -> bool:
        return self.parts_info_path.is_file()

    def read_parts(self) -> Dict[str, str]:
        try:
            with open(self.parts_info_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        # 过滤元数据键：下划线前缀、super_info（原版 GUI 内嵌的元数据）、dat_ver（原版版本标记）
        return {
            str(k): str(v) for k, v in data.items()
            if not str(k).startswith("_") and k not in ("super_info", "dat_ver")
            and isinstance(v, str)
        }

    def write_parts(self, parts: Dict[str, str]) -> None:
        path = self.parts_info_path
        path.parent.mkdir(parents=True, exist_ok=True)
        existing: Dict[str, object] = {}
        if path.is_file():
            try:
                with open(path, "r", encoding="utf-8") as fp:
                    loaded = json.load(fp)
                if isinstance(loaded, dict):
                    existing = loaded
            except (OSError, ValueError):
                existing = {}
        existing.update(parts)
        with open(path, "w", encoding="utf-8", newline="\n") as fp:
            json.dump(existing, fp, indent=4, ensure_ascii=False)

    def config_dir(self) -> Path:
        return self.work_path / "config"

    def read_fs_options(self, name: str) -> Dict[str, str]:
        """读取解包时 extract.erofs 导出的 <name>_fs_options。

        该文件记录原分区的 UUID、构建时间戳、挂载点与压缩算法，
        是回打 erofs 时还原原包特征的唯一权威来源。

        文件缺失或字段缺失时返回空/部分结果，调用方自行兜底。
        """
        path = self.config_dir() / f"{name}_fs_options"
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return {}
        result: Dict[str, str] = {}
        for key, pattern in _FS_OPT_PATTERNS.items():
            match = pattern.search(text)
            if match:
                result[key] = match.group(1)
        return result

    def read_super_info(self) -> Dict[str, Any]:
        """读取 super 元数据，兼容两种存放位置。

        1. config/super_info（mio-cli 自身格式）
        2. parts_info 的 "super_info" 键（原版 GUI 格式）
        """
        path = self.config_dir() / "super_info"
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
            if isinstance(data, dict) and data:
                return data
        try:
            with open(self.parts_info_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        embedded = data.get("super_info")
        return embedded if isinstance(embedded, dict) else {}

    def write_super_info(self, info: Dict[str, Any],
                         source: Dict[str, Any] | None = None) -> None:
        """同时写入两处，保证与原版 GUI 双向可读。

        source 记录来源镜像（name/size/mtime），写入 info 的 `_source` 键，
        供 pack 时与现场源镜像比对，避免沿用陈旧元数据。
        `_` 前缀键会被 read_parts() 过滤，不影响分区表读取。
        """
        payload = dict(info)
        if source:
            payload["_source"] = source
        cfg = self.config_dir()
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "super_info").write_text(
            json.dumps(payload, indent=4, ensure_ascii=False), encoding="utf-8"
        )
        self.write_parts({"super_info": payload})

    def partition_dir(self, name: str) -> Path:
        return self.work_path / name

    def resolve_source_image(self, name: str, source_dir: Path | None) -> Path | None:
        """查找打包所需的原始镜像（优先 source_dir，其次项目根）。"""
        candidates: List[Path] = []
        if source_dir:
            candidates.append(Path(source_dir) / f"{name}.img")
        candidates.append(self.work_path / f"{name}.img")
        candidates.append(self.root / f"{name}.img")
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return None

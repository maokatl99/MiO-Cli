"""三区模型：INPUT（只读）/ CACHE（可写）/ OUTPUT（产物）。

负责默认路径解析、越界审查、磁盘空间预检。
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from .i18n import t


@dataclass
class Regions:
    input_path: Path
    output_dir: Path
    cache_root: Path
    problems: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def is_inside(self, child: Path, parent: Path) -> bool:
        try:
            child.resolve().relative_to(parent.resolve())
            return True
        except (ValueError, OSError):
            return False


def _needs_space(input_size: int, kind: str) -> tuple[int, int]:
    """返回 (缓存需求, 输出需求) 估算字节数。"""
    if kind == "pack":
        return int(input_size * 2.5), int(input_size * 1.2)
    if kind == "super":
        return int(input_size * 3.0), int(input_size * 2.5)
    if kind == "zstd":
        return int(input_size * 1.2), int(input_size * 3.0)
    return int(input_size * 1.2), int(input_size * 2.0)


def check_space(regions: Regions, input_size: int, kind: str, min_free: int) -> List[str]:
    return check_space_dirs(regions.cache_root, regions.output_dir, input_size, kind, min_free)


def _existing_ancestor(path: Path) -> Path:
    """返回 path 自身或最近的已存在祖先（用于在目录尚未创建时探测磁盘空间）。"""
    current = path
    while not current.exists():
        parent = current.parent
        if parent == current:
            return current
        current = parent
    return current


def check_space_dirs(cache_root: Path, output_dir: Path, input_size: int, kind: str,
                     min_free: int) -> List[str]:
    problems: List[str] = []
    cache_need, output_need = _needs_space(input_size, kind)
    for label_key, path, need in (
        ("paths.space.cache", cache_root, cache_need),
        ("paths.space.output", output_dir, output_need),
    ):
        label = t(label_key)
        try:
            usage = shutil.disk_usage(str(_existing_ancestor(path)))
        except OSError as exc:
            problems.append(t("paths.space.unreadable", label=label, error=exc))
            continue
        if usage.free - need < min_free:
            problems.append(t(
                "paths.space.insufficient",
                label=label,
                need=need // (1024 ** 2),
                keep=min_free // (1024 ** 2),
                free=usage.free // (1024 ** 2),
            ))
    return problems


def inspect_unpack(input_path: Path, output_dir: Path, cache_root: Path,
                   merge: bool) -> Regions:
    regions = Regions(input_path=input_path, output_dir=output_dir, cache_root=cache_root)

    if not input_path.exists():
        regions.problems.append(t("paths.unpack.input_missing", path=input_path))
        return regions
    if not input_path.is_file():
        regions.problems.append(t("paths.unpack.input_not_file", path=input_path))
        return regions
    try:
        if input_path.stat().st_size == 0:
            regions.problems.append(t("paths.unpack.input_empty", path=input_path))
            return regions
    except OSError as exc:
        regions.problems.append(t("paths.unpack.input_stat_failed", error=exc))
        return regions

    # 输出目录
    if output_dir.exists():
        if not output_dir.is_dir():
            regions.problems.append(t("paths.output_exists_not_dir", path=output_dir))
        elif any(output_dir.iterdir()) and not merge:
            regions.problems.append(t("paths.output_not_empty", path=output_dir))

    # 越界检查
    if regions.is_inside(input_path, output_dir):
        regions.problems.append(t("paths.input_inside_output"))
    if cache_root.exists() and not cache_root.is_dir():
        regions.problems.append(t("paths.cache_exists_not_dir", path=cache_root))
        return regions
    if cache_root.resolve() == output_dir.resolve():
        regions.problems.append(t("paths.cache_equals_output"))
    if cache_root.resolve() == input_path.resolve():
        regions.problems.append(t("paths.cache_equals_input"))
    if regions.is_inside(output_dir, cache_root):
        regions.problems.append(t("paths.output_inside_cache"))
    # 缓存在释放目录内：仅允许默认的 .tmp（项目/镜像同级的隐藏缓存）
    if regions.is_inside(cache_root, output_dir) and cache_root.name != ".tmp":
        regions.problems.append(t("paths.cache_inside_output"))

    return regions


def inspect_pack(project_dir: Path, output_dir: Path, cache_root: Path) -> Regions:
    regions = Regions(input_path=project_dir, output_dir=output_dir, cache_root=cache_root)
    parts_info = project_dir / "config" / "parts_info"
    if not project_dir.is_dir():
        regions.problems.append(t("paths.pack.project_missing", path=project_dir))
    elif not parts_info.is_file():
        regions.problems.append(t("paths.pack.parts_info_missing", path=parts_info))
    if regions.is_inside(cache_root, output_dir) and cache_root.name != ".tmp":
        regions.problems.append(t("paths.cache_inside_output"))
    if regions.is_inside(output_dir, cache_root):
        regions.problems.append(t("paths.output_inside_cache"))
    return regions


def estimate_dir_size(path: Path) -> int:
    total = 0
    for child in path.rglob("*"):
        try:
            if child.is_file():
                total += child.stat().st_size
        except OSError:
            pass
    return total

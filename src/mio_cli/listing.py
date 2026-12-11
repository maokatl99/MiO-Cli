"""分区表列举（无 Qt 移植）。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import env
from .config import CONFIG
from .i18n import t
from .project import Project
from .report import Report

FORMAT_ORDER = ("new.dat.br", "new.dat.xz", "new.dat", "img", "zst", "payload", "super", "update.app")

# 引擎 lpunpack 在 finally 里无条件打印的诊断行，对 CLI 用户无意义
_LPUNPACK_NOISE = ("[Lpunpack] Cannot get info of this super image",)


def _utils():
    from src.core import utils  # noqa: PLC0415

    return utils


def _folder_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _load(project: Project, mode: str, form: str) -> List[Dict[str, Any]]:
    utils = _utils()
    work = project.work_path
    rows: List[Dict[str, Any]] = []

    if mode == "repack":
        parts = project.read_parts()
        if not work.is_dir():
            return rows
        for entry in sorted(work.iterdir()):
            if entry.name in parts and entry.is_dir():
                rows.append({
                    "name": entry.name,
                    "size": utils.hum_convert(_folder_size(entry)),
                    "fs": parts.get(entry.name, "Unknown"),
                    "image": "Source",
                    "attributes": "rw",
                })
        return rows

    if not work.is_dir():
        return rows

    if form == "payload":
        payload = work / "payload.bin"
        if payload.is_file():
            with open(payload, "rb") as fp:
                for partition in utils.payload_reader(fp).partitions:
                    rows.append({
                        "name": partition.partition_name,
                        "size": utils.hum_convert(partition.new_partition_info.size),
                        "fs": "Compressed",
                        "image": "Unknown",
                        "attributes": "Unknown",
                    })
        return rows

    if form == "super":
        from src.core import lpunpack  # noqa: PLC0415

        super_img = work / "super.img"
        if super_img.is_file():
            from . import fsops  # noqa: PLC0415

            tmp_dir = work / ".mio-list-tmp"
            try:
                target = super_img
                if utils.gettype(str(super_img)) == "sparse":
                    target = fsops.to_raw(super_img, tmp_dir)
                with env.suppress_lines(*_LPUNPACK_NOISE):
                    parts = env.safe_engine_call(lpunpack.get_parts, str(target))
                for partition, size in parts:
                    rows.append({
                        "name": partition.name, "size": utils.hum_convert(size),
                        "fs": "Inner", "image": "Unknown", "attributes": "Unknown",
                    })
            finally:
                if tmp_dir.is_dir():
                    import shutil  # noqa: PLC0415

                    shutil.rmtree(tmp_dir, ignore_errors=True)
        return rows

    if form == "update.app":
        from src.core import splituapp  # noqa: PLC0415

        app = work / "UPDATE.APP"
        if app.is_file():
            for name in env.safe_engine_call(splituapp.get_parts, str(app)):
                rows.append({
                    "name": name, "size": "Unknown", "fs": "Inner",
                    "image": "Unknown", "attributes": "Unknown",
                })
        return rows

    for entry in sorted(work.iterdir()):
        if not entry.is_file() or not entry.name.endswith(form):
            continue
        if entry.stat().st_size == 0:
            continue
        file_type = utils.gettype(str(entry)) if entry.name.endswith(".img") else form
        rows.append({
            "name": entry.name[: -len(f".{form}")],
            "size": utils.hum_convert(entry.stat().st_size),
            "fs": file_type,
            "image": "Image",
            "attributes": "rw" if file_type == "ext" else "ro",
        })
    return rows


def _detect_format(project: Project, requested: Optional[str]) -> str:
    work = project.work_path
    available = set()
    if work.is_dir():
        for entry in work.iterdir():
            if entry.name in ("payload.bin", "super.img", "UPDATE.APP"):
                available.add({"payload.bin": "payload", "super.img": "super",
                               "UPDATE.APP": "update.app"}[entry.name])
            for form in FORMAT_ORDER[:5]:
                if entry.name.endswith(form):
                    available.add(form)
    if requested and requested in available:
        return requested
    for form in FORMAT_ORDER:
        if form in available:
            return form
    return requested or "img"


def run_list(project_dir: Path, report: Report, mode: str = "unpack",
             form: Optional[str] = None) -> int:
    env.bootstrap()
    project_dir = Path(project_dir)
    project = Project(project_dir, CONFIG.project_structure)
    if not project_dir.is_dir():
        return report.fail_usage(t("listing.list.project_missing", path=project_dir))

    if mode == "unpack":
        form = _detect_format(project, form)
    else:
        form = ""
    rows = _load(project, mode, form)

    if not report.json_mode:
        print(f"{t('listing.table.name'):<24}{t('listing.table.size'):>12}  "
              f"{t('listing.table.fs'):<12}{t('listing.table.image'):<10}"
              f"{t('listing.table.attributes')}")
        for row in rows:
            print(f"{row['name']:<24}{row['size']:>12}  {row['fs']:<12}{row['image']:<10}{row['attributes']}")

    report.set("mode", mode)
    report.set("format", form)
    report.set("items", rows)
    if not rows:
        report.warn(t("listing.empty"))
    return report.emit()


def _collect_details(target: Path, report: Report) -> tuple[str, int, Dict[str, Any]]:
    """解析单文件类型与详情（sparse 会先转 raw）。不打印、不 emit。"""
    utils = _utils()
    kind = utils.gettype(str(target))
    size = target.stat().st_size
    details: Dict[str, Any] = {}

    # sparse 无法直接识别真实类型（super/ext/...），先转 raw 再判断
    tmp_dir = target.parent / ".mio-info-tmp"
    probe = target
    if kind == "sparse":
        from . import fsops  # noqa: PLC0415

        try:
            probe = fsops.to_raw(target, tmp_dir)
            kind = utils.gettype(str(probe))
        except (RuntimeError, env.EngineExit):
            probe = target

    try:
        if kind == "ext":
            from src.core import ext4  # noqa: PLC0415

            with open(probe, "rb") as fp:
                volume = env.safe_engine_call(ext4.Volume, fp)
                details["ext4"] = {str(k): str(v) for k, v in volume.get_info_list}
        elif kind == "payload":
            with open(probe, "rb") as fp:
                manifest = env.safe_engine_call(utils.payload_reader, fp)
                details["partitions"] = [
                    {"name": p.partition_name, "size": p.new_partition_info.size}
                    for p in manifest.partitions
                ]
        elif kind == "super":
            from src.core import lpunpack  # noqa: PLC0415

            with env.suppress_lines(*_LPUNPACK_NOISE):
                parts = env.safe_engine_call(lpunpack.get_parts, str(probe))
            details["partitions"] = [
                {"name": part.name, "size": sz}
                for part, sz in parts
            ]
        elif kind == "dtbo":
            from src.core import mkdtboimg  # noqa: PLC0415

            with open(probe, "rb") as fp:
                dtbo = env.safe_engine_call(mkdtboimg.Dtbo, fp)
                entries = env.safe_engine_call(lambda: list(dtbo.dt_entries))
                details["entries"] = len(entries)
    except (RuntimeError, env.EngineExit, OSError, ValueError) as exc:
        report.warn(t("listing.detail_failed", error=exc))
    finally:
        if tmp_dir.is_dir():
            import shutil  # noqa: PLC0415

            shutil.rmtree(tmp_dir, ignore_errors=True)

    return kind, size, details


def run_info(target: Path, report: Report) -> int:
    env.bootstrap()
    target = Path(target)
    if not target.is_file():
        return report.fail_usage(t("listing.info.not_found", path=target))

    kind, size, details = _collect_details(target, report)
    utils = _utils()

    if not report.json_mode:
        print(t("listing.info.path", path=target))
        print(t("listing.info.type", type=kind))
        print(t("listing.info.size", size=utils.hum_convert(size), bytes=size))
        for key, value in details.items():
            print(f"\n[{key}]")
            if isinstance(value, dict):
                for k, v in value.items():
                    print(f"  {k}: {v}")
            elif isinstance(value, list):
                for item in value:
                    print(f"  {item}")

    report.set("path", str(target))
    report.set("type", kind)
    report.set("size", size)
    report.set("details", details)
    return report.emit()


def run_list_image(target: Path, report: Report) -> int:
    """列举单个镜像内部的分区（super / payload）。"""
    env.bootstrap()
    target = Path(target)
    if not target.is_file():
        return report.fail_usage(t("listing.info.not_found", path=target))

    kind = _utils().gettype(str(target))
    if kind not in ("super", "payload"):
        return report.fail_usage(t("listing.list_image.unsupported", kind=kind, name=target.name))

    kind, _size, details = _collect_details(target, report)
    items = details.get("partitions", [])

    if not report.json_mode:
        print(f"{t('listing.table.name'):<24}{t('listing.table.size'):>12}")
        for item in items:
            print(f"{item['name']:<24}{item['size']:>12}")

    report.set("mode", "unpack")
    report.set("format", kind)
    report.set("path", str(target))
    report.set("items", items)
    if not items:
        report.warn(t("listing.empty"))
    return report.emit()


def run_check(report: Report) -> int:
    env.bootstrap()
    import platform  # noqa: PLC0415

    from src.core import utils  # noqa: PLC0415

    missing = env.ensure_binaries()
    platform_name = f"{platform.system()}/{platform.machine()}"
    bin_dir = str(utils.tool_bin)

    if not report.json_mode:
        print(t("listing.check.platform", platform=platform_name))
        print(t("listing.check.bin_dir", dir=bin_dir))
        if missing:
            print(t("listing.check.missing_header"))
            for name in missing:
                print(f"  - {name}")
        else:
            print(t("listing.check.all_ready"))

    report.set("platform", platform_name)
    report.set("binDir", bin_dir)
    report.set("missing", missing)
    if missing:
        report.error(t("listing.check.missing_count", count=len(missing)))
    return report.emit()

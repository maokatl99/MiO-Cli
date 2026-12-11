"""解包编排（无 Qt、无破坏性操作）。

流程：接收 → 审查 → 准备缓存 → 中间产物 → 释放 → 产物核对
所有输入只读；所有中间件在 CACHE；产物经 fsops.release 原子落盘到 OUTPUT。
"""
from __future__ import annotations

import gzip
import json
import os
import shutil
import sys
import tarfile
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import buildinfo

from . import env, fsops
from .cache import CacheEntry, CacheManager, resolve_cache_root
from .config import CONFIG
from .i18n import t
from .paths import check_space, inspect_unpack
from .project import Project
from .report import Report


def _utils():
    from src.core import utils  # noqa: PLC0415

    return utils


# 引擎 lpunpack 在 finally 里无条件打印的诊断行，对 CLI 用户无意义
_LPUNPACK_NOISE = ("[Lpunpack] Cannot get info of this super image",)


def _gettype(path: Path) -> str:
    return _utils().gettype(str(path))


# --------------------------------------------------------------------------
# 单镜像解包
# --------------------------------------------------------------------------

def _unpack_boot(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    work_dir = entry.work / name
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    with env.chdir_context(work_dir):
        code = env.safe_engine_call(_utils().call, ["magiskboot", "unpack", "-h", "-n", str(img)])
    if code != 0:
        raise RuntimeError(t("unpack.magiskboot_failed", code=code, img=img.name))
    # ramdisk 解压
    ramdisk_cpio = work_dir / "ramdisk.cpio"
    if ramdisk_cpio.is_file():
        comp = _gettype(ramdisk_cpio)
        (work_dir / "comp").write_text(comp, encoding="utf-8")
        if comp != "unknown":
            comp_copy = work_dir / "ramdisk.cpio.comp"
            shutil.copy2(ramdisk_cpio, comp_copy)
            code = env.safe_engine_call(
                _utils().call, ["magiskboot", "decompress", str(comp_copy), str(ramdisk_cpio)]
            )
            if code != 0:
                report.warn(t("unpack.ramdisk_decompress_failed", name=name))
        ramdisk_dir = work_dir / "ramdisk"
        ramdisk_dir.mkdir(exist_ok=True)
        if CONFIG.cpio_impl == "Python":
            from src.core.cpio import extract as cpio_extract  # noqa: PLC0415

            env.safe_engine_call(
                cpio_extract, str(ramdisk_cpio), str(ramdisk_dir), str(work_dir / "ramdisk.txt")
            )
        else:
            with env.chdir_context(work_dir):
                env.safe_engine_call(
                    _utils().call,
                    ["cpio", "-i", "-d", "-F", "ramdisk.cpio", "-D", "ramdisk"],
                )
    return [(work_dir, name)]


def _unpack_dtbo(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    from src.core import mkdtboimg  # noqa: PLC0415

    work_dir = entry.work / name
    if work_dir.exists():
        shutil.rmtree(work_dir)
    dtb_dir = work_dir / "dtbo"
    dts_dir = work_dir / "dts"
    dtb_dir.mkdir(parents=True, exist_ok=True)
    dts_dir.mkdir(parents=True, exist_ok=True)
    prefix = dtb_dir / "dtbo"
    env.safe_engine_call(mkdtboimg.dump_dtbo, str(img), str(prefix))
    count = 0
    for dtb in sorted(dtb_dir.glob("dtbo.*")):
        if not dtb.is_file():
            continue
        idx = dtb.name.rsplit(".", 1)[1]
        out = dts_dir / f"dts.{idx}.dts"
        code = env.safe_engine_call(
            _utils().call,
            ["dtc", "-@", "-I", "dtb", "-O", "dts", str(dtb), "-o", str(out)],
        )
        if code != 0:
            report.warn(t("unpack.dtc_failed", name=name, index=idx))
            continue
        count += 1
    if count == 0:
        raise RuntimeError(t("unpack.no_dts", name=name))
    # 只释放 dts（中间 dtb 留在 CACHE）；目标为 <output>/<name>/dts
    return [(dts_dir, f"{name}/dts")]


def _unpack_ext4(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    from src.core import imgextractor  # noqa: PLC0415

    out_dir = entry.work / name
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    env.safe_engine_call(
        imgextractor.Extractor().main, str(img), str(out_dir), str(entry.work)
    )
    relocated = fsops.relocate_if_outside(out_dir, entry.work)
    if relocated:
        report.warn(t("unpack.imgextractor_relocated", name=name, path=relocated))
    if not out_dir.is_dir() or not any(out_dir.iterdir()):
        raise RuntimeError(t("unpack.ext4_empty", name=name))
    return [(out_dir, name)]


def _unpack_erofs(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    out_dir = entry.work
    code = env.safe_engine_call(
        _utils().call, ["extract.erofs", "-i", str(img), "-o", str(out_dir), "-x"]
    )
    if code != 0:
        raise RuntimeError(t("unpack.erofs_extract_failed", name=name, code=code))
    from src.core.posix import repair_erofs_symlinks  # noqa: PLC0415

    target = out_dir / name
    if not target.is_dir():
        raise RuntimeError(t("unpack.erofs_dir_missing", name=name))
    try:
        repaired = env.safe_engine_call(repair_erofs_symlinks, str(target))
    except (OSError, ValueError) as exc:
        report.warn(t("unpack.erofs_symlink_failed", name=name, error=exc))
    else:
        if repaired:
            report.info(t("unpack.erofs_symlink_repaired", name=name, count=repaired))
    # fs_options 记录原分区的 UUID/时间戳/挂载点，回打时据此还原；缺失则只能走默认值
    if not (entry.work / "config" / f"{name}_fs_options").is_file():
        report.warn(t("unpack.fs_options_missing", name=name))
    return [(target, name)]


def _unpack_f2fs(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    code = env.safe_engine_call(
        _utils().call, ["imgkit", "unpack", "-i", str(img), "-o", str(entry.work)]
    )
    if code != 0:
        raise RuntimeError(t("unpack.imgkit_failed", name=name, code=code))
    target = entry.work / name
    if not target.is_dir():
        raise RuntimeError(t("unpack.f2fs_dir_missing", name=name))
    return [(target, name)]


def _unpack_romfs(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    from src.core.romfs_parse import RomfsParse  # noqa: PLC0415

    out_dir = entry.work / name
    out_dir.mkdir(parents=True, exist_ok=True)
    parser = env.safe_engine_call(RomfsParse, str(img))
    env.safe_engine_call(parser.extract, str(out_dir))
    return [(out_dir, name)]


def _unpack_logo(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    out_dir = entry.work / name
    out_dir.mkdir(parents=True, exist_ok=True)
    env.safe_engine_call(_utils().LogoDumper(str(img), str(out_dir)).unpack)
    return [(out_dir, name)]


def _unpack_splash(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    from src.core.splash_editor.src.logo_gen_decoder import process_splashimg  # noqa: PLC0415

    out_dir = entry.work / name
    out_dir.mkdir(parents=True, exist_ok=True)
    env.safe_engine_call(process_splashimg, str(img), str(out_dir / "splash.png"))
    return [(out_dir, name)]


def _unpack_guoke_logo(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    out_dir = entry.work / name
    out_dir.mkdir(parents=True, exist_ok=True)
    env.safe_engine_call(_utils().GuoKeLogo().unpack, str(img), str(out_dir))
    return [(out_dir, name)]


def _unpack_rk(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    out_dir = entry.work
    code = env.safe_engine_call(
        _utils().call, ["afptool", "unpack", str(img), str(out_dir)]
    )
    if code != 0:
        raise RuntimeError(t("unpack.afptool_failed", name=name, code=code))
    return [(out_dir, name)]


def _unpack_amlogic(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    from src.core.aml_image import main as aml_main  # noqa: PLC0415

    env.safe_engine_call(aml_main, str(img), str(entry.work))
    return [(entry.work, "")]


def _unpack_gpt(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    from src.core.pygpt.gpt_reader import GPTReader  # noqa: PLC0415

    out_dir = entry.work
    reader = env.safe_engine_call(GPTReader, str(img), sector_size=512)
    for partition in reader.partition_table.valid_entries():
        base = partition.name or str(partition.partition_id)
        out_file = out_dir / f"{base}.img"
        with open(out_file, "wb+") as fout:
            for block in reader.block_reader.blocks_in_range(
                partition.first_block, partition.length
            ):
                fout.write(block)
    return [(out_dir, "")]


def _unpack_super(name: str, img: Path, entry: CacheEntry, report: Report) -> List[Path]:
    from src.core import lpunpack  # noqa: PLC0415

    out_dir = entry.work
    # 先采集元数据（group/大小/布局/属性），供后续 pack 重建 super 使用
    # 引擎 get_info/unpack 会在 finally 里无条件打印诊断行，这里过滤掉
    with env.suppress_lines(*_LPUNPACK_NOISE):
        info = env.safe_engine_call(lpunpack.get_info, str(img))
        if info:
            # 记录来源镜像（name/size/mtime），pack 时据此校验元数据是否陈旧
            try:
                stat = img.stat()
                source = {
                    "name": img.name,
                    "size": stat.st_size,
                    "mtime": int(stat.st_mtime),
                }
            except OSError:
                source = None
            # 只写独立文件；parts_info 的内嵌键由 run_unpack 在释放阶段统一合并，
            # 避免这里提前生成 parts_info 覆盖掉分区类型表
            cfg = out_dir / "config"
            cfg.mkdir(parents=True, exist_ok=True)
            payload = dict(info)
            if source:
                payload["_source"] = source
            (cfg / "super_info").write_text(
                json.dumps(payload, indent=4, ensure_ascii=False), encoding="utf-8"
            )
        else:
            report.warn(t("unpack.super_meta_failed", name=name))
        env.safe_engine_call(lpunpack.unpack, str(img), str(out_dir))
    _normalize_slot_names(out_dir)
    return [(out_dir, "")]


def _normalize_slot_names(work: Path) -> None:
    """对齐原版 GUI 的 A/B 槽命名约定。

    原版在 super 解包后（projects.py#L2186-L2192）做两件事：
    - `mi_ext_a.img` 重命名为 `mi_ext.img`（去掉 _a 后缀）
    - 0 字节的 `mi_ext_b.img` 直接删除（空槽不保留占位）

    这样后续解 erofs 时 config 文件名（`<name>_fs_config` 等）也是去槽后缀的，
    与原版项目完全互通。
    """
    for item in list(work.iterdir()):
        if not item.is_file() or item.suffix != ".img":
            continue
        stem = item.stem
        if stem.endswith("_a"):
            base = work / f"{stem[:-2]}.img"
            # replace 覆盖同名基名文件：缓存目录会跨次累积，可能已存在旧的基名镜像
            try:
                item.replace(base)
            except OSError:
                pass
        elif stem.endswith("_b"):
            try:
                empty = item.stat().st_size == 0
            except OSError:
                empty = False
            if empty:
                item.unlink()


def _unpack_payload(entry: CacheEntry, img: Path, report: Report, jobs: int) -> List[Path]:
    from src.core.payload_extract import extract_partitions_from_payload  # noqa: PLC0415

    out_dir = entry.work
    with open(img, "rb") as fp:
        env.safe_engine_call(extract_partitions_from_payload, fp, [], str(out_dir), jobs)
    return [(out_dir, "")]


def _unpack_update_app(entry: CacheEntry, img: Path, report: Report) -> List[Path]:
    from src.core import splituapp  # noqa: PLC0415

    env.safe_engine_call(splituapp.extract, str(img), str(entry.work), [])
    return [(entry.work, "")]


# --------------------------------------------------------------------------
# 容器解包
# --------------------------------------------------------------------------

def _extract_container(kind: str, src: Path, entry: CacheEntry, report: Report) -> Path:
    """把容器解到 CACHE/extract/<kind>/，返回解包根目录。"""
    out_dir = entry.extract / kind
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if kind == "zip":
        fsops.extract_zip(src, out_dir)
    elif kind == "tar":
        with tarfile.open(src, "r:*") as tf:
            _safe_tar_extract(tf, out_dir)
    elif kind == "gzip":
        out_file = out_dir / src.name[:-3]
        with gzip.open(src, "rb") as fin, open(out_file, "wb") as fout:
            shutil.copyfileobj(fin, fout, 1024 * 1024)
    elif kind == "ozip":
        from src.core import ozipdecrypt  # noqa: PLC0415

        # D13：先复制到 CACHE 再调用，避免在用户目录创建 temp/out/tmp
        local = fsops.copy_in(src, entry.extract / "ozip_input")
        env.safe_engine_call(ozipdecrypt.main, str(local))
        decrypted = local.with_suffix(".zip")
        if not decrypted.is_file():
            raise RuntimeError(t("unpack.ozip_decrypt_failed"))
        fsops.extract_zip(decrypted, out_dir)
    elif kind == "kdz":
        from src.core.unkdz import KDZFileTools  # noqa: PLC0415
        from src.core.undz import DZFileTools  # noqa: PLC0415

        local = fsops.copy_in(src, entry.extract / "kdz_input")
        env.safe_engine_call(KDZFileTools, str(local), str(out_dir), extract_all=True)
        for dz in sorted(out_dir.glob("*.dz")):
            env.safe_engine_call(DZFileTools, str(dz), str(out_dir), extract_all=True)
    elif kind == "dz":
        from src.core.undz import DZFileTools  # noqa: PLC0415

        local = fsops.copy_in(src, entry.extract / "dz_input")
        env.safe_engine_call(DZFileTools, str(local), str(out_dir), extract_all=True)
    elif kind == "ofp":
        from src.core import ofp_mtk_decrypt, ofp_qc_decrypt  # noqa: PLC0415

        local = fsops.copy_in(src, entry.extract / "ofp_input")
        try:
            env.safe_engine_call(ofp_qc_decrypt.main, str(local), str(out_dir))
        except (RuntimeError, env.EngineExit):
            env.safe_engine_call(ofp_mtk_decrypt.main, str(local), str(out_dir))
    elif kind == "ops":
        from src.core import opscrypto  # noqa: PLC0415

        local = fsops.copy_in(src, entry.extract / "ops_input")
        with env.chdir_context(entry.work):
            env.safe_engine_call(
                opscrypto.main,
                {"decrypt": True, "<filename>": str(local), "outdir": str(out_dir)},
            )
    elif kind == "pac":
        from src.core.unpac import MODE, unpac  # noqa: PLC0415

        env.safe_engine_call(unpac, str(src), str(out_dir), MODE.EXTRACT)
    elif kind == "cpb":
        try:
            from cpb_file import extract as extract_cpb  # noqa: PLC0415
        except ModuleNotFoundError as exc:
            raise RuntimeError(t("unpack.cpb_unsupported")) from exc

        env.safe_engine_call(extract_cpb, str(src), str(out_dir))
    elif kind == "NTPI":
        from src.core.ntpiutils import extractor as ntpiextractor  # noqa: PLC0415
        from src.core.ntpiutils import parser as ntpiparser  # noqa: PLC0415

        env.safe_engine_call(ntpiparser.parse_ntpi_file, str(src), str(out_dir))
        env.safe_engine_call(ntpiextractor.stage2_extract_files, str(out_dir), str(out_dir))
    else:
        raise RuntimeError(t("unpack.container_unsupported", kind=kind))
    return out_dir


def _safe_tar_extract(tf: tarfile.TarFile, dest: Path) -> None:
    base = dest.resolve()
    for member in tf.getmembers():
        target = (dest / member.name).resolve()
        if not str(target).startswith(str(base)):
            raise RuntimeError(t("unpack.tar_out_of_bounds", name=member.name))
    tf.extractall(dest)


# --------------------------------------------------------------------------
# 分区级分发
# --------------------------------------------------------------------------

IMAGE_HANDLERS = {
    "boot": _unpack_boot,
    "vendor_boot": _unpack_boot,
    "dtbo": _unpack_dtbo,
    "ext": _unpack_ext4,
    "erofs": _unpack_erofs,
    "f2fs": _unpack_f2fs,
    "romfs": _unpack_romfs,
    "logo": _unpack_logo,
    "splash": _unpack_splash,
    "guoke_logo": _unpack_guoke_logo,
    "rkfw": _unpack_rk,
    "rkaf": _unpack_rk,
    "amlogic": _unpack_amlogic,
    "gpt": _unpack_gpt,
}

CONTAINER_TYPES = {"zip", "tar", "gzip", "ozip", "kdz", "dz", "ofp", "ops", "pac", "cpb", "NTPI"}

VERIFY_RULES = {
    "boot": lambda d: (d / "kernel").is_file() and (d / "kernel").stat().st_size > 0,
    "vendor_boot": lambda d: (d / "kernel").is_file() and (d / "kernel").stat().st_size > 0,
    "dtbo": lambda d: any((d / "dts").glob("*.dts")) if (d / "dts").is_dir() else False,
    "ext": lambda d: d.is_dir() and any(d.iterdir()),
    "erofs": lambda d: d.is_dir() and any(d.iterdir()),
    "f2fs": lambda d: d.is_dir() and any(d.iterdir()),
    "romfs": lambda d: d.is_dir() and any(d.iterdir()),
    "logo": lambda d: d.is_dir() and any(d.iterdir()),
    "splash": lambda d: d.is_dir() and any(d.iterdir()),
}


class UnpackJob:
    def __init__(self, entry: CacheEntry, output: Path, report: Report,
                 partitions: Optional[List[str]], jobs: int, patch_vbmeta: bool,
                 merge: bool, overwrite: bool) -> None:
        self.entry = entry
        self.output = output
        self.report = report
        self.partitions = partitions
        self.jobs = jobs
        self.patch_vbmeta = patch_vbmeta
        self.merge = merge
        self.overwrite = overwrite
        self.parts: Dict[str, str] = {}
        self.results: List[Dict[str, Any]] = []

    # ---- 结果记录 ----
    def _record(self, name: str, kind: str, status: str, artifacts: List[str],
                message: str = "") -> None:
        self.results.append({
            "name": name, "type": kind, "status": status,
            "artifacts": artifacts, "message": message,
        })

    # ---- 释放 ----
    def _release_dir(self, src_dir: Path, dst_dir: Path, name: str, kind: str) -> List[str]:
        try:
            produced = fsops.release_tree(src_dir, dst_dir, overwrite=self.overwrite)
        except fsops.ReleaseSkipped as exc:
            self.report.skip(t("unpack.skip_exists", name=name, path=exc))
            self._record(name, kind, "skipped", [])
            return []
        return [str(p) for p in produced]

    def _release_file(self, src: Path, dst: Path, name: str, kind: str) -> List[str]:
        try:
            produced = fsops.release(src, dst, overwrite=self.overwrite)
        except fsops.ReleaseSkipped as exc:
            self.report.skip(t("unpack.skip_exists", name=name, path=exc))
            self._record(name, kind, "skipped", [])
            return []
        return [str(produced)]

    # ---- 单镜像 ----
    def _handle_image(self, name: str, img: Path) -> None:
        kind = _gettype(img)
        if kind in ("fnf", "fne", "unknown"):
            self.report.warn(t("unpack.type_unknown", name=name))
            self._record(name, kind, "skipped", [])
            return

        # sparse 需先转 raw，才能识别其真实类型（super/ext/dtbo 等）
        if kind == "sparse":
            try:
                raw = fsops.to_raw(img, self.entry.tmp)
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(t("unpack.sparse_to_raw_failed", name=name, error=exc))
                self._record(name, "sparse", "failed", [])
                return
            real_kind = _gettype(raw)
            if real_kind in ("fnf", "fne", "unknown"):
                # 无法识别：直接释放 raw
                artifacts = self._release_file(raw, self.output / f"{name}.img", name, "img")
                self._record(name, "img", "ok" if artifacts else "skipped", artifacts)
                return
            # 沿用原分区名（raw 文件名为 <name>.raw.img，不能直接取 stem）
            self._handle_image(name, raw)
            return

        # vbmeta：默认不碰；--patch-vbmeta 时只改副本
        if kind == "vbmeta":
            if not self.patch_vbmeta:
                self.report.info(t("unpack.vbmeta_skipped", name=name))
                self._record(name, kind, "skipped", [])
                return
            work_copy = fsops.copy_work(img, self.entry.work / "vbmeta")
            env.safe_engine_call(_utils().Vbpatch(str(work_copy)).disavb)
            artifacts = self._release_file(work_copy, self.output / f"{name}.img", name, kind)
            self._record(name, kind, "ok" if artifacts else "skipped", artifacts)
            return

        # super / payload / update.app
        if kind == "super":
            try:
                env.safe_engine_call(_unpack_super, name, img, self.entry, self.report)
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(f"{name}: {exc}")
                self._record(name, kind, "failed", [])
                return
            self._collect_from_work(name, kind)
            return

        if kind == "payload":
            try:
                env.safe_engine_call(_unpack_payload, self.entry, img, self.report, self.jobs)
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(f"{name}: {exc}")
                self._record(name, kind, "failed", [])
                return
            self._collect_from_work(name, kind)
            return

        if kind == "update.app":
            try:
                env.safe_engine_call(_unpack_update_app, self.entry, img, self.report)
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(f"{name}: {exc}")
                self._record(name, kind, "failed", [])
                return
            self._collect_from_work(name, kind)
            return

        handler = IMAGE_HANDLERS.get(kind)
        if handler is None:
            self.report.warn(t("unpack.type_unsupported", name=name, kind=kind))
            self._record(name, kind, "skipped", [])
            return

        try:
            produced = env.safe_engine_call(handler, name, img, self.entry, self.report)
        except (RuntimeError, env.EngineExit) as exc:
            self.report.error(f"{name}: {exc}")
            self._record(name, kind, "failed", [])
            return

        artifacts: List[str] = []
        for src_dir, target_name in produced:
            if target_name == "":
                # 直接产出到 work 根（afptool/amlogic/gpt/super/payload 等）
                artifacts.extend(self._release_work_root())
            else:
                artifacts.extend(
                    self._release_dir(src_dir, self.output / target_name, name, kind)
                )
        self.parts[name] = kind
        self._record(name, kind, "ok" if artifacts else "skipped", artifacts)

    def _release_work_root(self) -> List[str]:
        artifacts: List[str] = []
        for item in sorted(self.entry.work.iterdir()):
            if item.name in self.parts or item.name == "config":
                continue
            if item.is_file() and item.suffix == ".img":
                artifacts.extend(self._release_file(item, self.output / item.name, item.stem, "img"))
            elif item.is_dir():
                artifacts.extend(self._release_dir(item, self.output / item.name, item.name, "dir"))
        return artifacts

    def _collect_from_work(self, name: str, kind: str) -> None:
        """super/payload/update.app 产出的多个 .img：释放并登记。"""
        artifacts: List[str] = []
        for item in sorted(self.entry.work.iterdir()):
            if not item.is_file() or item.suffix != ".img":
                continue
            part = item.stem
            # A 槽镜像已去掉 _a 后缀，用户可能按原分区名（如 mi_ext_a）过滤
            if self.partitions and part not in self.partitions \
                    and f"{part}_a" not in self.partitions:
                continue
            part_kind = _gettype(item)
            artifacts.extend(self._release_file(item, self.output / item.name, part, part_kind))
            self.parts[part] = part_kind
        self._record(name, kind, "ok" if artifacts else "skipped", artifacts)

    # ---- 主流程 ----
    def run(self, input_path: Path) -> None:
        kind = _gettype(input_path)
        self.report.info(t("unpack.input_type", kind=kind))

        if kind in CONTAINER_TYPES:
            try:
                root = env.safe_engine_call(
                    _extract_container, kind, input_path, self.entry, self.report
                )
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(t("unpack.container_failed", error=exc))
                return
            self.entry.stage_set("extracted")
            self.entry.step_set("extract_container", "done")
            self.entry.save()
            # 递归处理容器内镜像
            self._process_dir(root)
        elif kind == "gzip":
            try:
                root = env.safe_engine_call(
                    _extract_container, "gzip", input_path, self.entry, self.report
                )
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(t("unpack.gzip_failed", error=exc))
                return
            self._process_dir(root)
        else:
            self._process_single(input_path)

    def _process_dir(self, root: Path) -> None:
        for item in sorted(root.rglob("*")):
            if not item.is_file():
                continue
            if item.suffix.lower() not in {".img", ".bin", ".zst", ".br", ".xz", ".dat"}:
                continue
            self._process_single(item)

    def _process_single(self, path: Path) -> None:
        name = path.stem
        # 压缩源先解压到 CACHE/tmp
        kind = _gettype(path)
        if kind == "zstd" or path.suffix.lower() == ".zst":
            try:
                raw = fsops.decompress_zstd(path, self.entry.tmp)
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(t("unpack.zstd_failed", name=name, error=exc))
                self._record(name, "zstd", "failed", [])
                return
            self._handle_decompressed(raw)
            return
        if path.suffix.lower() == ".br":
            try:
                raw = fsops.decompress_brotli(path, self.entry.tmp)
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(t("unpack.brotli_failed", name=name, error=exc))
                self._record(name, "brotli", "failed", [])
                return
            self._handle_decompressed(raw)
            return
        if path.suffix.lower() == ".xz":
            try:
                raw = fsops.decompress_xz(path, self.entry.tmp)
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(t("unpack.xz_failed", name=name, error=exc))
                self._record(name, "xz", "failed", [])
                return
            self._handle_decompressed(raw)
            return

        # 普通镜像：复制到 CACHE/work 再处理（保证输入只读）
        try:
            work_copy = fsops.copy_work(path, self.entry.work / "src")
        except OSError as exc:
            self.report.error(t("unpack.copy_failed", name=name, error=exc))
            self._record(name, kind, "failed", [])
            return
        self._handle_image(name, work_copy)

    def _handle_decompressed(self, raw: Path) -> None:
        """压缩源解压后：可识别的镜像交给 handler，未知类型直接释放 raw 镜像。"""
        kind = _gettype(raw)
        if kind in ("fnf", "fne", "unknown"):
            artifacts = self._release_file(raw, self.output / raw.name, raw.stem, "img")
            self.parts[raw.stem] = "img"
            self._record(raw.stem, "img", "ok" if artifacts else "skipped", artifacts)
            return
        self._handle_image(raw.stem, raw)


def run_unpack(input_path: Path, output_dir: Path, cache_arg: Optional[str], report: Report,
               partitions: Optional[List[str]] = None, all_parts: bool = False,
               patch_vbmeta: bool = False, merge: bool = False, overwrite: bool = False,
               dry_run: bool = False, clean_cache: bool = False, resume: bool = True,
               min_free_gb: float = 2.0, verify_input: bool = False,
               jobs: Optional[int] = None) -> int:
    env.bootstrap()
    input_path = Path(input_path)
    output_dir = Path(output_dir)

    default_parent = input_path.parent if input_path.parent.exists() else Path.cwd()
    cache_root = resolve_cache_root(cache_arg, default_parent, create=not dry_run)

    kind = _gettype(input_path) if input_path.is_file() else "fnf"
    report.info(t("unpack.input", path=input_path))
    report.info(t("unpack.output", path=output_dir))
    report.info(t("unpack.cache", path=cache_root))

    # ---- 审查 ----
    regions = inspect_unpack(input_path, output_dir, cache_root, merge)
    if regions.problems:
        for problem in regions.problems:
            report.error(problem)
        return report.fail_usage(t("common.inspect_failed"))

    try:
        input_size = input_path.stat().st_size
    except OSError as exc:
        return report.fail_usage(t("unpack.input_size_failed", error=exc))

    space_problems = check_space(regions, input_size, kind, int(min_free_gb * 1024 ** 3))
    if space_problems:
        for problem in space_problems:
            report.error(problem)
        return report.fail_usage(t("common.no_space"))

    if kind in ("fnf", "fne", "unknown"):
        return report.fail_usage(t("unpack.input_unsupported", kind=kind))

    # ---- dry-run ----
    if dry_run:
        report.set("dry_run", True)
        report.set("input_type", kind)
        report.dry(t("unpack.dry_copy", name=input_path.name, cache=cache_root))
        report.dry(t("unpack.dry_release", kind=kind, output=output_dir))
        if partitions:
            report.dry(t("unpack.dry_partitions", partitions=", ".join(partitions)))
        report.set("cache", {"root": str(cache_root), "taskKey": None})
        return report.emit()

    # ---- 准备缓存 ----
    entry = CacheManager(cache_root).open(input_path, "unpack", output_dir)
    if not entry.lock.acquire():
        return report.fail_usage(t("common.cache_locked", path=entry.path))

    report.set("cache", {
        "root": str(cache_root),
        "taskKey": entry.key,
        "hits": [],
        "writtenBytes": 0,
    })

    input_hash_before = fsops.hash_file(input_path) if verify_input else None
    entry.stage_set("inspected")
    entry.save()

    try:
        entry.stage_set("staged")
        # 复制输入到 originals（保留原始）
        if not entry.step_done("copy_input"):
            fsops.copy_in(input_path, entry.originals)
            entry.step_set("copy_input", "done")
        else:
            report.result["cache"]["hits"].append("copy_input")
        entry.save()

        job = UnpackJob(
            entry=entry, output=output_dir, report=report,
            partitions=partitions, jobs=jobs or CONFIG.jobs,
            patch_vbmeta=patch_vbmeta, merge=merge, overwrite=overwrite,
        )
        job.run(input_path)

        # 元数据释放
        entry.stage_set("extracted")
        # 先释放 CACHE 的 config/（含 super_info 与 _unpack_super 提前写入的 parts_info），
        # 再写分区类型表，否则会被 CACHE 版 parts_info 覆盖掉分区条目
        if (entry.work / "config").is_dir():
            fsops.release_tree(entry.work / "config", output_dir / "config", overwrite=True)
        if job.parts:
            project = Project(output_dir, CONFIG.project_structure)
            project.write_parts(job.parts)
        # super 元数据额外内嵌到 parts_info，兼容原版 GUI 的读取方式
        super_info_path = entry.work / "config" / "super_info"
        if super_info_path.is_file():
            try:
                embedded = json.loads(super_info_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                embedded = None
            if isinstance(embedded, dict) and embedded:
                Project(output_dir, CONFIG.project_structure).write_parts(
                    {"super_info": embedded}
                )

        entry.stage_set("released")
        entry.manifest["artifacts"] = [
            {"name": r["name"], "type": r["type"], "status": r["status"],
             "artifacts": r["artifacts"]}
            for r in job.results
        ]
        entry.save()

        # ---- 产物核对 ----
        verified: List[str] = []
        failed: List[str] = []
        for record in job.results:
            if record["status"] != "ok":
                continue
            name = record["name"]
            kind_ = record["type"]
            rule = VERIFY_RULES.get(kind_)
            target = output_dir / name
            if rule is None:
                if record["artifacts"]:
                    verified.append(name)
                continue
            if target.is_dir() and rule(target):
                verified.append(name)
            elif record["artifacts"]:
                verified.append(name)
            else:
                failed.append(name)
                report.error(t("unpack.verify_failed", name=name))

        entry.stage_set("verified")
        entry.save()

        report.set("partitions", job.results)
        report.set("verified", verified)
        report.set("failed", failed)
        if verify_input:
            unchanged = fsops.hash_file(input_path) == input_hash_before
            report.set("input_unchanged", unchanged)
            if not unchanged:
                report.error(t("unpack.input_modified"))

        ok_count = sum(1 for r in job.results if r["status"] == "ok")
        skip_count = sum(1 for r in job.results if r["status"] == "skipped")
        if ok_count == 0 and job.results:
            if skip_count == len(job.results):
                report.info(t("unpack.all_skipped", count=skip_count))
            else:
                report.error(t("unpack.none_succeeded"))
        else:
            report.ok(t("unpack.done", count=ok_count))

        # ---- 缓存回收（必须先释放本进程持有的锁，否则 guard 会判定为占用中）----
        if clean_cache:
            entry.lock.release()
            removed = CacheManager(cache_root).clean(entry.key)
            if removed:
                report.cache(t("common.cache_cleaned", names=", ".join(removed)))
            else:
                report.warn(t("common.cache_not_cleaned", key=entry.key))

        return report.emit()

    except KeyboardInterrupt:
        entry.stage_set("interrupted")
        entry.save()
        report.error(t("common.interrupted"))
        return 1
    except Exception as exc:  # noqa: BLE001
        entry.stage_set("failed")
        entry.manifest["error"] = str(exc)
        entry.save()
        report.error(t("common.unexpected_error", error=exc))
        if buildinfo.DEBUG:
            traceback.print_exc(file=sys.stderr)
        return report.emit()
    finally:
        entry.lock.release()

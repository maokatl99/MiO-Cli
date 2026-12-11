"""打包编排（无 Qt、无破坏性操作）。

所有构建产物先落 CACHE/work，成功后经 fsops.release 原子释放到 OUTPUT。
原始 boot.img 从 --source-dir 复制到 CACHE/originals 使用，绝不删除。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import sys
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import buildinfo, env, fsops
from .cache import CacheManager, resolve_cache_root
from .config import CONFIG
from .i18n import t
from .paths import check_space_dirs, estimate_dir_size, inspect_pack
from .project import DIR_TYPES, Project, strip_slot
from .report import Report


def _utils():
    from src.core import utils  # noqa: PLC0415

    return utils


# 引擎 lpunpack 在 finally 里无条件打印的诊断行，对 CLI 用户无意义
_LPUNPACK_NOISE = ("[Lpunpack] Cannot get info of this super image",)


def _gettype(path: Path) -> str:
    return _utils().gettype(str(path))


class PackJob:
    def __init__(self, project: Project, entry, output: Path, report: Report,
                 fmt: str, ext4_packer: str, ext4_size: str,
                 erofs_compress: str, erofs_level: int, erofs_legacy: bool,
                 f2fs_readonly: bool, f2fs_compress: bool,
                 fs_from: Optional[str], fs_to: Optional[str],
                 patch_vbmeta: bool, utc: int, brotli_level: int,
                 overwrite: bool, source_dir: Optional[Path],
                 super_type: Optional[str] = None, super_group: Optional[str] = None,
                 super_size: Optional[int] = None, super_sparse: bool = False,
                 super_device: Optional[str] = None,
                 erofs_uuid: Optional[str] = None, mount_point: Optional[str] = None,
                 utc_explicit: bool = False,
                 explicit_parts: bool = False,
                 force_super_info: bool = False) -> None:
        self.project = project
        self.entry = entry
        self.output = output
        self.report = report
        self.fmt = fmt
        self.ext4_packer = ext4_packer
        self.ext4_size = ext4_size
        self.erofs_compress = erofs_compress
        self.erofs_level = erofs_level
        self.erofs_legacy = erofs_legacy
        self.f2fs_readonly = f2fs_readonly
        self.f2fs_compress = f2fs_compress
        self.fs_from = fs_from
        self.fs_to = fs_to
        self.patch_vbmeta = patch_vbmeta
        self.utc = utc
        self.brotli_level = brotli_level
        self.overwrite = overwrite
        self.source_dir = source_dir
        self.super_type = super_type
        self.super_group = super_group
        self.super_size = super_size
        self.super_sparse = super_sparse
        self.super_device = super_device
        self.erofs_uuid = erofs_uuid
        self.mount_point = mount_point
        self.utc_explicit = utc_explicit
        self.explicit_parts = explicit_parts
        self.force_super_info = force_super_info
        self.produced: List[Dict[str, Any]] = []
        # 每个 erofs 分区实际使用的参数（含来源标注），供自检表展示
        self._erofs_used: Dict[str, Dict[str, str]] = {}

    # ---- 工具 ----
    @property
    def work(self) -> Path:
        return self.entry.work

    @property
    def work_out(self) -> Path:
        return self.entry.work / "out"

    def _sparse(self) -> bool:
        return self.fmt in ("sparse", "dat", "br")

    def _record(self, name: str, path: Optional[Path], kind: str, status: str) -> None:
        size = 0
        if path is not None and path.is_file():
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
        self.produced.append({
            "name": name, "path": str(path) if path else "", "type": kind,
            "size": size, "status": status,
        })

    def _release(self, src: Path, name: str, kind: str) -> Optional[Path]:
        dst = self.output / src.name
        try:
            final = fsops.release(src, dst, overwrite=self.overwrite)
        except fsops.ReleaseSkipped:
            self.report.skip(t("pack.skip_exists", name=name, path=dst))
            self._record(name, dst, kind, "skipped")
            return None
        self._record(name, final, kind, "ok")
        return final

    def _self_check_rows(self) -> List[Dict[str, Any]]:
        """生成打包自检对照表：原尺寸 / 新尺寸 / 偏差 / UUID。

        原尺寸来源优先级：
        1. super_info.block_devices[].size（super 这类整设备产物）
        2. super_info.partition_table[].size（精确匹配分区名）
           —— 但引擎 _get_info 对无 extent 的 B 槽分区会取到相邻分区的 size，
              因此若分区名以 _b 结尾且不在 partition_layout 中，按 0 处理
        3. config/<name>_size.txt
        """
        super_info = self._load_super_info()
        orig_by_name: Dict[str, int] = {}
        layout_names: set[str] = set()

        for dev in super_info.get("block_devices", []) or []:
            dname = dev.get("name")
            if dname:
                try:
                    orig_by_name[dname] = int(dev.get("size") or 0)
                except (TypeError, ValueError):
                    pass

        for line in super_info.get("partition_layout", []) or []:
            # 形如 "super: 2048 .. 36824: odm_a (34776 sectors)"
            match = re.search(r":\s*([A-Za-z0-9_.-]+)\s*\(\d+\s+sectors\)", str(line))
            if match:
                layout_names.add(match.group(1))

        for item in super_info.get("partition_table", []) or []:
            pname = item.get("name")
            if not pname:
                continue
            if pname.endswith("_b") and pname not in layout_names:
                orig_by_name[pname] = 0
                continue
            try:
                orig_by_name[pname] = int(item.get("size") or 0)
            except (TypeError, ValueError):
                orig_by_name[pname] = 0

        rows: List[Dict[str, Any]] = []
        for item in self.produced:
            # skipped 的产物同样存在于输出目录，纳入对比以便续跑后仍能看到对照
            if item["status"] not in ("ok", "skipped"):
                continue
            name = item["name"]
            new_size = int(item.get("size") or 0)
            # 解包产物已去 A/B 槽后缀（mi_ext），而 super_info 里记的是带后缀名（mi_ext_a）
            orig_size = orig_by_name.get(name)
            if orig_size is None:
                for candidate in (f"{name}_a", f"{name}_b"):
                    if candidate in orig_by_name:
                        orig_size = orig_by_name[candidate]
                        break
            if orig_size is None:
                size_file = self.project.config_dir() / f"{name}_size.txt"
                try:
                    orig_size = int(size_file.read_text(encoding="utf-8").strip())
                except (OSError, ValueError):
                    orig_size = 0
            if orig_size > 0:
                delta = (new_size - orig_size) / orig_size * 100
                delta_text = f"{delta:+.1f}%"
                # 只有「比原分区更大」才有塞不进 super 的风险；变小是压缩率差异，属正常
                over = delta > 10.0
            else:
                delta_text = "—"
                over = False
            used = self._erofs_used.get(name, {})
            if not used and item["type"] == "erofs":
                # 本次跳过（产物已存在）的分区没有实际打包，按当前策略推演一份参数用于展示
                try:
                    used = self._erofs_params(name)
                except (OSError, ValueError):
                    used = {}
            rows.append({
                "name": name,
                "type": item["type"],
                "status": item["status"],
                "origin": orig_size,
                "new": new_size,
                "delta": delta_text,
                "over": over,
                "uuid": used.get("uuid") or ("—" if item["type"] != "erofs" else "default"),
                "mount_point": used.get("mount_point", ""),
            })
        return rows

    # ---- erofs ----
    def _erofs_params(self, name: str) -> Dict[str, str]:
        """解析回打 erofs 用的 UUID / 挂载点 / 时间戳，并记录来源。

        优先级（高 → 低）：
        - UUID：--erofs-uuid 具体值 > --erofs-uuid random > fs_options.uuid > 不传
        - 挂载点：--mount-point 显式路径 > --mount-point name > fs_options.mount_point > /<去槽后缀>
        - 时间戳：--utc 显式 > fs_options.utc > 当前时间
        """
        opts = self.project.read_fs_options(name)
        params: Dict[str, str] = {}

        # UUID
        if self.erofs_uuid == "random":
            params["uuid"] = str(uuid.uuid4())
            params["uuid_src"] = "random"
        elif self.erofs_uuid:
            params["uuid"] = self.erofs_uuid
            params["uuid_src"] = "cli"
        elif opts.get("uuid"):
            params["uuid"] = opts["uuid"]
            params["uuid_src"] = "fs_options"
        else:
            params["uuid"] = ""
            params["uuid_src"] = "default"

        # 挂载点
        if self.mount_point and self.mount_point.startswith("/"):
            params["mount_point"] = self.mount_point
            params["mount_src"] = "cli"
        elif self.mount_point == "name":
            params["mount_point"] = f"/{name}"
            params["mount_src"] = "cli"
        elif opts.get("mount_point"):
            params["mount_point"] = opts["mount_point"]
            params["mount_src"] = "fs_options"
        else:
            params["mount_point"] = f"/{strip_slot(name)}"
            params["mount_src"] = "default"

        # 时间戳
        if self.utc_explicit:
            params["utc"] = str(self.utc)
            params["utc_src"] = "cli"
        elif opts.get("utc"):
            params["utc"] = opts["utc"]
            params["utc_src"] = "fs_options"
        else:
            params["utc"] = str(self.utc)
            params["utc_src"] = "default"

        return params

    def _pack_erofs(self, name: str, src_dir: Path) -> Optional[Path]:
        from src.core.posix import repair_erofs_symlinks  # noqa: PLC0415

        cfg_dir = self.project.config_dir()
        try:
            env.safe_engine_call(repair_erofs_symlinks, str(src_dir))
        except (OSError, ValueError) as exc:
            self.report.error(t("pack.erofs_symlink_failed", name=name, error=exc))
            return None
        params = self._erofs_params(name)
        extra = f"{self.erofs_compress},{self.erofs_level}" if self.erofs_compress != "lz4" else self.erofs_compress
        legacy = ["-E", "legacy-compress"] if self.erofs_legacy else []
        out_img = self.work / f"{name}.img"
        cmd = ["mkfs.erofs", *legacy, f"-z{extra}", "-T", params["utc"]]
        if params["uuid"]:
            cmd.append(f"-U{params['uuid']}")
        cmd.extend([
            f"--mount-point={params['mount_point']}",
            f"--fs-config-file={cfg_dir / f'{name}_fs_config'}",
            f"--file-contexts={cfg_dir / f'{name}_file_contexts'}",
            str(out_img), str(src_dir) + os.sep,
        ])

        # 捕获 mkfs 输出用于失败诊断，同时回放保持日志完整
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = env.safe_engine_call(_utils().call, cmd)
        text = buf.getvalue()
        if text.strip():
            print(text, end="", flush=True)

        if code != 0 or not out_img.is_file():
            # mkfs.erofs 失败会留下极小残片，必须清理，避免被误判为产物
            if out_img.exists():
                try:
                    out_img.unlink()
                except OSError:
                    pass
            missing = re.findall(r"failed to find (\S+) in canned fs_config", text)
            if missing:
                sample = ", ".join(missing[:3])
                more = t("pack.erofs_missing_more", count=len(missing)) if len(missing) > 3 else ""
                self.report.error(
                    t("pack.erofs_config_missing", name=name, sample=sample, more=more)
                )
            else:
                self.report.error(t("pack.mkfs_erofs_failed", name=name, code=code))
            return None
        self._erofs_used[name] = params
        return self._finalize_image(name, out_img, "erofs")

    # ---- ext4 ----
    def _pack_ext4(self, name: str, src_dir: Path) -> Optional[Path]:
        cfg_dir = self.project.config_dir()
        fs_config = cfg_dir / f"{name}_fs_config"
        contexts = cfg_dir / f"{name}_file_contexts"
        size = 0
        if self.ext4_size == "origin":
            size = self._origin_size(name)
        out_img = self.work / f"{name}.img"
        if self.ext4_packer == "make_ext4fs":
            code = self._make_ext4fs(name, src_dir, out_img, size, contexts.is_file())
        else:
            code = self._mke2fs(name, src_dir, out_img, size, fs_config, contexts)
        if code != 0 or not out_img.is_file():
            self.report.error(t("pack.ext4_failed", name=name, code=code))
            return None
        return self._finalize_image(name, out_img, "ext")

    def _origin_size(self, name: str) -> int:
        list_file = self.project.work_path / "dynamic_partitions_op_list"
        if list_file.is_file():
            best = 0
            try:
                for line in list_file.read_text(encoding="utf-8").splitlines():
                    parts = line.strip().split()
                    if len(parts) < 3 or parts[0] != "resize":
                        continue
                    if parts[1] in (name, f"{name}_a", f"{name}_b"):
                        best = max(best, int(parts[2]))
            except (OSError, ValueError):
                return 0
            if best:
                return best
        size_file = self.project.config_dir() / f"{name}_size.txt"
        if size_file.is_file():
            try:
                return int(size_file.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                return 0
        return 0

    def _make_ext4fs(self, name: str, src_dir: Path, out_img: Path, size: int,
                     has_contexts: bool) -> int:
        cfg_dir = self.project.config_dir()
        if not size:
            size = _utils().GetFolderSize(
                str(src_dir), 1, 1
            ).rsize_v
        context_cmd = ["-S", str(cfg_dir / f"{name}_file_contexts")] if has_contexts else []
        cmd = [
            "make_ext4fs", "-J", "-T", str(self.utc), *context_cmd,
            "-l", str(size),
            "-C", str(cfg_dir / f"{name}_fs_config"),
            "-L", name, "-a", f"/{name}", str(out_img), str(src_dir) + os.sep,
        ]
        return env.safe_engine_call(_utils().call, cmd)

    def _mke2fs(self, name: str, src_dir: Path, out_img: Path, size: int,
                fs_config: Path, contexts: Path) -> int:
        if not size:
            # get=2 表示按块大小换算为块数；原版用 get=3 会改写 dynamic_partitions_op_list（副作用），此处不采用。
            size_blocks = _utils().GetFolderSize(str(src_dir), 4096, 2).rsize_v
        else:
            size_blocks = max(1, size // 4096)
        temp_img = self.work / f"{name}_new.img"
        if temp_img.exists():
            temp_img.unlink()
        code = env.safe_engine_call(
            _utils().call,
            ["mke2fs", "-O",
             "^has_journal,^metadata_csum,extent,huge_file,^flex_bg,^64bit,uninit_bg,dir_nlink,extra_isize",
             "-L", name, "-I", "256", "-M", f"/{name}", "-m", "0", "-t", "ext4", "-b", "4096",
             str(temp_img), str(int(size_blocks))],
        )
        if code != 0:
            if temp_img.exists():
                try:
                    temp_img.unlink()
                except OSError:
                    pass
            return code
        code = env.safe_engine_call(
            _utils().call,
            ["e2fsdroid", "-e", "-T", str(self.utc),
             "-S", str(contexts), "-C", str(fs_config),
             "-a", f"/{name}", "-f", str(src_dir), str(temp_img)],
        )
        if code != 0:
            if temp_img.exists():
                try:
                    temp_img.unlink()
                except OSError:
                    pass
            return code
        if out_img.exists():
            out_img.unlink()
        os.replace(temp_img, out_img)
        return 0

    # ---- f2fs ----
    def _pack_f2fs(self, name: str, src_dir: Path) -> Optional[Path]:
        cfg_dir = self.project.config_dir()
        size = _utils().GetFolderSize(str(src_dir), 1, 1).rsize_v
        total = int((size + 64 * 1024 * 1024) * 1.15)
        total = (total + 4095) // 4096 * 4096
        out_img = self.work / f"{name}.img"
        with open(out_img, "wb") as fp:
            fp.truncate(total)
        part_uuid = str(uuid.uuid4())
        opts = "extra_attr,compression,ro" if self.f2fs_readonly else "extra_attr,inode_checksum,sb_checksum,compression"
        code = env.safe_engine_call(
            _utils().call,
            ["mkfs.f2fs", "-d", "0", "-l", name, "-O", opts, "-U", part_uuid,
             "-T", str(self.utc), str(out_img), "-f"],
        )
        if code != 0:
            self.report.error(t("pack.mkfs_f2fs_failed", name=name, code=code))
            return None
        # 确保 file_contexts 含基础条目
        fc = cfg_dir / f"{name}_file_contexts"
        line = f"/{name}/{name} u:object_r:system_file:s0"
        if fc.is_file():
            text = fc.read_text(encoding="utf-8", errors="ignore")
            if line not in text:
                with open(fc, "a", encoding="utf-8") as fp:
                    fp.write(line + "\n")
        flags = []
        if self.f2fs_compress:
            flags.append("-c")
        if self.f2fs_readonly:
            flags.append("-r")
        code = env.safe_engine_call(
            _utils().call,
            ["sload.f2fs", "-d", "0", *flags,
             "-C", str(cfg_dir / f"{name}_fs_config"), "-f", str(src_dir),
             "-p", str(out_img), "-s", str(fc), "-t", f"/{name}", "-T", str(self.utc),
             str(out_img)],
        )
        if code != 0:
            self.report.error(t("pack.sload_f2fs_failed", name=name, code=code))
            return None
        return self._finalize_image(name, out_img, "f2fs")

    # ---- 输出格式收敛 ----
    def _finalize_image(self, name: str, img: Path, kind: str) -> Optional[Path]:
        """按 --format 把 img 收敛为 raw/sparse/dat/br，并释放到 OUTPUT。"""
        if self.fmt == "raw":
            return self._release(img, name, kind)
        if self.fmt == "sparse":
            sparse = fsops.to_sparse(img, self.work_out)
            return self._release(sparse, name, kind)
        if self.fmt == "dat":
            dat = fsops.to_dat(img, self.work_out, version=4, prefix=name)
            return self._release(dat, name, kind)
        if self.fmt == "br":
            dat = fsops.to_dat(img, self.work_out, version=4, prefix=name)
            br = self._brotli(dat, name)
            return self._release(br, name, kind)
        return self._release(img, name, kind)

    def _brotli(self, dat: Path, name: str) -> Path:
        out = self.work_out / f"{name}.new.dat.br"
        code = env.safe_engine_call(
            _utils().call,
            ["brotli", "-q", str(self.brotli_level), "-j", "-w", "24", str(dat), "-o", str(out)],
        )
        if code != 0 or not out.is_file():
            raise RuntimeError(t("pack.brotli_failed", name=name))
        return out

    # ---- boot ----
    def _pack_boot(self, name: str) -> Optional[Path]:
        source = self.project.partition_dir(name)
        if not source.is_dir():
            self.report.error(t("pack.source_dir_missing", name=name, path=source))
            return None
        original = self.project.resolve_source_image(name, self.source_dir)
        if original is None:
            self.report.error(t("pack.original_missing", name=name))
            return None
        # 复制原镜像到 CACHE，绝不改用户文件
        boot_copy = self.entry.originals / f"{name}.img"
        if not boot_copy.is_file():
            shutil.copy2(original, boot_copy)
        # 在 CACHE 内构建
        build_dir = self.work / name
        if build_dir.exists():
            shutil.rmtree(build_dir)
        shutil.copytree(source, build_dir)
        flag = ""
        ramdisk = build_dir / "ramdisk"
        if ramdisk.is_dir():
            if CONFIG.cpio_impl == "Python":
                from src.core.cpio import repack as cpio_repack  # noqa: PLC0415

                env.safe_engine_call(
                    cpio_repack, str(ramdisk), str(build_dir / "ramdisk.txt"),
                    str(build_dir / "ramdisk-new.cpio")
                )
            else:
                from src.core import utils  # noqa: PLC0415

                cpio_bin = Path(utils.tool_bin) / ("cpio.exe" if os.name == "nt" else "cpio")
                with env.chdir_context(ramdisk):
                    env.safe_engine_call(
                        _utils().call,
                        ["busybox", "ash", "-c",
                         f"find | sed 1d | {cpio_bin} -H newc -R 0:0 -o -F ../ramdisk-new.cpio"],
                    )
            comp_file = build_dir / "comp"
            comp = comp_file.read_text(encoding="utf-8").strip() if comp_file.is_file() else "unknown"
            with env.chdir_context(build_dir):
                if comp != "unknown":
                    code = env.safe_engine_call(
                        _utils().call, ["magiskboot", f"compress={comp}", "ramdisk-new.cpio"]
                    )
                    if code != 0:
                        self.report.error(t("pack.ramdisk_compress_failed", name=name, code=code))
                        return None
                    suffix = comp.split("_")[0]
                    if suffix == "gzip":
                        suffix = "gz"
                    produced = build_dir / f"ramdisk-new.cpio.{suffix}"
                    if not produced.is_file():
                        self.report.error(t("pack.ramdisk_not_found", name=name,
                                            path=produced.name))
                        return None
                    old = build_dir / "ramdisk.cpio"
                    if old.exists():
                        old.unlink()
                    os.replace(produced, build_dir / "ramdisk.cpio")
                else:
                    old = build_dir / "ramdisk.cpio"
                    new = build_dir / "ramdisk-new.cpio"
                    if new.is_file():
                        if old.exists():
                            old.unlink()
                        os.replace(new, build_dir / "ramdisk.cpio")
                    flag = "-n"
        # 在 build_dir 内用原镜像副本 repack
        local_boot = build_dir / f"{name}.img"
        shutil.copy2(boot_copy, local_boot)
        with env.chdir_context(build_dir):
            code = env.safe_engine_call(
                _utils().call, ["magiskboot", "repack", flag, str(local_boot)]
            )
        if code != 0:
            self.report.error(t("pack.magiskboot_repack_failed", name=name, code=code))
            return None
        new_boot = build_dir / "new-boot.img"
        if not new_boot.is_file():
            self.report.error(t("pack.new_boot_missing", name=name))
            return None
        return self._finalize_image(name, new_boot, "boot")

    # ---- dtbo ----
    def _pack_dtbo(self, name: str) -> Optional[Path]:
        from src.core import mkdtboimg  # noqa: PLC0415

        source = self.project.partition_dir(name)
        dts_dir = source / "dts"
        if not dts_dir.is_dir():
            self.report.error(t("pack.dts_dir_missing", name=name, path=dts_dir))
            return None
        build_dir = self.work / name
        if build_dir.exists():
            shutil.rmtree(build_dir)
        dtb_dir = build_dir / "dtbo"
        dtb_dir.mkdir(parents=True, exist_ok=True)
        compiled: List[Path] = []
        for dts in sorted(dts_dir.glob("dts.*")):
            idx = dts.name.rsplit(".", 1)[-1]
            out = dtb_dir / f"dtbo.{idx}"
            code = env.safe_engine_call(
                _utils().call, ["dtc", "-@", "-I", "dts", "-O", "dtb", str(dts), "-o", str(out)]
            )
            if code != 0:
                self.report.warn(t("pack.dtc_failed", name=name, file=dts.name))
                continue
            compiled.append(out)
        if not compiled:
            self.report.error(t("pack.no_dtb_compiled", name=name))
            return None
        compiled.sort(key=lambda p: int(p.name.rsplit(".", 1)[-1]))
        out_img = self.work / f"{name}.img"
        env.safe_engine_call(
            mkdtboimg.create_dtbo, str(out_img), [str(p) for p in compiled], 4096
        )
        return self._finalize_image(name, out_img, "dtbo")

    # ---- logo ----
    def _pack_logo(self, name: str) -> Optional[Path]:
        source = self.project.partition_dir(name)
        if not source.is_dir():
            self.report.error(t("pack.source_dir_missing", name=name, path=source))
            return None
        original = self.project.resolve_source_image(name, self.source_dir)
        if original is None:
            self.report.error(t("pack.logo_missing", name=name))
            return None
        out_img = self.work / f"{name}-new.img"
        env.safe_engine_call(_utils().LogoDumper(str(original), str(out_img), str(source)).repack)
        if not out_img.is_file():
            self.report.error(t("pack.logo_failed", name=name))
            return None
        return self._finalize_image(name, out_img, "logo")

    # ---- super（动态分区）----
    def _load_super_info(self) -> Dict[str, Any]:
        """读取 super 元数据（兼容 config/super_info 与 parts_info 内嵌两种格式）。"""
        return self.project.read_super_info()

    def _resolve_super_info(self) -> Dict[str, Any]:
        """获取 super 元数据，按优先级回退：

        1. config/super_info（解包时保存，最快最准）
        2. 现场读取源 super.img（--source-dir 或项目根），并回写 config 供下次复用
        """
        info = self._load_super_info()
        if info:
            self._check_super_info_source(info)
            return info
        src = self.project.resolve_source_image("super", self.source_dir)
        if src is None:
            return {}
        from src.core import lpunpack  # noqa: PLC0415

        try:
            probe = src
            if _gettype(src) == "sparse":
                probe = fsops.to_raw(src, self.entry.tmp)
            with env.suppress_lines(*_LPUNPACK_NOISE):
                info = env.safe_engine_call(lpunpack.get_info, str(probe))
        except (RuntimeError, env.EngineExit):
            return {}
        if not info:
            return {}
        try:
            stat = src.stat()
            source = {"name": src.name, "size": stat.st_size, "mtime": int(stat.st_mtime)}
        except OSError:
            source = None
        self.project.write_super_info(info, source=source)
        self.report.info(t("pack.super_meta_read"))
        return info

    def _check_super_info_source(self, info: Dict[str, Any]) -> None:
        """把 config/super_info 与项目内源 super.img 的元数据指纹比对。

        super.img 与 super.img.old 可能同为 9 GB，仅比大小无效；9 GB sha256 又要
        数十秒，因此比对 metadata_slot_count 与各分区 size（秒级，且能直接识别
        1128/1129 这类跨包元数据）。
        """
        if self.force_super_info:
            self.report.warn(t("pack.super_check_forced"))
            return
        src = self.project.resolve_source_image("super", self.source_dir)
        if src is None:
            self.report.warn(t("pack.super_check_no_source"))
            return
        if not (info.get("_source") or {}):
            self.report.warn(t("pack.super_check_legacy"))
            return

        from src.core import lpunpack  # noqa: PLC0415

        probe = src
        try:
            if _gettype(src) == "sparse":
                probe = fsops.to_raw(src, self.entry.tmp)
            with env.suppress_lines(*_LPUNPACK_NOISE):
                live = env.safe_engine_call(lpunpack.get_info, str(probe))
        except (RuntimeError, env.EngineExit):
            live = {}
        if not live:
            self.report.warn(t("pack.super_check_unreadable", name=src.name))
            return

        diffs: List[str] = []
        old_slots = int(info.get("metadata_slot_count") or 0)
        new_slots = int(live.get("metadata_slot_count") or 0)
        if old_slots != new_slots:
            diffs.append(t("pack.super_diff_slots", old=old_slots, new=new_slots))
        live_sizes = {
            p.get("name"): int(p.get("size") or 0)
            for p in live.get("partition_table", []) if p.get("name")
        }
        for item in info.get("partition_table", []):
            name = item.get("name")
            if not name:
                continue
            old_size = int(item.get("size") or 0)
            new_size = live_sizes.get(name)
            if new_size is not None and old_size != new_size:
                diffs.append(t("pack.super_diff_size", name=name, old=old_size, new=new_size))

        if diffs:
            self.report.error(t("pack.super_mismatch", name=src.name))
            for line in diffs[:6]:
                self.report.error(t("pack.super_diff_line", line=line))
            self.report.error(t("pack.super_mismatch_hint"))
            raise RuntimeError(t("pack.super_mismatch_raise"))
        self.report.info(t("pack.super_check_ok", name=src.name))

    def _infer_layout(self, super_info: Dict[str, Any], b_slot_has_image: bool) -> str:
        """推断布局：single / ab / virtual-ab（仅 --super-type 未指定时使用）。

        依据：分区名是否带 _a/_b 槽后缀，以及 B 槽是否有实体镜像。
        - 无槽后缀 -> single
        - 有槽后缀且 B 槽有镜像 -> ab（真实双槽）
        - 有槽后缀但 B 槽为空 -> virtual-ab（虚拟 A/B，B 槽运行时快照）
        """
        if self.super_type:
            return self.super_type
        names = [p.get("name", "") for p in super_info.get("partition_table", [])]
        if not any(n.endswith(("_a", "_b")) for n in names):
            return "single"
        return "ab" if b_slot_has_image else "virtual-ab"


    def _super_image_for(self, pname: str) -> Optional[Path]:
        """按 super 分区名找镜像。

        仅 A 槽（或无后缀分区）允许回退到基名（system_a -> system.img）；
        B 槽没有独立镜像时视为空槽（返回 None），绝不复用 A 槽镜像。
        """
        img = self._find_partition_image(pname)
        if img is not None:
            return img
        if pname.endswith("_a"):
            return self._find_partition_image(pname[:-2])
        if not pname.endswith(("_a", "_b")):
            return self._find_partition_image(pname)
        return None

    def _pack_super(self, chosen: List[str]) -> Optional[Path]:
        super_info = self._resolve_super_info()
        if not super_info:
            self.report.error(t("pack.super_meta_missing"))
            return None

        block = 4096
        align = 1024 * 1024
        device_name = self.super_device or "super"
        for dev in super_info.get("block_devices", []):
            if dev.get("name"):
                device_name = self.super_device or dev["name"]
                break

        # 先按「保留原分区名」收集，用于判定 B 槽是否有实体镜像，再定布局
        part_items = [p for p in super_info.get("partition_table", []) if p.get("name")]
        b_has_image = any(
            p["name"].endswith("_b") and self._super_image_for(p["name"]) is not None
            for p in part_items
        )
        layout = self._infer_layout(super_info, b_has_image)
        is_ab = layout in ("ab", "virtual-ab")

        # 主 group 前缀：--super-group 优先，否则取 super_info 第一个非 default group 去槽后缀
        info_groups = [
            g.get("name", "") for g in super_info.get("group_table", [])
            if g.get("name") and g.get("name") != "default"
        ]
        primary = self.super_group
        if not primary and info_groups:
            g0 = info_groups[0]
            primary = g0[:-2] if g0.endswith(("_a", "_b")) else g0

        def map_group(gname: str) -> str:
            if gname == "default" or not primary:
                return gname
            if not is_ab:
                return primary
            return f"{primary}_{'b' if gname.endswith('_b') else 'a'}"

        wanted = {strip_slot(n) for n in chosen} if self.explicit_parts else set()

        # 逐分区收集镜像：single 布局合并 _a/_b，ab 布局保留原分区名
        entries: List[tuple[str, str, Optional[Path]]] = []
        seen: set[str] = set()
        for item in part_items:
            pname = item["name"]
            out_name = pname if is_ab else strip_slot(pname)
            if wanted and strip_slot(out_name) not in wanted:
                continue
            if out_name in seen:
                continue
            seen.add(out_name)
            entries.append((out_name, map_group(item.get("group_name") or "default"),
                            self._super_image_for(pname)))

        if not entries:
            self.report.error(t("pack.super_no_partitions"))
            return None

        # 最小尺寸：metadata 区 1MiB + 每个分区按 1MiB 对齐
        required = align
        for _n, _g, img in entries:
            if img is not None:
                required += (img.stat().st_size + align - 1) // align * align
        required = (required + block - 1) // block * block

        info_size = 0
        for dev in super_info.get("block_devices", []):
            info_size = max(info_size, int(dev.get("size") or 0))
        size = max(int(self.super_size or info_size), required)
        size = (size + block - 1) // block * block

        # 显式指定布局时用该布局的默认槽数；否则沿用 super_info
        if self.super_type:
            slots = "2" if layout == "single" else "3"
        else:
            slots = str(super_info.get("metadata_slot_count") or 3)

        cmd = [
            "lpmake", "--metadata-size", "65536",
            "-super-name", device_name,
            "-metadata-slots", slots,
            "-device", f"{device_name}:{size}",
        ]

        # group：按映射后的名字声明（single 合并为单一 group；ab 保留 _a/_b）
        declared_groups: List[str] = []
        for grp in super_info.get("group_table", []):
            gname = grp.get("name")
            if not gname or gname == "default":
                continue
            mapped = map_group(gname)
            if mapped in declared_groups:
                continue
            gsize = int(grp.get("maximum_size") or 0)
            if gsize <= 0:
                continue
            declared_groups.append(mapped)
            cmd.extend(["--group", f"{mapped}:{min(gsize, size)}"])
        # 兜底：分区引用了未声明的 group 时补上
        for _n, gname, _img in entries:
            if gname not in declared_groups:
                declared_groups.append(gname)
                cmd.extend(["--group", f"{gname}:{size}"])

        attrib_map: Dict[str, str] = {}
        for item in super_info.get("partition_table", []):
            if item.get("name"):
                attrib_map[item["name"]] = item.get("attributes") or "readonly"

        def attrib_of(name: str) -> str:
            for key in (name, f"{name}_a", f"{name}_b"):
                if key in attrib_map:
                    return attrib_map[key]
            return "readonly"

        missing = 0
        missing_required: List[str] = []
        for pname, gname, img in entries:
            attrib = attrib_of(pname)
            if img is None:
                # 仅 B 槽允许 0 占位；A 槽/无槽后缀分区缺镜像即致命（会导致刷入后不开机）
                if pname.endswith("_b") and is_ab:
                    cmd.extend(["--partition", f"{pname}:{attrib}:0:{gname}"])
                    missing += 1
                    continue
                missing_required.append(pname)
                continue
            cmd.extend([
                "--partition", f"{pname}:{attrib}:{img.stat().st_size}:{gname}",
                "--image", f"{pname}={img}",
            ])

        if missing_required:
            for pname in missing_required:
                self.report.error(t("pack.super_slot_missing", name=pname))
            return None

        if layout == "virtual-ab":
            cmd.append("--virtual-ab")
        if self.super_sparse:
            cmd.append("--sparse")

        out_img = self.work / "super.img"
        if out_img.exists():
            out_img.unlink()
        cmd.extend(["--out", str(out_img)])

        self.report.info(t(
            "pack.super_layout",
            layout=layout,
            count=len(entries),
            empty=missing,
            size=size // (1024 ** 2),
            groups=", ".join(declared_groups),
        ))
        if buildinfo.DEBUG:
            self.report.info(t("pack.super_lpmake_cmd", cmd=" ".join(cmd)))
        code = env.safe_engine_call(_utils().call, cmd)
        if code != 0 or not out_img.is_file():
            self.report.error(t("pack.lpmake_failed", code=code))
            return None
        if not self._verify_super_layout(out_img, entries):
            return None
        # super 的 raw/sparse 已由 lpmake 的 --sparse 决定，不再走 --format 转换
        return self._release(out_img, "super", "super")

    def _verify_super_layout(self, out_img: Path,
                             entries: List[tuple[str, str, Optional[Path]]]) -> bool:
        """读回产物元数据，断言「有镜像的分区非空、空槽为 0」。

        引擎 _get_info 的 partition_table[].size 对 _b 槽会错位，
        因此用 partition_layout 判定实际占用空间的分区。
        """
        from src.core import lpunpack  # noqa: PLC0415

        probe = out_img
        if _gettype(out_img) == "sparse":
            probe = fsops.to_raw(out_img, self.entry.tmp)
        try:
            with env.suppress_lines(*_LPUNPACK_NOISE):
                info = env.safe_engine_call(lpunpack.get_info, str(probe))
        except (RuntimeError, env.EngineExit):
            info = {}
        if not info:
            self.report.warn(t("pack.super_verify_skipped"))
            return True

        occupied = set(re.findall(
            r":\s*([A-Za-z0-9_.-]+)\s*\(\d+\s+sectors\)",
            "\n".join(info.get("partition_layout") or []),
        ))
        problems: List[str] = []
        for pname, _g, img in entries:
            if img is not None and pname not in occupied:
                problems.append(t("pack.super_verify_empty", name=pname,
                                  size=img.stat().st_size))
            elif img is None and pname in occupied:
                problems.append(t("pack.super_verify_occupied", name=pname))
        for message in problems:
            self.report.error(t("pack.super_verify_failed", message=message))
        return not problems

    def _find_partition_image(self, pname: str) -> Optional[Path]:
        """按分区名查找可用镜像。

        优先级：本次打包产物（CACHE/work）> 项目 partitions/ > 项目根 > source_dir。
        注意不能把 .tmp 里的陈旧中间件当作源，避免误用旧镜像。
        """
        candidates = [self.work / f"{pname}.img"]
        for base in (self.project.work_path, self.project.output_path, self.project.root):
            candidates.append(base / "partitions" / f"{pname}.img")
            candidates.append(base / f"{pname}.img")
        if self.source_dir:
            candidates.append(Path(self.source_dir) / f"{pname}.img")
        seen = set()
        for path in candidates:
            key = str(path).lower()
            if key in seen:
                continue
            seen.add(key)
            # 0 字节镜像视为空槽，不能作为有效源（解包会为 B 槽生成 0 字节占位）
            if path.is_file() and path.stat().st_size > 0:
                return path
        return None

    # ---- vbmeta 补丁 ----
    def _patch_vbmeta_files(self) -> None:
        for target_name in ("vbmeta.img", "vbmeta_system.img", "vbmeta_vendor.img"):
            original = self.project.resolve_source_image(target_name[:-4], self.source_dir)
            if original is None:
                continue
            if _gettype(original) != "vbmeta":
                continue
            work_copy = fsops.copy_work(original, self.work / "vbmeta", target_name)
            env.safe_engine_call(_utils().Vbpatch(str(work_copy)).disavb)
            self._release(work_copy, target_name[:-4], "vbmeta")

    # ---- 主流程 ----
    def run(self, chosen: List[str]) -> None:
        parts = self.project.read_parts()
        # super 需最后执行：它依赖其他分区打包产物
        super_requested = "super" in chosen
        normal = [n for n in chosen if n != "super"]

        for name in normal:
            kind = parts.get(name)
            if kind is None:
                self.report.warn(t("pack.parts_info_missing", name=name))
                self._record(name, None, "unknown", "skipped")
                continue
            # 文件系统转换
            if self.fs_from and self.fs_to and kind == self.fs_from:
                kind = self.fs_to
            try:
                if kind in ("boot", "vendor_boot"):
                    self._pack_boot(name)
                elif kind == "dtbo":
                    self._pack_dtbo(name)
                elif kind == "logo":
                    self._pack_logo(name)
                elif kind == "erofs":
                    self._pack_erofs(name, self.project.partition_dir(name))
                elif kind == "f2fs":
                    self._pack_f2fs(name, self.project.partition_dir(name))
                elif kind in ("ext", "romfs"):
                    self._pack_ext4(name, self.project.partition_dir(name))
                else:
                    self.report.warn(t("pack.type_unsupported", name=name, kind=kind))
                    self._record(name, None, kind, "skipped")
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(f"{name}: {exc}")
                self._record(name, None, kind, "failed")

        # ---- super 最后执行 ----
        if super_requested:
            try:
                if self._pack_super(normal) is None:
                    self._record("super", None, "super", "failed")
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(f"super: {exc}")
                self._record("super", None, "super", "failed")

        if self.patch_vbmeta:
            try:
                self._patch_vbmeta_files()
            except (RuntimeError, env.EngineExit) as exc:
                self.report.error(t("pack.vbmeta_patch_failed", error=exc))


def _estimate_need(project: Project, chosen: List[str], source_dir: Optional[Path]) -> int:
    """按所选分区估算磁盘需求，而非整个项目目录。"""
    total = 0
    for name in chosen:
        if name == "super":
            continue
        part_dir = project.partition_dir(name)
        if part_dir.is_dir():
            total += estimate_dir_size(part_dir)
            continue
        img = project.resolve_source_image(name, source_dir)
        if img is not None:
            total += img.stat().st_size
    if "super" in chosen:
        info = project.read_super_info()
        for dev in info.get("block_devices", []):
            total += int(dev.get("size") or 0)
    return total


def run_pack(project_dir: Path, output_dir: Optional[Path], cache_arg: Optional[str],
             report: Report, partitions: Optional[List[str]], fmt: str = "raw",
             ext4_packer: str = "mke2fs+e2fsdroid", ext4_size: str = "auto",
             erofs_compress: str = "lz4hc", erofs_level: int = 8, erofs_legacy: bool = False,
             f2fs_readonly: bool = False, f2fs_compress: bool = False,
             fs_from: Optional[str] = None, fs_to: Optional[str] = None,
             patch_vbmeta: bool = False, utc: Optional[int] = None, brotli_level: int = 0,
             overwrite: bool = False, dry_run: bool = False, clean_cache: bool = False,
             resume: bool = True, min_free_gb: float = 2.0,
             source_dir: Optional[Path] = None, jobs: Optional[int] = None,
             super_type: Optional[str] = None, super_group: Optional[str] = None,
             super_size: Optional[int] = None, super_sparse: bool = False,
             super_device: Optional[str] = None,
             erofs_uuid: Optional[str] = None, mount_point: Optional[str] = None,
             force_super_info: bool = False) -> int:
    env.bootstrap()
    project_dir = Path(project_dir)
    # 默认释放到 <项目>/Output，避免就地覆盖 partitions/*.img 与 super.img
    output_dir = Path(output_dir) if output_dir else (project_dir / "Output")

    cache_root = resolve_cache_root(cache_arg, project_dir, create=not dry_run)

    report.info(t("pack.project", path=project_dir))
    report.info(t("pack.output", path=output_dir))
    report.info(t("pack.cache", path=cache_root))

    regions = inspect_pack(project_dir, output_dir, cache_root)
    if regions.problems:
        for problem in regions.problems:
            report.error(problem)
        return report.fail_usage(t("common.inspect_failed"))

    project = Project(project_dir, CONFIG.project_structure)
    parts = project.read_parts()
    # super 元数据来源：config/super_info、parts_info 内嵌的 super_info，或项目根/源目录的 super.img
    has_super_source = (
        bool(project.read_super_info())
        or project.resolve_source_image("super", source_dir) is not None
    )

    if partitions:
        chosen = list(partitions)
    else:
        chosen = [
            k for k in parts
            if project.partition_dir(k).exists() or k in ("boot", "vendor_boot", "dtbo", "logo")
        ]
        # 未显式指定分区时，若能获取 super 元数据则一并重建 super
        if has_super_source:
            chosen.append("super")

    if not chosen:
        return report.fail_usage(t("pack.no_partitions"))

    for name in chosen:
        if name == "super":
            continue
        if name not in parts:
            report.warn(t("pack.not_in_parts_info", name=name))

    need = _estimate_need(project, chosen, source_dir)
    if dry_run:
        report.set("dry_run", True)
        report.dry(t("pack.dry_partitions", partitions=", ".join(chosen)))
        report.dry(t("pack.dry_format", fmt=fmt, compress=erofs_compress,
                     level=erofs_level, packer=ext4_packer))
        # erofs 回打参数预览：让用户在真正打包前确认 UUID / 挂载点 / 时间戳
        preview_job = PackJob(
            project=project, entry=None, output=output_dir, report=report,
            fmt=fmt, ext4_packer=ext4_packer, ext4_size=ext4_size,
            erofs_compress=erofs_compress, erofs_level=erofs_level, erofs_legacy=erofs_legacy,
            f2fs_readonly=f2fs_readonly, f2fs_compress=f2fs_compress,
            fs_from=fs_from, fs_to=fs_to, patch_vbmeta=patch_vbmeta,
            utc=utc if utc is not None else int(time.time()), brotli_level=brotli_level,
            overwrite=overwrite, source_dir=source_dir,
            super_type=super_type, super_group=super_group, super_size=super_size,
            super_sparse=super_sparse, super_device=super_device,
            erofs_uuid=erofs_uuid, mount_point=mount_point, utc_explicit=utc is not None,
            explicit_parts=bool(partitions), force_super_info=force_super_info,
        )
        parts_kind = project.read_parts()
        for pname in chosen:
            if pname == "super" or parts_kind.get(pname) != "erofs":
                continue
            p = preview_job._erofs_params(pname)
            report.dry(t(
                "pack.dry_erofs",
                name=pname,
                uuid=p["uuid"] or "default",
                uuid_src=p["uuid_src"],
                mount=p["mount_point"],
                mount_src=p["mount_src"],
                utc=p["utc"],
                utc_src=p["utc_src"],
            ))
        if mount_point and mount_point.startswith("/"):
            report.warn(t("pack.mount_point_warn", path=mount_point))
        if "super" in chosen:
            src_desc = "config/super_info" if (project.config_dir() / "super_info").is_file() \
                else ("parts_info[super_info]" if project.read_super_info()
                      else t("pack.super_src_live"))
            report.dry(t(
                "pack.dry_super",
                layout=super_type or t("pack.super_auto_layout"),
                group=super_group or t("pack.super_keep_meta"),
                size=super_size or t("pack.super_keep_meta"),
                format="sparse" if super_sparse else "raw",
                source=src_desc,
            ))
        report.dry(t("pack.dry_release", path=output_dir))
        # 预演不写盘，空间不足降级为警告，避免「看不到计划」
        for problem in check_space_dirs(
            cache_root, output_dir, need, "pack", int(min_free_gb * 1024 ** 3)
        ):
            report.warn(t("pack.dry_problem", problem=problem))
        report.set("cache", {"root": str(cache_root), "taskKey": None})
        return report.emit()

    space_problems = check_space_dirs(
        cache_root, output_dir, need, "pack", int(min_free_gb * 1024 ** 3)
    )
    if space_problems:
        for problem in space_problems:
            report.error(problem)
        return report.fail_usage(t("common.no_space"))

    if mount_point and mount_point.startswith("/"):
        report.warn(t("pack.mount_point_warn", path=mount_point))

    entry = CacheManager(cache_root).open(project_dir, "pack", output_dir)
    if not entry.lock.acquire():
        return report.fail_usage(t("common.cache_locked", path=entry.path))
    report.set("cache", {"root": str(cache_root), "taskKey": entry.key, "hits": [], "writtenBytes": 0})

    entry.stage_set("inspected")
    entry.save()
    try:
        entry.stage_set("staged")
        entry.save()
        job = PackJob(
            project=project, entry=entry, output=output_dir, report=report,
            fmt=fmt, ext4_packer=ext4_packer, ext4_size=ext4_size,
            erofs_compress=erofs_compress, erofs_level=erofs_level, erofs_legacy=erofs_legacy,
            f2fs_readonly=f2fs_readonly, f2fs_compress=f2fs_compress,
            fs_from=fs_from, fs_to=fs_to, patch_vbmeta=patch_vbmeta,
            utc=utc if utc is not None else int(time.time()), brotli_level=brotli_level,
            overwrite=overwrite, source_dir=source_dir,
            super_type=super_type, super_group=super_group, super_size=super_size,
            super_sparse=super_sparse, super_device=super_device,
            erofs_uuid=erofs_uuid, mount_point=mount_point, utc_explicit=utc is not None,
            explicit_parts=bool(partitions), force_super_info=force_super_info,
        )
        job.run(chosen)

        entry.stage_set("released")
        entry.manifest["artifacts"] = job.produced
        entry.save()

        # ---- 产物核对 ----
        failed: List[str] = []
        for item in job.produced:
            if item["status"] != "ok":
                continue
            path = Path(item["path"])
            if not path.is_file() or path.stat().st_size == 0:
                failed.append(item["name"])
                report.error(t("pack.artifact_missing", name=item["name"]))

        # ---- 自检对照表（原尺寸 / 新尺寸 / 偏差 / UUID）----
        compare = job._self_check_rows()
        report.set("compare", compare)
        entry.manifest["compare"] = compare
        if compare and not report.json_mode:
            print("", flush=True)
            print(f"{t('pack.table.partition'):<16}{t('pack.table.type'):<8}"
                  f"{t('pack.table.origin'):>14}{t('pack.table.new'):>14}"
                  f"{t('pack.table.delta'):>10}  UUID", flush=True)
            for row in compare:
                mark = " !" if row["over"] else ""
                print(
                    f"{row['name']:<16}{row['type']:<8}{row['origin']:>14}{row['new']:>14}"
                    f"{row['delta']:>10}  {row['uuid']}{mark}",
                    flush=True,
                )

        entry.stage_set("verified")
        entry.save()

        report.set("produced", job.produced)
        report.set("failed", failed)
        ok_count = sum(1 for p in job.produced if p["status"] == "ok")
        if ok_count == 0:
            report.error(t("pack.none_succeeded"))
        else:
            report.ok(t("pack.done", count=ok_count))

        # 必须先释放本进程持有的锁，否则 guard 会判定为占用中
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

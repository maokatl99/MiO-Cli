"""非破坏性文件操作。

原则（对应方案 D 组审计）：
- 绝不删除/覆盖用户文件。
- 解压、转 raw/sparse、dat 转换全部在 CACHE 内完成，输出到新文件名。
- 不使用会删源的 utils.simg2img / utils.img2simg / utils.Unxz / utils.img2sdat。
- 释放使用 .part + os.replace 原子落盘。
"""
from __future__ import annotations

import hashlib
import lzma
import os
import shutil
import zipfile
from pathlib import Path
from typing import List, Optional

from . import env
from .i18n import t


class ReleaseSkipped(Exception):
    """目标已存在且未允许覆盖。"""


def _unique(target: Path) -> Path:
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    index = 1
    while True:
        candidate = target.with_name(f"{stem}_{index}{suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def copy_in(src: Path, dest_dir: Path) -> Path:
    """复制到 CACHE/originals，同名冲突加 _1 后缀。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = _unique(dest_dir / src.name)
    shutil.copy2(src, target)
    return target


def copy_work(src: Path, dest_dir: Path, name: Optional[str] = None) -> Path:
    """复制工作副本到 CACHE/work。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / (name or src.name)
    if target.exists():
        return target
    shutil.copy2(src, target)
    return target


def decompress_zstd(src: Path, dest_dir: Path) -> Path:
    """zstd -d（不带 --rm），输出到 dest_dir。"""
    from src.core import utils  # noqa: PLC0415

    dest_dir.mkdir(parents=True, exist_ok=True)
    env.safe_engine_call(utils.call, ["zstd", "-d", "-f", str(src), "-o", str(dest_dir / src.stem)])
    out = dest_dir / src.stem
    if not out.is_file():
        raise RuntimeError(t("fsops.zstd_failed", path=src))
    return out


def decompress_brotli(src: Path, dest_dir: Path) -> Path:
    """brotli -d（不带 -j），输出到 dest_dir。"""
    from src.core import utils  # noqa: PLC0415

    dest_dir.mkdir(parents=True, exist_ok=True)
    name = src.name
    out_name = name[:-3] if name.endswith(".br") else f"{name}.out"
    env.safe_engine_call(utils.call, ["brotli", "-d", "-f", str(src), "-o", str(dest_dir / out_name)])
    out = dest_dir / out_name
    if not out.is_file():
        raise RuntimeError(t("fsops.brotli_failed", path=src))
    return out


def decompress_xz(src: Path, dest_dir: Path) -> Path:
    """自写 lzma 流式解压（D10：不用会删源且会静默跳过的 utils.Unxz）。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = src.name[:-3] if src.name.endswith(".xz") else f"{src.name}.out"
    out = dest_dir / name
    if out.exists():
        out = _unique(out)
    decomp = lzma.LZMADecompressor()
    with open(src, "rb") as fin, open(out, "wb") as fout:
        while True:
            chunk = fin.read(8192)
            if not chunk:
                break
            fout.write(decomp.decompress(chunk))
        fout.write(decomp.flush() if hasattr(decomp, "flush") else b"")
    return out


def merge_segments(segments: List[Path], dest: Path) -> Path:
    """按 .new.dat.N 顺序合并到 dest（不删除源分卷）。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as fout:
        for seg in segments:
            with open(seg, "rb") as fin:
                shutil.copyfileobj(fin, fout, 1024 * 1024)
    return dest


SPARSE_MAGIC = 0xED26FF3A
SPARSE_HEADER_SIZE = 28
SPARSE_CHUNK_HEADER_SIZE = 12
CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3
CHUNK_CRC32 = 0xCAC4


def to_raw(sparse_path: Path, dest_dir: Path) -> Path:
    """sparse → raw，自行展开（D1：不使用会删源/错位的 utils.simg2img 与 lpunpack.SparseImage）。

    lpunpack.SparseImage.unsparse() 对 FILL 块先 truncate 扩展、再 seek(0, 2) 写入，
    导致该块尺寸翻倍、整体布局后移（super 的 gDla 魔数会从 4096 偏移到 8192）。
    这里按 sparse 规范严格展开：
    - RAW(0xCAC1)：原样写入块数据
    - FILL(0xCAC2)：把 4 字节填充值重复铺满 chunk_sz * blk_sz
    - DONTCARE(0xCAC3)：写入等长零（用 seek 制造空洞）
    - CRC32(0xCAC4)：跳过
    """
    import struct  # noqa: PLC0415

    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f"{sparse_path.stem}.raw.img"
    if target.exists():
        target = _unique(target)

    with open(sparse_path, "rb") as fin:
        head = fin.read(SPARSE_HEADER_SIZE)
        if len(head) < SPARSE_HEADER_SIZE:
            raise RuntimeError(t("fsops.sparse_header_short", path=sparse_path))
        magic, _major, _minor, file_hdr_sz, chunk_hdr_sz, blk_sz, total_blks, total_chunks, _sum = \
            struct.unpack("<I4H4I", head)
        if magic != SPARSE_MAGIC:
            raise RuntimeError(t("fsops.sparse_magic", magic=f"{magic:08X}",
                                 path=sparse_path))
        if file_hdr_sz > SPARSE_HEADER_SIZE:
            fin.seek(file_hdr_sz - SPARSE_HEADER_SIZE, os.SEEK_CUR)

        with open(target, "wb") as fout:
            for _ in range(total_chunks):
                raw_chunk = fin.read(SPARSE_CHUNK_HEADER_SIZE)
                if len(raw_chunk) < SPARSE_CHUNK_HEADER_SIZE:
                    raise RuntimeError(t("fsops.sparse_truncated", path=sparse_path))
                ctype, _res, chunk_sz, total_sz = struct.unpack("<2H2I", raw_chunk)
                if chunk_hdr_sz > SPARSE_CHUNK_HEADER_SIZE:
                    fin.seek(chunk_hdr_sz - SPARSE_CHUNK_HEADER_SIZE, os.SEEK_CUR)
                data_sz = total_sz - chunk_hdr_sz
                out_sz = chunk_sz * blk_sz

                if ctype == CHUNK_RAW:
                    remaining = data_sz
                    while remaining > 0:
                        buf = fin.read(min(remaining, 1024 * 1024))
                        if not buf:
                            raise RuntimeError(t("fsops.sparse_raw_truncated", path=sparse_path))
                        fout.write(buf)
                        remaining -= len(buf)
                elif ctype == CHUNK_FILL:
                    fill = fin.read(4) if data_sz >= 4 else b"\x00\x00\x00\x00"
                    fill = (fill + b"\x00" * 4)[:4]
                    remaining = out_sz
                    block = fill * 1024
                    while remaining > 0:
                        take = min(remaining, len(block))
                        fout.write(block[:take])
                        remaining -= take
                elif ctype == CHUNK_DONT_CARE:
                    fout.seek(out_sz, os.SEEK_CUR)
                else:  # CRC32 或其他：跳过数据
                    fin.seek(data_sz, os.SEEK_CUR)

            # 用零填充尾部空洞，保证文件长度 = total_blks * blk_sz
            expected = total_blks * blk_sz
            pos = fout.tell()
            if pos < expected:
                fout.write(b"\x00" * (expected - pos))
    return target


def to_sparse(raw_path: Path, dest_dir: Path) -> Path:
    """raw → sparse，输出到新文件名，不删 raw（D9）。"""
    from src.core import utils  # noqa: PLC0415

    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f"{raw_path.stem}.sparse.img"
    if target.exists():
        target = _unique(target)
    env.safe_engine_call(utils.call, ["img2simg", str(raw_path), str(target)])
    if not target.is_file():
        raise RuntimeError(t("fsops.img2simg_failed", path=raw_path))
    return target


def to_dat(raw_or_sparse: Path, dest_dir: Path, version: int = 4, prefix: Optional[str] = None) -> Path:
    """img → .new.dat，临时文件落 CACHE/tmp（D22：不用 utils.img2sdat）。"""
    from src.core import blockimgdiff, sparse_img  # noqa: PLC0415

    dest_dir.mkdir(parents=True, exist_ok=True)
    prefix = prefix or raw_or_sparse.stem
    temp_suffix = dest_dir / f".{prefix}.tmp"
    env.safe_engine_call(
        blockimgdiff.BlockImageDiff(
            sparse_img.SparseImage(str(raw_or_sparse), str(temp_suffix), "0"), None, version
        ).Compute,
        str(dest_dir / prefix),
    )
    produced = dest_dir / f"{prefix}.new.dat"
    if not produced.is_file():
        raise RuntimeError(t("fsops.img2sdat_failed", path=raw_or_sparse))
    return produced


def release(src: Path, dst: Path, overwrite: bool = False) -> Path:
    """原子释放：先写 dst 的临时兄弟，再 os.replace。目标已存在且未允许覆盖则抛 ReleaseSkipped。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and not overwrite:
        raise ReleaseSkipped(str(dst))
    partial = dst.with_name(f".{dst.name}.mio-part")
    if partial.exists():
        if partial.is_dir():
            shutil.rmtree(partial, ignore_errors=True)
        else:
            try:
                partial.unlink()
            except OSError:
                pass
    if src.is_dir():
        shutil.copytree(src, partial)
    else:
        shutil.copy2(src, partial)
    if dst.exists() and overwrite:
        try:
            if dst.is_dir():
                shutil.rmtree(dst, ignore_errors=True)
            else:
                dst.unlink()
        except OSError:
            pass
    os.replace(partial, dst)
    return dst


def release_tree(src_dir: Path, dst_dir: Path, overwrite: bool = False) -> List[Path]:
    """把目录下所有条目逐个释放到 dst_dir。"""
    produced: List[Path] = []
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in sorted(src_dir.iterdir()):
        produced.append(release(item, dst_dir / item.name, overwrite=overwrite))
    return produced


def relocate_if_outside(path: Path, output_root: Path) -> Optional[Path]:
    """D6：imgextractor 可能把产物写到 OUTPUT 的兄弟目录，搬回并返回新路径。"""
    try:
        path.resolve().relative_to(output_root.resolve())
        return None
    except (ValueError, OSError):
        pass
    if not path.exists():
        return None
    target = _unique(output_root / path.name)
    output_root.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(target))
    return target


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_zip(src: Path, dest_dir: Path) -> None:
    """zip 解压到 CACHE（GBK 兼容），不删除源。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src, "r") as archive:
        for info in archive.infolist():
            member = info.filename
            try:
                member = member.encode("cp437").decode("gbk")
            except (UnicodeEncodeError, UnicodeDecodeError):
                try:
                    member = member.encode("cp437").decode("utf-8")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            target = dest_dir / member
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as fin, open(target, "wb") as fout:
                shutil.copyfileobj(fin, fout, 1024 * 1024)

"""CLI 入口：argparse 子命令注册。

注意：必须先 env.bootstrap()（chdir + sys.path），再延迟导入各业务模块。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import env, i18n, language
from .config import CONFIG
from .i18n import t
from .report import Report


def _add_lang(parser: argparse.ArgumentParser, suppress: bool = False) -> None:
    """注册 -lang / --lang。

    子命令上使用 suppress=True，使「子命令后的 -lang」能覆盖「子命令前的 -lang」，
    而两者都没给时沿用主解析器的默认值。
    """
    kwargs = {"default": argparse.SUPPRESS} if suppress else {"default": None}
    parser.add_argument(
        "-lang", "--lang", metavar="LANG", help=t("cli.help.lang"), **kwargs
    )


def _add_common(parser: argparse.ArgumentParser, cache: bool = True) -> None:
    if cache:
        parser.add_argument("--cache", metavar="DIR", help=t("cli.help.cache_dir"))
    parser.add_argument("--json", action="store_true", help=t("cli.help.json"))
    parser.add_argument("--log-file", metavar="FILE", help=t("cli.help.log_file"))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-q", "--quiet", action="store_true", help=t("cli.help.quiet"))
    group.add_argument("-v", "--verbose", action="store_true", help=t("cli.help.verbose"))


def _add_cache_ctl(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--keep-cache", action="store_true", help=t("cli.help.keep_cache"))
    parser.add_argument("--clean-cache", action="store_true", help=t("cli.help.clean_cache"))
    parser.add_argument("--resume", dest="resume", action="store_true", help=t("cli.help.resume"))
    parser.add_argument("--no-resume", dest="resume", action="store_false",
                        help=t("cli.help.no_resume"))
    parser.set_defaults(resume=True)
    parser.add_argument("--min-free", type=float, default=None, metavar="GB",
                        help=t("cli.help.min_free"))


def build_parser() -> argparse.ArgumentParser:
    from . import buildinfo  # noqa: PLC0415

    parser = argparse.ArgumentParser(
        prog="mio-cli",
        description=t("cli.description"),
    )
    parser.add_argument(
        "--version", action="version",
        version=f"mio-cli {buildinfo.VERSION} ({buildinfo.BUILD_MODE})",
    )
    _add_lang(parser)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    # ---- unpack ----
    p_unpack = sub.add_parser("unpack", help=t("cli.cmd.unpack"))
    p_unpack.add_argument("input", help=t("cli.help.unpack.input"))
    p_unpack.add_argument("-o", "--output", metavar="DIR", help=t("cli.help.unpack.output"))
    p_unpack.add_argument("--format", metavar="FMT",
                          choices=["img", "new.dat.br", "new.dat.xz", "new.dat", "zst",
                                   "payload", "super", "update.app"],
                          help=t("cli.help.unpack.format"))
    p_unpack.add_argument("--partitions", metavar="P1,P2", help=t("cli.help.unpack.partitions"))
    p_unpack.add_argument("--all", action="store_true", help=t("cli.help.unpack.all"))
    p_unpack.add_argument("--list", action="store_true", help=t("cli.help.unpack.list"))
    p_unpack.add_argument("--patch-vbmeta", action="store_true",
                          help=t("cli.help.unpack.patch_vbmeta"))
    p_unpack.add_argument("--merge", action="store_true", help=t("cli.help.unpack.merge"))
    p_unpack.add_argument("--overwrite", action="store_true", help=t("cli.help.unpack.overwrite"))
    p_unpack.add_argument("--dry-run", action="store_true", help=t("cli.help.unpack.dry_run"))
    p_unpack.add_argument("--verify-input", action="store_true",
                          help=t("cli.help.unpack.verify_input"))
    p_unpack.add_argument("--jobs", type=int, default=None, help=t("cli.help.unpack.jobs"))
    _add_lang(p_unpack, suppress=True)
    _add_cache_ctl(p_unpack)
    _add_common(p_unpack)

    # ---- pack ----
    p_pack = sub.add_parser("pack", help=t("cli.cmd.pack"))
    p_pack.add_argument("project_dir", help=t("cli.help.pack.project_dir"))
    p_pack.add_argument("-o", "--output", metavar="DIR",
                        help=t("cli.help.pack.output"))
    p_pack.add_argument("--source-dir", metavar="DIR", help=t("cli.help.pack.source_dir"))
    p_pack.add_argument("--partitions", metavar="P1,P2", help=t("cli.help.pack.partitions"))
    p_pack.add_argument("--format", choices=["raw", "sparse", "br", "dat"], default="raw",
                        help=t("cli.help.pack.format"))
    p_pack.add_argument("--ext4-packer", choices=["make_ext4fs", "mke2fs+e2fsdroid"],
                        default="mke2fs+e2fsdroid", help=t("cli.help.pack.ext4_packer"))
    p_pack.add_argument("--ext4-size", choices=["auto", "origin"], default="auto",
                        help=t("cli.help.pack.ext4_size"))
    p_pack.add_argument("--erofs-compress", choices=["lz4", "lz4hc", "lzma", "deflate", "zstd"],
                        default="lz4hc", help=t("cli.help.pack.erofs_compress"))
    p_pack.add_argument("--erofs-level", type=int, default=8, choices=range(0, 21),
                        metavar="0-20", help=t("cli.help.pack.erofs_level"))
    p_pack.add_argument("--erofs-legacy-kernel", action="store_true",
                        help=t("cli.help.pack.erofs_legacy_kernel"))
    p_pack.add_argument("--erofs-uuid", metavar="UUID|auto|random", default=None,
                        help=t("cli.help.pack.erofs_uuid"))
    p_pack.add_argument("--mount-point", metavar="auto|name|/PATH", default=None,
                        help=t("cli.help.pack.mount_point"))
    p_pack.add_argument("--f2fs-readonly", action="store_true", help=t("cli.help.pack.f2fs_readonly"))
    p_pack.add_argument("--f2fs-compress", action="store_true", help=t("cli.help.pack.f2fs_compress"))
    p_pack.add_argument("--fs-from", choices=["ext", "f2fs", "erofs"], help=t("cli.help.pack.fs_from"))
    p_pack.add_argument("--fs-to", choices=["ext", "f2fs", "erofs"], help=t("cli.help.pack.fs_to"))
    p_pack.add_argument("--patch-vbmeta", action="store_true", help=t("cli.help.pack.patch_vbmeta"))
    p_pack.add_argument("--utc", type=int, default=None, help=t("cli.help.pack.utc"))
    p_pack.add_argument("--brotli-level", type=int, default=0, choices=range(0, 12),
                        metavar="0-11", help=t("cli.help.pack.brotli_level"))
    p_pack.add_argument("--overwrite", action="store_true", help=t("cli.help.pack.overwrite"))
    p_pack.add_argument("--dry-run", action="store_true", help=t("cli.help.pack.dry_run"))
    p_pack.add_argument("--jobs", type=int, default=None, help=t("cli.help.pack.jobs"))
    # super 动态分区
    p_pack.add_argument("--super-type", choices=["single", "ab", "virtual-ab"],
                        default=None, help=t("cli.help.pack.super_type"))
    p_pack.add_argument("--super-group", metavar="NAME", default=None,
                        help=t("cli.help.pack.super_group"))
    p_pack.add_argument("--super-size", type=int, default=None, metavar="BYTES",
                        help=t("cli.help.pack.super_size"))
    p_pack.add_argument("--super-sparse", action="store_true",
                        help=t("cli.help.pack.super_sparse"))
    p_pack.add_argument("--super-device", metavar="NAME", default=None,
                        help=t("cli.help.pack.super_device"))
    p_pack.add_argument("--force-super-info", action="store_true",
                        help=t("cli.help.pack.force_super_info"))
    _add_lang(p_pack, suppress=True)
    _add_cache_ctl(p_pack)
    _add_common(p_pack)

    # ---- list ----
    p_list = sub.add_parser("list", help=t("cli.cmd.list"))
    p_list.add_argument("project_dir", help=t("cli.help.list.project_dir"))
    p_list.add_argument("--mode", choices=["unpack", "repack"], default="unpack")
    p_list.add_argument("--format", metavar="FMT", help=t("cli.help.list.format"))
    _add_lang(p_list, suppress=True)
    _add_common(p_list, cache=False)

    # ---- info ----
    p_info = sub.add_parser("info", help=t("cli.cmd.info"))
    p_info.add_argument("file", help=t("cli.help.info.file"))
    _add_lang(p_info, suppress=True)
    _add_common(p_info, cache=False)

    # ---- check ----
    p_check = sub.add_parser("check", help=t("cli.cmd.check"))
    _add_lang(p_check, suppress=True)
    _add_common(p_check, cache=False)

    # ---- cache ----
    p_cache = sub.add_parser("cache", help=t("cli.cmd.cache"))
    _add_lang(p_cache, suppress=True)
    cache_sub = p_cache.add_subparsers(dest="cache_action", metavar="ACTION")
    c_list = cache_sub.add_parser("list", help=t("cli.help.cache.list"))
    c_list.add_argument("--sort", choices=["size", "time"], default="time")
    c_list.add_argument("--cache", metavar="DIR")
    c_list.add_argument("--json", action="store_true")
    _add_lang(c_list, suppress=True)
    c_info = cache_sub.add_parser("info", help=t("cli.help.cache.info"))
    c_info.add_argument("task_key")
    c_info.add_argument("--cache", metavar="DIR")
    c_info.add_argument("--json", action="store_true")
    _add_lang(c_info, suppress=True)
    c_path = cache_sub.add_parser("path", help=t("cli.help.cache.path"))
    c_path.add_argument("--cache", metavar="DIR")
    c_path.add_argument("--json", action="store_true")
    _add_lang(c_path, suppress=True)
    c_clean = cache_sub.add_parser("clean", help=t("cli.help.cache.clean"))
    c_clean.add_argument("--all", action="store_true", help=t("cli.help.cache.clean_all"))
    c_clean.add_argument("--taskKey", metavar="K", help=t("cli.help.cache.task_key"))
    c_clean.add_argument("--yes", action="store_true", help=t("cli.help.cache.yes"))
    c_clean.add_argument("--cache", metavar="DIR")
    c_clean.add_argument("--json", action="store_true")
    _add_lang(c_clean, suppress=True)
    c_gc = cache_sub.add_parser("gc", help=t("cli.help.cache.gc"))
    c_gc.add_argument("--ttl-days", type=int, default=None, help=t("cli.help.cache.ttl_days"))
    c_gc.add_argument("--quota-gb", type=float, default=None, help=t("cli.help.cache.quota_gb"))
    c_gc.add_argument("--yes", action="store_true", help=t("cli.help.cache.yes"))
    c_gc.add_argument("--cache", metavar="DIR")
    c_gc.add_argument("--json", action="store_true")
    _add_lang(c_gc, suppress=True)

    return parser


def _report(args: argparse.Namespace, command: str) -> Report:
    json_mode = bool(getattr(args, "json", False))
    quiet = bool(getattr(args, "quiet", False))
    verbose = not quiet
    report = Report(command, json_mode=json_mode, quiet=quiet, verbose=verbose)
    log_file = getattr(args, "log_file", None)
    if log_file:
        report.attach_logfile(log_file)
    return report


def _parse_partitions(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [item.strip() for item in value.split(",") if item.strip()]


def _cache_root_for(args: argparse.Namespace, default_parent: Path):
    from .cache import resolve_cache_root  # noqa: PLC0415

    return resolve_cache_root(getattr(args, "cache", None), default_parent)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # 预解析：只认 -lang/--lang，其余参数一律忽略。
    # 必须在 build_parser() 之前定下语言，否则 argparse 的 help 文本会按错误语言生成。
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("-lang", "--lang", default=None)
    known, _ = pre.parse_known_args(argv)
    explicit = known.lang
    if explicit and not language.route(explicit):
        available = i18n.available_languages() or language.SUPPORTED
        return Report("cli").fail_usage(
            i18n.t("cli.unknown_language", lang=explicit, supported=", ".join(available))
        )
    i18n.set_language(language.resolve(explicit))

    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        return 2

    # 记录用户启动目录后再 bootstrap（bootstrap 会 chdir 到 SOURCE_ROOT）
    env.ORIGINAL_CWD = Path.cwd()
    env.bootstrap()

    # dev 探针：确认实际加载的版本、模式与引擎
    from . import buildinfo  # noqa: PLC0415

    if buildinfo.DEBUG:
        print(f"[mio-cli] {buildinfo.describe()}", file=sys.stderr, flush=True)

    # --json 契约：stdout 只允许出现最终 JSON，引擎里的 print 全部重定向到 stderr
    if getattr(args, "json", False):
        sys.stdout = sys.stderr

    if args.command == "unpack":
        from .unpack import run_unpack  # noqa: PLC0415

        if getattr(args, "list", False):
            from .listing import run_list, run_list_image  # noqa: PLC0415

            report = _report(args, "list")
            input_path = env.resolve_user_path(args.input)
            # 单镜像：直接列出其内部分区（super/payload）；目录：按目录列举
            if input_path.is_file():
                return run_list_image(input_path, report)
            parent = input_path.parent if input_path.parent.exists() else env.ORIGINAL_CWD
            # 直接对输入所在目录列举
            return run_list(parent, report, mode="unpack", form=args.format)

        if getattr(args, "dry_run", False) and getattr(args, "clean_cache", False):
            return Report("unpack", json_mode=args.json).fail_usage(t("cli.err.dry_run_clean_cache"))

        report = _report(args, "unpack")
        input_path = env.resolve_user_path(args.input)
        output_dir = env.resolve_user_path(args.output) if args.output \
            else (env.ORIGINAL_CWD / input_path.stem).resolve()
        min_free = args.min_free if args.min_free is not None else CONFIG.min_free_bytes / 1024 ** 3
        return run_unpack(
            input_path=input_path,
            output_dir=output_dir,
            cache_arg=args.cache,
            report=report,
            partitions=_parse_partitions(args.partitions),
            all_parts=args.all,
            patch_vbmeta=args.patch_vbmeta,
            merge=args.merge,
            overwrite=args.overwrite,
            dry_run=args.dry_run,
            clean_cache=args.clean_cache,
            resume=args.resume,
            min_free_gb=min_free,
            verify_input=args.verify_input,
            jobs=args.jobs,
        )

    if args.command == "pack":
        from .pack import run_pack  # noqa: PLC0415

        if getattr(args, "dry_run", False) and getattr(args, "clean_cache", False):
            return Report("pack", json_mode=args.json).fail_usage(t("cli.err.dry_run_clean_cache"))

        report = _report(args, "pack")
        project_dir = env.resolve_user_path(args.project_dir)
        output_dir = env.resolve_user_path(args.output) if args.output else None
        source_dir = env.resolve_user_path(args.source_dir) if args.source_dir else None
        min_free = args.min_free if args.min_free is not None else CONFIG.min_free_bytes / 1024 ** 3
        return run_pack(
            project_dir=project_dir,
            output_dir=output_dir,
            cache_arg=args.cache,
            report=report,
            partitions=_parse_partitions(args.partitions),
            fmt=args.format,
            ext4_packer=args.ext4_packer,
            ext4_size=args.ext4_size,
            erofs_compress=args.erofs_compress,
            erofs_level=args.erofs_level,
            erofs_legacy=args.erofs_legacy_kernel,
            f2fs_readonly=args.f2fs_readonly,
            f2fs_compress=args.f2fs_compress,
            fs_from=args.fs_from,
            fs_to=args.fs_to,
            patch_vbmeta=args.patch_vbmeta,
            utc=args.utc,
            brotli_level=args.brotli_level,
            overwrite=args.overwrite,
            dry_run=args.dry_run,
            clean_cache=args.clean_cache,
            resume=args.resume,
            min_free_gb=min_free,
            source_dir=source_dir,
            jobs=args.jobs,
            super_type=args.super_type,
            super_group=args.super_group,
            super_size=args.super_size,
            super_sparse=args.super_sparse,
            super_device=args.super_device,
            erofs_uuid=args.erofs_uuid,
            mount_point=args.mount_point,
            force_super_info=args.force_super_info,
        )

    if args.command == "list":
        from .listing import run_list  # noqa: PLC0415

        report = _report(args, "list")
        return run_list(env.resolve_user_path(args.project_dir), report,
                        mode=args.mode, form=args.format)

    if args.command == "info":
        from .listing import run_info  # noqa: PLC0415

        report = _report(args, "info")
        return run_info(env.resolve_user_path(args.file), report)

    if args.command == "check":
        from .listing import run_check  # noqa: PLC0415

        report = _report(args, "check")
        return run_check(report)

    if args.command == "cache":
        return _run_cache(args)

    parser.print_help()
    return 2


def _run_cache(args: argparse.Namespace) -> int:
    from .cache import CacheManager  # noqa: PLC0415

    action = getattr(args, "cache_action", None)
    json_mode = bool(getattr(args, "json", False))
    report = Report("cache", json_mode=json_mode)
    default_parent = Path.cwd()
    root = _cache_root_for(args, default_parent)
    manager = CacheManager(root)

    if action in (None, "list"):
        rows = manager.list_entries()
        if getattr(args, "sort", "time") == "size":
            rows.sort(key=lambda r: r["bytes"], reverse=True)
        else:
            rows.sort(key=lambda r: r["mtime"], reverse=True)
        if not json_mode:
            print(t("cli.cache.root", root=root))
            print(f"{t('cli.cache.col_taskkey'):<40}{t('cli.cache.col_stage'):<12}"
                  f"{t('cli.cache.col_size'):>12}  {t('cli.cache.col_last_access')}")
            for row in rows:
                print(f"{row['taskKey']:<40}{str(row['stage']):<12}{row['bytes']:>12}  {row['lastAccess']}")
            if not rows:
                print(t("cli.cache.empty"))
        report.set("action", "list")
        report.set("root", str(root))
        report.set("entries", rows)
        return report.emit()

    if action == "path":
        if not json_mode:
            print(root)
        report.set("action", "path")
        report.set("root", str(root))
        return report.emit()

    if action == "info":
        from .cache import MANIFEST_NAME  # noqa: PLC0415
        import json  # noqa: PLC0415

        target = root / args.task_key / MANIFEST_NAME
        if not target.is_file():
            return report.fail_usage(t("cli.cache.entry_missing", key=args.task_key))
        try:
            manifest = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return report.fail_usage(t("cli.cache.manifest_unreadable", error=exc))
        if not json_mode:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        report.set("action", "info")
        report.set("taskKey", args.task_key)
        report.set("manifest", manifest)
        return report.emit()

    if action == "clean":
        if not getattr(args, "yes", False) and not json_mode:
            target_desc = args.taskKey or t("cli.cache.all")
            answer = input(t("cli.cache.confirm_clean", target=target_desc)).strip().lower()
            if answer not in ("y", "yes"):
                print(t("cli.cache.cancelled"))
                return 0
        removed = manager.clean(args.taskKey)
        if not json_mode:
            names = ", ".join(removed) if removed else t("cli.cache.none")
            print(t("cli.cache.cleaned", count=len(removed), names=names))
        report.set("action", "clean")
        report.set("removed", removed)
        return report.emit()

    if action == "gc":
        if not getattr(args, "yes", False) and not json_mode:
            answer = input(t("cli.cache.confirm_gc")).strip().lower()
            if answer not in ("y", "yes"):
                print(t("cli.cache.cancelled"))
                return 0
        quota = int(args.quota_gb * 1024 ** 3) if args.quota_gb is not None else None
        removed = manager.gc(ttl_days=args.ttl_days, quota_bytes=quota)
        if not json_mode:
            names = ", ".join(removed) if removed else t("cli.cache.none")
            print(t("cli.cache.gc_cleaned", count=len(removed), names=names))
        report.set("action", "gc")
        report.set("removed", removed)
        return report.emit()

    return report.fail_usage(t("cli.cache.unknown_action", action=action))


if __name__ == "__main__":
    sys.exit(main())

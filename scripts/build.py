"""MIO-CLI 统一构建与版本管理脚本。

用法：
    python build.py build [--mode release|dev] [--out DIR] [--no-zip] [--source DIR] [--clean]
    python build.py version [--set X.Y.Z | --bump major|minor|patch] [--json]

设计：
- 构建配置与版本号唯一来源为 build-config.json。
- release 与 dev 使用同一套构建流程，仅参数不同：
    release -> DEBUG=False，产物 out/<name>-<version>-<target>
    dev     -> DEBUG=True ，产物 out/<name>-<version>-dev-<target>
- 引擎源码（MIO-KITCHEN-SOURCE）只读引用，绝不复制回写、绝不修改。
- 产物只包含 mio_cli 依赖闭包内的引擎文件与外部二进制。
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent          # Cli/scripts
CLI_ROOT = HERE.parent                          # Cli
SRC_DIR = CLI_ROOT / "src"
CLI_PKG = SRC_DIR / "mio_cli"
CONFIG_PATH = HERE / "build-config.json"
SKILL_SRC = CLI_ROOT / "docs" / "skill" / "mio-cli"
SKILL_DEST = "skills"
LANG_SRC = SRC_DIR / "lang"

SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")

LAUNCHER = """@echo off
setlocal
set "CLI_DIR=%~dp0"
set "PYTHONPATH=%CLI_DIR%"
set "PYTHONDONTWRITEBYTECODE=1"

rem 依次尝试：MIO_PYTHON 环境变量 -> py 启动器 -> python
if defined MIO_PYTHON (
    set "PY=%MIO_PYTHON%"
    goto :run
)
where py >nul 2>nul
if not errorlevel 1 (
    set "PY=py -3"
    goto :run
)
where python >nul 2>nul
if not errorlevel 1 (
    set "PY=python"
    goto :run
)
echo [mio-cli] 未找到 Python 3，请安装 Python 3.10+ 或设置 MIO_PYTHON 环境变量指向 python.exe
exit /b 2

:run
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 (
    echo [mio-cli] Python 版本过低或无法执行，需要 3.10 及以上
    exit /b 2
)
%PY% -m mio_cli %*
exit /b %ERRORLEVEL%
"""


# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------

def load_config() -> Dict[str, Any]:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"无法读取构建配置 {CONFIG_PATH}: {exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"构建配置格式错误: {CONFIG_PATH}")
    return data


def save_config(config: Dict[str, Any]) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(config, fp, indent=4, ensure_ascii=False)
        fp.write("\n")


def cfg(config: Dict[str, Any], section: str, key: str, default: Any = None) -> Any:
    block = config.get(section)
    if isinstance(block, dict):
        return block.get(key, default)
    return default


def resolve_engine(config: Dict[str, Any], override: Optional[str]) -> Path:
    if override:
        return Path(override).expanduser().resolve()
    env_var = str(cfg(config, "engine", "sourceEnvVar", "MIO_SOURCE_PATH"))
    env_value = os.environ.get(env_var)
    if env_value:
        return Path(env_value).expanduser().resolve()
    configured = cfg(config, "engine", "sourcePath", "../MIO-KITCHEN-SOURCE")
    path = Path(str(configured)).expanduser()
    if not path.is_absolute():
        # sourcePath 相对仓库根（Cli/）解析
        path = CLI_ROOT / path
    return path.resolve()


# --------------------------------------------------------------------------
# 引擎依赖闭包（AST）
# --------------------------------------------------------------------------

def resolve_module(engine: Path, module: str) -> Optional[Path]:
    if not module.startswith("src"):
        return None
    rel = module.replace(".", os.sep)
    for cand in (engine / (rel + ".py"), engine / rel / "__init__.py"):
        if cand.is_file():
            return cand
    return None


def module_name_of(engine: Path, path: Path) -> str:
    try:
        rel = path.relative_to(engine)
    except ValueError:
        return ""
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def scan_src_imports(engine: Path, path: Path) -> List[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return []

    current = module_name_of(engine, path)
    if not current:
        found: List[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.extend(a.name for a in node.names if a.name.startswith("src"))
            elif isinstance(node, ast.ImportFrom) and not node.level:
                if node.module and node.module.startswith("src"):
                    found.append(node.module)
                    found.extend(f"{node.module}.{a.name}" for a in node.names)
        return found

    base_pkg = current if path.name == "__init__.py" else current.rsplit(".", 1)[0]

    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(a.name for a in node.names if a.name.startswith("src"))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                segments = base_pkg.split(".")
                if node.level - 1 > 0:
                    segments = segments[: -(node.level - 1)]
                if node.module:
                    segments = segments + node.module.split(".")
                resolved = ".".join(segments)
                if resolved.startswith("src"):
                    found.append(resolved)
                    found.extend(f"{resolved}.{a.name}" for a in node.names)
            elif node.module and node.module.startswith("src"):
                found.append(node.module)
                found.extend(f"{node.module}.{a.name}" for a in node.names)
    return found


def collect_engine_files(engine: Path) -> List[Path]:
    queue: List[str] = []
    for f in CLI_PKG.glob("*.py"):
        queue.extend(scan_src_imports(engine, f))

    seen: set[str] = set()
    files: Dict[Path, None] = {}
    while queue:
        module = queue.pop()
        if module in seen:
            continue
        seen.add(module)
        path = resolve_module(engine, module)
        if path is None:
            continue
        files[path] = None
        queue.extend(scan_src_imports(engine, path))

    extra = [engine / "src" / "__init__.py", engine / "src" / "core" / "__init__.py"]
    for parent in {p.parent for p in files}:
        candidate = parent / "__init__.py"
        if candidate.is_file():
            extra.append(candidate)
    for path in extra:
        if path.is_file():
            files[path] = None
    return sorted(files)


# --------------------------------------------------------------------------
# git 元数据（引擎仓库）
# --------------------------------------------------------------------------

def _git(engine: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args], cwd=str(engine),
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def engine_commit(engine: Path) -> str:
    if not (engine / ".git").exists():
        return "unknown"
    commit = _git(engine, "rev-parse", "--short", "HEAD")
    if not commit:
        return "unknown"
    dirty = _git(engine, "status", "--porcelain")
    return f"{commit}-dirty" if dirty else commit


def engine_tag(engine: Path) -> str:
    """引擎版本标识。

    引擎自身不带版本号，上游用 `NIGHTLY_BUILD_<n>` / `CI_BUILD_<n>` / `HUM_BUILD_<n>`
    这类 tag 标记构建点。取最近的 tag 作为版本标识，无 tag 时回退短 commit。
    """
    if not (engine / ".git").exists():
        return "unknown"
    tag = _git(engine, "describe", "--tags", "--always")
    return tag or "unknown"


# --------------------------------------------------------------------------
# 构建
# --------------------------------------------------------------------------

def _write_generated(target: Path, version: str, mode: str, debug: bool,
                     build_time: str, commit: str, tag: str) -> None:
    body = (
        '"""构建期自动生成，请勿手工修改。"""\n'
        f'VERSION = "{version}"\n'
        f'MODE = "{mode}"\n'
        f"DEBUG = {debug}\n"
        f'BUILD_TIME = "{build_time}"\n'
        f'ENGINE_COMMIT = "{commit}"\n'
        f'ENGINE_TAG = "{tag}"\n'
    )
    (target / "mio_cli" / "_version.py").write_text(body, encoding="utf-8", newline="\n")


def _copy_cli(target: Path) -> None:
    shutil.copytree(
        CLI_PKG, target / "mio_cli",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_version.py"),
    )


def _copy_engine(engine: Path, target: Path) -> Tuple[int, int]:
    files = collect_engine_files(engine)
    total = 0
    for src in files:
        rel = src.relative_to(engine)
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        total += dest.stat().st_size
    return len(files), total


def _copy_binaries(engine: Path, bin_subdir: str, binaries: List[str], target: Path) -> int:
    src_dir = engine / bin_subdir
    out_dir = target / bin_subdir
    out_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    missing: List[str] = []
    for name in binaries:
        src = src_dir / name
        if not src.is_file():
            missing.append(name)
            continue
        shutil.copy2(src, out_dir / name)
        total += src.stat().st_size
    if missing:
        print(f"  [警告] 缺少二进制: {', '.join(missing)}")
    return total


def _copy_skill(target: Path) -> int:
    """把 docs/skill/mio-cli 复制到产物的 skills/ 下；缺失时跳过，不中断构建。"""
    if not (SKILL_SRC / "SKILL.md").is_file():
        print(f"  [警告] 未找到 skill 源目录，跳过: {SKILL_SRC}")
        return 0
    dest = target / SKILL_DEST / SKILL_SRC.name
    shutil.copytree(SKILL_SRC, dest)
    return sum(p.stat().st_size for p in dest.rglob("*") if p.is_file())


def _copy_lang(target: Path) -> int:
    """把 src/lang 复制到产物的 lang/ 下；缺失时跳过，不中断构建。"""
    if not LANG_SRC.is_dir():
        print(f"  [警告] 未找到语言文件目录，跳过: {LANG_SRC}")
        return 0
    dest = target / "lang"
    shutil.copytree(LANG_SRC, dest)
    return sum(p.stat().st_size for p in dest.rglob("*") if p.is_file())


def _make_zip(folder: Path, out_zip: Path) -> None:
    if out_zip.exists():
        out_zip.unlink()
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(folder.parent))


def render_readme(version: str, mode: str) -> str:
    return f"""# mio-cli {version} ({mode})

MIO-KITCHEN 的非破坏性 CLI 解压包工具，仅提供 **unpack** 与 **pack** 能力。
无 GUI、无 Qt 依赖、不删除任何用户文件。

## 环境要求

- Windows x64
- Python 3.10 及以上（需自行安装）
- 安装依赖：

```bat
python -m pip install -r requirements.txt
```

如 Python 不在 PATH 中，可设置环境变量：

```bat
set MIO_PYTHON=C:\\Path\\To\\python.exe
```

## 快速开始

```bat
rem 检查运行环境与外部二进制
mio-cli.cmd check

rem 查看镜像信息
mio-cli.cmd info D:\\rom\\boot.img

rem 解包（产物默认释放到 .\\<输入基名>）
mio-cli.cmd unpack D:\\rom\\boot.img -o D:\\out\\boot

rem 解包前预览计划，不写盘
mio-cli.cmd unpack D:\\rom\\super.img.zst -o D:\\out\\super --dry-run

rem 打包（需指定原始镜像目录用于 boot/vbmeta 等）
mio-cli.cmd pack D:\\out\\boot --partitions boot --source-dir D:\\rom
```

## 指令一览

| 命令 | 说明 |
| --- | --- |
| `unpack <input>` | 解包 ROM 包或镜像 |
| `pack <project>` | 将解包项目重新打包 |
| `list <project> --mode unpack\\|repack` | 列出可解/可打包分区 |
| `info <file>` | 查看单文件类型与大小 |
| `check` | 检查二进制与运行环境 |
| `cache list\\|info\\|path\\|clean\\|gc` | 缓存管理 |

通用选项：`--json`（结构化输出）、`--cache DIR`、`--overwrite`、`--clean-cache`、`-q`、`-v`。

## 支持的格式

- 容器：zip / tar / gzip / ozip / kdz / dz / ofp / ops / pac / NTPI
- 镜像：boot / vendor_boot / dtbo / ext4 / erofs / f2fs / romfs / super / payload / logo / splash / gpt / amlogic
- 压缩：zst / br / xz

> 注：`cpb` 格式需要编译 C 扩展，发行包未包含该扩展。

## 三区模型

- **INPUT**：输入文件只读，全程不改写。
- **CACHE**：中间产物目录，默认位于输入同级 `.tmp`，可用 `--cache` 指定。
- **OUTPUT**：最终产物，经原子释放写入。

## 退出码

- `0` 成功（含按策略跳过，如 vbmeta 默认不改）
- `1` 存在错误
- `2` 参数或审查未通过（未写入任何文件）

## 目录结构

```
mio-cli.cmd            启动器
mio-cli.json           默认配置
requirements.txt       运行依赖
LICENSE                许可证全文（AGPL-3.0-only）
BUILD-INFO.json        构建元数据
lang/                  语言文件（en.json / zh-CN.json）
bin/Windows/AMD64/     外部二进制工具
skills/mio-cli/        智能体使用 skill（SKILL.md + references/）
mio_cli/               CLI 源码
src/                   引擎源码（仅打包所需模块）
```

## 许可证

本项目以 **AGPL-3.0-only** 发布，全文见 `LICENSE`。

引擎依赖 MIO-KITCHEN-SOURCE 同样以 AGPL-3.0 发布，本工具将其作为只读外部依赖使用。
"""


def do_build(config: Dict[str, Any], args: argparse.Namespace) -> int:
    if os.name != "nt":
        print("当前构建脚本仅面向 Windows x64")
        return 1

    engine = resolve_engine(config, args.source)
    bin_subdir = str(cfg(config, "engine", "binSubdir", "bin/Windows/AMD64"))
    version = str(cfg(config, "product", "version", "0.0.0"))
    name = str(cfg(config, "product", "name", "mio-cli"))
    target_platform = str(cfg(config, "product", "target", "win64"))
    mode = args.mode
    debug = mode == "dev"

    # ---- 前置校验 ----
    if not engine.is_dir():
        print(f"找不到引擎目录: {engine}")
        return 1
    if not (engine / "src" / "core" / "utils.py").is_file():
        print(f"引擎目录结构异常（缺少 src/core/utils.py）: {engine}")
        return 1
    if not (engine / bin_subdir).is_dir():
        print(f"找不到二进制目录: {engine / bin_subdir}")
        return 1

    # dev 模式追加 -dev；若版本号已带预发布后缀（如 0.3.2-a），不再重复追加
    suffix = ""
    if mode == "dev" and "-" not in version:
        suffix = "-dev"
    dist_name = f"{name}-{version}{suffix}-{target_platform}"

    out_root = Path(args.out) if args.out else (CLI_ROOT / str(cfg(config, "build", "outputDir", "out")))
    out_root = out_root.expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    target = out_root / dist_name
    if args.clean and target.exists():
        shutil.rmtree(target)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)

    print(f"构建 {dist_name} ({mode}) -> {target}")

    build_time = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())
    commit = engine_commit(engine)
    tag = engine_tag(engine)

    _copy_cli(target)
    _write_generated(target, version, mode, debug, build_time, commit, tag)

    lang_size = _copy_lang(target)
    if lang_size:
        print(f"  语言文件: {lang_size / 1024:.0f} KB")

    count, size = _copy_engine(engine, target)
    print(f"  引擎模块: {count} 个文件, {size / 1024:.0f} KB")

    binaries = list(cfg(config, "environment", "binaries", []) or [])
    bin_size = _copy_binaries(engine, bin_subdir, binaries, target)
    print(f"  外部二进制: {bin_size / 1024 / 1024:.1f} MB")

    skill_size = _copy_skill(target)
    if skill_size:
        print(f"  skill: {skill_size / 1024:.0f} KB")

    (target / "mio-cli.cmd").write_text(LAUNCHER, encoding="utf-8", newline="\r\n")
    shutil.copy2(SRC_DIR / "mio-cli.json", target / "mio-cli.json")

    requirements = list(cfg(config, "environment", "requirements", []) or [])
    (target / "requirements.txt").write_text(
        "\n".join(requirements) + "\n", encoding="utf-8", newline="\n"
    )
    (target / "README.md").write_text(
        render_readme(version, mode), encoding="utf-8", newline="\n"
    )
    # AGPL-3.0 要求随分发附带许可证全文
    license_src = CLI_ROOT / "LICENSE"
    if license_src.is_file():
        shutil.copy2(license_src, target / "LICENSE")

    build_info = {
        "product": name,
        "version": version,
        "mode": mode,
        "debug": debug,
        "target": target_platform,
        "buildTime": build_time,
        "enginePath": str(engine),
        "engineTag": tag,
        "engineCommit": commit,
    }
    (target / "BUILD-INFO.json").write_text(
        json.dumps(build_info, indent=4, ensure_ascii=False) + "\n",
        encoding="utf-8", newline="\n",
    )

    make_zip = bool(cfg(config, "build", "makeZip", True)) and not args.no_zip
    if make_zip:
        archive = out_root / f"{dist_name}.zip"
        _make_zip(target, archive)
        print(f"  压缩包: {archive} ({archive.stat().st_size / 1024 / 1024:.1f} MB)")

    total = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
    print(f"完成，共 {total / 1024 / 1024:.1f} MB")
    return 0


# --------------------------------------------------------------------------
# 版本管理
# --------------------------------------------------------------------------

def _parse_version(value: str) -> Tuple[int, int, int]:
    """解析 SemVer 的 major.minor.patch；预发布后缀与构建元数据不参与自增。"""
    match = SEMVER_RE.match(value)
    if not match:
        raise ValueError(f"版本号必须是 SemVer 形式（如 0.3.2 或 0.3.2-a）: {value}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _normalize_version(value: str) -> str:
    """规范化并校验 SemVer（保留预发布后缀）。"""
    match = SEMVER_RE.match(value)
    if not match:
        raise ValueError(f"版本号必须是 SemVer 形式（如 0.3.2 或 0.3.2-a）: {value}")
    major, minor, patch, pre = match.group(1), match.group(2), match.group(3), match.group(4)
    return f"{int(major)}.{int(minor)}.{int(patch)}" + (f"-{pre}" if pre else "")


def do_version(config: Dict[str, Any], args: argparse.Namespace) -> int:
    current = str(cfg(config, "product", "version", "0.0.0"))

    if args.set is not None and args.bump is not None:
        print("--set 与 --bump 不能同时使用")
        return 2

    if args.set is None and args.bump is None:
        if args.json:
            print(json.dumps({"version": current}, ensure_ascii=False))
        else:
            print(current)
        return 0

    if args.set is not None:
        try:
            new_version = _normalize_version(args.set)
        except ValueError as exc:
            print(str(exc))
            return 2
    else:
        try:
            major, minor, patch = _parse_version(current)
        except ValueError as exc:
            print(f"当前版本号无法自增: {exc}")
            return 2
        if args.bump == "major":
            major, minor, patch = major + 1, 0, 0
        elif args.bump == "minor":
            minor, patch = minor + 1, 0
        else:
            patch += 1
        # 自增会丢弃预发布后缀：0.3.2-a --bump patch -> 0.3.3
        new_version = f"{major}.{minor}.{patch}"

    product = config.setdefault("product", {})
    product["version"] = new_version
    save_config(config)

    if args.json:
        print(json.dumps({"previous": current, "version": new_version}, ensure_ascii=False))
    else:
        print(f"{current} -> {new_version}")
    return 0


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="build.py",
        description="MIO-CLI 统一构建与版本管理脚本",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p_build = sub.add_parser("build", help="构建 release 或 dev 产物")
    p_build.add_argument("--mode", choices=["release", "dev"], default="release",
                         help="构建模式（默认 release）")
    p_build.add_argument("--out", metavar="DIR", help="输出根目录（默认取配置 outputDir）")
    p_build.add_argument("--no-zip", action="store_true", help="不生成 zip")
    p_build.add_argument("--source", metavar="DIR", help="覆盖引擎源码路径")
    p_build.add_argument("--clean", action="store_true", help="构建前清理目标目录")

    p_ver = sub.add_parser("version", help="查看或修改版本号")
    p_ver.add_argument("--set", metavar="X.Y.Z", help="设置版本号")
    p_ver.add_argument("--bump", choices=["major", "minor", "patch"], help="自增版本号")
    p_ver.add_argument("--json", action="store_true", help="结构化输出")

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2

    config = load_config()
    if args.command == "build":
        return do_build(config, args)
    if args.command == "version":
        return do_version(config, args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())

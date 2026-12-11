"""环境引导。

关键点（来自审计结论）：
- Windows 下 src/core/utils.py 用 getcwd() 作为 prog_path，tool_bin 依赖它，
  因此必须先 chdir 到 MIO-KITCHEN-SOURCE 根目录，再 import src.core.*。
- src/core 内有 7 处 sys.exit/exit()，所有调用必须经 safe_engine_call 转成异常。
- tempfile.tempdir 必须重定向到缓存盘，避免 blockimgdiff 等把临时文件写到系统盘。
"""
from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, TypeVar

T = TypeVar("T")

def _detect_source_root() -> Path:
    """识别引擎根目录（bin/ 与 src/ 的共同父目录）。

    产物布局：<dist>/mio_cli/env.py + <dist>/src/core/utils.py + <dist>/bin/...
    源码树布局：<Cli>/src/mio_cli/env.py，引擎路径由 build-config.json 解析
                （支持 MIO_SOURCE_PATH 环境变量覆盖）。
    """
    from .buildinfo import CLI_ROOT, resolve_engine_path  # noqa: PLC0415

    if (CLI_ROOT / "src" / "core" / "utils.py").is_file():
        return CLI_ROOT
    return resolve_engine_path()


SOURCE_ROOT: Path = _detect_source_root()
# PKG_PARENT：包含 mio_cli 包的目录（源码树为 <Cli>/src，产物布局为 <dist>）
PKG_PARENT: Path = Path(__file__).resolve().parents[1]
CLI_ROOT: Path = PKG_PARENT.parent if PKG_PARENT.name == "src" else PKG_PARENT
CLI_HOME: Path = CLI_ROOT.parent

_ready = False
# 真实 stdout。--json 模式下 sys.stdout 会被重定向到 stderr，
# 但最终 JSON 必须写到真实 stdout，因此在这里留一份引用。
REAL_STDOUT = sys.stdout
# 用户在启动 CLI 时所在的目录。bootstrap() 会 chdir 到 SOURCE_ROOT，
# 因此所有用户传入的相对路径必须基于此目录解析。
ORIGINAL_CWD: Path = Path.cwd()


class EngineExit(RuntimeError):
    """封装 src/core 内部的 sys.exit，便于上层记为 failed 而不是直接退出。"""

    def __init__(self, code: Any) -> None:
        super().__init__(f"engine exited with code {code!r}")
        self.code = code


def bootstrap() -> None:
    """幂等引导：chdir + sys.path + 依赖检查。"""
    global _ready
    if _ready:
        return
    if not SOURCE_ROOT.is_dir():
        from .i18n import t  # noqa: PLC0415 - 避免模块级循环导入

        raise SystemExit(t("env.engine_missing", path=SOURCE_ROOT))
    os.chdir(SOURCE_ROOT)
    if str(SOURCE_ROOT) not in sys.path:
        sys.path.insert(0, str(SOURCE_ROOT))
    # PKG_PARENT 是包含 mio_cli 包的目录（源码树 Cli/src，产物布局 <dist>）
    if str(PKG_PARENT) not in sys.path:
        sys.path.insert(0, str(PKG_PARENT))
    # 预热导入：Windows 下 utils.prog_path = getcwd()，tool_bin 依赖导入时的 cwd。
    # 必须在 chdir(SOURCE_ROOT) 后、任何 chdir_context 之前完成，否则 tool_bin
    # 会被算成某个临时构建目录下的 bin/，导致 magiskboot 等全部找不到。
    import src.core.utils  # noqa: F401,PLC0415
    _ready = True


def set_tempdir(path: Path) -> None:
    """把 tempfile 的落点固定到缓存目录（D21/D22）。"""
    path.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(path)


def resolve_user_path(value: str | os.PathLike[str]) -> Path:
    """基于用户启动目录解析相对路径（bootstrap 后 cwd 已变）。"""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = ORIGINAL_CWD / path
    return path.resolve()


@contextlib.contextmanager
def chdir_context(path: Path | str):
    """包裹含 os.chdir 的引擎函数，异常也恢复 cwd（D19/D20）。"""
    previous = os.getcwd()
    os.chdir(str(path))
    try:
        yield
    finally:
        os.chdir(previous)


class _LineFilter:
    """按子串过滤 stdout 的代理流，其余接口原样转发。"""

    def __init__(self, stream: Any, needles: tuple[str, ...]) -> None:
        self._stream = stream
        self._needles = needles
        self._buf = ""

    def write(self, data: str) -> int:
        self._buf += data
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if not any(needle in line for needle in self._needles):
                self._stream.write(line + "\n")
        return len(data)

    def __getattr__(self, item: str) -> Any:
        return getattr(self._stream, item)

    def flush(self) -> None:
        if self._buf:
            if not any(needle in self._buf for needle in self._needles):
                self._stream.write(self._buf)
            self._buf = ""
        self._stream.flush()


@contextlib.contextmanager
def suppress_lines(*needles: str):
    """临时过滤 stdout 中包含指定子串的行。

    用于屏蔽引擎里无条件的诊断 print（如 lpunpack 在 finally 里打印的
    "Cannot get info of this super image"），引擎只读无法修改。
    """
    if not needles:
        yield
        return
    previous = sys.stdout
    sys.stdout = _LineFilter(previous, needles)  # type: ignore[assignment]
    try:
        yield
    finally:
        sys.stdout.flush()
        sys.stdout = previous


def safe_engine_call(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """调用 src/core 引擎函数；把 sys.exit 转成 EngineExit（D2/D3/D16/D17/D18）。"""
    try:
        return fn(*args, **kwargs)
    except SystemExit as exc:  # noqa: PERF203 - 引擎内部主动退出
        raise EngineExit(exc.code) from None


def ensure_binaries() -> list[str]:
    """返回缺失的二进制文件名列表。"""
    bootstrap()
    from src.core import utils  # noqa: PLC0415 - 必须在 chdir 之后导入

    required = [
        "brotli", "busybox", "dtc", "e2fsdroid", "extract.erofs", "img2simg",
        "imgkit", "lpmake", "magiskboot", "make_ext4fs", "mke2fs", "mkfs.erofs",
        "zstd", "afptool",
    ]
    if os.name == "nt":
        candidates = [f"{name}.exe" for name in required]
    else:
        candidates = list(required)
    bin_dir = Path(utils.tool_bin)
    missing = []
    for name in candidates:
        if not (bin_dir / name).is_file():
            missing.append(name)
    return missing

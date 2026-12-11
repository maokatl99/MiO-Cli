"""缓存系统。

设计要点（对应方案文档「缓存系统设计」章节）：
- 三区隔离：INPUT 只读、CACHE 可写、OUTPUT 承载产物。
- taskKey = <sanitized_stem>-<fp8>，fp8 = sha256(abspath|size|mtime_ns)[:8]。
- manifest.json 记录阶段状态机与步骤状态，支持续跑与复用。
- 任务锁 + 全局锁；stale 自动接管。
- 三重护栏：位于 cacheRoot 内 + manifest.owner == "mio-cli" + 索引已登记。
- 回收只允许 --clean-cache / cache clean / cache gc 触发。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import env
from .config import CONFIG

OWNER = "mio-cli"
INDEX_NAME = ".mio-cache.json"
GLOBAL_LOCK_NAME = ".mio-cache.lock"
MANIFEST_NAME = "manifest.json"
TASK_LOCK_NAME = ".lock"
STAGE_ORDER = ["created", "inspected", "staged", "extracted", "released", "verified"]


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _sanitize(name: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z._-]+", "_", name).strip("._")
    return cleaned or "task"


def fingerprint(path: Path) -> str:
    """指纹。

    文件：abspath|size|mtime_ns —— 输入变化即失效，符合"输入只读、按内容寻址"语义。
    目录（pack 的项目目录）：只用 abspath —— 目录 mtime 会随任何写入变化，
    若纳入指纹则每次打包都会产生新 taskKey，缓存目录无限堆积且永不命中。
    """
    if path.is_dir():
        raw = f"{path.resolve()}|dir".encode("utf-8")
    else:
        stat = path.stat()
        raw = f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:8]


def task_key(path: Path) -> str:
    stem = _sanitize(path.stem or path.name)
    return f"{stem}-{fingerprint(path)}"


def fallback_cache_root() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "mio-cli" / "cache"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "mio-cli"


def resolve_cache_root(cli_arg: Optional[str], default_parent: Path,
                       create: bool = True) -> Path:
    """5 级优先级：--cache > MIO_CACHE_DIR > config.cacheDir > 默认 .tmp > 兜底。

    create=False 时只解析路径，不创建目录（用于 --dry-run）。
    """
    candidate: Optional[Path] = None
    if cli_arg:
        candidate = Path(cli_arg)
    elif CONFIG.cache_dir:
        candidate = Path(CONFIG.cache_dir)
    else:
        candidate = default_parent / ".tmp"

    candidate = candidate.expanduser()
    if not candidate.is_absolute():
        # bootstrap 已 chdir 到 SOURCE_ROOT，用户相对路径必须基于启动目录解析，
        # 否则 --cache 会落到引擎目录下，越界审查随之失效。
        candidate = env.ORIGINAL_CWD / candidate
    candidate = candidate.resolve()
    if not create:
        return candidate
    # 路径已存在但不是目录：原样返回，交给三区审查拒绝（避免静默回退到兜底目录）
    if candidate.exists() and not candidate.is_dir():
        return candidate
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / ".mio-write-test"
        probe.write_bytes(b"")
        probe.unlink()
        return candidate
    except OSError:
        fallback = fallback_cache_root()
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _dir_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path, onerror=lambda _e: None):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes  # noqa: PLC0415

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
            return False
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class CacheLock:
    """任务锁 / 全局锁。stale 时自动接管。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.acquired = False
        self.stale_taken_over = False

    def _payload(self) -> bytes:
        import platform  # noqa: PLC0415

        data = {
            "pid": os.getpid(),
            "started_at": _now_iso(),
            "argv": os.sys.argv[:8],
            "host": platform.node(),
        }
        return json.dumps(data, ensure_ascii=False).encode("utf-8")

    def _holder(self) -> Optional[Dict[str, Any]]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def is_stale(self) -> bool:
        holder = self._holder()
        if not holder:
            return True
        return not _pid_alive(int(holder.get("pid") or 0))

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if self.is_stale():
                try:
                    self.path.unlink()
                except OSError:
                    return False
                self.stale_taken_over = True
                return self.acquire()
            return False
        with os.fdopen(fd, "wb") as fp:
            fp.write(self._payload())
        self.acquired = True
        return True

    def release(self) -> None:
        if not self.acquired:
            return
        try:
            self.path.unlink()
        except OSError:
            pass
        self.acquired = False


class CacheIndex:
    """全局索引 .mio-cache.json。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.path = root / INDEX_NAME
        self.data: Dict[str, Any] = {"version": 1, "owner": OWNER, "entries": {}}
        self.load()

    def load(self) -> None:
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(loaded, dict) and isinstance(loaded.get("entries"), dict):
            self.data = loaded
            self.data.setdefault("version", 1)
            self.data.setdefault("owner", OWNER)

    def save(self) -> None:
        try:
            tmp = self.path.with_suffix(".json.part")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def register(self, key: str, manifest: Dict[str, Any]) -> None:
        self.data.setdefault("entries", {})[key] = {
            "task": manifest.get("task"),
            "input": (manifest.get("input") or {}).get("path"),
            "output": manifest.get("output"),
            "stage": manifest.get("stage"),
            "bytes": manifest.get("bytes", 0),
            "created_at": manifest.get("created_at"),
            "last_access": manifest.get("last_access"),
            "owner": OWNER,
        }
        self.save()

    def update(self, key: str, **fields: Any) -> None:
        entry = self.data.setdefault("entries", {}).setdefault(key, {})
        entry.update(fields)
        entry["owner"] = OWNER
        self.save()

    def unregister(self, key: str) -> None:
        if self.data.get("entries", {}).pop(key, None) is not None:
            self.save()

    def keys(self) -> List[str]:
        return list(self.data.get("entries", {}).keys())

    def registered(self, key: str) -> bool:
        return key in self.data.get("entries", {})


class CacheEntry:
    """单个任务缓存目录。"""

    def __init__(self, root: Path, key: str) -> None:
        self.root = root
        self.key = key
        self.path = root / key
        self.manifest_path = self.path / MANIFEST_NAME
        self.lock = CacheLock(self.path / TASK_LOCK_NAME)
        self.manifest: Dict[str, Any] = {}

    # ---- 目录 ----
    @property
    def originals(self) -> Path:
        return self.path / "originals"

    @property
    def tmp(self) -> Path:
        return self.path / "tmp"

    @property
    def work(self) -> Path:
        return self.path / "work"

    @property
    def extract(self) -> Path:
        return self.path / "extract"

    @property
    def release_dir(self) -> Path:
        return self.path / "release"

    def exists(self) -> bool:
        return self.manifest_path.is_file()

    def ensure_dirs(self) -> None:
        for sub in (self.originals, self.tmp, self.work, self.extract, self.release_dir):
            sub.mkdir(parents=True, exist_ok=True)

    # ---- manifest ----
    def load(self) -> Dict[str, Any]:
        try:
            loaded = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.manifest = loaded
        except (OSError, ValueError):
            self.manifest = {}
        return self.manifest

    def save(self) -> None:
        self.manifest["updated_at"] = _now_iso()
        self.manifest["last_access"] = _now_iso()
        self.manifest["bytes"] = _dir_size(self.path)
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.manifest_path.with_suffix(".json.part")
        tmp.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.manifest_path)

    def init_manifest(self, task: str, input_path: Path, output: Path) -> Dict[str, Any]:
        stat = input_path.stat()
        self.manifest = {
            "version": 1,
            "task": task,
            "owner": OWNER,
            "input": {
                "path": str(input_path.resolve()),
                "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns,
                "sha256": None,
            },
            "fingerprint": fingerprint(input_path),
            "stage": "created",
            "steps": {},
            "artifacts": [],
            "output": str(output.resolve()) if output else None,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "last_access": _now_iso(),
        }
        return self.manifest

    def stage_set(self, stage: str) -> None:
        current = self.manifest.get("stage")
        if stage in STAGE_ORDER and current in STAGE_ORDER:
            if STAGE_ORDER.index(stage) < STAGE_ORDER.index(current):
                return
        self.manifest["stage"] = stage

    def step_set(self, step: str, status: str) -> None:
        self.manifest.setdefault("steps", {})[step] = status

    def step_done(self, step: str) -> bool:
        return (self.manifest.get("steps") or {}).get(step) == "done"

    def add_artifacts(self, artifacts: Iterable[Dict[str, Any]]) -> None:
        existing = self.manifest.setdefault("artifacts", [])
        seen = {a.get("path") for a in existing}
        for item in artifacts:
            if item.get("path") not in seen:
                existing.append(item)


class CacheManager:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.index = CacheIndex(root)

    # ---- 打开/创建 ----
    def open(self, input_path: Path, task: str, output: Path) -> CacheEntry:
        entry = CacheEntry(self.root, task_key(input_path))
        entry.ensure_dirs()
        if entry.exists():
            entry.load()
        else:
            entry.init_manifest(task, input_path, output)
            entry.save()
        self.index.register(entry.key, entry.manifest)
        return entry

    # ---- 回收 ----
    def guard_delete(self, path: Path) -> bool:
        """三重护栏：在 root 内 + owner 正确 + 索引已登记。"""
        try:
            resolved = path.resolve()
            if resolved.parent != self.root.resolve():
                return False
        except OSError:
            return False
        manifest_path = resolved / MANIFEST_NAME
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if manifest.get("owner") != OWNER:
            return False
        return self.index.registered(resolved.name)

    def clean(self, key: Optional[str] = None) -> List[str]:
        removed: List[str] = []
        targets = [key] if key else self.index.keys()
        for name in targets:
            path = self.root / name
            if not path.is_dir():
                continue
            if not self.guard_delete(path):
                continue
            lock = CacheLock(path / TASK_LOCK_NAME)
            if lock.path.exists() and not lock.is_stale():
                continue
            try:
                shutil.rmtree(path)
            except OSError:
                continue
            self.index.unregister(name)
            removed.append(name)
        return removed

    def gc(self, ttl_days: Optional[int] = None, quota_bytes: Optional[int] = None) -> List[str]:
        ttl = CONFIG.cache_ttl_days if ttl_days is None else ttl_days
        quota = CONFIG.cache_quota_bytes if quota_bytes is None else quota_bytes
        now = time.time()
        removed: List[str] = []

        def entries_sorted():
            rows = []
            for name in self.index.keys():
                path = self.root / name
                if not path.is_dir():
                    continue
                manifest = {}
                try:
                    manifest = json.loads((path / MANIFEST_NAME).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                rows.append((mtime, name, manifest))
            rows.sort(key=lambda row: row[0])
            return rows

        # TTL
        for mtime, name, _manifest in entries_sorted():
            if ttl <= 0:
                break
            if now - mtime > ttl * 86400:
                removed.extend(self.clean(name))

        # 配额 LRU
        rows = entries_sorted()
        total = sum(_dir_size(self.root / name) for _m, name, _mf in rows)
        for _mtime, name, _manifest in rows:
            if total <= quota:
                break
            size = _dir_size(self.root / name)
            cleaned = self.clean(name)
            if cleaned:
                total -= size
                removed.extend(cleaned)
        return removed

    def list_entries(self) -> List[Dict[str, Any]]:
        rows = []
        for name in self.index.keys():
            path = self.root / name
            if not path.is_dir():
                continue
            manifest = {}
            try:
                manifest = json.loads((path / MANIFEST_NAME).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0
            rows.append({
                "taskKey": name,
                "task": manifest.get("task"),
                "input": (manifest.get("input") or {}).get("path"),
                "stage": manifest.get("stage"),
                "bytes": _dir_size(path),
                "lastAccess": manifest.get("last_access"),
                "mtime": mtime,
                "owned": manifest.get("owner") == OWNER and self.index.registered(name),
            })
        return rows

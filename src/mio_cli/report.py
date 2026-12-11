"""统一输出：人类可读日志 + --json 结构化结果。

约定：
- 文本模式：日志写 stdout，末尾打印摘要。
- --json 模式：日志全部写 stderr，stdout 只输出单个 JSON 对象。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from typing import Any, Dict, List

from .env import REAL_STDOUT
from .i18n import t

PREFIX = {
    "info": "[INFO]",
    "warn": "[WARN]",
    "error": "[ERROR]",
    "skip": "[SKIP]",
    "copy": "[COPY]",
    "cache": "[CACHE]",
    "dry": "[DRY]",
    "ok": "[OK]",
}


class Report:
    def __init__(self, command: str, json_mode: bool = False, quiet: bool = False,
                 verbose: bool = True) -> None:
        self.command = command
        self.json_mode = json_mode
        self.quiet = quiet
        self.verbose = verbose
        self.result: Dict[str, Any] = {
            "command": command,
            "ok": True,
            "errors": [],
            "warnings": [],
            "skipped": [],
        }
        self._log_file = None

    # ---------- 日志 ----------
    def _stream(self):
        return sys.stderr if self.json_mode else sys.stdout

    def _emit(self, level: str, message: str) -> None:
        line = f"{PREFIX.get(level, '[INFO]')} {message}"
        if self.quiet and level in ("info", "copy", "cache", "ok"):
            self._write_logfile(line)
            return
        if not self.verbose and level == "info":
            self._write_logfile(line)
            return
        print(line, file=self._stream(), flush=True)
        self._write_logfile(line)

    def info(self, message: str) -> None:
        self._emit("info", message)

    def ok(self, message: str) -> None:
        self._emit("ok", message)

    def warn(self, message: str) -> None:
        self.result["warnings"].append(message)
        self._emit("warn", message)

    def error(self, message: str) -> None:
        self.result["errors"].append(message)
        self.result["ok"] = False
        self._emit("error", message)

    def skip(self, message: str) -> None:
        self.result["skipped"].append(message)
        self._emit("skip", message)

    def copy(self, message: str) -> None:
        self._emit("copy", message)

    def cache(self, message: str) -> None:
        self._emit("cache", message)

    def dry(self, message: str) -> None:
        self._emit("dry", message)

    # ---------- 日志文件 ----------
    def attach_logfile(self, path: str) -> None:
        try:
            self._log_file = open(path, "a", encoding="utf-8", newline="\n")
        except OSError as exc:
            self.warn(t("report.logfile_failed", path=path, error=exc))

    def _write_logfile(self, line: str) -> None:
        if self._log_file is None:
            return
        try:
            stamp = datetime.now().strftime("%H:%M:%S")
            self._log_file.write(f"{stamp} {line}\n")
            self._log_file.flush()
        except OSError:
            pass

    def close(self) -> None:
        if self._log_file is not None:
            try:
                self._log_file.close()
            finally:
                self._log_file = None

    # ---------- 结果 ----------
    def set(self, key: str, value: Any) -> None:
        self.result[key] = value

    def extend(self, key: str, values: List[Any]) -> None:
        self.result.setdefault(key, [])
        if isinstance(self.result[key], list):
            self.result[key].extend(values)
        else:
            self.result[key] = values

    def emit(self) -> int:
        """输出最终结果并返回退出码。

        只有 errors 才算失败；skipped（如 vbmeta 默认不改、产物已存在）不是失败。
        """
        if self.json_mode:
            print(json.dumps(self.result, ensure_ascii=False), file=REAL_STDOUT, flush=True)
        else:
            self._print_summary()
        self.close()
        return 0 if self.result["ok"] else 1

    def fail_usage(self, message: str) -> int:
        self.error(message)  # 已经 emit 过一行
        self.result["ok"] = False
        if self.json_mode:
            print(json.dumps(self.result, ensure_ascii=False), file=REAL_STDOUT, flush=True)
        self.close()
        return 2

    def _print_summary(self) -> None:
        parts = []
        if "partitions" in self.result and isinstance(self.result["partitions"], list):
            done = sum(1 for p in self.result["partitions"] if p.get("status") == "ok")
            parts.append(t("report.summary.partitions", done=done,
                           total=len(self.result["partitions"])))
        if "produced" in self.result and isinstance(self.result["produced"], list):
            parts.append(t("report.summary.produced", count=len(self.result["produced"])))
        if self.result.get("skipped"):
            parts.append(t("report.summary.skipped", count=len(self.result["skipped"])))
        if self.result.get("errors"):
            parts.append(t("report.summary.errors", count=len(self.result["errors"])))
        if self.result.get("warnings"):
            parts.append(t("report.summary.warnings", count=len(self.result["warnings"])))
        summary = " | ".join(parts) if parts else t("report.summary.done")
        status = t("report.summary.ok") if self.result["ok"] else t("report.summary.failed")
        print(t("report.summary.line", status=status, summary=summary),
              file=sys.stdout, flush=True)

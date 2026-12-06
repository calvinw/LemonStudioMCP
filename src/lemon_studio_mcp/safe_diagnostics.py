"""Bounded local events; no message bodies, parameters, exceptions or stack captures."""
import json
import logging
import os
import stat
import sys
import threading
from pathlib import Path

ALLOWED = frozenset({
    "CONNECT_FAILED", "CONNECTION_LOST", "RPC_FAILED", "STARTED", "LAUNCH_START",
    "LAUNCH_READY", "LAUNCH_FAILED", "PROCESS_EXIT", "RENDER_START", "RENDER_DONE",
    "RENDER_FAILED", "MCP_ERROR", "MCP_EVENT", "UNCAUGHT", "CONTROL_INPUT_REJECTED",
    "CONTROL_READ", "CONTROL_REQUESTED", "CONTROL_UNKNOWN", "CONTROL_FAILED",
    "CONTROL_ACCEPTED", "CONTROL_OBSERVED",
})
LOCK = threading.Lock()
CAP = 262144


def _absolute_env(name: str) -> Path | None:
    value = os.environ.get(name)
    path = Path(value) if value else None
    return path if path is not None and path.is_absolute() else None


def _folder() -> Path | None:
    """Match os-paths' per-user boundary; explicit diagnostics overrides never fall back."""
    if "LEMON_DIAGNOSTICS_DIR" in os.environ:
        return _absolute_env("LEMON_DIAGNOSTICS_DIR")
    root = _absolute_env("OPENSTUDIO_USER_DIR")
    if root is None:
        if sys.platform == "win32":
            base = _absolute_env("APPDATA")
        elif sys.platform == "darwin":
            home = _absolute_env("HOME")
            base = home / "Library" / "Application Support" if home else None
        else:
            base = _absolute_env("XDG_CONFIG_HOME")
            if base is None:
                home = _absolute_env("HOME")
                base = home / ".config" if home else None
        root = base / "Lemon Studio" if base else None
    return root / "Logs" if root else None


def _private(info: os.stat_result, directory: bool) -> bool:
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    return (kind(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077 and (directory or info.st_nlink == 1))


def record(code: str, status: int | None = None) -> None:
    if code not in ALLOWED:
        return
    # Fail closed on platforms without the required no-follow, directory-relative opens.
    # In particular, chmod's Unix mode cannot establish a private Windows ACL.
    if (os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY")
            or os.open not in os.supports_dir_fd or os.rename not in os.supports_dir_fd
            or os.stat not in os.supports_dir_fd or os.stat not in os.supports_follow_symlinks):
        return
    event = {"component": "mcp", "stage": "runtime", "error_code": code, "build": "local1"}
    if type(status) is int and -255 <= status <= 255:
        event["exit_code"] = status
    data = (json.dumps(event, separators=(",", ":")) + "\n").encode()
    try:
        with LOCK:
            folder = _folder()
            if folder is None:
                return
            explicit = "LEMON_DIAGNOSTICS_DIR" in os.environ
            # Never create the app's user folder: the app moves old settings there only while it is missing.
            if not explicit and not folder.parent.is_dir():
                return
            folder.mkdir(parents=explicit, exist_ok=True, mode=0o700)
            directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if not _private(os.fstat(directory), directory=True):
                    return
                name = "mcp-events.jsonl"
                try:
                    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                except FileNotFoundError:
                    info = None
                if info is not None:
                    if not _private(info, directory=False):
                        return
                    if info.st_size >= CAP:
                        os.rename(name, name + ".1", src_dir_fd=directory, dst_dir_fd=directory)
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
                with os.fdopen(fd, "wb") as stream:
                    if _private(os.fstat(stream.fileno()), directory=False):
                        stream.write(data)
            finally:
                os.close(directory)
    except OSError:
        # Diagnostics cannot break an otherwise valid control operation.
        pass


class SafeHandler(logging.Handler):
    def emit(self, entry: logging.LogRecord) -> None:
        # Do not format, inspect, queue or retain payloads or exceptions.
        record("MCP_ERROR" if entry.levelno >= logging.ERROR else "MCP_EVENT")


def install() -> None:
    try:
        import resource
    except ImportError:
        pass  # Windows has no Unix core-dump limit; OS crash reporters are a separate boundary.
    else:
        try:
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        except (OSError, ValueError):
            pass
    root = logging.getLogger()
    root.handlers = [SafeHandler()]
    root.setLevel(logging.WARNING)
    sys.excepthook = lambda *_: record("UNCAUGHT")
    threading.excepthook = lambda _: record("UNCAUGHT")
    record("STARTED")

import ctypes
import hashlib
import os
import re
import subprocess
import sys
from datetime import datetime, timezone


class ProcessIdentityError(RuntimeError):
    pass


class ProcessNotFound(ProcessIdentityError):
    pass


_IDENTITY_FIELDS = (
    "process_pid",
    "process_create_time",
    "spawn_cmd_sha256",
    "process_exe",
    "process_started_at",
    "launcher_pid",
    "process_platform",
)
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


def _command_line(command):
    return subprocess.list2cmdline([os.fsdecode(part) for part in command])


def _command_hash(command_line):
    return hashlib.sha256(command_line.encode("utf-8")).hexdigest()


def _normalise_path(path):
    return os.path.normcase(os.path.abspath(path))


def _filetime_to_unix_ns(filetime):
    return (filetime - 116_444_736_000_000_000) * 100


def _windows_snapshot(pid):
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        if error == 87:
            raise ProcessNotFound(f"process not found: pid={pid}")
        raise ProcessIdentityError(f"OpenProcess failed: pid={pid}, error={error}")

    try:
        creation_time = wintypes.FILETIME()
        exit_time = wintypes.FILETIME()
        kernel_time = wintypes.FILETIME()
        user_time = wintypes.FILETIME()
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation_time),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            raise ProcessIdentityError(f"GetProcessTimes failed: pid={pid}, error={ctypes.get_last_error()}")
        if exit_time.dwLowDateTime or exit_time.dwHighDateTime:
            raise ProcessNotFound(f"process has exited: pid={pid}")

        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            raise ProcessIdentityError(
                f"QueryFullProcessImageNameW failed: pid={pid}, error={ctypes.get_last_error()}"
            )
        create_time_ns = _filetime_to_unix_ns(
            (creation_time.dwHighDateTime << 32) | creation_time.dwLowDateTime
        )
        return create_time_ns, buffer.value
    finally:
        kernel32.CloseHandle(handle)


def _windows_command_line(pid):
    script = (
        "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); "
        f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"
    )
    kwargs = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 5,
        "check": False,
    }
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            **kwargs,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ProcessIdentityError(f"command-line query failed: pid={pid}, error={error}") from error
    command_line = result.stdout.strip()
    if result.returncode != 0 or not command_line:
        raise ProcessIdentityError(f"command-line query failed: pid={pid}, exit={result.returncode}")
    return command_line


def _posix_snapshot(pid):
    proc_dir = f"/proc/{pid}"
    if not os.path.isdir(proc_dir):
        raise ProcessNotFound(f"process not found: pid={pid}")
    try:
        create_time_ns = os.stat(proc_dir).st_ctime_ns
        executable = os.readlink(f"{proc_dir}/exe")
        with open(f"{proc_dir}/cmdline", "rb") as command_file:
            raw = command_file.read()
        if not raw:
            raise ProcessIdentityError(f"empty command line: pid={pid}")
        command_line = _command_line(raw.rstrip(b"\0").split(b"\0"))
    except ProcessNotFound:
        raise
    except OSError as error:
        raise ProcessIdentityError(f"process inspection failed: pid={pid}, error={error}") from error
    return create_time_ns, executable, command_line


def inspect_process(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        raise ProcessIdentityError("invalid process pid")
    if sys.platform == "win32":
        create_time_ns, executable = _windows_snapshot(pid)
        command_line = _windows_command_line(pid)
    else:
        create_time_ns, executable, command_line = _posix_snapshot(pid)
    return {
        "process_create_time": create_time_ns,
        "process_exe": executable,
        "command_line": command_line,
    }


def capture_process_identity(pid, command, allow_partial=False):
    identity = {field: None for field in _IDENTITY_FIELDS}
    identity.update(
        process_pid=pid,
        spawn_cmd_sha256=_command_hash(_command_line(command)),
        launcher_pid=os.getpid(),
        process_platform=sys.platform,
    )
    try:
        observed = inspect_process(pid)
    except ProcessIdentityError:
        if not allow_partial:
            raise
        return identity

    identity.update(
        process_create_time=observed["process_create_time"],
        process_exe=observed["process_exe"],
        process_started_at=datetime.fromtimestamp(
            observed["process_create_time"] / 1_000_000_000,
            tz=timezone.utc,
        ).isoformat(),
    )
    if _command_hash(observed["command_line"]) != identity["spawn_cmd_sha256"]:
        if not allow_partial:
            raise ProcessIdentityError(f"spawn command identity mismatch: pid={pid}")
        identity.update(process_create_time=None, process_exe=None, process_started_at=None)
    return identity


def verify_process_identity(identity):
    if not isinstance(identity, dict) or any(identity.get(field) is None for field in _IDENTITY_FIELDS):
        return "UNKNOWN"
    if not isinstance(identity["process_pid"], int) or isinstance(identity["process_pid"], bool):
        return "UNKNOWN"
    if not isinstance(identity["process_create_time"], int) or isinstance(
        identity["process_create_time"], bool
    ):
        return "UNKNOWN"
    if not isinstance(identity["process_exe"], str) or not identity["process_exe"]:
        return "UNKNOWN"
    if identity["process_platform"] != sys.platform:
        return "MISMATCH"
    if not _SHA256_PATTERN.fullmatch(str(identity["spawn_cmd_sha256"])):
        return "UNKNOWN"
    try:
        observed = inspect_process(identity["process_pid"])
    except ProcessNotFound:
        return "EXITED"
    except ProcessIdentityError:
        return "UNKNOWN"

    if observed["process_create_time"] != identity["process_create_time"]:
        return "MISMATCH"
    if _normalise_path(observed["process_exe"]) != _normalise_path(identity["process_exe"]):
        return "MISMATCH"
    if _command_hash(observed["command_line"]) != identity["spawn_cmd_sha256"]:
        return "MISMATCH"
    return "VERIFIED"

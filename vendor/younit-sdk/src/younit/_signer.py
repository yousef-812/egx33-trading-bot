"""Internal: run the younit-signer executable and map its JSON output to results.

Not wired into :class:`~younit.client.Client` yet.
"""

from __future__ import annotations

import json
import os
import platform
import re
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from younit import _state
from younit._version import __version__
from younit.exceptions import (
    DeviceBindingError,
    DeviceNotRegistered,
    ElevationDeclined,
    NoSecurityChip,
    SignerError,
    SignerPermissionError,
    SignerUnavailable,
)
from younit.logging import get_logger

_log = get_logger(__name__)

_BIN_DIR = Path(__file__).parent / "_bin"
_SUPPORT_EMAIL = "support@younit.io"
# (sys.platform, lower-case platform.machine()) -> folder under _bin.
_PLATFORM_FOLDERS: dict[tuple[str, str], str] = {
    ("win32", "amd64"): "windows-amd64",
    ("win32", "x86_64"): "windows-amd64",
    # Windows 11 on ARM runs x64 programs.
    ("win32", "arm64"): "windows-amd64",
    ("linux", "x86_64"): "linux-amd64",
    ("linux", "amd64"): "linux-amd64",
    ("linux", "aarch64"): "linux-arm64",
    ("linux", "arm64"): "linux-arm64",
    # The macOS app is built for Apple silicon only (not universal).
    ("darwin", "arm64"): "macos-arm64",
}
_SIGNER_FILES: dict[str, Path] = {
    "windows-amd64": Path("windows-amd64", "younit-signer.exe"),
    "linux-amd64": Path("linux-amd64", "younit-signer"),
    "linux-arm64": Path("linux-arm64", "younit-signer"),
    "macos-arm64": Path("macos-arm64", "Younit Signer.app", "Contents", "MacOS", "younit-signer"),
}
_TIMEOUT = 15.0
_ACTIVATE_TIMEOUT = 240.0
_ERROR_CANCELLED = 1223

_METHOD_RE = re.compile(r"[A-Z]+")
_BASE64_RE = re.compile(r"[A-Za-z0-9+/]+={0,2}")

_EXIT_ERRORS: dict[int, type[DeviceBindingError]] = {
    3: NoSecurityChip,
    4: SignerPermissionError,
    5: DeviceNotRegistered,
}

_DIFFERENT_ACCOUNT_MESSAGE = (
    "This device is not registered for the Windows account that approved the "
    "administrator prompt. The prompt may have used a different Windows account: "
    "the user must be an administrator on their own account."
)


class _ElevationError(Exception):
    """ShellExecuteExW failed; carries the Windows error code."""

    def __init__(self, winerror: int) -> None:
        super().__init__(f"Windows error {winerror}")
        self.winerror = winerror


def _system_info() -> str:
    """What the user is running, for support. Never includes credentials or file contents."""
    return (
        f"OS: {platform.system()} {platform.release()}, "
        f"processor: {platform.machine()}, SDK {__version__}"
    )


def _bundled_path() -> Path:
    """Return the bundled signer for this OS and processor.

    Raises:
        SignerUnavailable: No signer for this platform, the file is missing, or it is
            not executable and cannot be made executable.
    """
    folder = _PLATFORM_FOLDERS.get((sys.platform, platform.machine().lower()))
    if folder is None:
        raise SignerUnavailable(
            f"Trading is not supported yet on this computer ({_system_info()}). "
            "Market data and account features still work. "
            f"Please contact {_SUPPORT_EMAIL} and include this message.",
            code="unsupported_platform",
        )
    path = _BIN_DIR / _SIGNER_FILES[folder]
    if not path.is_file():
        raise SignerUnavailable(
            "The Younit signer is missing from this installation "
            f"(expected: {path}; {_system_info()}). "
            f"Reinstall younit-sdk, or contact {_SUPPORT_EMAIL} and include this message.",
            code="signer_missing",
        )
    # Wheels built on Windows carry no Unix exec bit.
    if sys.platform != "win32" and not os.access(path, os.X_OK):
        try:
            os.chmod(path, path.stat().st_mode | stat.S_IXUSR)
        except OSError:
            raise SignerUnavailable(
                "The Younit signer in this installation is not executable and could not be "
                f"fixed (path: {path}; {_system_info()}). "
                f"Reinstall younit-sdk, or contact {_SUPPORT_EMAIL} and include this message.",
                code="signer_not_executable",
            ) from None
    return path


def _run_elevated(executable: str, parameters: str, timeout: float) -> int:
    """Start ``executable`` elevated (UAC "runas"), wait for it and return its exit code.

    Raises:
        _ElevationError: ShellExecuteExW failed (1223 means the user said No).
        subprocess.TimeoutExpired: The process did not finish within ``timeout``.
    """
    if sys.platform != "win32":
        raise SignerUnavailable("Trading from this platform is not supported yet.")

    import ctypes
    from ctypes import wintypes

    class _ShellExecuteInfo(ctypes.Structure):
        _fields_ = (
            ("cbSize", wintypes.DWORD),
            ("fMask", ctypes.c_ulong),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        )

    see_mask_nocloseprocess = 0x00000040
    sw_hide = 0
    wait_object_0 = 0x00000000
    wait_timeout = 0x00000102

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = see_mask_nocloseprocess
    info.lpVerb = "runas"
    info.lpFile = executable
    info.lpParameters = parameters
    info.nShow = sw_hide
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        raise _ElevationError(ctypes.get_last_error())
    if not info.hProcess:
        raise _ElevationError(0)
    try:
        waited = kernel32.WaitForSingleObject(info.hProcess, int(timeout * 1000))
        if waited == wait_timeout:
            kernel32.TerminateProcess(info.hProcess, 1)
            raise subprocess.TimeoutExpired(executable, timeout)
        if waited != wait_object_0:
            raise _ElevationError(ctypes.get_last_error())
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(exit_code)):
            raise _ElevationError(ctypes.get_last_error())
        return int(exit_code.value)
    finally:
        kernel32.CloseHandle(info.hProcess)


def _parse_output(stdout: bytes, exit_code: int, command: str) -> dict[str, Any]:
    """Parse the signer's single JSON object; raise the mapped exception on failure."""
    text = stdout.decode("utf-8", errors="replace").strip()
    if not text:
        raise SignerError(
            f"The signer returned no output for {command!r} (exit {exit_code}).",
            code="empty_output",
            exit_code=exit_code,
        )
    try:
        payload = json.loads(text)
    except ValueError:
        payload = None
    if not isinstance(payload, dict) or not isinstance(payload.get("ok"), bool):
        raise SignerError(
            f"The signer returned invalid JSON for {command!r} (exit {exit_code}).",
            code="bad_json",
            exit_code=exit_code,
        )
    if payload["ok"]:
        return {key: value for key, value in payload.items() if key != "ok"}

    error = payload.get("error")
    error = error if isinstance(error, dict) else {}
    signer_exit = error.get("exit")
    signer_exit = signer_exit if type(signer_exit) is int else exit_code
    code = str(error.get("code") or "unknown")
    message = str(error.get("message") or f"The signer failed for {command!r}.")
    raise _EXIT_ERRORS.get(signer_exit, SignerError)(message, code=code, exit_code=signer_exit)


def _activation_secret(result: dict[str, Any]) -> str:
    secret = result.get("activation_secret")
    if not isinstance(secret, str) or not secret:
        raise SignerError(
            "The signer returned no activation secret.", code="bad_output", exit_code=0
        )
    return secret


class Signer:
    """Run younit-signer commands.

    Args:
        command: Command prefix used instead of the bundled executable (tests only).
    """

    def __init__(self, command: list[str] | None = None) -> None:
        self._command = list(command) if command is not None else None

    def status(self) -> dict[str, Any]:
        """Return the signer's status fields."""
        return self._run(["status"])

    def register(self, new: bool = False) -> dict[str, Any]:
        """Create (or with ``new=True``, replace) the device key and return its details."""
        return self._run(["register", "--new"] if new else ["register"])

    def sign_request(self, method: str, target: str, body: bytes) -> dict[str, str]:
        """Sign one request and return the headers to attach to it."""
        if not isinstance(method, str) or not _METHOD_RE.fullmatch(method):
            raise ValueError("method must be upper-case letters only, e.g. 'POST'.")
        if not isinstance(target, str) or not target.startswith("/"):
            raise ValueError("target must be a path starting with '/'.")
        if not isinstance(body, bytes):
            raise TypeError("body must be bytes.")
        args = ["sign-request", "--method", method, "--path", target]
        if body:
            args += ["--body", "-"]
        result = self._run(args, stdin=body)
        headers = result.get("headers")
        if not isinstance(headers, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in headers.items()
        ):
            raise SignerError(
                "The signer returned no valid headers for 'sign-request'.", code="bad_output"
            )
        return dict(headers)

    def activate(self, challenge: str) -> str:
        """Run ``activate`` and return the activation secret.

        Windows runs it elevated (administrator prompt). Linux and macOS run it as a
        normal process, without a prompt.
        """
        if not isinstance(challenge, str) or not _BASE64_RE.fullmatch(challenge):
            raise ValueError("challenge must be standard base64.")
        if sys.platform != "win32":
            result = self._run(["activate", "--challenge", challenge], timeout=_ACTIVATE_TIMEOUT)
            return _activation_secret(result)
        executable, *prefix = self._resolve_command()
        out = self._new_output_path()
        parameters = subprocess.list2cmdline(prefix)
        parameters = f'{parameters} activate --challenge {challenge} --out "{out}"'.lstrip()
        started = time.monotonic()
        exit_code: int | None = None
        try:
            try:
                exit_code = _run_elevated(executable, parameters, _ACTIVATE_TIMEOUT)
            except _ElevationError as exc:
                if exc.winerror == _ERROR_CANCELLED:
                    raise ElevationDeclined(
                        "The Windows administrator prompt was declined.", code="elevation_declined"
                    ) from None
                raise SignerError(
                    f"Could not start the signer as administrator (Windows error {exc.winerror}).",
                    code="elevation_failed",
                ) from None
            except subprocess.TimeoutExpired:
                raise SignerError(
                    f"The signer did not finish 'activate' within {_ACTIVATE_TIMEOUT:g} s.",
                    code="timeout",
                ) from None
            output = out.read_bytes() if out.is_file() else b""
            try:
                result = _parse_output(output, exit_code, "activate")
            except DeviceNotRegistered as exc:
                raise DeviceNotRegistered(
                    f"{_DIFFERENT_ACCOUNT_MESSAGE} Signer said: {exc.message}",
                    code=exc.code,
                    exit_code=exc.exit_code,
                ) from None
            except SignerError as exc:
                if exit_code == 5 and exc.code in ("empty_output", "bad_json"):
                    raise DeviceNotRegistered(
                        _DIFFERENT_ACCOUNT_MESSAGE, code="not_registered", exit_code=5
                    ) from None
                raise
            return _activation_secret(result)
        finally:
            out.unlink(missing_ok=True)
            self._log_run("activate", exit_code, started)

    def _resolve_command(self) -> list[str]:
        if self._command is not None:
            if not self._command:
                raise SignerUnavailable("The signer command is empty.")
            return list(self._command)
        return [str(_bundled_path())]

    @staticmethod
    def _new_output_path() -> Path:
        tmp = _state.tmp_dir()
        while True:
            path = tmp / f"activate-{uuid.uuid4().hex}.json"
            if not path.exists():
                return path

    def _run(
        self, args: list[str], stdin: bytes = b"", timeout: float = _TIMEOUT
    ) -> dict[str, Any]:
        command = self._resolve_command() + args
        name = args[0]
        started = time.monotonic()
        try:
            completed = subprocess.run(  # noqa: S603
                command,
                input=stdin,
                capture_output=True,
                timeout=timeout,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except subprocess.TimeoutExpired:
            self._log_run(name, None, started)
            raise SignerError(
                f"The signer did not answer {name!r} within {timeout:g} s.", code="timeout"
            ) from None
        except OSError as exc:
            self._log_run(name, None, started)
            raise SignerUnavailable(
                f"The Younit signer could not be started ({type(exc).__name__}; "
                f"path: {command[0]}; {_system_info()}). If antivirus blocked it, allow "
                f"younit-signer, or contact {_SUPPORT_EMAIL} and include this message.",
                code="signer_start_failed",
            ) from None
        self._log_run(name, completed.returncode, started)
        return _parse_output(completed.stdout, completed.returncode, name)

    @staticmethod
    def _log_run(name: str, exit_code: int | None, started: float) -> None:
        _log.debug(
            "signer_command",
            command=name,
            exit_code=exit_code,
            duration_ms=round((time.monotonic() - started) * 1000, 1),
        )

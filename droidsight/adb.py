"""Thin, defensive wrapper around the Android `adb` binary."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import Iterable


class AdbError(RuntimeError):
    """Raised when adb is missing, no device is connected, or a command fails."""


@dataclass
class CommandResult:
    stdout: bytes
    stderr: bytes
    returncode: int

    @property
    def text(self) -> str:
        return self.stdout.decode("utf-8", errors="replace")

    @property
    def error_text(self) -> str:
        return self.stderr.decode("utf-8", errors="replace")


class Adb:
    def __init__(
        self,
        serial: str | None = None,
        adb_path: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.requested_serial = serial or os.environ.get("ANDROID_SERIAL") or None
        self.adb_path = adb_path or os.environ.get("ADB") or "adb"
        self.timeout = timeout
        self._serial: str | None = self.requested_serial

    @property
    def serial(self) -> str:
        if self._serial:
            return self._serial
        devices = self.list_devices()
        ready = [d for d in devices if d[1] == "device"]
        if not ready:
            raise AdbError(
                "No Android device/emulator connected. "
                "Connect via USB or set ANDROID_SERIAL."
            )
        if len(ready) > 1:
            names = ", ".join(f"{s} ({m})" for s, _, m in ready)
            raise AdbError(
                f"Multiple devices connected: {names}. "
                "Pass --serial or set ANDROID_SERIAL."
            )
        self._serial = ready[0][0]
        return self._serial

    def list_devices(self) -> list[tuple[str, str, str]]:
        result = self._run_raw([self.adb_path, "devices", "-l"])
        devices: list[tuple[str, str, str]] = []
        for line in result.text.splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            model = ""
            for part in parts[2:]:
                if part.startswith("model:"):
                    model = part.split(":", 1)[1]
                    break
            devices.append((parts[0], parts[1], model))
        return devices

    def _run_raw(
        self,
        cmd: list[str],
        *,
        binary: bool = False,
        timeout: float | None = None,
        input_data: bytes | None = None,
    ) -> CommandResult:
        try:
            proc = subprocess.run(
                cmd,
                input=input_data,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout or self.timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise AdbError(
                f"adb binary not found: {self.adb_path!r}. Install platform-tools "
                "or set ADB=/path/to/adb."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"command timed out after {timeout or self.timeout}s: {cmd}") from exc
        return CommandResult(proc.stdout, proc.stderr, proc.returncode)

    def run(
        self,
        args: Iterable[str],
        *,
        check: bool = True,
        timeout: float | None = None,
        input_data: bytes | None = None,
    ) -> CommandResult:
        cmd = [self.adb_path]
        cmd.extend(["-s", self.serial])
        cmd.extend(args)
        result = self._run_raw(cmd, timeout=timeout, input_data=input_data)
        if check and result.returncode != 0:
            message = result.error_text.strip() or result.text.strip()
            raise AdbError(
                f"adb {' '.join(args)} failed ({result.returncode}): {message}"
            )
        return result

    def shell(
        self,
        command: str,
        *,
        check: bool = True,
        timeout: float | None = None,
    ) -> CommandResult:
        return self.run(["shell", command], check=check, timeout=timeout)

    def shell_text(
        self,
        command: str,
        *,
        check: bool = True,
        timeout: float | None = None,
    ) -> str:
        return self.shell(command, check=check, timeout=timeout).text

    def exec_out(
        self,
        args: Iterable[str],
        *,
        check: bool = True,
        timeout: float | None = None,
    ) -> CommandResult:
        return self.run(["exec-out", *args], check=check, timeout=timeout)

    def screencap(self) -> bytes:
        result = self.exec_out(["screencap", "-p"], timeout=30)
        data = result.stdout
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise AdbError("screencap did not return a PNG image")
        return data

"""Host-side client and setup helpers for the Android accessibility companion."""

from __future__ import annotations

import http.client
import json
from pathlib import Path
import shlex
import socket
import time
from typing import Any

from .adb import Adb, AdbError

AGENT_PACKAGE = "io.github.intersetwq.droidsight"
AGENT_SERVICE = f"{AGENT_PACKAGE}/{AGENT_PACKAGE}.AgentService"
SOCKET_NAME = "droidsight"


class CompanionError(RuntimeError):
    """Raised when the on-device companion cannot be reached or used."""


def apk_path() -> Path:
    return Path(__file__).resolve().parent / "bin" / "droidsight-agent.apk"


def _free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class CompanionClient:
    """Tiny HTTP client talking to the on-device accessibility service."""

    def __init__(self, adb: Adb, port: int) -> None:
        self.adb = adb
        self.port = port
        self._closed = False

    @classmethod
    def try_connect(cls, adb: Adb, *, timeout: float = 0.8) -> "CompanionClient | None":
        try:
            serial = adb.serial
        except AdbError:
            return None
        if not serial:
            return None
        port = _free_local_port()
        result = adb.run(
            ["forward", f"tcp:{port}", f"localabstract:{SOCKET_NAME}"],
            check=False,
            timeout=5,
        )
        if result.returncode != 0:
            return None
        client = cls(adb, port)
        try:
            health = client.request("GET", "/health", timeout=timeout)
            if health.get("ok") and health.get("service"):
                return client
        except Exception:  # noqa: BLE001 - absent companion is expected fallback
            pass
        client.close()
        return None

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        if self._closed:
            raise CompanionError("companion client is closed")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            payload = None
            headers = {"Connection": "close"}
            if body is not None:
                payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                headers["Content-Type"] = "application/json; charset=utf-8"
                headers["Content-Length"] = str(len(payload))
            conn.request(method, path, body=payload, headers=headers)
            response = conn.getresponse()
            raw = response.read()
            if response.status != 200:
                raise CompanionError(
                    f"companion HTTP {response.status} for {path}: "
                    f"{raw[:200].decode('utf-8', errors='replace')}"
                )
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise CompanionError(f"invalid companion JSON: {exc}") from exc
            if not isinstance(data, dict):
                raise CompanionError("companion response is not an object")
            return data
        except OSError as exc:
            raise CompanionError(f"companion connection failed: {exc}") from exc
        finally:
            conn.close()

    def health(self) -> dict[str, Any]:
        return self.request("GET", "/health")

    def snapshot(self) -> dict[str, Any]:
        return self.request("GET", "/snapshot", timeout=5.0)

    def peek_cursor(self) -> int:
        data = self.request("GET", "/events?peek=1", timeout=2.0)
        return int(data.get("cursor", 0))

    def events_since(self, cursor: int, wait_ms: int) -> list[dict[str, Any]]:
        timeout = max(2.0, wait_ms / 1000.0 + 5.0)
        data = self.request(
            "GET",
            f"/events?since={int(cursor)}&wait={max(0, int(wait_ms))}",
            timeout=timeout,
        )
        events = data.get("events", [])
        return events if isinstance(events, list) else []

    def tap(
        self,
        x: int,
        y: int,
        *,
        long: bool = False,
        node: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"x": x, "y": y, "long": bool(long)}
        if node:
            body["selector"] = node
        return self.request("POST", "/tap", body=body, timeout=5.0)

    def input_text(self, text: str, *, enter: bool = False) -> dict[str, Any]:
        return self.request(
            "POST",
            "/input",
            body={"text": text, "enter": bool(enter)},
            timeout=5.0,
        )

    def swipe(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        *,
        duration_ms: int = 300,
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            "/swipe",
            body={
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "duration_ms": int(duration_ms),
            },
            timeout=5.0,
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.adb.run(
                ["forward", "--remove", f"tcp:{self.port}"],
                check=False,
                timeout=5,
            )
        except Exception:  # noqa: BLE001 - best-effort cleanup
            pass


def install_agent(adb: Adb, *, apk: Path | None = None, enable: bool = True) -> None:
    path = apk or apk_path()
    if not path.exists():
        raise CompanionError(
            f"agent APK not found at {path}; build it with "
            "`cd android && ./gradlew :agent:assembleDebug` and copy to "
            "droidsight/bin/droidsight-agent.apk"
        )
    adb.run(["install", "-r", str(path)], timeout=90)
    if not enable:
        return
    current = adb.shell_text(
        "settings get secure enabled_accessibility_services"
    ).strip()
    services = [] if current in {"", "null"} else [s for s in current.split(":") if s]
    if AGENT_SERVICE not in services:
        services.append(AGENT_SERVICE)
    joined = ":".join(services)
    adb.shell("settings put secure accessibility_enabled 1")
    for _ in range(3):
        adb.shell(
            "settings put secure enabled_accessibility_services " + shlex.quote(joined)
        )
        time.sleep(0.3)
        verify = adb.shell_text(
            "settings get secure enabled_accessibility_services"
        ).strip()
        if AGENT_SERVICE in verify:
            break
    # Wait until the accessibility service binds and answers loopback health.
    for _ in range(12):
        time.sleep(0.25)
        client = CompanionClient.try_connect(adb, timeout=0.5)
        if client is not None:
            client.close()
            return


def disable_agent(adb: Adb) -> None:
    current = adb.shell_text(
        "settings get secure enabled_accessibility_services"
    ).strip()
    services = [] if current in {"", "null"} else [s for s in current.split(":") if s]
    remaining = [s for s in services if s != AGENT_SERVICE]
    if remaining:
        adb.shell(
            "settings put secure enabled_accessibility_services "
            + shlex.quote(":".join(remaining))
        )
    else:
        adb.shell("settings delete secure enabled_accessibility_services")
        adb.shell("settings put secure accessibility_enabled 0")


def uninstall_agent(adb: Adb) -> None:
    disable_agent(adb)
    adb.run(["uninstall", AGENT_PACKAGE], check=False, timeout=30)


def agent_status(adb: Adb) -> dict[str, Any]:
    installed = False
    try:
        packages = adb.shell_text("pm list packages")
        installed = f"package:{AGENT_PACKAGE}" in packages
    except AdbError:
        pass
    current = ""
    try:
        current = adb.shell_text(
            "settings get secure enabled_accessibility_services"
        ).strip()
    except AdbError:
        pass
    enabled = AGENT_SERVICE in current.split(":")
    client = CompanionClient.try_connect(adb)
    connected = client is not None
    if client is not None:
        client.close()
    return {
        "installed": installed,
        "enabled": enabled,
        "connected": connected,
        "package": AGENT_PACKAGE,
        "service": AGENT_SERVICE,
        "apk": str(apk_path()),
    }

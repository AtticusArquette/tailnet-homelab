"""Tailnet homelab API - tiny status service behind Caddy."""

import os
import platform
import shutil
import socket
import struct
import time
from datetime import UTC, datetime
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request

START = time.monotonic()  # captured once, when the module loads
TS_SOCKET = "/var/run/tailscale/tailscaled.sock"
# Tailnet logins allowed into /api/admin/*, from .env: ADMINS=you@github,partner@example.com
ADMINS = {a.strip() for a in os.environ.get("ADMINS", "").split(",") if a.strip()}
PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "homelab")

app = FastAPI(
    title="Tailnet Homelab API",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)


# ---------- helpers ----------


def human_uptime(seconds: int) -> str:
    """Turn 3725 into '1h 2m'."""
    minutes, _ = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def client_ip(request: Request) -> str:
    """The visitor's real IP. Caddy puts it in X-Forwarded-For."""
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or request.client.host


def localapi_get(path: str, params: dict | None = None) -> dict:
    """GET something from tailscaled's LocalAPI over its Unix socket."""
    transport = httpx.HTTPTransport(uds=TS_SOCKET)
    with httpx.Client(transport=transport, timeout=3) as client:
        response = client.get(f"http://local-tailscaled.sock{path}", params=params)
    response.raise_for_status()
    return response.json()


def tailnet_identity(ip: str) -> dict | None:
    """Ask Tailscale who owns this IP. Returns None if it isn't a tailnet device."""
    try:
        data = localapi_get("/localapi/v0/whois", {"addr": ip})
    except httpx.HTTPError:
        return None

    user = data.get("UserProfile", {})
    node = data.get("Node", {})
    return {
        "login": user.get("LoginName"),
        "name": user.get("DisplayName"),
        "device": node.get("ComputedName") or node.get("Name", "").split(".")[0],
    }


def require_admin(request: Request) -> dict:
    """FastAPI dependency: let admins through, refuse everyone else with 403."""
    identity = tailnet_identity(client_ip(request))
    if identity is None or identity["login"] not in ADMINS:
        raise HTTPException(status_code=403, detail="Admins only")
    return identity


# ---------- public endpoints ----------


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/status")
def status() -> dict:
    uptime = int(time.monotonic() - START)
    return {
        "status": "ok",
        "message": f"online · up {human_uptime(uptime)}",
        "uptime_seconds": uptime,
        "hostname": socket.gethostname(),
        "python": platform.python_version(),
        "time_utc": datetime.now(UTC).isoformat(timespec="seconds"),
    }


@app.get("/api/disk")
def disk() -> dict:
    total, used, free = shutil.disk_usage("/")
    gib = 1024**3
    return {
        "total_gb": round(total / gib, 1),
        "used_gb": round(used / gib, 1),
        "free_gb": round(free / gib, 1),
        "used_percent": round(used / total * 100, 1),
    }


@app.get("/api/whoami")
def whoami(request: Request) -> dict:
    ip = client_ip(request)
    identity = tailnet_identity(ip)
    if identity is None:
        return {"ip": ip, "known": False}
    return {"ip": ip, "known": True, "admin": identity["login"] in ADMINS, **identity}


# ---------- admin endpoints ----------


@app.get("/api/admin/overview")
def admin_overview(admin: Annotated[dict, Depends(require_admin)]) -> dict:
    return {
        "hello": admin["name"],
        "device": admin["device"],
        "status": status(),
        "disk": disk(),
    }


@app.get("/api/admin/peers")
def admin_peers(admin: Annotated[dict, Depends(require_admin)]) -> list[dict]:
    ts_status = localapi_get("/localapi/v0/status")

    peers = []
    for peer in ts_status.get("Peer", {}).values():
        ips = peer.get("TailscaleIPs") or [""]
        peers.append(
            {
                "name": peer.get("HostName"),
                "ip": ips[0],
                "os": peer.get("OS"),
                "online": peer.get("Online", False),
                "last_seen": peer.get("LastSeen"),
            }
        )

    return sorted(peers, key=lambda p: (p["name"] or "").lower())


def docker_containers() -> list[dict]:
    """All containers on this Docker host, via the read-only socket proxy."""
    with httpx.Client(base_url="http://socket-proxy:2375", timeout=3) as client:
        response = client.get("/containers/json", params={"all": "true"})
    response.raise_for_status()

    return [
        {
            "name": c["Names"][0].lstrip("/"),
            "image": c["Image"],
            "state": c["State"],
            "status": c["Status"],
            "project": c.get("Labels", {}).get("com.docker.compose.project"),
        }
        for c in response.json()
    ]


@app.get("/api/admin/containers")
def admin_containers(admin: Annotated[dict, Depends(require_admin)]) -> list[dict]:
    return docker_containers()


@app.get("/api/health/containers")
def health_containers() -> dict:
    """Public summary: counts only, no names (least privilege)."""
    try:
        mine = [c for c in docker_containers() if c["project"] == PROJECT]
    except httpx.HTTPError:
        return {"running": 0, "total": 0, "ok": False}

    running = sum(1 for c in mine if c["state"] == "running")
    return {"running": running, "total": len(mine), "ok": running == len(mine)}


def demux_docker_logs(raw: bytes) -> str:
    """Docker sends logs as frames: an 8-byte header, then the text.

    Header: 1 byte stream (1=stdout, 2=stderr), 3 zero bytes, 4 bytes length (big-endian).
    """
    parts = []
    i = 0
    while i + 8 <= len(raw):
        _stream, size = struct.unpack(">BxxxL", raw[i : i + 8])
        parts.append(raw[i + 8 : i + 8 + size].decode("utf-8", errors="replace"))
        i += 8 + size
    return "".join(parts)


CONTAINER_NAME = r"^[a-zA-Z0-9][a-zA-Z0-9_.-]+$"


@app.get("/api/admin/containers/{name}/logs")
def admin_container_logs(
    admin: Annotated[dict, Depends(require_admin)],
    name: Annotated[str, Path(pattern=CONTAINER_NAME)],
    tail: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict:
    with httpx.Client(base_url="http://socket-proxy:2375", timeout=5) as client:
        response = client.get(
            f"/containers/{name}/logs",
            params={
                "stdout": "true",
                "stderr": "true",
                "tail": tail,
                "timestamps": "true",
            },
        )
    if response.status_code == 404:
        raise HTTPException(status_code=404, detail="No such container")
    if response.is_error:
        raise HTTPException(
            status_code=502, detail=f"Docker proxy refused ({response.status_code})"
        )
    return {"name": name, "tail": tail, "logs": demux_docker_logs(response.content)}

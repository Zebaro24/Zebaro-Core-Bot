"""What the watch shows, as plain dicts: small, because every byte crosses Bluetooth.

Docker calls block: the routes run these in a thread. Nothing here knows HTTP.
"""

import logging
import socket
import time
from typing import Any

import docker
from docker.errors import NotFound

from app.modules.docker.container import DockerContainer

logger = logging.getLogger("watch.service")

_client: docker.DockerClient | None = None


class UnknownContainer(Exception):
    pass


class OwnContainer(Exception):
    """Restarting the bot's own container would cut the answer off mid-way."""


def _docker() -> docker.DockerClient:
    global _client
    if _client is None:
        _client = docker.from_env()
    return _client


def server() -> dict[str, Any]:
    """Every container, grouped by compose project on the watch: name, project, running."""
    containers = [DockerContainer(c) for c in _docker().containers.list(all=True)]
    items = sorted(
        ({"name": c.get_name(), "project": c.get_project_name(), "running": c.is_running()} for c in containers),
        key=lambda item: (item["project"], item["name"]),
    )
    return {"up": sum(1 for item in items if item["running"]), "total": len(items), "containers": items}


def glance() -> dict[str, Any]:
    """One short answer for the widget and the card. A source that fails is null, never an error."""
    try:
        state = server()
        summary: dict[str, int] | None = {"up": state["up"], "total": state["total"]}
    except Exception:
        logger.exception("Docker is unreachable for the watch glance")
        summary = None
    return {"at": int(time.time()), "server": summary}


def restart(name: str) -> dict[str, Any]:
    try:
        container = _docker().containers.get(name)
    except NotFound:
        raise UnknownContainer(name) from None
    # Docker names a container's host after its short id, unless compose sets `hostname`.
    if socket.gethostname() in (str(container.id)[:12], container.name):
        raise OwnContainer(name)
    logger.info("Restarting container %s for the watch", name)
    container.restart(timeout=10)
    container.reload()
    return {"name": container.name, "running": container.status == "running"}

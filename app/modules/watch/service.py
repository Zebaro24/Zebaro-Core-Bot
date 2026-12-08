"""What the watch shows, as plain dicts: small, because every byte crosses Bluetooth.

The server is read through the docker module's DockerManager — the same projects, order and figures
as the bot's Docker screen in Telegram. Docker calls block: the routes run these in a thread.
Nothing here knows HTTP.

One DockerManager serves every request, and `update_projects()` rebuilds its dictionaries: two
requests at once (the watch asks for the list and the glance together) would read one while the
other rebuilds it. So every reader holds `_lock` — they queue instead of racing.
"""

import logging
import socket
import threading
import time
from collections.abc import Callable
from functools import wraps
from typing import Any, TypeVar

from docker.errors import NotFound

from app.modules.docker.container import DockerContainer
from app.modules.docker.manager import DockerManager
from app.modules.docker.project import DockerProject

logger = logging.getLogger("watch.service")

MB = 1024 * 1024

_manager: DockerManager | None = None
_lock = threading.Lock()

T = TypeVar("T")


def _serialized(fn: Callable[..., T]) -> Callable[..., T]:
    @wraps(fn)
    def run(*args: Any, **kwargs: Any) -> T:
        with _lock:
            return fn(*args, **kwargs)

    return run


class UnknownContainer(Exception):
    pass


class UnknownProject(Exception):
    pass


class OwnContainer(Exception):
    """Restarting the bot's own container would cut the answer off mid-way."""


def _docker() -> DockerManager:
    global _manager
    if _manager is None:
        _manager = DockerManager()
    _manager.update_projects()
    return _manager


def _is_self(container: DockerContainer) -> bool:
    # Docker names a container's host after its short id, unless compose sets `hostname`.
    return socket.gethostname() in (str(container.container.id)[:12], container.get_name())


def _problems(manager: DockerManager) -> list[str]:
    """Projects with part of their containers down (DockerContainer.is_down: a crash loop, not a
    container stopped by hand). All of them down is a project stopped on purpose."""
    # By name, not sorted_projects(): that sorts by memory, which reads every container's stats.
    return sorted(
        name for name, p in manager.project_dict.items() if p.running_count() and any(c.is_down() for c in p.containers)
    )


def _asleep(manager: DockerManager) -> list[str]:
    """Projects with a container at rest — on demand, or stopped by hand: told apart from a problem,
    by name."""
    return sorted(
        name
        for name, p in manager.project_dict.items()
        if any(not c.is_running() and not c.is_down() for c in p.containers)
    )


@_serialized
def glance() -> dict[str, Any]:
    """One short answer for the widget and the card, without stats (they take seconds). A source that
    fails is null, never an error."""
    try:
        manager = _docker()
        containers = list(manager.containers_dict.values())
        server: dict[str, Any] | None = {
            "up": sum(1 for c in containers if c.is_running()),
            "total": len(containers),
            "problems": _problems(manager),
        }
    except Exception:
        logger.exception("Docker is unreachable for the watch glance")
        server = None
    return {"at": int(time.time()), "server": server}


def _project(project: DockerProject) -> dict[str, Any]:
    return {
        "name": project.name,
        "up": project.running_count(),
        "total": len(project.containers),
        "ram": int(project.get_memory_usage() // MB),
        "cpu": round(project.get_cpu_usage(), 1),
    }


@_serialized
def server() -> dict[str, Any]:
    """The projects in the order of the bot's Docker screen, with the server's RAM and CPU."""
    manager = _docker()
    manager.update_stats()
    containers = list(manager.containers_dict.values())
    return {
        "up": sum(1 for c in containers if c.is_running()),
        "total": len(containers),
        "ram": {"used": int(manager.get_memory_used() // MB), "total": int(manager.get_memory_total() // MB)},
        "cpu": round(manager.get_cpu_used(), 1),
        "problems": _problems(manager),
        "asleep": _asleep(manager),
        "projects": [_project(p) for _, p in manager.sorted_projects()],
    }


@_serialized
def project(name: str) -> dict[str, Any]:
    """One project and its containers, running first."""
    found = _docker().get_project_by_key(name)
    if found is None:
        raise UnknownProject(name)
    found.update_stats()
    return {
        **_project(found),
        "containers": [
            {
                "name": c.get_name(),
                "running": c.is_running(),
                "ram": int(c.get_memory_usage() // MB),
                "cpu": round(c.get_cpu_usage(), 1),
                "uptime": c.get_uptime(),
                "on_demand": c.is_on_demand(),
                "self": _is_self(c),
            }
            for c in found.sorted_containers()
        ],
    }


def _details(manager: DockerManager, c: DockerContainer) -> dict[str, Any]:
    """One container in full for its own screen: the list's figures, plus what only it shows."""
    running = c.is_running()
    if running:
        c.update_stats()
    return {
        "name": c.get_name(),
        "project": c.get_project_name(),
        "running": running,
        "on_demand": c.is_on_demand(),
        "self": _is_self(c),
        "ram": int(c.get_memory_usage() // MB) if running else 0,
        "ram_total": int(manager.get_memory_total() // MB),
        "cpu": round(c.get_cpu_usage(), 1) if running else 0.0,
        "uptime": c.get_uptime(),
        "restarts": c.get_restarts(),
        "ports": sorted(c.get_open_ports()),
        "image": c.get_image(),
    }


def _found(manager: DockerManager, name: str) -> DockerContainer:
    container = manager.get_container_by_key(name)
    if container is None:
        raise UnknownContainer(name)
    return container


@_serialized
def container(name: str) -> dict[str, Any]:
    manager = _docker()
    return _details(manager, _found(manager, name))


# What the watch may do to a container: restart, stop, start. Each answers the container in full, as
# its screen shows it after the action.
_ACTIONS: dict[str, Callable[[DockerContainer], None]] = {
    "restart": lambda c: c.container.restart(timeout=10),
    "stop": lambda c: c.container.stop(timeout=10),
    "start": lambda c: c.container.start(),
}


@_serialized
def act(action: str, name: str) -> dict[str, Any]:
    manager = _docker()
    found = _found(manager, name)
    if _is_self(found):
        raise OwnContainer(name)
    logger.info("Watch: %s container %s", action, name)
    try:
        _ACTIONS[action](found)
        found.reload()
    except NotFound:
        raise UnknownContainer(name) from None
    return _details(manager, found)


def restart(name: str) -> dict[str, Any]:
    return act("restart", name)

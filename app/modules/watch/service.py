"""What the watch shows, as plain dicts: small, because every byte crosses Bluetooth.

Docker calls block: the routes run these in a thread. GitHub is async and cached for a minute, so a
watch that opens often does not cost a request per repo each time. Nothing here knows HTTP.
"""

import asyncio
import logging
import socket
import time
from datetime import datetime
from typing import Any

import docker
from docker.errors import NotFound

from app.modules.docker.container import DockerContainer
from app.modules.github.client import GithubApiError, GithubApp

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


def _server_summary() -> dict[str, int] | None:
    try:
        state = server()
    except Exception:
        logger.exception("Docker is unreachable for the watch glance")
        return None
    return {"up": state["up"], "total": state["total"]}


async def glance(app: GithubApp | None) -> dict[str, Any]:
    """One short answer for the widget and the card. A source that fails is null, never an error."""
    server_summary, ci = await asyncio.gather(asyncio.to_thread(_server_summary), _github_summary(app))
    return {"at": int(time.time()), "server": server_summary, "github": ci}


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


# ── GitHub: the newest CI run of every repo ─────────────────────────────────────

CI_TTL = 60
CI_PARALLEL = 8
CI_MAX_REPOS = 40
# The glance waits this long for GitHub, then answers from the last result (or null); the refresh
# goes on and the next glance has it.
GLANCE_WAIT = 3.0
_FAILED = {"failure", "timed_out", "startup_failure"}
# A repo answering these has no Actions to read; any other error means GitHub could not be read.
_NO_ACTIONS = {404, 409}
_ci_cache: tuple[float, dict[str, Any]] | None = None
# One refresh at a time: a glance and a /github arriving together share one fan-out.
_ci_lock = asyncio.Lock()


class GithubUnavailable(Exception):
    """The GitHub service is off or has no App key."""


def _unix(iso: str) -> int:
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _state(run: dict[str, Any]) -> str:
    if run.get("status") != "completed":
        return "running"
    conclusion = run.get("conclusion")
    if conclusion in _FAILED:
        return "failure"
    return "success" if conclusion == "success" else "other"


def _cached() -> dict[str, Any] | None:
    if _ci_cache and time.monotonic() - _ci_cache[0] < CI_TTL:
        return _ci_cache[1]
    return None


async def github(app: GithubApp | None) -> dict[str, Any]:
    """Every repo that has push runs: failures first, then running, then the newest. Cached for CI_TTL.

    Only a whole read is cached: one repo GitHub would not answer fails the call, so a rate limit
    never reads as "all green".
    """
    if app is None or not app.configured:
        raise GithubUnavailable
    if (hit := _cached()) is not None:
        return hit
    async with _ci_lock:
        if (hit := _cached()) is not None:
            return hit
        return await _read(app)


async def _read(app: GithubApp) -> dict[str, Any]:
    global _ci_cache
    repos = [r for r in await app.repos() if not r.archived][:CI_MAX_REPOS]
    gate = asyncio.Semaphore(CI_PARALLEL)

    async def one(full_name: str) -> dict[str, Any] | None:
        try:
            async with gate:
                run = await app.latest_run(full_name)
        except GithubApiError as e:
            if e.status not in _NO_ACTIONS:
                raise
            logger.info("No runs for %s: %s", full_name, e)
            return None
        if not run:
            return None
        at = _unix(str(run.get("updated_at") or ""))
        return {"name": full_name.split("/")[-1], "state": _state(run), "run": int(run["id"]), "at": at}

    found = [r for r in await asyncio.gather(*(one(r.full_name) for r in repos)) if r]
    order = {"failure": 0, "running": 1}
    found.sort(key=lambda r: (order.get(r["state"], 2), -r["at"]))
    result = {
        "failed": sum(1 for r in found if r["state"] == "failure"),
        "running": sum(1 for r in found if r["state"] == "running"),
        "total": len(found),
        "repos": found,
    }
    _ci_cache = (time.monotonic(), result)
    return result


def _swallow(task: "asyncio.Future[Any]") -> None:
    """A refresh the glance stopped waiting for: its failure is logged, never left unread."""
    if not task.cancelled() and (e := task.exception()) and not isinstance(e, GithubUnavailable):
        logger.warning("GitHub refresh for the watch failed: %s", e)


async def _github_summary(app: GithubApp | None) -> dict[str, int] | None:
    stale = _ci_cache[1] if _ci_cache else None
    task = asyncio.ensure_future(github(app))
    task.add_done_callback(_swallow)
    ci: dict[str, Any] | None
    try:
        ci = await asyncio.wait_for(asyncio.shield(task), GLANCE_WAIT)
    except TimeoutError:
        ci = stale
    except GithubUnavailable:
        return None
    except Exception:
        logger.exception("GitHub is unreachable for the watch glance")
        return None
    if ci is None:
        return None
    return {"failed": ci["failed"], "running": ci["running"], "total": ci["total"]}


async def rerun(app: GithubApp | None, owner: str, name: str, run_id: int) -> None:
    """Rerun the failed jobs of one run; the next look at GitHub is fresh."""
    global _ci_cache
    if app is None or not app.configured:
        raise GithubUnavailable
    await app.rerun_failed(f"{owner}/{name}", run_id)
    _ci_cache = None

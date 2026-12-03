import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

if "app.core.config" not in sys.modules:
    sys.modules["app.core.config"] = MagicMock(settings=MagicMock())

import httpx
from docker.errors import NotFound
from fastapi import FastAPI

from app.modules.github.client import GithubApiError, Repo
from app.modules.watch import api as route
from app.modules.watch import service

TOKEN = "watch-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _container(name, project, status="running", cid="abcdef1234567890"):
    container = MagicMock(id=cid, status=status, attrs={"Config": {"Labels": {}}})
    container.name = name
    if project:
        container.attrs["Config"]["Labels"]["com.docker.compose.project"] = project
    return container


@pytest.fixture
def docker_client(mocker):
    client = MagicMock()
    client.containers.list.return_value = [
        _container("zebaro-core-mcp", "zebaro-core"),
        _container("neko-api", "neko", status="exited"),
        _container("zebaro-core-bot", "zebaro-core", cid="b0b0b0b0b0b0ffff"),
        _container("lonely", None),
    ]
    by_name = {c.name: c for c in client.containers.list.return_value}

    def _get(name):
        if name not in by_name:
            raise NotFound("no such container")
        return by_name[name]

    client.containers.get.side_effect = _get
    mocker.patch.object(service, "_client", client)
    mocker.patch.object(service.socket, "gethostname", return_value="b0b0b0b0b0b0")
    return client


@pytest.fixture(autouse=True)
def _fresh_state():
    route.action_limit.reset()
    service._ci_cache = None
    service._ci_lock = asyncio.Lock()
    yield
    route.action_limit.reset()
    service._ci_cache = None


def _run(run_id, status="completed", conclusion="success", updated="2026-12-03T10:00:00Z"):
    return {"id": run_id, "status": status, "conclusion": conclusion, "updated_at": updated}


@pytest.fixture
def github_app(mocker):
    """The GitHub App client: four repos, one archived, one without runs, one with Actions refusing."""
    app = MagicMock(configured=True)
    app.repos = AsyncMock(
        return_value=[
            Repo("Zebaro24/Zebaro-Core-Bot", True, False),
            Repo("Zebaro24/Zebaro-Core-Site", True, False),
            Repo("Zebaro24/Neko-API", True, False),
            Repo("Zebaro24/old", True, True),
            Repo("Zebaro24/notes", True, False),
            Repo("Zebaro24/locked", True, False),
        ]
    )
    runs = {
        "Zebaro24/Zebaro-Core-Bot": _run(11, updated="2026-12-03T12:00:00Z"),
        "Zebaro24/Zebaro-Core-Site": _run(22, conclusion="failure", updated="2026-12-01T09:00:00Z"),
        "Zebaro24/Neko-API": _run(33, status="in_progress", conclusion=None),
        "Zebaro24/notes": None,
    }

    async def latest_run(full_name):
        if full_name == "Zebaro24/locked":
            raise GithubApiError("GET runs: 404", 404)
        return runs[full_name]

    app.latest_run = AsyncMock(side_effect=latest_run)
    app.rerun_failed = AsyncMock()
    mocker.patch.object(route, "_github_app", return_value=app)
    return app


@pytest.fixture
def call(mocker, docker_client):
    mocker.patch.object(route, "settings", MagicMock(watch_api_token=TOKEN, gh_owner="Zebaro24"))
    if not isinstance(route._github_app, MagicMock):
        mocker.patch.object(route, "_github_app", return_value=None)
    app = FastAPI()
    app.include_router(route.router, prefix="/watch")

    async def _call(method, path, content=b"", headers=None):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://bot.zebaro.dev") as client:
            return await client.request(method, path, content=content, headers=AUTH if headers is None else headers)

    return _call


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
async def test_every_route_refuses_without_the_token(call, headers):
    routes = (
        ("GET", "/watch/glance"),
        ("GET", "/watch/server"),
        ("POST", "/watch/server/restart"),
        ("GET", "/watch/github"),
        ("POST", "/watch/github/rerun"),
    )
    for method, path in routes:
        assert (await call(method, path, content=b"not json", headers=headers)).status_code == 401


@pytest.mark.asyncio
async def test_an_unset_token_refuses_even_an_empty_bearer(call, mocker):
    mocker.patch.object(route, "settings", MagicMock(watch_api_token=""))
    assert (await call("GET", "/watch/glance", headers={"Authorization": "Bearer "})).status_code == 401


@pytest.mark.asyncio
async def test_server_lists_containers_by_project_then_name(call):
    body = (await call("GET", "/watch/server")).json()

    assert body["up"] == 3 and body["total"] == 4
    assert [(c["project"], c["name"], c["running"]) for c in body["containers"]] == [
        ("Lonely", "lonely", True),
        ("Neko", "neko-api", False),
        ("Zebaro-Core", "zebaro-core-bot", True),
        ("Zebaro-Core", "zebaro-core-mcp", True),
    ]


@pytest.mark.asyncio
async def test_glance_is_the_counts_and_a_time(github_app, call):
    body = (await call("GET", "/watch/glance")).json()

    assert body["server"] == {"up": 3, "total": 4}
    assert body["github"] == {"failed": 1, "running": 1, "total": 3}
    assert isinstance(body["at"], int)


@pytest.mark.asyncio
async def test_glance_has_null_github_while_the_service_is_off(call):
    assert (await call("GET", "/watch/glance")).json()["github"] is None


@pytest.mark.asyncio
async def test_docker_down_is_null_in_glance_and_503_in_server(call, docker_client):
    docker_client.containers.list.side_effect = ConnectionError("socket gone")

    assert (await call("GET", "/watch/glance")).json()["server"] is None
    assert (await call("GET", "/watch/server")).status_code == 503


@pytest.mark.asyncio
async def test_restart_restarts_and_reports_the_state(call, docker_client):
    response = await call("POST", "/watch/server/restart", content=b'{"name": "zebaro-core-mcp"}')

    assert response.status_code == 200
    assert response.json() == {"name": "zebaro-core-mcp", "running": True}
    docker_client.containers.get("zebaro-core-mcp").restart.assert_called_once_with(timeout=10)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "status"),
    [
        (b'{"name": "ghost"}', 404),
        (b'{"name": "zebaro-core-bot"}', 409),
        (b'{"name": ""}', 422),
        (b'{"name": "../x"}', 422),
        (b"{}", 422),
    ],
)
async def test_restart_refuses(call, docker_client, content, status):
    assert (await call("POST", "/watch/server/restart", content=content)).status_code == status
    docker_client.containers.get("zebaro-core-bot").restart.assert_not_called()


@pytest.mark.asyncio
async def test_restarts_past_the_hourly_limit_are_429(call):
    for _ in range(30):
        assert (await call("POST", "/watch/server/restart", content=b'{"name": "zebaro-core-mcp"}')).status_code == 200
    assert (await call("POST", "/watch/server/restart", content=b'{"name": "zebaro-core-mcp"}')).status_code == 429


@pytest.mark.asyncio
async def test_a_docker_failure_on_restart_is_503(call, docker_client):
    docker_client.containers.get("zebaro-core-mcp").restart.side_effect = RuntimeError("daemon said no")

    assert (await call("POST", "/watch/server/restart", content=b'{"name": "zebaro-core-mcp"}')).status_code == 503


@pytest.mark.asyncio
async def test_github_lists_failures_first_then_running_then_newest(github_app, call):
    body = (await call("GET", "/watch/github")).json()

    assert (body["failed"], body["running"], body["total"]) == (1, 1, 3)
    assert [(r["name"], r["state"], r["run"]) for r in body["repos"]] == [
        ("Zebaro-Core-Site", "failure", 22),
        ("Neko-API", "running", 33),
        ("Zebaro-Core-Bot", "success", 11),
    ]
    assert body["repos"][2]["at"] == 1796299200


@pytest.mark.asyncio
async def test_github_is_cached_for_a_minute(github_app, call):
    await call("GET", "/watch/github")
    await call("GET", "/watch/github")

    assert github_app.repos.await_count == 1


@pytest.mark.asyncio
async def test_github_off_or_unreachable_is_503(call, mocker, github_app):
    github_app.repos.side_effect = GithubApiError("GET /installation/repositories: 502")
    assert (await call("GET", "/watch/github")).status_code == 503

    mocker.patch.object(route, "_github_app", return_value=None)
    assert (await call("GET", "/watch/github")).status_code == 503


@pytest.mark.asyncio
async def test_rerun_reruns_the_failed_jobs_and_drops_the_cache(github_app, call):
    await call("GET", "/watch/github")
    response = await call("POST", "/watch/github/rerun", content=b'{"name": "Zebaro-Core-Site", "run": 22}')

    assert response.status_code == 200 and response.json() == {"ok": True}
    github_app.rerun_failed.assert_awaited_once_with("Zebaro24/Zebaro-Core-Site", 22)
    assert service._ci_cache is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content",
    [
        b'{"name": "../x", "run": 1}',
        b'{"name": "a/b", "run": 1}',
        b'{"name": "..", "run": 1}',
        b'{"name": "x", "run": 0}',
        b"{}",
    ],
)
async def test_rerun_refuses_a_bad_body(github_app, call, content):
    assert (await call("POST", "/watch/github/rerun", content=content)).status_code == 422
    github_app.rerun_failed.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_refused_rerun_is_503(github_app, call):
    github_app.rerun_failed.side_effect = GithubApiError("POST rerun: 403")
    assert (await call("POST", "/watch/github/rerun", content=b'{"name": "x", "run": 5}')).status_code == 503


@pytest.mark.asyncio
async def test_a_rate_limited_repo_fails_the_read_instead_of_reading_green(github_app, call):
    github_app.latest_run.side_effect = GithubApiError("GET runs: 403", 403)

    assert (await call("GET", "/watch/github")).status_code == 503
    assert (await call("GET", "/watch/glance")).json()["github"] is None
    assert service._ci_cache is None


@pytest.mark.asyncio
async def test_a_slow_github_leaves_the_glance_with_the_last_counts(github_app, call, mocker):
    last = (await call("GET", "/watch/github")).json()
    service._ci_cache = (-1000.0, last)  # long expired
    mocker.patch.object(service, "GLANCE_WAIT", 0.01)
    release = asyncio.Event()

    async def slow_repos():
        await release.wait()
        return []

    github_app.repos.side_effect = slow_repos
    body = (await call("GET", "/watch/glance")).json()
    release.set()

    assert body["github"] == {"failed": 1, "running": 1, "total": 3}


@pytest.mark.asyncio
async def test_two_reads_at_once_share_one_trip_to_github(github_app):
    await asyncio.gather(service.github(github_app), service.github(github_app))

    assert github_app.repos.await_count == 1

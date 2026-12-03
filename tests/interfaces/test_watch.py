import sys
from unittest.mock import MagicMock

import pytest

if "app.core.config" not in sys.modules:
    sys.modules["app.core.config"] = MagicMock(settings=MagicMock())

import httpx
from docker.errors import NotFound
from fastapi import FastAPI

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
def _fresh_limit():
    route.restart_limit.reset()
    yield
    route.restart_limit.reset()


@pytest.fixture
def call(mocker, docker_client):
    mocker.patch.object(route, "settings", MagicMock(watch_api_token=TOKEN))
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
    for method, path in (("GET", "/watch/glance"), ("GET", "/watch/server"), ("POST", "/watch/server/restart")):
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
async def test_glance_is_the_count_and_a_time(call):
    body = (await call("GET", "/watch/glance")).json()

    assert body["server"] == {"up": 3, "total": 4}
    assert isinstance(body["at"], int)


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

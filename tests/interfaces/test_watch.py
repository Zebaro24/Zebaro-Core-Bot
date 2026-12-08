import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock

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
MB = 1024 * 1024
BOT_ID = "b0b0b0b0b0b0ffff"


def _stats(ram_mb):
    """docker stats of one container: `ram_mb` of memory, 20 % of one core."""
    return {
        "memory_stats": {"usage": ram_mb * MB, "stats": {}},
        "cpu_stats": {"cpu_usage": {"total_usage": 200, "percpu_usage": [1, 1]}, "system_cpu_usage": 2000},
        "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
    }


def _container(name, project, running=True, ram_mb=100, cid="abcdef1234567890", restart="unless-stopped", status=None):
    labels = {"com.docker.compose.project": project} if project else {}
    container = MagicMock(id=cid, status=status or ("running" if running else "exited"))
    container.name = name
    container.attrs = {
        "Config": {"Labels": labels, "Image": "img"},
        "State": {"StartedAt": "2026-12-03T10:00:00Z"},
        "RestartCount": 0,
        "NetworkSettings": {"Ports": {}},
        "HostConfig": {"RestartPolicy": {"Name": restart}},
    }
    container.stats.return_value = _stats(ram_mb)
    return container


@pytest.fixture
def docker_client(mocker):
    client = MagicMock()
    client.containers.list.return_value = [
        _container("zebaro-core-bot", "zebaro-core", ram_mb=300, cid=BOT_ID),
        _container("zebaro-core-mcp", "zebaro-core", ram_mb=200),
        _container("neko-api", "neko", ram_mb=50),
        # Docker cannot keep it up: a crash loop is the one problem.
        _container("neko-bot", "neko", running=False, status="restarting"),
        _container("mc-survival", "minecraft", running=False),
        # The mc-manager bot starts its server on demand: stopped is its rest, not a problem.
        _container("mc-manager-bot", "starter-minecraft", ram_mb=40),
        _container("mc-stoneblock4", "starter-minecraft", running=False, restart="no"),
    ]
    client.info.return_value = {"MemTotal": 8 * 1024 * MB}
    mocker.patch("app.modules.docker.manager.docker.from_env", return_value=client)
    mocker.patch.object(service, "_manager", None)
    mocker.patch.object(service.socket, "gethostname", return_value=BOT_ID[:12])
    return client


def _by_name(client, name):
    return next(c for c in client.containers.list.return_value if c.name == name)


@pytest.fixture(autouse=True)
def _fresh_limit():
    route.action_limit.reset()
    yield
    route.action_limit.reset()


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
    routes = (
        ("GET", "/watch/glance"),
        ("GET", "/watch/server"),
        ("GET", "/watch/server/projects/Neko"),
        ("POST", "/watch/server/restart"),
    )
    for method, path in routes:
        assert (await call(method, path, content=b"not json", headers=headers)).status_code == 401


@pytest.mark.asyncio
async def test_an_unset_token_refuses_even_an_empty_bearer(call, mocker):
    mocker.patch.object(route, "settings", MagicMock(watch_api_token=""))
    assert (await call("GET", "/watch/glance", headers={"Authorization": "Bearer "})).status_code == 401


@pytest.mark.asyncio
async def test_glance_counts_containers_and_names_half_down_projects(call, docker_client):
    body = (await call("GET", "/watch/glance")).json()
    assert body["lights"] is None  # Smart Life not signed in: no climate, the rest as ever

    assert body["server"] == {"up": 4, "total": 7, "problems": ["Neko"]}
    assert isinstance(body["at"], int)
    # No stats in a glance: they take seconds per container.
    assert not any(c.stats.called for c in docker_client.containers.list.return_value)


@pytest.mark.asyncio
async def test_server_lists_projects_as_the_bots_docker_screen(call):
    body = (await call("GET", "/watch/server")).json()

    assert (body["up"], body["total"], body["problems"]) == (4, 7, ["Neko"])
    assert body["asleep"] == ["Minecraft", "Starter-Minecraft"]
    assert body["ram"]["total"] == 8192
    # Working projects first, the heaviest on top; a project with nothing running last.
    assert [(p["name"], p["up"], p["total"], p["ram"]) for p in body["projects"]] == [
        ("Zebaro-Core", 2, 2, 500),
        ("Neko", 1, 2, 150),
        ("Starter-Minecraft", 1, 2, 140),
        ("Minecraft", 0, 1, 100),
    ]
    assert body["projects"][0]["cpu"] == 40.0


@pytest.mark.asyncio
async def test_a_project_lists_its_containers_running_first_and_marks_the_bot(call):
    body = (await call("GET", "/watch/server/projects/Zebaro-Core")).json()

    assert (body["name"], body["up"], body["total"]) == ("Zebaro-Core", 2, 2)
    assert [(c["name"], c["running"], c["ram"], c["self"]) for c in body["containers"]] == [
        ("zebaro-core-bot", True, 300, True),
        ("zebaro-core-mcp", True, 200, False),
    ]
    assert body["containers"][0]["uptime"] > 0

    neko = (await call("GET", "/watch/server/projects/Neko")).json()
    assert [(c["name"], c["running"]) for c in neko["containers"]] == [("neko-api", True), ("neko-bot", False)]
    assert neko["containers"][1]["uptime"] == 0
    assert not neko["containers"][1]["on_demand"]

    mc = (await call("GET", "/watch/server/projects/Starter-Minecraft")).json()
    assert [(c["name"], c["running"], c["on_demand"]) for c in mc["containers"]] == [
        ("mc-manager-bot", True, False),
        ("mc-stoneblock4", False, True),
    ]


@pytest.mark.asyncio
async def test_the_list_and_the_glance_at_once_do_not_race(call, docker_client):
    """The watch asks for both together; one shared DockerManager must not be rebuilt mid-read."""
    import asyncio
    import time as clock

    def slow_stats(**_):
        clock.sleep(0.05)  # docker stats takes seconds: wide open for a rebuild in between
        return _stats(100)

    for c in docker_client.containers.list.return_value:
        c.stats.side_effect = slow_stats

    server, glance = await asyncio.gather(call("GET", "/watch/server"), call("GET", "/watch/glance"))

    assert server.status_code == 200 and glance.status_code == 200
    assert sum(p["total"] for p in server.json()["projects"]) == 7
    assert glance.json()["server"]["total"] == 7


@pytest.mark.asyncio
async def test_an_unknown_project_is_404(call):
    assert (await call("GET", "/watch/server/projects/Ghost")).status_code == 404


@pytest.mark.asyncio
async def test_docker_down_is_null_in_glance_and_503_elsewhere(call, docker_client):
    docker_client.containers.list.side_effect = ConnectionError("socket gone")

    assert (await call("GET", "/watch/glance")).json()["server"] is None
    assert (await call("GET", "/watch/server")).status_code == 503
    assert (await call("GET", "/watch/server/projects/Neko")).status_code == 503


@pytest.mark.asyncio
async def test_restart_restarts_and_reports_the_state(call, docker_client):
    response = await call("POST", "/watch/server/restart", content=b'{"name": "zebaro-core-mcp"}')

    assert response.status_code == 200
    assert response.json()["name"] == "zebaro-core-mcp" and response.json()["running"] is True
    _by_name(docker_client, "zebaro-core-mcp").restart.assert_called_once_with(timeout=10)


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
    _by_name(docker_client, "zebaro-core-bot").restart.assert_not_called()


@pytest.mark.asyncio
async def test_a_container_gone_meanwhile_is_404(call, docker_client):
    _by_name(docker_client, "neko-api").restart.side_effect = NotFound("gone")

    assert (await call("POST", "/watch/server/restart", content=b'{"name": "neko-api"}')).status_code == 404


@pytest.mark.asyncio
async def test_restarts_past_the_hourly_limit_are_429(call):
    for _ in range(30):
        assert (await call("POST", "/watch/server/restart", content=b'{"name": "zebaro-core-mcp"}')).status_code == 200
    assert (await call("POST", "/watch/server/restart", content=b'{"name": "zebaro-core-mcp"}')).status_code == 429


@pytest.mark.asyncio
async def test_a_docker_failure_on_restart_is_503(call, docker_client):
    _by_name(docker_client, "zebaro-core-mcp").restart.side_effect = RuntimeError("daemon said no")

    assert (await call("POST", "/watch/server/restart", content=b'{"name": "zebaro-core-mcp"}')).status_code == 503


# --- one container, and stopping / starting it -----------------------------------------------------


@pytest.mark.asyncio
async def test_a_container_in_full_for_its_screen(call):
    body = (await call("GET", "/watch/server/containers/zebaro-core-mcp")).json()

    assert (body["name"], body["project"], body["running"], body["self"]) == (
        "zebaro-core-mcp",
        "Zebaro-Core",
        True,
        False,
    )
    assert (body["ram"], body["ram_total"], body["cpu"]) == (200, 8192, 20.0)
    assert (body["restarts"], body["ports"], body["image"], body["on_demand"]) == (0, [], "img", False)
    assert body["uptime"] > 0

    asleep = (await call("GET", "/watch/server/containers/mc-stoneblock4")).json()
    assert (asleep["running"], asleep["on_demand"], asleep["ram"], asleep["uptime"]) == (False, True, 0, 0)

    assert (await call("GET", "/watch/server/containers/ghost")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(("action", "docker_call"), [("stop", "stop"), ("start", "start")])
async def test_stop_and_start_answer_the_container_in_full(call, docker_client, action, docker_call):
    response = await call("POST", f"/watch/server/{action}", content=b'{"name": "zebaro-core-mcp"}')

    assert response.status_code == 200
    assert response.json()["name"] == "zebaro-core-mcp" and "ram_total" in response.json()
    getattr(_by_name(docker_client, "zebaro-core-mcp"), docker_call).assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["stop", "start", "restart"])
async def test_the_bot_never_stops_itself(call, docker_client, action):
    assert (await call("POST", f"/watch/server/{action}", content=b'{"name": "zebaro-core-bot"}')).status_code == 409
    _by_name(docker_client, "zebaro-core-bot").stop.assert_not_called()


# --- the job search ---------------------------------------------------------------------------------


def _job(hours_ago, moderation="sent", status="pending"):
    from datetime import datetime, timedelta

    from app.core.sql import new_id

    return {
        "_id": new_id(),
        "platform_name": "Dou",
        "title": "Python Developer",
        "company": "Acme",
        "link": f"https://jobs.dou.ua/vacancies/{new_id()}/",
        "found_at": datetime.utcnow() - timedelta(hours=hours_ago),
        "moderation": moderation,
        "user_status": status,
    }


@pytest.mark.asyncio
async def test_the_day_and_what_waits_for_the_owner(sql_db):
    from datetime import datetime

    from app.modules.jobs import store
    from app.modules.jobs.collect.runs import new_counts, record_run
    from app.modules.watch import jobs

    await store.put([
        _job(1, "top"), _job(1, "sent"), _job(1, "review"), _job(1, "rejected_by_filter"),
        _job(1, "sent", "applied"),  # decided: not waiting
        _job(24 * 10, "sent"),  # older than a week: let go, not waiting
    ])  # fmt: skip
    counts = {"Dou": {**new_counts(), "searches": 2, "cards": 30}}
    await record_run(counts, browser_down=False, home_down=False, now=datetime.now())

    day = await jobs.day()

    assert day["waiting"] == {"hot": 2, "review": 1}
    today = day["today"]
    assert (today["runs"], today["hot"], today["review"], today["filtered"], today["down"]) == (1, 3, 1, 1, None)
    # Two weeks, today last: the four 🔥 found in them (not the 👀, not the filtered); no answer yet.
    chart = day["chart"]
    assert [len(v) for v in chart.values()] == [14, 14, 14]
    assert sum(chart["hot"]) == 4 and sum(chart["answers"]) == 0

    funnel = await jobs.stats(7)
    assert (funnel["days"], funnel["found"], funnel["filtered"], funnel["applied"]) == (7, 5, 1, 1)
    assert (await jobs.stats(0))["found"] == 6

    assert await jobs.glance() == {"hot": 2, "review": 1, "alert": False}


@pytest.mark.asyncio
async def test_no_run_today_is_zeros_not_an_error(sql_db):
    from app.modules.watch import jobs

    today = await jobs.today()
    assert (today["runs"], today["cards"], today["down"]) == (0, 0, None)


@pytest.mark.asyncio
async def test_the_job_routes_say_503_when_the_database_is_down(call, mocker):
    from app.modules.watch import jobs

    mocker.patch.object(jobs, "waiting", side_effect=RuntimeError("down"))
    assert (await call("GET", "/watch/jobs")).status_code == 503
    # The glance stays up: its job part is null.
    glance = await call("GET", "/watch/glance")
    assert glance.status_code == 200 and glance.json()["jobs"] is None


# --- lights ------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lights_without_a_tuya_sign_in_are_503(call, mocker):
    mocker.patch.object(route.tuya, "lights", AsyncMock(return_value=None))
    assert (await call("GET", "/watch/lights")).status_code == 503


@pytest.mark.asyncio
async def test_lights_pass_the_change_on_and_refuse_a_bad_one(call, mocker):

    from app.modules.tuya.client import TuyaError

    fake = MagicMock()
    fake.read = AsyncMock(return_value={"sensors": [], "lights": []})
    fake.set = AsyncMock(return_value={"sensors": [], "lights": []})
    mocker.patch.object(route.tuya, "lights", AsyncMock(return_value=fake))

    assert (await call("GET", "/watch/lights")).json() == {"sensors": [], "lights": []}
    ok = await call("POST", "/watch/lights/b1", content=b'{"on": true, "bright": 40, "colour": {"h": 120, "s": 50}}')
    assert ok.status_code == 200
    fake.set.assert_awaited_once_with(
        "b1", on=True, bright=40, colour={"h": 120, "s": 50}, white=False, warm=None, mode=None, zone=None, preset=None
    )
    await call("POST", "/watch/lights/b1", content=b'{"zone": "dome", "preset": 3, "on": true}')
    assert (fake.set.await_args.kwargs["zone"], fake.set.await_args.kwargs["preset"]) == ("dome", 3)
    assert (await call("POST", "/watch/lights/b1", content=b'{"zone": "roof"}')).status_code == 422
    assert (await call("POST", "/watch/lights/b1", content=b'{"zone": "dome", "preset": 9}')).status_code == 422
    await call("POST", "/watch/lights/b1", content=b'{"warm": 70, "mode": "scene"}')
    assert fake.set.await_args.kwargs["warm"] == 70 and fake.set.await_args.kwargs["mode"] == "scene"
    assert (await call("POST", "/watch/lights/b1", content=b'{"mode": "disco"}')).status_code == 422

    assert (await call("POST", "/watch/lights/b1", content=b'{"bright": 0}')).status_code == 422
    fake.set.side_effect = route.tuya.UnknownLight("x")
    assert (await call("POST", "/watch/lights/x", content=b'{"on": true}')).status_code == 404
    fake.read.side_effect = TuyaError(28841101, "No permissions")
    assert (await call("GET", "/watch/lights")).status_code == 502


@pytest.mark.asyncio
async def test_the_glance_carries_the_rooms_climate_and_never_waits_on_a_slow_tuya(call, docker_client, mocker):
    fake = MagicMock()
    fake.climate = AsyncMock(return_value={"temp": 21.5, "humidity": 40.0})
    mocker.patch.object(route.tuya, "lights", AsyncMock(return_value=fake))

    assert (await call("GET", "/watch/glance")).json()["lights"] == {"temp": 21.5, "humidity": 40.0}

    async def slow():
        await asyncio.sleep(1)

    fake.climate = slow
    mocker.patch.object(route, "CLIMATE_WAIT_S", 0.05)
    body = (await call("GET", "/watch/glance")).json()
    assert body["lights"] is None and body["server"]["total"] == 7


@pytest.mark.parametrize(
    ("status", "restart", "state", "down"),
    [
        ("exited", "unless-stopped", {"ExitCode": 0}, False),  # stopped by hand
        ("exited", "always", {"ExitCode": 143}, False),
        ("restarting", "always", {"Restarting": True}, True),  # a crash loop
        ("dead", "unless-stopped", {}, True),
        ("exited", "unless-stopped", {"Error": "port is already allocated"}, True),  # could not start
        ("exited", "on-failure", {"ExitCode": 1}, True),
        ("exited", "on-failure", {"ExitCode": 143}, False),  # docker stop
        ("exited", "on-failure", {"ExitCode": 137, "OOMKilled": True}, True),
        ("exited", "no", {"ExitCode": 1}, False),  # on demand
    ],
)
def test_down_is_only_what_docker_cannot_keep_up(status, restart, state, down):
    from app.modules.docker.container import DockerContainer

    raw = _container("c", "p", status=status, restart=restart)
    raw.attrs["State"] = {**raw.attrs["State"], **state}
    container = DockerContainer.__new__(DockerContainer)
    container.container = raw
    assert container.is_down() is down

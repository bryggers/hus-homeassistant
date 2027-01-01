"""Test everything together over real HTTP.

A small server plays Hus as its API contract describes it. When it is given access to
Home Assistant, it opens a WebSocket with the token and does there what Hus does: it
reads the registries, follows the states, and starts a script. This proves the rights of
that token. Whether a routine has worked is decided by the states, like in Hus.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable, Generator
import json
from typing import Any
from unittest.mock import patch

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
import pytest
from pytest_homeassistant.common import async_capture_events
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.hus.const import (
    CONF_CONNECT_HOME_ASSISTANT,
    CONF_HOME_ASSISTANT_URL,
    CONF_POLLING_INTERVAL,
    DOMAIN,
    EVENT_HUS,
)
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_API_KEY, CONF_URL, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component

from .conftest import (
    API_KEY,
    FULL_INFO,
    HOUSE_DISCONNECTED,
    INSTANCE_ID,
    check,
    get_state,
    house,
    opening,
    routine,
)

CAMERAS = "input_boolean.cameras"
STARTED_AT = "2026-12-22T21:41:07.000Z"


class HomeAssistantClient:
    """Connection to Home Assistant with the token Hus was given."""

    def __init__(self, url: str, token: str) -> None:
        """Start without a connection."""
        self._url = url
        self._token = token
        self._session = ClientSession()
        self._number = 0

    async def open(self) -> bool:
        """Log in, and return whether Home Assistant accepts the token."""
        self._socket = await self._session.ws_connect(f"{self._url}/api/websocket")
        assert (await self._socket.receive_json())["type"] == "auth_required"
        await self._socket.send_json({"type": "auth", "access_token": self._token})
        accepted: bool = (await self._socket.receive_json())["type"] == "auth_ok"
        return accepted

    async def close(self) -> None:
        """Close the connection."""
        await self._socket.close()
        await self._session.close()

    async def ask(self, command: str, **data: Any) -> dict[str, Any]:
        """Send a command and return its result, which events may come before."""
        self._number += 1
        await self._socket.send_json({"id": self._number, "type": command, **data})
        while True:
            message: dict[str, Any] = await self._socket.receive_json()
            if message["type"] == "result" and message["id"] == self._number:
                return message

    async def states(self) -> dict[str, str]:
        """Return the states of all entities."""
        result = (await self.ask("get_states"))["result"]
        return {state["entity_id"]: state["state"] for state in result}


class FakeHus:
    """The part of Hus this integration talks to."""

    def __init__(self) -> None:
        """Start without a connection, like a Hus that has just been installed."""
        self.home_assistant: HomeAssistantClient | None = None
        self.answers: dict[str, bool] = {}
        self.started = False
        self.cameras = STATE_OFF
        self.openings: tuple[dict[str, Any], ...] = ()
        self.moved: list[dict[str, Any]] = []
        self._streams: set[asyncio.Queue[tuple[str, dict[str, Any]] | None]] = set()

    def app(self) -> web.Application:
        """Return the routes under /api/v1."""

        @web.middleware
        async def _check_request(request: web.Request, handler: Any) -> web.StreamResponse:
            if request.headers.get("Authorization") != f"Bearer {API_KEY}":
                return web.json_response({"fehler": "Ungültiger Schlüssel"}, status=401)
            if request.method != "GET" and request.content_type != "application/json":
                message = f"Cross-site {request.method} form submissions are forbidden"
                return web.json_response({"message": message}, status=403)
            response: web.StreamResponse = await handler(request)
            return response

        app = web.Application(middlewares=[_check_request])
        for path, get_payload in {
            "info": lambda: FULL_INFO,
            "haus": self._house,
            "ablaeufe": lambda: {"ablaeufe": [self._routine()] if self.home_assistant else []},
            "ablaeufe/gute-nacht": lambda: {"ablauf": self._routine()},
            "verbund": self._connection,
        }.items():

            async def _get(_: web.Request, get_payload: Any = get_payload) -> web.Response:
                return web.json_response(get_payload())

            app.router.add_get(f"/api/v1/{path}", _get)
        app.router.add_get("/api/v1/ereignisse", self._stream)
        app.router.add_post("/api/v1/ablaeufe/gute-nacht/starten", self._start)
        app.router.add_post("/api/v1/schalten", self._switch)
        app.router.add_post("/api/v1/verbund", self._connect)
        app.router.add_delete("/api/v1/verbund/home_assistant", self._disconnect)
        app.on_shutdown.append(self._shut_down)
        return app

    async def _shut_down(self, _: web.Application) -> None:
        """End open streams, the server would wait a minute for them otherwise."""
        for queue in self._streams:
            queue.put_nowait(None)
        if self.home_assistant is not None:
            await self.home_assistant.close()

    def emit(self, name: str, data: dict[str, Any] | None = None) -> None:
        """Tell everybody who listens."""
        for queue in self._streams:
            queue.put_nowait((name, data or {}))

    def _house(self) -> dict[str, Any]:
        return house(*self.openings) if self.home_assistant is not None else HOUSE_DISCONNECTED

    def _connection(self) -> dict[str, Any]:
        state = "verbunden" if self.home_assistant is not None else "aus"
        return {"home_assistant": {"stand": state, "url": None, "fest": False}}

    def _routine(self) -> dict[str, Any]:
        """Return the routine, judged by the state of the cameras."""
        if not self.started:
            return routine("gute-nacht", "Ins Bett gehen")
        done = self.cameras == STATE_ON
        points = [check("Kameras an", "gut" if done else "wartet", *([] if done else ["Kameras"]))]
        return routine(
            "gute-nacht", "Ins Bett gehen", "fertig" if done else "laeuft", punkte=points
        )

    def _routine_event(self, state: str) -> None:
        self.emit("ablaeufe")
        self.emit(
            "ablauf",
            {
                "id": "gute-nacht",
                "name": "Ins Bett gehen",
                "stand": state,
                "haengt": [],
                "wer": "Home Assistant",
                "gestartet_am": STARTED_AT,
            },
        )

    async def _start(self, request: web.Request) -> web.Response:
        assert await request.json() == {}
        assert self.home_assistant is not None
        self.started = True
        self.emit(
            "protokoll",
            {
                "id": 1,
                "art": "ablauf",
                "geraet": {"id": "script.bedtime", "name": "Ins Bett gehen"},
                "text": "Ins Bett gehen gestartet",
                "wer": "Home Assistant",
                "am": STARTED_AT,
            },
        )
        self._routine_event("gestartet")
        self._check = asyncio.create_task(self._check_routine(self.home_assistant))
        return web.json_response({"ablauf": self._routine()})

    async def _check_routine(self, client: HomeAssistantClient) -> None:
        """Start the script in Home Assistant, and look whether it has done its job."""
        target = {"entity_id": "script.bedtime"}
        result = await client.ask("call_service", domain="script", service="turn_on", target=target)
        assert result["success"]
        while (await client.states())[CAMERAS] != STATE_ON:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        self.cameras = STATE_ON
        self._routine_event("fertig")

    async def _switch(self, request: web.Request) -> web.Response:
        self.moved.append(await request.json())
        return web.json_response({"ok": True, "hinweis": None, "ausgelassen": []})

    async def _stream(self, request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b"retry: 3000\n: verbunden\n\n")
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        self._streams.add(queue)
        try:
            while (event := await queue.get()) is not None:
                name, data = event
                await response.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
        finally:
            self._streams.discard(queue)
        return response

    async def _connect(self, request: web.Request) -> web.Response:
        """Take over the access, but only if it works."""
        body = await request.json()
        assert body["app"] == "home_assistant"
        headers = {"Authorization": f"Bearer {body['schluessel']}"}
        async with (
            ClientSession(headers=headers) as session,
            session.get(f"{body['url']}/api/config") as answer,
        ):
            if answer.status != 200:
                return web.json_response({"fehler": "Hier antwortet niemand."}, status=422)
        client = HomeAssistantClient(body["url"], body["schluessel"])
        assert await client.open()
        await self._try_out(client)
        self.home_assistant = client
        self.emit("verbund")
        return web.json_response({"app": "hus", "instanz_id": INSTANCE_ID, "version": "0.2.0"})

    async def _try_out(self, client: HomeAssistantClient) -> None:
        """Do everything Hus needs, and then what it should not be able to do."""

        async def _try(what: str, command: str, /, **data: Any) -> None:
            self.answers[what] = (await client.ask(command, **data))["success"]

        await _try("config", "get_config")
        for registry in ("area", "floor", "device", "entity"):
            await _try(f"{registry}s", f"config/{registry}_registry/list")
            await _try(
                f"{registry} changes",
                "subscribe_events",
                event_type=f"{registry}_registry_updated",
            )
        await _try("states", "get_states")
        await _try("state changes", "subscribe_entities", entity_ids=[CAMERAS])
        await _try("services", "get_services")
        await _try("rename", "config/entity_registry/update", entity_id=CAMERAS, name="Von Hus")
        await _try("restart", "call_service", domain="homeassistant", service="restart")
        await _try("event", "fire_event", event_type="hus_event")

    async def _disconnect(self, _: web.Request) -> web.Response:
        assert self.home_assistant is not None
        await self.home_assistant.close()
        self.home_assistant = None
        return web.json_response({"app": "home_assistant", "getrennt": True})


@pytest.fixture(autouse=True)
def impatient() -> Generator[None]:
    """Do not wait for real before a refresh."""
    with patch("custom_components.hus.coordinator.SSE_REFRESH_COOLDOWN", 0.02):
        yield


@pytest.fixture(autouse=True)
def no_heartbeat() -> Generator[None]:
    """Open the WebSockets of Home Assistant without a heartbeat.

    When a client closes while Home Assistant is closing as well, aiohttp starts the
    timer of the heartbeat once more, and nobody stops it. The test would fail for that.
    """
    response = web.WebSocketResponse

    def _open(**kwargs: Any) -> web.WebSocketResponse:
        kwargs["heartbeat"] = None
        return response(**kwargs)

    with patch("homeassistant.components.websocket_api.http.web.WebSocketResponse", _open):
        yield


@pytest.fixture
async def hus() -> FakeHus:
    """Return the fake Hus."""
    return FakeHus()


@pytest.fixture
async def hus_url(hus: FakeHus) -> AsyncGenerator[str]:
    """Run the fake Hus and return its address."""
    async with TestServer(hus.app()) as server:
        yield str(server.make_url("")).rstrip("/")


@pytest.fixture
async def ha_url(hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator) -> str:
    """Furnish a house with a script, and return the address of Home Assistant."""
    cameras = {"service": "input_boolean.turn_on", "target": {"entity_id": CAMERAS}}
    for component, config in (
        ("homeassistant", {}),
        ("api", {}),
        ("websocket_api", {}),
        ("config", {}),
        ("input_boolean", {"input_boolean": {"cameras": None}}),
        ("script", {"script": {"bedtime": {"sequence": [cameras]}}}),
    ):
        assert await async_setup_component(hass, component, config)
    client = await hass_client_no_auth()
    return str(client.make_url("")).rstrip("/")


async def wait_until(hass: HomeAssistant, condition: Callable[[], object]) -> None:
    """Wait for something that happens on the other side of the connection."""
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    await hass.async_block_till_done()


async def test_from_setup_to_removal(
    hass: HomeAssistant, hus: FakeHus, hus_url: str, ha_url: str
) -> None:
    """Test setting up, a routine there and back, live updates, and cleaning up."""
    received = async_capture_events(hass, EVENT_HUS)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_USER},
        data={CONF_URL: hus_url, CONF_API_KEY: API_KEY},
    )
    assert result["step_id"] == "connect"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CONNECT_HOME_ASSISTANT: "control", CONF_HOME_ASSISTANT_URL: ha_url}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED

    # The token allows everything Hus needs, but nothing an administrator would do
    refused = {name for name, success in hus.answers.items() if not success}
    assert refused == {"rename", "restart", "event"}
    assert len(hus.answers) == 15

    # Hus starts the script, sees that it has worked, and tells Home Assistant
    await wait_until(hass, lambda: entry.runtime_data.sse_connected)
    assert get_state(hass, "sensor.hus_ins_bett_gehen").state == "idle"
    response: Any = await hass.services.async_call(
        DOMAIN,
        "run_routine",
        {"routine": "Ins Bett gehen", "wait": 5},
        blocking=True,
        return_response=True,
    )
    assert response["ablauf"]["stand"] == "fertig"
    assert get_state(hass, CAMERAS).state == STATE_ON
    assert get_state(hass, "sensor.hus_ins_bett_gehen").state == "done"
    await wait_until(hass, lambda: len(received) == 3)
    assert [(event.data["event_type"], event.data.get("stand")) for event in received] == [
        ("protokoll", None),
        ("ablauf", "gestartet"),
        ("ablauf", "fertig"),
    ]
    activity = get_state(hass, "event.hus_activity")
    assert activity.attributes["event_type"] == "routine_started"
    assert get_state(hass, "event.hus_routine").attributes["event_type"] == "finished"

    # Somebody tilts a window, and Home Assistant knows without asking
    something_open = "binary_sensor.hus_something_open"
    assert get_state(hass, something_open).state == STATE_OFF
    hus.openings = (opening("Fenster Ida", "gekippt"),)
    hus.emit("haus")
    await wait_until(hass, lambda: get_state(hass, something_open).state == STATE_ON)
    assert get_state(hass, something_open).attributes["tilted"] == ["Fenster Ida"]

    await hass.services.async_call(DOMAIN, "set_covers", {"position": 0}, blocking=True)
    assert hus.moved == [{"id": "haus", "was": "pos", "wert": 0}]

    # Remove everything again, the token stops working
    assert hus.home_assistant is not None
    token = hus.home_assistant._token
    client = HomeAssistantClient(ha_url, token)
    assert await client.open()
    await client.close()
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert hus.home_assistant is None
    client = HomeAssistantClient(ha_url, token)
    assert not await client.open()
    await client.close()


async def test_forms_in_the_browser(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hus: FakeHus,
    hus_url: str,
    ha_url: str,
) -> None:
    """Test every form can be displayed, and takes what a browser sends."""
    browser = await hass_client()

    async def _send(path: str, **data: Any) -> dict[str, Any]:
        response = await browser.post(f"/api/config/config_entries/{path}", json=data)
        assert response.status == 200, await response.text()
        result: dict[str, Any] = await response.json()
        return result

    def _fields(form: dict[str, Any]) -> dict[str, Any]:
        """Return the fields of a form, each of which needs a selector to be displayed."""
        return {field["name"]: field["selector"] for field in form["data_schema"]}

    form = await _send("flow", handler=DOMAIN)
    assert _fields(form) == {
        CONF_URL: {"text": {"type": "url", "multiline": False, "multiple": False}},
        CONF_API_KEY: {"text": {"type": "password", "multiline": False, "multiple": False}},
    }
    form = await _send(f"flow/{form['flow_id']}", **{CONF_URL: hus_url, CONF_API_KEY: API_KEY})
    assert form["step_id"] == "connect"
    assert list(_fields(form)) == [CONF_CONNECT_HOME_ASSISTANT, CONF_HOME_ASSISTANT_URL]
    result = await _send(f"flow/{form['flow_id']}", **{CONF_CONNECT_HOME_ASSISTANT: "off"})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert get_state(hass, "binary_sensor.hus_something_open").state == "unknown"

    # Make up for it in the options
    menu = await _send("options/flow", handler=entry.entry_id)
    assert menu["menu_options"] == ["connect", "settings"]
    form = await _send(f"options/flow/{menu['flow_id']}", next_step_id="connect")
    assert list(_fields(form)) == [CONF_CONNECT_HOME_ASSISTANT, CONF_HOME_ASSISTANT_URL]
    result = await _send(
        f"options/flow/{form['flow_id']}",
        **{CONF_CONNECT_HOME_ASSISTANT: "control", CONF_HOME_ASSISTANT_URL: ha_url},
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert hus.home_assistant is not None
    assert get_state(hass, "binary_sensor.hus_something_open").state == STATE_OFF

    form = await _send("options/flow", handler=entry.entry_id)
    assert form["step_id"] == "settings"
    [selector] = _fields(form).values()
    assert selector["number"]["unit_of_measurement"] == "s"
    result = await _send(f"options/flow/{form['flow_id']}", **{CONF_POLLING_INTERVAL: 30})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options == {CONF_POLLING_INTERVAL: 30}
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.usefixtures("socket_enabled")
async def test_hus_does_not_reach_home_assistant(
    hass: HomeAssistant, hus: FakeHus, hus_url: str
) -> None:
    """Test an address with something else behind it is reported in the form."""
    users = await hass.auth.async_get_users()
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_USER},
        data={CONF_URL: hus_url, CONF_API_KEY: API_KEY},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        # Something answers there, but it is Hus itself
        {CONF_CONNECT_HOME_ASSISTANT: "control", CONF_HOME_ASSISTANT_URL: hus_url},
    )
    assert result["errors"] == {CONF_HOME_ASSISTANT_URL: "home_assistant_not_found"}
    assert result["description_placeholders"] == {"reason": "Hier antwortet niemand."}
    assert hus.home_assistant is None
    assert await hass.auth.async_get_users() == users


async def test_view_only_cannot_control_a_device(
    hass: HomeAssistant, hus: FakeHus, hus_url: str, ha_url: str
) -> None:
    """Let Home Assistant itself check the new user's actual access token."""
    form = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_USER},
        data={CONF_URL: hus_url, CONF_API_KEY: API_KEY},
    )
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {CONF_CONNECT_HOME_ASSISTANT: "read", CONF_HOME_ASSISTANT_URL: ha_url}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    try:
        assert hus.home_assistant is not None
        assert hus.answers["states"]
        assert hus.answers["state changes"]
        answer = await hus.home_assistant.ask(
            "call_service", domain="input_boolean", service="turn_on", target={"entity_id": CAMERAS}
        )
        assert not answer["success"]
        assert (await hus.home_assistant.states())[CAMERAS] == "off"
    finally:
        await hass.config_entries.async_remove(result["result"].entry_id)

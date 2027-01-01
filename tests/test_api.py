"""Unit tests for the async Hus API client and SSE parser."""

from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any, Self

import aiohttp
import pytest
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.hus.api import (
    HusApiClient,
    HusApiError,
    HusAuthError,
    HusBadRequestError,
    HusConflictError,
    HusConnectionError,
    HusForbiddenError,
    HusNotFoundError,
    HusUnprocessableError,
    HusWrongAppError,
)
from custom_components.hus.models import HusHouse, HusRoutine
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .conftest import (
    API,
    API_KEY,
    BASE_URL,
    BEDTIME_DONE,
    BEDTIME_RUNNING,
    BEDTIME_STUCK,
    FULL_INFO,
    HOUSE_DISCONNECTED,
    HOUSE_PAYLOAD,
    INFO_PAYLOAD,
    LEAVING,
    ROUTINES_PAYLOAD,
    check,
    connection,
    house,
    lock,
    mock_standard_endpoints,
    opening,
    requests,
    routine,
    silent,
)


@pytest.fixture
async def client(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> HusApiClient:
    """Return a client whose address has a trailing slash."""
    return HusApiClient(f"{BASE_URL}/", API_KEY, async_get_clientsession(hass))


async def test_read_endpoints(client: HusApiClient, aioclient_mock: AiohttpClientMocker) -> None:
    """Test every GET endpoint and the bearer header."""
    mock_standard_endpoints(aioclient_mock, info=FULL_INFO)
    assert client.base_url == BASE_URL

    info = await client.async_get_info()
    assert info.version == "0.2.0"
    assert info.haushalt_name is None
    assert info.link == "https://hus.example.net"
    assert info.is_read_only is False
    assert info.funktionen.schalten is True

    # The answer of an action is what Hus sent, with nothing lost or reformatted
    assert (await client.async_get_house()).to_dict() == HOUSE_PAYLOAD
    routines = await client.async_get_routines()
    assert [item.to_dict() for item in routines] == ROUTINES_PAYLOAD["ablaeufe"]
    assert (await client.async_get_routine("gute-nacht")).to_dict() == BEDTIME_STUCK

    connected = await client.async_get_connection()
    assert (connected.stand, connected.fest) == ("verbunden", False)

    assert all(
        call[3]["Authorization"] == f"Bearer {API_KEY}" for call in aioclient_mock.mock_calls
    )


async def test_write_endpoints(client: HusApiClient, aioclient_mock: AiohttpClientMocker) -> None:
    """Test every write endpoint, the body it sends, and that all of them have a type."""
    left_out = {"id": "cover.rollladen_2", "name": "Rollladen 2", "grund": "tuer_offen"}
    aioclient_mock.post(f"{API}/ablaeufe/gute-nacht/starten", json={"ablauf": BEDTIME_RUNNING})
    aioclient_mock.post(
        f"{API}/ablaeufe/gute-nacht/nachholen",
        json={"versucht": ["Garagentor"], "ablauf": BEDTIME_RUNNING},
    )
    aioclient_mock.post(
        f"{API}/schalten", json={"ok": True, "hinweis": "Bleibt oben.", "ausgelassen": [left_out]}
    )
    aioclient_mock.post(f"{API}/verbund", json={"app": "hus"})
    aioclient_mock.delete(f"{API}/verbund/home_assistant", json={"getrennt": True})

    assert (await client.async_start_routine("gute-nacht")).stand == "laeuft"
    result = await client.async_retry_routine("gute-nacht")
    assert result.to_dict() == {
        "versucht": ["Garagentor"],
        "ablauf": {**BEDTIME_RUNNING, "wer": None},
    }
    moved = await client.async_set_covers("raum:kueche", 30)
    assert moved.to_dict() == {"hinweis": "Bleibt oben.", "ausgelassen": [left_out]}
    assert requests(aioclient_mock, "POST", "/schalten") == [
        {"id": "raum:kueche", "was": "pos", "wert": 30}
    ]

    await client.async_connect_home_assistant(url="http://ha", access_token="t")
    await client.async_connect_home_assistant(url="http://ha", access_token="t", replace=True)
    connect = {"app": "home_assistant", "url": "http://ha", "schluessel": "t", "nur_lesen": True}
    assert requests(aioclient_mock, "POST", "/verbund") == [
        {**connect, "ersetzen": False},
        {**connect, "ersetzen": True},
    ]
    await client.async_disconnect_home_assistant()
    assert len(requests(aioclient_mock, "DELETE", "/verbund/home_assistant")) == 1

    # SvelteKit takes a request without a type for a form of another website
    assert {call[3]["Content-Type"] for call in aioclient_mock.mock_calls} == {"application/json"}


async def test_ids_are_quoted(client: HusApiClient, aioclient_mock: AiohttpClientMocker) -> None:
    """Test an ID cannot lead to another path."""
    aioclient_mock.get(f"{API}/ablaeufe/..%2Fverbund", json={"ablauf": LEAVING})
    assert (await client.async_get_routine("../verbund")).id == "aus-dem-haus"


@pytest.mark.parametrize(
    ("status", "body", "expected", "message"),
    [
        (400, {"fehler": "Diesen Raum gibt es nicht."}, HusBadRequestError, None),
        (401, {"fehler": "Dieser Schlüssel gilt nicht."}, HusAuthError, None),
        (403, {"fehler": "Dieser Schlüssel darf nur lesen."}, HusForbiddenError, None),
        (404, {"fehler": "Diesen Ablauf gibt es nicht."}, HusNotFoundError, None),
        (409, {"fehler": "Hier hängt gerade nichts."}, HusConflictError, None),
        (422, {"fehler": "Kein Home Assistant"}, HusUnprocessableError, None),
        (503, {"fehler": "Home Assistant startet gerade."}, HusConnectionError, None),
        (500, {"fehler": ""}, HusConnectionError, "HTTP 500"),
        (502, ["kaputt"], HusConnectionError, "HTTP 502"),
    ],
)
async def test_error_mapping(
    client: HusApiClient,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    body: Any,
    expected: type[HusApiError],
    message: str | None,
) -> None:
    """Test HTTP errors map to typed exceptions with the message of the server."""
    aioclient_mock.get(f"{API}/haus", status=status, json=body)
    with pytest.raises(expected) as err:
        await client.async_get_house()
    assert type(err.value) is expected
    assert err.value.message == (message or body["fehler"])
    assert err.value.status == status


@pytest.mark.parametrize(
    "answer",
    [
        {"exc": aiohttp.ClientError("offline")},
        {"exc": TimeoutError()},
        {"text": "not-json"},
        {"json": ["not", "an", "object"]},
        {"json": {"stand": "verbunden"}},
        {"json": {**HOUSE_PAYLOAD, "zahlen": None}},
    ],
)
async def test_unusable_answers(
    client: HusApiClient, aioclient_mock: AiohttpClientMocker, answer: dict[str, Any]
) -> None:
    """Test network errors and malformed answers all count as no connection."""
    aioclient_mock.get(f"{API}/haus", **answer)
    with pytest.raises(HusConnectionError) as err:
        await client.async_get_house()
    assert err.value.status is None
    assert API_KEY not in str(err.value)


async def test_error_page_without_json(
    client: HusApiClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test the HTML error page of a proxy."""
    aioclient_mock.get(f"{API}/haus", status=502, text="<h1>Bad Gateway</h1>")
    with pytest.raises(HusConnectionError, match="HTTP 502"):
        await client.async_get_house()


@pytest.mark.parametrize(
    "answer",
    [
        {"json": {**INFO_PAYLOAD, "app": "pleje"}},
        {"json": {}},
        # Hus 0.1 sends everything it does not know to its login page
        {"text": "<!doctype html><title>Anmelden</title>"},
    ],
)
async def test_other_app_at_the_address(
    client: HusApiClient, aioclient_mock: AiohttpClientMocker, answer: dict[str, Any]
) -> None:
    """Test a server that answers, but is not Hus or too old."""
    aioclient_mock.get(f"{API}/info", **answer)
    with pytest.raises(HusWrongAppError):
        await client.async_get_info()


async def test_optional_and_unknown_fields(
    client: HusApiClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Test everything the contract allows to be missing, null, or new."""
    minimal = {"id": "x", "name": "Kino", "stand": "pausiert", "wartet": 0, "neu": {"a": 1}}
    mock_standard_endpoints(
        aioclient_mock,
        info={"app": "hus", "version": "0.3.0", "instanz_id": "x", "neu": True},
        haus={
            **{key: value for key, value in HOUSE_DISCONNECTED.items() if key != "ungewiss"},
            "stand": "in_wartung",
            "schloesser": [{"id": "lock.x", "name": "Haustür", "stand": "zu", "neu": 1}],
            "neu": [],
        },
        ablaeufe={"ablaeufe": [minimal], "neu": 1},
        verbund={"home_assistant": {"stand": "aus"}, "neu": {}},
    )
    info = await client.async_get_info()
    assert info.link is info.ha_pfad is info.bereich is None
    assert info.is_read_only is False
    assert info.funktionen.home_assistant is False
    assert info.funktionen.schalten is True
    parsed = await client.async_get_house()
    assert parsed.is_connected is False
    # Before Hus 0.12
    assert parsed.ungewiss == []
    assert parsed.schloesser[0].tuer is None
    [item] = await client.async_get_routines()
    assert item.zuletzt is None
    assert item.is_stuck is False
    assert item.stuck_checks == item.waiting_checks == []
    assert (await client.async_get_connection()).fest is False


def test_names_of_the_house() -> None:
    """Test which names belong to which sentence."""
    data = house(
        opening("Garagentor", kind="tor"),
        opening("Fenster Ida", "gekippt"),
        locks=(lock("Garagentür", "offen"), lock("Haustür", None), lock("Keller")),
        not_reporting=(
            silent("Decke Garage"),
            silent("Fenster Bad", "fenster"),
            silent("Badtür", "tuer", inside=True),
            silent("Tür Garten", "terrasse"),
        ),
        # Home Assistant only assumes how these are, they never report back
        uncertain=(silent("Hoftor", "tor"), silent("Kellertür", "schloss")),
    )
    parsed = HusHouse.from_dict(data)
    assert parsed.everything_closed is False
    assert parsed.everything_locked is False
    assert parsed.open_names == ["Garagentor"]
    assert parsed.tilted_names == ["Fenster Ida"]
    assert parsed.silent_opening_names == ["Fenster Bad", "Tür Garten", "Hoftor"]
    assert parsed.unlocked_names == ["Garagentür"]
    assert parsed.unknown_lock_names == ["Haustür"]


def test_nothing_is_known_without_a_connection() -> None:
    """Test old news are not taken for the state of the house."""
    parsed = HusHouse.from_dict({**HOUSE_PAYLOAD, "stand": "getrennt"})
    assert parsed.everything_closed is parsed.everything_locked is None
    for names in (
        parsed.open_names,
        parsed.tilted_names,
        parsed.silent_opening_names,
        parsed.unlocked_names,
        parsed.unknown_lock_names,
    ):
        assert names == []


@pytest.mark.parametrize(
    ("payload", "settled"),
    [
        (BEDTIME_RUNNING, False),
        (BEDTIME_STUCK, False),
        ({**BEDTIME_STUCK, "wartet": 0}, True),
        (BEDTIME_DONE, True),
        # In the first seconds everything may look fine, because nothing has moved yet
        ({**BEDTIME_DONE, "stand": "laeuft"}, False),
    ],
)
def test_when_the_result_is_final(payload: dict[str, Any], settled: bool) -> None:
    """Test Hus and its numbers have to agree that a routine is over."""
    assert HusRoutine.from_dict(payload).is_settled is settled


@pytest.mark.parametrize(
    ("payload", "label"),
    [
        (check("Garagentor zu", "haengt", "Garagentor"), "Garagentor zu"),
        (
            check("Lichter aus", "haengt", "Decke Flur", "Esstisch"),
            "Lichter aus (Decke Flur, Esstisch)",
        ),
        (check("Kameras an", "haengt"), "Kameras an"),
    ],
)
def test_check_labels(payload: dict[str, Any], label: str) -> None:
    """Test a point names its devices, unless the text does."""
    parsed = HusRoutine.from_dict(routine("x", "X", "haengt", punkte=[payload]))
    assert parsed.stuck_checks[0].label == label


def test_what_was_stuck_last_time() -> None:
    """Test the last run is passed on the way Hus tells it."""
    last_run = {"stand": "haengt", "gestartet_am": None, "haengt": ["Garagentor zu"]}
    parsed = HusRoutine.from_dict(routine("x", "X", zuletzt=last_run))
    assert parsed.to_dict()["zuletzt"] == last_run


class _FakeSession:
    """Session whose event stream consists of the given lines."""

    def __init__(self, lines: list[bytes]) -> None:
        self.status = 200
        self.content = self._stream(lines)

    async def _stream(self, lines: list[bytes]) -> AsyncIterator[bytes]:
        for line in lines:
            yield line

    def get(self, *_args: Any, **_kwargs: Any) -> Self:
        return self

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None


async def test_sse_stream_parsing() -> None:
    """Test comments, unknown fields, split and broken data, and unfinished events."""
    session = _FakeSession(
        [
            b"retry: 3000\n",
            b": verbunden\n",
            b"\n",
            b"event: haus\r\n",
            b"data: {}\r\n",
            b"\r\n",
            b"event:protokoll\n",
            b'data:{"id": 812,\n',
            b'data: "text": "Garagent\xc3\xbcr aufgeschlossen"}\n',
            b"id: 3\n",
            b"\n",
            b"event: kaputt\n",
            b"data: not-json\n",
            b"\n",
            b"event: liste\n",
            b"data: [1]\n",
            b"\n",
            b"event: ohne_daten\n",
            b"\n",
            b"data: {}\n",
            b"\n",
            b": herzschlag\n",
            b"event: abgebrochen\n",
        ]
    )
    client = HusApiClient(BASE_URL, API_KEY, session)  # type: ignore[arg-type]
    connected: list[bool] = []
    events = [
        (event.event_type, event.data)
        async for event in client.async_stream_events(on_connected=lambda: connected.append(True))
    ]
    assert connected == [True]
    assert events == [
        ("haus", {}),
        ("protokoll", {"id": 812, "text": "Garagentür aufgeschlossen"}),
        ("kaputt", {}),
        ("liste", {}),
        ("message", {}),
    ]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"exc": aiohttp.ClientError("reset")}, HusConnectionError),
        ({"exc": TimeoutError()}, HusConnectionError),
        ({"status": 401, "json": {"fehler": "Nein"}}, HusAuthError),
    ],
)
async def test_sse_stream_errors(
    client: HusApiClient,
    aioclient_mock: AiohttpClientMocker,
    answer: dict[str, Any],
    expected: type[HusApiError],
) -> None:
    """Test the event stream raises the same errors as requests."""
    aioclient_mock.get(f"{API}/ereignisse", **answer)
    with pytest.raises(expected):
        await anext(client.async_stream_events(on_connected=lambda: None))


@pytest.mark.parametrize(
    "call",
    [
        lambda client: client.async_connect_home_assistant(url="http://ha", access_token="geheim"),
        lambda client: client.async_get_info(),
    ],
)
async def test_secrets_are_not_logged(
    client: HusApiClient,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    call: Callable[[HusApiClient], Coroutine[Any, Any, Any]],
) -> None:
    """Test neither errors nor the log contain a key."""
    aioclient_mock.post(f"{API}/verbund", exc=aiohttp.ClientError("offline"))
    aioclient_mock.get(f"{API}/info", exc=aiohttp.ClientError("offline"))
    with pytest.raises(HusConnectionError) as err:
        await call(client)
    for secret in (API_KEY, "geheim"):
        assert secret not in str(err.value)
        assert secret not in caplog.text


def test_payload_builders() -> None:
    """Test what these tests take for an answer of Hus follows the contract."""
    assert connection("aus")["home_assistant"]["url"] is None
    assert HOUSE_PAYLOAD["alles_zu"] is False
    assert house()["alles_zu"] is house()["abgeschlossen"] is True
    assert house(locks=())["abgeschlossen"] is None
    assert house(not_reporting=(silent("Fenster Bad", "fenster"),))["alles_zu"] is None

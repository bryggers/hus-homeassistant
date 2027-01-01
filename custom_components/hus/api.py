"""Async HTTP and SSE client for the Hus API v1."""

from collections.abc import AsyncIterator, Callable
import json
import logging
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import (
    API_TIMEOUT_SECONDS,
    APP_HOME_ASSISTANT,
    APP_HUS,
    CONNECT_TIMEOUT_SECONDS,
    SSE_HEARTBEAT_TIMEOUT,
    SWITCH_POSITION,
)
from .models import (
    HusConnection,
    HusHouse,
    HusInfo,
    HusRetryResult,
    HusRoutine,
    HusSseEvent,
    HusSwitchResult,
)

_LOGGER = logging.getLogger(__name__)


class HusApiError(Exception):
    """Base exception for Hus API errors."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        """Keep the message of the server and the HTTP status."""
        super().__init__(message)
        self.status = status
        self.message = message


class HusConnectionError(HusApiError):
    """Raised when Hus cannot be reached or gives an unexpected answer."""


class HusRedirectError(HusConnectionError):
    """Raised when the address leads to another one.

    Nothing follows it there: aiohttp drops the API key on the way, and the answer
    would be that the key is wrong.
    """


class HusWrongAppError(HusConnectionError):
    """Raised when something else than Hus answers at the address."""


class HusAuthError(HusApiError):
    """Raised on HTTP 401 when the API key is missing, invalid, or revoked."""


class HusForbiddenError(HusApiError):
    """Raised on HTTP 403 when the API key may only read, or this needs Face ID."""


class HusBadRequestError(HusApiError):
    """Raised on HTTP 400 when input validation fails."""


class HusNotFoundError(HusApiError):
    """Raised on HTTP 404 when a resource does not exist."""


class HusConflictError(HusApiError):
    """Raised on HTTP 409 when something is not possible right now."""


class HusUnprocessableError(HusApiError):
    """Raised on HTTP 422 when Hus does not find Home Assistant at its address."""


_ERRORS: dict[int, type[HusApiError]] = {
    400: HusBadRequestError,
    401: HusAuthError,
    403: HusForbiddenError,
    404: HusNotFoundError,
    409: HusConflictError,
    422: HusUnprocessableError,
}


def _parse_routine(data: dict[str, Any]) -> HusRoutine:
    return HusRoutine.from_dict(data["ablauf"])


class HusApiClient:
    """Async client for Hus API v1 using an injected aiohttp ClientSession."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        session: aiohttp.ClientSession,
    ) -> None:
        """Initialize the client."""
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._session = session
        self._share_names = False

    @property
    def base_url(self) -> str:
        """Return the normalized base URL."""
        return self._base_url

    def _headers(self, accept: str = "application/json") -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Accept": accept}

    @staticmethod
    async def _raise_for_status(response: aiohttp.ClientResponse) -> None:
        """Raise the matching error with the message Hus sent."""
        if 200 <= response.status < 300:
            return
        message = f"HTTP {response.status}"
        if 300 <= response.status < 400:
            raise HusRedirectError(message, status=response.status)
        try:
            payload = await response.json(content_type=None)
        except ValueError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("fehler"), str):
            message = payload["fehler"] or message
        raise _ERRORS.get(response.status, HusConnectionError)(message, status=response.status)

    async def _request[T](
        self,
        method: str,
        path: str,
        parse: Callable[[dict[str, Any]], T],
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float = API_TIMEOUT_SECONDS,  # noqa: ASYNC109
    ) -> T:
        """Send a request to /api/v1 and parse the JSON object in the answer."""
        headers = self._headers()
        if method != "GET":
            # Without a type, Hus takes even a request without a body for a form that
            # another website has sent, and refuses it
            headers["Content-Type"] = "application/json"
        try:
            async with self._session.request(
                method,
                f"{self._base_url}/api/v1{path}",
                headers=headers,
                json=json_body,
                timeout=aiohttp.ClientTimeout(total=timeout),
                allow_redirects=False,
            ) as response:
                await self._raise_for_status(response)
                data = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HusConnectionError(
                f"Error communicating with Hus: {err or type(err).__name__}"
            ) from err
        except ValueError as err:
            # Such as the login page of something in front of Hus
            raise HusWrongAppError(f"The answer at {path} is not JSON") from err

        if not isinstance(data, dict):
            raise HusConnectionError(f"Unexpected non-object JSON from Hus at {path}")
        try:
            # Older servers may include names without a per-connection grant.
            if path.startswith("/ablaeufe") and not self._share_names:
                for routine in data.get("ablaeufe", [data.get("ablauf")]):
                    if isinstance(routine, dict) and "wer" in routine:
                        routine["wer"] = None
            return parse(data)
        except (AttributeError, KeyError, TypeError, ValueError) as err:
            raise HusConnectionError(f"Malformed answer from Hus at {path}: {err!r}") from err

    async def async_get_info(self) -> HusInfo:
        """Fetch instance metadata via GET /api/v1/info."""

        def _parse(data: dict[str, Any]) -> HusInfo:
            if data.get("app") != APP_HUS:
                raise HusWrongAppError("The server at this address is not Hus")
            return HusInfo.from_dict(data)

        info = await self._request("GET", "/info", _parse)
        self._share_names = info.allows("namen")
        return info

    async def async_get_house(
        self,
        *,
        timeout: float = API_TIMEOUT_SECONDS,  # noqa: ASYNC109
    ) -> HusHouse:
        """Fetch what is open, on, and silent via GET /api/v1/haus."""
        return await self._request("GET", "/haus", HusHouse.from_dict, timeout=timeout)

    async def async_get_routines(
        self,
        *,
        timeout: float = API_TIMEOUT_SECONDS,  # noqa: ASYNC109
    ) -> list[HusRoutine]:
        """Fetch all routines via GET /api/v1/ablaeufe."""
        return await self._request(
            "GET",
            "/ablaeufe",
            lambda data: [HusRoutine.from_dict(item) for item in data["ablaeufe"]],
            timeout=timeout,
        )

    async def async_get_routine(self, routine_id: str) -> HusRoutine:
        """Fetch one routine via GET /api/v1/ablaeufe/{id}."""
        return await self._request("GET", f"/ablaeufe/{quote(routine_id, safe='')}", _parse_routine)

    async def async_start_routine(self, routine_id: str) -> HusRoutine:
        """Start a routine via POST /api/v1/ablaeufe/{id}/starten."""
        return await self._request(
            "POST",
            f"/ablaeufe/{quote(routine_id, safe='')}/starten",
            _parse_routine,
            json_body={},
        )

    async def async_retry_routine(self, routine_id: str) -> HusRetryResult:
        """Try again what is stuck via POST /api/v1/ablaeufe/{id}/nachholen."""
        return await self._request(
            "POST",
            f"/ablaeufe/{quote(routine_id, safe='')}/nachholen",
            HusRetryResult.from_dict,
            json_body={},
        )

    async def async_set_covers(self, target: str, position: int) -> HusSwitchResult:
        """Move the covers of an area or the house via POST /api/v1/schalten.

        The position is in percent, 100 is open.
        """
        return await self._request(
            "POST",
            "/schalten",
            HusSwitchResult.from_dict,
            json_body={"id": target, "was": SWITCH_POSITION, "wert": position},
        )

    async def async_get_connection(self) -> HusConnection:
        """Fetch how Hus is connected to Home Assistant from GET /api/v1/verbund."""
        return await self._request(
            "GET",
            "/verbund",
            lambda data: HusConnection.from_dict(data[APP_HOME_ASSISTANT]),
        )

    async def async_connect_home_assistant(
        self, *, url: str, access_token: str, replace: bool = False, read_only: bool = True
    ) -> None:
        """Give Hus access to Home Assistant via POST /api/v1/verbund."""
        await self._request(
            "POST",
            "/verbund",
            dict,
            json_body={
                "app": APP_HOME_ASSISTANT,
                "url": url,
                "schluessel": access_token,
                "ersetzen": replace,
                "nur_lesen": read_only,
            },
            timeout=CONNECT_TIMEOUT_SECONDS,
        )

    async def async_update_access(self, *, read_only: bool) -> None:
        """Synchronize the access mode of this integration's connection."""
        await self._request(
            "POST",
            "/verbund",
            dict,
            json_body={"app": APP_HOME_ASSISTANT, "nur_lesen": read_only},
            timeout=CONNECT_TIMEOUT_SECONDS,
        )

    async def async_disconnect_home_assistant(self) -> None:
        """Take the access back via DELETE /api/v1/verbund/home_assistant."""
        await self._request("DELETE", f"/verbund/{APP_HOME_ASSISTANT}", dict)

    async def async_stream_events(
        self, *, on_connected: Callable[[], None]
    ) -> AsyncIterator[HusSseEvent]:
        """Subscribe to GET /api/v1/ereignisse and yield parsed SSE events."""
        timeout = aiohttp.ClientTimeout(
            total=None,
            sock_connect=API_TIMEOUT_SECONDS,
            sock_read=SSE_HEARTBEAT_TIMEOUT,
        )
        try:
            async with self._session.get(
                f"{self._base_url}/api/v1/ereignisse",
                headers={**self._headers("text/event-stream"), "Cache-Control": "no-cache"},
                timeout=timeout,
                allow_redirects=False,
            ) as response:
                await self._raise_for_status(response)
                on_connected()
                event_name = "message"
                data_lines: list[str] = []

                async for raw_line in response.content:
                    line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not line:
                        if data_lines:
                            yield HusSseEvent(event_name, _parse_event(event_name, data_lines))
                        event_name = "message"
                        data_lines = []
                        continue

                    # A line starting with a colon is a comment, such as the heartbeat
                    name, _, value = line.partition(":")
                    if name == "event":
                        event_name = value.removeprefix(" ")
                    elif name == "data":
                        data_lines.append(value.removeprefix(" "))
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HusConnectionError(f"SSE connection lost: {err or type(err).__name__}") from err


def _parse_event(event_name: str, data_lines: list[str]) -> dict[str, Any]:
    """Return the JSON object of an event, or an empty one if it is broken."""
    try:
        payload = json.loads("\n".join(data_lines))
    except ValueError:
        _LOGGER.debug("Ignoring payload of Hus event %s, it is not JSON", event_name)
        return {}
    return payload if isinstance(payload, dict) else {}

"""Connect Hus with Home Assistant itself.

Hus shows and switches the house through Home Assistant. It gets a user of its own for
that, without administrator rights, so nobody has to copy a token, and the access goes
away together with this integration. The default account can only read entity states.
Hus also blocks service calls locally in this mode.
"""

import logging
from typing import Any

import probatio as vol

from homeassistant.auth.const import GROUP_ID_READ_ONLY, GROUP_ID_USER
from homeassistant.auth.models import User
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import (
    NoURLAvailableError,
    get_supervisor_network_url,
    get_url,
)
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    HusApiClient,
    HusApiError,
    HusAuthError,
    HusConflictError,
    HusConnectionError,
    HusUnprocessableError,
)
from .const import (
    CONF_CONNECT_HOME_ASSISTANT,
    CONF_HA_USER_ID,
    CONF_HOME_ASSISTANT_URL,
    CONNECTION_BROKEN,
    CONNECTION_UP,
    HA_TOKEN_EXPIRATION,
    HA_USER_NAME,
)
from .helpers import normalize_url
from .models import HusInfo

_LOGGER = logging.getLogger(__name__)

URL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))


@callback
def suggest_home_assistant_url(hass: HomeAssistant, *, is_app: bool) -> str | None:
    """Suggest the address at which Hus reaches this Home Assistant."""
    if is_app and (url := get_supervisor_network_url(hass)) is not None:
        return url
    try:
        return get_url(hass, allow_cloud=False)
    except NoURLAvailableError:
        return None


async def async_remove_home_assistant_user(hass: HomeAssistant, user_id: str) -> None:
    """Remove a user created for Hus, which revokes its token."""
    user = await hass.auth.async_get_user(user_id)
    if user is not None and user.system_generated:
        await hass.auth.async_remove_user(user)


async def async_disconnect_home_assistant(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Undo a connection to Home Assistant made by this integration."""
    if (user_id := entry.data.get(CONF_HA_USER_ID)) is None:
        return
    client = HusApiClient(
        entry.data[CONF_URL], entry.data[CONF_API_KEY], async_get_clientsession(hass)
    )
    try:
        await client.async_disconnect_home_assistant()
    except HusApiError as err:
        _LOGGER.info("Hus could not be told to forget this Home Assistant: %s", err)
    finally:
        # Afterwards, so that Hus does not run into a login that no longer works
        await async_remove_home_assistant_user(hass, user_id)


def _error_key(err: HusApiError) -> str:
    """Return the form error for a connection Hus refused."""
    if isinstance(err, HusUnprocessableError):
        return "home_assistant_not_found"
    if isinstance(err, HusConflictError):
        return "home_assistant_conflict"
    if isinstance(err, HusAuthError):
        return "invalid_auth"
    if isinstance(err, HusConnectionError) and err.status is None:
        return "cannot_connect"
    return "home_assistant_failed"


class ConnectStep:
    """State of the 'connect' form, shared by the config and the options flow."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: HusApiClient,
        *,
        is_broken: bool,
        is_ours: bool,
        suggested_url: str | None,
    ) -> None:
        """Remember what is in the way of a new connection."""
        self._hass = hass
        self._client = client
        # A broken connection makes room for a new one
        self._is_broken = is_broken
        # This integration has made the last connection
        self._is_ours = is_ours
        self._suggested_url = suggested_url
        self.ha_user_id: str | None = None
        # Why Hus refused the connection, in its own words
        self.reason = ""
        self._user: User | None = None

    @classmethod
    async def async_create(
        cls,
        hass: HomeAssistant,
        client: HusApiClient,
        info: HusInfo,
        *,
        is_app: bool,
        old_user_id: str | None = None,
    ) -> ConnectStep | None:
        """Ask Hus how it is connected, return None if there is nothing to do."""
        if not info.allows("verbinden"):
            return None
        try:
            connection = await client.async_get_connection()
        except HusApiError as err:
            _LOGGER.debug("Not offering a connection, Hus does not say if it has one: %s", err)
            return None
        if connection.fest:
            return None
        step = cls(
            hass,
            client,
            is_broken=connection.stand == CONNECTION_BROKEN,
            is_ours=old_user_id is not None,
            suggested_url=suggest_home_assistant_url(hass, is_app=is_app),
        )

        if connection.stand == CONNECTION_UP:
            if old_user_id is None or not connection.eigener_zugang:
                return None
            user = await hass.auth.async_get_user(old_user_id)
            if (
                user is None
                or not user.system_generated
                or user.is_admin
                or user.name != HA_USER_NAME
            ):
                return None
            step._user = user
        return step

    @property
    def editing(self) -> bool:
        """Whether the integration owns an active connection."""
        return self._user is not None

    @property
    def schema(self) -> vol.Schema:
        """Return the form."""
        mode = (
            "control"
            if self._user and any(g.id == GROUP_ID_USER for g in self._user.groups)
            else "read"
        )
        access = SelectSelector(
            SelectSelectorConfig(
                options=["read", "control"] if self.editing else ["read", "control", "off"],
                translation_key="hus_access",
                mode=SelectSelectorMode.LIST,
            )
        )
        field = vol.Required(CONF_CONNECT_HOME_ASSISTANT, default=mode)
        if self.editing:
            return vol.Schema({field: access})
        return vol.Schema(
            {
                field: access,
                vol.Optional(
                    CONF_HOME_ASSISTANT_URL,
                    description={"suggested_value": self._suggested_url},
                ): URL_SELECTOR,
            }
        )

    async def async_submit(self, user_input: dict[str, Any]) -> dict[str, str]:
        """Connect Hus unless the user does not want that, and return form errors."""
        mode = user_input[CONF_CONNECT_HOME_ASSISTANT]
        if mode == "off":
            return {}
        read_only = mode != "control"
        if self._user is not None:
            # Revoke control locally first. Grant control only after Hus confirms
            # that this key still owns its connection.
            if read_only:
                await self._hass.auth.async_update_user(self._user, group_ids=[GROUP_ID_READ_ONLY])
            try:
                await self._client.async_update_access(read_only=read_only)
            except HusApiError as err:
                self.reason = err.message
                return {"base": "access_failed"}
            if not read_only:
                await self._hass.auth.async_update_user(self._user, group_ids=[GROUP_ID_USER])
            return {}
        url = normalize_url(user_input.get(CONF_HOME_ASSISTANT_URL, ""))
        if url is None:
            return {CONF_HOME_ASSISTANT_URL: "invalid_url"}
        try:
            self.ha_user_id = await self._async_connect(url, read_only=read_only)
        except HusApiError as err:
            self.reason = err.message
            return {CONF_HOME_ASSISTANT_URL: _error_key(err)}
        return {}

    async def _async_connect(self, url: str, *, read_only: bool) -> str:
        """Give Hus access to Home Assistant and return the ID of its new user.

        The user is removed again if Hus does not accept the connection.
        """
        auth = self._hass.auth
        user = await auth.async_create_system_user(
            HA_USER_NAME, group_ids=[GROUP_ID_READ_ONLY if read_only else GROUP_ID_USER]
        )
        connected = False
        try:
            # System users cannot have a token of the long-lived type, but the
            # access tokens of their refresh token may be valid just as long
            refresh_token = await auth.async_create_refresh_token(
                user, access_token_expiration=HA_TOKEN_EXPIRATION
            )
            await self._async_hand_over(
                url, auth.async_create_access_token(refresh_token), read_only=read_only
            )
            connected = True
        finally:
            if not connected:
                await auth.async_remove_user(user)
        return user.id

    async def _async_hand_over(self, url: str, access_token: str, *, read_only: bool) -> None:
        """Send address and token to Hus, in place of a broken connection.

        Hus itself only replaces a connection whose token is no longer valid. If this
        Home Assistant has moved to another address, the old one is ours to take away.
        """
        connect = self._client.async_connect_home_assistant
        try:
            await connect(
                url=url, access_token=access_token, read_only=read_only, replace=self._is_broken
            )
        except HusConflictError:
            if not (self._is_broken and self._is_ours):
                raise
            await self._client.async_disconnect_home_assistant()
            await connect(url=url, access_token=access_token, read_only=read_only)

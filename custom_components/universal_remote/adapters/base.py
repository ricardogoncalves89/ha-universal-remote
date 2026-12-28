"""Base adapter interface — every device-specific adapter implements this."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass
class DeviceState:
    """Normalised state snapshot exposed to the HA entities.

    Every adapter produces this regardless of the underlying device.
    Fields are intentionally permissive — None means "unknown / not applicable".
    """

    available: bool = False
    powered_on: bool | None = None
    muted: bool | None = None
    volume_level: float | None = None  # 0.0 - 1.0
    current_source: str | None = None
    source_list: list[str] = field(default_factory=list)
    current_app_id: str | None = None
    media_title: str | None = None
    extra_attributes: dict[str, Any] = field(default_factory=dict)


StateCallback = Callable[[DeviceState], None]

# Callback the coordinator provides so adapters can invoke HA services
# (e.g. wake_on_lan.send_magic_packet) without importing HA internals.
# Signature: async (domain, service, service_data) -> None
ServiceCaller = Callable[[str, str, dict[str, Any]], Awaitable[None]]

# Optional callback so the adapter can persist its known sources outside of
# its own lifecycle. Called whenever the adapter's understanding of the
# device's full source list changes. Signature: sync (sources: list[str]) -> None
SourceMapPersister = Callable[[list[str]], None]


class AdapterError(Exception):
    """Generic adapter error."""


class AdapterAuthError(AdapterError):
    """Raised when authentication / pairing fails."""


class AdapterConnectionError(AdapterError):
    """Raised when the device is unreachable."""


class UnsupportedButtonError(AdapterError):
    """Raised when a canonical button has no mapping for this device."""


class RemoteAdapter(ABC):
    """Common interface every device adapter must implement.

    The adapter owns the connection lifecycle and translates canonical
    button names + media_player operations into device-specific calls.
    """

    # Subclasses declare which canonical buttons they actually support.
    # Calling press_button with a button outside this set raises UnsupportedButtonError.
    SUPPORTED_BUTTONS: set[str] = set()

    # Whether this adapter produces a media_player entity. TV adapters
    # do (they have source_list, playback state, etc.). One-way devices
    # like IR blasters do not — setting this False makes the integration
    # skip the media_player platform for that entry.
    HAS_MEDIA_PLAYER: bool = True

    def __init__(
        self,
        config: dict[str, Any],
        service_caller: ServiceCaller | None = None,
    ) -> None:
        """Store config — connect() happens later, called by the coordinator.

        service_caller is injected by the coordinator and lets the adapter
        invoke HA services (wake_on_lan, etc.) without importing HA internals.
        It is optional so that adapters can also be used standalone in tests.
        """
        self._config = config
        self._service_caller = service_caller
        self._state = DeviceState()
        self._listeners: list[StateCallback] = []
        # Set by the coordinator. Adapters call _request_reconnect() when an
        # established connection drops, or when the device is being woken.
        self.on_reconnect_needed: Callable[[], None] | None = None

    # ----- Lifecycle -----

    @abstractmethod
    async def connect(self) -> None:
        """Open connection and start receiving state updates.

        Must be idempotent — calling twice should be safe.
        Raise AdapterAuthError on auth failures, AdapterConnectionError otherwise.
        """

    @abstractmethod
    async def disconnect(self) -> None:
        """Close connection cleanly. Must be idempotent."""

    # ----- State observation -----

    @property
    def state(self) -> DeviceState:
        """Current snapshot."""
        return self._state

    def add_listener(self, callback: StateCallback) -> Callable[[], None]:
        """Subscribe to state changes. Returns an unsubscribe function."""
        self._listeners.append(callback)

        def _unsub() -> None:
            if callback in self._listeners:
                self._listeners.remove(callback)

        return _unsub

    def _notify(self) -> None:
        """Internal — call after mutating self._state."""
        for cb in list(self._listeners):
            try:
                cb(self._state)
            except Exception:  # noqa: BLE001  — never let a listener break the adapter
                pass

    def _request_reconnect(self) -> None:
        """Ask the coordinator to (re)start its background reconnect loop."""
        if self.on_reconnect_needed is not None:
            self.on_reconnect_needed()

    # ----- Commands -----

    async def toggle(self) -> None:
        """Toggle power based on the last known state."""
        if self._state.powered_on:
            await self.turn_off()
        else:
            await self.turn_on()

    @abstractmethod
    async def press_button(self, button: str) -> None:
        """Send a canonical button press."""

    @abstractmethod
    async def turn_on(self) -> None: ...

    @abstractmethod
    async def turn_off(self) -> None: ...

    @abstractmethod
    async def volume_up(self) -> None: ...

    @abstractmethod
    async def volume_down(self) -> None: ...

    @abstractmethod
    async def set_volume(self, level: float) -> None:
        """level is 0.0 - 1.0."""

    @abstractmethod
    async def mute(self, muted: bool) -> None: ...

    @abstractmethod
    async def select_source(self, source: str) -> None: ...

    @abstractmethod
    async def play(self) -> None: ...

    @abstractmethod
    async def pause(self) -> None: ...

    @abstractmethod
    async def stop(self) -> None: ...

"""Connection to a Festool CT dust extractor over its FMP GATT service."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import logging
import time

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import (
    BLEAK_RETRY_EXCEPTIONS,
    BleakClientWithServiceCache,
    establish_connection,
)

from .const import (
    FMP_NOTIFY_UUID,
    FMP_WRITE_NO_RESPONSE_UUID,
    MAX_CHUNK,
    ROUTE_APP_TO_MAIN,
)
from .exceptions import (
    FestoolAuthenticationError,
    FestoolConnectionError,
    FestoolProtocolError,
    FestoolTimeoutError,
)
from .protocol import (
    FIELD_CT_CONTROL,
    FIELD_IDENTIFY,
    FIELD_STATE,
    TOP_EVENT,
    CTState,
    FrameDecoder,
    Message,
    PowerState,
    build_request,
    ct_control_body,
    decode_frame,
    encode_frame,
    identify_body,
    parse_message,
)

_LOGGER = logging.getLogger(__name__)

RESPONSE_TIMEOUT = 5.0
STALE_STATE_SECONDS = 1.5
CONNECT_ATTEMPTS = 3
MAX_REQ_ID = 127

# Words in BlueZ/ESPHome error texts that point to a missing or broken bond.
_AUTH_HINTS = ("auth", "encrypt", "insufficient", "0x05", "0x0f", "pair")

type StateCallback = Callable[[CTState], None]
type DisconnectCallback = Callable[[], None]


def _is_auth_error(err: Exception) -> bool:
    text = str(err).lower()
    return any(hint in text for hint in _AUTH_HINTS)


class FestoolCT:
    """A Festool CT dust extractor with Bluetooth (FMP protocol)."""

    def __init__(
        self,
        address: str,
        name: str | None = None,
        ble_device: BLEDevice | None = None,
    ) -> None:
        """Initialize the device.

        ``ble_device`` may be left out while the CT is out of range; it must be
        set with ``set_ble_device`` before ``connect``.
        """
        self._address = address
        self._ble_device = ble_device
        self._name = name or (ble_device and ble_device.name) or address
        self._client: BleakClientWithServiceCache | None = None
        self._connect_lock = asyncio.Lock()
        self._request_lock = asyncio.Lock()
        self._decoder = FrameDecoder()
        self._pending: dict[int, asyncio.Future[Message]] = {}
        self._next_req_id = 1
        self._last_control = -STALE_STATE_SECONDS
        self._expected_disconnect = False
        self._state = CTState()
        self._state_callbacks: list[StateCallback] = []
        self._disconnect_callbacks: list[DisconnectCallback] = []
        self.last_messages: list[Message] = []
        """The last few responses/events, for diagnostics."""

    @property
    def address(self) -> str:
        """Return the Bluetooth address."""
        return self._address

    @property
    def name(self) -> str:
        """Return the device name."""
        return self._name

    @property
    def state(self) -> CTState:
        """Return the last known state."""
        return self._state

    @property
    def is_connected(self) -> bool:
        """Return True if the link is up."""
        return self._client is not None and self._client.is_connected

    def set_ble_device(self, ble_device: BLEDevice) -> None:
        """Update the BLE device, e.g. when a better adapter/proxy sees it."""
        self._ble_device = ble_device

    def register_state_callback(self, callback: StateCallback) -> Callable[[], None]:
        """Register a callback for state changes; returns an unsubscribe function."""
        self._state_callbacks.append(callback)
        return lambda: self._state_callbacks.remove(callback)

    def register_disconnect_callback(
        self, callback: DisconnectCallback
    ) -> Callable[[], None]:
        """Register a callback for unexpected disconnects."""
        self._disconnect_callbacks.append(callback)
        return lambda: self._disconnect_callbacks.remove(callback)

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    async def connect(self, pair: bool = False) -> None:
        """Connect (and optionally bond) and query the state.

        Pairing only succeeds while the CT is in app mode (hold the Bluetooth
        button for 3 s); later connections reuse the stored bond.
        """
        async with self._connect_lock:
            if self.is_connected:
                return
            ble_device = self._ble_device
            if ble_device is None:
                raise FestoolConnectionError("device not seen yet")
            self._decoder.reset()
            self._expected_disconnect = False
            try:
                client = await establish_connection(
                    BleakClientWithServiceCache,
                    ble_device,
                    self._name,
                    disconnected_callback=self._on_disconnected,
                    max_attempts=CONNECT_ATTEMPTS,
                    ble_device_callback=lambda: self._ble_device or ble_device,
                    pair=pair,
                )
            except (*BLEAK_RETRY_EXCEPTIONS, BleakError) as err:
                if _is_auth_error(err):
                    raise FestoolAuthenticationError(str(err)) from err
                raise FestoolConnectionError(str(err)) from err
            self._client = client
            try:
                await self._subscribe(client, paired=pair)
            except (*BLEAK_RETRY_EXCEPTIONS, BleakError) as err:
                await self._abort(client)
                if _is_auth_error(err):
                    raise FestoolAuthenticationError(str(err)) from err
                raise FestoolConnectionError(str(err)) from err
            _LOGGER.debug("%s: connected", self._name)
        try:
            await self.query_state()
        except FestoolTimeoutError as err:
            await self.disconnect()
            raise FestoolConnectionError("no answer to the handshake") from err
        except FestoolConnectionError:
            await self.disconnect()
            raise

    async def _subscribe(
        self, client: BleakClientWithServiceCache, *, paired: bool
    ) -> None:
        """Subscribe to the CT's messages, encrypting the link if needed.

        The CT only allows this on an encrypted link. BlueZ encrypts a link to
        a bonded device on demand, an ESPHome Bluetooth proxy does not: there
        ``pair()`` encrypts with the stored bond (no app mode needed). If the
        bond is gone, that fails and the auth error is raised.
        """
        try:
            await client.start_notify(FMP_NOTIFY_UUID, self._on_notify)
        except (*BLEAK_RETRY_EXCEPTIONS, BleakError) as err:
            if paired or not _is_auth_error(err):
                raise
            _LOGGER.debug(
                "%s: link not encrypted (%s), encrypting with the stored bond",
                self._name,
                err,
            )
            try:
                await client.pair()
            except NotImplementedError:
                raise err from None
            await client.start_notify(FMP_NOTIFY_UUID, self._on_notify)

    async def _abort(self, client: BleakClientWithServiceCache) -> None:
        self._expected_disconnect = True
        self._client = None
        with contextlib.suppress(*BLEAK_RETRY_EXCEPTIONS, BleakError):
            await client.disconnect()

    async def unpair(self) -> None:
        """Forget the stored bond (best effort), e.g. after the CT forgot us.

        BlueZ and Home Assistant skip pairing while they still hold an old key,
        so a stale bond has to be removed before pairing again. Unpairing needs
        a live link (Home Assistant's client only gets a backend on connect),
        so connect without pairing first if needed.
        """
        async with self._connect_lock:
            client, self._client = self._client, None
            self._fail_pending(FestoolConnectionError("unpairing"))
            self._expected_disconnect = True
            if client is None or not client.is_connected:
                if (ble_device := self._ble_device) is None:
                    return
                try:
                    client = await establish_connection(
                        BleakClientWithServiceCache,
                        ble_device,
                        self._name,
                        max_attempts=1,
                        ble_device_callback=lambda: self._ble_device or ble_device,
                    )
                except (*BLEAK_RETRY_EXCEPTIONS, BleakError) as err:
                    _LOGGER.debug("%s: cannot connect to unpair: %s", self._name, err)
                    return
            try:
                await client.unpair()
            except (NotImplementedError, *BLEAK_RETRY_EXCEPTIONS, BleakError) as err:
                _LOGGER.debug("%s: unpair failed: %s", self._name, err)
            finally:
                with contextlib.suppress(*BLEAK_RETRY_EXCEPTIONS, BleakError):
                    await client.disconnect()

    async def disconnect(self) -> None:
        """Disconnect on purpose (no disconnect callbacks are called)."""
        async with self._connect_lock:
            client, self._client = self._client, None
            self._fail_pending(FestoolConnectionError("disconnected"))
            if client is None:
                return
            self._expected_disconnect = True
            with contextlib.suppress(*BLEAK_RETRY_EXCEPTIONS, BleakError):
                await client.disconnect()
            _LOGGER.debug("%s: disconnected", self._name)

    def _on_disconnected(self, client: BleakClientWithServiceCache) -> None:
        if self._client is not None and client is not self._client:
            return  # A stale client of an older connection.
        self._client = None
        self._fail_pending(FestoolConnectionError("connection lost"))
        if self._expected_disconnect:
            return
        _LOGGER.debug("%s: connection lost", self._name)
        for callback in list(self._disconnect_callbacks):
            callback()

    def _fail_pending(self, err: Exception) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(err)
        self._pending.clear()

    # ------------------------------------------------------------------
    # Receiving
    # ------------------------------------------------------------------

    def _on_notify(self, _char: BleakGATTCharacteristic, data: bytearray) -> None:
        for block in self._decoder.feed(bytes(data)):
            try:
                for message in parse_message(decode_frame(block)):
                    self._handle_message(message)
            except FestoolProtocolError as err:
                _LOGGER.debug("%s: dropping frame %s: %s", self._name, block.hex(), err)

    def _handle_message(self, message: Message) -> None:
        _LOGGER.debug("%s: received %s", self._name, message)
        self.last_messages = [*self.last_messages[-9:], message]
        if (ct_state := message.ct_state) is not None and not self._is_stale(message):
            self._set_state(self._state.merge(ct_state))
        if message.kind == TOP_EVENT or message.req_id is None:
            return
        future = self._pending.pop(message.req_id, None)
        if future is not None and not future.done():
            future.set_result(message)

    def _is_stale(self, message: Message) -> bool:
        """Return True for a state report that may predate the last command.

        Right after a control command the CT can still report the old state in
        answers to state queries (seen by other implementations).
        """
        return (
            FIELD_STATE in message.fields
            and time.monotonic() - self._last_control < STALE_STATE_SECONDS
        )

    def _set_state(self, state: CTState) -> None:
        if state == self._state:
            return
        self._state = state
        for callback in list(self._state_callbacks):
            callback(state)

    # ------------------------------------------------------------------
    # Sending
    # ------------------------------------------------------------------

    def _take_req_id(self) -> int:
        req_id = self._next_req_id
        self._next_req_id = req_id % MAX_REQ_ID + 1
        return req_id

    async def request(
        self,
        command_field: int,
        body: bytes = b"",
        route: int = ROUTE_APP_TO_MAIN,
        response_timeout: float | None = None,
    ) -> Message:
        """Send a request and wait for its response."""
        async with self._request_lock:
            client = self._client
            if client is None or not client.is_connected:
                raise FestoolConnectionError("not connected")
            req_id = self._take_req_id()
            frame = encode_frame(build_request(req_id, command_field, body), route)
            future: asyncio.Future[Message] = asyncio.get_running_loop().create_future()
            self._pending[req_id] = future
            try:
                for start in range(0, len(frame), MAX_CHUNK):
                    await client.write_gatt_char(
                        FMP_WRITE_NO_RESPONSE_UUID,
                        frame[start : start + MAX_CHUNK],
                        response=False,
                    )
                async with asyncio.timeout(response_timeout or RESPONSE_TIMEOUT):
                    return await future
            except TimeoutError as err:
                raise FestoolTimeoutError(
                    f"no response to request {req_id} (field {command_field})"
                ) from err
            except (*BLEAK_RETRY_EXCEPTIONS, BleakError) as err:
                if _is_auth_error(err):
                    raise FestoolAuthenticationError(str(err)) from err
                raise FestoolConnectionError(str(err)) from err
            finally:
                self._pending.pop(req_id, None)

    async def query_state(self) -> CTState:
        """Query the state (this is also the handshake)."""
        await self.request(FIELD_STATE)
        return self._state

    async def set_power(self, on: bool) -> CTState:
        """Switch the motor on or off."""
        power = PowerState.ON if on else PowerState.OFF
        self._last_control = time.monotonic()
        await self.request(FIELD_CT_CONTROL, ct_control_body(power=power))
        return self._state

    async def set_suction(self, percent: int) -> CTState:
        """Set the suction power in percent (20..100)."""
        self._last_control = time.monotonic()
        await self.request(FIELD_CT_CONTROL, ct_control_body(suction=percent))
        return self._state

    async def identify(self) -> None:
        """Light the Bluetooth LED steadily for a few seconds."""
        await self.request(FIELD_IDENTIFY, identify_body(enable=True))

"""A fake CT that speaks FMP, used instead of a real Bleak client."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

from custom_components.festool_ct.api.const import (
    FMP_NOTIFY_UUID,
    FMP_WRITE_NO_RESPONSE_UUID,
)
from custom_components.festool_ct.api.protocol import (
    CT_POWER,
    CT_SUCTION,
    FIELD_CT_CONTROL,
    FIELD_REQ_ID,
    FIELD_STATE,
    TOP_EVENT,
    TOP_REQUEST,
    TOP_RESPONSE,
    FrameDecoder,
    decode_frame,
    decode_message,
    encode_frame,
    encode_len_field,
    encode_varint_field,
)

CT_ROUTE = 0x14


def state_body(power: int, suction: int) -> bytes:
    """Return a CT state message."""
    return encode_varint_field(CT_POWER, power) + encode_len_field(
        CT_SUCTION, encode_varint_field(1, suction)
    )


class FakeCT:
    """Behaves like the GATT side of a CT."""

    def __init__(self) -> None:
        """Initialize the fake."""
        self.power = 3
        self.suction = 33
        self.connected = False
        self.paired = False
        self.encryption_required = False
        """Like an ESPHome proxy: subscribing needs an explicitly encrypted link."""
        self.app_mode = True
        """Accept new bonds (an existing bond always encrypts)."""
        self.silent = False
        """Do not answer requests."""
        self.write_error: Exception | None = None
        self.notify_error: Exception | None = None
        self.connect_error: Exception | None = None
        self.requests: list[tuple[int, dict[int, int | bytes]]] = []
        self.connect_calls: list[dict[str, Any]] = []
        self.unpair_calls = 0
        self.unpair_error: Exception | None = None
        self._decoder = FrameDecoder()
        self._notify: Callable[[Any, bytearray], None] | None = None
        self._disconnected_callback: Callable[[Any], None] | None = None
        self.client: FakeClient | None = None

    async def establish_connection(
        self,
        _client_class: type,
        device: BLEDevice,
        _name: str,
        disconnected_callback: Callable[[Any], None] | None = None,
        **kwargs: Any,
    ) -> FakeClient:
        """Replacement for bleak_retry_connector.establish_connection."""
        self.connect_calls.append({"device": device, **kwargs})
        if kwargs.get("ble_device_callback"):
            kwargs["ble_device_callback"]()
        if self.connect_error is not None:
            raise self.connect_error
        self.connected = True
        self._disconnected_callback = disconnected_callback
        self.client = FakeClient(self)
        if kwargs.get("pair"):
            await self.client.pair()
        return self.client

    def drop_link(self) -> None:
        """Simulate the CT going away."""
        self.connected = False
        if self._disconnected_callback and self.client:
            self._disconnected_callback(self.client)

    def send(self, data: bytes) -> None:
        """Send raw notification bytes."""
        assert self._notify is not None
        self._notify(None, bytearray(data))

    def send_event(self, power: int) -> None:
        """Send an unsolicited state event."""
        proto = encode_len_field(
            TOP_EVENT, encode_len_field(7, encode_varint_field(CT_POWER, power))
        )
        self.power = power
        self.send(encode_frame(proto, CT_ROUTE))

    def _handle_write(self, data: bytes) -> None:
        for block in self._decoder.feed(data):
            proto = decode_frame(block).proto
            request = decode_message(proto)[TOP_REQUEST]
            assert isinstance(request, bytes)
            fields = decode_message(request)
            req_id = fields.pop(FIELD_REQ_ID)
            assert isinstance(req_id, int)
            self.requests.append((req_id, fields))
            if self.silent:
                continue
            self._answer(req_id, fields)

    def _answer(self, req_id: int, fields: dict[int, int | bytes]) -> None:
        ((field, body),) = fields.items()
        assert isinstance(body, bytes)
        if field == FIELD_CT_CONTROL:
            control = decode_message(body)
            if isinstance(power := control.get(CT_POWER), int):
                self.power = power
            if isinstance(suction := control.get(CT_SUCTION), bytes):
                value = decode_message(suction)[1]
                assert isinstance(value, int)
                self.suction = value
            answer = state_body(self.power, self.suction)
        elif field == FIELD_STATE:
            answer = state_body(self.power, self.suction)
        else:
            answer = b""
        response = encode_varint_field(FIELD_REQ_ID, req_id) + encode_len_field(
            field, answer
        )
        # Split the answer like the CT does (20 byte notifications).
        frame = encode_frame(encode_len_field(TOP_RESPONSE, response), CT_ROUTE)
        for start in range(0, len(frame), 20):
            self.send(frame[start : start + 20])


class FakeClient:
    """Replacement for BleakClientWithServiceCache."""

    def __init__(self, ct: FakeCT) -> None:
        """Initialize the client."""
        self._ct = ct
        self.encrypted = False
        self.pair_calls = 0

    @property
    def is_connected(self) -> bool:
        """Return the link state."""
        return self._ct.connected and self._ct.client is self

    async def start_notify(
        self, uuid: str, callback: Callable[[Any, bytearray], None]
    ) -> None:
        """Subscribe to notifications."""
        assert uuid == FMP_NOTIFY_UUID
        if self._ct.notify_error is not None:
            raise self._ct.notify_error
        if self._ct.encryption_required and not self.encrypted:
            raise BleakError("Insufficient Encryption (0x0f)")
        self._ct._notify = callback

    async def write_gatt_char(
        self, uuid: str, data: bytes, response: bool | None = None
    ) -> None:
        """Write a chunk."""
        assert uuid == FMP_WRITE_NO_RESPONSE_UUID
        assert response is False
        assert len(data) <= 20
        if self._ct.write_error is not None:
            raise self._ct.write_error
        if not self.is_connected:
            raise BleakError("not connected")
        self._ct._handle_write(data)

    async def pair(self) -> None:
        """Encrypt with the stored bond, or bond while in app mode."""
        self.pair_calls += 1
        if not self._ct.paired and not self._ct.app_mode:
            raise BleakError("Pairing failed: authentication failure")
        self._ct.paired = True
        self.encrypted = True

    async def unpair(self) -> None:
        """Remove the bond; like Home Assistant's client only on a live link."""
        if not self.is_connected:
            raise AttributeError("'NoneType' object has no attribute 'unpair'")
        self._ct.unpair_calls += 1
        if self._ct.unpair_error is not None:
            raise self._ct.unpair_error
        self._ct.paired = False
        self._ct.drop_link()

    async def disconnect(self) -> None:
        """Disconnect."""
        if self._ct.client is self and self._ct.connected:
            self._ct.drop_link()

"""FMP framing and message coding (docs/PROTOCOL.md, section B.4/B.5).

A frame on the wire is ``COBS(0x02, route, protobuf..., crc_hi, crc_lo) + 0x00``.
The protobuf part is coded by hand: the messages are tiny and the schema is only
partly known, so unknown fields are kept instead of dropped.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import IntEnum

from .const import FRAME_START, ROUTE_APP_TO_MAIN, SUCTION_MAX, SUCTION_MIN
from .exceptions import FestoolProtocolError

WIRE_VARINT = 0
WIRE_I64 = 1
WIRE_LEN = 2
WIRE_I32 = 5

# Top level fields of a frame.
TOP_REQUEST = 3
TOP_RESPONSE = 4
TOP_EVENT = 5

# Fields inside a request/response. Field 1 is always the request id.
FIELD_REQ_ID = 1
FIELD_DEVICE_INFO = 5
FIELD_SETTINGS = 12
FIELD_FIRMWARE = 13
FIELD_STATE = 21
FIELD_TELEMETRY = 33
FIELD_FAULTS = 34
FIELD_WATER_LEVEL = 37
FIELD_IDENTIFY = 42
FIELD_CT_CONTROL = 62

# Fields inside an unsolicited event.
EVENT_CT_STATE = 7
EVENT_WATER_LEVEL = 16

# Fields inside a CT state / CT control message.
CT_POWER = 1
CT_SUCTION = 4
CT_ORIGIN = 6
CT_SUCTION_PERCENT = 1

ORIGIN_APP = 1
IDENTIFY_SECONDS = 10


class PowerState(IntEnum):
    """Power value of the CT control message."""

    ON = 1
    # Seen by other implementations, meaning not verified (probably auto mode).
    AUTO = 2
    OFF = 3


# --------------------------------------------------------------------------
# Checksum and COBS
# --------------------------------------------------------------------------


def crc16(data: bytes) -> int:
    """Return the CRC-16 of an FMP payload (Modbus polynomial, init 0x0000)."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def cobs_encode(data: bytes) -> bytes:
    """COBS-encode data (without the trailing zero delimiter)."""
    out = bytearray()
    block = bytearray()
    for byte in data:
        if byte == 0:
            out.append(len(block) + 1)
            out += block
            block.clear()
            continue
        block.append(byte)
        if len(block) == 254:
            out.append(255)
            out += block
            block.clear()
    out.append(len(block) + 1)
    out += block
    return bytes(out)


def cobs_decode(data: bytes) -> bytes:
    """Decode one COBS block (without the trailing zero delimiter)."""
    out = bytearray()
    index = 0
    while index < len(data):
        code = data[index]
        if code == 0:
            raise FestoolProtocolError("zero byte inside COBS block")
        end = index + code
        if end > len(data):
            raise FestoolProtocolError("truncated COBS block")
        out += data[index + 1 : end]
        index = end
        if code != 0xFF and index < len(data):
            out.append(0)
    return bytes(out)


# --------------------------------------------------------------------------
# Protobuf
# --------------------------------------------------------------------------


def encode_varint(value: int) -> bytes:
    """Encode an unsigned varint."""
    if value < 0:
        raise ValueError("negative varint")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def encode_varint_field(number: int, value: int) -> bytes:
    """Encode a varint field."""
    return encode_varint(number << 3 | WIRE_VARINT) + encode_varint(value)


def encode_len_field(number: int, value: bytes) -> bytes:
    """Encode a length-delimited field."""
    return encode_varint(number << 3 | WIRE_LEN) + encode_varint(len(value)) + value


def _decode_varint(data: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise FestoolProtocolError("truncated varint")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            raise FestoolProtocolError("varint too long")


def iter_fields(data: bytes) -> Iterator[tuple[int, int, int | bytes]]:
    """Yield ``(field number, wire type, value)`` for every field of a message."""
    pos = 0
    while pos < len(data):
        tag, pos = _decode_varint(data, pos)
        number, wire = tag >> 3, tag & 0x07
        value: int | bytes
        if wire == WIRE_VARINT:
            value, pos = _decode_varint(data, pos)
        elif wire == WIRE_LEN:
            length, pos = _decode_varint(data, pos)
            if pos + length > len(data):
                raise FestoolProtocolError("truncated length-delimited field")
            value = data[pos : pos + length]
            pos += length
        elif wire == WIRE_I64:
            if pos + 8 > len(data):
                raise FestoolProtocolError("truncated 64-bit field")
            value = int.from_bytes(data[pos : pos + 8], "little")
            pos += 8
        elif wire == WIRE_I32:
            if pos + 4 > len(data):
                raise FestoolProtocolError("truncated 32-bit field")
            value = int.from_bytes(data[pos : pos + 4], "little")
            pos += 4
        else:
            raise FestoolProtocolError(f"unsupported wire type {wire}")
        yield number, wire, value


def decode_message(data: bytes) -> dict[int, int | bytes]:
    """Decode a message into a dict; for repeated fields the last value wins."""
    return {number: value for number, _wire, value in iter_fields(data)}


# --------------------------------------------------------------------------
# Frames
# --------------------------------------------------------------------------


def encode_frame(proto: bytes, route: int = ROUTE_APP_TO_MAIN) -> bytes:
    """Wrap a protobuf message into a complete frame, delimiter included."""
    payload = bytes((FRAME_START, route)) + proto
    crc = crc16(payload)
    return cobs_encode(payload + crc.to_bytes(2, "big")) + b"\x00"


@dataclass(frozen=True, slots=True)
class Frame:
    """A decoded frame."""

    route: int
    proto: bytes


def decode_frame(block: bytes) -> Frame:
    """Decode one COBS block (delimiter already removed) and check the CRC."""
    raw = cobs_decode(block)
    if len(raw) < 4:
        raise FestoolProtocolError("frame too short")
    payload, crc = raw[:-2], int.from_bytes(raw[-2:], "big")
    if crc16(payload) != crc:
        raise FestoolProtocolError("CRC mismatch")
    if payload[0] != FRAME_START:
        raise FestoolProtocolError(f"unexpected start byte {payload[0]:#04x}")
    return Frame(route=payload[1], proto=bytes(payload[2:]))


class FrameDecoder:
    """Reassemble frames from a stream of notification chunks."""

    max_size = 512

    def __init__(self) -> None:
        """Initialize the decoder."""
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        """Add a chunk and return every complete COBS block."""
        blocks: list[bytes] = []
        for byte in data:
            if byte == 0:
                if self._buffer:
                    blocks.append(bytes(self._buffer))
                    self._buffer.clear()
                continue
            self._buffer.append(byte)
            if len(self._buffer) > self.max_size:
                # Garbage or a lost delimiter: resynchronise on the next zero.
                self._buffer.clear()
        return blocks

    def reset(self) -> None:
        """Drop a partially received frame."""
        self._buffer.clear()


# --------------------------------------------------------------------------
# Requests
# --------------------------------------------------------------------------


def build_request(req_id: int, command_field: int, body: bytes = b"") -> bytes:
    """Return the protobuf bytes of a request."""
    inner = encode_varint_field(FIELD_REQ_ID, req_id) + encode_len_field(
        command_field, body
    )
    return encode_len_field(TOP_REQUEST, inner)


def ct_control_body(
    power: PowerState | None = None,
    suction: int | None = None,
    origin: int = ORIGIN_APP,
) -> bytes:
    """Return the body of a CT control command."""
    body = b""
    if power is not None:
        body += encode_varint_field(CT_POWER, int(power))
    if suction is not None:
        if not SUCTION_MIN <= suction <= SUCTION_MAX:
            raise ValueError(f"suction must be {SUCTION_MIN}..{SUCTION_MAX}")
        body += encode_len_field(
            CT_SUCTION, encode_varint_field(CT_SUCTION_PERCENT, suction)
        )
    return body + encode_varint_field(CT_ORIGIN, origin)


def identify_body(*, enable: bool) -> bytes:
    """Return the body of an identify command."""
    if not enable:
        return b""
    return encode_varint_field(1, 1) + encode_varint_field(2, IDENTIFY_SECONDS)


# --------------------------------------------------------------------------
# Responses and events
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CTState:
    """State of the CT as reported by the device."""

    power: int | None = None
    suction: int | None = None

    @property
    def is_on(self) -> bool | None:
        """Return True if the motor runs."""
        if self.power is None:
            return None
        return self.power == PowerState.ON

    def merge(self, other: CTState) -> CTState:
        """Return this state updated with the known values of ``other``."""
        return CTState(
            power=other.power if other.power is not None else self.power,
            suction=other.suction if other.suction is not None else self.suction,
        )


def parse_ct_state(data: bytes) -> CTState:
    """Parse a CT state/control message ({1: power, 4: {1: suction}, 6: origin})."""
    power: int | None = None
    suction: int | None = None
    for number, wire, value in iter_fields(data):
        if number == CT_POWER and wire == WIRE_VARINT:
            assert isinstance(value, int)
            power = value
        elif number == CT_SUCTION and wire == WIRE_LEN:
            assert isinstance(value, bytes)
            inner = decode_message(value)
            percent = inner.get(CT_SUCTION_PERCENT)
            if isinstance(percent, int) and 0 <= percent <= SUCTION_MAX:
                suction = percent
    return CTState(power=power, suction=suction)


@dataclass(frozen=True, slots=True)
class Message:
    """A decoded response or event."""

    kind: int
    """TOP_RESPONSE or TOP_EVENT."""
    route: int
    req_id: int | None
    fields: dict[int, int | bytes] = field(default_factory=dict)
    """The fields of the response/event, request id excluded."""

    @property
    def ct_state(self) -> CTState | None:
        """Return the CT state carried by this message, if any."""
        keys: tuple[int, ...] = (
            (FIELD_STATE, FIELD_CT_CONTROL)
            if self.kind == TOP_RESPONSE
            else (EVENT_CT_STATE,)
        )
        for key in keys:
            value = self.fields.get(key)
            if isinstance(value, bytes):
                return parse_ct_state(value)
        return None


def parse_message(frame: Frame) -> list[Message]:
    """Return the responses and events of a frame; requests are ignored."""
    messages: list[Message] = []
    for number, wire, value in iter_fields(frame.proto):
        if number not in (TOP_RESPONSE, TOP_EVENT) or wire != WIRE_LEN:
            continue
        assert isinstance(value, bytes)
        fields = decode_message(value)
        req_id = fields.pop(FIELD_REQ_ID, None)
        messages.append(
            Message(
                kind=number,
                route=frame.route,
                req_id=req_id if isinstance(req_id, int) else None,
                fields=fields,
            )
        )
    return messages

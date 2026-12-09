"""Tests for the FMP framing, using the frames verified on a CTLC SYS I."""

import pytest

from custom_components.festool_ct.api import CTState, FestoolProtocolError, PowerState
from custom_components.festool_ct.api.protocol import (
    FIELD_CT_CONTROL,
    FIELD_IDENTIFY,
    FIELD_STATE,
    TOP_EVENT,
    TOP_RESPONSE,
    Frame,
    FrameDecoder,
    build_request,
    cobs_decode,
    cobs_encode,
    crc16,
    ct_control_body,
    decode_frame,
    decode_message,
    encode_frame,
    encode_len_field,
    encode_varint,
    encode_varint_field,
    identify_body,
    iter_fields,
    parse_message,
)

# (request id, field, body, expected frame) from docs/PROTOCOL.md B.5.
VERIFIED_TX = [
    (1, FIELD_STATE, b"", "0902411a050801aa010385a600"),
    (
        2,
        FIELD_IDENTIFY,
        identify_body(enable=True),
        "1002411a090802d20204080110 0ad86400",
    ),
    (
        4,
        FIELD_CT_CONTROL,
        ct_control_body(power=PowerState.ON),
        "1002411a090804f20304080130 01e69c00",
    ),
    (
        5,
        FIELD_CT_CONTROL,
        ct_control_body(power=PowerState.OFF),
        "1002411a090805f20304080330 01eafc00",
    ),
]


@pytest.mark.parametrize(("req_id", "field", "body", "expected"), VERIFIED_TX)
def test_encode_verified_frames(
    req_id: int, field: int, body: bytes, expected: str
) -> None:
    """Our frames are byte-identical to the ones the CT accepted."""
    frame = encode_frame(build_request(req_id, field, body))
    assert frame == bytes.fromhex(expected.replace(" ", ""))


def _rx(payload_hex: str) -> bytes:
    """Build the wire bytes of a received COBS-decoded frame (payload | crc)."""
    raw = bytes.fromhex(payload_hex.replace(" ", ""))
    return cobs_encode(raw)


def test_decode_handshake_response() -> None:
    """The handshake answer carries power and suction."""
    block = _rx("02 14 22 0b 08 01 aa 01 06 08 03 22 02 08 21 0a 78")
    frame = decode_frame(block)
    assert frame.route == 0x14
    (message,) = parse_message(frame)
    assert message.kind == TOP_RESPONSE
    assert message.req_id == 1
    assert message.ct_state == CTState(power=3, suction=33)
    assert message.ct_state.is_on is False


@pytest.mark.parametrize(
    ("payload", "req_id", "power"),
    [
        ("02 14 22 0d 08 04 f2 03 08 08 01 22 02 08 21 30 01 c6 98", 4, 1),
        ("02 14 22 0d 08 05 f2 03 08 08 03 22 02 08 21 30 01 c5 46", 5, 3),
    ],
)
def test_decode_control_response(payload: str, req_id: int, power: int) -> None:
    """The control answer carries the new state."""
    (message,) = parse_message(decode_frame(_rx(payload)))
    assert message.req_id == req_id
    assert message.ct_state == CTState(power=power, suction=33)


def test_decode_identify_ack() -> None:
    """An ack without state has no CT state."""
    (message,) = parse_message(decode_frame(_rx("02 14 22 05 08 02 d2 02 00 e8 5a")))
    assert message.req_id == 2
    assert message.ct_state is None
    assert message.fields == {FIELD_IDENTIFY: b""}


def test_event() -> None:
    """Unsolicited events (field 5) carry the CT state in field 7."""
    proto = encode_len_field(TOP_EVENT, encode_len_field(7, encode_varint_field(1, 1)))
    frame = decode_frame(encode_frame(proto)[:-1])
    (message,) = parse_message(frame)
    assert message.kind == TOP_EVENT
    assert message.req_id is None
    assert message.ct_state == CTState(power=1)


def test_requests_are_ignored() -> None:
    """Echoed requests and unknown top level fields are skipped."""
    proto = build_request(1, FIELD_STATE) + encode_varint_field(9, 1)
    assert parse_message(Frame(route=0x41, proto=proto)) == []


def test_crc() -> None:
    """CRC init is 0x0000, not 0xFFFF."""
    assert crc16(b"") == 0
    assert crc16(bytes.fromhex("0241 1a050801aa0100".replace(" ", ""))) == 0x85A6


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\x00",
        b"\x00\x00",
        b"\x11\x22\x00\x33",
        bytes(range(1, 255)),
        bytes(range(1, 256)) * 2,
        bytes(300),
    ],
)
def test_cobs_roundtrip(data: bytes) -> None:
    """COBS encode/decode round trips and never emits zeros."""
    encoded = cobs_encode(data)
    assert 0 not in encoded
    assert cobs_decode(encoded) == data


def test_cobs_errors() -> None:
    """Broken COBS blocks raise."""
    with pytest.raises(FestoolProtocolError):
        cobs_decode(b"\x05\x01")
    with pytest.raises(FestoolProtocolError):
        cobs_decode(b"\x02\x01\x00")


@pytest.mark.parametrize(
    ("block", "message"),
    [
        (cobs_encode(b"\x02\x41\x00"), "too short"),
        (cobs_encode(b"\x02\x41\x00\x00\x00"), "CRC"),
        (
            cobs_encode(b"\x03\x41" + crc16(b"\x03\x41").to_bytes(2, "big")),
            "start byte",
        ),
    ],
)
def test_frame_errors(block: bytes, message: str) -> None:
    """Broken frames raise."""
    with pytest.raises(FestoolProtocolError, match=message):
        decode_frame(block)


def test_frame_decoder_chunks() -> None:
    """Frames split over notifications and several frames in one chunk."""
    first = encode_frame(build_request(1, FIELD_STATE))
    second = encode_frame(build_request(2, FIELD_STATE))
    decoder = FrameDecoder()
    stream = b"\x00" + first + second
    blocks: list[bytes] = []
    for start in range(0, len(stream), 5):
        blocks += decoder.feed(stream[start : start + 5])
    assert [decode_frame(block).proto for block in blocks] == [
        build_request(1, FIELD_STATE),
        build_request(2, FIELD_STATE),
    ]


def test_frame_decoder_overflow_and_reset() -> None:
    """Garbage without delimiter is dropped."""
    decoder = FrameDecoder()
    assert decoder.feed(b"\x01" * (FrameDecoder.max_size + 1)) == []
    assert decoder.feed(b"\x00") == []
    decoder.feed(b"\x05\x06")
    decoder.reset()
    assert decoder.feed(b"\x00") == []


def test_varint() -> None:
    """Varints with several bytes."""
    assert encode_varint(0) == b"\x00"
    assert encode_varint(300) == b"\xac\x02"
    assert decode_message(encode_varint_field(62, 300)) == {62: 300}
    with pytest.raises(ValueError, match="negative"):
        encode_varint(-1)


def test_fixed_width_fields() -> None:
    """64/32 bit fields are decoded, unknown wire types raise."""
    data = (
        bytes([1 << 3 | 1])
        + (5).to_bytes(8, "little")
        + bytes([2 << 3 | 5])
        + (7).to_bytes(4, "little")
    )
    assert decode_message(data) == {1: 5, 2: 7}
    with pytest.raises(FestoolProtocolError, match="wire type"):
        decode_message(bytes([1 << 3 | 3]))


@pytest.mark.parametrize(
    "data",
    [
        b"\x08",  # varint missing
        b"\x08\x80",  # truncated varint
        b"\x0a\x05\x01",  # truncated length-delimited
        b"\x09\x01",  # truncated 64 bit
        b"\x0d\x01",  # truncated 32 bit
        b"\x08" + b"\xff" * 10 + b"\x01",  # varint too long
    ],
)
def test_truncated(data: bytes) -> None:
    """Truncated messages raise."""
    with pytest.raises(FestoolProtocolError):
        list(iter_fields(data))


def test_ct_control_body() -> None:
    """Suction and power can be combined, suction is range checked."""
    assert ct_control_body(suction=50) == bytes.fromhex(
        "2202083230 01".replace(" ", "")
    )
    assert ct_control_body(power=PowerState.ON, suction=20) == bytes.fromhex(
        "0801220208143001"
    )
    assert identify_body(enable=False) == b""
    with pytest.raises(ValueError, match="suction"):
        ct_control_body(suction=10)


def test_state_merge_and_parse() -> None:
    """Unknown values do not overwrite known ones; bad suction is ignored."""
    state = CTState(power=1, suction=50)
    assert state.merge(CTState(power=3)) == CTState(power=3, suction=50)
    assert CTState().is_on is None
    (message,) = parse_message(
        Frame(
            route=0x14,
            proto=encode_len_field(
                TOP_RESPONSE,
                encode_varint_field(1, 3)
                + encode_len_field(
                    FIELD_STATE,
                    encode_len_field(4, encode_varint_field(1, 200))
                    + encode_varint_field(9, 1),
                ),
            ),
        )
    )
    assert message.ct_state == CTState()

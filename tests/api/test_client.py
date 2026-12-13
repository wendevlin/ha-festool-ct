"""Tests for the CT client."""

from collections.abc import Generator
from unittest.mock import patch

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
import pytest

from custom_components.festool_ct.api import (
    CTState,
    FestoolAuthenticationError,
    FestoolConnectionError,
    FestoolCT,
    FestoolTimeoutError,
)
from custom_components.festool_ct.api.const import ROUTE_APP_TO_BLE
from custom_components.festool_ct.api.protocol import (
    FIELD_CT_CONTROL,
    FIELD_FIRMWARE,
    FIELD_IDENTIFY,
    FIELD_STATE,
    encode_frame,
)

from ..fake_ct import FakeCT

ADDRESS = "C9:00:00:00:00:01"


@pytest.fixture
def fake() -> Generator[FakeCT]:
    """Patch the connection to a fake CT."""
    fake = FakeCT()
    with (
        patch(
            "custom_components.festool_ct.api.client.establish_connection",
            fake.establish_connection,
        ),
    ):
        yield fake


@pytest.fixture
def device() -> FestoolCT:
    """Return a client."""
    return FestoolCT(ADDRESS, ble_device=BLEDevice(ADDRESS, "CTLC SYS I 1", None))


async def test_connect_and_control(fake: FakeCT, device: FestoolCT) -> None:
    """Connect, handshake, power and suction."""
    states: list[CTState] = []
    unsub = device.register_state_callback(states.append)
    assert device.name == "CTLC SYS I 1"
    assert device.address == ADDRESS
    await device.connect(pair=True)
    assert fake.paired
    assert device.is_connected
    assert device.state == CTState(power=3, suction=33)

    assert await device.set_power(True) == CTState(power=1, suction=33)
    assert fake.power == 1
    assert await device.set_suction(60) == CTState(power=1, suction=60)
    await device.identify()
    assert [field for _, fields in fake.requests for field in fields] == [
        FIELD_STATE,
        FIELD_CT_CONTROL,
        FIELD_CT_CONTROL,
        FIELD_IDENTIFY,
    ]
    assert [req_id for req_id, _ in fake.requests] == [1, 2, 3, 4]
    assert states == [
        CTState(power=3, suction=33),
        CTState(power=1, suction=33),
        CTState(power=1, suction=60),
    ]
    unsub()
    await device.set_power(False)
    assert len(states) == 3

    # connect is a no-op while connected
    await device.connect()
    assert len(fake.connect_calls) == 1

    await device.disconnect()
    assert not device.is_connected
    await device.disconnect()


async def test_request_ids_wrap(fake: FakeCT, device: FestoolCT) -> None:
    """Request ids cycle through 1..127."""
    await device.connect()
    device._next_req_id = 127
    await device.query_state()
    await device.query_state()
    assert [req_id for req_id, _ in fake.requests][-2:] == [127, 1]


async def test_raw_request_and_events(fake: FakeCT, device: FestoolCT) -> None:
    """Raw requests and unsolicited events."""
    await device.connect()
    message = await device.request(FIELD_FIRMWARE, route=ROUTE_APP_TO_BLE)
    assert message.fields == {FIELD_FIRMWARE: b""}
    fake.send_event(1)
    assert device.state.is_on
    # garbage is ignored
    fake.send(b"\x05\x01\x02\x00")
    fake.send(encode_frame(b"\xff"))
    assert len(device.last_messages) == 3


async def test_unexpected_disconnect(fake: FakeCT, device: FestoolCT) -> None:
    """Disconnect callbacks only run for lost links."""
    lost: list[None] = []
    unsub = device.register_disconnect_callback(lambda: lost.append(None))
    await device.connect()
    fake.drop_link()
    assert lost == [None]
    assert not device.is_connected
    with pytest.raises(FestoolConnectionError, match="not connected"):
        await device.query_state()

    await device.connect()
    await device.disconnect()
    assert lost == [None]
    unsub()


async def test_stale_disconnect_ignored(fake: FakeCT, device: FestoolCT) -> None:
    """A disconnect of an old client does not touch the new link."""
    await device.connect()
    old = fake.client
    fake.drop_link()
    await device.connect()
    assert old is not None
    device._on_disconnected(old)  # type: ignore[arg-type]
    assert device.is_connected


async def test_connect_without_device(fake: FakeCT) -> None:
    """The BLE device must be known."""
    device = FestoolCT(ADDRESS)
    assert device.name == ADDRESS
    with pytest.raises(FestoolConnectionError, match="not seen"):
        await device.connect()
    device.set_ble_device(BLEDevice(ADDRESS, None, None))
    await device.connect()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (BleakError("Insufficient Authentication"), FestoolAuthenticationError),
        (BleakError("le-connection-abort-by-local"), FestoolConnectionError),
        (TimeoutError(), FestoolConnectionError),
    ],
)
async def test_connect_errors(
    fake: FakeCT, device: FestoolCT, error: Exception, expected: type[Exception]
) -> None:
    """Connection errors are mapped."""
    fake.connect_error = error
    with pytest.raises(expected):
        await device.connect()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (BleakError("Encryption required"), FestoolAuthenticationError),
        (BleakError("failed"), FestoolConnectionError),
    ],
)
async def test_notify_errors(
    fake: FakeCT, device: FestoolCT, error: Exception, expected: type[Exception]
) -> None:
    """Errors while subscribing drop the link."""
    fake.notify_error = error
    with pytest.raises(expected):
        await device.connect()
    assert not device.is_connected
    assert not fake.connected


async def test_handshake_timeout(fake: FakeCT, device: FestoolCT) -> None:
    """A CT that does not answer is a connection error."""
    fake.silent = True
    with (
        patch("custom_components.festool_ct.api.client.RESPONSE_TIMEOUT", 0.01),
        pytest.raises(FestoolConnectionError, match="handshake"),
    ):
        await device.connect()
    assert not fake.connected


async def test_handshake_link_lost(fake: FakeCT, device: FestoolCT) -> None:
    """A write error during the handshake drops the link."""
    fake.write_error = BleakError("gone")
    with pytest.raises(FestoolConnectionError, match="gone"):
        await device.connect()
    assert not device.is_connected


async def test_request_errors(fake: FakeCT, device: FestoolCT) -> None:
    """Write errors and timeouts while connected."""
    await device.connect()
    fake.silent = True
    with (
        patch("custom_components.festool_ct.api.client.RESPONSE_TIMEOUT", 0.01),
        pytest.raises(FestoolTimeoutError),
    ):
        await device.query_state()
    fake.silent = False
    fake.write_error = BleakError("Insufficient Encryption (0x0f)")
    with pytest.raises(FestoolAuthenticationError):
        await device.set_power(True)
    fake.write_error = BleakError("Disconnected")
    with pytest.raises(FestoolConnectionError):
        await device.set_power(True)
    assert device._pending == {}


async def test_pending_failed_on_disconnect(fake: FakeCT, device: FestoolCT) -> None:
    """A lost link fails a waiting request at once."""
    await device.connect()
    fake.silent = True
    fake.write_error = None

    async def drop() -> None:
        fake.drop_link()

    import asyncio

    task = asyncio.create_task(device.query_state())
    await asyncio.sleep(0)
    await drop()
    with pytest.raises(FestoolConnectionError, match="lost"):
        await task


async def test_stale_state_after_command(fake: FakeCT, device: FestoolCT) -> None:
    """A state query right after a command does not revert the new state."""
    await device.connect()
    await device.set_power(True)
    fake.power = 3  # the CT still reports the old state
    assert (await device.query_state()).is_on
    with patch(
        "custom_components.festool_ct.api.client.time.monotonic",
        return_value=1e9,
    ):
        assert (await device.query_state()).is_on is False


async def test_bad_state_in_valid_frame(fake: FakeCT, device: FestoolCT) -> None:
    """A frame with a valid CRC but a broken state message is dropped."""
    from custom_components.festool_ct.api.protocol import (
        TOP_EVENT,
        encode_len_field,
    )

    await device.connect()
    fake.send(encode_frame(encode_len_field(TOP_EVENT, encode_len_field(7, b"\x08"))))
    assert device.state == CTState(power=3, suction=33)
    assert (await device.query_state()).power == 3


async def test_unpair_without_device(fake: FakeCT) -> None:
    """Nothing to unpair without a BLE device."""
    device = FestoolCT(ADDRESS)
    await device.unpair()
    assert fake.unpair_calls == 0


async def test_unpair_connects_first(fake: FakeCT, device: FestoolCT) -> None:
    """Without a link, unpair connects (without pairing) and removes the bond."""
    fake.paired = True
    await device.unpair()
    assert fake.unpair_calls == 1
    assert not fake.paired
    assert not fake.connected
    assert fake.connect_calls[-1].get("pair") is None


async def test_unpair_on_live_link(fake: FakeCT, device: FestoolCT) -> None:
    """A live link is reused; disconnect callbacks are not called."""
    lost: list[None] = []
    device.register_disconnect_callback(lambda: lost.append(None))
    await device.connect()
    await device.unpair()
    assert len(fake.connect_calls) == 1
    assert fake.unpair_calls == 1
    assert not device.is_connected
    assert lost == []


async def test_unpair_errors(fake: FakeCT, device: FestoolCT) -> None:
    """Unpair failures are only logged."""
    fake.unpair_error = NotImplementedError()
    await device.unpair()
    assert fake.unpair_calls == 1
    fake.connect_error = BleakError("off")
    await device.unpair()
    assert fake.unpair_calls == 1


async def test_connect_encrypts_with_stored_bond(
    fake: FakeCT, device: FestoolCT
) -> None:
    """An ESPHome proxy needs an explicit pair() to encrypt a bonded link."""
    fake.paired = True
    fake.app_mode = False
    fake.encryption_required = True
    await device.connect()
    assert device.is_connected
    assert device.state == CTState(power=3, suction=33)
    assert fake.client is not None
    assert fake.client.pair_calls == 1


async def test_connect_without_bond_needs_pairing(
    fake: FakeCT, device: FestoolCT
) -> None:
    """Without a bond and outside app mode the CT has to be paired again."""
    fake.app_mode = False
    fake.encryption_required = True
    with pytest.raises(FestoolAuthenticationError):
        await device.connect()
    assert not device.is_connected


async def test_connect_encryption_not_supported(
    fake: FakeCT, device: FestoolCT
) -> None:
    """A backend that cannot pair reports the original auth error."""
    fake.paired = True
    fake.encryption_required = True
    with (
        patch(
            "tests.fake_ct.FakeClient.pair", side_effect=NotImplementedError("no pair")
        ),
        pytest.raises(FestoolAuthenticationError, match="Insufficient Encryption"),
    ):
        await device.connect()


async def test_connect_pair_with_encryption_required(
    fake: FakeCT, device: FestoolCT
) -> None:
    """Pairing in app mode encrypts the link right away."""
    fake.encryption_required = True
    await device.connect(pair=True)
    assert device.is_connected
    assert fake.paired
    assert fake.client is not None
    assert fake.client.pair_calls == 1

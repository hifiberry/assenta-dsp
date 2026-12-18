import pytest

from hbdsp.device import Device
from hbdsp.fake import FakeBus


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("HBDSP_STATE_DIR", str(tmp_path / "state"))
    return tmp_path / "state"


@pytest.fixture
def fake8(state_dir):
    return FakeBus("dac8xhd")


@pytest.fixture
def dev8(fake8):
    return Device.open(bus=1, smbus=fake8)


@pytest.fixture
def fake2(state_dir):
    return FakeBus("assenta")


@pytest.fixture
def dev2(fake2, monkeypatch):
    monkeypatch.setattr("hbdsp.device.time.sleep", lambda s: None)
    return Device.open(bus=1, smbus=fake2)

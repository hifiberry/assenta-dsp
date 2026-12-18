import pytest

from hbdsp import protocol as P
from hbdsp.device import Device, Filter, Refused
from hbdsp.fake import FakeBus


def fill(dev, n, path="pre"):
    k = 0
    for p in ("pre", "post"):
        for ch in range(dev.topology.channels):
            for st in range(dev.topology.stages):
                if k == n:
                    return
                dev.set_filter(ch, p, st, Filter("PEQ", 1000, 1, 1))
                k += 1


def test_open_reads_topology(dev8):
    t = dev8.topology
    assert t.channels == 8 and t.flags == 0x0F and t.limits[1] == 160 and t.matrix == 8
    assert not dev8.legacy


def test_refused_reason_pool(dev8):
    fill(dev8, 160)
    with pytest.raises(Refused) as e:
        dev8.set_filter(7, "post", 19, Filter("PEQ", 1000, 1, 1))
    assert "pool full at 48 kHz" in e.value.reason and "160" in e.value.reason


def test_refused_reason_range(dev8):
    with pytest.raises(Refused) as e:
        dev8.set_filter(0, "pre", 0, Filter("PEQ", 30000, 1, 1))
    assert "out of range" in e.value.reason


def test_legacy_range_checked_client_side(dev2, fake2):
    assert dev2.legacy
    with pytest.raises(Refused) as e:
        dev2.set_filter(0, "pre", 0, Filter("PEQ", 1000, 1, 45))
    assert "out of range" in e.value.reason
    assert not any(reg == P.REG_SET_FILTER for reg, _ in fake2.writes)


def test_read_config_roundtrip_full(dev8):
    dev8.set_filter(3, "post", 2, Filter("HSH", 5000, 0.7, 3))
    dev8.set_volume(3, "in", -6)
    dev8.set_delay(3, 1234)
    dev8.set_mix(4, 0, 1.0)
    dev8.set_ramp(200)
    c = dev8.read_config()
    f = c.channels[3].post[2]
    assert f.type == "HSH" and abs(f.freq - 5000) < 1e-3 and abs(f.gain - 3) < 1e-6
    assert abs(c.channels[3].vol_in_db + 6) < 0.01 and c.channels[3].delay_us == 1234
    assert c.matrix[4][0] == 1.0 and c.matrix[4][4] == 1.0 and c.ramp_ms == 200


def test_legacy_cache(dev2, fake2, monkeypatch):
    dev2.set_volume(1, "out", -3)
    dev2.set_mix(0, 1, 0.5)
    again = Device.open(bus=1, smbus=fake2)
    c = again.read_config()
    assert abs(c.channels[1].vol_out_db + 3) < 0.01
    assert c.matrix[0][1] == 0.5
    assert c.cached                         # marked as values from the state file


def test_retry_on_121(dev8, fake8):
    fake8.fail_next(2)
    assert dev8.status().ready


def test_no_delays_with_fast_cursor(fake8, monkeypatch, state_dir):
    calls = []
    monkeypatch.setattr("hbdsp.device.time.sleep", lambda s: calls.append(s))
    Device.open(bus=1, smbus=fake8).read_config()
    assert calls == []


def test_delays_on_legacy(fake2, monkeypatch, state_dir):
    calls = []
    monkeypatch.setattr("hbdsp.device.time.sleep", lambda s: calls.append(s))
    Device.open(bus=1, smbus=fake2).read_config()
    assert calls and P.LEGACY_WRITE_DELAY in calls


def test_status_and_overload(dev8, fake8):
    fill(dev8, 100)
    fake8.rate = 192000
    s = dev8.status()
    assert s.overload and s.rate == 192000 and dev8.pool_now() == 32
    assert dev8.active_count(dev8.read_config()) == 100


def test_presets(dev8):
    dev8.set_filter(0, "pre", 0, Filter("LPF", 100, 0.7, 0))
    dev8.save_preset(2)
    dev8.reset()
    assert dev8.read_config().channels[0].pre[0].type == "BYPASS"
    assert dev8.presets() == {2}
    dev8.load_preset(2)
    assert dev8.read_config().channels[0].pre[0].type == "LPF"


def test_names_in_state(dev8, fake8):
    dev8.state.names[3] = "Tweeter L"
    dev8.state.save()
    assert Device.open(bus=1, smbus=fake8).state.names[3] == "Tweeter L"


def test_aliases(dev2):
    dev2.set_filter("R", "post", 0, Filter("peq", 1000, 1, 2))
    assert dev2.read_config().channels[1].post[0].type == "PEQ"

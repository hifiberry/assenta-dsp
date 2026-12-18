"""On a Pi with a DAC8x HD (firmware >= 0.3.0). Changes the board's settings
and resets it at the end. Run: HBDSP_HW=1 pytest -m hw"""

import os
import time

import pytest

from hbdsp.device import Device, Filter, Refused
from hbdsp.setup import export_setup, import_setup

pytestmark = [pytest.mark.hw,
              pytest.mark.skipif(os.environ.get("HBDSP_HW") != "1", reason="needs a board (HBDSP_HW=1)")]


@pytest.fixture
def dev(tmp_path, monkeypatch):
    monkeypatch.setenv("HBDSP_STATE_DIR", str(tmp_path / "state"))
    d = Device.open()
    d.reset()
    yield d
    d.reset()
    d.close()


def test_hw_roundtrip(dev):
    assert not dev.legacy and dev.topology.channels == 8
    dev.set_filter(3, "pre", 2, Filter("PEQ", 6500, 2, -3))
    dev.set_volume(3, "out", -6)
    dev.set_delay(3, 1234)
    dev.set_mix(4, 0, 1.0)
    dev.set_ramp(200)
    c = dev.read_config()
    f = c.channels[3].pre[2]
    assert f.type == "PEQ" and abs(f.freq - 6500) < 0.01 and abs(f.q - 2) < 1e-6 and abs(f.gain + 3) < 1e-6
    assert abs(c.channels[3].vol_out_db + 6) < 0.01 and c.channels[3].delay_us == 1234
    assert c.matrix[4][0] == 1.0 and c.matrix[4][4] == 1.0 and c.ramp_ms == 200 and not c.cached


def test_hw_refusal_reason(dev):
    rate = dev.status().rate
    pool = dev.pool_now(rate)
    n = 0
    with pytest.raises(Refused) as e:
        for ch in range(8):
            for path in ("pre", "post"):
                for st in range(20):
                    dev.set_filter(ch, path, st, Filter("PEQ", 1000, 1, 1))
                    n += 1
    assert n == pool
    assert ("%g kHz" % (rate / 1000)) in e.value.reason and str(pool) in e.value.reason


def test_hw_export_import(dev, tmp_path):
    dev.set_filter(0, "pre", 0, Filter("HPF", 30, 0.7, 0))
    dev.set_filter(4, "post", 3, Filter("LPF", 80, 0.707, 0))
    dev.set_mix(4, 0, 1.0)
    dev.set_mix(4, 1, 1.0)
    dev.set_mix(4, 4, 0.0)
    dev.set_volume(2, "in", -12)
    before = dev.read_config()
    f = tmp_path / "s.json"
    export_setup(dev, f)
    dev.reset()
    import_setup(dev, f)
    after = dev.read_config()
    assert after.matrix == before.matrix
    for a, b in zip(after.channels, before.channels):
        assert [x.type for x in a.pre + a.post] == [x.type for x in b.pre + b.post]
        assert abs(a.vol_in_db - b.vol_in_db) < 0.01 and a.delay_us == b.delay_us


def test_hw_read_speed(dev):
    t = time.monotonic()
    dev.read_config()
    assert time.monotonic() - t < 3.0

"""Edge cases: values at the limits, damaged files, refusals, legacy boards."""
import json
import struct

import pytest

from hbdsp import protocol as P
from hbdsp.device import Device, Filter, Refused
from hbdsp.fake import FakeBus
from hbdsp.setup import export_setup, import_rew, import_setup

CURSORS = (P.REG_GET_FILTER, P.REG_GET_DELAY, P.REG_GET_CROSSMIX, P.REG_GET_VOLUME)


def commands(fake):
    return [w for w in fake.writes if w[0] not in CURSORS]


def fill(dev, n, skip_ch=None):
    k = 0
    for ch in range(dev.topology.channels):
        for path in ("pre", "post"):
            for st in range(dev.topology.stages):
                if k < n and ch != skip_ch:
                    dev.set_filter(ch, path, st, Filter("PEQ", 1000, 1, 1))
                    k += 1


# -80 dB reads back as -80.0000002 and must still be writable
def test_minus_80_db_reads_back_writable(dev8, tmp_path):
    dev8.set_volume(3, "out", -80)
    c = dev8.read_config()
    assert c.channels[3].vol_out_db == -80.0
    f = tmp_path / "s.json"
    export_setup(dev8, f)
    dev8.reset()
    import_setup(dev8, f)
    assert dev8.read_config().channels[3].vol_out_db == -80.0


# legacy cache follows preset save/load
def test_legacy_cache_follows_presets(dev2):
    dev2.set_volume(0, "out", -6)
    dev2.save_preset(1)
    dev2.set_volume(0, "out", -20)
    dev2.load_preset(1)
    assert dev2.read_config().channels[0].vol_out_db == -6


def test_legacy_preset_saved_elsewhere_is_marked_unknown(dev2, fake2):
    fake2.presets[2] = fake2._snapshot()          # saved by another tool
    dev2.set_volume(0, "out", -20)
    dev2.load_preset(2)
    c = dev2.read_config()
    assert c.cached and "unknown" in c.note


# import writes soft-unmute and ramp explicitly; legacy reset keeps the ramp
def test_import_clears_soft_unmute(dev8, fake8, tmp_path):
    f = tmp_path / "s.json"
    export_setup(dev8, f)                          # soft_unmute false
    dev8.set_soft_unmute(True)
    import_setup(dev8, f)
    assert fake8.soft_unmute is False


def test_legacy_reset_keeps_ramp(dev2, fake2):
    dev2.set_ramp(200)
    dev2.reset()
    assert fake2.ramp_ms == 200 and dev2.read_config().ramp_ms == 200


# routing and preset refusals explained
def test_routing_refusal_explained(dev8):
    fill(dev8, 157)
    with pytest.raises(Refused) as e:
        dev8.set_mix(4, 0, 1.0)
    assert "pool full at 48 kHz" in e.value.reason and "routing" in e.value.reason


def test_preset_refusal_explained(dev8, fake8):
    fill(dev8, 100)
    dev8.save_preset(1)
    dev8.reset()
    fake8.rate = 192000
    with pytest.raises(Refused) as e:
        dev8.load_preset(1)
    assert "preset 1" in e.value.reason and "192 kHz" in e.value.reason and "32" in e.value.reason


# damaged setup file refused before any write
def test_damaged_setup_refused_before_writes(dev8, fake8, tmp_path):
    dev8.set_filter(0, "pre", 0, Filter("HPF", 30, 0.7, 0))
    f = tmp_path / "s.json"
    export_setup(dev8, f)
    d = json.loads(f.read_text())
    d["config"]["matrix"] = [[1.0, 0.0], [0.0, 1.0]]
    f.write_text(json.dumps(d))
    n = len(commands(fake8))
    with pytest.raises(Refused) as e:
        import_setup(dev8, f)
    assert "damaged" in e.value.reason and len(commands(fake8)) == n


# REW values checked with line numbers before any write; "ON None" is an unused slot
def test_rew_range_checked_before_writes(dev8, fake8, tmp_path):
    f = tmp_path / "r.txt"
    f.write_text("Filter  1: ON  PK  Fc 100 Hz  Gain -3.0 dB  Q 1.0\n"
                 "Filter  2: ON  None\n"
                 "Filter  3: ON  PK  Fc 200 Hz  Gain -45.0 dB  Q 1.0\n")
    n = len(commands(fake8))
    with pytest.raises(Refused) as e:
        import_rew(dev8, f, 0, "pre")
    assert "line 3" in e.value.reason and "gain" in e.value.reason
    assert len(commands(fake8)) == n


def test_rew_checks_pool_first(dev8, fake8, tmp_path):
    fill(dev8, 159, skip_ch=0)
    f = tmp_path / "r.txt"
    f.write_text("".join("Filter %d: ON  PK  Fc %d Hz  Gain -1.0 dB  Q 1.0\n" % (i, 100 * i) for i in (1, 2, 3)))
    n = len(commands(fake8))
    with pytest.raises(Refused) as e:
        import_rew(dev8, f, 0, "pre")
    assert "pool" in e.value.reason and len(commands(fake8)) == n


# a board that stays busy is an error, not a success
def test_busy_timeout_is_an_error(dev8, fake8, monkeypatch):
    t = [0.0]

    def clock():
        t[0] += 0.5
        return t[0]
    monkeypatch.setattr("hbdsp.device.time.monotonic", clock)
    fake8.stuck_busy = True
    with pytest.raises(OSError) as e:
        dev8.set_delay(0, 10)
    assert "busy" in str(e.value)


# the fake behaves like the firmware
def test_fake_accepts_toward_identity_at_pool_limit(dev8, fake8):
    fake8.rate = 192000
    for o, i, g in ((0, 0, 0.0), (1, 1, 0.0), (2, 2, 0.0), (3, 3, 0.0), (4, 4, 0.0), (5, 5, 0.0),
                    (6, 6, 0.0), (7, 7, 0.0), (1, 0, 1.0), (2, 1, 1.0), (3, 1, 1.0)):
        dev8.set_mix(o, i, g)
    fill(dev8, 32 - P.mix_cost(fake8.mix))
    for o, i, g in ((1, 0, 0.0), (2, 1, 0.0), (1, 1, 1.0), (2, 2, 1.0), (3, 1, 0.0),
                    (3, 3, 1.0), (4, 4, 1.0), (5, 5, 1.0), (6, 6, 1.0), (7, 7, 1.0), (0, 0, 1.0)):
        dev8.set_mix(o, i, g)                      # never refused
    assert P.mix_cost(fake8.mix) == 0


def test_fake_cursor_select_clears_refused(fake8):
    fake8.write_i2c_block_data(0x6F, P.REG_SET_FILTER, [9])
    assert fake8.read_i2c_block_data(0x6F, P.REG_STATUS, 1)[0] & P.ST_REFUSED
    fake8.write_i2c_block_data(0x6F, P.REG_GET_FILTER, [0, 0, 0])
    assert not fake8.read_i2c_block_data(0x6F, P.REG_STATUS, 1)[0] & P.ST_REFUSED


def test_fake_assenta_clamps_and_accepts_like_the_board(fake2):
    fake2.write_i2c_block_data(0x6F, P.REG_SET_VOLUME, list(struct.pack("<BBf", 1, 0, -120.0)))
    assert abs(fake2.vol_out[0] - 10 ** (-80 / 20)) < 1e-9
    fake2.write_i2c_block_data(0x6F, P.REG_SET_FILTER, P.pack_filter(0, 0, 0, 3, 1000, 1, 45))
    assert fake2.pre[0][0].gain == 45

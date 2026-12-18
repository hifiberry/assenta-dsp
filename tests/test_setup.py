import json

import pytest

from hbdsp import protocol as P
from hbdsp.device import Device, Filter, Refused
from hbdsp.setup import export_setup, import_rew, import_setup, parse_rew

SAMPLE = (__import__("pathlib").Path(__file__).parent / "data" / "rew_sample.txt").read_text()


def rounded(cfg):
    def r(x):
        if isinstance(x, float):
            return round(x, 3)
        if isinstance(x, list):
            return [r(v) for v in x]
        if isinstance(x, dict):
            return {k: r(v) for k, v in x.items()}
        return x
    from dataclasses import asdict
    return r(asdict(cfg))


CURSORS = (P.REG_GET_FILTER, P.REG_GET_DELAY, P.REG_GET_CROSSMIX, P.REG_GET_VOLUME)


def commands(fake):
    """Writes that change something (cursor selects for reading excluded)."""
    return [w for w in fake.writes if w[0] not in CURSORS]


def configure(dev):
    dev.set_mix(4, 0, 1.0)
    dev.set_mix(5, 1, 1.0)
    dev.set_mix(5, 5, 0.0)
    dev.set_filter(0, "pre", 0, Filter("HPF", 30, 0.7, 0))
    dev.set_filter(4, "post", 3, Filter("PEQ", 1000, 2, -3))
    dev.set_volume(2, "out", -12)
    dev.set_delay(5, 500)
    dev.set_ramp(50)
    dev.state.names[4] = "Sub"
    dev.state.save()


def test_export_import_roundtrip(dev8, tmp_path):
    configure(dev8)
    before = rounded(dev8.read_config())
    f = tmp_path / "s.json"
    export_setup(dev8, f)
    data = json.loads(f.read_text())
    assert data["format"] == "hbdsp-setup" and data["version"] == 1 and data["channels"] == 8
    assert data["names"] == {"4": "Sub"}
    dev8.reset()
    dev8.state.names.clear()
    import_setup(dev8, f)
    assert rounded(dev8.read_config()) == before
    assert dev8.state.names[4] == "Sub"


def test_import_topology_mismatch(dev8, dev2, fake2, tmp_path):
    f = tmp_path / "s.json"
    export_setup(dev8, f)
    n = len(commands(fake2))
    with pytest.raises(Refused) as e:
        import_setup(dev2, f)
    assert "8 channels" in e.value.reason and "2" in e.value.reason
    assert len(commands(fake2)) == n


def test_import_io_error_restores(dev8, fake8, tmp_path, monkeypatch):
    monkeypatch.setattr("hbdsp.device.time.sleep", lambda s: None)
    configure(dev8)
    f = tmp_path / "s.json"
    export_setup(dev8, f)
    dev8.reset()
    dev8.set_filter(1, "pre", 7, Filter("LPF", 8000, 0.7, 0))
    snapshot = rounded(dev8.read_config())

    real = fake8.write_i2c_block_data
    count = {"n": 0, "armed": True}

    def counting(addr, reg, data):
        if reg not in (P.REG_GET_FILTER, P.REG_GET_DELAY, P.REG_GET_CROSSMIX, P.REG_GET_VOLUME):
            count["n"] += 1
            if count["n"] == 3 and count["armed"]:
                count["armed"] = False
                fake8.fail_next(10)
        return real(addr, reg, data)

    monkeypatch.setattr(fake8, "write_i2c_block_data", counting)
    with pytest.raises(OSError):
        import_setup(dev8, f)
    monkeypatch.setattr(fake8, "write_i2c_block_data", real)
    assert rounded(dev8.read_config()) == snapshot


def test_import_over_pool(dev8, fake8, tmp_path):
    f = tmp_path / "s.json"
    export_setup(dev8, f)
    data = json.loads(f.read_text())
    k = 0
    for ch in data["config"]["channels"]:
        for path in ("pre", "post"):
            for st in ch[path]:
                if k < 161:
                    st.update(type="PEQ", freq=1000.0, q=1.0, gain=1.0)
                    k += 1
    f.write_text(json.dumps(data))
    n = len(commands(fake8))
    with pytest.raises(Refused) as e:
        import_setup(dev8, f)
    assert "161" in e.value.reason and "160" in e.value.reason
    assert len(commands(fake8)) == n


def test_import_matrix_before_filters_at_full_pool(dev8, tmp_path):
    # routing cost 5 (8 entries) + 140 filters = 145 = the 48 kHz pool: only
    # fits if the routing goes in before the filters
    f = tmp_path / "s.json"
    export_setup(dev8, f)
    data = json.loads(f.read_text())
    m = data["config"]["matrix"]
    m[4][4] = 0.0
    m[4][0] = 1.0
    k = 0
    for ch in data["config"]["channels"]:
        for path in ("pre", "post"):
            for st in ch[path]:
                if k < 145 - P.mix_cost(m):
                    st.update(type="PEQ", freq=1000.0, q=1.0, gain=1.0)
                    k += 1
    f.write_text(json.dumps(data))
    import_setup(dev8, f)
    c = dev8.read_config()
    assert c.matrix[4][0] == 1.0 and dev8.active_count(c) == k


def test_rew_parse():
    fs = parse_rew(SAMPLE)
    assert [f.type for f in fs] == ["PEQ", "PEQ", "LSH", "PEQ"]
    assert fs[0].freq == 63.0 and fs[0].gain == -6.5 and fs[0].q == 4.0
    assert fs[2].freq == 80.0 and fs[2].gain == 4.0 and fs[2].q == 0.707
    assert fs[3].freq == 2500.0


def test_rew_unknown_type():
    with pytest.raises(ValueError) as e:
        parse_rew(SAMPLE + "Filter  6: ON  AP       Fc   1000 Hz  Q  0.7\n")
    assert "line 15" in str(e.value) and "AP" in str(e.value)


def test_rew_too_many(dev8, fake8, tmp_path):
    lines = "".join("Filter %2d: ON  PK       Fc   %d Hz  Gain  -1.0 dB  Q  1.000\n" % (i + 1, 100 + i)
                    for i in range(21))
    f = tmp_path / "r.txt"
    f.write_text(lines)
    n = len(commands(fake8))
    with pytest.raises(Refused) as e:
        import_rew(dev8, f, 3, "pre")
    assert "21 filters" in e.value.reason and "20 free stages" in e.value.reason
    assert len(commands(fake8)) == n


def test_rew_into_free_stages(dev8, tmp_path):
    dev8.set_filter(2, "post", 0, Filter("HPF", 40, 0.7, 0))
    f = tmp_path / "r.txt"
    f.write_text(SAMPLE)
    import_rew(dev8, f, 2, "post")
    post = dev8.read_config().channels[2].post
    assert [x.type for x in post[:5]] == ["HPF", "PEQ", "PEQ", "LSH", "PEQ"]


def test_rew_refusal_clears_written(dev8, fake8, tmp_path):
    # fill the pool so the 3rd REW filter is refused
    k = 0
    for ch in range(8):
        for path in ("pre", "post"):
            for st in range(20):
                if k < 158 and ch != 3:
                    dev8.set_filter(ch, path, st, Filter("PEQ", 1000, 1, 1))
                    k += 1
    f = tmp_path / "r.txt"
    f.write_text(SAMPLE)
    with pytest.raises(Refused):
        import_rew(dev8, f, 3, "pre")
    assert all(not x.active for x in dev8.read_config().channels[3].pre)

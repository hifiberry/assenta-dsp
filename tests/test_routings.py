import pytest

from hbdsp import protocol as P
from hbdsp import routings
from hbdsp.device import Device, Filter, Refused


def ins(m, o):
    return [i for i, g in enumerate(m[o]) if g]


def test_shapes_8ch():
    m = routings.build("stereo-2way", 8)
    assert [ins(m, o) for o in range(8)] == [[0], [1], [0], [1], [], [], [], []]
    m = routings.build("stereo-3way", 8)
    assert [ins(m, o) for o in range(8)] == [[0], [1], [0], [1], [0], [1], [], []]
    m = routings.build("stereo-4way", 8)
    assert [ins(m, o) for o in range(8)] == [[0], [1]] * 4
    m = routings.build("2.1", 8)
    assert [ins(m, o) for o in range(8)] == [[0], [1], [0, 1], [], [], [], [], []]
    m = routings.build("swap", 8)
    assert [ins(m, o) for o in range(8)] == [[1], [0], [2], [3], [4], [5], [6], [7]]
    assert routings.build("default", 8) == [[float(o == i) for i in range(8)] for o in range(8)]
    m = routings.build("mono", 2)
    assert [ins(m, o) for o in range(2)] == [[0, 1], [0, 1]]


def test_available_depends_on_channels():
    assert "stereo-4way" in routings.available(8) and "stereo-2way" not in routings.available(2)
    with pytest.raises(ValueError) as e:
        routings.build("2.1", 2)
    assert "3 channels" in str(e.value)
    with pytest.raises(ValueError):
        routings.build("nope", 8)


def test_set_matrix_applies_and_returns(dev8, fake8):
    dev8.set_matrix(routings.build("stereo-3way", 8))
    assert fake8.mix == routings.build("stereo-3way", 8)
    dev8.set_matrix(routings.build("default", 8))
    assert P.mix_cost(fake8.mix) == 0


def test_set_matrix_refused_before_writes_when_over_pool(dev8, fake8):
    k = 0
    for ch in range(8):
        for path in ("pre", "post"):
            for st in range(20):
                if k < 158:
                    dev8.set_filter(ch, path, st, Filter("PEQ", 1000, 1, 1))
                    k += 1
    n = len([w for w in fake8.writes if w[0] == P.REG_SET_CROSSMIX])
    with pytest.raises(Refused) as e:
        dev8.set_matrix(routings.build("stereo-2way", 8))
    assert "pool" in e.value.reason and "routing" in e.value.reason
    assert len([w for w in fake8.writes if w[0] == P.REG_SET_CROSSMIX]) == n


def test_set_matrix_legacy_cache(dev2):
    dev2.set_matrix(routings.build("mono", 2))
    assert dev2.read_config().matrix == routings.build("mono", 2)

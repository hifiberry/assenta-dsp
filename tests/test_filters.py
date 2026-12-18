import json
import pathlib

from hbdsp import filters
from hbdsp.protocol import FILTER_TYPES

VECTORS = json.loads((pathlib.Path(__file__).parent / "vectors" / "vectors.json").read_text())


def test_matches_c_vectors():
    worst = 0.0
    for v in VECTORS:
        py = filters.coefficients(v["type"], v["freq"], v["q"], v["gain"], v["fs"])
        for a, b in zip(py, v["coef"]):
            worst = max(worst, abs(a - b))
        # the response the user sees, wherever it is above -60 dB: within
        # 0.05 dB for filters at 1 kHz and up, within 0.35 dB everywhere. One
        # float32 ulp in a coefficient (libm and FMA differences, the DSP's
        # own cosf too) moves narrow low-frequency filters by up to 0.29 dB.
        stage = (v["type"], v["freq"], v["q"], v["gain"])
        mag_py, _ = filters.response([stage], v["fs"], filters.THIRD_OCTAVE)
        mag_c, _ = filters.response_coef([tuple(v["coef"])], v["fs"], filters.THIRD_OCTAVE)
        for a, b in zip(mag_py, mag_c):
            tol = 0.05 if v["freq"] >= 1000 else 0.35
            assert abs(a - b) < tol or (a < -60 and b < -60), (v, a, b)
    assert worst < 1e-6, worst


def test_peq_peak():
    mag, _ = filters.response([(FILTER_TYPES["PEQ"], 1000.0, 1.0, 6.0)], 48000, [1000.0])
    assert abs(mag[0] - 6.0) < 0.01


def test_cascade_adds_db():
    s = (FILTER_TYPES["PEQ"], 1000.0, 1.0, 6.0)
    grid = filters.log_grid(64)
    one, _ = filters.response([s], 48000, grid)
    two, _ = filters.response([s, s], 48000, grid)
    for a, b in zip(one, two):
        assert abs(2 * a - b) < 1e-6


def test_bypass_flat():
    mag, ph = filters.response([], 48000, filters.log_grid(16))
    assert all(m == 0.0 for m in mag) and all(p == 0.0 for p in ph)
    mag, _ = filters.response([(0, 0.0, 0.0, 0.0)], 48000, [1000.0])
    assert mag == [0.0]


def test_grids():
    g = filters.log_grid(256)
    assert len(g) == 256 and abs(g[0] - 20) < 1e-9 and abs(g[-1] - 20000) < 1e-6
    assert len(filters.THIRD_OCTAVE) == 31 and filters.THIRD_OCTAVE[0] == 20 and filters.THIRD_OCTAVE[-1] == 20000

"""A register-level model of a DSP board, for tests and offline use.

FakeBus implements the subset of smbus2.SMBus that hbdsp uses. Two models:

- "dac8xhd": DAC8x HD firmware 0.3.0 — 8 channels, refusal and overload
  bits, pool limits, 0/1 routing matrix with per-entry cost, full readback.
- "assenta": AssentaDSP — 2 channels, no feature flags, no refusal reports:
  filters and cross-mix are taken unchecked, volume, delay and ramp are
  clamped, RESET keeps ramp and soft-unmute; no pool register, volumes and
  matrix are write-only.
"""

import errno
import math
import struct

from . import protocol as P

_POOL_8X = (176, 160, 82, 75, 35, 32)


class _Filter:
    __slots__ = ("type", "freq", "q", "gain")

    def __init__(self, t=0, f=0.0, q=0.0, g=0.0):
        self.type, self.freq, self.q, self.gain = t, f, q, g


class FakeBus:
    def __init__(self, model="dac8xhd", rate=48000):
        if model not in ("dac8xhd", "assenta"):
            raise ValueError(model)
        self.model = model
        self.full = model == "dac8xhd"
        self.n = 8 if self.full else 2
        self.stages = 20
        self.rate = rate
        self.presets = {}
        self.writes = []            # (reg, data) of every write, for tests
        self._fail = 0
        self._refused = False
        self.bypass = True
        self.soft_unmute = False
        self.muted = False
        self.closed = False
        self.stuck_busy = False     # STATUS reports BUSY for ever (tests)
        self._cur = {P.REG_GET_FILTER: (0, 0, 0), P.REG_GET_DELAY: 0, P.REG_GET_CROSSMIX: 0, P.REG_GET_VOLUME: 0}
        self._reset()

    # -- model state -----------------------------------------------------

    def _reset(self):
        n = self.n
        self.pre = [[_Filter() for _ in range(self.stages)] for _ in range(n)]
        self.post = [[_Filter() for _ in range(self.stages)] for _ in range(n)]
        self.vol_in = [1.0] * n
        self.vol_out = [1.0] * n
        self.delay = [0] * n
        self.mix = [[1.0 if o == i else 0.0 for i in range(n)] for o in range(n)]
        if self.full or not hasattr(self, "ramp_ms"):     # AssentaDSP's RESET keeps the ramp
            self.ramp_ms = 10

    def active(self):
        return sum(f.type != 0 for ch in self.pre + self.post for f in ch)

    def cost(self):
        return self.active() + (P.mix_cost(self.mix) if self.full else 0)

    def pool(self, rate=None):
        rate = self.rate if rate is None else rate
        idx = P.RATES.index(rate) if rate in P.RATES else 1
        return _POOL_8X[idx] if self.full else 40

    def overloaded(self):
        return self.full and self.cost() > self.pool()

    def _snapshot(self):
        return ([[(f.type, f.freq, f.q, f.gain) for f in ch] for ch in self.pre + self.post],
                list(self.vol_in), list(self.vol_out), list(self.delay),
                [list(r) for r in self.mix], self.ramp_ms)

    def _restore(self, s):
        filt, self.vol_in, self.vol_out, self.delay, self.mix, self.ramp_ms = s
        chans = self.pre + self.post
        for ch, row in zip(chans, filt):
            for f, (t, fr, q, g) in zip(ch, row):
                f.type, f.freq, f.q, f.gain = t, fr, q, g

    # -- smbus2 subset ---------------------------------------------------

    def fail_next(self, n):
        """Make the next n transfers raise OSError(121) (remote I/O error)."""
        self._fail = n

    def _check(self):
        if self.closed:
            raise OSError(errno.EBADF, "bus closed")
        if self._fail:
            self._fail -= 1
            raise OSError(121, "Remote I/O error")

    def close(self):
        self.closed = True

    def write_byte(self, addr, value):
        self.write_i2c_block_data(addr, value, [])

    def write_i2c_block_data(self, addr, reg, data):
        self._check()
        data = list(data)
        self.writes.append((reg, data))
        if reg in (P.REG_GET_FILTER, P.REG_GET_DELAY, P.REG_GET_CROSSMIX, P.REG_GET_VOLUME):
            self._cursor(reg, data)
            return
        ok = self._exec(reg, data)
        if self.full:
            self._refused = not ok

    def read_i2c_block_data(self, addr, reg, length):
        self._check()
        out = self._read(reg)
        if out is None:                       # register the model does not have
            out = []
        out = list(out) + [0xFF] * max(0, length - len(out))
        return out[:length]

    # -- protocol --------------------------------------------------------

    def _cursor(self, reg, d):
        if reg == P.REG_GET_FILTER:
            ok = len(d) == 3 and d[0] <= 1 and d[1] < self.n and d[2] < self.stages
            if ok:
                self._cur[reg] = tuple(d)
        else:
            ok = len(d) == 1 and d[0] < self.n
            if ok:
                self._cur[reg] = d[0]
        if self.full:
            self._refused = not ok

    def _filter_ok(self, t, f, q, g):
        if t >= len(P.FILTER_TYPES):
            return False
        if t == 0 or not self.full:          # AssentaDSP takes any values
            return True
        return (math.isfinite(f) and 1.0 <= f <= 20000.0 and math.isfinite(q) and 0.0 < q <= 100.0
                and math.isfinite(g) and abs(g) <= 30.0)

    def _fits_after(self, change):
        """Apply change(); undo it and return False if it raises the cost past the pool."""
        before = self.cost()
        snap = self._snapshot()
        change()
        after = self.cost()
        if self.full and after > self.pool() and after > before:
            self._restore(snap)
            return False
        return True

    def _exec(self, reg, d):
        b = bytes(d)
        if reg == P.REG_SET_FILTER:
            if len(d) != 16 or d[0] > 1 or d[1] >= self.n or d[2] >= self.stages:
                return False
            t = d[3]
            f, q, g = struct.unpack("<fff", b[4:16])
            if not self._filter_ok(t, f, q, g):
                return False
            slot = (self.post if d[0] else self.pre)[d[1]][d[2]]

            def change():
                slot.type, slot.freq, slot.q, slot.gain = t, f, q, g
            return self._fits_after(change)
        if reg == P.REG_SET_VOLUME:
            if len(d) != 6 or d[0] > 1 or d[1] >= self.n:
                return False
            db = struct.unpack("<f", b[2:6])[0]
            if not self.full and math.isfinite(db):
                db = min(20.0, max(-80.0, db))
            if not math.isfinite(db) or not -80.0 <= db <= 20.0:
                return False
            (self.vol_out if d[0] else self.vol_in)[d[1]] = 10 ** (db / 20)
            return True
        if reg == P.REG_SET_CROSSMIX:
            if len(d) != 6 or d[0] >= self.n or d[1] >= self.n:
                return False
            g = struct.unpack("<f", b[2:6])[0]
            if self.full and g not in (0.0, 1.0):
                return False
            if not self.full and not math.isfinite(g):
                return False

            def change():
                self.mix[d[0]][d[1]] = g
            if g == (1.0 if d[0] == d[1] else 0.0):        # toward identity: always accepted
                change()
                return True
            return self._fits_after(change)
        if reg == P.REG_SAVE_PRESET:
            if len(d) != 1 or d[0] >= 8:
                return False
            self.presets[d[0]] = self._snapshot()
            return True
        if reg == P.REG_LOAD_PRESET:
            if len(d) != 1 or d[0] not in self.presets:
                return False
            snap = self._snapshot()
            self._restore(self.presets[d[0]])
            if self.full and self.cost() > self.pool():    # firmware: the preset must fit
                self._restore(snap)
                return False
            return True
        if reg == P.REG_RESET:
            self._reset()
            return True
        if reg == P.REG_SOFT_MUTE:
            if len(d) != 1:
                return False
            self.muted = bool(d[0] & 1)
            return True
        if reg == P.REG_SET_RAMP:
            if len(d) != 2:
                return False
            ms = d[0] | d[1] << 8
            if not self.full:
                ms = min(1000, max(1, ms))
            if not 1 <= ms <= 1000:
                return False
            self.ramp_ms = ms
            return True
        if reg == P.REG_SET_SOFT_UNMUTE:
            if len(d) != 1:
                return False
            self.soft_unmute = bool(d[0] & 1)
            return True
        if reg == P.REG_BYPASS:
            if len(d) != 1 or d[0] > 1:
                return False
            self.bypass = bool(d[0])
            return True
        if reg == P.REG_SET_DELAY:
            if len(d) != 5 or d[0] >= self.n:
                return False
            us = struct.unpack("<I", b[1:5])[0]
            if not self.full:
                us = min(10000, us)
            if us > 10000:
                return False
            self.delay[d[0]] = us
            return True
        return False

    def _read(self, reg):
        if reg == P.REG_STATUS:
            s = P.ST_READY | (P.ST_BUSY if self.stuck_busy else 0)
            if self.full:
                s |= (P.ST_REFUSED if self._refused else 0) | (P.ST_OVERLOAD if self.overloaded() else 0)
            return [s]
        if reg == P.REG_SAMPLE_RATE:
            return list(struct.pack("<I", self.rate))
        if reg == P.REG_PERF:
            if not self.rate:                     # no stream: the board reports nothing
                return list(struct.pack("<III", 0, 0, 0))
            load = min(1000, int(1000 * (2840 + 262 * self.cost()) / (150e6 * 16 / self.rate)))
            return list(struct.pack("<III", 2840, 2840 + 262 * self.cost(), load))
        if reg == P.REG_PRESET_STATUS:
            return [sum(1 << s for s in self.presets)]
        if reg == P.REG_MUTE_STATUS:
            muted = self.muted or self.overloaded()
            return [(1 if muted else 0) | (4 if self.soft_unmute else 0)]
        if reg == P.REG_DSP_CONFIG:
            if self.full:
                return [8, 2, self.stages, 8, _POOL_8X[5], 6, 8, 0x0F]
            return [2, 2, self.stages, 8, 40, 6, 0, 0]
        if reg == P.REG_LIMITS and self.full:
            return list(struct.pack("<12H", *_POOL_8X, *([P.mix_cost(self.mix)] * 6)))
        if reg == P.REG_BYPASS:
            return [1 if self.bypass else 0]
        if reg == P.REG_GET_FILTER:
            path, ch, st = self._cur[reg]
            f = (self.post if path else self.pre)[ch][st]
            return [f.type] + list(struct.pack("<fff", f.freq, f.q, f.gain))
        if reg == P.REG_GET_DELAY:
            return list(struct.pack("<I", self.delay[self._cur[reg]]))
        if not self.full:
            return None
        if reg == P.REG_GET_CROSSMIX:
            return list(struct.pack("<8f", *self.mix[self._cur[reg]]))
        if reg == P.REG_GET_VOLUME:
            c = self._cur[reg]
            return list(struct.pack("<ff", self.vol_in[c], self.vol_out[c]))
        if reg == P.REG_GET_MISC:
            return [self.ramp_ms & 0xFF, self.ramp_ms >> 8, 1 if self.soft_unmute else 0]
        return None

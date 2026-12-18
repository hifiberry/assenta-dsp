"""Talk to a DSP board over I2C: the only place hbdsp touches the bus.

The board's DSP_CONFIG decides the mode. Full mode (DAC8x HD >= 0.3.0,
feature flags 0x0F): the board reports refusals, pool limits and every
setting. Legacy mode (AssentaDSP, flags 0): the client checks value ranges
itself, waits the settling delays, and remembers what the board cannot
report in the state file.
"""

import errno
import json
import math
import struct
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from . import protocol as P
from .state import State

_RETRY_ERRNOS = (121, 110, 11)
_PATHS = {"pre": 0, "input": 0, "in": 0, "post": 1, "output": 1, "out": 1}
_ALIASES = {"l": 0, "left": 0, "r": 1, "right": 1}


class Refused(Exception):
    """The change was not made; .reason says why, in words."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Filter:
    type: str = "BYPASS"
    freq: float = 0.0
    q: float = 0.0
    gain: float = 0.0

    def __post_init__(self):
        t = self.type.upper() if isinstance(self.type, str) else P.FILTER_NAMES.get(self.type, "?")
        if t not in P.FILTER_TYPES:
            raise ValueError("unknown filter type %r (one of %s)" % (self.type, ", ".join(P.FILTER_TYPES)))
        self.type = t

    @property
    def active(self):
        return self.type != "BYPASS"

    def stage(self):
        """(type number, freq, q, gain) for hbdsp.filters."""
        return (P.FILTER_TYPES[self.type], self.freq, self.q, self.gain)


@dataclass
class ChannelConfig:
    pre: List[Filter]
    post: List[Filter]
    vol_in_db: float = 0.0
    vol_out_db: float = 0.0
    delay_us: int = 0


@dataclass
class Config:
    channels: List[ChannelConfig]
    matrix: List[List[float]]
    ramp_ms: int = 10
    soft_unmute: bool = False
    bypass: bool = False
    cached: bool = False          # volumes/ramp/matrix come from the state file
    note: str = ""                # why cached values may not match the board


def output_paths(cfg, out, stage=None):
    """The signal paths into output `out`: [(input, gain, stages)], where
    stages are that input's pre filters followed by the output's post
    filters (the routing sits between them). stage="pre:2" or "post:0"
    keeps that one stage of the output's own channel instead."""
    c = cfg.channels[out]
    if stage:
        path, _, st = stage.partition(":")
        f = (c.pre if path == "pre" else c.post)[int(st)]
        return [(out, 1.0, [f.stage()] if f.active else [])]
    paths = []
    for i, g in enumerate(cfg.matrix[out]):
        if g != 0.0:
            pre = [f.stage() for f in cfg.channels[i].pre if f.active]
            paths.append((i, g, pre + [f.stage() for f in c.post if f.active]))
    return paths


@dataclass
class Topology:
    channels: int
    stages: int
    preset_slots: int
    matrix: int                   # readable matrix size, 0 = none
    flags: int
    limits: Optional[Tuple[int, ...]]

    @property
    def max_192k(self):
        return self.limits[-1] if self.limits else None


@dataclass
class Status:
    ready: bool
    busy: bool
    refused: bool
    overload: bool
    rate: int
    muted: bool
    fading: bool
    avg_cycles: int
    max_cycles: int
    load_pct: float
    mix_cost: Optional[int] = None
    extra: dict = field(default_factory=dict)


def _db(lin):
    """dB of a float32 gain read back, rounded to 0.01 dB and kept in the
    range the board accepts: -80 dB is stored as 1e-4 and reads back as
    -80.0000002, which a write of the same value must not refuse."""
    lo, hi = P.VOLUME_DB_RANGE
    if lin <= 0:
        return lo
    return min(hi, max(lo, round(20.0 * math.log10(lin), 2)))


def _rate_name(fs):
    return ("%g kHz" % (fs / 1000.0)) if fs else "unknown rate"


class Device:
    def __init__(self, smbus, bus_num, addr, reopen=None):
        self.bus = smbus
        self.bus_num = bus_num
        self.addr = addr
        self._reopen = reopen
        cfg = self._read(P.REG_DSP_CONFIG, 8)
        flags = cfg[7] if len(cfg) > 7 and cfg[7] != 0xFF else 0
        limits = None
        if flags & P.FLAG_LIMITS:
            limits = tuple(P.u16s(self._read(P.REG_LIMITS, 12)))
        matrix = cfg[6] if flags & P.FLAG_READBACK else 0
        self.topology = Topology(cfg[0], cfg[2], cfg[3], matrix, flags, limits)
        self.state = State.for_board(bus_num, addr)

    # -- opening ---------------------------------------------------------

    @classmethod
    def open(cls, bus=None, addr=P.DEFAULT_ADDR, *, smbus=None):
        if smbus is not None:
            return cls(smbus, bus if bus is not None else 1, addr)
        from smbus2 import SMBus
        errors = []
        for n in ([bus] if bus is not None else list(P.DEFAULT_BUSES)):
            try:
                b = SMBus(n)
            except OSError as e:
                errors.append("bus %d: %s" % (n, e))
                continue
            try:
                return cls(b, n, addr, reopen=lambda n=n: SMBus(n))
            except OSError as e:
                b.close()
                errors.append("bus %d: %s" % (n, e))
        raise OSError("no DSP at 0x%02x (%s)" % (addr, "; ".join(errors) or "no bus"))

    def close(self):
        self.bus.close()

    @property
    def legacy(self):
        return not self.topology.flags & P.FLAG_REFUSAL

    @property
    def _fast(self):
        return bool(self.topology.flags & P.FLAG_FAST_CURSOR) if hasattr(self, "topology") else True

    # -- low level -------------------------------------------------------

    def _retry(self, fn):
        for attempt in range(5):
            try:
                return fn()
            except OSError as e:
                if e.errno not in _RETRY_ERRNOS or attempt == 4:
                    raise
                time.sleep(0.05)
                if self._reopen:
                    try:
                        self.bus.close()
                    except OSError:
                        pass
                    self.bus = self._reopen()

    def _read(self, reg, n):
        if not self._fast:
            time.sleep(P.LEGACY_READ_DELAY)
        return self._retry(lambda: self.bus.read_i2c_block_data(self.addr, reg, n))

    def _cursor(self, reg, data):
        self._retry(lambda: self.bus.write_i2c_block_data(self.addr, reg, list(data)))
        if not self._fast:
            time.sleep(P.LEGACY_WRITE_DELAY)

    def _command(self, reg, data, what, reason=None):
        """Write a command, wait until the board has taken it, raise Refused
        on refusal (reason() words it, default: the pool), OSError if the
        board stays busy."""
        self._retry(lambda: self.bus.write_i2c_block_data(self.addr, reg, list(data)))
        if not self._fast:
            time.sleep(P.LEGACY_WRITE_DELAY)
        deadline = time.monotonic() + 2.0
        while True:
            st = self._read(P.REG_STATUS, 1)[0]
            if not st & P.ST_BUSY:
                break
            if time.monotonic() > deadline:
                raise OSError(errno.EBUSY, "the board stayed busy for 2 s; the change may not have been made")
        if not self.legacy and st & P.ST_REFUSED:
            raise Refused(reason() if reason else self._pool_reason(what))

    def _pool_reason(self, what, need=0):
        """need: biquads the refused change adds (0: unknown, compare as is)."""
        s = self.status()
        pool = self.pool_now(s.rate)
        active = self.active_count(self.read_config())
        mix = s.mix_cost or 0
        if pool is not None and active + mix + need >= pool:
            return "pool full at %s: %d biquads (%d in use%s)%s" % (
                _rate_name(s.rate), pool, active, " + routing %d" % mix if mix else "",
                "" if not what else "; %s needs %s" % (what, "%d" % need if need else "more"))
        return "refused by the board" + ("" if not what else " (%s)" % what)

    # -- validation (both modes; legacy boards would drop bad values silently)

    def _ch(self, ch):
        if isinstance(ch, str):
            c = ch.strip().lower()
            ch = _ALIASES[c] if c in _ALIASES else int(c)
        if not 0 <= ch < self.topology.channels:
            raise Refused("value out of range: channel %s (board has %d)" % (ch, self.topology.channels))
        return ch

    def _path(self, path):
        if isinstance(path, int):
            return path
        p = _PATHS.get(str(path).lower())
        if p is None:
            raise Refused("value out of range: path %r (pre or post)" % path)
        return p

    def _check_filter(self, f):
        if not f.active:
            return
        lo, hi = P.FREQ_RANGE
        if not (math.isfinite(f.freq) and lo <= f.freq <= hi):
            raise Refused("value out of range: frequency %g Hz (%g-%g)" % (f.freq, lo, hi))
        if not (math.isfinite(f.q) and P.Q_RANGE[0] < f.q <= P.Q_RANGE[1]):
            raise Refused("value out of range: Q %g (above 0, up to %g)" % (f.q, P.Q_RANGE[1]))
        if not (math.isfinite(f.gain) and P.GAIN_RANGE[0] <= f.gain <= P.GAIN_RANGE[1]):
            raise Refused("value out of range: gain %g dB (±%g)" % (f.gain, P.GAIN_RANGE[1]))

    # -- status ----------------------------------------------------------

    def status(self):
        st = self._read(P.REG_STATUS, 1)[0]
        rate = struct.unpack("<I", bytes(self._read(P.REG_SAMPLE_RATE, 4)))[0]
        avg, mx, pct = struct.unpack("<III", bytes(self._read(P.REG_PERF, 12)))
        mute = self._read(P.REG_MUTE_STATUS, 1)[0]
        mix = None
        if self.topology.flags & P.FLAG_LIMITS:
            mix = P.u16s(self._read(P.REG_LIMITS, 24))[6]
        return Status(ready=bool(st & P.ST_READY), busy=bool(st & P.ST_BUSY),
                      refused=bool(st & P.ST_REFUSED) and not self.legacy,
                      overload=bool(st & P.ST_OVERLOAD) and not self.legacy,
                      rate=rate, muted=bool(mute & 1), fading=bool(mute & 2),
                      avg_cycles=avg, max_cycles=mx, load_pct=pct / 10.0, mix_cost=mix)

    def pool_now(self, rate=None):
        if not self.topology.limits:
            return None
        if rate is None:
            rate = struct.unpack("<I", bytes(self._read(P.REG_SAMPLE_RATE, 4)))[0]
        idx = P.RATES.index(rate) if rate in P.RATES else 1
        return self.topology.limits[idx]

    @staticmethod
    def active_count(config):
        return sum(f.active for ch in config.channels for f in ch.pre + ch.post)

    # -- reading the configuration -----------------------------------------

    def read_filter(self, ch, path, stage):
        self._cursor(P.REG_GET_FILTER, [self._path(path), self._ch(ch), stage])
        t, f, q, g = P.unpack_filter(self._read(P.REG_GET_FILTER, 13))
        if t not in P.FILTER_NAMES:
            t = 0
        return Filter(P.FILTER_NAMES[t], f, q, g) if t else Filter()

    def read_config(self, progress=None):
        t = self.topology
        n, total, done = t.channels, t.channels * (2 * t.stages + 1), 0
        chans = []
        for ch in range(n):
            pre, post = [], []
            for path, out in ((0, pre), (1, post)):
                for st in range(t.stages):
                    out.append(self.read_filter(ch, path, st))
                    done += 1
                    if progress:
                        progress(done, total)
            self._cursor(P.REG_GET_DELAY, [ch])
            delay = struct.unpack("<I", bytes(self._read(P.REG_GET_DELAY, 4)))[0]
            done += 1
            if progress:
                progress(done, total)
            chans.append(ChannelConfig(pre, post, 0.0, 0.0, delay))
        bypass = bool(self._read(P.REG_BYPASS, 1)[0] & 1)
        if t.flags & P.FLAG_READBACK:
            matrix = []
            for o in range(n):
                self._cursor(P.REG_GET_CROSSMIX, [o])
                matrix.append(P.f32s(self._read(P.REG_GET_CROSSMIX, 4 * 8))[:n])
            for ch in range(n):
                self._cursor(P.REG_GET_VOLUME, [ch])
                vi, vo = P.f32s(self._read(P.REG_GET_VOLUME, 8))
                chans[ch].vol_in_db, chans[ch].vol_out_db = _db(vi), _db(vo)
            misc = self._read(P.REG_GET_MISC, 3)
            ramp, soft = misc[0] | misc[1] << 8, bool(misc[2])
            cached = False
        else:
            c = self.state.cache
            matrix = c.get("matrix") or [[1.0 if o == i else 0.0 for i in range(n)] for o in range(n)]
            for ch in range(n):
                chans[ch].vol_in_db = c.get("vol_in_db", [0.0] * n)[ch]
                chans[ch].vol_out_db = c.get("vol_out_db", [0.0] * n)[ch]
            ramp, soft, cached = c.get("ramp_ms", 10), c.get("soft_unmute", False), True
        return Config(chans, matrix, ramp, soft, bypass, cached, self.state.cache.get("note", "") if cached else "")

    # -- legacy cache ------------------------------------------------------

    def _cache_set(self, key, value, index=None):
        if not self.legacy and self.topology.flags & P.FLAG_READBACK:
            return
        n = self.topology.channels
        c = self.state.cache
        if index is None:
            c[key] = value
        else:
            if key == "matrix":
                m = c.setdefault("matrix", [[1.0 if o == i else 0.0 for i in range(n)] for o in range(n)])
                m[index[0]][index[1]] = value
            else:
                c.setdefault(key, [0.0] * n)[index] = value
        self.state.save()

    # -- changes -----------------------------------------------------------

    def set_filter(self, ch, path, stage, f):
        ch, p = self._ch(ch), self._path(path)
        if not 0 <= stage < self.topology.stages:
            raise Refused("value out of range: stage %d (0-%d)" % (stage, self.topology.stages - 1))
        self._check_filter(f)
        what = "%s on ch %d" % (f.type, ch) if f.active else ""
        self._command(P.REG_SET_FILTER, P.pack_filter(p, ch, stage, P.FILTER_TYPES[f.type],
                                                      f.freq, f.q, f.gain), what)

    def clear_filter(self, ch, path, stage):
        self.set_filter(ch, path, stage, Filter())

    def set_volume(self, ch, which, db):
        ch = self._ch(ch)
        w = {"in": 0, "out": 1}.get(which)
        if w is None:
            raise Refused("value out of range: volume %r (in or out)" % which)
        lo, hi = P.VOLUME_DB_RANGE
        if not (math.isfinite(db) and lo <= db <= hi):
            raise Refused("value out of range: volume %g dB (%g to %g)" % (db, lo, hi))
        self._command(P.REG_SET_VOLUME, P.pack_volume(w, ch, db), "")
        self._cache_set("vol_in_db" if w == 0 else "vol_out_db", float(db), ch)

    def set_delay(self, ch, us):
        ch = self._ch(ch)
        if not 0 <= us <= P.DELAY_US_MAX:
            raise Refused("value out of range: delay %d µs (0-%d)" % (us, P.DELAY_US_MAX))
        self._command(P.REG_SET_DELAY, P.pack_delay(ch, int(us)), "")

    def set_mix(self, out, inp, gain):
        out, inp = self._ch(out), self._ch(inp)
        gain = float(gain)
        if self.topology.matrix:
            if gain not in (0.0, 1.0):
                raise Refused("value out of range: routing is on (1) or off (0), not %g" % gain)
        elif not (math.isfinite(gain) and 0.0 <= gain <= 1.0):
            raise Refused("value out of range: cross-mix gain %g (0-1)" % gain)
        def reason():
            m = [list(r) for r in self.read_config().matrix]
            before = P.mix_cost(m)
            m[out][inp] = gain
            return self._pool_reason("routing %d -> %d" % (inp, out), max(0, P.mix_cost(m) - before))
        self._command(P.REG_SET_CROSSMIX, P.pack_mix(out, inp, gain), "routing %d -> %d" % (inp, out), reason)
        self._cache_set("matrix", gain, (out, inp))

    def set_matrix(self, target, current=None):
        """Write a whole routing matrix: the entries that differ, toward-identity
        writes first (the firmware always accepts those). Checked against the
        pool before the first write; what was written is undone on failure."""
        n = self.topology.channels
        if len(target) != n or any(len(r) != n for r in target):
            raise Refused("routing must be %d x %d" % (n, n))
        cfg = self.read_config()
        cur = [list(r) for r in (current if current is not None else cfg.matrix)]
        s = self.status() if self.topology.limits else None
        pool = self.pool_now(s.rate) if s else None
        if pool is not None:
            active, new = self.active_count(cfg), P.mix_cost(target)
            if active + new > pool and new > P.mix_cost(cur):
                raise Refused("pool full at %s: %d biquads (%d in use); routing needs %d"
                              % (_rate_name(s.rate), pool, active, new))
        diff = [(o, i) for o in range(n) for i in range(n) if cur[o][i] != target[o][i]]
        diff.sort(key=lambda oi: target[oi[0]][oi[1]] != (1.0 if oi[0] == oi[1] else 0.0))
        done = []
        try:
            for o, i in diff:
                self.set_mix(o, i, target[o][i])
                done.append((o, i, cur[o][i]))
        except (Refused, OSError):
            for o, i, old in reversed(done):
                try:
                    self.set_mix(o, i, old)
                except (Refused, OSError):
                    pass
            raise

    def mute(self, on=True):
        self._command(P.REG_SOFT_MUTE, [1 if on else 0], "")

    def set_ramp(self, ms):
        lo, hi = P.RAMP_MS_RANGE
        if not lo <= ms <= hi:
            raise Refused("value out of range: ramp %d ms (%d-%d)" % (ms, lo, hi))
        self._command(P.REG_SET_RAMP, list(struct.pack("<H", int(ms))), "")
        self._cache_set("ramp_ms", int(ms))

    def set_soft_unmute(self, on):
        self._command(P.REG_SET_SOFT_UNMUTE, [1 if on else 0], "")
        self._cache_set("soft_unmute", bool(on))

    def bypass(self, on):
        self._command(P.REG_BYPASS, [1 if on else 0], "")

    # values a preset holds on boards without readback (AssentaDSP)
    _PRESET_KEYS = ("vol_in_db", "vol_out_db", "matrix")

    @property
    def _caching(self):
        return self.legacy or not self.topology.flags & P.FLAG_READBACK

    def reset(self):
        self._command(P.REG_RESET, [0], "")
        if self._caching:                 # RESET keeps ramp and soft-unmute on AssentaDSP
            for k in self._PRESET_KEYS + ("note",):
                self.state.cache.pop(k, None)
            self.state.save()

    def save_preset(self, n):
        if not 0 <= n < self.topology.preset_slots:
            raise Refused("value out of range: preset slot %d (0-%d)" % (n, self.topology.preset_slots - 1))
        self._command(P.REG_SAVE_PRESET, [n], "")
        if self._caching:
            c = self.state.cache
            c.setdefault("presets", {})[str(n)] = json.loads(json.dumps(
                {k: c[k] for k in self._PRESET_KEYS if k in c}))
            self.state.save()

    def load_preset(self, n):
        if not 0 <= n < self.topology.preset_slots:
            raise Refused("value out of range: preset slot %d (0-%d)" % (n, self.topology.preset_slots - 1))
        if n not in self.presets():
            raise Refused("preset slot %d is empty" % n)

        def reason():
            s = self.status()
            pool = self.pool_now(s.rate)
            return "preset %d does not fit the pool at %s (%s biquads)" % (n, _rate_name(s.rate), pool)
        self._command(P.REG_LOAD_PRESET, [n], "preset %d" % n, reason)
        if self._caching:
            c = self.state.cache
            saved = c.get("presets", {}).get(str(n))
            for k in self._PRESET_KEYS:
                c.pop(k, None)
            if saved is None:
                c["note"] = ("preset %d was saved elsewhere: volumes and routing unknown "
                             "(shown as defaults) until set again" % n)
            else:
                c.update(json.loads(json.dumps(saved)))
                c.pop("note", None)
            self.state.save()

    def presets(self):
        mask = self._read(P.REG_PRESET_STATUS, 1)[0]
        return {s for s in range(8) if mask & (1 << s)}

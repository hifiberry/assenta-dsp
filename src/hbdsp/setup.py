"""Setup files (a whole board configuration as JSON) and REW filter import."""

import json
import pathlib
import re
from dataclasses import asdict

from . import protocol as P
from .device import ChannelConfig, Config, Filter, Refused

FORMAT = "hbdsp-setup"
VERSION = 1


# -- setup files ---------------------------------------------------------

def export_setup(dev, path):
    cfg = dev.read_config()
    t = dev.topology
    data = {"format": FORMAT, "version": VERSION, "channels": t.channels, "stages": t.stages,
            "names": {str(k): v for k, v in sorted(dev.state.names.items())},
            "config": asdict(cfg)}
    data["config"].pop("cached", None)
    pathlib.Path(path).write_text(json.dumps(data, indent=1) + "\n")


def _config_from_dict(d, n, stages):
    """Config from a setup file's "config", checked against the board's
    shape (ValueError says what is wrong)."""
    if len(d["channels"]) != n:
        raise ValueError("%d channel entries, expected %d" % (len(d["channels"]), n))
    m = d["matrix"]
    if len(m) != n or any(len(r) != n for r in m):
        raise ValueError("routing matrix is not %d x %d" % (n, n))
    for k, c in enumerate(d["channels"]):
        for path in ("pre", "post"):
            if len(c[path]) != stages:
                raise ValueError("ch %d %s has %d stages, expected %d" % (k, path, len(c[path]), stages))
    chans = [ChannelConfig([Filter(**f) for f in c["pre"]], [Filter(**f) for f in c["post"]],
                           c.get("vol_in_db", 0.0), c.get("vol_out_db", 0.0), int(c.get("delay_us", 0)))
             for c in d["channels"]]
    return Config(chans, [list(map(float, r)) for r in d["matrix"]], int(d.get("ramp_ms", 10)),
                  bool(d.get("soft_unmute", False)), bool(d.get("bypass", False)))


def _apply(dev, cfg):
    """Reset the board and write cfg. The routing goes first: the filters
    then fill the pool against its final cost (firmware rule)."""
    dev.reset()
    n = dev.topology.channels
    for o in range(n):
        for i in range(n):
            want = cfg.matrix[o][i]
            if want != (1.0 if o == i else 0.0):
                dev.set_mix(o, i, want)
    for ch, c in enumerate(cfg.channels):
        for path, stages in (("pre", c.pre), ("post", c.post)):
            for st, f in enumerate(stages):
                if f.active:
                    dev.set_filter(ch, path, st, f)
    for ch, c in enumerate(cfg.channels):
        if c.vol_in_db != 0.0:
            dev.set_volume(ch, "in", c.vol_in_db)
        if c.vol_out_db != 0.0:
            dev.set_volume(ch, "out", c.vol_out_db)
        if c.delay_us:
            dev.set_delay(ch, c.delay_us)
    # written always: RESET does not reset them on every board
    dev.set_ramp(cfg.ramp_ms)
    dev.set_soft_unmute(cfg.soft_unmute)
    dev.bypass(cfg.bypass)


def import_setup(dev, path):
    try:
        data = json.loads(pathlib.Path(path).read_text())
    except ValueError as e:
        raise Refused("not a setup file: %s" % e)
    if data.get("format") != FORMAT:
        raise Refused("not a setup file (format %r)" % data.get("format"))
    if data.get("version") != VERSION:
        raise Refused("setup file version %r; this hbdsp reads version %d" % (data.get("version"), VERSION))
    t = dev.topology
    if data.get("channels") != t.channels or data.get("stages") != t.stages:
        raise Refused("setup file is for %s channels x %s stages; this board has %d x %d"
                      % (data.get("channels"), data.get("stages"), t.channels, t.stages))
    try:
        cfg = _config_from_dict(data["config"], t.channels, t.stages)
        for k, c in enumerate(cfg.channels):
            for path, chain in (("pre", c.pre), ("post", c.post)):
                for st, f in enumerate(chain):
                    try:
                        dev._check_filter(f)
                    except Refused as e:
                        raise ValueError("ch %d %s stage %d: %s" % (k, path, st, e.reason))
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise Refused("setup file is damaged: %s" % e)
    pool = dev.pool_now()
    if pool is not None:
        active = dev.active_count(cfg)
        mix = P.mix_cost(cfg.matrix)
        if active + mix > pool:
            st = dev.status()
            raise Refused("setup needs %d biquads (%d filters%s); the pool at %g kHz is %d"
                          % (active + mix, active, " + routing %d" % mix if mix else "", st.rate / 1000, pool))

    snapshot = dev.read_config()
    try:
        _apply(dev, cfg)
    except (Refused, OSError):
        for attempt in range(2):
            try:
                _apply(dev, snapshot)
                break
            except (Refused, OSError):
                if attempt == 1:
                    raise
        raise
    dev.state.names = {int(k): v for k, v in data.get("names", {}).items()}
    dev.state.save()


# -- REW -----------------------------------------------------------------

_REW_TYPES = {"PK": "PEQ", "PEQ": "PEQ", "LS": "LSH", "LSC": "LSH", "HS": "HSH", "HSC": "HSH",
              "LP": "LPF", "LPQ": "LPF", "HP": "HPF", "HPQ": "HPF", "NO": "NCH"}
_LINE = re.compile(r"^\s*Filter\s+\d+\s*:\s*(ON|OFF)\b\s*(\S+)?(.*)$", re.I)
_NUM = r"([-+]?\d+(?:\.\d+)?)"


def parse_rew(text):
    """Filters from a REW "Filter Settings" text export."""
    return [f for _, f in _parse_rew_lines(text)]


def _parse_rew_lines(text):
    out = []
    for lineno, line in enumerate(text.splitlines(), 1):
        m = _LINE.match(line)
        if not m or m.group(1).upper() == "OFF":
            continue
        code = (m.group(2) or "").upper()
        rest = m.group(3)
        if code == "NONE":                   # an unused slot
            continue
        if code not in _REW_TYPES:
            raise ValueError("line %d: type %s not supported" % (lineno, code or "?"))
        fc = re.search(r"Fc\s+" + _NUM, rest)
        gain = re.search(r"Gain\s+" + _NUM, rest)
        q = re.search(r"\bQ\s+" + _NUM, rest)
        if not fc:
            raise ValueError("line %d: no Fc" % lineno)
        ftype = _REW_TYPES[code]
        qv = float(q.group(1)) if q else 0.707
        out.append((lineno, Filter(ftype, float(fc.group(1)), qv, float(gain.group(1)) if gain else 0.0)))
    return out


def import_rew(dev, path, ch, path_name):
    lines = _parse_rew_lines(pathlib.Path(path).read_text())
    for lineno, f in lines:
        try:
            dev._check_filter(f)
        except Refused as e:
            raise Refused("REW file line %d: %s" % (lineno, e.reason))
    filters = [f for _, f in lines]
    ch = dev._ch(ch)
    cfg = dev.read_config()
    stages = cfg.channels[ch].pre if dev._path(path_name) == 0 else cfg.channels[ch].post
    free = [i for i, f in enumerate(stages) if not f.active]
    if len(filters) > len(free):
        raise Refused("REW file has %d filters, ch %d %s has %d free stages"
                      % (len(filters), ch, "pre" if dev._path(path_name) == 0 else "post", len(free)))
    pool = dev.pool_now()
    if pool is not None:
        used = dev.active_count(cfg) + P.mix_cost(cfg.matrix)
        if used + len(filters) > pool:
            raise Refused("REW file has %d filters; the pool has %d of %d biquads free at %g kHz"
                          % (len(filters), max(0, pool - used), pool, (dev.status().rate or 48000) / 1000))
    written = []
    try:
        for st, f in zip(free, filters):
            dev.set_filter(ch, path_name, st, f)
            written.append(st)
    except (Refused, OSError):
        for st in written:
            dev.clear_filter(ch, path_name, st)
        raise
    return free[:len(filters)]

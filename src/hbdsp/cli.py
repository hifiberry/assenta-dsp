"""hbdsp: command-line client for HiFiBerry DSP boards.

Exit codes: 0 success, 2 a refused change (reason on stderr), 1 I/O errors.
"""

import argparse
import json
import math
import sys
from dataclasses import asdict

from . import filters, svg
from . import protocol as P
from .device import Device, Filter, Refused, output_paths
from . import routings
from .setup import export_setup, import_rew, import_setup


def _ch_arg(s):
    return s  # resolved by Device (aliases L/R, range check)


def _build_parser():
    p = argparse.ArgumentParser(prog="hbdsp", description="Control a HiFiBerry DSP board over I2C.")
    p.add_argument("--bus", type=int, help="I2C bus (default: try 1, then 15)")
    p.add_argument("--json", action="store_true", help="machine-readable output for read commands")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="rate, load, pool use, mute, bypass, overload")
    sub.add_parser("info", help="board, channels, stages, pool per rate")
    s = sub.add_parser("show", help="filter chain, volumes and delay of one or all channels")
    s.add_argument("ch", nargs="?")
    sub.add_parser("matrix", help="the routing matrix as a grid")

    s = sub.add_parser("set", help="set a filter stage")
    s.add_argument("ch")
    s.add_argument("path", choices=["pre", "post"])
    s.add_argument("stage", type=int)
    s.add_argument("type", help=", ".join(t.lower() for t in P.FILTER_TYPES if t != "BYPASS"))
    s.add_argument("freq", type=float)
    s.add_argument("--q", type=float, default=0.707)
    s.add_argument("--gain", type=float, default=0.0)
    s = sub.add_parser("clear", help="clear a filter stage")
    s.add_argument("ch")
    s.add_argument("path", choices=["pre", "post"])
    s.add_argument("stage", type=int)
    s = sub.add_parser("volume", help="input or output volume in dB")
    s.add_argument("ch")
    s.add_argument("which", choices=["in", "out"])
    s.add_argument("db", type=float)
    s = sub.add_parser("delay", help="channel delay in microseconds")
    s.add_argument("ch")
    s.add_argument("us", type=int)
    s = sub.add_parser("mix", help="route an input to an output: on|off (a gain 0-1 on boards without routing readback)")
    s.add_argument("out")
    s.add_argument("inp", metavar="in")
    s.add_argument("value")
    s = sub.add_parser("routing", help="list predefined routings, or apply one")
    s.add_argument("preset", nargs="?")
    s = sub.add_parser("name", help="name a channel (stored on this computer)")
    s.add_argument("ch")
    s.add_argument("text")

    sub.add_parser("mute")
    sub.add_parser("unmute")
    s = sub.add_parser("ramp", help="mute ramp time in ms")
    s.add_argument("ms", type=int)
    s = sub.add_parser("bypass")
    s.add_argument("state", choices=["on", "off"])
    sub.add_parser("reset", help="clear all filters, volumes, delays and routing")

    s = sub.add_parser("preset")
    s.add_argument("action", choices=["list", "save", "load"])
    s.add_argument("n", type=int, nargs="?")

    s = sub.add_parser("response", help="frequency response of a channel (pre + post)")
    s.add_argument("ch")
    s.add_argument("--stage", help="one stage only, e.g. pre:2 or post:0")
    s.add_argument("--phase", action="store_true")
    s.add_argument("--svg", metavar="FILE")

    s = sub.add_parser("export", help="write the whole configuration to a file")
    s.add_argument("file")
    s = sub.add_parser("import", help="load a configuration file (replaces everything)")
    s.add_argument("file")
    s = sub.add_parser("import-rew", help="add REW filters to a channel's free stages")
    s.add_argument("file")
    s.add_argument("ch")
    s.add_argument("path", choices=["pre", "post"])
    return p


def _fmt_filter(f):
    if not f.active:
        return "-"
    s = "%-4s %8.1f Hz  Q %5.3f" % (f.type, f.freq, f.q)
    if f.type in P.GAIN_TYPES:
        s += "  %+5.1f dB" % f.gain
    return s


def _fmt_db(db):
    return "-inf" if db == -math.inf else "%+.1f dB" % db


def _label(dev, ch):
    n = dev.state.names.get(ch)
    return "ch %d" % ch + (" (%s)" % n if n else "")


def _show(dev, cfg, ch, out):
    c = cfg.channels[ch]
    out.write("%s: in %s, out %s, delay %d µs%s\n" % (
        _label(dev, ch), _fmt_db(c.vol_in_db), _fmt_db(c.vol_out_db), c.delay_us,
        " (volumes from this computer's record)" if cfg.cached else ""))
    if cfg.note:
        out.write("  note: %s\n" % cfg.note)
    for path, stages in (("pre", c.pre), ("post", c.post)):
        used = [(i, f) for i, f in enumerate(stages) if f.active]
        if not used:
            out.write("  %-4s (none)\n" % path)
        for i, f in used:
            out.write("  %-4s %2d  %s\n" % (path, i, _fmt_filter(f)))


def _cmd(dev, a, out):
    js = a.json
    if a.cmd == "status":
        s = dev.status()
        pool = dev.pool_now(s.rate)
        cfg = dev.read_config()
        used = dev.active_count(cfg) + (s.mix_cost or 0)
        if js:
            d = asdict(s)
            d.update(pool=pool, pool_used=used, bypass=cfg.bypass)
            json.dump(d, out)
            out.write("\n")
        else:
            out.write("%s, load %.1f %% (max %d cycles)\n" % (
                "rate %g kHz" % (s.rate / 1000) if s.rate else "no stream (pool shown for 48 kHz)",
                s.load_pct, s.max_cycles))
            out.write("pool %s, routing %s\n" % ("%d / %d biquads" % (used, pool) if pool else "%d filters" % used,
                                                 s.mix_cost if s.mix_cost is not None else "n/a"))
            flags = [n for n, v in (("muted", s.muted), ("fading", s.fading),
                                    ("bypass (filters and routing have no effect)", cfg.bypass),
                                    ("OVERLOAD (muted until filters are removed)", s.overload)) if v]
            out.write("state: %s\n" % (", ".join(flags) or "playing"))
    elif a.cmd == "info":
        t = dev.topology
        d = {"bus": dev.bus_num, "addr": "0x%02x" % dev.addr, "channels": t.channels, "stages": t.stages,
             "preset_slots": t.preset_slots, "flags": t.flags, "legacy": dev.legacy,
             "pool": dict(zip(map(str, P.RATES), t.limits)) if t.limits else None}
        if js:
            json.dump(d, out)
            out.write("\n")
        else:
            out.write("bus %d at %s: %d channels, %d stages pre + post, %d preset slots%s\n" % (
                dev.bus_num, d["addr"], t.channels, t.stages, t.preset_slots,
                " (legacy protocol: no refusal reports, volumes and routing write-only)" if dev.legacy else ""))
            if t.limits:
                out.write("pool: " + ", ".join("%g kHz %d" % (r / 1000, n) for r, n in zip(P.RATES, t.limits)) + "\n")
    elif a.cmd == "show":
        cfg = dev.read_config()
        chans = [dev._ch(a.ch)] if a.ch is not None else range(dev.topology.channels)
        if js:
            json.dump({str(ch): asdict(cfg.channels[ch]) for ch in chans}, out)
            out.write("\n")
        else:
            for ch in chans:
                _show(dev, cfg, ch, out)
    elif a.cmd == "matrix":
        cfg = dev.read_config()
        n = dev.topology.channels
        if js:
            json.dump(cfg.matrix, out)
            out.write("\n")
        else:
            out.write("out\\in " + " ".join("%4d" % i for i in range(n)) + "\n")
            for o in range(n):
                cells = []
                for i in range(n):
                    g = cfg.matrix[o][i]
                    cells.append("   ." if g == 0 else ("   X" if g == 1 else "%4.2f" % g))
                out.write("%6d " % o + " ".join(cells) + "  %s\n" % dev.state.names.get(o, ""))
            if dev.topology.flags & P.FLAG_LIMITS:
                out.write("routing cost: %d biquads\n" % P.mix_cost(cfg.matrix))
    elif a.cmd == "set":
        dev.set_filter(a.ch, a.path, a.stage, Filter(a.type, a.freq, a.q, a.gain))
    elif a.cmd == "clear":
        dev.clear_filter(a.ch, a.path, a.stage)
    elif a.cmd == "volume":
        dev.set_volume(a.ch, a.which, a.db)
    elif a.cmd == "delay":
        dev.set_delay(a.ch, a.us)
    elif a.cmd == "mix":
        v = {"on": 1.0, "off": 0.0}.get(a.value.lower())
        if v is None:
            if dev.topology.matrix:
                raise Refused("value out of range: routing is on or off, not %r" % a.value)
            try:
                v = float(a.value)
            except ValueError:
                raise Refused("value out of range: %r (on, off or a gain 0-1)" % a.value)
        dev.set_mix(a.out, a.inp, v)
    elif a.cmd == "routing":
        n = dev.topology.channels
        if a.preset is None:
            costs = dev.topology.flags & P.FLAG_LIMITS
            rows = [{"name": r, "description": routings.describe(r),
                     "biquads": P.mix_cost(routings.build(r, n)) if costs else None}
                    for r in routings.available(n)]
            if js:
                json.dump(rows, out)
                out.write("\n")
            else:
                for r in rows:
                    cost = "  %2d biquads" % r["biquads"] if r["biquads"] is not None else ""
                    out.write("%-12s%s  %s\n" % (r["name"], cost, r["description"]))
        else:
            try:
                target = routings.build(a.preset, n)
            except ValueError as e:
                raise Refused(str(e))
            dev.set_matrix(target)
    elif a.cmd == "name":
        dev.state.names[dev._ch(a.ch)] = a.text
        dev.state.save()
    elif a.cmd == "mute":
        dev.mute(True)
    elif a.cmd == "unmute":
        dev.mute(False)
    elif a.cmd == "ramp":
        dev.set_ramp(a.ms)
    elif a.cmd == "bypass":
        dev.bypass(a.state == "on")
    elif a.cmd == "reset":
        dev.reset()
    elif a.cmd == "preset":
        if a.action == "list":
            slots = sorted(dev.presets())
            if js:
                json.dump(slots, out)
                out.write("\n")
            else:
                out.write("saved presets: %s\n" % (" ".join(map(str, slots)) or "none"))
        elif a.n is None:
            raise Refused("preset %s needs a slot number" % a.action)
        elif a.action == "save":
            dev.save_preset(a.n)
        else:
            dev.load_preset(a.n)
    elif a.cmd == "response":
        ch = dev._ch(a.ch)
        cfg = dev.read_config()
        fs = dev.status().rate or 48000
        paths = output_paths(cfg, ch, a.stage)
        if not paths:
            out.write("%s: no input is routed to this output\n" % _label(dev, ch))
            return
        single = len(paths) == 1 and paths[0][0] == ch
        names = [_label(dev, ch) if single else "in %d" % i for i, _, _ in paths]
        grid = filters.log_grid(256) if a.svg else filters.THIRD_OCTAVE
        curves = []
        for (i, g, stages) in paths:
            mag, ph = filters.response(stages, fs, grid)
            gdb = 20 * math.log10(abs(g)) if g not in (0.0, 1.0) else 0.0
            curves.append(([m + gdb for m in mag], ph))
        if a.svg:
            svg.write_response(a.svg, grid, [("%s -> out %d" % (n, ch) if not single else n, m, p)
                                             for n, (m, p) in zip(names, curves)], a.phase)
        elif js:
            json.dump({"fs": fs, "freq": grid, "paths": [{"input": i, "db": m, "phase": p}
                                                         for (i, _, _), (m, p) in zip(paths, curves)]}, out)
            out.write("\n")
        else:
            out.write("%s at %g kHz%s\n" % (_label(dev, ch), fs / 1000,
                                            "" if single else " (one column per routed input: its pre filters, "
                                                              "then this output's post filters)"))
            head = "%8s" % "Hz"
            for n in names:
                head += " %9s" % (n if not single else "dB") + (" %8s" % "deg" if a.phase else "")
            out.write(head + "\n")
            for k, f in enumerate(grid):
                row = "%8g" % f
                for m, p in curves:
                    row += " %9.2f" % m[k] + (" %8.1f" % p[k] if a.phase else "")
                out.write(row + "\n")
            if cfg.bypass:
                out.write("note: bypass is on; the DSP path (filters and routing) is not in use\n")
    elif a.cmd == "export":
        export_setup(dev, a.file)
    elif a.cmd == "import":
        import_setup(dev, a.file)
    elif a.cmd == "import-rew":
        stages = import_rew(dev, a.file, a.ch, a.path)
        out.write("added %d filters in stages %s\n" % (len(stages), " ".join(map(str, stages))))


def main(argv=None, *, smbus=None):
    a = _build_parser().parse_args(argv)
    out = sys.stdout
    try:
        dev = Device.open(bus=a.bus, smbus=smbus)
        _cmd(dev, a, out)
    except Refused as e:
        print("hbdsp: refused: %s" % e.reason, file=sys.stderr)
        return 2
    except ValueError as e:
        print("hbdsp: %s" % e, file=sys.stderr)
        return 2
    except OSError as e:
        print("hbdsp: I/O error: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

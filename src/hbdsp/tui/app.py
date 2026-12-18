"""hbdsp-tui: edit a DSP board's filters and routing and see the response."""

import math

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import DataTable, Footer, Label, ListItem, ListView, Static
from textual_plotext import PlotextPlot

from .. import filters
from .. import protocol as P
from ..device import Filter, Refused, output_paths
from .dialogs import ConfirmDialog, FilterDialog, LevelsDialog, MatrixDialog, TextDialog

_COLORS = ["blue", "orange", "green", "red", "magenta", "cyan", "yellow", "white"]   # plotext names
_RICH = {"orange": "dark_orange", "blue": "medium_purple1"}                                                     # same colour in Rich


def _fmt(f):
    if not f.active:
        return ("-", "", "", "")
    return (f.type, "%g" % round(f.freq, 1), "%.3g" % f.q,
            "%+.1f" % f.gain if f.type in P.GAIN_TYPES else "")


def _db(x):
    return "-inf" if x == -math.inf else "%+.1f dB" % x


class HbdspApp(App):
    TITLE = "hbdsp"
    CSS = """
    #status { dock: top; height: 1; background: $boost; padding: 0 1; }
    #channels { width: 26; border: round $primary-darken-2; }
    #chains { height: 24; }
    #chains DataTable { width: 1fr; border: round $primary-darken-2; }
    #chains DataTable:focus { border: round $accent; }
    #levels { height: 1; padding: 0 1; }
    #plot { height: 1fr; min-height: 12; }
    """
    BINDINGS = [
        Binding("a", "add", "Add"), Binding("e", "edit", "Edit"), Binding("d", "delete", "Delete"),
        Binding("n", "rename", "Name"), Binding("v", "levels", "Vol/Delay"), Binding("x", "matrix", "Matrix"),
        Binding("m", "mute", "Mute"), Binding("b", "bypass", "Bypass"),
        Binding("s", "save", "Save"), Binding("l", "load", "Load"), Binding("r", "reset", "Reset"),
        Binding("u", "undo", "Undo"), Binding("p", "phase", "Phase"), Binding("o", "overlay", "Overlay"),
        Binding("R", "reload", "Re-read"), Binding("q", "quit", "Quit"),
    ]

    def __init__(self, device):
        super().__init__()
        self.dev = device
        self.n = device.topology.channels
        self.ch = 0
        self.cfg = None
        self.rate = 48000
        self.muted = False
        self.phase = False
        self.overlay = False
        self.undo = None              # (description, callable)
        self.plot_data = []           # [(label, freqs, mag_db, phase_deg)] of the selected output

    # -- layout ------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Static("", id="status")
        with Horizontal():
            yield ListView(*[ListItem(Label(self._chan_label(c), id="chl-%d" % c)) for c in range(self.n)],
                           id="channels")
            with Vertical():
                with Horizontal(id="chains"):
                    yield DataTable(id="pre", cursor_type="row", zebra_stripes=True)
                    yield DataTable(id="post", cursor_type="row", zebra_stripes=True)
                yield Static("", id="levels")
                yield PlotextPlot(id="plot")
        yield Footer()

    def on_mount(self):
        for tid, title in (("pre", "pre (input)"), ("post", "post (output)")):
            t = self.query_one("#" + tid, DataTable)
            t.border_title = title
            t.add_columns("#", "type", "Hz", "Q", "dB")
        self.query_one("#channels").border_title = "channels"
        self.reload()
        self.refresh_status()
        self.set_interval(1.0, self.refresh_status)
        self.query_one("#pre").focus()

    # -- data ----------------------------------------------------------------

    def _chan_label(self, c):
        name = self.dev.state.names.get(c, "")
        used = ""
        if self.cfg:
            cc = self.cfg.channels[c]
            used = " %d" % sum(f.active for f in cc.pre + cc.post)
        return "%d %-14s%s" % (c, name[:14], used)

    def reload(self):
        try:
            self.cfg = self.dev.read_config()
        except OSError as e:
            self.notify("I/O error: %s" % e, severity="error")
            return
        self.redraw()

    def select_channel(self, c):
        self.ch = c
        lv = self.query_one("#channels", ListView)
        if lv.index != c:
            lv.index = c
        self.redraw()

    def on_list_view_highlighted(self, event):
        lv = self.query_one("#channels", ListView)
        if lv.index is not None and lv.index != self.ch:
            self.ch = lv.index
            self.redraw()

    def redraw(self):
        if not self.cfg:
            return
        c = self.cfg.channels[self.ch]
        for tid, stages in (("pre", c.pre), ("post", c.post)):
            t = self.query_one("#" + tid, DataTable)
            row = t.cursor_row
            t.clear()
            for i, f in enumerate(stages):
                t.add_row(str(i), *_fmt(f))
            if row is not None and 0 <= row < len(stages):
                t.move_cursor(row=row)
        srcs = [i for i, g in enumerate(self.cfg.matrix[self.ch]) if g != 0.0]
        route = "from in " + ", ".join(map(str, srcs)) if srcs != [self.ch] else "direct"
        for k in range(self.n):
            self.query_one("#chl-%d" % k, Label).update(self._chan_label(k))
        self.draw_plot()
        legend = "  ".join("[%s]━ %s[/]" % (_RICH.get(_COLORS[k % len(_COLORS)], _COLORS[k % len(_COLORS)]), lab)
                           for k, (lab, _, _, _) in enumerate(self.plot_data)) if len(self.plot_data) > 1 else ""
        self.query_one("#levels", Static).update(
            "ch %d %s  in %s  out %s  delay %d µs  routing: %s%s   %s" % (
                self.ch, self.dev.state.names.get(self.ch, ""), _db(c.vol_in_db), _db(c.vol_out_db),
                c.delay_us, route if srcs else "no input (silent)",
                ("  (%s)" % (self.cfg.note or "volumes from this computer's record")) if self.cfg.cached else "",
                legend))

    def chain_text(self):
        c = self.cfg.channels[self.ch]
        return "\n".join(" ".join(_fmt(f)) for f in c.pre + c.post)

    def _curves(self, out):
        grid = filters.log_grid(200)
        res = []
        paths = output_paths(self.cfg, out)
        for i, g, stages in paths:
            mag, ph = filters.response(stages, self.rate, grid)
            label = "ch %d" % out if len(paths) == 1 and i == out else "in %d -> %d" % (i, out)
            res.append((label, grid, mag, ph))
        return res

    def draw_plot(self):
        self.plot_data = self._curves(self.ch)
        plot = self.query_one("#plot", PlotextPlot)
        plt = plot.plt
        plt.clear_data()
        plt.clear_figure()
        plt.xscale("log")
        plt.xlim(math.log10(20), math.log10(20000))        # plotext takes log limits in log10 units
        ticks = (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000)
        plt.xticks(list(ticks), ["%gk" % (f / 1000) if f >= 1000 else str(f) for f in ticks])
        allm = [m for _, _, mag, _ in self.plot_data for m in mag]
        if self.overlay:
            for o in range(self.n):
                if o != self.ch:
                    for _, fr, mag, _ in self._curves(o):
                        plt.plot(fr, mag, color="gray", marker="braille")       # dim
                        allm += mag
        for k, (label, fr, mag, ph) in enumerate(self.plot_data):
            plt.plot(fr, mag, color=_COLORS[k % len(_COLORS)], marker="hd")    # legend: #levels line
            if self.phase:
                plt.plot(fr, ph, color=_COLORS[k % len(_COLORS)], marker="braille", yside="right")
        lo = max(min([-12.0] + allm), max([6.0] + allm) - 72)
        hi = max([6.0] + allm)
        plt.ylim(math.floor(lo / 6) * 6, math.ceil(hi / 6) * 6)
        plt.xlabel("Hz")
        plt.ylabel("dB")
        if self.phase:
            plt.ylim(-180, 180, yside="right")
            plt.ylabel("phase (deg, thin)", yside="right")
        if not self.plot_data:
            plt.title("ch %d: no input routed (silent)" % self.ch)
        elif self.cfg.bypass:
            plt.title("bypass on: this response is not in use")
        plot.refresh()

    def refresh_status(self):
        st = self.query_one("#status", Static)
        try:
            s = self.dev.status()
        except OSError as e:
            st.update("[b red]I/O error:[/] %s" % e)
            return
        if s.rate and s.rate != self.rate:
            self.rate = s.rate
            if self.cfg:
                self.draw_plot()
        self.muted = s.muted and not s.overload
        parts = ["%g kHz" % (s.rate / 1000) if s.rate else "no clock", "load %.1f %%" % s.load_pct]
        pool = self.dev.pool_now(s.rate) if self.dev.topology.limits else None
        if self.cfg:
            used = self.dev.active_count(self.cfg) + (s.mix_cost or 0)
            parts.append("pool %d/%d" % (used, pool) if pool else "%d filters" % used)
        if s.mix_cost:
            parts.append("routing %d" % s.mix_cost)
        if s.muted:
            parts.append("[b]muted[/]")
        if self.cfg and self.cfg.bypass:
            parts.append("[b yellow]BYPASS: filters and routing have no effect[/]")
        if s.overload:
            parts.append("[b red]OVERLOAD: muted, remove filters[/]")
        if self.dev.legacy:
            parts.append("legacy protocol")
        st.update("  |  ".join(parts))

    # -- changes -------------------------------------------------------------

    def _path(self):
        return "post" if self.focused is self.query_one("#post") else "pre"

    def _stage(self, path):
        row = self.query_one("#" + path, DataTable).cursor_row
        return row if row is not None else 0

    def _set_local(self, ch, path, stage, f):
        getattr(self.cfg.channels[ch], path)[stage] = f

    def _write_filter(self, ch, path, stage, f):
        self.dev.set_filter(ch, path, stage, f)
        self._set_local(ch, path, stage, f)

    def _filter_change(self, ch, path, stage, new):
        old = getattr(self.cfg.channels[ch], path)[stage]
        self._write_filter(ch, path, stage, new)
        self.undo = ("%s ch %d stage %d" % (path, ch, stage), lambda: self._write_filter(ch, path, stage, old))
        self.redraw()

    def action_add(self):
        path = self._path()
        stages = getattr(self.cfg.channels[self.ch], path)
        free = [i for i, f in enumerate(stages) if not f.active]
        if not free:
            self.notify("ch %d %s: all %d stages are in use" % (self.ch, path, len(stages)), severity="warning")
            return
        ch, st = self.ch, free[0]
        self.push_screen(FilterDialog("Add to ch %d %s, stage %d" % (ch, path, st), Filter(),
                                      lambda f: self._filter_change(ch, path, st, f)))

    def action_edit(self):
        path = self._path()
        ch, st = self.ch, self._stage(path)
        cur = getattr(self.cfg.channels[ch], path)[st]
        self.push_screen(FilterDialog("Edit ch %d %s, stage %d" % (ch, path, st), cur,
                                      lambda f: self._filter_change(ch, path, st, f)))

    def action_delete(self):
        path = self._path()
        st = self._stage(path)
        if not getattr(self.cfg.channels[self.ch], path)[st].active:
            return
        self._try(lambda: self._filter_change(self.ch, path, st, Filter()))

    def _try(self, fn):
        """Run a change; report a refusal or I/O error. True if it was made."""
        try:
            fn()
            return True
        except Refused as e:
            self.notify(e.reason, severity="error", timeout=6)
        except OSError as e:
            self.notify("I/O error: %s" % e, severity="error", timeout=6)
        return False

    def action_undo(self):
        if not self.undo:
            self.notify("nothing to undo")
            return
        what, fn = self.undo
        if self._try(fn):
            self.undo = None
            self.notify("undone: %s" % what)
        self.redraw()

    def action_rename(self):
        ch = self.ch

        def apply(text):
            if text.strip():
                self.dev.state.names[ch] = text.strip()
            else:
                self.dev.state.names.pop(ch, None)
            self.dev.state.save()
            self.redraw()
        self.push_screen(TextDialog("Name ch %d" % ch, "Name", self.dev.state.names.get(ch, ""), apply))

    def action_levels(self):
        ch = self.ch
        c = self.cfg.channels[ch]

        def apply(v):
            vin, vout, delay = v
            old = (c.vol_in_db, c.vol_out_db, c.delay_us)
            self._levels(ch, vin, vout, delay)

            def back():
                self._levels(ch, *old)
            self.undo = ("volume/delay ch %d" % ch, back)
            self.redraw()
        self.push_screen(LevelsDialog("Volume and delay, ch %d" % ch, c, apply))

    def _levels(self, ch, vin, vout, delay):
        """Write what changed; on a refusal or I/O error put back what was
        already written, so the dialog's change is all or nothing."""
        c = self.cfg.channels[ch]
        old = (c.vol_in_db, c.vol_out_db, c.delay_us)
        steps = [(lambda v: self.dev.set_volume(ch, "in", v), "vol_in_db", vin, old[0]),
                 (lambda v: self.dev.set_volume(ch, "out", v), "vol_out_db", vout, old[1]),
                 (lambda v: self.dev.set_delay(ch, v), "delay_us", delay, old[2])]
        done = []
        try:
            for write, attr, new, prev in steps:
                if new != prev:
                    write(new)
                    setattr(c, attr, new)
                    done.append((write, attr, prev))
        except (Refused, OSError):
            for write, attr, prev in reversed(done):
                try:
                    write(prev)
                    setattr(c, attr, prev)
                except (Refused, OSError):
                    pass
            raise

    def _write_matrix(self, target):
        """Write the entries that differ; toward-identity writes first (the
        firmware always accepts those), undoing what was written on refusal."""
        self.dev.set_matrix(target, self.cfg.matrix)
        self.cfg.matrix = [list(r) for r in target]

    def action_matrix(self):
        old = [list(r) for r in self.cfg.matrix]
        cost = P.mix_cost if self.dev.topology.flags & P.FLAG_LIMITS else None

        def apply(target):
            self._write_matrix(target)
            self.undo = ("routing", lambda: self._write_matrix(old))
            self.redraw()
        self.push_screen(MatrixDialog("Routing", old, self.dev.state.names, cost, apply))

    def action_mute(self):
        self._try(lambda: self.dev.mute(not self.muted))
        self.refresh_status()

    def action_bypass(self):
        def go():
            self.dev.bypass(not self.cfg.bypass)
            self.cfg.bypass = not self.cfg.bypass
        self._try(go)
        self.refresh_status()
        self.draw_plot()

    def _slot(self, text):
        try:
            return int(text)
        except ValueError:
            raise ValueError("slot: %r is not a number (0-%d)" % (text, self.dev.topology.preset_slots - 1))

    def action_save(self):
        self.push_screen(TextDialog("Save preset (on the board)", "Slot", "0",
                                    lambda t: self.dev.save_preset(self._slot(t))))

    def action_load(self):
        saved = sorted(self.dev.presets())

        def apply(t):
            self.dev.load_preset(self._slot(t))
            self.undo = None
            self.reload()
        self.push_screen(TextDialog("Load preset (saved: %s)" % (" ".join(map(str, saved)) or "none"), "Slot",
                                    str(saved[0]) if saved else "0", apply))

    def action_reset(self):
        def apply(_):
            self.dev.reset()
            self.undo = None
            self.reload()
        self.push_screen(ConfirmDialog("Reset", "Clear all filters, volumes, delays and routing?", apply))

    def action_phase(self):
        self.phase = not self.phase
        self.draw_plot()

    def action_overlay(self):
        self.overlay = not self.overlay
        self.draw_plot()

    def action_reload(self):
        self.reload()
        self.refresh_status()

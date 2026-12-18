"""Dialogs of hbdsp-tui. Each one applies its change itself: on a refusal
it stays open with the reason and nothing changes."""

import math

from textual.app import ComposeResult
from textual.containers import Grid, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.binding import Binding
from textual.message import Message
from textual.widgets import Button, Input, Label, Select, Static

from .. import protocol as P
from .. import routings
from ..device import Filter, Refused

_CSS = """
.dialog { width: auto; min-width: 50; max-width: 120; height: auto; padding: 1 2;
          border: thick $accent; background: $surface; }
.dialog Input { width: 30; }
.dialog .row { height: auto; }
.dialog .row Label { width: 12; padding-top: 1; }
#error { color: $error; height: auto; margin-top: 1; }
.buttons { height: auto; margin-top: 1; align-horizontal: right; }
.buttons Button { margin-left: 2; }
"""


class _Dialog(ModalScreen):
    DEFAULT_CSS = "_Dialog { align: center middle; }" + _CSS
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, title, apply):
        super().__init__()
        self.title_text = title
        self.apply = apply

    def body(self) -> ComposeResult:
        return iter(())

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static("[b]%s[/b]" % self.title_text)
            yield from self.body()
            yield Static("", id="error")
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("OK", id="ok", variant="primary")

    def values(self):
        return None

    def on_button_pressed(self, event):
        if event.button.id == "cancel":
            self.dismiss(False)
            return
        try:
            self.apply(self.values())
        except Refused as e:
            self.query_one("#error", Static).update(e.reason)
            return
        except ValueError as e:
            self.query_one("#error", Static).update(str(e))
            return
        except OSError as e:
            self.query_one("#error", Static).update("I/O error: %s" % e)
            return
        self.dismiss(True)

    def on_input_submitted(self, event):
        self.query_one("#ok", Button).press()

    def action_cancel(self):
        self.dismiss(False)


def _row(label, widget):
    with Horizontal(classes="row"):
        yield Label(label)
        yield widget


def _num(widget_value, what):
    try:
        return float(widget_value)
    except ValueError:
        raise ValueError("%s: %r is not a number" % (what, widget_value))


class FilterDialog(_Dialog):
    def __init__(self, title, current, apply):
        super().__init__(title, apply)
        self.current = current if current.active else Filter("PEQ", 1000.0, 0.707, 0.0)

    def body(self):
        f = self.current
        types = [(t, t) for t in P.FILTER_TYPES if t != "BYPASS"]
        yield from _row("Type", Select(types, value=f.type, allow_blank=False, id="type"))
        yield from _row("Freq (Hz)", Input("%g" % f.freq, id="freq"))
        yield from _row("Q", Input("%g" % f.q, id="q"))
        yield from _row("Gain (dB)", Input("%g" % f.gain, id="gain"))

    def values(self):
        q = self.query_one
        return Filter(q("#type", Select).value, _num(q("#freq", Input).value, "frequency"),
                      _num(q("#q", Input).value, "Q"), _num(q("#gain", Input).value, "gain"))


class TextDialog(_Dialog):
    def __init__(self, title, label, value, apply):
        super().__init__(title, apply)
        self.label, self.value = label, value

    def body(self):
        yield from _row(self.label, Input(self.value, id="text"))

    def values(self):
        return self.query_one("#text", Input).value


class LevelsDialog(_Dialog):
    def __init__(self, title, ch_cfg, apply):
        super().__init__(title, apply)
        self.c = ch_cfg

    def body(self):
        c = self.c
        fmt = lambda db: "%g" % db if db > -1e9 else "-80"
        yield from _row("In (dB)", Input(fmt(c.vol_in_db), id="vin"))
        yield from _row("Out (dB)", Input(fmt(c.vol_out_db), id="vout"))
        yield from _row("Delay (µs)", Input(str(c.delay_us), id="delay"))

    def values(self):
        """All three checked before anything is written."""
        q = self.query_one
        lo, hi = P.VOLUME_DB_RANGE
        out = []
        for wid, what in (("#vin", "input volume"), ("#vout", "output volume")):
            v = _num(q(wid, Input).value, what)
            if not (math.isfinite(v) and lo <= v <= hi):
                raise ValueError("%s: %s dB is out of range (%g to %g)" % (what, q(wid, Input).value, lo, hi))
            out.append(v)
        d = _num(q("#delay", Input).value, "delay")
        if not (math.isfinite(d) and d == int(d) and 0 <= d <= P.DELAY_US_MAX):
            raise ValueError("delay: %s µs is out of range (whole µs, 0-%d)" % (q("#delay", Input).value,
                                                                              P.DELAY_US_MAX))
        return out[0], out[1], int(d)


class ConfirmDialog(_Dialog):
    def __init__(self, title, text, apply):
        super().__init__(title, apply)
        self.text = text

    def body(self):
        yield Static(self.text)


class Cell(Static, can_focus=True):
    """One routing entry: ● routed, · off. Click, space or enter toggles."""

    BINDINGS = [Binding("space,enter", "toggle", "Toggle", show=False)]

    class Changed(Message):
        pass

    def __init__(self, gain, **kw):
        super().__init__("", **kw)
        self.gain = gain              # as read; a fractional gain (AssentaDSP) stays unless toggled
        self.value = gain != 0.0

    @property
    def result(self):
        if self.value == (self.gain != 0.0):
            return self.gain
        return 1.0 if self.value else 0.0

    def on_mount(self):
        self._draw()

    def _draw(self):
        g = self.result
        self.update("[b green]●[/]" if g == 1.0 else "[green]%.2g[/]" % g if g else "[dim]·[/]")

    def action_toggle(self):
        self.value = not self.value
        self._draw()
        self.post_message(self.Changed())

    def on_click(self):
        self.action_toggle()


class MatrixDialog(_Dialog):
    """N x N routing grid: a tick routes input (column) to output (row)."""

    DEFAULT_CSS = _Dialog.DEFAULT_CSS + """
    MatrixDialog Grid { height: auto; width: auto; grid-gutter: 0 1; }
    MatrixDialog Cell { width: 5; height: 1; content-align: center middle; }
    MatrixDialog Cell:focus { background: $accent 40%; }
    MatrixDialog .hdr { width: 5; height: 1; content-align: center middle; }
    MatrixDialog .rowhdr { width: 14; height: 1; }
    """

    def __init__(self, title, matrix, names, cost_fn, apply):
        super().__init__(title, apply)
        self.matrix = [list(r) for r in matrix]
        self.names = names
        self.cost_fn = cost_fn

    def body(self):
        n = len(self.matrix)
        yield from _row("Preset", Select([("%s  (%s)" % (r, routings.describe(r)), r)
                                          for r in routings.available(n)],
                                         prompt="choose to fill the grid", id="preset"))
        yield Static("rows: outputs, columns: inputs")
        grid = Grid()
        grid.styles.grid_size_columns = n + 1
        grid.styles.grid_columns = "14 " + " ".join(["5"] * n)
        grid.styles.width = 14 + 6 * n
        grid.styles.height = n + 1
        with grid:
            yield Static("out \\ in", classes="rowhdr")
            for i in range(n):
                yield Static(str(i), classes="hdr")
            for o in range(n):
                yield Static(("%d %s" % (o, self.names.get(o, "")))[:14], classes="rowhdr")
                for i in range(n):
                    yield Cell(self.matrix[o][i], id="m-%d-%d" % (o, i))
        yield Static("", id="cost")

    def on_mount(self):
        self._show_cost()

    def values(self):
        n = len(self.matrix)
        return [[self.query_one("#m-%d-%d" % (o, i), Cell).result for i in range(n)]
                for o in range(n)]

    def _show_cost(self):
        if self.cost_fn:
            self.query_one("#cost", Static).update("routing cost: %d biquads" % self.cost_fn(self.values()))

    def on_select_changed(self, event):
        if event.select.id != "preset" or event.value is Select.BLANK:
            return
        m = routings.build(event.value, len(self.matrix))
        for o, row in enumerate(m):
            for i, g in enumerate(row):
                c = self.query_one("#m-%d-%d" % (o, i), Cell)
                c.gain, c.value = g, g != 0.0
                c._draw()
        self._show_cost()

    def on_cell_changed(self, event):
        self._show_cost()

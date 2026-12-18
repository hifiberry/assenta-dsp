"""Per-board client state: channel names, and on boards without readback
(AssentaDSP) the values last written that the board cannot report."""

import json
import os
import pathlib


def state_dir():
    d = os.environ.get("HBDSP_STATE_DIR")
    return pathlib.Path(d) if d else pathlib.Path.home() / ".config" / "hbdsp"


class State:
    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.names = {}
        self.cache = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text())
            except (OSError, ValueError):
                data = {}
            self.names = {int(k): v for k, v in data.get("names", {}).items()}
            self.cache = data.get("cache", {})

    @classmethod
    def for_board(cls, bus, addr):
        return cls(state_dir() / ("bus%d-0x%02x.json" % (bus, addr)))

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"names": {str(k): v for k, v in self.names.items()},
                                   "cache": self.cache}, indent=1))
        tmp.replace(self.path)

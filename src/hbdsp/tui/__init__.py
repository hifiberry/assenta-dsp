"""hbdsp-tui entry point."""

import argparse
import sys


def main(argv=None):
    p = argparse.ArgumentParser(prog="hbdsp-tui", description="Edit a HiFiBerry DSP board's filters and routing.")
    p.add_argument("--bus", type=int, help="I2C bus (default: try 1, then 15)")
    a = p.parse_args(argv)
    from ..device import Device
    from .app import HbdspApp
    try:
        dev = Device.open(bus=a.bus)
    except OSError as e:
        print("hbdsp-tui: %s" % e, file=sys.stderr)
        return 1
    HbdspApp(dev).run()
    return 0

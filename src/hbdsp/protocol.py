"""AssentaDSP I2C register protocol (address 0x6F), as spoken by AssentaDSP
and the DAC8x HD (firmware >= 0.3.0 adds the readback and feature flags)."""

import math
import struct

DEFAULT_ADDR = 0x6F
DEFAULT_BUSES = (1, 15)

# Status and information
REG_STATUS = 0x01
REG_SAMPLE_RATE = 0x02
REG_PERF = 0x03
REG_PRESET_STATUS = 0x04
REG_MUTE_STATUS = 0x05
REG_DSP_CONFIG = 0x06
REG_LIMITS = 0x07
# Writes
REG_SET_FILTER = 0x10
REG_SET_VOLUME = 0x11
REG_SET_CROSSMIX = 0x12
REG_SAVE_PRESET = 0x13
REG_LOAD_PRESET = 0x14
REG_RESET = 0x15
REG_SOFT_MUTE = 0x16
REG_SET_RAMP = 0x17
REG_SET_SOFT_UNMUTE = 0x18
REG_BYPASS = 0x19
REG_SET_DELAY = 0x1A
# Cursor reads
REG_GET_DELAY = 0x1B
REG_GET_FILTER = 0x20
REG_GET_CROSSMIX = 0x21
REG_GET_VOLUME = 0x22
REG_GET_MISC = 0x23

# STATUS bits
ST_READY = 0x01
ST_BUSY = 0x02
ST_REFUSED = 0x04
ST_OVERLOAD = 0x08

# DSP_CONFIG byte 7: feature flags
FLAG_REFUSAL = 0x01      # STATUS bits 2 and 3
FLAG_LIMITS = 0x02       # register 0x07
FLAG_READBACK = 0x04     # registers 0x21-0x23
FLAG_FAST_CURSOR = 0x08  # cursor selects take effect at once

FILTER_TYPES = {"BYPASS": 0, "HPF": 1, "LPF": 2, "PEQ": 3, "LSH": 4,
                "HSH": 5, "BPF": 6, "NCH": 7, "APF": 8}
FILTER_NAMES = {v: k for k, v in FILTER_TYPES.items()}
GAIN_TYPES = ("PEQ", "LSH", "HSH")

RATES = (44100, 48000, 88200, 96000, 176400, 192000)

# Value ranges the boards accept (docs/protocol.md); the client checks
# them itself on boards without refusal reports.
FREQ_RANGE = (1.0, 20000.0)
Q_RANGE = (0.0, 100.0)
GAIN_RANGE = (-30.0, 30.0)
VOLUME_DB_RANGE = (-80.0, 20.0)
DELAY_US_MAX = 10000
RAMP_MS_RANGE = (1, 1000)

# Routing cost the DAC8x HD charges (docs/protocol.md): biquads charged to
# the pool for a non-identity 0/1 matrix with `entries` routed entries.
MIX_BASE_CYC = 700
MIX_ENTRY_CYC = 50
BIQUAD_CYC = 262

# Settling delays for boards without FLAG_FAST_CURSOR (AssentaDSP).
LEGACY_WRITE_DELAY = 0.05
LEGACY_READ_DELAY = 0.01


def mix_cost(matrix):
    """Pool cost in biquads of a routing matrix ([out][in], 0/1)."""
    n = len(matrix)
    identity = all(matrix[o][i] == (1.0 if o == i else 0.0) for o in range(n) for i in range(n))
    if identity:
        return 0
    entries = sum(1 for o in range(n) for i in range(n) if matrix[o][i] != 0.0)
    return math.ceil((MIX_BASE_CYC + MIX_ENTRY_CYC * entries) / BIQUAD_CYC)


def pack_filter(path, ch, stage, ftype, freq, q, gain):
    return list(struct.pack("<BBBBfff", path, ch, stage, ftype, freq, q, gain))


def unpack_filter(data):
    ftype = data[0]
    freq, q, gain = struct.unpack("<fff", bytes(data[1:13]))
    return ftype, freq, q, gain


def pack_volume(which, ch, db):
    return list(struct.pack("<BBf", which, ch, db))


def pack_mix(out, inp, gain):
    return list(struct.pack("<BBf", out, inp, gain))


def pack_delay(ch, us):
    return list(struct.pack("<BI", ch, us))


def u16s(data):
    return list(struct.unpack("<%dH" % (len(data) // 2), bytes(data)))


def f32s(data):
    return list(struct.unpack("<%df" % (len(data) // 4), bytes(data)))

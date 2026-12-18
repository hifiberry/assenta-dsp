# AssentaDSP I²C protocol

The control protocol of HiFiBerry DSP boards: AssentaDSP and the DAC8x HD
(firmware 0.3.0 or later). A host (normally the Raspberry Pi the board sits
on) sets filters, volumes, delays and routing, and reads them back.

`hbdsp` (this repository) implements it; this document is for anyone who
wants to write another client.

## Bus

| | |
|---|---|
| Address | 0x6F |
| Speed | 100 kHz |
| Byte order | little-endian for every multi-byte field |
| Floats | IEEE 754 float32 |

On a Raspberry Pi the board is normally on bus 1 (`/dev/i2c-1`).

**Write:** `[START] [0x6F W] [register] [data …] [STOP]`
(smbus2: `write_i2c_block_data(0x6F, register, data)`).

**Read:** `[START] [0x6F W] [register] [START] [0x6F R] [N bytes] [STOP]`
(smbus2: `read_i2c_block_data(0x6F, register, N)`).

## Capabilities: DSP_CONFIG (0x06)

Read this first. It says how many channels the board has and which parts of
the protocol it supports.

| Byte | Field |
|---|---|
| 0 | channels |
| 1 | paths (2: pre and post) |
| 2 | stages per channel and path |
| 3 | preset slots |
| 4 | biquads that fit at 192 kHz |
| 5 | number of supported sample rates |
| 6 | size of the readable routing matrix (0: not readable) |
| 7 | feature flags (0 on AssentaDSP) |

| Flag | Meaning |
|---|---|
| 0x01 | STATUS reports refused commands (bit 2) and overload (bit 3) |
| 0x02 | DSP_LIMITS (0x07) is available |
| 0x04 | settings can be read back: 0x21, 0x22, 0x23 |
| 0x08 | cursor selects take effect at once: no delays needed |

| Board | Channels | Stages | Presets | Flags |
|---|---|---|---|---|
| AssentaDSP | 2 | 20 | 8 | 0x00 |
| DAC8x HD ≥ 0.3.0 | 8 | 20 | 8 | 0x0F |

## Writing commands

Commands (0x10–0x1A) are queued and carried out by the board shortly after
the write. After each command:

1. read STATUS until bit 1 (busy) is clear;
2. on boards with flag 0x01, check bit 2: set means the command was
   refused and nothing changed.

Boards without flag 0x08 (AssentaDSP) need fixed delays instead: 50 ms after
a write, 10 ms between selecting a register and reading it, 50 ms after a
cursor select. They report no refusals, so a client must check value ranges
itself before writing (see *Values*).

## Registers

| Reg | Name | Access | Size | |
|---|---|---|---|---|
| 0x01 | STATUS | R | 1 | bit 0 ready, bit 1 busy, bit 2 last command refused¹, bit 3 overload¹ |
| 0x02 | SAMPLE_RATE | R | 4 | uint32 Hz: 0 (no stream), 44100, 48000, 88200, 96000, 176400, 192000 |
| 0x03 | PERF_DATA | R | 12 | uint32 average cycles per block, uint32 max cycles per block, uint32 DSP load in 0.1 % |
| 0x04 | PRESET_STATUS | R | 1 | bit n set: preset slot n holds a preset |
| 0x05 | MUTE_STATUS | R | 1 | bit 0 muted, bit 1 fading, bit 2 soft-unmute on clock enabled |
| 0x06 | DSP_CONFIG | R | 8 | see above |
| 0x07 | DSP_LIMITS² | R | 24 | 6 × uint16 pool per rate (44.1k, 48k, 88.2k, 96k, 176.4k, 192k), then 6 × uint16 routing cost of the current routing |
| 0x10 | SET_FILTER | W | 16 | path, channel, stage, type (uint8 each), freq Hz, Q, gain dB (float32 each) |
| 0x11 | SET_VOLUME | W | 6 | which (0 input, 1 output), channel, level dB (float32) |
| 0x12 | SET_CROSSMIX | W | 6 | output, input, gain (float32): see *Routing* |
| 0x13 | SAVE_PRESET | W | 1 | slot |
| 0x14 | LOAD_PRESET | W | 1 | slot |
| 0x15 | RESET | W | 0–1 | back to defaults (send one dummy byte if the I²C library needs one) |
| 0x16 | SOFT_MUTE | W | 1 | 1 mute (fade out), 0 unmute (fade in) |
| 0x17 | SET_RAMP_MS | W | 2 | uint16 fade time, 1–1000 ms |
| 0x18 | SET_SOFT_UNMUTE | W | 1 | 1: fade in automatically when the audio clock returns |
| 0x19 | BYPASS | R/W | 1 | 1: bypass (DSP path not in use), 0: DSP path active |
| 0x1A | SET_DELAY | W | 5 | channel, uint32 delay µs (0–10000) |
| 0x1B | GET_DELAY | cursor | 1 / 4 | write channel, read uint32 µs |
| 0x20 | GET_FILTER | cursor | 3 / 13 | write path, channel, stage; read type (uint8), freq, Q, gain (float32) |
| 0x21 | GET_CROSSMIX³ | cursor | 1 / 32 | write output; read 8 × float32, that output's gain from each input |
| 0x22 | GET_VOLUME³ | cursor | 1 / 8 | write channel; read input and output gain (float32, linear) |
| 0x23 | GET_MISC³ | R | 3 | uint16 ramp ms, uint8 soft-unmute on clock |

¹ with flag 0x01. ² with flag 0x02. ³ with flag 0x04.

A cursor register is used in two steps: write the selection, then read the
data from the same register. On boards with flag 0x01 a selection that is
out of range is refused (STATUS bit 2) and the previous one stays; a valid
one clears bit 2.

### Filter types

| Value | Type | Uses |
|---|---|---|
| 0 | BYPASS (stage unused) | — |
| 1 | HPF high-pass, 2nd order | freq, Q |
| 2 | LPF low-pass, 2nd order | freq, Q |
| 3 | PEQ peaking (bell) | freq, Q, gain |
| 4 | LSH low shelf | freq, Q, gain |
| 5 | HSH high shelf | freq, Q, gain |
| 6 | BPF band-pass | freq, Q |
| 7 | NCH notch | freq, Q |
| 8 | APF all-pass | freq, Q |

Coefficients follow the Audio EQ Cookbook (R. Bristow-Johnson), computed in
float32 for the current sample rate.

## Signal path

```
input ch → input volume → pre[0..19] ─┐
                                      ├→ routing → post[0..19] → output volume → delay → output ch
input ch → input volume → pre[0..19] ─┘
```

Channels are numbered from 0 (on AssentaDSP 0 is left, 1 is right). Pre
filters belong to an input, post filters to an output: once inputs are
routed to other outputs, the response of an output is that input's pre
chain followed by the output's post chain.

**Bypass:** with BYPASS = 1 the audio passes the board without the DSP path.
The DAC8x HD starts in bypass; set BYPASS to 0 for filters and routing to
take effect. RESET does not change BYPASS.

## Routing

The routing matrix decides which inputs feed which output. Each output is
the sum of its routed inputs, after their pre filters.
`SET_CROSSMIX(output, input, gain)` sets one entry; the default (and the
state after RESET) is each input to its own output (gain 1 on the
diagonal, 0 elsewhere).

| | DAC8x HD | AssentaDSP |
|---|---|---|
| Size | 8 × 8 | 2 × 2 |
| Gain | 0.0 or 1.0 only (other values refused) | any linear gain, not checked (a negative one inverts); hbdsp uses 0–1 |
| Read back | 0x21, one output per read | no |
| Cost | see *Pool* | none |

Sums are not scaled: two inputs at full scale routed to one output clip.
Use the input or output volume for headroom.

## Pool

The DAC8x HD can run a limited number of biquads, depending on the sample
rate. DSP_LIMITS (0x07) gives the pool per rate; typical values:

| Rate | 44.1k | 48k | 88.2k | 96k | 176.4k | 192k |
|---|---|---|---|---|---|---|
| Pool (biquads, all channels together) | 176 | 160 | 82 | 75 | 35 | 32 |

Every active filter stage costs 1. A routing other than the default costs
`ceil((700 + 50 × n) / 262)` biquads, where n is the number of routed entries
(entries with gain 1): from 3 for one entry to 15 for all 64. DSP_LIMITS bytes
12–23 report the cost of the current routing.

Rules:

- A SET_FILTER or SET_CROSSMIX that would raise the total (filters +
  routing) beyond the pool for the current rate is refused. A change that
  lowers or keeps the total is always accepted.
- A SET_CROSSMIX that moves the routing toward the default (an entry on the
  diagonal set to 1, an entry off the diagonal set to 0) is always
  accepted, so a routing can always be undone one entry at a time.
- Building a routing entry by entry can pass through states that cost more
  than the final routing. With a nearly full pool, set the routing first,
  then the filters.
- LOAD_PRESET is refused if the preset does not fit the pool at the
  current rate.

**Overload:** if the sample rate changes to one whose pool is smaller than
the configuration needs, the outputs fade to silence and STATUS bit 3 is
set. Both clear once enough filters are removed (removing is always
accepted) or the rate changes back.

## Values

Refused on boards with flag 0x01; on AssentaDSP they must be checked by the
client (the board does not range-check filter values or cross-mix gains,
and clamps volume, delay and ramp).

| Value | Range |
|---|---|
| Frequency | 1–20000 Hz |
| Q | above 0, up to 100 |
| Gain (PEQ, LSH, HSH) | −30 to +30 dB |
| Volume | −80 to +20 dB |
| Delay | 0–10000 µs |
| Ramp | 1–1000 ms |
| Channel, stage, slot | below the counts in DSP_CONFIG |

Volumes are stored as linear gains (float32): reading −80 dB back gives
−80.0000002 dB. Round to 0.01 dB before writing it again.

## Presets

SAVE_PRESET stores the current configuration in a slot; LOAD_PRESET makes a
stored one current; PRESET_STATUS says which slots hold one. Slot 0 is
loaded when the board starts (on the DAC8x HD only if it fits the 48 kHz
pool).

- DAC8x HD: a preset holds the whole configuration (filters, volumes,
  delays, routing, ramp, bypass).
- AssentaDSP: a preset holds filters, volumes and cross-mix. Since volumes
  and cross-mix cannot be read back, a client that wants to show them after
  a LOAD_PRESET must remember what the slot held when it was saved.

## RESET

All filter stages to BYPASS, volumes to 0 dB, delays to 0, routing to the
default. BYPASS and soft-unmute-on-clock are kept. The DAC8x HD sets the
ramp back to 10 ms; AssentaDSP keeps it.

## Example (Python, smbus2)

```python
import struct, time
from smbus2 import SMBus

A = 0x6F
bus = SMBus(1)

def command(reg, data):
    bus.write_i2c_block_data(A, reg, list(data))
    while bus.read_i2c_block_data(A, 0x01, 1)[0] & 0x02:   # busy
        time.sleep(0.001)
    if bus.read_i2c_block_data(A, 0x01, 1)[0] & 0x04:
        raise RuntimeError("refused")

# PEQ 1 kHz, Q 1, +6 dB on channel 3, pre stage 0
command(0x10, struct.pack("<BBBBfff", 0, 3, 0, 3, 1000.0, 1.0, 6.0))

# route input 0 to output 4 as well
command(0x12, struct.pack("<BBf", 4, 0, 1.0))

# read the filter back
bus.write_i2c_block_data(A, 0x20, [0, 3, 0])
d = bus.read_i2c_block_data(A, 0x20, 13)
print(d[0], struct.unpack("<fff", bytes(d[1:13])))
```

(On AssentaDSP, replace the busy polling with the delays above and skip the
refusal check.)

# AssentaDSP: protocol and client

The I²C control protocol of HiFiBerry DSP boards (AssentaDSP and the
DAC8x HD), and `hbdsp`, a client for it. Control a board from the
Raspberry Pi it sits on: set filters, volumes, delays and routing, see the
frequency response, store presets.

- [`docs/protocol.md`](docs/protocol.md): the register map and its rules,
  for anyone writing their own client.

- `hbdsp`: command-line client, scriptable (`--json`, exit codes).
- `hbdsp-tui`: full-screen editor with a live response plot.
- `hbdsp` the Python package: the same functions as a library.

## Boards

| Board | Firmware | Mode |
|---|---|---|
| DAC8x HD | 0.3.0 or later | full |
| AssentaDSP | any | legacy |

Both speak the same I²C protocol at address 0x6F. In full mode the board
reports every setting back, says why it refused a change and how much of
its filter pool is in use. Legacy mode (AssentaDSP) lacks those:

- the board drops a bad value without saying so, so hbdsp checks value
  ranges itself before writing;
- volumes, ramp time and routing cannot be read back: hbdsp shows the
  values it last wrote, from its state file, marked as such;
- no pool limits: an over-full board is not detected.

The DAC8x HD starts in **bypass**: its DSP path (filters and routing) is not
in use until you turn bypass off (`hbdsp bypass off`, key `b` in the TUI).
`hbdsp status` and the TUI status line say when bypass is on.

## Install

On the Pi, with I²C enabled (`sudo raspi-config nonint do_i2c 0`, or
`dtparam=i2c_arm=on` in `config.txt`), and your user in the `i2c` group:

```
python3 -m venv ~/hbdsp-venv
~/hbdsp-venv/bin/pip install "hbdsp[tui] @ git+https://github.com/hifiberry/assenta-dsp"
```

Leave out `[tui]` for the command-line client only. hbdsp looks for the
board on I²C bus 1, then bus 15; `--bus N` picks one. If another program
talks to the DSP at the same time (e.g. a sound daemon), stop it first.

## Signal path and channels

```
input ch ─ in volume ─ pre filters ─┐
                                    ├─ routing matrix ─ post filters ─ out volume ─ delay ─ output ch
input ch ─ in volume ─ pre filters ─┘
```

Channels are numbered from 0; `L` and `R` stand for 0 and 1. Each channel
has 20 pre and 20 post stages. The routing matrix decides which inputs feed
which output (on or off, summed); by default each input feeds its own
output. On the DAC8x HD a non-default routing costs pool space, shown by
`hbdsp matrix` and in the TUI: from 3 biquads for one routed entry up to 15
for all 64.

Predefined routings (`hbdsp routing`, or the preset menu in the TUI's
routing grid) group outputs in stereo pairs: band k of a crossover goes to
outputs 2k (from L) and 2k+1 (from R).

| Name | Outputs | Pool cost (DAC8x HD) |
|---|---|---|
| `default` | each input to its own output | 0 |
| `swap` | L and R swapped on 0 and 1 | 5 |
| `mono` | 0 and 1 both get L+R | 5 |
| `2.1` | 0: L, 1: R, 2: L+R (sub), others silent | 4 |
| `stereo-2way` | 0/1 band 1, 2/3 band 2, others silent | 4 |
| `stereo-3way` | 0/1, 2/3, 4/5, others silent | 4 |
| `stereo-4way` | 0/1, 2/3, 4/5, 6/7 | 5 |

Filter types: `hpf`, `lpf`, `peq`, `lsh` (low shelf), `hsh` (high shelf),
`bpf`, `nch` (notch), `apf` (all-pass). Frequency 1 Hz-20 kHz, Q above 0 up
to 100, gain ±30 dB (PEQ and shelves).

## Command line

```
hbdsp status                       # rate, load, pool use, mute, bypass
hbdsp info                         # channels, stages, pool per sample rate
hbdsp show 3                       # chain, volumes, delay of ch 3 (all without a number)
hbdsp set 3 pre 0 peq 6500 --q 2 --gain -3
hbdsp set L post 0 hpf 40
hbdsp clear 3 pre 0
hbdsp volume 3 out -6              # dB, in or out
hbdsp delay 3 1200                 # µs, up to 10000
hbdsp mix 4 0 on                   # output 4 also gets input 0
hbdsp mix 4 4 off                  # ... and no longer its own input
hbdsp matrix                       # the routing grid and its pool cost
hbdsp routing                      # predefined routings and their pool cost
hbdsp routing stereo-2way          # lows on outputs 0/1, highs on 2/3
hbdsp name 4 Subwoofer             # stored on the Pi, shown everywhere
hbdsp response 3                   # table at 1/3-octave points
hbdsp response 3 --phase --svg ch3.svg
hbdsp mute / unmute / ramp 50 / bypass off / reset
hbdsp preset save 1 / preset load 1 / preset list
hbdsp export living-room.json / import living-room.json
hbdsp import-rew rew-filters.txt 3 pre
```

`--json` gives machine-readable output for the read commands. Exit codes:
0 done, 2 the change was refused (the reason is on stderr, e.g. `pool full
at 192 kHz: 32 biquads (30 in use + routing 3)`), 1 I/O error.

The response of an output follows the routing: one curve per routed input,
made of that input's pre filters and the output's post filters.

## TUI

`hbdsp-tui` shows the channels on the left, the selected channel's pre and
post chains, its volumes, delay and routing, and the response plot below.

| Key | |
|---|---|
| `a` `e` `d` | add, edit, delete a stage (in the focused pre/post table; Tab switches) |
| `n` | name the channel |
| `v` | volume and delay |
| `x` | routing grid (rows outputs, columns inputs; click or space toggles; preset menu) |
| `m` `b` | mute, bypass |
| `s` `l` | save, load a preset on the board |
| `r` | reset everything (asks first) |
| `u` | undo the last change |
| `p` `o` | phase on/off, other outputs dimmed in the plot |
| `R` | re-read the board (after changes from elsewhere) |
| `q` | quit |

A change goes to the board when you confirm the dialog. If the board
refuses it, the dialog stays open with the reason and nothing changes.

## Files

**Setup files** (`hbdsp export`, `hbdsp import`) hold the whole
configuration (filters, volumes, delays, routing, ramp, bypass) and the
channel names. Import checks that the file fits the board (channels,
stages, pool at the current rate) before writing anything, replaces the
whole configuration, and puts the previous one back if the board refuses a
part or the bus fails.

**REW** (Room EQ Wizard): export the filters with *Export filter settings
as text* and load them with `hbdsp import-rew FILE CH pre|post`. They go
into the channel's free stages in order. Supported: PK, LS/LSC, HS/HSC, LP,
HP, NO; other types are refused with their line number.

Channel names, and in legacy mode the values the board cannot report, are
kept in `~/.config/hbdsp/bus<N>-0x6f.json`.

## Development

```
python3 -m venv .venv && .venv/bin/pip install -e '.[tui,dev]'
.venv/bin/pytest                    # simulated boards, no hardware needed
HBDSP_HW=1 .venv/bin/pytest -m hw   # on a Pi with a DAC8x HD (changes its settings)
```

`hbdsp.fake.FakeBus` models both boards at register level. The filter maths
(`hbdsp.filters`) computes in float32 like the DSP; `tests/vectors` holds
reference coefficients from the DSP's own code.

## License

MIT, see `LICENSE`.

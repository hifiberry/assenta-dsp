"""Biquad coefficients and frequency response, as the DSP computes them.

The Audio EQ Cookbook formulas, computed the way the DSP computes them: in
32-bit float, so every step here is rounded to float32. The curve shown is
the one the DSP plays, including float32 effects at low frequencies and
high rates. tests/vectors holds reference coefficients from the DSP.
"""

import cmath
import math
import struct

_F = struct.Struct("<f")


def _f(x):
    """Round to the nearest float32."""
    return _F.unpack(_F.pack(x))[0]


_PI = _f(math.pi)

# ISO 1/3-octave centres, 20 Hz - 20 kHz.
THIRD_OCTAVE = [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
                1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000, 20000]


def log_grid(n=256, f0=20.0, f1=20000.0):
    """n frequencies, evenly spaced on a log axis from f0 to f1."""
    if n == 1:
        return [f0]
    r = math.log(f1 / f0)
    return [f0 * math.exp(r * k / (n - 1)) for k in range(n)]


def coefficients(ftype, freq, q, gain_db, fs):
    """(b0, b1, b2, a1, a2) for one stage, as the DSP computes them."""
    if ftype == 0 or fs < 1.0:
        return (1.0, 0.0, 0.0, 0.0, 0.0)
    f = _f
    freq, q, gain_db, fs = f(freq), f(q), f(gain_db), f(fs)
    w0 = f(f(f(f(2.0) * _PI) * freq) / fs)
    c = f(math.cos(w0))
    s = f(math.sin(w0))
    alpha = f(s / f(2.0 * q))
    one = 1.0

    if ftype == 1:                                   # HPF
        b0 = f(f(one + c) / 2.0); b1 = f(-f(one + c)); b2 = b0
        a0 = f(one + alpha); a1 = f(-2.0 * c); a2 = f(one - alpha)
    elif ftype == 2:                                 # LPF
        b0 = f(f(one - c) / 2.0); b1 = f(one - c); b2 = b0
        a0 = f(one + alpha); a1 = f(-2.0 * c); a2 = f(one - alpha)
    elif ftype == 3:                                 # PEQ
        A = f(math.pow(10.0, f(gain_db / 40.0)))
        b0 = f(one + f(alpha * A)); b1 = f(-2.0 * c); b2 = f(one - f(alpha * A))
        a0 = f(one + f(alpha / A)); a1 = f(-2.0 * c); a2 = f(one - f(alpha / A))
    elif ftype in (4, 5):                            # LSH, HSH
        A = f(math.pow(10.0, f(gain_db / 40.0)))
        t = f(f(2.0 * f(math.sqrt(A))) * alpha)
        ap1, am1 = f(A + one), f(A - one)
        am1c, ap1c = f(am1 * c), f(ap1 * c)
        if ftype == 4:
            b0 = f(A * f(f(ap1 - am1c) + t))
            b1 = f(f(2.0 * A) * f(am1 - ap1c))
            b2 = f(A * f(f(ap1 - am1c) - t))
            a0 = f(f(ap1 + am1c) + t)
            a1 = f(-2.0 * f(am1 + ap1c))
            a2 = f(f(ap1 + am1c) - t)
        else:
            b0 = f(A * f(f(ap1 + am1c) + t))
            b1 = f(f(-2.0 * A) * f(am1 + ap1c))
            b2 = f(A * f(f(ap1 + am1c) - t))
            a0 = f(f(ap1 - am1c) + t)
            a1 = f(2.0 * f(am1 - ap1c))
            a2 = f(f(ap1 - am1c) - t)
    elif ftype == 6:                                 # BPF
        b0 = alpha; b1 = 0.0; b2 = f(-alpha)
        a0 = f(one + alpha); a1 = f(-2.0 * c); a2 = f(one - alpha)
    elif ftype == 7:                                 # NCH
        b0 = 1.0; b1 = f(-2.0 * c); b2 = 1.0
        a0 = f(one + alpha); a1 = f(-2.0 * c); a2 = f(one - alpha)
    elif ftype == 8:                                 # APF
        b0 = f(one - alpha); b1 = f(-2.0 * c); b2 = f(one + alpha)
        a0 = f(one + alpha); a1 = f(-2.0 * c); a2 = f(one - alpha)
    else:
        return (1.0, 0.0, 0.0, 0.0, 0.0)

    inv = f(1.0 / a0)
    return (f(b0 * inv), f(b1 * inv), f(b2 * inv), f(a1 * inv), f(a2 * inv))


def response_coef(coefs, fs, freqs):
    """Magnitude (dB) and phase (degrees) of a cascade of (b0, b1, b2, a1, a2)."""
    mag, ph = [], []
    for fr in freqs:
        z1 = cmath.exp(-1j * 2.0 * math.pi * fr / fs)
        z2 = z1 * z1
        h = 1.0 + 0j
        for b0, b1, b2, a1, a2 in coefs:
            h *= (b0 + b1 * z1 + b2 * z2) / (1.0 + a1 * z1 + a2 * z2)
        m = abs(h)
        mag.append(20.0 * math.log10(m) if m > 0 else -300.0)
        ph.append(math.degrees(cmath.phase(h)) if m > 0 else 0.0)
    return mag, ph


def response(stages, fs, freqs):
    """Magnitude (dB) and phase (degrees) of stages [(type, freq, q, gain_db), ...]."""
    coefs = [coefficients(t, f, q, g, fs) for t, f, q, g in stages if t != 0]
    if not coefs:
        return [0.0] * len(freqs), [0.0] * len(freqs)
    return response_coef(coefs, fs, freqs)

# Filter test vectors

`vectors.json` holds biquad coefficients computed by the DSP's own C code
for every filter type at 3 frequencies, 3 Q values, 3 gains and 3 sample
rates (648 entries). `tests/test_filters.py` checks `hbdsp.filters`
against them: coefficients within 1e-6, the response within 0.05 dB for
filters at 1 kHz and up and within 0.35 dB everywhere above -60 dB.

"""A small SVG writer for frequency responses: log-f axis, dB (and phase)."""

import math
from xml.sax.saxutils import escape

_COLORS = ["#2a6fdb", "#d9822b", "#2f9e44", "#c92a2a", "#7048e8", "#0c8599", "#e8590c", "#5c5f66"]
W, H, L, R, T, B = 900, 420, 60, 60, 20, 40


def _x(f):
    return L + (W - L - R) * math.log10(f / 20.0) / 3.0


def write_response(path, freqs, series, phase=False):
    """series: [(label, mag_db, phase_deg)], drawn over freqs (20 Hz-20 kHz)."""
    mags = [m for _, mag, _ in series for m in mag if m > -200]
    top = max(6.0, math.ceil((max(mags) if mags else 0) / 6.0) * 6.0)
    bot = min(-12.0, math.floor((min(mags) if mags else 0) / 6.0) * 6.0)
    bot = max(bot, top - 72.0)

    def y(db):
        db = min(top, max(bot, db))
        return T + (H - T - B) * (top - db) / (top - bot)

    def yp(deg):
        return T + (H - T - B) * (180.0 - deg) / 360.0

    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" font-family="sans-serif" '
           'font-size="11">' % (W, H), '<rect width="100%" height="100%" fill="white"/>']
    for f in (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000):
        out.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#e6e6e6"/>' % (_x(f), T, _x(f), H - B))
        out.append('<text x="%.1f" y="%d" text-anchor="middle" fill="#555">%s</text>'
                   % (_x(f), H - B + 16, "%gk" % (f / 1000) if f >= 1000 else f))
    db = bot
    while db <= top:
        out.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s"/>'
                   % (L, y(db), W - R, y(db), "#bbb" if db == 0 else "#e6e6e6"))
        out.append('<text x="%d" y="%.1f" text-anchor="end" fill="#555">%g</text>' % (L - 6, y(db) + 4, db))
        db += 6
    out.append('<text x="%d" y="%d" fill="#555">dB</text>' % (L - 30, T + 4))
    out.append('<text x="%d" y="%d" text-anchor="middle" fill="#555">Hz</text>' % ((W + L - R) // 2, H - 4))
    if phase:
        for deg in (-180, -90, 0, 90, 180):
            out.append('<text x="%d" y="%.1f" fill="#888">%d°</text>' % (W - R + 6, yp(deg) + 4, deg))
    for k, (label, mag, ph) in enumerate(series):
        c = _COLORS[k % len(_COLORS)]
        pts = " ".join("%.1f,%.1f" % (_x(f), y(m)) for f, m in zip(freqs, mag))
        out.append('<polyline fill="none" stroke="%s" stroke-width="2" points="%s"/>' % (c, pts))
        if phase:
            pts = " ".join("%.1f,%.1f" % (_x(f), yp(p)) for f, p in zip(freqs, ph))
            out.append('<polyline fill="none" stroke="%s" stroke-width="1" stroke-dasharray="4 3" '
                       'points="%s"/>' % (c, pts))
        out.append('<text x="%d" y="%d" fill="%s">%s</text>' % (L + 8, T + 14 + 14 * k, c, escape(label)))
    out.append("</svg>")
    with open(path, "w") as fh:
        fh.write("\n".join(out) + "\n")

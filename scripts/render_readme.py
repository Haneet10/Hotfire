"""Render the README hero (assets/hero-{dark,light}.svg) from a simulated fire.

    python scripts/render_readme.py

The figure is drawn from the real pipeline output: simulated stand -> raw
serial bytes -> decoder -> analysis, so it doubles as a visual regression
check. Pure SVG, no plotting library.
"""

from __future__ import annotations

import sys
from html import escape
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hotfire.analysis import analyze  # noqa: E402
from hotfire.capture import from_wire  # noqa: E402
from hotfire.interlock import State  # noqa: E402
from hotfire.simulate import SimulatedStand  # noqa: E402

W, H = 1200, 560
MONO = "'IBM Plex Mono', 'SFMono-Regular', Menlo, Consolas, monospace"
SANS = "'Inter', 'Helvetica Neue', Helvetica, Arial, sans-serif"

THEMES = {
    "dark": {
        "bg": "#12100e",
        "frame": "#2b2723",
        "grid": "#1e1b18",
        "ink": "#ece5da",
        "muted": "#8b8278",
        "faint": "#5a534c",
        "accent": "#ff6b1a",
        "fill": "#ff6b1a",
        "fill_op": "0.10",
        "temp": "#c9ad7a",
        "state": ["#2b2723", "#6b5a3a", "#a8742c", "#ff6b1a", "#7a2e2e"],
    },
    "light": {
        "bg": "#f5f0e7",
        "frame": "#d9cfbf",
        "grid": "#e8e0d2",
        "ink": "#1d1a16",
        "muted": "#6f665b",
        "faint": "#a39887",
        "accent": "#d4480f",
        "fill": "#d4480f",
        "fill_op": "0.09",
        "temp": "#8a6a2f",
        "state": ["#e3dacb", "#cdb88e", "#d29a4a", "#d4480f", "#a33b3b"],
    },
}


def text(
    x: float,
    y: float,
    s: str,
    *,
    size: int = 13,
    fill: str,
    family: str = MONO,
    anchor: str = "start",
    weight: int = 400,
    spacing: float = 0.0,
) -> str:
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-family="{family}" font-size="{size}" '
        f'font-weight="{weight}" fill="{fill}" text-anchor="{anchor}" '
        f'letter-spacing="{spacing}" style="font-variant-numeric: tabular-nums">{escape(s)}</text>'
    )


def render(theme: str) -> str:
    c = THEMES[theme]
    wire, truth = SimulatedStand().run()
    rec = from_wire(wire)
    rep = analyze(rec, propellant_mass=truth.burn.motor.propellant_mass)
    fire_t = rec.fire_time() or 0.0
    thrust = rec.thrust - rep.baseline

    # ---- main plot geometry -------------------------------------------------
    px0, px1, py0, py1 = 88, 860, 128, 408
    t_lo, t_hi = fire_t - 0.5, rep.t_end + 1.5
    f_hi = 160.0
    temp_lo, temp_hi = 0.0, 100.0

    def X(t: float) -> float:
        return px0 + (t - t_lo) / (t_hi - t_lo) * (px1 - px0)

    def Y(f: float) -> float:
        return py1 - f / f_hi * (py1 - py0)

    def YT(v: float) -> float:
        return py1 - (v - temp_lo) / (temp_hi - temp_lo) * (py1 - py0)

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'role="img" aria-label="Hotfire static-fire report: {rep.designation}, '
        f'{rep.total_impulse:.0f} newton-seconds">',
        f'<rect width="{W}" height="{H}" fill="{c["bg"]}"/>',
        f'<rect x="24.5" y="24.5" width="{W - 49}" height="{H - 49}" fill="none" '
        f'stroke="{c["frame"]}"/>',
    ]
    # Title block, like a test-cell data sheet.
    out.append(text(56, 72, "HOTFIRE", size=26, fill=c["ink"], family=SANS, weight=700, spacing=4))
    out.append(
        text(218, 72, "static fire  /  thrust vs time, T = relay close", size=14, fill=c["muted"])
    )
    out.append(
        text(
            W - 56,
            64,
            "SIMULATED STAND  ·  80 SPS  ·  HX711 + MAX31855",
            size=11,
            fill=c["faint"],
            anchor="end",
            spacing=1,
        )
    )
    out.append(
        text(
            W - 56,
            82,
            truth.burn.motor.name.upper(),
            size=11,
            fill=c["faint"],
            anchor="end",
            spacing=1,
        )
    )
    out.append(f'<line x1="56" y1="98" x2="{W - 56}" y2="98" stroke="{c["frame"]}"/>')

    # Grid and axes.
    for f in range(0, int(f_hi) + 1, 40):
        y = Y(f)
        out.append(f'<line x1="{px0}" y1="{y:.1f}" x2="{px1}" y2="{y:.1f}" stroke="{c["grid"]}"/>')
        out.append(text(px0 - 12, y + 4, f"{f}", size=11, fill=c["muted"], anchor="end"))
    for v in range(0, 101, 25):
        out.append(text(px1 + 12, YT(v) + 4, f"{v}", size=11, fill=c["temp"]))
    t0 = np.ceil((t_lo - fire_t) * 2) / 2
    for tt in np.arange(t0, t_hi - fire_t + 1e-9, 0.5):
        x = X(fire_t + tt)
        out.append(f'<line x1="{x:.1f}" y1="{py0}" x2="{x:.1f}" y2="{py1}" stroke="{c["grid"]}"/>')
        out.append(text(x, py1 + 22, f"T{tt:+.1f}", size=11, fill=c["muted"], anchor="middle"))
    out.append(text(px0 - 12, py0 - 16, "N", size=11, fill=c["muted"], anchor="end"))
    out.append(text(px1 + 12, py0 - 16, "°C case", size=11, fill=c["temp"]))
    out.append(f'<line x1="{px0}" y1="{py1}" x2="{px1}" y2="{py1}" stroke="{c["faint"]}"/>')

    # Burn window, threshold and impulse area.
    xs, xe = X(rep.t_start), X(rep.t_end)
    lvl = 0.05 * rep.peak_thrust
    out.append(
        f'<line x1="{px0}" y1="{Y(lvl):.1f}" x2="{px1}" y2="{Y(lvl):.1f}" stroke="{c["faint"]}" '
        f'stroke-dasharray="2 4"/>'
    )
    out.append(text(px1 - 4, Y(lvl) - 6, "5 % of peak", size=10, fill=c["faint"], anchor="end"))
    sel = (rec.t >= rep.t_start) & (rec.t <= rep.t_end)
    pts = [(X(rep.t_start), Y(0))]
    pts += [(X(t), Y(max(f, 0))) for t, f in zip(rec.t[sel], thrust[sel], strict=True)]
    pts += [(X(rep.t_end), Y(0))]
    area = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    out.append(f'<polygon points="{area}" fill="{c["fill"]}" fill-opacity="{c["fill_op"]}"/>')
    for x in (xs, xe):
        out.append(
            f'<line x1="{x:.1f}" y1="{py0}" x2="{x:.1f}" y2="{py1}" stroke="{c["accent"]}" '
            f'stroke-opacity="0.45" stroke-dasharray="1 3"/>'
        )

    # Case temperature (secondary axis) and thrust trace.
    vis = (rec.t >= t_lo) & (rec.t <= t_hi)
    # MAX31855 readings are 0.25 °C steps at 10 Hz; a 0.5 s moving average
    # shows the trend without drawing the quantisation staircase.
    temp_s = np.convolve(rec.temp, np.ones(40) / 40, mode="same")
    tv = vis & (rec.t > rec.t[0] + 0.5) & (rec.t < rec.t[-1] - 0.5)
    temp_pts = " ".join(
        f"{X(t):.1f},{YT(v):.1f}" for t, v in zip(rec.t[tv][::4], temp_s[tv][::4], strict=True)
    )
    out.append(
        f'<polyline points="{temp_pts}" fill="none" stroke="{c["temp"]}" stroke-width="1.3" '
        f'stroke-opacity="0.8" stroke-dasharray="6 5" stroke-linecap="round"/>'
    )
    thrust_pts = " ".join(
        f"{X(t):.1f},{Y(max(f, -2)):.1f}" for t, f in zip(rec.t[vis], thrust[vis], strict=True)
    )
    out.append(
        f'<polyline points="{thrust_pts}" fill="none" stroke="{c["accent"]}" '
        f'stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>'
    )

    # Peak marker.
    ip = int(np.argmax(np.where(vis, thrust, -1)))
    xp, yp = X(rec.t[ip]), Y(thrust[ip])
    out.append(
        f'<circle cx="{xp:.1f}" cy="{yp:.1f}" r="3.5" fill="{c["bg"]}" stroke="{c["accent"]}" stroke-width="2"/>'
    )
    out.append(
        text(xp, yp - 12, f"peak {rep.peak_thrust:.1f} N", size=11, fill=c["ink"], anchor="middle")
    )
    out.append(
        text(
            (xs + xe) / 2,
            py1 - 18,
            f"I = {rep.total_impulse:.1f} N·s",
            size=12,
            fill=c["accent"],
            anchor="middle",
            weight=600,
        )
    )

    # ---- readout column -----------------------------------------------------
    rx = 912
    out.append(f'<line x1="{rx - 20}" y1="118" x2="{rx - 20}" y2="420" stroke="{c["frame"]}"/>')
    out.append(text(rx, 136, "DESIGNATION", size=10, fill=c["muted"], spacing=2))
    out.append(text(rx, 182, rep.designation, size=46, fill=c["accent"], family=SANS, weight=700))
    out.append(
        text(
            rx,
            204,
            f"{rep.motor_class.percent:.0f} % into the {rep.motor_class.letter} class",
            size=11,
            fill=c["muted"],
        )
    )
    rows = [
        ("Total impulse", f"{rep.total_impulse:.1f}", "N·s"),
        ("Average thrust", f"{rep.average_thrust:.1f}", "N"),
        ("Peak thrust", f"{rep.peak_thrust:.1f}", "N"),
        ("Burn time", f"{rep.burn_time:.3f}", "s"),
        ("Specific impulse", f"{rep.specific_impulse or 0:.1f}", "s"),
        ("Ignition delay", f"{(rep.ignition_delay or 0) * 1000:.0f}", "ms"),
    ]
    y = 240
    for label, val, unit in rows:
        out.append(text(rx, y, label, size=12, fill=c["muted"]))
        out.append(text(W - 92, y, val, size=13, fill=c["ink"], anchor="end", weight=600))
        out.append(text(W - 84, y, unit, size=11, fill=c["muted"]))
        out.append(
            f'<line x1="{rx}" y1="{y + 10}" x2="{W - 56}" y2="{y + 10}" stroke="{c["grid"]}"/>'
        )
        y += 30

    # ---- interlock timeline strip --------------------------------------------
    sy, sh = 462, 14
    sx0, sx1 = 88, W - 56
    T0, T1 = float(rec.t[0]), float(rec.t[-1])

    def SX(t: float) -> float:
        return sx0 + (t - T0) / (T1 - T0) * (sx1 - sx0)

    out.append(text(56, sy - 14, "INTERLOCK", size=10, fill=c["muted"], spacing=2))
    states = rec.state
    i = 0
    labels = {
        State.SAFE: "SAFE",
        State.ARMED: "ARMED",
        State.COUNTDOWN: "COUNTDOWN",
        State.FIRING: "FIRE",
        State.LOCKOUT: "LOCKOUT",
    }
    while i < len(states):
        j = i
        while j + 1 < len(states) and states[j + 1] == states[i]:
            j += 1
        a, b = SX(rec.t[i]), SX(rec.t[min(j + 1, len(states) - 1)])
        st = State(int(states[i]))
        out.append(
            f'<rect x="{a:.1f}" y="{sy}" width="{max(b - a, 1):.1f}" height="{sh}" '
            f'fill="{c["state"][int(st)]}"/>'
        )
        if b - a > 46:
            ink = c["bg"] if st in (State.FIRING, State.COUNTDOWN) else c["muted"]
            out.append(
                text(
                    (a + b) / 2,
                    sy + 10.5,
                    labels[st],
                    size=9,
                    fill=ink,
                    anchor="middle",
                    spacing=1.5,
                )
            )
        i = j + 1
    for t in range(int(T0), int(T1) + 1, 2):
        out.append(text(SX(t), sy + sh + 18, f"{t} s", size=10, fill=c["faint"], anchor="middle"))
    # Zoom bracket showing which part of the session the main plot covers.
    za, zb = SX(t_lo), SX(t_hi)
    out.append(
        f'<path d="M{za:.1f},{sy - 5} V{sy - 9} H{zb:.1f} V{sy - 5}" fill="none" stroke="{c["accent"]}" stroke-opacity="0.6"/>'
    )
    out.append(
        text(
            56,
            H - 44,
            "Generated from the full pipeline: simulated ESP32 frames -> COBS/CRC decoder -> "
            "NFPA 1125 burn analysis",
            size=10,
            fill=c["faint"],
        )
    )
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main() -> None:
    (ROOT / "assets").mkdir(exist_ok=True)
    for theme in THEMES:
        path = ROOT / "assets" / f"hero-{theme}.svg"
        path.write_text(render(theme))
        print(f"wrote {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

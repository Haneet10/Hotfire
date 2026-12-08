"""``hotfire`` command line: simulate, decode and analyse static fires."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from . import __version__
from .analysis import BurnReport, analyze
from .ballistics import G0, PRESETS, BurnResult, Motor, simulate_burn
from .capture import TestRecord, load, write_csv
from .simulate import HostScript, SimulatedStand

BLOCKS = " ▁▂▃▄▅▆▇█"


def _style(code: str) -> str:
    return code if sys.stdout.isatty() and not os.environ.get("NO_COLOR") else ""


def bold(s: str) -> str:
    return f"{_style(chr(27) + '[1m')}{s}{_style(chr(27) + '[0m')}"


def accent(s: str) -> str:
    return f"{_style(chr(27) + '[38;5;208m')}{s}{_style(chr(27) + '[0m')}"


def dim(s: str) -> str:
    return f"{_style(chr(27) + '[2m')}{s}{_style(chr(27) + '[0m')}"


def sparkline(t: np.ndarray, f: np.ndarray, width: int = 56) -> str:
    """Render a thrust trace as a one-line bar chart, peak-normalised."""
    if len(t) < 2 or f.max() <= 0:
        return ""
    grid = np.linspace(t[0], t[-1], width)
    vals = np.interp(grid, t, np.maximum(f, 0.0)) / f.max()
    return "".join(BLOCKS[round(v * (len(BLOCKS) - 1))] for v in vals)


def _row(label: str, value: str, note: str = "") -> str:
    return f"  {label:<18}{bold(value):>12}  {dim(note)}".rstrip()


def print_report(rep: BurnReport, record: TestRecord, title: str) -> None:
    mc = rep.motor_class
    print()
    print(f"  {accent('HOTFIRE')}  {title}")
    print(f"  {dim('-' * 60)}")
    window = (record.t >= rep.t_start - 0.15) & (record.t <= rep.t_end + 0.25)
    print(f"  {accent(sparkline(record.t[window], record.thrust[window] - rep.baseline))}")
    print(
        f"  {dim(f'{rep.t_start:.2f} s'):<20}"
        f"{dim('thrust vs time (5 % window)'):^20}{dim(f'{rep.t_end:.2f} s'):>18}"
    )
    print()
    print(_row("Designation", rep.designation, f"{mc.percent:.0f} % into the {mc.letter} class"))
    print(_row("Total impulse", f"{rep.total_impulse:.1f} N·s"))
    print(_row("Average thrust", f"{rep.average_thrust:.1f} N"))
    print(_row("Peak thrust", f"{rep.peak_thrust:.1f} N", f"{rep.time_to_peak:.2f} s after start"))
    print(_row("Burn time", f"{rep.burn_time:.3f} s", "5 % of peak to 5 % of peak"))
    if rep.specific_impulse is not None:
        print(_row("Specific impulse", f"{rep.specific_impulse:.1f} s"))
    if rep.ignition_delay is not None:
        print(_row("Ignition delay", f"{rep.ignition_delay * 1000:.0f} ms", "relay close to 5 %"))
    if rep.peak_temp is not None:
        print(_row("Peak case temp", f"{rep.peak_temp:.1f} °C"))
    print(
        _row(
            "Noise floor",
            f"{rep.noise_rms:.3f} N",
            f"rms, baseline {(rep.baseline if abs(rep.baseline) >= 5e-4 else 0.0):+.3f} N",
        )
    )
    rate = record.sample_rate
    extra = []
    if record.decode_errors:
        extra.append(f"{record.decode_errors} corrupt frames")
    if record.dropped_samples:
        extra.append(f"{record.dropped_samples} dropped")
    print(
        _row(
            "Samples",
            f"{len(record.t)}",
            f"{rate:.1f} Hz" + (", " if extra else "") + ", ".join(extra),
        )
    )
    if not record.calibrated:
        print(f"  {accent('note')}: no HELLO frame in this capture, so thrust is in raw counts")
    if record.events:
        print()
        print(f"  {dim('Interlock')}")
        for ev in record.events:
            print(f"  {dim(f'{ev.t_s:7.3f} s')}  {ev.describe()}")
    print()


def _motor(args: argparse.Namespace) -> Motor:
    motor = PRESETS[args.preset]()
    if args.throat is not None:
        motor = motor.with_throat(args.throat / 1000.0)
    return motor


def cmd_motor(args: argparse.Namespace) -> int:
    motor = _motor(args)
    burn: BurnResult = simulate_burn(motor)
    g, n = motor.grain, motor.nozzle
    imp = burn.total_impulse
    print()
    print(f"  {accent('HOTFIRE')}  motor prediction: {motor.name}")
    print(f"  {dim('-' * 60)}")
    print(f"  {accent(sparkline(burn.t, burn.thrust))}")
    print()
    print(_row("Propellant", motor.propellant.name.split(" ")[0], motor.propellant.name))
    print(
        _row(
            "Grain",
            f"{g.segments} x BATES",
            f"{g.outer_d * 1e3:.1f} OD, {g.core_d * 1e3:.1f} core, {g.length * 1e3:.0f} mm",
        )
    )
    print(_row("Propellant mass", f"{motor.propellant_mass * 1e3:.0f} g"))
    print(
        _row(
            "Nozzle",
            f"{n.throat_d * 1e3:.1f} mm",
            f"throat, expansion ratio {n.expansion_ratio:.2f}",
        )
    )
    print(_row("Initial Kn", f"{motor.kn_initial:.0f}", f"max {burn.kn.max():.0f}"))
    print(
        _row(
            "Peak pressure",
            f"{burn.peak_pressure / 1e6:.2f} MPa",
            f"{burn.peak_pressure / 6894.76:.0f} psi",
        )
    )
    print(_row("c*", f"{motor.propellant.c_star:.0f} m/s", "delivered"))
    print(_row("Total impulse", f"{imp:.1f} N·s"))
    print(_row("Peak thrust", f"{burn.peak_thrust:.1f} N"))
    print(_row("Burn time", f"{burn.burnout_time:.2f} s", "web burnout"))
    print(_row("Specific impulse", f"{imp / (motor.propellant_mass * G0):.1f} s"))
    print()
    if burn.peak_pressure > 7.0e6:
        print(f"  {accent('warning')}: peak pressure above 7 MPa; check the casing rating.\n")
    return 0


def cmd_sim(args: argparse.Namespace) -> int:
    stand = SimulatedStand(motor=_motor(args), seed=args.seed, script=HostScript())
    wire, truth = stand.run()
    out = Path(args.output)
    out.write_bytes(wire)
    record = load(out)
    if args.csv:
        write_csv(record, Path(args.csv))
    rep = analyze(record, propellant_mass=truth.burn.motor.propellant_mass)
    print_report(rep, record, f"simulated static fire, {stand.motor.name}")
    print(f"  {dim('wrote')} {out} ({len(wire):,} bytes of raw serial)")
    if args.csv:
        print(f"  {dim('wrote')} {args.csv}")
    print(f"  {dim('truth')}  {truth.burn.total_impulse:.1f} N·s from the ballistics model\n")
    return 0


def cmd_decode(args: argparse.Namespace) -> int:
    src = Path(args.capture)
    record = load(src)
    dst = Path(args.output) if args.output else src.with_suffix(".csv")
    write_csv(record, dst)
    print(f"  decoded {len(record.t)} samples, {len(record.events)} events -> {dst}")
    if record.decode_errors:
        print(f"  {accent('note')}: skipped {record.decode_errors} corrupt frames")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    path = Path(args.file)
    record = load(path)
    mass = args.prop_mass / 1000.0 if args.prop_mass else None
    rep = analyze(record, propellant_mass=mass, threshold=args.threshold / 100.0)
    print_report(rep, record, path.name)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="hotfire",
        description="Rocket-motor test-stand DAQ: simulate, decode and analyse static fires.",
    )
    p.add_argument("--version", action="version", version=f"hotfire {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def motor_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--preset", default="knsb-38-2g", choices=sorted(PRESETS))
        sp.add_argument("--throat", type=float, metavar="MM", help="override throat diameter (mm)")

    sp = sub.add_parser("motor", help="predict a motor's thrust curve from its geometry")
    motor_args(sp)
    sp.set_defaults(func=cmd_motor)

    sp = sub.add_parser("sim", help="run a simulated static fire and save the raw serial capture")
    motor_args(sp)
    sp.add_argument("-o", "--output", default="hotfire-sim.bin", help="raw capture (.bin)")
    sp.add_argument("--csv", help="also write calibrated CSV")
    sp.add_argument("--seed", type=int, default=7, help="noise seed (default 7)")
    sp.set_defaults(func=cmd_sim)

    sp = sub.add_parser("decode", help="convert a raw serial capture to calibrated CSV")
    sp.add_argument("capture")
    sp.add_argument("-o", "--output")
    sp.set_defaults(func=cmd_decode)

    sp = sub.add_parser("analyze", help="impulse, burn time and motor class of a test")
    sp.add_argument("file", help=".bin raw capture or .csv export")
    sp.add_argument(
        "--prop-mass", type=float, metavar="G", help="propellant mass in grams (for Isp)"
    )
    sp.add_argument(
        "--threshold",
        type=float,
        default=5.0,
        metavar="PCT",
        help="burn threshold, %% of peak (default 5)",
    )
    sp.set_defaults(func=cmd_analyze)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError) as exc:
        print(f"hotfire: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

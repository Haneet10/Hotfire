"""``hotfire`` command line: simulate, decode and analyse static fires."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from . import __version__
from .analysis import BurnReport, analyze
from .ballistics import G0, PRESETS, BurnResult, Motor, simulate_burn
from .bench import Bench, LiveSimLink
from .capture import TestRecord, load, write_csv
from .interlock import State
from .link import BAUD, Link, PortInfo, SerialLink, SimLink, auto_port, list_ports
from .record import LiveStatus, record
from .report import MAX_POINTS, Comparison, Prediction, compare, eng_from_record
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


def print_comparison(cmp: Comparison, motor: Motor) -> None:
    p = cmp.prediction
    print(f"  {dim('Measured vs predicted')}  {dim(motor.name)}")

    def line(label: str, meas: float, pred: float, unit: str, digits: int = 1) -> None:
        delta = 100.0 * (meas / pred - 1.0)
        print(
            f"  {label:<18}{bold(f'{meas:.{digits}f}'):>10}  {dim('vs')} "
            f"{pred:>8.{digits}f} {unit:<4}"
            f"{accent(f'{delta:+6.1f} %') if abs(delta) >= 5 else dim(f'{delta:+6.1f} %')}"
        )

    rep_i = p.total_impulse * cmp.impulse_ratio
    line("Total impulse", rep_i, p.total_impulse, "N·s")
    line("Average thrust", p.average_thrust * cmp.average_ratio, p.average_thrust, "N")
    line("Peak thrust", p.peak_thrust * cmp.peak_ratio, p.peak_thrust, "N")
    line("Burn time", p.burn_time * cmp.burn_time_ratio, p.burn_time, "s", 3)
    print(
        _row(
            "Curve deviation",
            f"{100 * cmp.nrmse:.1f} %",
            f"rms of average thrust, model shifted {cmp.lag * 1000:+.0f} ms to fit",
        )
    )
    print()


def cmd_report(args: argparse.Namespace) -> int:
    path = Path(args.file)
    record = load(path)
    motor = None if args.no_model else _motor(args)
    if args.prop_mass:
        mass: float | None = args.prop_mass / 1000.0
    else:
        mass = motor.propellant_mass if motor else None
    rep = analyze(record, propellant_mass=mass)
    print_report(rep, record, path.name)
    if motor is not None:
        burn = simulate_burn(motor)
        print_comparison(compare(record, rep, Prediction.from_curve(burn.t, burn.thrust)), motor)
    eng = eng_from_record(
        record,
        rep,
        motor=motor,
        propellant_kg=mass,
        name=args.name,
        max_points=args.points,
        source=path.name,
    )
    out = Path(args.eng) if args.eng else path.with_suffix(".eng")
    out.write_text(eng.text())
    err = 100.0 * (eng.total_impulse / rep.total_impulse - 1.0)
    print(
        f"  {dim('wrote')} {out}  {eng.name}, {len(eng.t)} points, "
        f"{eng.total_impulse:.1f} N·s ({err:+.2f} % vs the full record)"
    )
    print(f"  {dim('load it in OpenRocket: Preferences > Thrust curves, add the folder')}\n")
    return 0


def cmd_ports(args: argparse.Namespace) -> int:
    ports = list_ports()
    if not ports:
        print("  no serial ports found. Plug in the stand (a data-capable USB cable helps).")
        return 1
    print()
    for p in ports:
        mark = accent("●") if p.bridge else dim("○")
        print(f"  {mark} {bold(p.device):<24} {dim(p.label())}")
    print()
    try:
        print(f"  {dim('auto-detect picks')} {auto_port(ports).device}\n")
    except ValueError as exc:
        print(f"  {dim(str(exc))}\n")
    return 0


def _open_link(args: argparse.Namespace) -> tuple[Link, dict[str, object]]:
    """The serial port named or auto-detected, or the simulator with --sim."""
    if getattr(args, "sim", False):
        stand = SimulatedStand(motor=_motor(args), seed=args.seed, script=HostScript())
        link = SimLink(stand, speed=args.speed)
        return link, {"kind": "simulator", "motor": stand.motor.name, "speed": args.speed}
    port: PortInfo
    if args.port:
        known = {p.device: p for p in list_ports()}
        port = known.get(args.port, PortInfo(args.port))
    else:
        port = auto_port(list_ports())
    serial_link = SerialLink(port, args.baud)
    source: dict[str, object] = {
        "kind": "serial",
        "port": port.device,
        "device": port.label(),
        "baud": args.baud,
    }
    return serial_link, source


STATE_STYLE = {
    State.SAFE: dim,
    State.ARMED: accent,
    State.COUNTDOWN: accent,
    State.FIRING: accent,
    State.LOCKOUT: bold,
}


def status_line(st: LiveStatus) -> str:
    """One calm line of live readings (updated a few times a second)."""
    shown = None if st.thrust_n is None else (st.thrust_n if abs(st.thrust_n) >= 0.05 else 0.0)
    thrust = f"{shown:8.1f} N" if shown is not None else "      -- N"
    temp = f"{st.temp_c:6.1f} °C" if st.temp_c is not None else "   -- °C"
    state = STATE_STYLE[st.state](f"{st.state.name:<9}")
    health = f"{st.rate_hz:4.0f} Hz"
    if st.errors or st.dropped:
        health += f"  {st.errors} bad / {st.dropped} lost"
    if st.reconnects:
        health += f"  {st.reconnects} reconnects"
    return (
        f"  {dim(f'{st.elapsed_s:6.1f} s')}  {state} {bold(thrust)}  "
        f"{dim('peak')} {st.peak_n:6.1f} N  {temp}  {dim(health)}"
    )


def cmd_record(args: argparse.Namespace) -> int:
    link, source = _open_link(args)
    tty = sys.stdout.isatty()
    print(f"\n  {accent('HOTFIRE')}  recording from {link.name}")
    print(f"  {dim('Ctrl+C stops and saves. Raw bytes are flushed to disk 4 times a second.')}\n")

    def show(st: LiveStatus) -> None:
        if tty:
            print("\r" + status_line(st) + "\033[K", end="", flush=True)

    duration = args.duration
    until = None
    if isinstance(link, SimLink) and duration is None:
        sim = link
        until = lambda: sim.done  # noqa: E731
    result = record(
        link, Path(args.out), source, name=args.name, duration=duration, until=until, on_status=show
    )
    if tty:
        print()
    meta = result.meta
    ln = meta["link"]
    print(f"\n  {dim('saved')}  {result.folder}/")
    print(f"  {dim('raw.bin')}  {ln['bytes']:,} bytes, {ln['frames']:,} frames", end="")
    extra = [
        f"{ln['decode_errors']} corrupt" if ln["decode_errors"] else "",
        f"{ln['dropped_frames']} lost" if ln["dropped_frames"] else "",
        f"{ln['reconnects']} reconnects" if ln["reconnects"] else "",
    ]
    extra = [e for e in extra if e]
    print(f" ({', '.join(extra)})" if extra else "")
    if "csv" in meta["files"]:
        print(f"  {dim('data.csv')} {meta['samples']:,} samples")
    burn = meta.get("burn")
    if burn:
        print(
            f"  {dim('burn')}     {bold(burn['designation'])}  "
            f"{burn['total_impulse_Ns']:.1f} N·s, {burn['burn_time_s']:.2f} s"
        )
        print(f"  {dim('next')}     hotfire analyze {result.folder / 'raw.bin'}")
    elif "note" in meta:
        print(f"  {accent('note')}: {meta['note']}")
    else:
        print(f"  {dim('no burn in this capture (dry run)')}")
    print()
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    from .calibration import run_wizard

    ask: Callable[[str], str] = input
    link: Link
    if args.sim:
        # The interactive simulated stand: "hanging the mass" puts it on the virtual plate.
        live = LiveSimLink(Bench(motor=_motor(args)))
        link = live
        steps = iter([0.0, args.mass * G0, None])

        def sim_ask(prompt: str) -> str:
            load = next(steps, None)
            if load is not None:
                live.bench.set_load(load)
            return input(prompt)

        ask = sim_ask

    else:
        link, _ = _open_link(args)
    print(f"\n  {accent('HOTFIRE')}  load-cell calibration on {link.name}\n")
    try:
        cal = run_wizard(link, args.mass, seconds=args.seconds, ask=ask)
    except RuntimeError as exc:
        print(f"hotfire: error: {exc}", file=sys.stderr)
        return 2
    finally:
        link.close()
    print()
    return 0 if cal is not None else 1


def cmd_serve(args: argparse.Namespace) -> int:
    import asyncio

    from .serve import DASHBOARD_URL, Bridge, run_bridge

    link: Link
    if args.sim:
        link = LiveSimLink(Bench(motor=_motor(args), seed=args.seed))
        kind = "simulator"
    else:
        link, _ = _open_link(args)
        kind = "serial"
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(
            f"  {accent('warning')}: listening on {args.host}; anyone who can reach this "
            "machine can watch, and the controller can fire. Use only on a closed range network."
        )

    def log(msg: str) -> None:
        print(f"  {dim(msg)}", flush=True)

    bridge = Bridge(link, kind=kind, allow_origins=args.allow_origin, on_log=log)
    shown = "localhost" if args.host in ("127.0.0.1", "::1") else args.host
    url = f"ws://{shown}:{args.ws_port}"

    def ready(_: object) -> None:
        print(f"\n  {accent('HOTFIRE')}  bridge for {link.name}")
        print(f"  {dim('listening')}  {bold(url)}")
        print(f"  {dim('dashboard')}  {DASHBOARD_URL}?bridge={url}")
        print(
            f"  {dim('Ctrl+C stops. The board disarms by itself if the dashboard goes quiet.')}\n"
        )

    try:
        asyncio.run(run_bridge(bridge, args.host, args.ws_port, ready))
    except KeyboardInterrupt:
        print()
    return 0


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{100.0 * x:+.2f}%"


def cmd_validate(args: argparse.Namespace) -> int:
    from . import validation as v

    print()
    print(f"  {accent('HOTFIRE')}  validation against published data")
    print(f"  {dim('-' * 76)}")
    print(f"  {bold('1  Certified motors fired through the simulated stand')}")
    print(
        "  "
        + dim("published curve -> load cell + HX711 80 SPS -> wire -> decoder -> NFPA reduction")
    )
    print()
    head = f"  {'motor':<30}{'cell':>6}{'measured':>10}{'impulse':>10}{'ΔI curve':>10}"
    head += f"{'ΔI label':>10}{'ΔF label':>10}  "
    print(dim(head + "result"))
    checks = v.certified_checks() if not args.quick else v.certified_checks()[:3]
    for c in checks:
        name = f"{c.motor.maker.split()[0]} {c.motor.designation}"
        verdict = accent("pass") if c.passed else bold("FAIL")
        note = "  class edge" if not c.class_matches and c.on_class_edge else ""
        print(
            f"  {name:<30}{c.cell_kg:>4}kg{c.report.designation:>10}"
            f"{c.report.total_impulse:>8.1f}Ns{_pct(c.impulse_error):>10}"
            f"{_pct(c.label_impulse_error):>10}{_pct(c.average_error):>10}  {verdict}{dim(note)}"
        )
    passed = sum(c.passed for c in checks)
    worst = v.worst([c.impulse_error for c in checks])
    print()
    print(f"  {passed} of {len(checks)} pass   worst impulse error {100 * worst:+.2f} %")
    if args.quick:
        print()
        return 0 if passed == len(checks) else 1

    sv = v.static_fire_validation()
    print()
    print(
        f"  {bold('2  Ballistics model against measured static fires')}  {dim('MIT 4-grain BATES')}"
    )
    print(
        "  "
        + dim(
            f"c* efficiency fitted to test 1 Isp: {sv.c_star_efficiency:.3f}; test 2 is predicted"
        )
    )
    print()
    print(
        dim(f"  {'':<28}{'measured':>10}{'Hotfire':>10}{'error':>9}{'openMotor':>11}{'error':>9}")
    )
    fields = (
        ("Average thrust, N", "average_thrust", "{:.0f}"),
        ("Burn time, s", "burn_time", "{:.2f}"),
        ("Specific impulse, s", "isp", "{:.1f}"),
        ("Peak pressure, MPa", "peak_pressure", "{:.2f}"),
    )
    for p in sv.fitted:
        tag = "fitted" if p.calibration else "predicted"
        print(f"  {bold(p.fire.title)}  {dim(tag)}")
        for label, key, fmt in fields:
            meas = getattr(p.fire.measured, key)
            om = getattr(p.fire.openmotor, key)
            om_s = fmt.format(om) if om is not None else "-"
            om_e = f"{100 * (om / meas - 1):+.1f}%" if om is not None else ""
            print(
                f"    {label:<26}{fmt.format(meas):>10}{fmt.format(getattr(p.model, key)):>10}"
                f"{100 * p.error(key):>+8.1f}%{om_s:>11}{om_e:>9}"
            )
    print()
    print(f"  {dim('Method, sources and limits: docs/validation.md')}\n")
    return 0 if passed == len(checks) else 1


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

    sp = sub.add_parser(
        "report", help="post-fire report: measured vs model, and a RASP .eng thrust curve"
    )
    sp.add_argument("file", help=".bin raw capture or .csv export")
    motor_args(sp)
    sp.add_argument(
        "--no-model", action="store_true", help="skip the comparison (motor is not a preset)"
    )
    sp.add_argument(
        "--prop-mass", type=float, metavar="G", help="propellant mass in grams (default: model's)"
    )
    sp.add_argument("--eng", metavar="PATH", help="where to write the .eng (default: next to FILE)")
    sp.add_argument("--name", help="motor name in the .eng (default Hotfire-<designation>)")
    sp.add_argument(
        "--points",
        type=int,
        default=MAX_POINTS,
        help=f"most curve points in the .eng (default {MAX_POINTS})",
    )
    sp.set_defaults(func=cmd_report)

    sp = sub.add_parser(
        "validate", help="check the stand and the model against published motor data"
    )
    sp.add_argument(
        "--quick", action="store_true", help="three certified motors only, no ballistics runs"
    )
    sp.set_defaults(func=cmd_validate)

    def port_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--port", help="serial port (default: auto-detect the ESP32)")
        sp.add_argument("--baud", type=int, default=BAUD, help=f"default {BAUD}")

    sp = sub.add_parser("ports", help="list serial ports and the one auto-detect would use")
    sp.set_defaults(func=cmd_ports)

    sp = sub.add_parser("record", help="record a test from the stand (or --sim) into a session")
    port_args(sp)
    sp.add_argument("--sim", action="store_true", help="record the simulated stand instead")
    motor_args(sp)
    sp.add_argument("--seed", type=int, default=7, help="simulator noise seed")
    sp.add_argument(
        "--speed", type=float, default=1.0, help="simulator speed, x real time (0 = instant)"
    )
    sp.add_argument("--out", default="sessions", help="folder for sessions (default ./sessions)")
    sp.add_argument("--name", help="label for the session folder, e.g. 'h127-first-light'")
    sp.add_argument("--duration", type=float, metavar="S", help="stop after S seconds")
    sp.set_defaults(func=cmd_record)

    sp = sub.add_parser("calibrate", help="two-point load-cell calibration, stored on the stand")
    port_args(sp)
    sp.add_argument("--mass", type=float, required=True, metavar="KG", help="reference mass (kg)")
    sp.add_argument("--seconds", type=float, default=3.0, help="averaging time per point")
    sp.add_argument("--sim", action="store_true", help="calibrate the interactive simulated stand")
    motor_args(sp)
    sp.set_defaults(func=cmd_calibrate)

    sp = sub.add_parser("serve", help="WebSocket bridge from the stand (or --sim) to the dashboard")
    port_args(sp)
    sp.add_argument("--sim", action="store_true", help="serve the interactive simulated stand")
    motor_args(sp)
    sp.add_argument("--seed", type=int, default=7, help="simulator noise seed")
    sp.add_argument("--ws-port", type=int, default=8765, help="WebSocket port (default 8765)")
    sp.add_argument("--host", default="127.0.0.1", help="listen address (default loopback only)")
    sp.add_argument(
        "--allow-origin",
        action="append",
        default=[],
        metavar="URL",
        help="also accept browsers from this origin (repeatable)",
    )
    sp.set_defaults(func=cmd_serve)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"hotfire: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

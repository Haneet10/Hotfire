# Method and validation

## Burn analysis (`hotfire/analysis.py`)

Definitions follow NFPA 1125 and NAR Standards & Testing practice, which is
also what thrustcurve.org reports:

| Quantity | Definition |
| --- | --- |
| Burn time | first rise through 5 % of peak thrust to last fall through 5 % of peak, linearly interpolated between samples |
| Total impulse | trapezoidal integral of thrust over the burn time, end points included |
| Average thrust | total impulse / burn time |
| Class | A = 1.26–2.50 N·s, each letter doubles (B ≤ 5, …, H ≤ 320, …, O ≤ 40 960) |
| Designation | class letter + rounded average thrust, e.g. `H127` |
| Specific impulse | I / (m_p g0) |

Before integrating, the residual tare is removed: the median of the quiet
samples before the relay closes. The pre-fire standard deviation is reported
as the noise floor, and a "burn" that does not rise ten times above it is
rejected with a clear error.

**Checks** (`tests/test_analysis.py`): a triangular pulse with peak 100 N over
2 s has its 5 % crossings at exactly 0.55 s and 2.45 s and an in-window
impulse of 100 − 2 × 0.125 = 99.75 N·s; class boundaries are tested on both
sides of every edge used; the full pipeline (simulated stand → wire bytes →
decoder → analysis) recovers the model's true impulse within 1 % at 80 SPS,
and within 3 % with 40 bytes of the capture corrupted.

## Internal ballistics (`hotfire/ballistics.py`)

The simulated motor is integrated, not drawn. State: chamber pressure `P_c`
and web regression `x`.

```
d(P_c V)/dt = R T0 (ρ_p A_b r − P_c A_t / c*)      chamber mass balance
dV/dt       = A_b r                                free volume grows as the grain burns
dx/dt       = r = a P_c^n                          Saint-Robert burn rate (piecewise a, n)
F           = η_n C_F(P_c, P_a, ε, k) P_c A_t      ideal thrust coefficient with losses
```

`A_b(x)` is the BATES burning area: N segments with core and both ends
burning, outer surface inhibited. `C_F` uses the isentropic area-Mach
relation for the exit Mach number. RK4 at a fixed 0.1 ms step (the
chamber filling time constant is a few milliseconds).

KNSB properties are Richard Nakka's (nakka-rocketry.net), as also used by
openMotor: ρ = 1.841 g/cm³ (95 % cast density), k = 1.137, M = 39.9 kg/kmol,
T0 = 1600 K, c* efficiency 0.95, and the five-range burn-rate table.

**Checks** (`tests/test_ballistics.py`):

* area-Mach ratio against the NACA 1135 table (M = 2 → 1.6875, M = 3 → 4.2346);
* sonic-exit vacuum C_F for k = 1.4 equals 1.2679;
* at optimum expansion the pressure-thrust term vanishes;
* ideal KNSB c* is within 1 % of Nakka's 909 m/s;
* BATES area and volume against hand calculation;
* mass conservation: the integrated nozzle flow equals the propellant mass within 0.5 %;
* closed form: with C_F held fixed, total impulse equals C_F c* m_p within 0.5 %;
* mid-burn pressure matches the equilibrium `P_c = (ρ_p a c* K_n)^(1/(1−n))` within 3 %.

**Limitations:** lumped (0-D) chamber, no erosive burning, no nozzle
erosion or slag, choked-flow mass flow assumed even near ambient pressure
during the last milliseconds of tail-off. Fine for a realistic test-stand
signal; not a replacement for openMotor when designing a motor.

## Post-fire report (`hotfire/report.py`, `web/src/report.ts`)

**Measured vs model.** The model curve is put on the record's clock by matching
its own 5 %-of-peak rise to the measured one, then shifted by up to ±40 ms in
1 ms steps to the least-squares best fit over the burn window. The shift absorbs
the load cell's lag (the HX711 at 80 SPS and the stand's own dynamics). Reported:
measured/model ratios of total impulse, average and peak thrust and burn time
(each side reduced with the same NFPA 1125 rules), and the rms deviation over
the burn window as a fraction of the model's average thrust.

**RASP `.eng` export.** Header `name diameter_mm length_mm delays prop_kg
total_kg manufacturer`, then `time thrust` pairs; the curve starts implicitly at
(0, 0) and must end on a zero-thrust point (thrustcurve.org format notes). Time
zero is the 5 % rise; the samples inside the window are kept with the baseline
removed and the curve closes on `(burn time, 0)`. Delays are `P` (plugged): a
static-test motor has no ejection charge. The curve is thinned to at most 32
points with Ramer-Douglas-Peucker on unit-scaled time and thrust, bisecting the
tolerance to the smallest one that fits. Case size and hardware mass come from
the motor preset (a nominal 38 mm case for the demo motor).

**Checks** (`tests/test_report.py`, `web/test/report.test.ts`):

* the model fed back as a record scores impulse ratio 1 within 0.2 % and < 1 % rms;
* a motor at 90 % thrust gives impulse and peak ratios of 0.90 and ~10 % rms;
* a first-order 10 ms low-pass on the record is absorbed as a 3–12 ms shift;
* RDP keeps only the end points of a line and the apex of a triangle;
* a hand-made trapezoid `.eng` integrates to exactly 90 N·s, bad files are rejected
  with a reason (short header, times not increasing, no zero end point);
* the 32-point export of the simulated H127 keeps total impulse within 1 % of the
  full record and round-trips through the parser;
* the browser's comparison matches Python to 1e-9, and its `.eng` file is byte-identical.

## Sensor models (`hotfire/simulate.py`)

* Load cell: 1 kN, 2 mV/V, HX711 at gain 128 → ≈ 4 300 counts/N; 40 counts
  rms conversion noise (≈ 0.01 N); 1.5 % rms band-limited combustion roughness.
* Thermocouple: two-node lumped model (liner wall heated in proportion to
  chamber pressure, coupled to the case exterior with a 2.5 s constant,
  2-minute cooling to ambient); MAX31855 0.25 °C quantisation at 10 Hz.
* Igniter: first pressure rise 220 ms after the relay closes; continuity
  opens after 40 ms as the e-match burns through.

## References

* G. P. Sutton, O. Biblarz, *Rocket Propulsion Elements*, 9th ed., Wiley, 2017.
* R. Nakka, "KNSB propellant" and "Burn rate of KN-sorbitol", nakka-rocketry.net.
* NFPA 1125, *Code for the Manufacture of Model Rocket and High Power Rocket Motors*.
* NACA Report 1135, *Equations, Tables, and Charts for Compressible Flow*, 1953.
* thrustcurve.org, *RASP engine file format* (the `.eng` header and data rules).
* U. Ramer, "An iterative procedure for the polygonal approximation of plane curves", CGIP, 1972;
  D. Douglas, T. Peucker, *The Canadian Cartographer*, 1973.
* S. Cheshire, M. Baker, "Consistent Overhead Byte Stuffing", IEEE/ACM ToN, 1999.

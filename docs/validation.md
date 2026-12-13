# Validation against published data

Two questions decide whether a number from Hotfire is worth trusting:

1. **Does the stand measure a motor correctly?** Checked by firing eight certified
   commercial motors through the measurement chain.
2. **Does the ballistics model predict a real motor?** Checked against two measured
   static fires of an O-class research motor.

Everything here is reproducible with one command, and the console's
[Validation view](https://haneet10.github.io/Hotfire/#validation) draws the same data:

```bash
hotfire validate          # both checks, about 5 s
hotfire validate --quick  # three certified motors only
pytest tests/test_validation.py
```

Code: [`hotfire/validation.py`](../hotfire/validation.py). The console's data is exported by
`python -m hotfire.webdata` to `web/public/validation.json`; a Python test fails if it is
stale and a web test re-reduces every exported trace with the browser's own analysis.

## 1. Certified motors through the stand

**Method.** Each motor's certified thrust curve (a RASP `.eng` file) is used as the true
thrust of the simulated stand, exactly where the ballistics model's curve would normally go.
Everything after that is the production code path:

* a load cell **sized for the motor**: the smallest standard S-beam (5 to 500 kg) with at
  least 2× the peak thrust, at 2 mV/V, giving `counts/N = 2²⁴ · 128 · S / F_cap` (the
  HX711 is ratiometric, see [hardware.md](hardware.md));
* the HX711 at 80 SPS with 40 counts rms of conversion noise (the 90 nV rms input noise
  at gain 128, which is the same number of counts for any cell) and 1.5 % rms band-limited
  combustion roughness;
* the interlock firing the relay, a 220 ms ignition delay, the wire protocol (COBS, CRC),
  the decoder and the NFPA 1125 reduction (5 %-of-peak window, tare from the quiet pre-fire
  period).

The result is compared with the certified curve's own reduction and with the numbers the
maker prints on the motor.

| Motor | Cell | Label | Measured | ΔI vs curve | ΔI vs label | ΔF̄ vs label | Reads |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Cesaroni Pro54 1281K360 White | 100 kg | 1 281 N·s | 1 279.3 N·s | −0.07 % | −0.13 % | +2.0 % | J367 ¹ |
| Cesaroni Pro54 1597K400 Green3 | 100 kg | 1 597 N·s | 1 593.8 N·s | −0.04 % | −0.20 % | −0.4 % | K398 |
| Cesaroni Pro54 2285K260 Classic | 100 kg | 2 285 N·s | 2 279.0 N·s | −0.06 % | −0.26 % | +3.0 % ² | K268 |
| Cesaroni Pro54 1997K650 Pink | 300 kg | 1 997 N·s | 1 986.7 N·s | −0.03 % | −0.51 % ³ | −0.4 % | K647 |
| Cesaroni Pro75 3683L851 White | 200 kg | 3 683 N·s | 3 674.9 N·s | −0.10 % | −0.22 % | −0.1 % | L850 |
| AMW 54 mm 1791K710 | 200 kg | 1 791 N·s | 1 786.3 N·s | −0.09 % | −0.26 % | −2.1 % | K695 |
| AeroTech K400C | 200 kg | (1 306) | 1 305.8 N·s | −0.04 % | | +2.1 % | K408 |
| AeroTech K1000T | 300 kg | (2 496) | 2 496.2 N·s | +0.02 % | | +1.0 % | K1010 |

**Tolerances**, all met: total impulse within 1 % of the certified curve and 1.5 % of the
label; average thrust within 1 % of the curve's NFPA average and 4 % of the label; burn time
within 2 %; class letter equal to the label's. AeroTech prints only the average thrust, so
the curve's own impulse stands in (in brackets).

Notes:

1. **A class edge.** The K class starts at 1 280 N·s and this motor is certified at
   1 281 N·s, 0.08 % above it. The stand reads 0.13 % low, well within tolerance, which is
   enough to call it J. The test accepts a different letter only when the certified impulse
   is within 1 % of a class boundary, and the console says so in words.
2. **Labels are rounded.** The K260's published curve itself averages 268 N over the NFPA
   window; makers time the burn by their own rule and round the designation. Against the
   curve, the stand's average is within 0.04 %.
3. The K650's published curve integrates to 1 987 N·s over the 5 % window, not the 1 997
   on the label (a sharp start spike sits partly outside the window). The stand agrees with
   the curve to 0.03 %.

**What it shows.** The firmware's sampling, the protocol, the decoder and the reduction
together lose under 0.1 % of a motor's impulse, from a 2.5 s K1000 to an 8.5 s K260, and
reproduce the certified designations to within the makers' rounding.

**What it does not show.** The real stand's mechanics: friction, misalignment and ringing
of the thrust plate. The dead-weight calibration and check in the hardware guide cover those.

**Sources.** Curves copied unchanged from RocketPy's `data/motors` (MIT licence, commit
`d703905`), which carries the manufacturers' certification data from thrustcurve.org. See
[`hotfire/data/certified/README.md`](../hotfire/data/certified/README.md).

## 2. The ballistics model against measured static fires

**Data.** Two static fires of the same motor by the MIT Rocket Team, published with
openMotor's test suite (`test/data/real/o3100` and `o3800`, commit `dcc7fd6`): four BATES
grains, 127.4 mm × 43.7 mm core × 209.6 mm, of their "Ocean Water" ammonium-perchlorate
propellant, in a 15° conical nozzle with a 101.6 mm exit. Test 2 used a 29.21 mm throat
instead of 34.47 mm, which roughly doubles the chamber pressure. The measured average thrust,
burn time and specific impulse are openMotor's published values; peak pressure is the maximum
of the published pressure trace.

**Model inputs**, all as published: burn rate `r = a·Pⁿ` with a = 1.467·10⁻⁵ m/s/Paⁿ and
n = 0.382, T₀ = 3500 K, M = 23.67 kg/kmol, k = 1.25, density 1650 kg/m³, nozzle efficiency
0.90, and the divergence loss λ = (1 + cos 15°)/2 = 0.983 (Sutton & Biblarz eq. 3-34;
`Nozzle.divergence_deg`). The single free parameter, the **c\* efficiency**, is fitted so the
model's specific impulse equals test 1's measured 206 s. It comes out at **0.981**, a normal
value for a well-mixed composite propellant. Test 2 is then a prediction with nothing changed
but the throat.

| | Test 1 measured | model (fitted) | Test 2 measured | model (predicted) | openMotor 0.4.0 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Average thrust | 3 100 N | 3 187 N (+2.8 %) | 3 800 N | 4 164 N (+9.6 %) | 4 203 N (+10.6 %) |
| Burn time | 9.80 s | 9.86 s (+0.6 %) | 7.25 s | 8.05 s (+11.1 %) | 7.89 s (+8.8 %) |
| Specific impulse | 206.0 s | 206.1 s (fitted) | 209.0 s | 220.0 s (+5.3 %) | 218.4 s (+4.5 %) |
| Peak pressure | 2.79 MPa | 3.02 MPa (+8.3 %) | 5.73 MPa | 5.15 MPa (−10.0 %) | |

With c\* efficiency 1 (no fit at all) the model over-predicts test 1's average thrust by
6.8 % and its Isp by 2.7 %.

**Reading it.** The prediction for the unseen firing is within about 11 % on every headline
number, and within 3 percentage points of openMotor's own error on thrust, burn time and Isp
(the test checks both). Both models miss test 2 in the same direction: they burn too slowly
at its higher pressure (measured 7.25 s, both models about 8 s) and under-predict its peak
pressure. The likeliest causes are the published burn-rate law, characterised at lower
pressure, and erosive burning along the narrow core (initial port-to-throat area ratio 2.2),
which neither model includes. That is a limit of the inputs and of a lumped (0-D) chamber,
not of the integration, which is checked against closed forms in [method.md](method.md).

**What it shows.** Given a propellant's published burn-rate law and one measured firing,
the model predicts a different nozzle about as well as the reference open-source tool. It is
good enough to generate realistic test-stand signals and to say whether a measured burn is
in the expected range; it is not a substitute for openMotor and test firings when designing.

## References

* NFPA 1125, *Code for the Manufacture of Model Rocket and High Power Rocket Motors*
  (burn time and impulse definitions).
* thrustcurve.org: certified motor data and the RASP `.eng` format.
* RocketPy, `data/motors` (MIT licence), github.com/RocketPy-Team/RocketPy.
* A. Reilley et al., openMotor, `test/data/real` (motor files and measured statistics of the
  MIT Rocket Team firings), github.com/reilleya/openMotor.
* G. P. Sutton, O. Biblarz, *Rocket Propulsion Elements*, 9th ed., Wiley, 2017, eq. 3-34.
* Avia Semiconductor, *HX711 data sheet* (input noise, ratiometric full scale).

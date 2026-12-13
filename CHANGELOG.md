# Changelog

## 1.0.0 (2026-12-13)

The first complete release: firmware, host tools, console, hardware guide and a validation
against published data.

**Validation**
* `hotfire validate` and the console's new **Validation** view: eight certified commercial
  motors (Cesaroni, AeroTech, AMW, K and L class) fired through the simulated measurement
  chain with a load cell sized for each. Every one is within 0.1 % of its certified curve's
  impulse and within 0.6 % of the impulse on its label.
* The ballistics model against two measured static fires of an MIT Rocket Team O-class
  BATES motor: with the c* efficiency fitted to one firing, it predicts the other within
  about 11 %, on par with openMotor. Write-up in [docs/validation.md](docs/validation.md).
* `SimulatedStand(curve=...)` fires any thrust curve, and `Nozzle(divergence_deg=...)`
  applies the conical divergence loss (Sutton eq. 3-34).

**Docs**
* [Usage guide](docs/usage.md): from the browser demo to a real fire, calibration,
  OpenRocket import and troubleshooting.
* Refreshed README screenshots, including the Validation view.

**Console**
* Validation view with a focus chart (published curve against the stand's trace), a ledger
  of all motors with sparklines, and the model-against-measurement figure and tables.
* The header fits four views at 375 px.

## Earlier builds

Hotfire was built in daily parts (see [docs/roadmap.md](docs/roadmap.md)).

* **0.5.0** (2026-12-12): hardware guide (schematic, bill of materials, load-cell sizing and
  calibration, range-safety checklist), phone and accessibility pass.
* **0.4.0** (2026-12-11): post-fire report with model comparison and RASP `.eng` export.
* **2026-12-08 to 12-10**: protocol, interlock, ballistics model, simulator and CLI; ESP32
  firmware with native and firmware-in-the-loop tests; `hotfire record`, `calibrate` and
  `serve`; the live console.

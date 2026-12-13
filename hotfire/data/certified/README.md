# Certified thrust curves

RASP `.eng` thrust curves of eight commercial motors, used by `hotfire validate`
and `tests/test_validation.py` as published reference data.

* Files copied unchanged from RocketPy (`data/motors/`, commit `d703905`,
  https://github.com/RocketPy-Team/RocketPy, MIT licence).
* The curves come from the manufacturers' certification data as published on
  thrustcurve.org (Cesaroni Technology, AeroTech, Animal Motor Works).

The numbers printed in the product names (for example 1281 N·s and 360 N in
Cesaroni's 1281K360) are the certified total impulse and average thrust; the
validation compares the stand's measurement against them.

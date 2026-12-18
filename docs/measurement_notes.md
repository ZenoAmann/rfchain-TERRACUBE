# Measurement notes

Lessons from the first characterisation of the ADF4371 RF32 output (December 2026).

## Power sensor frequency range
The sensor used with the N1912A was rated **10 MHz – 18 GHz**. Above 18 GHz the readings are not
calibrated (no cal factor data, sensor response and N connector out of range). The P(f) curves of
RF32 measured between 18 and 32 GHz with this sensor are **not valid** as absolute power.

To characterise RF32 up to 32 GHz: use a sensor rated ≥ 33 GHz (e.g. Keysight 8487A / N8487A,
2.4 mm) and cables, adapters and attenuators rated ≥ 32 GHz (2.92 mm or 2.4 mm). The EV-ADF4371SD2Z
RF32P output is a 2.92 mm connector (J3); RF32N is terminated on the board.

## Ripple and dips above ~20 GHz
- Removing the 5 dB attenuator revealed a periodic ripple (~0.8 GHz period): a standing wave between
  two mismatched points (sensor input / adapters out of their range). An attenuator reduces it
  (reflections cross it twice). Keep it in the chain.
- Changing the cable moved and reduced a deep dip (−40 dBm at 27.5 GHz with the old cable,
  −27 dBm at 26.1 GHz with the new one): the dip came from the transmission path.
- Sharp steps at **27.5–27.6 GHz** and **29.45 GHz** stayed at the same frequency whatever the
  cable, attenuator or terminations: they come from the source (VCO core/band change, VCO at
  6.8875 GHz and 7.36 GHz) or from the sensor out of range. Test: measure the same VCO frequencies on
  RF8 (6.8–6.95 GHz) or RF16 (13.6–13.9 GHz), inside the sensor range.

## RF32 quadrupler filter
The datasheet states that automatic tracking does not set the optimum coefficients for the
quadrupled output and gives manual values (Table 8). Both settings (auto / Table 8) can be compared
with the checkbox in the VCO tab; with the 18 GHz sensor no conclusion could be drawn above 18 GHz.

## Unused outputs
Terminate unused RF outputs with 50 Ω loads (not open stubs). UG-1474: if only one side of a
differential pair is used, terminate the other side with an equal load.

## Full receiver bench (next step)
PC → ADF4371 RF32 → 5 dB att → amplifier +23 dB → amplifier +23 dB → subharmonic mixer
(effective LO = 6 × f_VCO) → IF chain → N1912A.

- Power meter cal factor = IF frequency (fixed), not the LO frequency.
- **Check the power levels before powering**: +46 dB of gain can bring the LO chain to +30 dBm or
  more. Check the second amplifier's maximum input and the mixer's maximum LO power.

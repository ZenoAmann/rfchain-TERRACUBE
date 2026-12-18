# Driving the ADF4371 through ACE

The EV-ADF4371SD2Z is connected to the PC through an **SDP-S (EVAL-SDP-CS1Z)** interface board.
Analog Devices does not publish a standalone library for the SDP-S, so the program drives the board
through **ACE running in the background**, using ACE's IPC remote-control server.

## Setup
1. ACE: `Settings > IPC Application Settings > Server enabled`, port 2357.
2. `pip install pythonnet`
3. ACE open, board visible under *Attached Hardware*.

The client assembly is loaded from `C:\Program Files (x86)\Analog Devices\ACE\Client`
(change `AceVco.ACE_CLIENT` in `vco_driver.py` if ACE is installed elsewhere).

## Commands used (found by recording ACE macros)

Context path: `\System\Subsystem_1\ADF4371 Board\ADF4371`

| Action | Remote call |
|---|---|
| VCO frequency (Hz) | `SetDecimalParameter("virtual-parameter-VCOfreq", f_Hz, -1)` |
| Write all registers | `Run("@ApplyAllSettings")` |
| RF8 enable / power | `SetIntParameter("RF_EN", 0/1, -1)`, `SetIntParameter("RF_OUT_POWER", 0..3, -1)` |
| x2 / x4 path enable | `SetIntParameter("X2_EN", ...)`, `SetIntParameter("X4_EN", ...)` |
| Tracking filter mode | `SetIntParameter("TRACKING_FILTER_MUX_SEL", 0 = auto / 1 = manual, -1)` |
| x4 filter / bias | `SetIntParameter("BAND_SEL_X4", 0..7, -1)`, `SetIntParameter("BIAS_X4", 0..3, -1)` |
| Lock readback | `Run("@LockReadback")`, then `ReadRegister("0x7C")` bit 0 |

Notes:
- ACE uses the datasheet bitfield names, with exceptions: the x4 bias is `BIAS_X4`
  (datasheet: `BIAS_SEL_X4`).
- `@ApplyAllSettings` rewrites every register from ACE's state, so all settings are passed to ACE
  *before* applying.
- Output frequency = VCO × 1 (RF8), × 2 (RF16), × 4 (RF32). VCO range 4–8 GHz.

## Finding other parameter names
Record a macro in ACE (macro recorder tab) while changing the control, then open the `.acemacro`
file in `%LOCALAPPDATA%\Analog Devices\ACE\Macros`: each change appears as
`Evaluation.Control.SetIntParameter("NAME", value, -1)`.

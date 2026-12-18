# RF chain Y-factor bench

Python/Qt lab software to characterise a heterodyne receiver chain (noise temperature by the
Y-factor method) and its local oscillator, developed for the TERACUBE receiver test bench
(LIRA / Observatoire de Paris).

One program drives the whole bench:

| Instrument | Role | Link |
|---|---|---|
| Keysight/Agilent **N1912A** power meter | IF power measurement | USB or LAN (VISA) |
| **Trinamic TMCM** stepper module + mirror | switches the receiver between the HOT and COLD loads | serial (TMCL) |
| **ADF4371** synthesizer (EV-ADF4371SD2Z on SDP-S) | local oscillator, frequency sweeps | ACE remote control (IPC) |

![GUI](docs/img/gui.png)
*(add a screenshot as `docs/img/gui.png`)*

---

## Features

**Acquisition tab**
- Frequency sweep with N hot/cold repetitions per frequency, Y-factor, T_rx and NF computed live
- Auto-run: the motor switches HOT/COLD by itself (±90°), with a settle time after each move
- Live power monitor (rolling graph, zoomable, save as CSV + PNG)
- Results plot (T_rx and Y vs frequency, mean ± std), CSV autosave, export to an Excel workbook with live formulas

**Motor tab**
- Connection to a Trinamic module (TMCL binary protocol), port / baudrate / address
- Mechanics (steps per rev, gear ratio, HOT→COLD angle), speed and acceleration
- Jog, move to HOT / COLD, "set here = HOT/COLD" (zero definition), STOP, position readback
- Dedicated console and connection indicator

**VCO tab**
- ADF4371 output selection (RF8, RF16 ×2, RF32 ×4), RF8 power, RF enable, lock readback
- P(f) sweep measured with the power meter, multiple runs overlaid
- Path-loss correction: attenuator + cable loss file (frequency-dependent)
- RF32: optional quadrupler filter/bias from the datasheet (Table 8)
- Manual mode (you set the frequency in ACE, the GUI waits) or fully automatic through ACE

**Status bar**: connection indicators for power meter, motor and VCO (grey = off, green = connected,
orange = busy, red = error).

**Demo mode**: every instrument has a simulated version, so the whole GUI can be tried without hardware.

---

## Installation (Windows)

**First time? Follow the step-by-step guide: [docs/INSTALL.md](docs/INSTALL.md)** (no coding knowledge needed).

Short version:
1. Install **Python 3.12** (python.org, tick *Add python.exe to PATH*).
2. Double-click **`install.bat`** (creates `.venv` and installs the packages).
3. Power meter: install **Keysight IO Libraries Suite**, reboot.
4. VCO: install **Analog Devices ACE**, enable its IPC server (port 2357).
5. Double-click **`start_gui.bat`**.

Anaconda users: `conda env create -f environment.yml`, `conda activate rfchain`, `python rfchain_gui.py`.

---

## Quick start

### Power meter (Acquisition tab)
- **USB**: Mode `USB / VISA string`, click **List VISA** (or paste the address from Connection Expert,
  e.g. `USB0::0x2A8D::0x1302::MY45101252::0::INSTR`), Backend `default VISA`.
- **LAN**: Mode `LAN (VXI-11)` with the meter IP, Backend `@py` if no VISA library is installed.
- **Connect**, then **Zero sensor** (no RF on the sensor).
- *Sensor cal factor*: use the frequency **at the sensor** (the IF for a heterodyne chain).

### Motor (Motor tab)
1. Driver `Trinamic TMCL`, **Refresh ports**, choose the COM port, baudrate 9600, address 1, **Connect**.
2. **Jog** until the mirror looks at the HOT load, then **Set here = HOT**.
3. **Move → COLD** to check the angle (default +90°).

The module needs its **DC supply** (typically 24 V) for the power stage: on USB/communication power only,
motion commands are refused (`TMCL error status 6`).

### Y-factor sweep
1. Define the sweep (start/stop/step or list), repetitions per frequency, readings per acquisition, T_hot / T_cold.
2. **Start / reset sweep**, then **Acquire** (or Space). With the motor connected and *Auto-run* ticked,
   the program runs all repetitions by itself and pauses at each new frequency (to set the source).
3. **Export Excel…** writes every acquisition into a copy of `RF_chain_Yfactor.xlsx`
   (formulas kept) plus a summary sheet per frequency.

### VCO P(f) (VCO tab)
1. Back-end `ACE remote`, host `localhost:2357`, **Connect** (ACE must be open with the board attached).
2. Choose the output (default RF32, 16–32 GHz), the sweep range, readings per point and settle time.
3. Fill the **path-loss correction** (attenuator + optional cable loss file: two columns `f ; loss`,
   GHz or Hz, loss positive or S21 negative).
4. **Start sweep**. Each run is a new coloured curve; data autosaved to `last_Pf.csv` (overwritten by the next run); at the end you can save it under a new name.

---

## Files

| File | Content |
|---|---|
| `rfchain_gui.py` | main window: Acquisition and Motor tabs, live monitor, status bar |
| `vco_tab.py` | VCO tab (ADF4371 control, P(f) sweep, path-loss correction) |
| `rfchain_core.py` | instruments without GUI: N1912A, demo meter, Y-factor maths, motor base class, CSV/Excel export |
| `motor_driver.py` | Trinamic TMCL driver (absolute positions, move completion check, zero definition) |
| `vco_driver.py` | ADF4371 back-ends: manual, demo, ACE remote control |
| `n1912a_yfactor.py` | small command-line alternative (hot/cold Y-factor without GUI) |
| `RF_chain_Yfactor.xlsx` | Excel template: dBm↔W, Y-factor, T_rx, NF |
| `install.bat` / `start_gui.bat` | double-click installation / start (Windows) |
| `docs/` | installation guide, measurement notes, ACE remote control details, troubleshooting |

### Output files (written next to the scripts, not tracked by git)
To keep the folder tidy, each measurement writes **one autosave file that is overwritten by the next one**.
It is there to recover data after a crash or a forgotten save. At the end of a sweep the program offers to
save it under a new name (also available any time with the **Save CSV as…** buttons).

| Autosave (overwritten) | Saved copy (your choice of name) |
|---|---|
| `last_sweep.csv` — Y-factor sweep, one line per hot/cold acquisition | `sweep_<date>.csv`, Excel export `sweep_<date>.xlsx` |
| `last_Pf.csv` — last VCO P(f) run | `Pf_<label>_<date>.csv`, or all runs with **Save all runs CSV…** |
| | `live_<date>.csv/.png` — live monitor (**Save** button) |

---

## Formulas

- P[W] = 10^((P[dBm] − 30)/10)
- Y = P_hot / P_cold (linear)
- T_rx = (T_hot − Y·T_cold) / (Y − 1)  — referred to the input of the chain
- NF = 10·log10(1 + T_rx / 290 K)
- VCO output power = P_meter + attenuator + cable loss(f)

---

## Documentation

- [docs/INSTALL.md](docs/INSTALL.md) — first-time installation, step by step
- [docs/measurement_notes.md](docs/measurement_notes.md) — lessons from the first measurements (sensor range, ripple, RF32)
- [docs/ace_remote.md](docs/ace_remote.md) — how the ADF4371 is driven through ACE, parameter names
- [docs/troubleshooting.md](docs/troubleshooting.md) — common errors and fixes

---

## Credits

Developed by Zeno Amann (MSc CIMES, Sorbonne Université / ESPCI Paris) during the TERACUBE project at LIRA,
Observatoire de Paris. The motor control builds on the TMCL scripts written by a previous intern.

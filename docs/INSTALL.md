# First-time installation (Windows)

This guide is for lab users who have never installed Python or used a terminal.
It takes about **30–45 minutes**, mostly waiting for downloads.
You need **administrator rights** on the PC (ask the IT department if needed) for steps 1, 3 and 4.

| Step | What | Needed for |
|---|---|---|
| 1 | Python | the program itself |
| 2 | Download this software + install its Python packages | the program itself |
| 3 | Keysight IO Libraries Suite | the **power meter** (N1912A) |
| 4 | Analog Devices ACE | the **VCO** (ADF4371 board) |
| 5 | Motor: find the COM port | the **mirror motor** (Trinamic) |
| 6 | First start | |

You can skip step 3, 4 or 5 if you don't use that instrument: the program has a **Demo** mode for each one.

---

## Step 1 — Install Python

1. Go to **https://www.python.org/downloads/windows/**
2. Download **Python 3.12** → "Windows installer (64-bit)".
3. Run the installer. On the first screen:
   - ✅ tick **"Add python.exe to PATH"** (at the bottom — important!)
   - click **"Install Now"**.
4. At the end, click **"Disable path length limit"** if offered, then **Close**.

**Check:** press the Windows key, type `cmd`, press Enter. In the black window, type:
```
py --version
```
and press Enter. It should answer `Python 3.12.x`. Close the window.

> Already using **Anaconda**? You can skip step 1 and use the alternative at the end of step 2.

---

## Step 2 — Get the software and install its packages

### 2a. Download the software
- From GitHub: on the repository page, click the green **"Code"** button → **"Download ZIP"**.
- Unzip it somewhere simple, for example `C:\Users\<you>\Documents\rfchain-yfactor`.
  (Right-click the ZIP → **Extract All…**)

Avoid folders synchronised by OneDrive if possible (it can lock the measurement files).

### 2b. Install the packages (one double-click)
1. Open the unzipped folder.
2. Double-click **`install.bat`**.
3. A black window opens and downloads the packages (PySide6, pyqtgraph, pyvisa, …). It takes a few minutes.
4. When it shows **"Installation finished"**, press any key to close it.

This creates a private folder `.venv` inside the software folder: nothing else on the PC is changed.

> If Windows shows **"Windows protected your PC"**: click **More info → Run anyway**
> (the script only installs Python packages, you can open it with Notepad to read it).

### Alternative: Anaconda users
Open **Anaconda Prompt**, go to the folder and create the environment:
```
cd C:\Users\<you>\Documents\rfchain-yfactor
conda env create -f environment.yml
```
Then always start the program with:
```
conda activate rfchain
python rfchain_gui.py
```

---

## Step 3 — Power meter: Keysight IO Libraries Suite

The program talks to the N1912A through **VISA**, a driver library provided by Keysight.

1. On **keysight.com**, search for **"IO Libraries Suite"** and download the latest version
   (free; a Keysight account may be requested).
2. Run the installer and accept the defaults. Only the **IO Libraries Suite** is needed —
   other Keysight tools (Command Expert, …) are optional.
3. **Restart the PC** at the end (needed, otherwise the program can't find the driver).
4. Connect the N1912A with a **USB cable** (or Ethernet) and switch it on.
5. Open **Keysight Connection Expert** (Start menu). The power meter should appear in the list.
   Click it and copy its **VISA address**, it looks like:
   `USB0::0x2A8D::0x1302::MY45101252::0::INSTR`

**Check:** in Connection Expert, right-click the meter → *Send Commands To This Instrument* →
send `*IDN?`. It should answer with `...N1912A...`.

---

## Step 4 — VCO: Analog Devices ACE

The ADF4371 evaluation board (EV-ADF4371SD2Z) is connected through an **SDP-S** interface board
(EVAL-SDP-CS1Z). The program drives it **through ACE**, which must be installed and running.

1. On **analog.com**, search for **"ACE software"** (Analysis | Control | Evaluation) and download it.
2. Install it with the default options (this also installs the SDP-S USB drivers).
3. Connect the SDP-S to the PC with USB, plug the ADF4371 board onto it, and power the board.
4. Start ACE. The **ADF4371 Board** should appear under *Attached Hardware*.
   If ACE asks to install the **ADF4371 plug-in**, accept.
5. **Enable remote control** (once):
   - in ACE, click **Settings** (bottom left) → **IPC Application Settings**
   - **Server enabled**: ✅
   - **Ports**: `2357`, enabled ✅

ACE must stay **open** (it can be minimised) while you use the VCO tab.

---

## Step 5 — Motor: find the COM port

The Trinamic motor module appears on the PC as a **serial port** (COMx).

1. Connect the module to the PC and **switch on its DC power supply** (typically 24 V —
   without it, the module answers but the motor won't move).
2. Right-click the Windows Start button → **Device Manager** → **Ports (COM & LPT)**.
3. Note the COM number of the module (e.g. `COM3`). If you're unsure which one it is,
   unplug the module and see which entry disappears.

If no port appears, the USB-serial adapter or module driver may be missing: install the driver
from the module/adapter manufacturer (for Trinamic modules, installing **TMCL-IDE** from
trinamic / analog.com also installs it and lets you test the motor).

---

## Step 6 — First start

1. Double-click **`start_gui.bat`** in the software folder.
2. Try everything in **Demo** mode first (no hardware needed):
   - *Acquisition* tab → Mode **Demo (no meter)** → **Connect**
   - *Motor* tab → Driver **Demo motor** → **Connect**
   - *VCO* tab → Back-end **Demo VCO** → **Connect**
   The three dots at the bottom right of the window turn **green**.
3. Then connect the real instruments:

| Instrument | Tab | Settings |
|---|---|---|
| Power meter | Acquisition | Mode **USB / VISA string**, paste the VISA address from step 3 (or click **List VISA**), Backend **default VISA** → **Connect**, then **Zero sensor** with no RF on the sensor |
| Motor | Motor | Driver **Trinamic TMCL**, **Refresh ports**, choose the COM port from step 5, baudrate **9600**, address **1** → **Connect** |
| VCO | VCO | Back-end **ACE remote**, host **localhost:2357** (ACE open) → **Connect** |

Each tab has a console that tells you what happened; errors are explained in
[troubleshooting.md](troubleshooting.md).

---

## Updating the software later
Download the new ZIP (or `git pull`), keep your measurement files, and double-click
`install.bat` again if `requirements.txt` changed.

## Uninstalling
Delete the software folder (this also deletes the `.venv` folder). Python, Keysight IO Libraries
and ACE can be removed from *Settings → Apps*.

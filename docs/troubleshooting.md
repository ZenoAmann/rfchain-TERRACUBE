# Troubleshooting

All messages appear in the log (Acquisition tab) and in the console of the Motor / VCO tab.

## Power meter
| Symptom | Fix |
|---|---|
| `VI_ERROR_LIBRARY_NFOUND` | VISA library not loaded: restart the terminal / reboot after installing IO Libraries, or choose Backend `C:\Windows\System32\agvisa32.dll` |
| Meter not found by **List VISA** | Check it in Keysight Connection Expert; paste the full VISA address in Mode `USB / VISA string` |
| Message *"pyusb is not installed"* / *"Please install PyUSB"* | Comes from Backend `@py`. For USB, use Backend **default VISA** with Keysight IO Libraries installed. To remove the message: double-click `install.bat` again (installs pyusb) |
| LAN `*IDN?` timeout | Try Mode `LAN (socket 5025)`; check IP / subnet / firewall with `ping` and the meter web page |
| Excel export fails | The file is open in Excel: close it or choose another name (the CSV autosave is always written) |

## Motor
| Symptom | Fix |
|---|---|
| Nothing happens on **Connect** | Driver is set to `None`: choose `Trinamic TMCL` (or `Demo motor`) |
| `pyserial missing` | `conda install pyserial` |
| `TMCL error status 6` on a move | "command not available": the module's power stage is not supplied (connect the DC supply, ~24 V) |
| Mirror position `unknown` | After a jog or a power cycle: jog onto the HOT load and click **Set here = HOT** |

TMCL status codes: 1 checksum, 2 invalid command, 3 wrong type, 4 invalid value, 5 EEPROM locked,
6 command not available, 100 OK.

## VCO / ACE
| Symptom | Fix |
|---|---|
| `No module named 'clr'` | `pip install pythonnet` |
| Connection refused | ACE not running, or IPC server disabled / other port |
| `Parameter "X" does not exist for ADF4371` | Wrong parameter name: record a macro to find the real one (see `ace_remote.md`). Optional parameters are skipped after one warning |
| ACE pop-up "Transaction Errors" once at connection | A lock-read method ACE does not support was tried once, then dropped: harmless |
| Lock always `?` | Check the first `lock read via ...` line in the VCO console (raw value returned by ACE) |

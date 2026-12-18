"""
Agilent/Keysight N1912A -> RF_chain_Yfactor.xlsx
Measures P_hot and P_cold (averaged), writes them into the next empty row
of the 'Y-factor' sheet (columns E/F) + a CSV backup.

Requirements:  pip install pyvisa pyvisa-py openpyxl
               (or install Keysight IO Libraries / NI-VISA and use the default backend)

Usage examples:
  python n1912a_yfactor.py --list                          # show VISA resources
  python n1912a_yfactor.py --lan 192.168.1.50              # LAN
  python n1912a_yfactor.py --usb                           # first N191x found on USB
  python n1912a_yfactor.py --lan 192.168.1.50 --ch 2 --n 20 --freq 10 --label "LNA+mixer"

Close the workbook in Excel before the script writes (otherwise only the CSV is written).
"""
import argparse, csv, datetime, math, statistics, time
import pyvisa
from openpyxl import load_workbook

XLSX = "RF_chain_Yfactor.xlsx"
CSV = "n1912a_log.csv"
FIRST_ROW, LAST_ROW = 10, 59


def open_meter(args):
    rm = pyvisa.ResourceManager(args.backend) if args.backend else pyvisa.ResourceManager()
    if args.list:
        for r in rm.list_resources():
            print(r)
        raise SystemExit
    if args.resource:
        res = args.resource
    elif args.lan:
        res = f"TCPIP0::{args.lan}::inst0::INSTR"   # VXI-11; alt: TCPIP0::ip::5025::SOCKET
    else:  # USB: Keysight vendor ID 0x0957
        cands = [r for r in rm.list_resources() if r.upper().startswith("USB") and "0X0957" in r.upper()]
        if not cands:
            raise SystemExit("No Keysight USB instrument found. Use --list.")
        res = cands[0]
    inst = rm.open_resource(res)
    inst.timeout = 10000
    inst.read_termination = "\n"; inst.write_termination = "\n"
    print("Connected:", inst.query("*IDN?").strip(), "@", res)
    return inst


def configure(inst, ch, freq_ghz):
    inst.write("*CLS")
    inst.write(f"UNIT{ch}:POW DBM")
    if freq_ghz:  # applies the sensor cal-factor for this frequency
        inst.write(f"SENS{ch}:FREQ {freq_ghz}GHZ")
    inst.write(f"INIT{ch}:CONT ON")


def measure(inst, ch, n, dt):
    """Average n readings in linear W, return (dBm_mean, dB_std)."""
    vals = []
    for _ in range(n):
        vals.append(float(inst.query(f"FETC{ch}?")))
        time.sleep(dt)
    w = [10 ** ((v - 30) / 10) for v in vals]
    return 10 * math.log10(statistics.mean(w)) + 30, (statistics.stdev(vals) if n > 1 else 0.0)


def write_xlsx(label, freq, p_hot, p_cold, note):
    wb = load_workbook(XLSX)  # formulas kept (no data_only)
    ws = wb["Y-factor"]
    for r in range(FIRST_ROW, LAST_ROW + 1):
        if ws[f"E{r}"].value in (None, "") and ws[f"F{r}"].value in (None, ""):
            ws[f"A{r}"], ws[f"B{r}"] = label, freq
            ws[f"E{r}"], ws[f"F{r}"] = round(p_hot, 4), round(p_cold, 4)
            ws[f"M{r}"] = note
            wb.save(XLSX)
            return r
    raise RuntimeError("Table full")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lan"); ap.add_argument("--usb", action="store_true")
    ap.add_argument("--resource", help="full VISA string"); ap.add_argument("--list", action="store_true")
    ap.add_argument("--backend", help="'@py' for pyvisa-py (no NI/Keysight VISA installed)")
    ap.add_argument("--ch", type=int, default=1, help="1 = channel A, 2 = channel B")
    ap.add_argument("--n", type=int, default=10, help="readings to average")
    ap.add_argument("--dt", type=float, default=0.1, help="s between readings")
    ap.add_argument("--freq", type=float, default=None, help="GHz (sensor cal factor + sheet)")
    ap.add_argument("--label", default="")
    a = ap.parse_args()

    inst = open_meter(a)
    configure(inst, a.ch, a.freq)
    while True:
        input("\n>> HOT load in front of the receiver, press Enter...")
        ph, sh = measure(inst, a.ch, a.n, a.dt)
        print(f"   P_hot  = {ph:.3f} dBm (std {sh:.3f} dB)")
        input(">> COLD load, press Enter...")
        pc, sc = measure(inst, a.ch, a.n, a.dt)
        print(f"   P_cold = {pc:.3f} dBm (std {sc:.3f} dB)   Y = {ph - pc:.3f} dB")

        ts = datetime.datetime.now().isoformat(timespec="seconds")
        with open(CSV, "a", newline="") as f:
            csv.writer(f).writerow([ts, a.label, a.freq, ph, sh, pc, sc])
        try:
            r = write_xlsx(a.label, a.freq, ph, pc, f"{ts} n={a.n}")
            print(f"   -> written to {XLSX}, row {r}")
        except PermissionError:
            print(f"   !! {XLSX} is open in Excel: saved to {CSV} only")
        if input("Another measurement? [y/N] ").lower() != "y":
            break
    inst.write(f"INIT{a.ch}:CONT OFF")
    inst.close()


if __name__ == "__main__":
    main()

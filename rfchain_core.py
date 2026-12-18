"""Instrument + Excel logic for the RF-chain Y-factor GUI (no Qt here)."""
import math, random, statistics, time, datetime, csv, os, threading
from dataclasses import dataclass, asdict
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill, Border, Side

T0 = 290.0


# ----------------------------------------------------------------- physics
def dbm_to_w(p): return 10 ** ((p - 30) / 10)

def y_factor_trx(p_hot_dbm, p_cold_dbm, t_hot, t_cold):
    y = 10 ** ((p_hot_dbm - p_cold_dbm) / 10)
    if y <= 1:
        return y, float("nan"), float("nan")
    trx = (t_hot - y * t_cold) / (y - 1)
    nf = 10 * math.log10(1 + trx / T0) if trx > -T0 else float("nan")
    return y, trx, nf


@dataclass
class Acq:
    freq: float          # sweep frequency (GHz)
    rep: int
    p_hot: float         # dBm
    s_hot: float         # dB std of readings
    p_cold: float
    s_cold: float
    t_hot: float
    t_cold: float
    time: str
    y: float = 0.0
    trx: float = 0.0
    nf: float = 0.0

    def __post_init__(self):
        self.y, self.trx, self.nf = y_factor_trx(self.p_hot, self.p_cold, self.t_hot, self.t_cold)

    @property
    def y_db(self): return self.p_hot - self.p_cold


# ----------------------------------------------------------------- meter
class N1912A:
    def __init__(self):
        self.inst = None
        self.ch = 1
        self.lock = threading.Lock()   # monitor + acquisition threads share the meter

    @staticmethod
    def list_resources(backend=""):
        import pyvisa
        rm = pyvisa.ResourceManager(backend) if backend else pyvisa.ResourceManager()
        return list(rm.list_resources())

    def connect(self, resource, backend=""):
        import pyvisa
        rm = pyvisa.ResourceManager(backend) if backend else pyvisa.ResourceManager()
        self.inst = rm.open_resource(resource)
        self.inst.timeout = 10000
        self.inst.read_termination = "\n"
        self.inst.write_termination = "\n"
        return self.inst.query("*IDN?").strip()

    def configure(self, ch, cal_freq_ghz=None):
        self.ch = ch
        self.inst.write("*CLS")
        self.inst.write(f"UNIT{ch}:POW DBM")
        if cal_freq_ghz:
            self.set_cal_freq(cal_freq_ghz)
        self.inst.write(f"INIT{ch}:CONT ON")

    def set_cal_freq(self, f_ghz):
        """Sensor cal-factor frequency = frequency of the signal AT THE SENSOR (IF for a heterodyne chain)."""
        with self.lock:
            self.inst.write(f"SENS{self.ch}:FREQ {f_ghz}GHZ")

    def zero(self):
        with self.lock:
            self.inst.timeout = 30000
            self.inst.write(f"CAL{self.ch}:ZERO:AUTO ONCE")
            self.inst.query("*OPC?")
            self.inst.timeout = 10000

    def read_dbm(self):
        with self.lock:
            return float(self.inst.query(f"FETC{self.ch}?"))

    def close(self):
        if self.inst:
            try:
                self.inst.write(f"INIT{self.ch}:CONT OFF")
            finally:
                self.inst.close()
                self.inst = None


class DemoMeter(N1912A):
    """Fake meter: T_rx ~ 300 K + ripple, gain 60 dB, B = 1 GHz."""
    def __init__(self):
        super().__init__(); self.load = "hot"; self.f = 10.0; self.tone = None   # tone = fixed dBm (VCO demo)
    def connect(self, resource="", backend=""): return "DEMO,N1912A-sim,0,0"
    def configure(self, ch, cal_freq_ghz=None): self.ch = ch
    def set_cal_freq(self, f): pass
    def zero(self): time.sleep(0.5)
    def read_dbm(self):
        if self.tone is not None:
            time.sleep(0.02); return self.tone + random.gauss(0, 0.01)
        k, b, g = 1.380649e-23, 1e9, 1e6
        trx = 300 + 80 * math.sin(self.f / 3)
        t = (295 if self.load == "hot" else 77) + trx
        with self.lock:
            time.sleep(0.02)
        return 10 * math.log10(k * t * b * g / 1e-3) + random.gauss(0, 0.01)
    def close(self): pass


def measure(meter, n, dt, progress=None, stop=None):
    """n readings, mean in linear W -> dBm; returns (dBm, std dB)."""
    vals = []
    for i in range(n):
        if stop and stop():
            raise InterruptedError("Stopped")
        v = meter.read_dbm()
        vals.append(v)
        if progress: progress(i + 1, v)
        if dt: time.sleep(dt)
    m = 10 * math.log10(statistics.mean(dbm_to_w(v) for v in vals)) + 30
    return m, (statistics.stdev(vals) if n > 1 else 0.0)


# ----------------------------------------------------------------- hot/cold switch motor
class MotorSwitch:
    """Generic mirror switch. Subclasses implement connect / move_rel / stop / close.
    Convention: from HOT, +angle -> COLD ; from COLD, -angle -> HOT (sign editable in GUI)."""
    name = "generic"

    def __init__(self):
        self.state = "hot"          # ASSUMPTION: mirror on HOT at start-up (fix with 'Set as HOT/COLD')
        self.angle = 90.0           # deg, HOT -> COLD
        self._abort = False

    def connect(self, vmax=None, amax=None):
        # applies the user's speed / acceleration right away (drivers call this after opening the link)
        if vmax is not None and amax is not None: self.set_speed(vmax, amax)
        return self.name
    def set_here(self, load): self.state = load          # declare current position (drivers may also reset the counter)
    def move_rel(self, deg): raise NotImplementedError   # must BLOCK until the move is finished
    def stop(self): self._abort = True
    def close(self): pass
    def set_speed(self, vmax, amax): pass                 # driver units
    def position_deg(self): return None                   # None = unknown

    def jog(self, deg):
        self._abort = False
        self.move_rel(deg)
        self.state = "unknown"

    def state_from_position(self, tol=2.0):
        p = self.position_deg()
        if p is None: return self.state
        if abs(p) <= tol: return "hot"
        if abs(p - self.angle) <= tol: return "cold"
        return "unknown"

    def goto(self, load):
        if load == self.state: return False
        self._abort = False
        p = self.position_deg()
        if p is not None:                      # position known -> exact move to 0 / +angle
            self.move_rel((self.angle if load == "cold" else 0.0) - p)
        elif self.state == "unknown":
            raise RuntimeError("Mirror position unknown - set HOT/COLD first")
        else:
            self.move_rel(self.angle if load == "cold" else -self.angle)
        self.state = load
        return True


class DemoMotor(MotorSwitch):
    name = "DEMO motor"
    def __init__(self): super().__init__(); self.pos = 0.0
    def move_rel(self, deg):
        t = time.time()
        while time.time() - t < 0.8:          # fake 0.8 s move
            if self._abort: raise InterruptedError("Motor stopped")
            time.sleep(0.05)
        self.pos += deg
    def position_deg(self): return self.pos
    def set_here(self, load):
        self.pos = 0.0 if load == "hot" else self.angle; self.state = load


# ----------------------------------------------------------------- files
def append_csv(path, a: Acq):
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.writer(f, delimiter=";")
        if new:
            w.writerow(["time", "freq_GHz", "rep", "P_hot_dBm", "std_hot_dB", "P_cold_dBm", "std_cold_dB",
                        "T_hot_K", "T_cold_K", "Y_dB", "T_rx_K", "NF_dB"])
        w.writerow([a.time, a.freq, a.rep, f"{a.p_hot:.4f}", f"{a.s_hot:.4f}", f"{a.p_cold:.4f}",
                    f"{a.s_cold:.4f}", a.t_hot, a.t_cold, f"{a.y_db:.4f}", f"{a.trx:.2f}", f"{a.nf:.3f}"])


def export_xlsx(template, out, acqs, label="", if_freq=None):
    """Fill the 'Y-factor' sheet of the template (live formulas) + a 'Sweep summary' sheet."""
    wb = load_workbook(template)
    ws = wb["Y-factor"]
    F = "Arial"; blue = Font(name=F, color="0000FF"); blk = Font(name=F); b = Font(name=F, bold=True)
    yel = PatternFill("solid", fgColor="FFFF99"); hdr = PatternFill("solid", fgColor="D9E1F2")
    thin = Side(style="thin", color="BFBFBF"); bd = Border(left=thin, right=thin, top=thin, bottom=thin)
    fmts = dict(B="0.000", C="0.0", D="0.0", E="0.000", F="0.000", G="0.000E+00", H="0.000E+00",
                I="0.0000", J="0.000", K="0.0", L="0.00")
    first, last_tpl = 10, 59
    n_rows = max(len(acqs), last_tpl - first + 1)
    # move footer notes below the data if the table grows
    foot = [ws.cell(r, 1).value for r in (61, 62)]
    for r in (61, 62):
        ws.cell(r, 1).value = None
    for i in range(n_rows):
        r = first + i
        for col in "ABCDEFM":
            ws[f"{col}{r}"].fill = yel; ws[f"{col}{r}"].font = blue
        for col in "ABCDEFM":
            ws[f"{col}{r}"].value = None
        g = f'IF(OR(E{r}="",F{r}=""),""'
        ws[f"G{r}"] = f'=IF(E{r}="","",10^((E{r}-30)/10))'
        ws[f"H{r}"] = f'=IF(F{r}="","",10^((F{r}-30)/10))'
        ws[f"I{r}"] = f"={g},G{r}/H{r})"
        ws[f"J{r}"] = f"={g},E{r}-F{r})"
        ws[f"K{r}"] = f'={g},IF(I{r}<=1,"Y<=1",(C{r}-I{r}*D{r})/(I{r}-1)))'
        ws[f"L{r}"] = f'=IF(ISNUMBER(K{r}),10*LOG10(1+K{r}/$B$5),"")'
        for col in "GHIJKL": ws[f"{col}{r}"].font = blk
        for col, fm in fmts.items(): ws[f"{col}{r}"].number_format = fm
        for j in range(1, 14): ws.cell(r, j).border = bd
        if i < len(acqs):
            a = acqs[i]
            ws[f"A{r}"] = f"{label} rep{a.rep}".strip()
            ws[f"B{r}"], ws[f"C{r}"], ws[f"D{r}"] = a.freq, a.t_hot, a.t_cold
            ws[f"E{r}"], ws[f"F{r}"] = round(a.p_hot, 4), round(a.p_cold, 4)
            ws[f"M{r}"] = f"{a.time} | std H/C {a.s_hot:.3f}/{a.s_cold:.3f} dB"
        else:
            ws[f"C{r}"], ws[f"D{r}"] = "=$B$3", "=$B$4"
    end = first + n_rows - 1
    for k, txt in enumerate(foot):
        ws.cell(end + 2 + k, 1, txt).font = Font(name=F, italic=True)
    if if_freq:
        ws["A8"] = f"Power-meter cal-factor frequency: {if_freq} GHz"; ws["A8"].font = Font(name=F, italic=True)

    # summary sheet with live formulas
    if "Sweep summary" in wb.sheetnames:
        del wb["Sweep summary"]
    s = wb.create_sheet("Sweep summary", 1)
    s["A1"] = "Sweep summary (means over repetitions, from 'Y-factor')"; s["A1"].font = Font(name=F, bold=True, size=14)
    heads = ["Freq (GHz)", "N acq", "Mean Y (dB)", "Mean T_rx (K)", "NF of mean T_rx (dB)"]
    for j, h in enumerate(heads, 1):
        c = s.cell(3, j, h); c.font = b; c.fill = hdr; c.border = bd
    rng = lambda col: f"'Y-factor'!${col}${first}:${col}${end}"
    for i, f in enumerate(sorted({a.freq for a in acqs})):
        r = 4 + i
        s[f"A{r}"] = f; s[f"A{r}"].number_format = "0.000"; s[f"A{r}"].font = blue
        s[f"B{r}"] = f"=COUNTIFS({rng('B')},A{r},{rng('E')},\"<>\")"
        s[f"C{r}"] = f"=IFERROR(AVERAGEIFS({rng('J')},{rng('B')},A{r}),\"\")"
        s[f"D{r}"] = f"=IFERROR(AVERAGEIFS({rng('K')},{rng('B')},A{r}),\"\")"
        s[f"E{r}"] = f"=IF(ISNUMBER(D{r}),10*LOG10(1+D{r}/'Y-factor'!$B$5),\"\")"
        for col, fm in zip("CDE", ["0.000", "0.0", "0.00"]): s[f"{col}{r}"].number_format = fm
        for col in "BCDE": s[f"{col}{r}"].font = Font(name=F, color="008000")
        for j in range(1, 6): s.cell(r, j).border = bd
    for col, w in zip("ABCDE", [12, 8, 13, 15, 20]): s.column_dimensions[col].width = w
    wb.save(out)
    return out


def now(): return datetime.datetime.now().isoformat(timespec="seconds")

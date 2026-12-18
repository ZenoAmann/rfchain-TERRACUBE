"""
VCO / synthesizer back-ends for the VCO tab (ADF4371 eval board on SDP-S).

  ManualVco : you set the frequency in ACE, the GUI waits for "Continue" (Space)
  DemoVco   : simulated, to test the GUI
  AceVco    : drives ACE (running in background) through its IPC remote-control server
              -> ACE: Tools > Settings > IPC Server = enabled (port 2357)
              -> pip install pythonnet
              -> set_frequency() is completed from a macro recorded in ACE (see below)
"""
import math, sys, time


class VcoBase:
    name = "generic"
    needs_user = False            # True = the sweep waits for the user at each frequency

    def connect(self): return self.name
    def set_frequency(self, f_ghz): raise NotImplementedError
    def set_output(self, port, power_dbm, enable): pass
    def is_locked(self): return None      # None = unknown
    def close(self): pass


class ManualVco(VcoBase):
    name = "Manual (frequency set in ACE)"
    needs_user = True
    def set_frequency(self, f_ghz): pass


class DemoVco(VcoBase):
    name = "DEMO VCO"
    def __init__(self): self.f, self.p, self.on = 5.0, 5.0, True
    def set_frequency(self, f_ghz): time.sleep(0.05); self.f = f_ghz
    def set_output(self, port, power_dbm, enable): self.p, self.on = power_dbm, enable
    def is_locked(self): return True
    def power_at(self, f):          # fake P(f): slope + ripple
        return (self.p - 0.6 * f + 0.8 * math.sin(3 * f)) if self.on else -70.0


class AceVco(VcoBase):
    """ADF4371 eval board (SDP-S) driven through ACE's IPC remote-control server.
    Commands taken from the recorded macro ACE-macro-1-VCO.acemacro:
        context  Subsystem_1.ADF4371 Board.ADF4371
        SetDecimalParameter("virtual-parameter-VCOfreq", <Hz>, -1)  then  @ApplyAllSettings
        ReadRegister(0x7C) bit0 = lock detect
    Register details from the ADF4371 datasheet (Rev. A).
    """
    name = "ADF4371 via ACE remote"
    ACE_CLIENT = r"C:\Program Files (x86)\Analog Devices\ACE\Client"
    CONTEXT = r"\System\Subsystem_1\ADF4371 Board\ADF4371"
    MULT = {0: 1, 1: 2, 2: 4, 3: 1}                # RF8, RF16 (x2), RF32 (x4), RFAUX8
    RANGE = {0: (4, 8), 1: (8, 16), 2: (16, 32), 3: (4, 8)}   # GHz, without output divider
    POWER_CODE = {-4: 0, -1: 1, 2: 2, 5: 3}       # REG0025[1:0]

    def __init__(self, host="localhost:2357", log=print):
        self.host, self.client, self.log = host, None, log
        self.port, self.power, self.enable = 2, 5, True    # default: RF32 output
        self.optimize_x4 = True                             # datasheet Table 8 filter/bias for RF32
        self.bad_fields, self.warnings = set(), []
        self.bad_lock = set()                              # lock-read methods refused by ACE

    # -------------------------------------------------------- remote-control plumbing
    def connect(self):
        import clr                                        # pythonnet
        if self.ACE_CLIENT not in sys.path: sys.path.append(self.ACE_CLIENT)
        clr.AddReference("AnalogDevices.Csa.Remoting.Clients")
        import AnalogDevices.Csa.Remoting.Clients as adrc
        self.manager = adrc.ClientManager.Create()
        self.client = self.manager.CreateRequestClient(self.host)
        self.client.ContextPath = self.CONTEXT
        try:
            lk = "locked" if self.is_locked() else "NOT locked"
        except Exception as e:
            lk = f"lock read unavailable ({e})"
        return f"ACE remote @ {self.host} - ADF4371, {lk}"

    def _call(self, method, *args):
        """ACE remote methods take strings; try strings first, then native types."""
        f = getattr(self.client, method)
        try:
            return f(*[str(a) for a in args])
        except Exception as e1:
            try:
                return f(*args)
            except Exception:
                raise RuntimeError(f"ACE {method}{args} failed: {e1}")

    def set_field(self, name, value):
        # bitfields by their datasheet names (macro 2: SetIntParameter("X4_EN", 1, -1))
        self._call("SetIntParameter", name, int(value), -1)

    def set_field_opt(self, name, value):
        """Optional setting: a name ACE does not know is reported once, then skipped."""
        if name in self.bad_fields: return
        try:
            self.set_field(name, value)
        except Exception as e:
            self.bad_fields.add(name)
            self.warnings.append(f"ACE does not know '{name}' - skipped from now on ({str(e).splitlines()[0][:120]})")

    def pop_warnings(self):
        w, self.warnings = self.warnings, []
        return w

    def read_reg(self, addr):
        return self._to_int(self._call("ReadRegister", hex(addr)))

    # -------------------------------------------------------- synthesizer API
    def set_output(self, port, power_dbm, enable):
        self.port, self.power, self.enable = port, power_dbm, enable

    def set_frequency(self, f_ghz):
        lo, hi = self.RANGE[self.port]
        if not lo <= f_ghz <= hi:
            raise ValueError(f"{f_ghz:g} GHz outside {lo}-{hi} GHz for this output")
        en = 1 if self.enable else 0
        # outputs (macro 2): only the selected path on; RF8 off when using x2/x4
        self.set_field("RF_EN", en if self.port in (0, 3) else 0)
        self.set_field_opt("X2_EN", en if self.port == 1 else 0)
        self.set_field("X4_EN", en if self.port == 2 else 0)
        self.set_field("RF_OUT_POWER", self.POWER_CODE.get(self.power, 3))
        if self.port == 2 and self.optimize_x4:
            # datasheet Table 8: auto tracking is not optimal for the quadrupler -> manual filter / bias
            for f_max, band, bias in ((18, 7, 3), (19, 3, 3), (20.5, 1, 0), (26, 0, 0), (1e9, 0, 1)):
                if f_ghz < f_max: break
            self.set_field_opt("TRACKING_FILTER_MUX_SEL", 1)
            self.set_field_opt("BAND_SEL_X4", band)
            self.set_field_opt("BIAS_X4", bias)           # ACE name (macro 3), datasheet: BIAS_SEL_X4
        else:
            self.set_field_opt("TRACKING_FILTER_MUX_SEL", 0)
        f_vco = f_ghz / self.MULT[self.port]
        self._call("SetDecimalParameter", "virtual-parameter-VCOfreq", int(round(f_vco * 1e9)), -1)
        self._call("Run", "@ApplyAllSettings")             # ACE computes INT/FRAC and writes every register

    @staticmethod
    def _to_int(r):
        """ACE may return '0x1', '1', '01', 1 ... -> int."""
        t = str(r).strip().lower()
        if t.startswith("0x"): return int(t, 16)
        try: return int(t)              # decimal ("01" ok here, not with int(t, 0))
        except ValueError: return int(t, 16)

    def is_locked(self):
        """1) @LockReadback (what ACE's 'Check Lock' does) 2) LOCK_DETECT_READBACK field 3) REG007C bit0."""
        errs = []
        try: self._call("Run", "@LockReadback")
        except Exception as e: errs.append(f"LockReadback: {e}")
        for how, fn in (("ReadRegister 0x7C", lambda: self._call("ReadRegister", "0x7C")),
                        ("GetIntParameter LOCK_DETECT_READBACK", lambda: self._call("GetIntParameter", "LOCK_DETECT_READBACK", -1))):
            if how in self.bad_lock: continue          # failed once -> never retried (avoids ACE error pop-ups)
            try:
                raw = fn()
                v = self._to_int(raw) & 1
                if not getattr(self, "_lock_logged", False):      # show once what ACE returns (diagnosis)
                    self.warnings.append(f"lock read via {how}: raw = {raw!r} -> {'LOCKED' if v else 'unlocked'}")
                    self._lock_logged = True
                return bool(v)
            except Exception as e:
                self.bad_lock.add(how)
                errs.append(f"{how}: {str(e).splitlines()[0][:100]}")
        if not getattr(self, "_lock_err_logged", False):
            self.warnings.append("lock read failed: " + " | ".join(errs)); self._lock_err_logged = True
        return None

    def close(self):
        self.client = None

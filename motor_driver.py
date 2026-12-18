"""
Hot/cold mirror switch - Trinamic stepper module, TMCL binary protocol over serial.
Based on the intern's code (code_final.py / def_du_0.py), made robust:
  - absolute positions: HOT = 0 usteps, COLD = +angle  (no error accumulation)
  - waits for 'target position reached' (GAP 8) instead of fixed sleeps
  - checks every reply status (100 = OK)
  - zero = SAP 0 (target) AND SAP 1 (actual) so the motor cannot jump to an old target
Requires: conda install pyserial
"""
import time
import serial
from rfchain_core import MotorSwitch


def list_ports():
    from serial.tools import list_ports as lp
    return [p.device for p in lp.comports()]

PORT = "COM3"
BAUD = 9600
ADDR = 1            # TMCL module address
MOTOR = 0           # axis
FULL_STEPS = 200    # steps / rev of the motor
GEAR = 1.0          # motor turns per mirror turn (1 = mirror directly on the shaft)
MOVE_TIMEOUT = 20.0 # s

# TMCL instructions / parameters
ROR, ROL, MST, MVP, SAP, GAP = 1, 2, 3, 4, 5, 6
P_TARGET, P_ACTUAL, P_VMAX, P_AMAX, P_REACHED, P_USTEP = 0, 1, 4, 5, 8, 140


class TMCLError(RuntimeError):
    pass


class Motor(MotorSwitch):
    name = "Trinamic TMCL"

    def __init__(self, port=PORT, baud=BAUD, addr=ADDR, full_steps=FULL_STEPS, gear=GEAR):
        super().__init__()
        self.port, self.baud, self.ser = port, baud, None
        self.addr, self.full_steps, self.gear = addr, full_steps, gear
        self.usteps = 256

    # ---------------------------------------------------------------- low level
    def cmd(self, instr, typ, value=0, motor=MOTOR):
        body = bytes([self.addr, instr, typ, motor]) + int(value).to_bytes(4, "big", signed=True)
        self.ser.reset_input_buffer()
        self.ser.write(body + bytes([sum(body) & 0xFF]))
        r = self.ser.read(9)
        if len(r) != 9:
            raise TMCLError(f"No/short reply to instr {instr} type {typ}: {r!r}")
        if (sum(r[:8]) & 0xFF) != r[8]:
            raise TMCLError(f"Bad reply checksum: {r!r}")
        if r[2] not in (100, 101):
            raise TMCLError(f"TMCL error status {r[2]} (instr {instr} type {typ})")
        return int.from_bytes(r[4:8], "big", signed=True)

    def gap(self, typ): return self.cmd(GAP, typ)
    def sap(self, typ, v): return self.cmd(SAP, typ, v)

    def deg_to_usteps(self, deg):
        return round(deg / 360.0 * self.full_steps * self.usteps * self.gear)

    def position_deg(self):
        return self.gap(P_ACTUAL) * 360.0 / (self.full_steps * self.usteps * self.gear)

    def set_speed(self, vmax, amax):
        """Max positioning speed (param 4) and acceleration (param 5), TMCL internal units (check module limits)."""
        self.sap(P_VMAX, int(vmax)); self.sap(P_AMAX, int(amax))

    def get_speed(self):
        return self.gap(P_VMAX), self.gap(P_AMAX)

    # ---------------------------------------------------------------- MotorSwitch API
    def connect(self, vmax=None, amax=None):
        """Open the port and apply the user's speed / acceleration immediately."""
        self.ser = serial.Serial(self.port, self.baud, timeout=1)
        time.sleep(0.5)
        res = self.gap(P_USTEP)                 # 0..8 -> 1..256 microsteps
        self.usteps = 2 ** res
        if vmax is not None and amax is not None:
            self.set_speed(vmax, amax)          # module uses the GUI settings from the first move
        pos = self.gap(P_ACTUAL)
        self.state = self.state_from_position()   # from the module's counter (valid only if not power-cycled)
        return f"{self.name} on {self.port}, {self.usteps} usteps, pos = {pos} usteps ({self.state})"

    def wait_reached(self, timeout=MOVE_TIMEOUT):
        t = time.time()
        while True:
            if self._abort:
                self.cmd(MST, 0); raise InterruptedError("Motor stopped")
            if self.gap(P_REACHED) == 1:
                return
            if time.time() - t > timeout:
                self.cmd(MST, 0); raise TMCLError("Move timeout")
            time.sleep(0.05)

    def move_abs_usteps(self, target):
        self._abort = False
        self.cmd(MVP, 0, target)               # MVP ABS
        self.wait_reached()

    def move_rel(self, deg):
        self._abort = False
        self.cmd(MVP, 1, self.deg_to_usteps(deg))   # MVP REL
        self.wait_reached()

    def goto(self, load):
        # absolute positions: HOT = 0, COLD = +angle
        if load == self.state: return False
        self.move_abs_usteps(0 if load == "hot" else self.deg_to_usteps(self.angle))
        self.state = load
        return True

    def set_here(self, load):
        """Declare the current mirror position as HOT (pos 0) or COLD (pos +angle). Same as def_du_0.py for HOT."""
        p = 0 if load == "hot" else self.deg_to_usteps(self.angle)
        self.cmd(MST, 0)
        self.sap(P_TARGET, p)   # target first, otherwise the module may drive back to the old target
        self.sap(P_ACTUAL, p)
        self.state = load

    def stop(self):
        super().stop()
        try:
            if self.ser: self.cmd(MST, 0)
        except Exception:
            pass

    def close(self):
        if self.ser:
            try: self.cmd(MST, 0)
            finally: self.ser.close(); self.ser = None

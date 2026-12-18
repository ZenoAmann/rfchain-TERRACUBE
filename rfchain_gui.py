"""
RF chain Y-factor acquisition GUI - Agilent/Keysight N1912A
Frequency sweep, M hot/cold repetitions per frequency, live T_rx plot, CSV autosave, Excel export.

conda activate rfchain
conda install -c conda-forge pyside6 pyqtgraph numpy pyvisa pyvisa-py openpyxl
python rfchain_gui.py

Keep rfchain_core.py and RF_chain_Yfactor.xlsx in the same folder.
Shortcut: SPACE = acquire next step.
"""
import sys, os, math, statistics, time
from collections import deque
from PySide6.QtCore import Qt, QThread, Signal, QSettings, QTimer
from PySide6.QtGui import QKeySequence, QShortcut, QFont
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox, QLabel,
    QLineEdit, QPushButton, QComboBox, QSpinBox, QDoubleSpinBox, QCheckBox, QRadioButton,
    QTableWidget, QTableWidgetItem, QProgressBar, QMessageBox, QFileDialog, QPlainTextEdit, QSplitter,
    QHeaderView, QAbstractItemView, QScrollArea, QTabWidget)
import numpy as np
import pyqtgraph as pg
import rfchain_core as core
import vco_tab

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "RF_chain_Yfactor.xlsx")
LAST_SWEEP = "last_sweep.csv"   # autosave of the current/last Y-factor sweep, overwritten each sweep


class Worker(QThread):
    progress = Signal(int, float)
    status = Signal(str)
    done = Signal(float, float)
    failed = Signal(str)

    def __init__(self, meter, n, dt, motor=None, target=None, settle=0.0):
        super().__init__(); self.meter, self.n, self.dt = meter, n, dt; self._stop = False
        self.motor, self.target, self.settle = motor, target, settle

    def stop(self):
        self._stop = True
        if self.motor: self.motor.stop()

    def run(self):
        try:
            if self.motor and self.target:
                self.status.emit(f"Moving mirror -> {self.target.upper()}...")
                if self.motor.goto(self.target):
                    t = time.time()
                    while time.time() - t < self.settle:      # let the signal settle after the move
                        if self._stop: raise InterruptedError("Stopped")
                        time.sleep(0.05)
                self.status.emit(f"Mirror on {self.target.upper()}")
            m, s = core.measure(self.meter, self.n, self.dt, self.progress.emit, lambda: self._stop)
            self.done.emit(m, s)
        except Exception as e:
            self.failed.emit(str(e))


class Led(QLabel):
    COL = {"off": "#9e9e9e", "on": "#27ae60", "busy": "#f39c12", "error": "#c0392b"}
    def __init__(self, text):
        super().__init__(); self.text_ = text; self.set("off")
    def set(self, st, tip=""):
        self.setText(f"<span style='color:{self.COL[st]};font-size:16pt'>●</span> {self.text_}")
        self.setToolTip(tip or st)


class MoveThread(QThread):
    done = Signal(str); failed = Signal(str)
    def __init__(self, func, desc): super().__init__(); self.func, self.desc = func, desc
    def run(self):
        try: self.func(); self.done.emit(self.desc)
        except Exception as e: self.failed.emit(str(e))


class Monitor(QThread):
    """Continuous reading of the meter; paused during acquisitions."""
    reading = Signal(float, float)   # unix time, dBm
    failed = Signal(str)

    def __init__(self, meter, interval):
        super().__init__(); self.meter, self.interval = meter, interval
        self.running, self.paused = True, False

    def run(self):
        while self.running:
            if not self.paused:
                try:
                    self.reading.emit(time.time(), self.meter.read_dbm())
                except Exception as e:
                    self.failed.emit(str(e)); time.sleep(1)
            time.sleep(self.interval)

    def stop(self):
        self.running = False; self.wait(3000)


class LivePlot(pg.PlotWidget):
    """Rolling power-vs-time chart. Grey = monitor, red = HOT acq., blue = COLD acq."""
    def __init__(self):
        super().__init__(axisItems={"bottom": pg.DateAxisItem(orientation="bottom")}); self.setBackground("w")
        self.setLabel("left", "Power", units="dBm"); self.setLabel("bottom", "Time")
        self.getViewBox().setAutoVisible(y=True)   # y autoscale on the visible time window only
        self.showGrid(x=True, y=True, alpha=0.3); self.addLegend(offset=(-10, 10))
        self.span = 120; self.follow = True; self.dirty = False
        self.buf = {k: (deque(maxlen=50000), deque(maxlen=50000)) for k in ("mon", "hot", "cold")}
        self.curves = {
            "mon": self.plot([], [], pen=pg.mkPen((90, 90, 90), width=1), name="monitor"),
            "hot": self.plot([], [], pen=None, symbol="o", symbolSize=5, symbolBrush=(214, 39, 40), symbolPen=None, name="HOT acq."),
            "cold": self.plot([], [], pen=None, symbol="o", symbolSize=5, symbolBrush=(31, 119, 180), symbolPen=None, name="COLD acq."),
        }
        self.default_span = 120
        self.getViewBox().sigRangeChangedManually.connect(self._manual)
        self.timer = QTimer(self); self.timer.timeout.connect(self.refresh); self.timer.start(100)

    followChanged = Signal(bool)

    def _manual(self, mask):
        # mouse zoom/pan. x zoom while following -> keep following with the new width; x pan -> stop following
        if not mask[0] or not self.follow: return
        (x0, x1), _ = self.getViewBox().viewRange()
        w = (x1 - x0) / 1.04   # remove padding
        if abs(w - self.span) / self.span > 0.01:
            self.span = max(w, 0.5)
        else:
            self.followChanged.emit(False)

    def set_follow(self, on):
        self.follow = on

    def set_default_span(self, v):
        self.default_span = self.span = v

    def auto_scale(self):
        self.enableAutoRange(axis="y")
        if self.follow:
            self.span = self.default_span
        else:
            self.enableAutoRange(axis="x")

    def add(self, kind, t, v):
        x, y = self.buf[kind]; x.append(t); y.append(v); self.dirty = True

    def save(self, base):
        """base.csv (all points, time-sorted) + base.png (current view)."""
        import csv, datetime
        from pyqtgraph.exporters import ImageExporter
        rows = sorted((t, k, v) for k, (x, y) in self.buf.items() for t, v in zip(x, y))
        with open(base + ".csv", "w", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["time_iso", "unix_s", "source", "P_dBm", "P_W"])
            for t, k, v in rows:
                w.writerow([datetime.datetime.fromtimestamp(t).isoformat(timespec="milliseconds"),
                            f"{t:.3f}", k, f"{v:.4f}", f"{10 ** ((v - 30) / 10):.4e}"])
        ex = ImageExporter(self.plotItem); ex.parameters()["width"] = 1600; ex.export(base + ".png")
        return len(rows)

    def clear(self):
        for x, y in self.buf.values(): x.clear(); y.clear()
        self.enableAutoRange(axis="y")
        self.dirty = True

    def refresh(self):
        if not self.dirty: return
        for k, (x, y) in self.buf.items(): self.curves[k].setData(np.fromiter(x, float), np.fromiter(y, float))
        if self.follow:
            now = time.time()
            self.setXRange(now - self.span, now, padding=0.02)
        self.dirty = False


class Plot(pg.GraphicsLayoutWidget):
    def __init__(self):
        super().__init__()
        self.setBackground("w")
        blue, red = (31, 119, 180), (214, 39, 40)
        self.p1 = self.addPlot(row=0, col=0); self.p2 = self.addPlot(row=1, col=0)
        self.p2.setXLink(self.p1)
        self.p1.setLabel("left", "T_rx", units="K"); self.p2.setLabel("left", "Y", units="dB")
        self.p2.setLabel("bottom", "Frequency (GHz)")
        for p in (self.p1, self.p2): p.showGrid(x=True, y=True, alpha=0.3)
        self.p1.addLegend(offset=(-10, 10))
        self.t_all = self.p1.plot([], [], pen=None, symbol="o", symbolSize=6, symbolBrush=(*blue, 90),
                                  symbolPen=None, name="each acq.")
        self.t_mean = self.p1.plot([], [], pen=pg.mkPen(blue, width=2), symbol="s", symbolSize=7,
                                   symbolBrush=blue, name="mean ± std")
        self.t_err = pg.ErrorBarItem(x=np.array([]), y=np.array([]), pen=pg.mkPen(blue), beam=0)
        self.p1.addItem(self.t_err)
        self.y_all = self.p2.plot([], [], pen=None, symbol="o", symbolSize=6, symbolBrush=(*red, 90), symbolPen=None)
        self.y_mean = self.p2.plot([], [], pen=pg.mkPen(red, width=2), symbol="s", symbolSize=7, symbolBrush=red)

    def update_data(self, acqs):
        f = np.array([a.freq for a in acqs], float)
        trx = np.array([a.trx for a in acqs], float)
        ydb = np.array([a.y_db for a in acqs], float)
        ok = np.isfinite(trx)
        self.t_all.setData(f[ok], trx[ok]); self.y_all.setData(f, ydb)
        fr = np.unique(f)
        mt = np.array([np.nanmean(trx[f == x]) if np.any(ok & (f == x)) else np.nan for x in fr])
        st = np.array([np.nanstd(trx[f == x], ddof=1) if np.sum(ok & (f == x)) > 1 else 0 for x in fr])
        my = np.array([ydb[f == x].mean() for x in fr])
        good = np.isfinite(mt)
        self.t_mean.setData(fr[good], mt[good]); self.y_mean.setData(fr, my)
        self.t_err.setData(x=fr[good], y=mt[good], height=2 * st[good],
                           beam=0.3 * float(np.min(np.diff(fr))) if len(fr) > 1 else 0.05)


class Main(QMainWindow):
    COLS = ["Freq (GHz)", "Rep", "P_hot (dBm)", "σ hot", "P_cold (dBm)", "σ cold", "Y (dB)", "T_rx (K)", "NF (dB)", "Time"]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("RF chain Y-factor - N1912A")
        self.st = QSettings("RFchain", "YfactorGUI")
        self.meter = None; self.worker = None
        self.acqs = []; self.freqs = []; self.i_f = 0; self.rep = 1; self.phase = "hot"; self.hot = None
        self.csv_path = None
        self._build()
        self._load_settings()
        self._refresh_step()

    # ------------------------------------------------------------ UI
    def _build(self):
        L = QHBoxLayout(); left = QVBoxLayout()

        # connection
        g = QGroupBox("Connection"); gl = QGridLayout(g)
        self.mode = QComboBox(); self.mode.addItems(["LAN (VXI-11)", "LAN (socket 5025)", "USB / VISA string", "Demo (no meter)"])
        self.addr = QLineEdit(); self.addr.setPlaceholderText("IP, or full VISA string for USB")
        self.backend = QComboBox(); self.backend.setEditable(True)
        self.backend.addItems(["default VISA", "@py (pyvisa-py)", r"C:\Windows\System32\agvisa32.dll"])
        self.backend.setToolTip("default VISA, @py, or full path of a VISA DLL (Keysight: agvisa32.dll)")
        self.ch = QComboBox(); self.ch.addItems(["Channel A", "Channel B"])
        self.b_list = QPushButton("List VISA"); self.b_conn = QPushButton("Connect"); self.b_zero = QPushButton("Zero sensor")
        self.idn = QLabel("Not connected"); self.idn.setWordWrap(True)
        for i, (lab, w) in enumerate([("Mode", self.mode), ("Address", self.addr), ("Backend", self.backend), ("Channel", self.ch)]):
            gl.addWidget(QLabel(lab), i, 0); gl.addWidget(w, i, 1, 1, 2)
        gl.addWidget(self.b_list, 4, 0); gl.addWidget(self.b_conn, 4, 1); gl.addWidget(self.b_zero, 4, 2)
        gl.addWidget(self.idn, 5, 0, 1, 3)
        left.addWidget(g)

        # sweep
        g = QGroupBox("Sweep"); gl = QGridLayout(g)
        self.r_lin = QRadioButton("Start / stop / step"); self.r_list = QRadioButton("List"); self.r_lin.setChecked(True)
        self.f0, self.f1, self.df = (self._dsb(0, 2000, 3) for _ in range(3))
        self.flist = QLineEdit(); self.flist.setPlaceholderText("e.g. 10, 12.5, 15")
        self.nrep = QSpinBox(); self.nrep.setRange(1, 100)
        self.nread = QSpinBox(); self.nread.setRange(1, 10000)
        self.dt = self._dsb(0, 10, 3)
        self.th, self.tc = self._dsb(0, 5000, 2), self._dsb(0, 5000, 2)
        self.cal_mode = QComboBox(); self.cal_mode.addItems(["Fixed cal freq (IF)", "Cal freq = sweep freq"])
        self.cal_f = self._dsb(0, 2000, 4)
        self.label = QLineEdit(); self.label.setPlaceholderText("label (e.g. LNA+mixer)")
        rows = [(self.r_lin, None), ("Start (GHz)", self.f0), ("Stop (GHz)", self.f1), ("Step (GHz)", self.df),
                (self.r_list, self.flist), ("Repetitions / freq", self.nrep), ("Readings / acquisition", self.nread),
                ("Delay between readings (s)", self.dt), ("T_hot (K)", self.th), ("T_cold (K)", self.tc),
                ("Sensor cal factor", self.cal_mode), ("Cal freq (GHz)", self.cal_f), ("Label", self.label)]
        for i, (a, w) in enumerate(rows):
            gl.addWidget(a if isinstance(a, QWidget) else QLabel(a), i, 0)
            if w: gl.addWidget(w, i, 1)
        self.b_start = QPushButton("Start / reset sweep"); gl.addWidget(self.b_start, len(rows), 0, 1, 2)
        left.addWidget(g)

        # load switching (motor configured in the "Motor" tab)
        g = QGroupBox("Load switching"); gl = QGridLayout(g)
        self.mot_state = QLabel("Mirror: - (no motor)"); fm = QFont(); fm.setBold(True); self.mot_state.setFont(fm)
        self.auto = QCheckBox("Auto-run: motor switches HOT/COLD (±90°)"); self.auto.setChecked(True)
        self.pause_f = QCheckBox("Pause at each new frequency (set source)"); self.pause_f.setChecked(True)
        gl.addWidget(self.mot_state, 0, 0); gl.addWidget(self.auto, 1, 0); gl.addWidget(self.pause_f, 2, 0)
        left.addWidget(g)
        self.motor = None; self.mover = None; self._stop_auto = False; self._freq_changed = False

        # acquisition
        g = QGroupBox("Acquisition"); gl = QVBoxLayout(g)
        self.step_lbl = QLabel(); f = QFont(); f.setPointSize(13); f.setBold(True); self.step_lbl.setFont(f)
        self.step_lbl.setWordWrap(True)
        self.b_acq = QPushButton("Acquire  [Space]"); self.b_acq.setMinimumHeight(45)
        h = QHBoxLayout(); self.b_stop = QPushButton("Stop"); self.b_redo = QPushButton("Redo HOT"); self.b_skip = QPushButton("Skip freq")
        for b in (self.b_stop, self.b_redo, self.b_skip): h.addWidget(b)
        self.pbar = QProgressBar()
        gl.addWidget(self.step_lbl); gl.addWidget(self.b_acq); gl.addLayout(h); gl.addWidget(self.pbar)
        left.addWidget(g)

        h = QHBoxLayout(); self.b_del = QPushButton("Delete selected rows"); self.b_xlsx = QPushButton("Export Excel…")
        self.b_csv = QPushButton("Save CSV as…")
        h.addWidget(self.b_del); h.addWidget(self.b_csv); h.addWidget(self.b_xlsx); left.addLayout(h)
        left.addStretch()

        # right side: live monitor + sweep plot + table + log
        live = QWidget(); lv = QVBoxLayout(live); lv.setContentsMargins(0, 0, 0, 0); hb = QHBoxLayout()
        self.mon_on = QCheckBox("Live monitor"); self.mon_dt = self._dsb(0.02, 60, 2); self.mon_dt.setValue(0.2)
        self.mon_span = QSpinBox(); self.mon_span.setRange(5, 36000); self.mon_span.setValue(120); self.mon_span.setSuffix(" s window")
        self.mon_follow = QCheckBox("Follow"); self.mon_follow.setChecked(True)
        b_clr = QPushButton("Clear"); b_ay = QPushButton("Auto scale"); b_sv = QPushButton("Save")
        self.mon_val = QLabel("--- dBm"); fv = QFont(); fv.setPointSize(16); fv.setBold(True); self.mon_val.setFont(fv)
        self.mon_stat = QLabel("")
        for w in (self.mon_on, QLabel("every (s)"), self.mon_dt, self.mon_span, self.mon_follow, b_ay, b_sv, b_clr): hb.addWidget(w)
        hb.addStretch(); hb.addWidget(self.mon_stat); hb.addWidget(self.mon_val)
        self.live = LivePlot(); lv.addLayout(hb); lv.addWidget(self.live)
        self.mon = None; self.last = deque(maxlen=20)
        self.mon_on.toggled.connect(self.toggle_monitor)
        self.mon_dt.valueChanged.connect(lambda v: setattr(self.mon, "interval", v) if self.mon else None)
        self.mon_span.valueChanged.connect(self.live.set_default_span)
        self.mon_follow.toggled.connect(self.live.set_follow)
        self.live.followChanged.connect(self.mon_follow.setChecked)
        b_clr.clicked.connect(self.live.clear)
        b_ay.clicked.connect(self.live.auto_scale)
        b_sv.clicked.connect(self.save_live)
        self.plot = Plot()
        self.table = QTableWidget(0, len(self.COLS)); self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.log = QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumBlockCount(1000)
        sp = QSplitter(Qt.Vertical)
        for w in (live, self.plot, self.table, self.log): sp.addWidget(w)
        sp.setSizes([260, 330, 200, 80])

        lw = QWidget(); lw.setLayout(left)
        sc = QScrollArea(); sc.setWidget(lw); sc.setWidgetResizable(True); sc.setFixedWidth(410)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        L.addWidget(sc); L.addWidget(sp, 1)
        c = QWidget(); c.setLayout(L)
        self.tabs = QTabWidget(); self.tabs.addTab(c, "Acquisition"); self.tabs.addTab(self._build_motor_tab(), "Motor")
        self.vco_tab = vco_tab.VcoTab(self, Led); self.tabs.addTab(self.vco_tab, "VCO")
        self.setCentralWidget(self.tabs); self.resize(1350, 950)
        self.led_pm, self.led_mot = Led("Power meter"), Led("Motor")
        self.statusBar().addPermanentWidget(self.led_pm); self.statusBar().addPermanentWidget(self.led_mot)
        self.statusBar().addPermanentWidget(self.vco_tab.led_sb)

        self.b_list.clicked.connect(self.list_visa); self.b_conn.clicked.connect(self.connect_meter)
        self.b_zero.clicked.connect(self.zero); self.b_start.clicked.connect(self.start_sweep)
        self.b_acq.clicked.connect(self.acquire); self.b_stop.clicked.connect(self.stop)
        self.b_redo.clicked.connect(self.redo_hot); self.b_skip.clicked.connect(self.skip_freq)
        self.b_del.clicked.connect(self.delete_rows); self.b_xlsx.clicked.connect(self.export)
        self.b_csv.clicked.connect(self.save_csv_as)
        QShortcut(QKeySequence(Qt.Key_Space), self, activated=self._space)
        self.auto.toggled.connect(self._refresh_step)

    def _build_motor_tab(self):
        w = QWidget(); L = QHBoxLayout(w); col = QVBoxLayout()
        # connection
        g = QGroupBox("Connection"); gl = QGridLayout(g)
        self.mot_type = QComboBox(); self.mot_type.addItems(["None (manual loads)", "Demo motor", "Trinamic TMCL (motor_driver.py)"])
        self.mot_port = QComboBox(); self.mot_port.setEditable(True); b_ports = QPushButton("Refresh ports")
        self.mot_baud = QComboBox(); self.mot_baud.setEditable(True); self.mot_baud.addItems(["9600", "19200", "38400", "57600", "115200"])
        self.mot_addr = QSpinBox(); self.mot_addr.setRange(1, 255)
        self.b_mconn = QPushButton("Connect"); self.mot_id = QLabel("Not connected"); self.mot_id.setWordWrap(True)
        for i, (lab, x) in enumerate([("Driver", self.mot_type), ("Port", self.mot_port), ("Baudrate", self.mot_baud), ("Module address", self.mot_addr)]):
            gl.addWidget(QLabel(lab), i, 0); gl.addWidget(x, i, 1)
        self.led_mot2 = Led("Motor")
        gl.addWidget(b_ports, 1, 2); gl.addWidget(self.b_mconn, 4, 0, 1, 2); gl.addWidget(self.led_mot2, 4, 2)
        gl.addWidget(self.mot_id, 5, 0, 1, 3)
        col.addWidget(g)
        # mechanics / config
        g = QGroupBox("Mechanics & motion"); gl = QGridLayout(g)
        self.mot_steps = QSpinBox(); self.mot_steps.setRange(1, 10000)
        self.mot_gear = self._dsb(0.001, 1000, 4)
        self.mot_angle = self._dsb(-360, 360, 3); self.mot_angle.setSuffix(" °")
        self.mot_settle = self._dsb(0, 60, 2); self.mot_settle.setSuffix(" s")
        self.mot_vmax = QSpinBox(); self.mot_vmax.setRange(1, 1000000)
        self.mot_amax = QSpinBox(); self.mot_amax.setRange(1, 1000000)
        b_speed = QPushButton("Apply speed / accel")
        rows = [("Full steps / rev", self.mot_steps), ("Gear (motor turns / mirror turn)", self.mot_gear),
                ("HOT → COLD angle", self.mot_angle), ("Settle time after move", self.mot_settle),
                ("Max speed (param 4, internal units)", self.mot_vmax), ("Max accel (param 5, internal units)", self.mot_amax)]
        for i, (lab, x) in enumerate(rows): gl.addWidget(QLabel(lab), i, 0); gl.addWidget(x, i, 1)
        gl.addWidget(b_speed, len(rows), 0, 1, 2)
        gl.addWidget(QLabel("Microsteps are read from the module (param 140) at connection."), len(rows) + 1, 0, 1, 2)
        col.addWidget(g); col.addStretch()
        # control
        c2 = QVBoxLayout()
        g = QGroupBox("Position & control"); gl = QGridLayout(g)
        self.mot_state2 = QLabel("Mirror: -"); f = QFont(); f.setPointSize(14); f.setBold(True); self.mot_state2.setFont(f)
        self.mot_pos = QLabel("Position: - °"); b_pos = QPushButton("Read position")
        self.b_mh, self.b_mc = QPushButton("Move → HOT  (0°)"), QPushButton("Move → COLD (+angle)")
        self.b_sh, self.b_sc = QPushButton("Set here = HOT"), QPushButton("Set here = COLD")
        self.b_sh.setToolTip("Declare the current position as HOT (counter = 0), no move")
        self.b_sc.setToolTip("Declare the current position as COLD (counter = +angle), no move")
        self.mot_jog = self._dsb(0.001, 360, 3); self.mot_jog.setSuffix(" °")
        self.b_jm, self.b_jp = QPushButton("Jog −"), QPushButton("Jog +")
        self.b_mstop = QPushButton("STOP"); self.b_mstop.setStyleSheet("background:#c0392b;color:white;font-weight:bold")
        self.b_mstop.setMinimumHeight(40)
        gl.addWidget(self.mot_state2, 0, 0, 1, 3); gl.addWidget(self.mot_pos, 1, 0, 1, 2); gl.addWidget(b_pos, 1, 2)
        gl.addWidget(self.b_mh, 2, 0, 1, 1); gl.addWidget(self.b_mc, 2, 1, 1, 2)
        gl.addWidget(self.b_sh, 3, 0, 1, 1); gl.addWidget(self.b_sc, 3, 1, 1, 2)
        gl.addWidget(QLabel("Jog step"), 4, 0); gl.addWidget(self.mot_jog, 4, 1)
        hj = QHBoxLayout(); hj.addWidget(self.b_jm); hj.addWidget(self.b_jp); gl.addLayout(hj, 5, 0, 1, 3)
        gl.addWidget(self.b_mstop, 6, 0, 1, 3)
        c2.addWidget(g)
        note = QLabel("Workflow: connect → jog until the mirror points at the HOT load → 'Set here = HOT' → "
                      "'Move → COLD' to check the angle. In the Acquisition tab, Auto-run then switches the loads.")
        note.setWordWrap(True); c2.addWidget(note)
        g = QGroupBox("Motor console"); gv = QVBoxLayout(g)
        self.mcons = QPlainTextEdit(); self.mcons.setReadOnly(True); self.mcons.setMaximumBlockCount(2000)
        self.mcons.setStyleSheet("font-family:Consolas,monospace;font-size:9pt")
        bcl = QPushButton("Clear console"); bcl.clicked.connect(self.mcons.clear)
        gv.addWidget(self.mcons); gv.addWidget(bcl); c2.addWidget(g, 1)
        L.addLayout(col, 1); L.addLayout(c2, 1)

        self.b_mconn.clicked.connect(self.connect_motor); b_ports.clicked.connect(self.refresh_ports)
        self.b_mh.clicked.connect(lambda: self.move_motor("hot")); self.b_mc.clicked.connect(lambda: self.move_motor("cold"))
        self.b_sh.clicked.connect(lambda: self.set_motor_state("hot")); self.b_sc.clicked.connect(lambda: self.set_motor_state("cold"))
        self.b_jm.clicked.connect(lambda: self.jog(-1)); self.b_jp.clicked.connect(lambda: self.jog(+1))
        self.b_mstop.clicked.connect(self.stop); b_pos.clicked.connect(self.read_position)
        b_speed.clicked.connect(self.apply_speed); self.mot_angle.valueChanged.connect(self._set_angle)
        self.refresh_ports()
        return w

    def _space(self):
        # Space = acquire in the Acquisition tab, continue the P(f) sweep in the VCO tab
        w = self.tabs.currentWidget()
        if w is self.vco_tab: self.vco_tab.cont()
        elif self.tabs.currentIndex() == 0: self.acquire()

    def _dsb(self, lo, hi, dec):
        w = QDoubleSpinBox(); w.setRange(lo, hi); w.setDecimals(dec); return w

    def msg(self, t): self.log.appendPlainText(f"{core.now()}  {t}")

    def mlog(self, t):
        self.mcons.appendPlainText(f"{core.now()[11:]}  {t}"); self.msg(f"[motor] {t}")

    def set_led(self, which, st, tip=""):
        leds = [self.led_pm] if which == "pm" else [self.led_mot, self.led_mot2]
        for l in leds: l.set(st, tip)

    # ------------------------------------------------------------ settings
    def _load_settings(self):
        s = self.st
        self.mode.setCurrentIndex(int(s.value("mode", 0))); self.addr.setText(s.value("addr", "192.168.1.50"))
        self.backend.setCurrentText(str(s.value("backend", "default VISA"))); self.ch.setCurrentIndex(int(s.value("ch", 0)))
        self.f0.setValue(float(s.value("f0", 10))); self.f1.setValue(float(s.value("f1", 12)))
        self.df.setValue(float(s.value("df", 0.5))); self.flist.setText(s.value("flist", ""))
        self.r_list.setChecked(s.value("uselist", "false") == "true")
        self.nrep.setValue(int(s.value("nrep", 3))); self.nread.setValue(int(s.value("nread", 10)))
        self.dt.setValue(float(s.value("dt", 0.1))); self.th.setValue(float(s.value("th", 295)))
        self.tc.setValue(float(s.value("tc", 77))); self.cal_mode.setCurrentIndex(int(s.value("calmode", 0)))
        self.cal_f.setValue(float(s.value("calf", 1.5))); self.label.setText(s.value("label", ""))
        self.mot_type.setCurrentIndex(int(s.value("mtype", 0))); self.mot_angle.setValue(float(s.value("mangle", 90)))
        self.mot_port.setCurrentText(str(s.value("mport", "COM3"))); self.mot_baud.setCurrentText(str(s.value("mbaud", "9600")))
        self.mot_addr.setValue(int(s.value("maddr", 1))); self.mot_steps.setValue(int(s.value("msteps", 200)))
        self.mot_gear.setValue(float(s.value("mgear", 1.0))); self.mot_vmax.setValue(int(s.value("mvmax", 600)))
        self.mot_amax.setValue(int(s.value("mamax", 100))); self.mot_jog.setValue(float(s.value("mjog", 1.0)))
        self.auto.setChecked(s.value("auto", "true") == "true")
        self.vco_tab.load_settings(s)
        self.mot_settle.setValue(float(s.value("msettle", 1.0))); self.pause_f.setChecked(s.value("pausef", "true") == "true")

    def save_settings(self):
        s = self.st
        for k, v in dict(mode=self.mode.currentIndex(), addr=self.addr.text(), backend=self.backend.currentText(),
                         ch=self.ch.currentIndex(), f0=self.f0.value(), f1=self.f1.value(), df=self.df.value(),
                         flist=self.flist.text(), uselist=str(self.r_list.isChecked()).lower(), nrep=self.nrep.value(),
                         nread=self.nread.value(), dt=self.dt.value(), th=self.th.value(), tc=self.tc.value(),
                         calmode=self.cal_mode.currentIndex(), calf=self.cal_f.value(), label=self.label.text(),
                         mtype=self.mot_type.currentIndex(), mangle=self.mot_angle.value(), msettle=self.mot_settle.value(),
                         pausef=str(self.pause_f.isChecked()).lower(),
                         mport=self.mot_port.currentText(), mbaud=self.mot_baud.currentText(), maddr=self.mot_addr.value(),
                         msteps=self.mot_steps.value(), mgear=self.mot_gear.value(), mvmax=self.mot_vmax.value(),
                         mamax=self.mot_amax.value(), mjog=self.mot_jog.value(), auto=str(self.auto.isChecked()).lower()).items():
            s.setValue(k, v)
        self.vco_tab.save_settings(s)
        s.sync()

    def closeEvent(self, e):
        self.save_settings(); self.vco_tab.shutdown()
        if self.worker and self.worker.isRunning(): self.worker.stop(); self.worker.wait(3000)
        if self.mon: self.mon.stop()
        if self.motor:
            try: self.motor.close()
            except Exception: pass
        if self.meter:
            try: self.meter.close()
            except Exception: pass
        e.accept()

    # ------------------------------------------------------------ meter
    def _backend(self):
        t = self.backend.currentText().strip()
        if t.startswith("@py"): return "@py"
        return "" if t.startswith("default") else t

    def list_visa(self):
        try:
            r = core.N1912A.list_resources(self._backend())
            self.msg("VISA resources: " + (", ".join(r) if r else "none"))
            usb = [x for x in r if x.upper().startswith("USB") and any(v in x.upper() for v in ("0X0957", "0X2A8D"))]
            if usb and self.mode.currentIndex() == 2: self.addr.setText(usb[0])
        except Exception as e:
            self.msg(f"List error: {e}")

    def connect_meter(self):
        if self.meter:
            self.mon_on.setChecked(False)
            self.meter.close(); self.meter = None; self.idn.setText("Not connected"); self.b_conn.setText("Connect")
            self.set_led("pm", "off"); return
        m, a = self.mode.currentIndex(), self.addr.text().strip()
        res = {0: f"TCPIP0::{a}::inst0::INSTR", 1: f"TCPIP0::{a}::5025::SOCKET", 2: a, 3: ""}[m]
        meter = core.DemoMeter() if m == 3 else core.N1912A()
        try:
            idn = meter.connect(res, self._backend())
            meter.configure(self.ch.currentIndex() + 1, self.cal_f.value() if self.cal_mode.currentIndex() == 0 else None)
        except Exception as e:
            self.set_led("pm", "error", str(e)); self.msg(f"Meter connection failed: {e}")
            QMessageBox.critical(self, "Connection failed", f"{res}\n\n{e}"); return
        self.meter = meter; self.idn.setText(idn); self.b_conn.setText("Disconnect"); self.msg(f"Connected: {idn}")
        self.set_led("pm", "on", idn)
        self.mon_on.setChecked(True)

    def zero(self):
        if not self.meter: return
        if QMessageBox.question(self, "Zero", "Turn off/disconnect RF from the sensor, then OK.") != QMessageBox.Yes: return
        try: self.meter.zero(); self.msg("Sensor zeroed")
        except Exception as e: self.msg(f"Zero error: {e}")

    # ------------------------------------------------------------ sweep logic
    def _freq_list(self):
        if self.r_list.isChecked():
            return [float(x) for x in self.flist.text().replace(";", ",").split(",") if x.strip()]
        f0, f1, df = self.f0.value(), self.f1.value(), self.df.value()
        if df <= 0: return [f0]
        n = int(math.floor((f1 - f0) / df + 1e-9)) + 1
        return [round(f0 + i * df, 6) for i in range(max(n, 1))]

    def start_sweep(self):
        try: self.freqs = self._freq_list()
        except ValueError: QMessageBox.warning(self, "Sweep", "Invalid frequency list"); return
        if not self.freqs: return
        if self.acqs and QMessageBox.question(self, "Reset", "Clear current data table?") == QMessageBox.Yes:
            self.acqs.clear(); self.table.setRowCount(0); self.plot.update_data([])
        self.i_f, self.rep, self.phase, self.hot = 0, 1, "hot", None
        # one autosave file, overwritten at each new sweep (crash recovery); 'Save CSV as…' keeps a copy
        self.csv_path = os.path.join(HERE, LAST_SWEEP)
        if os.path.exists(self.csv_path): os.remove(self.csv_path)
        self.msg(f"Sweep: {len(self.freqs)} freqs × {self.nrep.value()} reps. Autosave → {LAST_SWEEP} (overwritten next sweep)")
        self._apply_freq(); self._refresh_step()

    def _cur_f(self): return self.freqs[self.i_f] if self.i_f < len(self.freqs) else None

    def _apply_freq(self):
        f = self._cur_f()
        if f is None: return
        if self.meter and self.cal_mode.currentIndex() == 1:
            try: self.meter.set_cal_freq(f)
            except Exception as e: self.msg(f"Cal freq error: {e}")
        if isinstance(self.meter, core.DemoMeter): self.meter.f = f

    def _refresh_step(self):
        f = self._cur_f()
        if not self.freqs:
            self.step_lbl.setText("Define the sweep and press Start"); self.b_acq.setEnabled(False); return
        if f is None:
            self.step_lbl.setText("Sweep finished ✓  → Export Excel"); self.b_acq.setEnabled(False); return
        load = "HOT load" if self.phase == "hot" else "COLD load"
        how = f"Mirror → {load} (motor)" if self.motor else f"Place {load}"
        head = "AUTO · " if self.auto.isChecked() and self.motor else ""
        self.step_lbl.setText(f"{head}Set source to {f:g} GHz\n{how}\n"
                              f"freq {self.i_f + 1}/{len(self.freqs)} · rep {self.rep}/{self.nrep.value()}")
        self.step_lbl.setStyleSheet("color:#c0392b" if self.phase == "hot" else "color:#2471a3")
        busy = bool(self.worker and self.worker.isRunning())
        self.b_acq.setEnabled(not busy); self.b_acq.setText(f"Acquire {load}  [Space]")
        self.b_redo.setEnabled(self.phase == "cold" and not busy)
        self._motor_buttons()

    def acquire(self):
        if not self.b_acq.isEnabled(): return
        if not self.meter: QMessageBox.warning(self, "Meter", "Connect first (or use Demo mode)"); return
        if self.mover and self.mover.isRunning(): return
        if self.vco_tab.busy(): self.msg("P(f) sweep running in the VCO tab."); return
        if self.motor and self.motor.state == "unknown":
            QMessageBox.warning(self, "Motor", "Mirror position unknown: set HOT/COLD in the Motor tab first."); return
        self._stop_auto = False
        if isinstance(self.meter, core.DemoMeter): self.meter.load = self.phase
        self.pbar.setRange(0, self.nread.value()); self.pbar.setValue(0)
        self.worker = Worker(self.meter, self.nread.value(), self.dt.value(),
                             self.motor, self.phase if self.motor else None, self.mot_settle.value())
        self.worker.status.connect(self._on_status)
        self._acq_phase = self.phase
        self.worker.progress.connect(self._on_progress)
        if self.mon: self.mon.paused = True
        self.worker.finished.connect(self._resume_monitor)
        self.worker.done.connect(self._on_done); self.worker.failed.connect(self._on_fail)
        self.worker.finished.connect(self._refresh_step)
        self.worker.finished.connect(self._auto_next)
        self.worker.start(); self._refresh_step()

    def _on_fail(self, e):
        self._stop_auto = True; self.msg(f"Acquisition aborted: {e}")

    def _on_status(self, t):
        self.mlog(t); self.set_led("mot", "busy" if "Moving" in t else "on"); self._show_motor_state()

    def _auto_next(self):
        # auto-run: chain the next step unless stopped, finished, or a new frequency needs the source set
        if not (self.auto.isChecked() and self.motor) or self._stop_auto or self._cur_f() is None:
            if self._cur_f() is None and self.freqs: self.msg("Sweep finished")
            return
        if self._freq_changed and self.pause_f.isChecked():
            self._freq_changed = False
            self.step_lbl.setText(f"⏸ Set source to {self._cur_f():g} GHz\nthen press Acquire / Space to continue")
            QApplication.beep(); return
        self._freq_changed = False
        QTimer.singleShot(100, self.acquire)

    def _on_done(self, m, s):
        f = self._cur_f()
        if self.phase == "hot":
            self.hot = (m, s); self.phase = "cold"
            self.msg(f"{f:g} GHz rep{self.rep} HOT = {m:.3f} dBm (σ {s:.3f})")
            return
        a = core.Acq(f, self.rep, self.hot[0], self.hot[1], m, s, self.th.value(), self.tc.value(), core.now())
        self.acqs.append(a); self._add_row(a)
        self.msg(f"{f:g} GHz rep{self.rep} COLD = {m:.3f} dBm → Y = {a.y_db:.3f} dB, T_rx = {a.trx:.1f} K")
        try: core.append_csv(self.csv_path or os.path.join(HERE, LAST_SWEEP), a)
        except Exception as e: self.msg(f"CSV error: {e}")
        self.plot.update_data(self.acqs)
        self.phase, self.hot = "hot", None
        if self.rep < self.nrep.value(): self.rep += 1
        else:
            self._next_freq()
            if self._cur_f() is None: QTimer.singleShot(300, self.offer_save_csv)   # sweep complete

    def _next_freq(self):
        self.i_f += 1; self.rep = 1; self.phase = "hot"; self.hot = None; self._freq_changed = True
        self._apply_freq()

    def redo_hot(self):
        self.phase, self.hot = "hot", None; self._refresh_step()

    def skip_freq(self):
        if self._cur_f() is None: return
        self.msg(f"Skipped {self._cur_f():g} GHz"); self._next_freq(); self._refresh_step()

    def stop(self):
        self._stop_auto = True
        if self.worker and self.worker.isRunning(): self.worker.stop()
        if self.motor: self.motor.stop()
        self.msg("Stop requested")

    # ------------------------------------------------------------ motor
    def connect_motor(self):
        if self.motor:
            try: self.motor.close()
            except Exception: pass
            self.motor = None; self.b_mconn.setText("Connect"); self.mot_id.setText("Not connected")
            self.set_led("mot", "off"); self.mlog("Disconnected")
            self._show_motor_state(); self._refresh_step(); return
        i = self.mot_type.currentIndex()
        if i == 0:
            self.mlog("Driver = 'None': choose 'Demo motor' or 'Trinamic TMCL' first."); return
        self.mlog(f"Connecting: {self.mot_type.currentText()} port={self.mot_port.currentText()} "
                  f"baud={self.mot_baud.currentText()} addr={self.mot_addr.value()} ...")
        self.set_led("mot", "busy"); QApplication.processEvents()
        try:
            if i == 1: m = core.DemoMotor()
            else:
                import importlib, motor_driver; importlib.reload(motor_driver)
                m = motor_driver.Motor(self.mot_port.currentText().strip(), int(self.mot_baud.currentText()),
                                       self.mot_addr.value(), self.mot_steps.value(), self.mot_gear.value())
            m.angle = self.mot_angle.value()
            ident = m.connect(self.mot_vmax.value(), self.mot_amax.value())   # user speed/accel applied at once
        except Exception as e:
            self.set_led("mot", "error", str(e)); self.mlog(f"CONNECTION FAILED: {type(e).__name__}: {e}")
            if isinstance(e, ModuleNotFoundError): self.mlog("-> install it in the env: conda install pyserial")
            return
        self.motor = m; self.b_mconn.setText("Disconnect"); self.mot_id.setText(ident)
        self.set_led("mot", "on", ident); self.mlog(f"Connected: {ident}")
        self.mlog(f"Settings applied: speed {self.mot_vmax.value()}, accel {self.mot_amax.value()}, "
                  f"angle {self.mot_angle.value():g}°, settle {self.mot_settle.value():g} s")
        self.save_settings()                                   # remembered for the next session
        self.read_position()
        if self.motor.state == "unknown":
            QMessageBox.warning(self, "Motor", "Mirror position unknown: place it on HOT (or COLD) and press 'Set as HOT/COLD'.")
        self._show_motor_state(); self._refresh_step()

    def refresh_ports(self):
        try:
            from serial.tools import list_ports
        except Exception as e:
            self.mlog(f"pyserial missing ({e}) -> conda install pyserial"); return
        ports = [p.device for p in list_ports.comports()]
        cur = self.mot_port.currentText(); self.mot_port.clear(); self.mot_port.addItems(ports)
        self.mot_port.setCurrentText(cur)
        self.mlog("Serial ports: " + (", ".join(ports) if ports else "none found"))

    def _set_angle(self, v):
        if self.motor: self.motor.angle = v

    def _busy(self):
        return bool((self.worker and self.worker.isRunning()) or (self.mover and self.mover.isRunning()))

    def _check_motor(self):
        if not self.motor: self.mlog("Not connected."); return False
        if self._busy(): self.mlog("Busy (move or acquisition running)."); return False
        return True

    def _run_move(self, func, desc):
        if not self._check_motor(): return
        self.mlog(f"{desc} ..."); self.set_led("mot", "busy")
        self.mover = MoveThread(func, desc)
        self.mover.done.connect(self._on_moved); self.mover.failed.connect(self._on_move_fail)
        self.mover.finished.connect(self._motor_buttons); self.mover.finished.connect(self.read_position)
        self.mover.start(); self._motor_buttons()

    def jog(self, sign):
        d = sign * self.mot_jog.value()
        self._run_move(lambda: self.motor.jog(d), f"jog {d:+g}°")

    def read_position(self):
        if not self.motor: self.mlog("Not connected."); return
        if self.worker and self.worker.isRunning(): return
        try:
            p = self.motor.position_deg()
            self.mot_pos.setText("Position: unknown" if p is None else f"Position: {p:.3f} °")
            if p is not None: self.mlog(f"Position = {p:.3f}°")
            if self.motor.state == "unknown" or p is not None: self.motor.state = self.motor.state_from_position()
        except Exception as e:
            self.mlog(f"Read position: {e}"); self.set_led("mot", "error", str(e))
        self._show_motor_state()

    def apply_speed(self):
        if not self.motor: self.mlog("Not connected."); return
        try: self.motor.set_speed(self.mot_vmax.value(), self.mot_amax.value()); self.mlog(f"Speed {self.mot_vmax.value()} / accel {self.mot_amax.value()} applied")
        except Exception as e: self.mlog(f"Apply speed FAILED: {e}")

    def move_motor(self, target):
        if not self._check_motor(): return
        self.mlog(f"Move -> {target.upper()} ..."); self.set_led("mot", "busy")
        self.mover = MoveThread(lambda: self.motor.goto(target), target)
        self.mover.done.connect(self._on_moved); self.mover.failed.connect(self._on_move_fail)
        self.mover.finished.connect(self._motor_buttons); self.mover.finished.connect(self.read_position)
        self.mover.start(); self._motor_buttons()

    def _on_moved(self, t): self.mlog(f"{t} done"); self.set_led("mot", "on"); self._show_motor_state()
    def _on_move_fail(self, e): self.mlog(f"MOVE FAILED: {e}"); self.set_led("mot", "error", e); self._show_motor_state()

    def set_motor_state(self, load):
        if not self._check_motor(): return
        try: self.motor.set_here(load); self.mlog(f"Current position declared as {load.upper()}")
        except Exception as e: self.mlog(f"Set {load.upper()} FAILED: {e}")
        self.read_position()

    def _show_motor_state(self):
        for lab in (self.mot_state, self.mot_state2):
            if not self.motor: lab.setText("Mirror: - (no motor)"); lab.setStyleSheet(""); continue
            st = self.motor.state
            lab.setText(f"Mirror: {st.upper()}")
            lab.setStyleSheet({"hot": "color:#c0392b", "cold": "color:#2471a3"}.get(st, "color:#b9770e"))

    def _motor_buttons(self):
        busy = self._busy()
        for b in (self.b_mh, self.b_mc, self.b_sh, self.b_sc, self.b_jm, self.b_jp): b.setEnabled(not busy)
        self.auto.setEnabled(bool(self.motor))
        for x in (self.mot_type, self.mot_port, self.mot_baud, self.mot_addr, self.mot_steps, self.mot_gear):
            x.setEnabled(self.motor is None)

    # ------------------------------------------------------------ live monitor
    def toggle_monitor(self, on):
        if self.mon: self.mon.stop(); self.mon = None
        if on:
            if not self.meter: self.mon_on.setChecked(False); return
            self.mon = Monitor(self.meter, self.mon_dt.value())
            self.mon.reading.connect(self._on_mon)
            self.mon.failed.connect(self._on_mon_fail)
            self.mon.start()

    def save_live(self):
        out, _ = QFileDialog.getSaveFileName(self, "Save live graph",
                                             os.path.join(HERE, f"live_{core.now()[:19].replace(':', '')}"), "CSV + PNG (*.csv)")
        if not out: return
        base = os.path.splitext(out)[0]
        try:
            n = self.live.save(base); self.msg(f"Live data saved: {n} points → {base}.csv / .png")
        except PermissionError:
            QMessageBox.warning(self, "Save", "File is open in another program.")
        except Exception as e:
            QMessageBox.critical(self, "Save", str(e))

    def _on_mon(self, t, v): self._live_point("mon", v, t)
    def _on_mon_fail(self, e): self.msg(f"Monitor: {e}")
    def _on_progress(self, i, v): self.pbar.setValue(i); self._live_point(self._acq_phase, v)
    def _resume_monitor(self):
        if self.mon: self.mon.paused = False

    def _live_point(self, kind, v, t=None):
        self.live.add(kind, t or time.time(), v)
        self.last.append(v)
        self.mon_val.setText(f"{v:.3f} dBm  |  {core.dbm_to_w(v):.3e} W")
        if len(self.last) > 1:
            self.mon_stat.setText(f"σ(last {len(self.last)}) = {statistics.stdev(self.last):.3f} dB   ")

    # ------------------------------------------------------------ table / export
    def _add_row(self, a):
        r = self.table.rowCount(); self.table.insertRow(r)
        vals = [f"{a.freq:g}", a.rep, f"{a.p_hot:.3f}", f"{a.s_hot:.3f}", f"{a.p_cold:.3f}", f"{a.s_cold:.3f}",
                f"{a.y_db:.3f}", f"{a.trx:.1f}", f"{a.nf:.2f}", a.time]
        for j, v in enumerate(vals): self.table.setItem(r, j, QTableWidgetItem(str(v)))
        self.table.scrollToBottom()

    def delete_rows(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows: self.table.removeRow(r); del self.acqs[r]
        self.plot.update_data(self.acqs)

    def offer_save_csv(self):
        if QMessageBox.question(self, "Sweep finished",
                                f"Sweep finished. Save the CSV under a new name?\n"
                                f"(otherwise it stays in {LAST_SWEEP} until the next sweep)") == QMessageBox.Yes:
            self.save_csv_as()

    def save_csv_as(self):
        src = self.csv_path or os.path.join(HERE, LAST_SWEEP)
        if not os.path.exists(src): self.msg("No sweep data to save yet."); return
        out, _ = QFileDialog.getSaveFileName(self, "Save sweep CSV",
                                             os.path.join(HERE, f"sweep_{core.now()[:16].replace(':', '')}.csv"), "CSV (*.csv)")
        if not out: return
        import shutil; shutil.copyfile(src, out)
        self.msg(f"CSV saved → {out}")

    def export(self):
        if not self.acqs: return
        if not os.path.exists(TEMPLATE):
            QMessageBox.warning(self, "Export", f"Template not found:\n{TEMPLATE}"); return
        out, _ = QFileDialog.getSaveFileName(self, "Export", os.path.join(HERE, f"sweep_{core.now()[:16].replace(':', '')}.xlsx"), "Excel (*.xlsx)")
        if not out: return
        try:
            core.export_xlsx(TEMPLATE, out, self.acqs, self.label.text(),
                             self.cal_f.value() if self.cal_mode.currentIndex() == 0 else None)
            self.msg(f"Exported → {out}")
        except PermissionError:
            QMessageBox.warning(self, "Export", "File is open in Excel - close it or choose another name.")
        except Exception as e:
            QMessageBox.critical(self, "Export", str(e))


if __name__ == "__main__":
    import traceback
    app = QApplication(sys.argv)
    w = Main(); w.show()
    def hook(t, v, tb):
        txt = "".join(traceback.format_exception(t, v, tb)); print(txt, file=sys.stderr)
        try: w.msg("ERROR: " + txt); w.mcons.appendPlainText("ERROR: " + txt)
        except Exception: pass
    sys.excepthook = hook
    sys.exit(app.exec())

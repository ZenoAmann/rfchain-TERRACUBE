"""VCO tab: ADF4371 control + P(f) characterisation with the power meter."""
import os, csv, time, threading
import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox, QLabel, QLineEdit, QPushButton, QComboBox,
    QSpinBox, QDoubleSpinBox, QCheckBox, QProgressBar, QPlainTextEdit, QSplitter, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QScrollArea, QFileDialog, QMessageBox)
import rfchain_core as core
import vco_driver as vd

HERE = os.path.dirname(os.path.abspath(__file__))
LAST_PF = "last_Pf.csv"         # autosave of the current/last P(f) run, overwritten each run
OUTPUTS = ["RF8 (VCO, 4-8 GHz)", "RF16 (x2, 8-16 GHz)", "RF32 (x4, 16-32 GHz)", "RFAUX8 (4-8 GHz)"]
POWERS = [-4, -1, 2, 5]   # dBm, ADF4371 RF8 output power settings


class SweepThread(QThread):
    point = Signal(float, float, float, object)   # f GHz, P dBm, std dB, locked (bool/None)
    need_user = Signal(float)                     # manual mode: ask the user to set f in ACE
    status = Signal(str)
    progress = Signal(int)

    def __init__(self, meter, vco, freqs, n, dt, settle, calfollow):
        super().__init__()
        self.meter, self.vco, self.freqs = meter, vco, freqs
        self.n, self.dt, self.settle, self.calfollow = n, dt, settle, calfollow
        self._stop = False
        self.go = threading.Event()               # released by "Continue" in manual mode

    def stop(self):
        self._stop = True; self.go.set()

    def run(self):
        demo = isinstance(self.vco, vd.DemoVco) and isinstance(self.meter, core.DemoMeter)
        try:
            for i, f in enumerate(self.freqs):
                if self._stop: break
                if self.vco.needs_user:
                    self.go.clear(); self.need_user.emit(f); self.go.wait()
                    if self._stop: break
                else:
                    self.status.emit(f"Setting VCO to {f:g} GHz"); self.vco.set_frequency(f)
                    for w in getattr(self.vco, "pop_warnings", list)(): self.status.emit("WARNING: " + w)
                if demo: self.meter.tone = self.vco.power_at(f)
                if self.calfollow: self.meter.set_cal_freq(f)   # sensor sees the VCO output directly
                t = time.time()
                while time.time() - t < self.settle and not self._stop: time.sleep(0.02)
                m, s = core.measure(self.meter, self.n, self.dt, stop=lambda: self._stop)
                lk = self.vco.is_locked()
                for w in getattr(self.vco, "pop_warnings", list)(): self.status.emit("WARNING: " + w)
                self.point.emit(f, m, s, lk)
                self.progress.emit(i + 1)
        except InterruptedError:
            pass                                   # Stop pressed during a measurement
        except Exception as e:
            self.status.emit(f"ERROR: {type(e).__name__}: {e}")
        finally:
            if demo: self.meter.tone = None


class VcoTab(QWidget):
    def __init__(self, main, Led):
        super().__init__()
        self.main = main            # main window: gives access to the shared power meter
        self.vco = None; self.sweep = None
        self.runs = []              # list of dicts {label, f, p, s, lock, curve}
        self.csv_path = None
        self.led = Led("VCO"); self.led_sb = Led("VCO")      # tab + status bar
        self._build()

    # ------------------------------------------------------------ UI
    def _dsb(self, lo, hi, dec, val, suf=""):
        w = QDoubleSpinBox(); w.setRange(lo, hi); w.setDecimals(dec); w.setValue(val); w.setSuffix(suf); return w

    def _build(self):
        L = QHBoxLayout(self); left = QVBoxLayout()

        # connection
        g = QGroupBox("Connection"); gl = QGridLayout(g)
        self.backend = QComboBox(); self.backend.addItems(["Manual (set f in ACE)", "Demo VCO", "ACE remote (vco_driver.py)"])
        self.host = QLineEdit("localhost:2357")
        self.b_conn = QPushButton("Connect"); self.idn = QLabel("Not connected"); self.idn.setWordWrap(True)
        gl.addWidget(QLabel("Back-end"), 0, 0); gl.addWidget(self.backend, 0, 1, 1, 2)
        gl.addWidget(QLabel("ACE IPC host"), 1, 0); gl.addWidget(self.host, 1, 1, 1, 2)
        gl.addWidget(self.b_conn, 2, 0, 1, 2); gl.addWidget(self.led, 2, 2); gl.addWidget(self.idn, 3, 0, 1, 3)
        left.addWidget(g)

        # synthesizer
        g = QGroupBox("ADF4371 output"); gl = QGridLayout(g)
        self.f_set = self._dsb(4, 32, 6, 20.0, " GHz")
        self.out = QComboBox(); self.out.addItems(OUTPUTS); self.out.setCurrentIndex(2)
        self.x4opt = QCheckBox("RF32: x4 filter/bias from datasheet Table 8"); self.x4opt.setChecked(True)
        self.x4opt.setToolTip("Auto tracking is not optimal for the quadrupler: REG0023[1]=1 and REG0071 set per frequency")
        self.pwr = QComboBox(); self.pwr.addItems([f"{p:+d} dBm" for p in POWERS]); self.pwr.setCurrentIndex(3)
        self.rf_on = QCheckBox("RF enable"); self.rf_on.setChecked(True)
        self.b_set = QPushButton("Set / write registers")
        self.b_lock = QPushButton("Check lock"); self.led_lock = QLabel("Lock: ?")
        rows = [("Output frequency", self.f_set), ("Output", self.out), ("RF8 power", self.pwr)]
        for i, (lab, w) in enumerate(rows): gl.addWidget(QLabel(lab), i, 0); gl.addWidget(w, i, 1, 1, 2)
        gl.addWidget(self.x4opt, 3, 0, 1, 3)
        gl.addWidget(self.rf_on, 4, 0); gl.addWidget(self.b_set, 4, 1, 1, 2)
        gl.addWidget(self.b_lock, 5, 0); gl.addWidget(self.led_lock, 5, 1, 1, 2)
        left.addWidget(g)

        # sweep
        g = QGroupBox("P(f) sweep"); gl = QGridLayout(g)
        self.f0 = self._dsb(4, 32, 4, 16.0, " GHz"); self.f1 = self._dsb(4, 32, 4, 32.0, " GHz")
        self.df = self._dsb(0.0001, 16, 4, 0.5, " GHz")
        self.nread = QSpinBox(); self.nread.setRange(1, 10000); self.nread.setValue(10)
        self.dt = self._dsb(0, 10, 3, 0.05, " s"); self.settle = self._dsb(0, 60, 2, 0.5, " s")
        self.calf = QCheckBox("Meter cal factor = sweep frequency"); self.calf.setChecked(True)
        self.label = QLineEdit(); self.label.setPlaceholderText("run label (e.g. RF8 +5dBm)")
        rows = [("Start", self.f0), ("Stop", self.f1), ("Step", self.df), ("Readings / point", self.nread),
                ("Delay between readings", self.dt), ("Settle after set", self.settle)]
        for i, (lab, w) in enumerate(rows): gl.addWidget(QLabel(lab), i, 0); gl.addWidget(w, i, 1)
        gl.addWidget(self.calf, 6, 0, 1, 2); gl.addWidget(self.label, 7, 0, 1, 2)
        self.b_start = QPushButton("Start sweep"); self.b_start.setMinimumHeight(36)
        self.b_cont = QPushButton("Continue  [Space]"); self.b_cont.setEnabled(False); self.b_cont.setMinimumHeight(36)
        self.b_stop = QPushButton("Stop")
        self.step = QLabel("Idle"); f = QFont(); f.setPointSize(12); f.setBold(True); self.step.setFont(f); self.step.setWordWrap(True)
        self.pbar = QProgressBar()
        gl.addWidget(self.b_start, 8, 0, 1, 2); gl.addWidget(self.b_cont, 9, 0); gl.addWidget(self.b_stop, 9, 1)
        gl.addWidget(self.step, 10, 0, 1, 2); gl.addWidget(self.pbar, 11, 0, 1, 2)
        left.addWidget(g)

        # path-loss correction: P_out(VCO) = P_meter + attenuator + cable(f)
        g = QGroupBox("Path-loss correction (VCO → meter)"); gl = QGridLayout(g)
        self.att = self._dsb(0, 100, 2, 5.0, " dB")
        self.use_cable = QCheckBox("Cable loss vs f"); self.b_cable = QPushButton("Load file…")
        self.cable_lbl = QLabel("no file"); self.cable_lbl.setWordWrap(True)
        self.show_corr = QCheckBox("Plot corrected P_out (VCO output)"); self.show_corr.setChecked(True)
        gl.addWidget(QLabel("Attenuator"), 0, 0); gl.addWidget(self.att, 0, 1)
        gl.addWidget(self.use_cable, 1, 0); gl.addWidget(self.b_cable, 1, 1)
        gl.addWidget(self.cable_lbl, 2, 0, 1, 2); gl.addWidget(self.show_corr, 3, 0, 1, 2)
        left.addWidget(g)
        self.cable = None          # (f_GHz array, loss_dB array), loss counted positive

        h = QHBoxLayout(); self.b_save = QPushButton("Save all runs CSV…"); self.b_clear = QPushButton("Clear runs")
        h.addWidget(self.b_save); h.addWidget(self.b_clear); left.addLayout(h); left.addStretch()

        # right: plot / table / console
        self.plot = pg.PlotWidget(); self.plot.setBackground("w"); self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.plot.setLabel("left", "Output power", units="dBm"); self.plot.setLabel("bottom", "Frequency (GHz)")
        self.plot.addLegend(offset=(-10, 10))
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Run", "f (GHz)", "P meter (dBm)", "σ (dB)", "Path loss (dB)", "P out VCO (dBm)", "Lock"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        cg = QGroupBox("VCO console"); cv = QVBoxLayout(cg)
        self.cons = QPlainTextEdit(); self.cons.setReadOnly(True); self.cons.setMaximumBlockCount(2000)
        self.cons.setStyleSheet("font-family:Consolas,monospace;font-size:9pt")
        bcl = QPushButton("Clear console"); bcl.clicked.connect(self.cons.clear)
        cv.addWidget(self.cons); cv.addWidget(bcl)
        sp = QSplitter(Qt.Vertical)
        for w in (self.plot, self.table, cg): sp.addWidget(w)
        sp.setSizes([450, 220, 160])

        lw = QWidget(); lw.setLayout(left)
        sc = QScrollArea(); sc.setWidget(lw); sc.setWidgetResizable(True); sc.setFixedWidth(400)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        L.addWidget(sc); L.addWidget(sp, 1)

        self.b_conn.clicked.connect(self.connect_vco); self.b_set.clicked.connect(self.set_output)
        self.b_lock.clicked.connect(self.check_lock); self.b_start.clicked.connect(self.start_sweep)
        self.b_cont.clicked.connect(self.cont); self.b_stop.clicked.connect(self.stop)
        self.b_save.clicked.connect(self.save_csv); self.b_clear.clicked.connect(self.clear_runs)
        self.b_cable.clicked.connect(self.load_cable)
        self.show_corr.toggled.connect(self.replot)

    # ------------------------------------------------------------ helpers
    def log(self, t):
        self.cons.appendPlainText(f"{core.now()[11:]}  {t}"); self.main.msg(f"[VCO] {t}")

    def set_led(self, st, tip=""):
        self.led.set(st, tip); self.led_sb.set(st, tip)

    def busy(self): return bool(self.sweep and self.sweep.isRunning())

    # ------------------------------------------------------------ VCO control
    def connect_vco(self):
        if self.vco:
            try: self.vco.close()
            except Exception: pass
            self.vco = None; self.b_conn.setText("Connect"); self.idn.setText("Not connected")
            self.set_led("off"); self.log("Disconnected"); return
        i = self.backend.currentIndex()
        self.log(f"Connecting: {self.backend.currentText()} ..."); self.set_led("busy")
        try:
            v = [vd.ManualVco, vd.DemoVco, lambda: vd.AceVco(self.host.text().strip())][i]()
            ident = v.connect()
        except Exception as e:
            self.set_led("error", str(e)); self.log(f"CONNECTION FAILED: {type(e).__name__}: {e}")
            if isinstance(e, ModuleNotFoundError): self.log("-> pip install pythonnet  (and enable ACE IPC server)")
            return
        self.vco = v; self.b_conn.setText("Disconnect"); self.idn.setText(ident)
        self.set_led("on", ident); self.log(f"Connected: {ident}")

    def set_output(self):
        if not self.vco: self.log("Not connected."); return
        if self.busy(): self.log("Busy (sweep running)."); return
        f, p, on = self.f_set.value(), POWERS[self.pwr.currentIndex()], self.rf_on.isChecked()
        if self.vco.needs_user:
            self.log(f"Manual mode: set {f:g} GHz, {self.out.currentText().split()[0]}, {p:+d} dBm in ACE"); return
        try:
            self._push_output(); self.vco.set_frequency(f)
            for w in getattr(self.vco, "pop_warnings", list)(): self.log("WARNING: " + w)
            self.log(f"Set {f:g} GHz, {self.out.currentText().split()[0]}, {p:+d} dBm, RF {'on' if on else 'off'}")
            self.check_lock()
        except Exception as e:
            self.log(f"SET FAILED: {type(e).__name__}: {e}"); self.set_led("error", str(e))

    def _push_output(self):
        self.vco.set_output(self.out.currentIndex(), POWERS[self.pwr.currentIndex()], self.rf_on.isChecked())
        if hasattr(self.vco, "optimize_x4"): self.vco.optimize_x4 = self.x4opt.isChecked()

    def check_lock(self):
        if not self.vco: self.log("Not connected."); return
        if hasattr(self.vco, "_lock_logged"): self.vco._lock_logged = False   # show raw value again
        try: lk = self.vco.is_locked()
        except Exception as e: self.log(f"Lock read failed: {e}"); return
        for w in getattr(self.vco, "pop_warnings", list)(): self.log(w)
        txt, col = {True: ("LOCKED", "#27ae60"), False: ("UNLOCKED", "#c0392b")}.get(lk, ("unknown", "#9e9e9e"))
        self.led_lock.setText(f"<b style='color:{col}'>Lock: {txt}</b>"); self.log(f"Lock detect: {txt}")

    # ------------------------------------------------------------ path-loss correction
    def load_cable(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Cable loss file (f_GHz ; loss_dB)", HERE, "CSV/TXT (*.csv *.txt *.dat)")
        if not fn: return
        try:
            raw = open(fn).read().replace(";", " ").replace(",", " ").replace("\t", " ").splitlines()
            rows = []
            for line in raw:                      # keeps only lines starting with 2 numbers (skips headers)
                try: rows.append([float(x) for x in line.split()[:2]])
                except (ValueError, IndexError): pass
            a = np.array(sorted(rows))
            f, loss = a[:, 0], a[:, 1]
            if f.max() > 1e6: f = f / 1e9            # file in Hz -> GHz
            if np.mean(loss) < 0: loss = -loss     # S21 (negative) -> loss (positive)
            self.cable = (f, loss); self.use_cable.setChecked(True)
            self.cable_lbl.setText(f"{os.path.basename(fn)}: {len(f)} pts, {f.min():g}-{f.max():g} GHz, "
                                   f"{loss.min():.2f}-{loss.max():.2f} dB")
            self.log(f"Cable loss loaded: {self.cable_lbl.text()}")
            self.replot()
        except Exception as e:
            self.log(f"Cable file error: {e} (expected 2 columns: f, loss)")

    def path_loss(self, f):
        loss = self.att.value()
        if self.use_cable.isChecked() and self.cable is not None:
            cf, cl = self.cable
            if not cf.min() <= f <= cf.max(): self.log(f"warning: {f:g} GHz outside cable file range (clamped)")
            loss += float(np.interp(f, cf, cl))
        return loss

    def replot(self):
        for r in self.runs:
            y = np.array(r["p"]) + (np.array(r["loss"]) if self.show_corr.isChecked() else 0)
            r["curve"].setData(r["f"], y)
        self.plot.setLabel("left", "VCO output power (corrected)" if self.show_corr.isChecked() else "Power at meter", units="dBm")

    # ------------------------------------------------------------ sweep
    def start_sweep(self):
        m = self.main
        if not m.meter: self.log("Power meter not connected (Acquisition tab)."); return
        if not self.vco: self.log("VCO not connected."); return
        if self.busy() or (m.worker and m.worker.isRunning()): self.log("Busy."); return
        f0, f1, df = self.f0.value(), self.f1.value(), self.df.value()
        n = int(np.floor((f1 - f0) / df + 1e-9)) + 1
        freqs = [round(f0 + i * df, 6) for i in range(max(n, 1))]
        if not self.vco.needs_user:
            self._push_output()
            rng = getattr(self.vco, "RANGE", {}).get(self.out.currentIndex())
            if rng and not (rng[0] <= f0 and f1 <= rng[1]):
                self.log(f"Sweep {f0:g}-{f1:g} GHz outside {self.out.currentText()}"); return
        label = self.label.text().strip() or f"run {len(self.runs) + 1}"
        col = pg.intColor(len(self.runs), hues=9)
        curve = self.plot.plot([], [], pen=pg.mkPen(col, width=2), symbol="o", symbolSize=5,
                               symbolBrush=col, symbolPen=None, name=label)
        self.runs.append(dict(label=label, f=[], p=[], s=[], lock=[], loss=[], curve=curve))
        self.csv_path = os.path.join(HERE, LAST_PF)          # overwritten at each run (crash recovery)
        if os.path.exists(self.csv_path): os.remove(self.csv_path)
        self.log(f"Sweep '{label}': {len(freqs)} points {f0:g}-{f1:g} GHz, autosave {LAST_PF} (overwritten next run)")
        if m.mon: m.mon.paused = True
        self.pbar.setRange(0, len(freqs)); self.pbar.setValue(0)
        self.sweep = SweepThread(m.meter, self.vco, freqs, self.nread.value(), self.dt.value(),
                                 self.settle.value(), self.calf.isChecked())
        self.sweep.point.connect(self._on_point); self.sweep.need_user.connect(self._on_need_user)
        self.sweep.status.connect(self._on_status); self.sweep.progress.connect(self.pbar.setValue)
        self.sweep.finished.connect(self._on_finished)
        self.b_start.setEnabled(False); self.set_led("busy"); self.step.setText("Running…")
        self.sweep.start()

    def _on_need_user(self, f):
        self.step.setText(f"⏸ Set ACE to {f:g} GHz\n(+ Write All Registers), then Continue / Space")
        self.step.setStyleSheet("color:#b9770e"); self.b_cont.setEnabled(True)
        self.log(f"Waiting: set {f:g} GHz in ACE")

    def cont(self):
        if self.sweep and self.b_cont.isEnabled():
            self.b_cont.setEnabled(False); self.step.setText("Measuring…"); self.step.setStyleSheet("")
            self.sweep.go.set()

    def _on_point(self, f, p, s, lk):
        r = self.runs[-1]; loss = self.path_loss(f); pc = p + loss
        r["f"].append(f); r["p"].append(p); r["s"].append(s); r["lock"].append(lk); r["loss"].append(loss)
        self.replot()
        row = self.table.rowCount(); self.table.insertRow(row)
        lks = {True: "yes", False: "NO", None: "?"}[lk]
        for j, v in enumerate([r["label"], f"{f:g}", f"{p:.3f}", f"{s:.3f}", f"{loss:.2f}", f"{pc:.3f}", lks]):
            self.table.setItem(row, j, QTableWidgetItem(v))
        self.table.scrollToBottom()
        self.main._live_point("mon", p)                    # also visible on the live graph (raw meter value)
        self.log(f"{f:g} GHz: meter {p:.3f} dBm (σ {s:.3f}) + loss {loss:.2f} dB = VCO {pc:.3f} dBm, lock {lks}")
        new = not os.path.exists(self.csv_path)
        with open(self.csv_path, "a", newline="") as fh:
            w = csv.writer(fh, delimiter=";")
            if new: w.writerow(["time", "run", "f_GHz", "P_meter_dBm", "std_dB", "path_loss_dB", "P_out_dBm", "lock"])
            w.writerow([core.now(), r["label"], f, f"{p:.4f}", f"{s:.4f}", f"{loss:.3f}", f"{pc:.4f}", lks])

    def _on_status(self, t):
        self.log(t)
        if t.startswith("ERROR"): self.set_led("error", t)

    def _on_finished(self):
        if self.main.mon: self.main.mon.paused = False
        self.b_start.setEnabled(True); self.b_cont.setEnabled(False); self.step.setStyleSheet("")
        self.step.setText("Sweep finished ✓" if not self.sweep._stop else "Sweep stopped")
        if self.vco: self.set_led("on")
        self.log(self.step.text())
        if self.runs and self.runs[-1]["f"] and QMessageBox.question(
                self, "P(f) sweep", f"{self.step.text()}. Save this run's CSV under a new name?\n"
                                    f"(otherwise it stays in {LAST_PF} until the next run)") == QMessageBox.Yes:
            self.save_last_run()

    def save_last_run(self):
        label = self.runs[-1]["label"].replace(" ", "_")
        out, _ = QFileDialog.getSaveFileName(self, "Save P(f) run",
                                             os.path.join(HERE, f"Pf_{label}_{core.now()[:16].replace(':', '')}.csv"), "CSV (*.csv)")
        if not out: return
        import shutil; shutil.copyfile(self.csv_path, out)
        self.log(f"Run saved → {out}")

    def stop(self):
        if self.busy(): self.sweep.stop(); self.log("Stop requested")

    # ------------------------------------------------------------ data
    def save_csv(self):
        if not self.runs: self.log("Nothing to save."); return
        out, _ = QFileDialog.getSaveFileName(self, "Save P(f)", os.path.join(HERE, "Pf_runs.csv"), "CSV (*.csv)")
        if not out: return
        with open(out, "w", newline="") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(["run", "f_GHz", "P_meter_dBm", "std_dB", "path_loss_dB", "P_out_dBm", "lock"])
            for r in self.runs:
                for f, p, s, lk, ls in zip(r["f"], r["p"], r["s"], r["lock"], r["loss"]):
                    w.writerow([r["label"], f, f"{p:.4f}", f"{s:.4f}", f"{ls:.3f}", f"{p + ls:.4f}", lk])
        self.log(f"Saved {out}")

    def clear_runs(self):
        if self.busy(): self.log("Busy."); return
        for r in self.runs: self.plot.removeItem(r["curve"])
        self.plot.addLegend(offset=(-10, 10)).clear()
        self.runs.clear(); self.table.setRowCount(0); self.log("Runs cleared")

    # ------------------------------------------------------------ settings / shutdown
    WIDGETS = ["backend", "host", "f_set", "out", "pwr", "f0", "f1", "df", "nread", "dt", "settle", "att"]   # saved between sessions

    def save_settings(self, st):
        for k in self.WIDGETS:
            w = getattr(self, k)
            v = w.currentIndex() if isinstance(w, QComboBox) else w.text() if isinstance(w, QLineEdit) else w.value()
            st.setValue(f"vco_{k}", v)

    def load_settings(self, st):
        for k in self.WIDGETS:
            v = st.value(f"vco_{k}")
            if v is None: continue
            w = getattr(self, k)
            if isinstance(w, QComboBox): w.setCurrentIndex(int(v))
            elif isinstance(w, QLineEdit): w.setText(str(v))
            elif isinstance(w, QSpinBox): w.setValue(int(v))
            else: w.setValue(float(v))

    def shutdown(self):
        if self.busy(): self.sweep.stop(); self.sweep.wait(3000)
        if self.vco:
            try: self.vco.close()
            except Exception: pass

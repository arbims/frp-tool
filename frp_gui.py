#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Android Repair Tool — UI professionnelle (Realme & ZTE Blade).
Menu CDC Phase 1–3 branché sur backends réels (pas de boutons fictifs).
"""

from __future__ import annotations

import json
import time
from typing import Callable, Optional

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from diagnose_service import DiagnoseService
from drivers_check import DriversCheck
from force_frp_engine import ForceFrpEngine
from frp_backend import FrpTool
from frp_smart_engine import FrpSmartEngine
from frp_verify_engine import FrpVerificationEngine
from frp_bypass_gui import BypassPage
from license_mgr import issue_dev_license, machine_id, validate
from op_log import LOG_DIR, OperationLog
from unisoc_backend import UnisocTool
from unisoc_profiles import get_profile, list_profiles

APP_TITLE = "Android Repair Tool — Realme & ZTE Blade"
STYLE = """
QMainWindow, QWidget { background: #1a1d23; color: #e8eaed; font-size: 13px; }
QListWidget { background: #12151a; border: none; padding: 8px; outline: none; }
QListWidget::item { padding: 10px 12px; margin: 2px 0; border-radius: 4px; }
QListWidget::item:selected { background: #2a6f6a; color: white; }
QListWidget::item:hover { background: #252a33; }
QGroupBox { border: 1px solid #2e3440; margin-top: 12px; padding: 12px; border-radius: 6px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 6px; color: #7ec4c0; }
QPushButton {
  background: #2a6f6a; color: white; border: none; padding: 8px 14px; border-radius: 4px;
}
QPushButton:hover { background: #348a84; }
QPushButton:disabled { background: #3a3f4b; color: #888; }
QPushButton#danger { background: #8b3a3a; }
QPushButton#danger:hover { background: #a84848; }
QLineEdit, QComboBox, QTextEdit, QTableWidget {
  background: #0f1115; border: 1px solid #2e3440; border-radius: 4px; color: #e8eaed;
}
QHeaderView::section { background: #252a33; color: #aaa; padding: 6px; border: none; }
QProgressBar { border: 1px solid #2e3440; border-radius: 4px; text-align: center; background: #0f1115; }
QProgressBar::chunk { background: #2a6f6a; }
QStatusBar { background: #12151a; color: #9aa0a6; }
QLabel#title { font-size: 18px; font-weight: 700; color: #7ec4c0; }
QLabel#verdict { font-size: 16px; font-weight: 700; padding: 8px; }
"""


class Worker(QObject):
    finished = Signal()
    failed = Signal(str)

    def __init__(self, fn: Callable[[], None]):
        super().__init__()
        self._fn = fn

    @Slot()
    def run(self):
        try:
            self._fn()
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))
        finally:
            self.finished.emit()


# Flag explicite pour activer la vérification licence
# Mettre à True en production
ENFORCE_LICENSE = False

# =============================================================================
# INTERFACE SIMPLIFIÉE - 4 menus uniquement
# =============================================================================
PAGES = [
    ("detecter", "🔍 1. Détecter"),
    ("bypass", "🔓 2. FRP Bypass"),
    ("logs", "📋 3. Logs"),
    ("config", "⚙️ 4. Config"),
]


class MainWindow(QMainWindow):
    log_message = Signal(str)
    ui_table = Signal(list)  # list[tuple[str,str]]
    ui_text = Signal(str, str)  # widget_key, html/text
    progress = Signal(int)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(1180, 780)
        self.setStyleSheet(STYLE)

        self.op_log = OperationLog(sink=self._emit_log, session_name="gui")
        self.svc = DiagnoseService(op_log=self.op_log)
        self.tool = FrpTool(log=self.op_log.as_print())
        self.unisoc = UnisocTool(log=self.op_log.as_print())
        self.smart = FrpSmartEngine(self.svc.db)
        self.verify = FrpVerificationEngine(log=self.op_log.as_print())
        self.force = ForceFrpEngine(op_log=self.op_log)
        self._thread = None
        self._worker = None
        self._busy = False
        self._labels: dict[str, QLabel] = {}
        self._texts: dict[str, QTextEdit] = {}

        self.log_message.connect(self._append_log)
        self.ui_table.connect(self._fill_table)
        self.ui_text.connect(self._set_text)
        self.progress.connect(self._set_progress)

        self._build()
        self._set_busy(False)
        self._refresh_license_label()
        self._emit_log(f"Session journal : {self.op_log.path}")

    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)

        self.nav = QListWidget()
        self.nav.setFixedWidth(200)
        for key, title in PAGES:
            QListWidgetItem(title, self.nav)
        self.nav.currentRowChanged.connect(self._on_nav)
        layout.addWidget(self.nav)

        right = QVBoxLayout()
        layout.addLayout(right, stretch=1)

        head = QHBoxLayout()
        title = QLabel(APP_TITLE)
        title.setObjectName("title")
        head.addWidget(title)
        head.addStretch()
        self.lic_badge = QLabel("")
        head.addWidget(self.lic_badge)
        right.addLayout(head)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        right.addWidget(self.progress_bar)

        self.stack = QStackedWidget()
        right.addWidget(self.stack, stretch=1)

        # shared log - DOIT être créé AVANT les pages
        log_box = QGroupBox("Journal temps réel")
        ll = QVBoxLayout(log_box)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(160)
        mono = QFont("Consolas")
        if not mono.exactMatch():
            mono = QFont("Monospace")
        mono.setPointSize(9)
        self.log_view.setFont(mono)
        ll.addWidget(self.log_view)
        right.addWidget(log_box)

        # =====================================================================
        # PAGES SIMPLIFIES - 4 menus uniquement
        # =====================================================================
        self.stack.addWidget(self._page_detecter())   # Menu 1: Détecter
        self.stack.addWidget(self._page_bypass())     # Menu 2: FRP Bypass
        self.stack.addWidget(self._page_logs())       # Menu 3: Logs
        self.stack.addWidget(self._page_config())     # Menu 4: Config

        self.setStatusBar(QStatusBar())
        self.nav.setCurrentRow(0)

    def _on_nav(self, row: int):
        self.stack.setCurrentIndex(row)

    def _mk_label(self, key: str, text: str = "—") -> QLabel:
        lab = QLabel(text)
        lab.setWordWrap(True)
        self._labels[key] = lab
        return lab

    def _mk_text(self, key: str, height: int = 180) -> QTextEdit:
        t = QTextEdit()
        t.setReadOnly(True)
        t.setMinimumHeight(height)
        self._texts[key] = t
        return t

    # =====================================================================
    # PAGES SIMPLIFIEES - 4 menus uniquement
    # =====================================================================

    def _page_detecter(self) -> QWidget:
        """Menu 1: Détecter l'appareil"""
        w = QWidget()
        v = QVBoxLayout(w)
        
        # Titre
        title = QLabel("🔍 Détection de l'appareil")
        title.setStyleSheet("font-size: 18px; font-weight: bold; color: #7ec4c0;")
        v.addWidget(title)
        
        # Bouton détecter
        btn_detect = QPushButton("🔄 Détecter l'appareil")
        btn_detect.setStyleSheet("font-size: 14px; padding: 12px;")
        btn_detect.clicked.connect(self.on_scan)
        v.addWidget(btn_detect)
        
        # Zone d'information appareil
        info_group = QGroupBox("Informations appareil")
        info_layout = QFormLayout(info_group)
        
        self.lbl_brand = QLabel("-")
        self._labels["lbl_brand"] = self.lbl_brand
        info_layout.addRow("Marque:", self.lbl_brand)
        
        self.lbl_model = QLabel("-")
        self._labels["lbl_model"] = self.lbl_model
        info_layout.addRow("Modèle:", self.lbl_model)
        
        self.lbl_chipset = QLabel("-")
        self._labels["lbl_chipset"] = self.lbl_chipset
        info_layout.addRow("Chipset:", self.lbl_chipset)
        
        self.lbl_android = QLabel("-")
        self._labels["lbl_android"] = self.lbl_android
        info_layout.addRow("Android:", self.lbl_android)
        
        self.lbl_mode = QLabel("-")
        self._labels["lbl_mode"] = self.lbl_mode
        info_layout.addRow("Mode USB:", self.lbl_mode)
        
        self.lbl_frp = QLabel("-")
        self._labels["lbl_frp"] = self.lbl_frp
        info_layout.addRow("Statut FRP:", self.lbl_frp)
        
        v.addWidget(info_group)
        
        # Instructions mode download
        download_group = QGroupBox("Mode Download (pour bypass FRP)")
        download_layout = QVBoxLayout(download_group)
        download_layout.addWidget(QLabel(
            "1. Éteignez l'appareil\n"
            "2. Appuyez sur VOL- et maintenez\n"
            "3. Branchez le USB tout en maintenant VOL-\n"
            "4. Relâchez après 5-10 secondes"
        ))
        v.addWidget(download_group)
        
        v.addStretch()
        return w

    def _page_config(self) -> QWidget:
        """Menu 4: Configuration"""
        w = QWidget()
        v = QVBoxLayout(w)
        
        title = QLabel("⚙️ Configuration")
        title.setStyleSheet("font-size: 18px; font-weight: bold; color: #7ec4c0;")
        v.addWidget(title)
        
        # Licence
        lic_group = QGroupBox("Licence")
        lic_layout = QFormLayout(lic_group)
        lic_layout.addRow("Machine ID:", QLabel(machine_id()))
        self.lic_detail = QLabel("")
        self.lic_detail.setWordWrap(True)
        lic_layout.addRow("État:", self.lic_detail)
        b_lic = QPushButton("Émettre licence DEV")
        b_lic.clicked.connect(self.on_issue_license)
        lic_layout.addRow(b_lic)
        v.addWidget(lic_group)
        
        # Outils
        tools_group = QGroupBox("Outils")
        tools_layout = QVBoxLayout(tools_group)
        b_drivers = QPushButton("Vérifier pilotes / outils")
        b_drivers.clicked.connect(self.on_drivers)
        tools_layout.addWidget(b_drivers)
        v.addWidget(tools_group)
        
        # Firmware
        fw_group = QGroupBox("Firmware")
        fw_layout = QHBoxLayout(fw_group)
        b_fw_list = QPushButton("Lister firmwares")
        b_fw_list.clicked.connect(self.on_fw_list)
        fw_layout.addWidget(b_fw_list)
        b_fw_import = QPushButton("Importer PAC...")
        b_fw_import.clicked.connect(self.on_import_pac)
        fw_layout.addWidget(b_fw_import)
        v.addWidget(fw_group)
        
        v.addWidget(self._mk_text("config_out", 200))
        
        v.addStretch()
        return w

    # === Ancien dashboard (gardé pour compatibilité) ===
    def _page_dashboard(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Tableau de bord — Realme & ZTE Blade uniquement (v1)."))
        row = QHBoxLayout()
        b1 = QPushButton("Scan rapide")
        b1.clicked.connect(self.on_scan)
        b2 = QPushButton("Ouvrir Device Scanner")
        b2.clicked.connect(lambda: self.nav.setCurrentRow(1))
        b3 = QPushButton("FRP Smart Engine")
        b3.clicked.connect(lambda: self.nav.setCurrentRow(8))
        b4 = QPushButton("FRP Bypass")
        b4.clicked.connect(lambda: self.nav.setCurrentRow(9))
        b5 = QPushButton("FORCE FRP Recovery")
        b5.clicked.connect(lambda: self.nav.setCurrentRow(10))
        row.addWidget(b1)
        row.addWidget(b2)
        row.addWidget(b3)
        row.addWidget(b4)
        row.addWidget(b5)
        v.addLayout(row)
        v.addWidget(self._mk_label("dash_summary", "Aucun scan. Lancez Scan rapide."))
        v.addStretch()
        return w

    def _page_scanner(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        b = QPushButton("Détecter appareil")
        b.clicked.connect(self.on_scan)
        row.addWidget(b)
        row.addStretch()
        v.addLayout(row)
        self.info_table = QTableWidget(0, 2)
        self.info_table.setHorizontalHeaderLabels(["Propriété", "Valeur"])
        self.info_table.horizontalHeader().setStretchLastSection(True)
        self.info_table.verticalHeader().setVisible(False)
        v.addWidget(self.info_table)
        return w

    def _page_brand(self, brand: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        title = "Realme (ex. C30 / RMX3581)" if brand == "realme" else "ZTE Blade (ex. 8045 / V40 Vita)"
        v.addWidget(QLabel(title))
        v.addWidget(QLabel("Modèles en base :"))
        box = self._mk_text(f"brand_{brand}", 220)
        lines = []
        for d in self.svc.db.list_brand(brand):
            lines.append(f"{d.id} — {d.model} | {d.chipset_name} | Android {d.android_versions}")
        box.setPlainText("\n".join(lines) or "Aucun")
        b = QPushButton("Scanner + filtrer cette marque")
        b.clicked.connect(self.on_scan)
        v.addWidget(b)
        v.addStretch()
        return w

    def _page_chipset(self, chip: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel(f"Module {chip.upper()} — diagnostic réel via plugin."))
        b = QPushButton(f"Diagnostiquer {chip}")
        b.clicked.connect(lambda: self.on_plugin_diag(chip if chip != "mediatek" else "mediatek"))
        v.addWidget(b)
        v.addWidget(self._mk_text(f"chip_{chip}", 260))
        if chip == "unisoc":
            row = QHBoxLayout()
            self.combo_profile = QComboBox()
            for p in list_profiles():
                self.combo_profile.addItem(f"{p.brand} {p.model}", p.id)
            btn = QPushButton("Vérifier FDL profil")
            btn.clicked.connect(self.on_fdl_check)
            row.addWidget(self.combo_profile, stretch=1)
            row.addWidget(btn)
            v.addLayout(row)
        v.addStretch()
        return w

    def _page_pac(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Import PAC officiel → analyse + FDL (jamais utilisés sans vérif)."))
        b = QPushButton("Importer fichier .PAC…")
        b.clicked.connect(self.on_import_pac)
        v.addWidget(b)
        v.addWidget(self._mk_text("pac_out", 280))
        return w

    def _page_frp(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.chk_owner = QCheckBox("J'atteste être propriétaire ou mandaté pour cet appareil")
        self.chk_owner.stateChanged.connect(self._sync_owner)
        v.addWidget(self.chk_owner)
        row = QHBoxLayout()
        b1 = QPushButton("Analyser (Smart Engine)")
        b1.clicked.connect(self.on_frp_smart)
        b2 = QPushButton("Pré-contrôle Unisoc FRP")
        b2.clicked.connect(self.on_precheck_unisoc)
        b3 = QPushButton("Effacer FRP Unisoc")
        b3.setObjectName("danger")
        b3.clicked.connect(self.on_unisoc_frp)
        b4 = QPushButton("Vérifier résultat")
        b4.clicked.connect(self.on_frp_verify)
        row.addWidget(b1)
        row.addWidget(b2)
        row.addWidget(b3)
        row.addWidget(b4)
        v.addLayout(row)
        self.verdict_lab = QLabel("Verdict : —")
        self.verdict_lab.setObjectName("verdict")
        v.addWidget(self.verdict_lab)
        v.addWidget(self._mk_text("frp_out", 300))
        return w

    def _page_bypass(self) -> QWidget:
        """Page FRP Bypass avec les méthodes de frp-freedom"""
        return BypassPage(self.svc, self.op_log)

    def _page_force_frp(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel(
            "FORCE FRP RECOVERY — Realme C30 / ZTE Blade. "
            "Procédures officielles + Unisoc autorisé. Aucun faux SUCCESS."
        ))
        self.chk_owner_force = QCheckBox("Attestation propriétaire / mandaté (obligatoire pour FORCE RECOVERY)")
        self.chk_owner_force.stateChanged.connect(self._sync_owner)
        v.addWidget(self.chk_owner_force)
        grid = QHBoxLayout()
        cmds = [
            ("AUTO DETECT", self.on_force_detect),
            ("FRP SCAN", self.on_force_scan),
            ("FRP STATUS", self.on_force_status),
            ("FIRMWARE CHECK", self.on_force_firmware),
            ("FORCE RECOVERY", self.on_force_recover),
            ("FORCE FRP Fastboot (C30)", self.on_force_recover_fastboot),
            ("VERIFY FRP STATUS", self.on_force_verify),
        ]
        for label, slot in cmds:
            b = QPushButton(label)
            if label.startswith("FORCE"):
                b.setObjectName("danger")
            b.clicked.connect(slot)
            grid.addWidget(b)
        v.addLayout(grid)
        self.force_verdict = QLabel("Résultat : —")
        self.force_verdict.setObjectName("verdict")
        v.addWidget(self.force_verdict)
        v.addWidget(self._mk_text("force_out", 340))
        return w

    def _page_firmware(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        b1 = QPushButton("Lister firmwares")
        b1.clicked.connect(self.on_fw_list)
        b2 = QPushButton("Importer PAC…")
        b2.clicked.connect(self.on_import_pac)
        row.addWidget(b1)
        row.addWidget(b2)
        v.addLayout(row)
        v.addWidget(self._mk_text("fw_out", 320))
        return w

    def _page_drivers(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        b = QPushButton("Vérifier pilotes / outils")
        b.clicked.connect(self.on_drivers)
        v.addWidget(b)
        v.addWidget(self._mk_text("drivers_out", 320))
        return w

    def _page_logs(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        b = QPushButton("Rafraîchir liste des journaux")
        b.clicked.connect(self.on_list_logs)
        v.addWidget(b)
        v.addWidget(self._mk_text("logs_out", 360))
        return w

    def _page_settings(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Périmètre v1 : Realme + ZTE Blade. Pas de Samsung/Xiaomi."))
        v.addWidget(QLabel("Les opérations destructives exigent attestation + confirmation."))
        v.addStretch()
        return w

    def _page_license(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.addRow("Machine ID", QLabel(machine_id()))
        self.lic_detail = QLabel("")
        self.lic_detail.setWordWrap(True)
        form.addRow("État", self.lic_detail)
        b = QPushButton("Émettre licence DEV (cette machine)")
        b.clicked.connect(self.on_issue_license)
        form.addRow(b)
        return w

    # ----- helpers -----
    def _emit_log(self, msg: str):
        self.log_message.emit(str(msg))

    @Slot(str)
    def _append_log(self, msg: str):
        self.log_view.moveCursor(QTextCursor.MoveOperation.End)
        self.log_view.insertPlainText(time.strftime("[%H:%M:%S] ") + msg + "\n")
        self.log_view.moveCursor(QTextCursor.MoveOperation.End)

    @Slot(list)
    def _fill_table(self, rows: list):
        # Table optionnelle (page scanner absente de l'UI simplifiée)
        if not hasattr(self, "info_table") or self.info_table is None:
            return
        self.info_table.setRowCount(0)
        for k, val in rows:
            r = self.info_table.rowCount()
            self.info_table.insertRow(r)
            self.info_table.setItem(r, 0, QTableWidgetItem(str(k)))
            self.info_table.setItem(r, 1, QTableWidgetItem(str(val)))

    @Slot(str, str)
    def _set_text(self, key: str, text: str):
        # Alias vers widgets encore montés après simplification UI
        alias = {
            "drivers_out": "config_out",
            "fw_out": "config_out",
            "pac_out": "config_out",
            "dash_summary": "lbl_mode",
            "chip_unisoc": "config_out",
        }
        key = alias.get(key, key)
        if key == "verdict" and hasattr(self, "verdict_lab"):
            self.verdict_lab.setText(text)
        elif key == "force_verdict" and hasattr(self, "force_verdict"):
            self.force_verdict.setText(text)
        elif key in self._texts:
            self._texts[key].setPlainText(text)
        elif key in self._labels:
            self._labels[key].setText(text)

    def _sync_owner(self, *_args):
        attested = False
        if hasattr(self, "chk_owner") and self.chk_owner.isChecked():
            attested = True
        if hasattr(self, "chk_owner_force") and self.chk_owner_force.isChecked():
            attested = True
        # keep both checkboxes in sync if one is checked
        if hasattr(self, "chk_owner") and hasattr(self, "chk_owner_force"):
            if self.sender() == self.chk_owner and self.chk_owner.isChecked():
                self.chk_owner_force.blockSignals(True)
                self.chk_owner_force.setChecked(True)
                self.chk_owner_force.blockSignals(False)
            if self.sender() == self.chk_owner_force and self.chk_owner_force.isChecked():
                self.chk_owner.blockSignals(True)
                self.chk_owner.setChecked(True)
                self.chk_owner.blockSignals(False)
            attested = self.chk_owner.isChecked() or self.chk_owner_force.isChecked()
        self.force.set_owner_attested(attested)

    def _show_force_report(self, report) -> None:
        self.ui_text.emit("force_verdict", f"Résultat : {report.overall}")
        self.ui_text.emit("force_out", json.dumps(report.to_dict(), indent=2, ensure_ascii=False))

    @Slot(int)
    def _set_progress(self, n: int):
        self.progress_bar.setValue(max(0, min(100, n)))

    def _set_busy(self, busy: bool):
        self._busy = busy
        self.statusBar().showMessage("Traitement…" if busy else "Prêt")
        if not busy:
            self.progress.emit(0)

    def _run_async(self, fn: Callable[[], None]):
        if self._busy:
            return
        lic = validate()
        if ENFORCE_LICENSE and not lic.valid:
            QMessageBox.warning(self, "Licence", f"Licence invalide: {lic.message}")
            return
        self._set_busy(True)
        self.progress.emit(15)
        thread = QThread(self)
        worker = Worker(fn)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)

        def cleanup():
            thread.quit()
            thread.wait(10000)
            worker.deleteLater()
            thread.deleteLater()
            self._thread = None
            self._worker = None
            self.progress.emit(100)
            self._set_busy(False)

        worker.finished.connect(cleanup)
        worker.failed.connect(lambda e: self._emit_log(f"ERREUR : {e}"))
        self._thread = thread
        self._worker = worker
        thread.start()

    def _refresh_license_label(self):
        info = validate()
        if info.valid:
            self.lic_badge.setText(f"Licence OK — {info.license_id}")
            self.lic_detail.setText(
                f"{info.message}\nTitulaire: {info.holder}\nExpire: {info.expires}\nMax devices: {info.max_devices}"
            )
        else:
            self.lic_badge.setText("Licence : non activée")
            self.lic_detail.setText(info.message)

    # ----- actions -----
    @Slot()
    def on_scan(self):
        def work():
            self.progress.emit(30)
            report = self.svc.full_diagnose()
            self.progress.emit(70)
            ident = report["device"]["identity"]
            frp_state = report["device"].get("frp", {})
            
            # Mettre à jour les labels du menu Détecter
            self.ui_text.emit("lbl_brand", ident.get("brand", "-"))
            self.ui_text.emit("lbl_model", ident.get("model", "-"))
            self.ui_text.emit("lbl_chipset", ident.get("chipset_name", "-"))
            self.ui_text.emit("lbl_android", ident.get("android", "-"))
            self.ui_text.emit("lbl_mode", report["device"]["primary_mode"])
            
            # Statut FRP
            frp_text = "Inconnu"
            if frp_state.get("suspected"):
                frp_text = "⚠️ FRP suspecté"
            elif frp_state.get("user_setup_complete") == "1":
                frp_text = "✅ Configuré"
            else:
                frp_text = "❓ Non configuré"
            self.ui_text.emit("lbl_frp", frp_text)
            
            rows = [
                ("Mode USB", report["device"]["primary_mode"]),
                ("Marque", ident.get("brand")),
                ("Modèle", ident.get("model")),
                ("Codename", ident.get("codename")),
                ("Chipset famille", ident.get("chipset_family")),
                ("Chipset", ident.get("chipset_name")),
                ("Platform", ident.get("platform")),
                ("Android", ident.get("android")),
                ("Build", ident.get("build")),
                ("DB id", ident.get("db_id")),
                ("Modules", ", ".join(report["device"].get("supported_modules") or [])),
            ]
            for ep in report["device"].get("endpoints") or []:
                vid, pid = int(ep.get("vid") or 0), int(ep.get("pid") or 0)
                usb = f"{vid:04X}:{pid:04X}" if vid or pid else "-"
                rows.append(("Interface", f"{ep.get('mode')} {usb} {ep.get('serial') or ''} {ep.get('detail') or ''}".strip()))
            # Journaliser le détail (info_table absente en UI simplifiée)
            for k, val in rows:
                self._emit_log(f"  {k}: {val}")
            plug = "\n".join(f"[{p['plugin']}] {p['status']}: {p['message']}" for p in report["plugins"])
            if plug:
                self._emit_log(plug)

        self._run_async(work)

    def on_plugin_diag(self, plugin_id: str):
        def work():
            snap = self.svc.last_snap or self.svc.detector.detect()
            self.svc.last_snap = snap
            plug = self.svc.plugins.get(plugin_id)
            if not plug:
                self.ui_text.emit(f"chip_{plugin_id}", "Plugin introuvable")
                return
            res = plug.diagnose(snap)
            text = res.message + "\n\n" + "\n".join(f"• {s}" for s in res.steps)
            text += "\n\n" + json.dumps(res.data, indent=2, ensure_ascii=False)
            key = "chip_mediatek" if plugin_id == "mediatek" else f"chip_{plugin_id}"
            self.ui_text.emit(key, text)

        self._run_async(work)

    @Slot()
    def on_fdl_check(self):
        pid = self.combo_profile.currentData()
        profile = get_profile(pid) if pid else None
        if not profile:
            return
        self._run_async(lambda: (self.unisoc.check_toolchain(), self.unisoc.show_profile(profile)))

    @Slot()
    def on_import_pac(self):
        path, _ = QFileDialog.getOpenFileName(self, "Firmware PAC officiel", "", "PAC (*.pac)")
        if not path:
            return

        def work():
            meta = self.svc.firmware.import_pac(path)
            self.ui_text.emit("pac_out", json.dumps(meta, indent=2, ensure_ascii=False))
            self.ui_text.emit("fw_out", json.dumps(meta, indent=2, ensure_ascii=False))

        self._run_async(work)

    @Slot()
    def on_fw_list(self):
        self._run_async(
            lambda: self.ui_text.emit(
                "fw_out", json.dumps(self.svc.firmware.list_firmware(), indent=2, ensure_ascii=False)
            )
        )

    @Slot()
    def on_frp_smart(self):
        def work():
            snap = self.svc.last_snap or self.svc.detector.detect()
            self.svc.last_snap = snap
            rep = self.smart.analyze(snap, owner_attested=self.chk_owner.isChecked())
            self.ui_text.emit("verdict", f"Verdict : {rep.verdict.value}")
            lines = [
                f"Modèle: {rep.brand} {rep.model}",
                f"Chipset: {rep.chipset} | Android: {rep.android}",
                "",
                "Sécurité:",
                *[f"  - {x}" for x in rep.security_notes],
                "",
                "Procédures officielles:",
                *[f"  - {x}" for x in rep.official_procedures],
                "",
                "Options maintenance:",
                *[f"  - {x}" for x in rep.maintenance_options],
                "",
                "Restrictions:",
                *[f"  - {x}" for x in rep.restrictions],
            ]
            self.ui_text.emit("frp_out", "\n".join(lines))
            self.op_log.event("frp_smart", rep.to_dict(), message=rep.verdict.value)

        self._run_async(work)

    @Slot()
    def on_precheck_unisoc(self):
        self._run_async(
            lambda: self.ui_text.emit(
                "frp_out",
                json.dumps(self.svc.precheck("unisoc_erase_frp").to_dict(), indent=2, ensure_ascii=False),
            )
        )

    @Slot()
    def on_unisoc_frp(self):
        if not self.chk_owner.isChecked():
            QMessageBox.warning(self, "Autorisation", "Attestation propriétaire/mandaté requise.")
            return
        if QMessageBox.warning(
            self,
            "Risque",
            "Opération Unisoc destructive. Continuer ?",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Ok:
            return

        def work():
            res = self.svc.run_unisoc_frp(confirm=True)
            self.ui_text.emit("frp_out", json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
            self._emit_log("Lancement vérification post-intervention…")
            v = self.verify.verify_after_intervention()
            self.ui_text.emit(
                "frp_out",
                json.dumps(res.to_dict(), indent=2, ensure_ascii=False)
                + "\n\n=== VERIFICATION ===\n"
                + json.dumps(v.to_dict(), indent=2, ensure_ascii=False),
            )
            self.ui_text.emit("verdict", f"Vérification : {v.result.value}")

        self._run_async(work)

    @Slot()
    def on_frp_verify(self):
        def work():
            v = self.verify.verify_after_intervention()
            self.ui_text.emit("frp_out", json.dumps(v.to_dict(), indent=2, ensure_ascii=False))
            self.ui_text.emit("verdict", f"Vérification : {v.result.value}")
            self.op_log.event("frp_verify", v.to_dict(), message=v.result.value)

        self._run_async(work)

    @Slot()
    def on_drivers(self):
        def work():
            items = DriversCheck(self.op_log.as_print()).run()
            lines = [f"{'OK' if i.ok else 'NO'}  {i.name}: {i.detail}" for i in items]
            self.ui_text.emit("drivers_out", "\n".join(lines))

        self._run_async(work)

    @Slot()
    def on_list_logs(self):
        files = sorted(LOG_DIR.glob("*.jsonl"), reverse=True)[:30]
        self.ui_text.emit("logs_out", "\n".join(str(f) for f in files) or "Aucun journal")

    @Slot()
    def on_issue_license(self):
        info = issue_dev_license(holder="Equipe test Realme/ZTE")
        self._refresh_license_label()
        QMessageBox.information(self, "Licence", info.message)

    @Slot()
    def on_force_detect(self):
        self._run_async(lambda: self._show_force_report(self.force.auto_detect()))

    @Slot()
    def on_force_scan(self):
        self._sync_owner()
        self._run_async(lambda: self._show_force_report(self.force.frp_scan()))

    @Slot()
    def on_force_status(self):
        self._sync_owner()
        self._run_async(lambda: self._show_force_report(self.force.frp_status()))

    @Slot()
    def on_force_firmware(self):
        self._run_async(lambda: self._show_force_report(self.force.firmware_check()))

    @Slot()
    def on_force_recover(self):
        self._sync_owner()
        if not self.force.owner_attested:
            QMessageBox.warning(self, "Autorisation", "Cochez l'attestation propriétaire/mandaté.")
            return
        if QMessageBox.warning(
            self,
            "FORCE RECOVERY",
            "Procédures officielles (+ Unisoc si FDL OK).\n"
            "Si déjà en fastboot + C30 : tente aussi erase FRP.\nContinuer ?",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Ok:
            return
        self._run_async(lambda: self._show_force_report(self.force.force_recovery(mode="auto")))

    @Slot()
    def on_force_recover_fastboot(self):
        """Test atelier : fastboot erase frp/persist — Realme C30 uniquement."""
        self._sync_owner()
        if not self.force.owner_attested:
            QMessageBox.warning(self, "Autorisation", "Cochez l'attestation propriétaire/mandaté.")
            return
        if QMessageBox.warning(
            self,
            "FORCE FRP Fastboot (C30)",
            "Réservé Realme C30 de test.\n"
            "Prérequis : téléphone en mode FASTBOOT.\n"
            "Commandes : fastboot erase frp / persist …\n"
            "Sur Unisoc ça échoue souvent → bascule download Unisoc.\nContinuer ?",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Ok:
            return
        self._run_async(
            lambda: self._show_force_report(self.force.force_recovery(mode="fastboot"))
        )

    @Slot()
    def on_force_verify(self):
        self._run_async(lambda: self._show_force_report(self.force.verify_frp_status()))


def run_gui() -> int:
    import sys

    from qt_env import prepare_gui_environment

    prepare_gui_environment()

    app = QApplication(sys.argv)
    app.setApplicationName("Android Repair Tool")
    app.setOrganizationName("mobile-tools")
    print(f"Plateforme Qt : {app.platformName()}", flush=True)
    if app.platformName() in ("wayland", "wayland-egl"):
        print(
            "ATTENTION : Wayland détecté — sous WSL la fenêtre peut ne pas s'afficher.\n"
            "Relancez avec : QT_QPA_PLATFORM=xcb python3 frp_tool.py",
            flush=True,
        )

    print("Construction de la fenêtre…", flush=True)
    win = MainWindow()
    win.setMinimumSize(1100, 700)
    # Maximiser pour forcer l'apparition dans la barre des tâches Windows (WSLg)
    win.showMaximized()
    win.raise_()
    win.activateWindow()
    print("Fenêtre ouverte : « Android Repair Tool — Realme & ZTE Blade ».", flush=True)
    if sys.platform == "linux":
        print(
            "Regardez le bureau Windows / la barre des tâches.\n"
            "Si rien n'apparaît : WSLg est probablement désactivé (wsl --update).",
            flush=True,
        )
    return app.exec()

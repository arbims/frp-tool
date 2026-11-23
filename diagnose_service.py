#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Orchestrateur : détection → plugins → safety → journal détaillé.
"""

from __future__ import annotations

import json
from typing import Callable, Optional

from core_types import DeviceSnapshot, OpResult, OpStatus, RiskLevel
from device_db import DeviceDatabase
from device_detector import DeviceDetector
from firmware_mgr import FirmwareManager
from op_log import OperationLog
from plugin_system import PluginRegistry, load_builtin_plugins
from safety import SafetyGate
from unisoc_backend import UnisocTool
from unisoc_profiles import get_profile

LogFn = Callable[[str], None]


class DiagnoseService:
    def __init__(self, log: Optional[LogFn] = None, op_log: Optional[OperationLog] = None):
        self.op = op_log or OperationLog(sink=log or print, session_name="diagnose")
        self.log = log or self.op.as_print()
        self.db = DeviceDatabase()
        self.detector = DeviceDetector(log=self.log, db=self.db)
        self.safety = SafetyGate(self.db)
        self.firmware = FirmwareManager(log=self.log, op_log=self.op, db=self.db)
        self.plugins: PluginRegistry = load_builtin_plugins(log=self.log, op_log=self.op)
        self.last_snap: Optional[DeviceSnapshot] = None

    def full_diagnose(self) -> dict:
        snap = self.detector.detect()
        self.last_snap = snap
        self.op.event("device_snapshot", snap.to_dict(), message="Snapshot appareil")

        results: list[dict] = []
        for plugin in self.plugins.for_device(snap):
            self.log(f"--- Plugin {plugin.name} ---")
            try:
                res = plugin.diagnose(snap)
            except Exception as e:  # noqa: BLE001
                res = OpResult(OpStatus.ERROR, f"{plugin.id}_diagnose", str(e), RiskLevel.MEDIUM)
            results.append({"plugin": plugin.id, **res.to_dict()})
            self.op.event(
                "plugin_result",
                res.to_dict(),
                level=res.status.value,
                message=f"[{plugin.id}] {res.message}",
            )
            for step in res.steps:
                self.log(f"  • {step}")

        report = {
            "device": snap.to_dict(),
            "plugins": results,
            "log_file": str(self.op.path),
        }
        self.op.event("diagnose_complete", {"plugins": len(results)}, message="Diagnostic terminé")
        return report

    def precheck(self, operation: str, **ctx) -> OpResult:
        snap = self.last_snap or self.detector.detect()
        self.last_snap = snap

        # Enrichir ctx FDL pour Unisoc
        if operation.startswith("unisoc_") and "fdl_ready" not in ctx:
            pid = snap.identity.unisoc_profile_id
            prof = get_profile(pid) if pid else None
            ctx["fdl_ready"] = bool(prof and prof.readiness()[0])

        gate = self.safety.check(snap, operation, **ctx)
        self.op.event(
            "safety_check",
            gate.to_dict(),
            level=gate.status.value,
            message=f"Safety {operation}: {gate.message}",
        )
        for s in gate.steps:
            self.log(f"  • {s}")
        return gate

    def run_unisoc_frp(self, confirm: bool = False) -> OpResult:
        gate = self.precheck("unisoc_erase_frp")
        if gate.status == OpStatus.BLOCKED:
            return gate
        if not confirm:
            return OpResult(
                OpStatus.BLOCKED,
                "unisoc_erase_frp",
                "Confirmation requise (anti-brick).",
                RiskLevel.HIGH,
                steps=gate.steps + ["Relancez avec confirm=True / case à cocher GUI."],
            )
        snap = self.last_snap
        assert snap
        pid = snap.identity.unisoc_profile_id
        profile = get_profile(pid) if pid else None
        if not profile:
            return OpResult(OpStatus.ERROR, "unisoc_erase_frp", "Profil Unisoc introuvable.", RiskLevel.HIGH)

        tool = UnisocTool(log=self.log)
        ok = tool.erase_frp(profile)
        res = OpResult(
            OpStatus.OK if ok else OpStatus.ERROR,
            "unisoc_erase_frp",
            "FRP Unisoc terminé." if ok else "Échec erase FRP Unisoc.",
            RiskLevel.HIGH,
            data={"profile": profile.id, "ok": ok},
        )
        self.op.event("operation_result", res.to_dict(), level=res.status.value, message=res.message)
        return res


def run_diagnose_cli(argv: list[str]) -> int:
    """
    --cli diagnose
    --cli diagnose precheck <op>
    --cli fw list|import <pac> [--device ID]
    --cli plugins
    """
    svc = DiagnoseService()
    if not argv or argv[0] in ("full", "run"):
        report = svc.full_diagnose()
        print(json.dumps({"primary_mode": report["device"]["primary_mode"], "identity": report["device"]["identity"], "plugins": [
            {"plugin": p["plugin"], "status": p["status"], "message": p["message"]} for p in report["plugins"]
        ], "log": report["log_file"]}, indent=2, ensure_ascii=False))
        return 0

    cmd = argv[0]
    if cmd == "plugins":
        for p in svc.plugins.all():
            print(f"{p.id:12}  {p.name}  families={[f.value for f in p.families] or ['*']}")
            print(f"             {p.description}")
        return 0

    if cmd == "precheck":
        if len(argv) < 2:
            print("Usage : diagnose precheck <operation>")
            return 1
        res = svc.precheck(argv[1])
        print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
        return 0 if res.status != OpStatus.BLOCKED else 2

    if cmd == "db":
        for d in svc.db.devices:
            print(f"{d.id:20} {d.brand:8} {d.model:20} {d.chipset_family.value:10} {d.chipset_name}")
        return 0

    print("Sous-commandes : full | plugins | precheck <op> | db")
    return 1


def run_fw_cli(argv: list[str]) -> int:
    from op_log import OperationLog

    op = OperationLog(session_name="fw")
    fw = FirmwareManager(op_log=op)
    if not argv:
        print("Usage : fw list | fw import <file.pac> [--device ID]")
        return 1
    if argv[0] == "list":
        print(json.dumps(fw.list_firmware(), indent=2, ensure_ascii=False))
        return 0
    if argv[0] == "import":
        if len(argv) < 2:
            print("Indiquez le .pac")
            return 1
        device_id = None
        args = argv[2:]
        if "--device" in args:
            i = args.index("--device")
            if i + 1 < len(args):
                device_id = args[i + 1]
        try:
            meta = fw.import_pac(argv[1], device_id=device_id)
        except Exception as e:  # noqa: BLE001
            print(f"Erreur : {e}")
            return 1
        print(json.dumps(meta, indent=2, ensure_ascii=False))
        return 0 if meta.get("fdl_ok") else 2
    print("Sous-commandes : list | import")
    return 1

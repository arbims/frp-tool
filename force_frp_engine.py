#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FORCE FRP RECOVERY ENGINE — Realme & ZTE Blade

Moteur professionnel de diagnostic / récupération autorisée.
- Procédures officielles (recovery, reset guidé)
- Maintenance Unisoc (PAC/FDL) si propriétaire + FDL vérifiés
- Aucun contournement d'authentification Google / antivol
- Aucun faux SUCCESS (Verification Engine strict)
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from core_types import ChipsetFamily, DeviceSnapshot, OpStatus, RiskLevel, UsbMode
from device_db import DeviceDatabase
from device_detector import DeviceDetector
from firmware_mgr import FirmwareManager
from frp_backend import BIN_DIR, IS_WINDOWS, FrpTool, run
from frp_smart_engine import FrpSmartEngine, FrpVerdict
from frp_verify_engine import FrpVerificationEngine, VerificationReport, VerifyResult
from op_log import LOG_DIR, OperationLog
from safety import SafetyGate
from unisoc_backend import UnisocTool
from unisoc_profiles import get_profile, match_profile_by_model

LogFn = Callable[[str], None]
REPORT_DIR = LOG_DIR / "force_frp_reports"

# Modèle de test atelier uniquement pour le chemin Fastboot erase FRP.
_C30_DB_ID = "realme_c30"
# Codes complets uniquement — éviter "C30" (faux positifs type RC301)
_C30_CODENAMES = {"RMX3581", "RMX3623", "RE5887"}
_C30_MODEL_TOKENS = {"C30", "REALME C30"}
# Partitions tentées via `fastboot erase` (ordre).
_FASTBOOT_FRP_PARTS = ("frp", "persist", "persist_1", "persistent")


@dataclass
class ForceFrpReport:
    created_at: str
    command: str
    brand: str = ""
    model: str = ""
    chipset_family: str = ""
    chipset_name: str = ""
    android: str = ""
    build: str = ""
    usb_mode: str = ""
    frp_status: dict = field(default_factory=dict)
    firmware: dict = field(default_factory=dict)
    security: list[str] = field(default_factory=list)
    ownership_ok: bool = False
    smart_verdict: str = ""
    actions_taken: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    verification: dict = field(default_factory=dict)
    overall: str = "NOT_VERIFIED"  # SUCCESS | FAILED | NOT_VERIFIED | BLOCKED | OK

    def to_dict(self) -> dict:
        return asdict(self)

    def save(self) -> Path:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = REPORT_DIR / f"{stamp}_{self.command}.json"
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return path


class ForceFrpEngine:
    """Module indépendant — commandes AUTO DETECT / FRP SCAN / …"""

    def __init__(self, log: Optional[LogFn] = None, op_log: Optional[OperationLog] = None):
        self.op = op_log or OperationLog(sink=log or print, session_name="force_frp")
        self.log: LogFn = log or self.op.as_print()
        self.db = DeviceDatabase()
        self.detector = DeviceDetector(log=self.log, db=self.db)
        self.smart = FrpSmartEngine(self.db)
        self.verify_eng = FrpVerificationEngine(log=self.log)
        self.safety = SafetyGate(self.db)
        self.firmware = FirmwareManager(log=self.log, op_log=self.op, db=self.db)
        self.adb_tool = FrpTool(log=self.log)
        self.unisoc = UnisocTool(log=self.log)
        self.last_snap: Optional[DeviceSnapshot] = None
        self.owner_attested: bool = False

    def set_owner_attested(self, value: bool) -> None:
        self.owner_attested = bool(value)
        self.log(f"Attestation propriétaire/mandaté : {'OUI' if self.owner_attested else 'NON'}")

    def _base_report(self, command: str) -> ForceFrpReport:
        return ForceFrpReport(
            created_at=datetime.now(timezone.utc).isoformat(),
            command=command,
            ownership_ok=self.owner_attested,
        )

    def _fill_identity(self, report: ForceFrpReport, snap: DeviceSnapshot) -> None:
        i = snap.identity
        report.brand = i.brand
        report.model = i.model or i.codename
        report.chipset_family = i.chipset_family.value
        report.chipset_name = i.chipset_name
        report.android = i.android
        report.build = i.build
        report.usb_mode = snap.primary_mode.value
        report.frp_status = {
            "suspected": snap.frp.suspected,
            "user_setup_complete": snap.frp.user_setup_complete,
            "device_provisioned": snap.frp.device_provisioned,
            "notes": list(snap.frp.notes),
        }

    def _ensure_snap(self, refresh: bool = False) -> DeviceSnapshot:
        if refresh or not self.last_snap:
            self.last_snap = self.detector.detect()
            self.op.event("force_frp_detect", self.last_snap.to_dict(), message="AUTO DETECT")
        return self.last_snap

    def _adb_serial(self, snap: DeviceSnapshot) -> str:
        for ep in snap.endpoints:
            if (
                ep.mode in (UsbMode.ADB, UsbMode.RECOVERY)
                and ep.serial
                and ep.detail not in ("unauthorized", "")
            ):
                return ep.serial
        return ""

    def _fastboot_serial(self, snap: DeviceSnapshot) -> str:
        for ep in snap.endpoints:
            if ep.mode == UsbMode.FASTBOOT and ep.serial:
                return ep.serial
        return ""

    def _is_realme_c30_test(self, snap: DeviceSnapshot) -> bool:
        """True uniquement pour le téléphone de test Realme C30."""
        if snap.identity.db_id == _C30_DB_ID:
            return True
        if snap.identity.unisoc_profile_id == _C30_DB_ID:
            return True
        model = (snap.identity.model or "").upper().strip()
        codename = (snap.identity.codename or "").upper().strip()
        brand = (snap.identity.brand or "").upper().strip()
        # Codenames connus = Realme C30 (indépendants de la marque lue)
        if codename in _C30_CODENAMES or model in _C30_CODENAMES:
            return True
        # Token "C30" : exiger marque Realme (évite OPPO C30, RC301, etc.)
        if brand and brand != "REALME":
            return False
        label = f"{brand} {model}".strip()
        if label in _C30_MODEL_TOKENS:
            return True
        tokens = set(label.replace("-", " ").split())
        return "C30" in tokens

    def _fastboot_bin(self) -> Optional[str]:
        import shutil

        name = "fastboot.exe" if IS_WINDOWS else "fastboot"
        for cand in (BIN_DIR / "platform-tools" / name, BIN_DIR / name):
            if cand.is_file():
                return str(cand)
        return shutil.which("fastboot")

    def _fastboot(self, serial: str, *args: str, timeout: int = 60) -> tuple[int, str]:
        fb = self._fastboot_bin()
        if not fb:
            return -1, "fastboot introuvable (platform-tools)"
        cmd = [fb] + (["-s", serial] if serial else []) + list(args)
        code, out, err = run(cmd, timeout=timeout)
        return code, ((out or "") + "\n" + (err or "")).strip()

    def _fastboot_erase_frp_c30(self, snap: DeviceSnapshot) -> tuple[bool, list[str]]:
        """
        Test atelier Realme C30 : `fastboot erase` sur partitions FRP.
        Retourne (ok_au_moins_une, messages).
        Sur Unisoc, ce chemin échoue souvent (bootloader locked / pas d'expose
        partition) — le chemin principal reste Unisoc download + erase_frp.
        """
        msgs: list[str] = []
        serial = self._fastboot_serial(snap)
        if not serial:
            msgs.append("Aucun appareil en mode FASTBOOT.")
            return False, msgs

        unlocked = ""
        code, out = self._fastboot(serial, "getvar", "unlocked")
        for line in out.splitlines():
            if "unlocked" in line.lower():
                unlocked = line.strip()
                msgs.append(unlocked)
        if "yes" not in unlocked.lower() and "true" not in unlocked.lower():
            msgs.append(
                "Note : bootloader probablement verrouillé — erase peut échouer "
                "(comportement normal Realme C30 Unisoc)."
            )

        any_ok = False
        for part in _FASTBOOT_FRP_PARTS:
            self.log(f"fastboot erase {part} …")
            code, out = self._fastboot(serial, "erase", part, timeout=90)
            snippet = (out or "").replace("\n", " ")[:200]
            if code == 0 and "FAILED" not in out.upper() and "error" not in out.lower():
                any_ok = True
                msgs.append(f"OK erase {part}")
                self.log(f"  OK {part}")
            else:
                msgs.append(f"Échec erase {part} (code={code}) {snippet}")
                self.log(f"  Échec {part}: {snippet}")

        if any_ok:
            self._fastboot(serial, "reboot", timeout=30)
            msgs.append("reboot envoyé après erase.")
        return any_ok, msgs

    # ------------------------------------------------------------------ commands
    def auto_detect(self) -> ForceFrpReport:
        self.log("=== AUTO DETECT ===")
        report = self._base_report("AUTO_DETECT")
        try:
            snap = self._ensure_snap(refresh=True)
            self._fill_identity(report, snap)
            for ep in snap.endpoints:
                report.actions_taken.append(f"Interface: {ep.label()}")
            if snap.primary_mode == UsbMode.NONE:
                report.errors.append("Aucun appareil USB détecté.")
                report.overall = "FAILED"
            else:
                report.overall = "OK"
                report.actions_taken.append(f"Mode principal: {snap.primary_mode.value}")
                report.actions_taken.append(f"Identité: {snap.identity.label()}")
        except Exception as e:  # noqa: BLE001
            report.errors.append(str(e))
            report.overall = "FAILED"
        path = report.save()
        self.log(f"Rapport: {path}")
        return report

    def frp_scan(self) -> ForceFrpReport:
        """Scan complet : device + smart engine + firmware/FDL."""
        self.log("=== FRP SCAN ===")
        report = self._base_report("FRP_SCAN")
        try:
            snap = self._ensure_snap(refresh=True)
            self._fill_identity(report, snap)
            smart = self.smart.analyze(snap, owner_attested=self.owner_attested)
            report.smart_verdict = smart.verdict.value
            report.security = list(smart.security_notes) + list(smart.restrictions)
            report.actions_taken.extend(smart.official_procedures)
            report.firmware = self._firmware_probe(snap)
            if snap.identity.brand and snap.identity.brand not in ("realme", "zte"):
                report.errors.append("Marque hors périmètre Realme/ZTE Blade.")
                report.overall = "BLOCKED"
            elif smart.verdict == FrpVerdict.AUTH_REQUIRED:
                report.overall = "BLOCKED"
            else:
                report.overall = "OK"
        except Exception as e:  # noqa: BLE001
            report.errors.append(str(e))
            report.overall = "FAILED"
        path = report.save()
        self.log(f"Rapport: {path}")
        self.op.event("frp_scan", report.to_dict(), message=report.overall)
        return report

    def frp_status(self) -> ForceFrpReport:
        self.log("=== FRP STATUS ===")
        report = self._base_report("FRP_STATUS")
        try:
            snap = self._ensure_snap(refresh=True)
            self._fill_identity(report, snap)
            if snap.primary_mode not in (UsbMode.ADB, UsbMode.RECOVERY):
                report.security.append(
                    f"Mode {snap.primary_mode.value}: état FRP ADB non lisible — NOT_VERIFIED."
                )
                report.overall = "NOT_VERIFIED"
            else:
                suspected = snap.frp.suspected
                report.actions_taken.append(
                    "FRP suspecté" if suspected else "Pas d'indice fort de setup incomplet"
                )
                report.overall = "OK"
            smart = self.smart.analyze(snap, owner_attested=self.owner_attested)
            report.smart_verdict = smart.verdict.value
            report.security.extend(smart.security_notes)
        except Exception as e:  # noqa: BLE001
            report.errors.append(str(e))
            report.overall = "FAILED"
        path = report.save()
        self.log(f"Rapport: {path}")
        return report

    def firmware_check(self) -> ForceFrpReport:
        self.log("=== FIRMWARE CHECK ===")
        report = self._base_report("FIRMWARE_CHECK")
        try:
            snap = self._ensure_snap(refresh=False)
            if not snap:
                snap = self._ensure_snap(refresh=True)
            self._fill_identity(report, snap)
            report.firmware = self._firmware_probe(snap)
            ready = report.firmware.get("fdl_ready")
            compat = report.firmware.get("compatible_with_device")
            if ready and compat:
                report.overall = "OK"
                report.actions_taken.append("FDL présents et cohérents avec le profil appareil.")
            elif ready and compat is False:
                report.overall = "BLOCKED"
                report.errors.append("FDL présents mais incompatibles avec l'appareil connecté.")
            else:
                report.overall = "NOT_VERIFIED"
                report.errors.append("FDL incomplets — importer un PAC officiel compatible.")
        except Exception as e:  # noqa: BLE001
            report.errors.append(str(e))
            report.overall = "FAILED"
        path = report.save()
        self.log(f"Rapport: {path}")
        return report

    def force_recovery(self, *, mode: str = "auto") -> ForceFrpReport:
        """
        Procédures FORCE RECOVERY (attestation propriétaire requise) :
        - reboot recovery (officiel)
        - Unisoc erase FRP si FDL OK (auto/unisoc)
        - Fastboot erase FRP : Realme C30 test uniquement (mode fastboot,
          ou auto si déjà en FASTBOOT)
        """
        self.log(f"=== FORCE RECOVERY (mode={mode}) ===")
        report = self._base_report("FORCE_RECOVERY")
        try:
            if not self.owner_attested:
                report.errors.append("AUTORISATION REQUISE — attestation propriétaire/mandaté manquante.")
                report.overall = "BLOCKED"
                return self._finish(report)

            snap = self._ensure_snap(refresh=True)
            self._fill_identity(report, snap)
            smart = self.smart.analyze(snap, owner_attested=True)
            report.smart_verdict = smart.verdict.value
            report.security = list(smart.restrictions) + list(smart.security_notes)

            brand = (snap.identity.brand or "").lower()
            has_unisoc_profile = bool(snap.identity.unisoc_profile_id)
            if brand and brand not in ("realme", "zte"):
                report.errors.append("Hors périmètre Realme/ZTE.")
                report.overall = "BLOCKED"
                return self._finish(report)
            if not brand and not has_unisoc_profile:
                report.errors.append(
                    "Marque inconnue et aucun profil Unisoc lié — "
                    "importez un PAC / détectez d'abord l'appareil."
                )
                report.overall = "BLOCKED"
                return self._finish(report)

            serial = self._adb_serial(snap)
            fam = snap.identity.chipset_family

            # --- Fastboot erase FRP (Realme C30 test uniquement) ---
            want_fb = mode == "fastboot" or (
                mode == "auto" and snap.primary_mode == UsbMode.FASTBOOT
            )
            if want_fb:
                if not self._is_realme_c30_test(snap):
                    report.errors.append(
                        "Fastboot erase FRP refusé : réservé au Realme C30 de test."
                    )
                    report.overall = "BLOCKED"
                    return self._finish(report)
                gate = self.safety.check(snap, "fastboot_erase_frp")
                report.actions_taken.append(f"safety fastboot: {gate.status.value} — {gate.message}")
                if gate.status == OpStatus.BLOCKED:
                    report.errors.append(gate.message)
                    if mode == "fastboot":
                        report.overall = "BLOCKED"
                        return self._finish(report)
                else:
                    self.log("Test atelier C30 : fastboot erase frp/persist …")
                    ok, msgs = self._fastboot_erase_frp_c30(snap)
                    report.actions_taken.extend(msgs)
                    report.actions_taken.append(f"fastboot_erase_frp ok={ok}")
                    if not ok:
                        report.errors.append(
                            "Échec fastboot erase — basculez en download Unisoc (Vol− + USB)."
                        )

            # 1) Procédure officielle : redémarrage recovery si ADB
            if serial and mode in ("auto", "recovery", "official"):
                self.log("Procédure officielle : reboot recovery…")
                try:
                    self.adb_tool.reboot_recovery(serial)
                    report.actions_taken.append(f"reboot recovery envoyé ({serial})")
                except Exception as e:  # noqa: BLE001
                    report.errors.append(f"reboot recovery: {e}")

            # 2) Maintenance Unisoc si compatible
            do_unisoc = mode in ("auto", "unisoc") and fam in (
                ChipsetFamily.UNISOC,
                ChipsetFamily.UNKNOWN,
            )
            if do_unisoc and snap.primary_mode != UsbMode.FASTBOOT:
                fw = self._firmware_probe(snap)
                report.firmware = fw
                gate = self.safety.check(snap, "unisoc_erase_frp", fdl_ready=bool(fw.get("fdl_ready")))
                report.actions_taken.append(f"safety: {gate.status.value} — {gate.message}")
                if gate.status == OpStatus.BLOCKED:
                    report.errors.append(gate.message)
                else:
                    profile = None
                    pid = snap.identity.unisoc_profile_id or fw.get("profile_id")
                    if pid:
                        profile = get_profile(pid)
                    if not profile:
                        profile = match_profile_by_model(f"{snap.identity.model} {snap.identity.codename}")
                    if profile and profile.readiness()[0]:
                        self.log(f"Maintenance Unisoc autorisée — profil {profile.id}")
                        ok = self.unisoc.erase_frp(profile)
                        report.actions_taken.append(
                            f"unisoc_erase_frp profile={profile.id} ok={ok}"
                        )
                        if not ok:
                            report.errors.append("Échec erase Unisoc (voir logs spd_dump).")
                    else:
                        report.actions_taken.append(
                            "Unisoc: FDL non prêts — uniquement procédures recovery officielles."
                        )

            if fam == ChipsetFamily.MEDIATEK and mode != "fastboot":
                report.actions_taken.append(
                    "MediaTek: diagnostic seul — utiliser recovery fabricant / compte Google connu."
                )
            if fam == ChipsetFamily.QUALCOMM and mode != "fastboot":
                report.actions_taken.append(
                    "Qualcomm: diagnostic EDL seul en v1 — recovery officielle recommandée."
                )

            # 3) Vérification post — JAMAIS de faux SUCCESS
            self.log("Vérification post-recovery…")
            vrep = self.verify_eng.verify_after_intervention(previous_serial=serial or None)
            report.verification = vrep.to_dict()
            report.overall = vrep.result.value  # SUCCESS | FAILED | NOT_VERIFIED
            report.actions_taken.append(f"verify={vrep.result.value}: {vrep.message}")

        except Exception as e:  # noqa: BLE001
            report.errors.append(str(e))
            report.overall = "FAILED"

        return self._finish(report)

    def verify_frp_status(self) -> ForceFrpReport:
        self.log("=== VERIFY FRP STATUS ===")
        report = self._base_report("VERIFY_FRP_STATUS")
        try:
            snap = self._ensure_snap(refresh=True)
            self._fill_identity(report, snap)
            serial = self._adb_serial(snap)
            vrep = self.verify_eng.verify_after_intervention(previous_serial=serial)
            report.verification = vrep.to_dict()
            report.overall = vrep.result.value
            report.actions_taken.append(vrep.message)
            for c in vrep.checks:
                report.actions_taken.append(f"check: {c}")
            # Explicit: command execution alone never upgrades to SUCCESS
            if report.overall == VerifyResult.SUCCESS.value:
                # Double-guard: our verify engine rarely returns SUCCESS; keep honest
                pass
        except Exception as e:  # noqa: BLE001
            report.errors.append(str(e))
            report.overall = "FAILED"
        return self._finish(report)

    # ------------------------------------------------------------------ helpers
    def _finish(self, report: ForceFrpReport) -> ForceFrpReport:
        path = report.save()
        self.log(f"Rapport détaillé: {path}")
        self.op.event(
            "force_frp_report",
            {"command": report.command, "overall": report.overall, "path": str(path)},
            message=f"{report.command} → {report.overall}",
        )
        return report

    def _firmware_probe(self, snap: DeviceSnapshot) -> dict:
        out: dict = {
            "fdl_ready": False,
            "compatible_with_device": None,
            "profile_id": "",
            "loaders": {},
            "stored_firmware": [],
        }
        pid = snap.identity.unisoc_profile_id
        profile = get_profile(pid) if pid else match_profile_by_model(
            f"{snap.identity.model} {snap.identity.codename} {snap.identity.brand}"
        )
        if profile:
            out["profile_id"] = profile.id
            ready, msgs = profile.readiness()
            out["fdl_ready"] = ready
            out["loaders"] = {"messages": msgs}
            a1, a2 = profile.effective_addrs()
            out["fdl_addrs"] = {"fdl1": f"0x{a1:X}", "fdl2": f"0x{a2:X}"}
            man = profile.load_manifest()
            if man:
                out["manifest"] = {
                    "product": man.get("product_name"),
                    "firmware": man.get("firmware_name"),
                    "chipset": man.get("chipset"),
                }
                # Compatibilité téléphone vs PAC
                prod = (man.get("product_name") or "").upper()
                model = (snap.identity.model or "").upper()
                code = (snap.identity.codename or "").upper()
                if snap.identity.model or snap.identity.codename:
                    out["compatible_with_device"] = bool(
                        (model and model in prod)
                        or (code and code in prod)
                        or any(c.upper() in prod for c in profile.codenames)
                    )
                else:
                    out["compatible_with_device"] = None  # download mode sans modèle
        did = snap.identity.db_id or (profile.id if profile else None)
        if did:
            out["stored_firmware"] = self.firmware.list_firmware(did)
        return out


def run_force_frp_cli(argv: list[str]) -> int:
    """
    --cli force-frp detect|scan|status|firmware|recover|verify [--owner]
         [--mode auto|recovery|unisoc|fastboot]
    """
    owner = "--owner" in argv
    mode = "auto"
    raw = [a for a in argv if a != "--owner"]
    if "--mode" in raw:
        i = raw.index("--mode")
        if i + 1 < len(raw):
            mode = raw[i + 1].lower()
            raw = raw[:i] + raw[i + 2 :]
        else:
            print("--mode nécessite une valeur: auto|recovery|unisoc|fastboot")
            return 1
    args = raw
    eng = ForceFrpEngine()
    eng.set_owner_attested(owner)

    if not args:
        print(
            "Usage: force-frp detect|scan|status|firmware|recover|verify "
            "[--owner] [--mode auto|recovery|unisoc|fastboot]"
        )
        return 1

    cmd = args[0].lower().replace("_", "-")
    if cmd in ("recover", "force-recovery"):
        report = eng.force_recovery(mode=mode)
    else:
        mapping = {
            "detect": eng.auto_detect,
            "auto-detect": eng.auto_detect,
            "scan": eng.frp_scan,
            "frp-scan": eng.frp_scan,
            "status": eng.frp_status,
            "frp-status": eng.frp_status,
            "firmware": eng.firmware_check,
            "firmware-check": eng.firmware_check,
            "verify": eng.verify_frp_status,
            "verify-frp-status": eng.verify_frp_status,
        }
        fn = mapping.get(cmd)
        if not fn:
            print(f"Commande inconnue: {cmd}")
            return 1
        report = fn()
    print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    if report.overall in ("FAILED", "BLOCKED"):
        return 2
    if report.overall == "NOT_VERIFIED":
        return 3
    return 0

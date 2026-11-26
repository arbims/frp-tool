#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ADVANCED RECOVERY ENGINE — Android Repair Tool (Phase 4)

Périmètre (100 % procédures autorisées) :
  1. Détection automatique du mode Recovery
  2. Identification modèle / version Android
  3. Analyse des commandes Recovery disponibles
  4. Détection des restrictions de sécurité (verified boot, verity, lock)
  5. Diagnostic de l'état FRP (lecture seule)
  6. Analyse des partitions et intégrité — LECTURE SEULE
  7. Gestion des firmwares officiels (via FirmwareManager)
  8. Réinitialisation d'usine autorisée (attestation + confirmation)
  9. Procédures officielles de récupération de compte
 10. Vérification du résultat après redémarrage (Verification Engine strict)

Ce module n'efface AUCUNE partition de sécurité et ne modifie AUCUNE
authentification Google : après réinitialisation, le compte Google d'origine
reste demandé (comportement antivol normal, documenté en section 9).
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional

from core_types import (
    ChipsetFamily,
    DeviceSnapshot,
    OpResult,
    OpStatus,
    RiskLevel,
    UsbMode,
)
from device_db import DeviceDatabase
from device_detector import DeviceDetector
from firmware_mgr import FirmwareManager
from frp_backend import AdbManager, run
from frp_smart_engine import FrpSmartEngine
from frp_verify_engine import FrpVerificationEngine, VerificationReport
from op_log import OperationLog
from unisoc_profiles import get_profile

LogFn = Callable[[str], None]

# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

# États verified boot (ro.boot.verifiedbootstate)
VERIFIEDBOOT_MEANING = {
    "green": "Démarrage vérifié OK — firmware intact, bootloader verrouillé",
    "yellow": "Bootloader déverrouillé — vérification AVB désactivée",
    "orange": "Bootloader déverrouillé (OEM unlock)",
    "red": "Intégrité corrompue — image système non valide",
}

# Menus recovery typiques (guidance UI — le menu réel varie selon le build)
RECOVERY_MENUS = {
    "realme": [
        "Reboot system now",
        "Reboot to bootloader",
        "Apply Update from sdcard / oxide",
        "Apply Update from ADB (sideload)",
        "Wipe Data → Factory Reset (peut demander le code de verrouillage écran)",
        "Connect with AI Assistant (suite PC realme)",
        "View Logs",
    ],
    "zte": [
        "Reboot system now",
        "Apply update from ADB",
        "Apply update from sdcard",
        "Wipe data/factory reset",
        "Wipe cache partition",
        "Mount /system (certains builds)",
    ],
    "aosp": [
        "Reboot system now",
        "Reboot to bootloader",
        "Apply update from ADB",
        "Apply update from SD card",
        "Wipe data/factory reset",
        "Wipe cache partition",
        "Mount /system",
        "View recovery logs",
        "Run graphics test / locale test",
        "Power off",
    ],
}

# Binaires recovery recherchés pour l'analyse de commandes disponibles
RECOVERY_BINARIES = [
    "/sbin/updater",
    "/sbin/adbd",
    "/sbin/recovery",
    "/system/bin/updater",
    "/system/bin/update_engine",
    "/system/bin/sideload",
    "/system/bin/recovery",
]

# Procédures officielles de récupération de compte
ACCOUNT_RECOVERY_STEPS = [
    "Récupération compte Google : https://accounts.google.com/signin/recovery",
    "Déverrouillage à distance (compte connecté) : https://android.com/find",
    "Appareil de confiance / SMS de vérification / questions de récupération",
    "Compte professionnel/école : administrateur Workspace du client",
]

BRAND_SUPPORT = {
    "realme": [
        "Support officiel realme : https://support.realme.com (sav + preuve d'achat)",
        "Centre de service agréé : déverrouillage par le constructeur après dossier",
    ],
    "zte": [
        "Support ZTE : https://www.ztedevices.com support + preuve d'achat",
        "Appareil opérateur : contacter l'opérateur vendeur (lien compte)",
    ],
}


# ---------------------------------------------------------------------------
# Rapports
# ---------------------------------------------------------------------------


@dataclass
class RecoveryReport:
    created_at: str = ""
    mode: str = ""
    serial: str = ""
    identity: dict = field(default_factory=dict)
    recovery_commands: dict = field(default_factory=dict)
    security: dict = field(default_factory=dict)
    frp: dict = field(default_factory=dict)
    partitions: dict = field(default_factory=dict)
    firmware: dict = field(default_factory=dict)
    procedures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def summary_lines(self) -> list[str]:
        lines = [
            f"Mode         : {self.mode or '—'}  (serial {self.serial or '—'})",
            f"Identité     : {self.identity.get('label', 'inconnue')}",
            f"Android      : {self.identity.get('android', '?')}  (SDK {self.identity.get('sdk', '?')})",
            f"Build        : {self.identity.get('build', '—')}",
            f"Restictions  : {self.security.get('summary', '—')}",
            f"FRP          : {self.frp.get('verdict', '—')} — {self.frp.get('message', '')}",
            f"Partitions   : {self.partitions.get('summary', '—')}",
            f"Firmware     : {self.firmware.get('summary', '—')}",
        ]
        if self.recovery_commands.get("available"):
            lines.append("Commandes recovery : " + ", ".join(self.recovery_commands["available"]))
        lines.append("--- Procédures ---")
        lines.extend(f"  • {p}" for p in self.procedures)
        if self.notes:
            lines.append("--- Notes ---")
            lines.extend(f"  • {n}" for n in self.notes)
        return lines


# ---------------------------------------------------------------------------
# Moteur
# ---------------------------------------------------------------------------


class RecoveryEngine:
    def __init__(self, log: Optional[LogFn] = None, op_log: Optional[OperationLog] = None):
        self.op = op_log or OperationLog(sink=log or print, session_name="recovery")
        self.log: LogFn = log or self.op.as_print()
        self.db = DeviceDatabase()
        self.detector = DeviceDetector(log=self.log, db=self.db)
        self.adb = AdbManager(self.log)
        self.firmware = FirmwareManager(log=self.log, op_log=self.op, db=self.db)
        self.smart = FrpSmartEngine(db=self.db)
        self.verify_eng = FrpVerificationEngine(log=self.log)
        self.last_snap: Optional[DeviceSnapshot] = None

    # ------------------------------------------------------------- helpers
    def _shell(self, serial: str, *cmd: str, timeout: int = 20) -> tuple[int, str]:
        args = self.adb.cmd("-s", serial, "shell", *cmd)
        if not args:
            return -1, ""
        code, out, _ = run(args, timeout=timeout)
        return code, (out or "").strip()

    def _getprop(self, serial: str, prop: str) -> str:
        _, out = self._shell(serial, "getprop", prop)
        return out

    def _fastboot_bin(self) -> Optional[str]:
        import shutil

        from frp_backend import BIN_DIR, IS_WINDOWS

        name = "fastboot.exe" if IS_WINDOWS else "fastboot"
        for cand in (BIN_DIR / "platform-tools" / name, BIN_DIR / name):
            if cand.exists():
                return str(cand)
        return shutil.which("fastboot")

    def _fastboot(self, serial: str, *args: str, timeout: int = 30) -> tuple[int, str]:
        fb = self._fastboot_bin()
        if not fb:
            return -1, "fastboot introuvable"
        cmd = [fb] + (["-s", serial] if serial else []) + list(args)
        code, out, err = run(cmd, timeout=timeout)
        return code, ((out or "") + "\n" + (err or "")).strip()

    def _ensure_snap(self, refresh: bool = True) -> Optional[DeviceSnapshot]:
        if self.last_snap and not refresh:
            return self.last_snap
        try:
            self.last_snap = self.detector.detect()
        except Exception as e:  # noqa: BLE001
            self.log(f"Détection impossible : {e}")
            return None
        return self.last_snap

    def _adb_serial(self, snap: DeviceSnapshot) -> str:
        for ep in snap.endpoints:
            if ep.mode in (UsbMode.ADB, UsbMode.RECOVERY) and ep.detail in ("authorized", "recovery", "sideload"):
                return ep.serial
        return ""

    def _fastboot_serial(self, snap: DeviceSnapshot) -> str:
        for ep in snap.endpoints:
            if ep.mode == UsbMode.FASTBOOT:
                return ep.serial
        return ""

    # ------------------------------------------- 1. détection mode recovery
    def detect_recovery_mode(self) -> dict:
        """Retourne le mode USB dominant et les indices recovery."""
        snap = self._ensure_snap()
        if not snap:
            return {"mode": "none", "serial": "", "indices": ["Détection impossible."]}
        in_recovery = [ep for ep in snap.endpoints if ep.mode == UsbMode.RECOVERY]
        indices: list[str] = []
        for ep in in_recovery:
            indices.append(f"{ep.serial} : adb state={ep.detail}")
        if snap.primary_mode == UsbMode.RECOVERY:
            indices.append("Mode RECOVERY confirmé (adb reports recovery/sideload).")
        elif snap.primary_mode == UsbMode.FASTBOOT:
            indices.append("Mode FASTBOOT/bootloader détecté.")
        elif snap.primary_mode == UsbMode.ADB:
            serial = self._adb_serial(snap)
            if serial and self._getprop(serial, "ro.bootmode") == "recovery":
                indices.append("ro.bootmode=recovery → environnement recovery.")
        result = {
            "mode": snap.primary_mode.value,
            "serial": self._adb_serial(snap) or self._fastboot_serial(snap),
            "indices": indices or ["Aucun indice recovery — démarrage système normal."],
            "endpoints": [ep.label() for ep in snap.endpoints],
        }
        self.op.event("recovery_mode", result, message=f"Mode : {result['mode']}")
        return result

    # --------------------------------- 3. analyse commandes recovery (ADB)
    def analyze_recovery_commands(self, serial: str) -> dict:
        """
        En recovery, adbd tourne : on sonde les binaires disponibles et on
        fournit le menu attendu selon la marque. Lecture seule.
        """
        available: list[str] = []
        for path in RECOVERY_BINARIES:
            code, out = self._shell(serial, "ls", path)
            if code == 0 and out and "No such file" not in out:
                available.append(path.split("/")[-1] + f" ({path})")
        props = {
            "ro.bootmode": self._getprop(serial, "ro.bootmode"),
            "ro.boot.veritymode": self._getprop(serial, "ro.boot.veritymode"),
            "ro.boot.verifiedbootstate": self._getprop(serial, "ro.boot.verifiedbootstate"),
            "ro.product.device": self._getprop(serial, "ro.product.device"),
            "ro.build.ab_update": self._getprop(serial, "ro.build.ab_update"),
        }
        brand = (self._getprop(serial, "ro.product.brand") or "").lower()
        menu_key = "realme" if "realme" in brand or brand.startswith("rmx") else (
            "zte" if "zte" in brand or "blade" in brand else "aosp"
        )
        sideload = bool(props["ro.bootmode"])  # adbd recovery expose sideload
        return {
            "available": available,
            "props": props,
            "sideload_possible": sideload,
            "expected_menu": RECOVERY_MENUS[menu_key],
            "menu_note": (
                "Le menu réel est navigation physique (volume/power). "
                "ADB sideload : `adb sideload <zip officiel>` depuis l'hôte."
            ),
        }

    # ------------------------------------- 4. restrictions de sécurité
    def security_restrictions(self, snap: DeviceSnapshot, serial: str, fb_serial: str) -> dict:
        restrictions: list[str] = []
        data: dict = {}
        if serial:
            vbs = self._getprop(serial, "ro.boot.verifiedbootstate")
            verity = self._getprop(serial, "ro.boot.veritymode")
            flash_locked = self._getprop(serial, "ro.boot.flash.locked")
            oem_unlock = self._getprop(serial, "persist.sys.oem_unlock_allowed")
            vbmeta = self._getprop(serial, "ro.boot.vbmeta.digest")
            data.update(
                {
                    "verifiedbootstate": vbs,
                    "verifiedboot_meaning": VERIFIEDBOOT_MEANING.get(vbs, "inconnu"),
                    "veritymode": verity,
                    "flash_locked": flash_locked,
                    "oem_unlock_allowed": oem_unlock,
                    "vbmeta_digest": vbmeta[:32] + "…" if vbmeta else "",
                }
            )
            if vbs == "red":
                restrictions.append("verifiedbootstate=red : intégrité firmware rompue — reflash officiel requis.")
            if vbs in ("orange", "yellow"):
                restrictions.append("Bootloader déverrouillé : garantie possiblement annulée, KEystore invalide.")
            if verity == "disabled":
                restrictions.append("dm-verity désactivé.")
            if flash_locked == "0":
                restrictions.append("Flash lock retiré (OEM unlock).")
        if fb_serial:
            code, out = self._fastboot(fb_serial, "getvar", "all")
            vars_ = {}
            for line in out.splitlines():
                line = line.strip().removeprefix("(bootloader)")
                if ":" in line:
                    k, _, v = line.partition(":")
                    k, v = k.strip(), v.strip()
                    if k and not k.startswith("finished") and "partition-size" not in k:
                        vars_[k] = v
            data["fastboot_vars"] = vars_
            if vars_.get("unlocked", "").lower() == "yes":
                restrictions.append("fastboot unlocked=yes : bootloader déverrouillé.")
            if vars_.get("secure", "").lower() == "yes":
                restrictions.append("fastboot secure=yes : images signées exigées au flash.")
        data["summary"] = "; ".join(restrictions) if restrictions else "Aucune restriction anormale détectée."
        return data

    # ------------------------------------------------ 5. diagnostic FRP
    def frp_diagnosis(self, snap: DeviceSnapshot, owner_attested: bool = False) -> dict:
        rep = self.smart.analyze(snap, owner_attested=owner_attested)
        return {
            "verdict": rep.verdict.value,
            "message": "; ".join(rep.security_notes)[:300],
            "security_notes": rep.security_notes,
            "restrictions": rep.restrictions,
            "official_procedures": rep.official_procedures,
            "state": rep.data.get("frp_state", {}),
        }

    # ---------------------------- 6. analyse partitions — LECTURE SEULE
    def partitions_readonly(self, snap: DeviceSnapshot, serial: str, fb_serial: str) -> dict:
        result: dict = {"mode": snap.primary_mode.value, "read_only": True}
        if serial:
            code, out = self._shell(serial, "ls", "-l", "/dev/block/by-name")
            if code == 0 and out and "No such file" not in out:
                parts = {}
                for line in out.splitlines():
                    bits = line.split()
                    if len(bits) >= 2:
                        parts[bits[-1]] = bits[-2]  # nom -> target
                result["by_name"] = parts
                result["count"] = len(parts)
            code, out = self._shell(serial, "df", "-h")
            if code == 0:
                result["df"] = out.splitlines()[:40]
            code, out = self._shell(serial, "getprop", "ro.boot.slot_suffix")
            if out:
                result["active_slot"] = out
        if fb_serial:
            code, out = self._fastboot(fb_serial, "getvar", "all")
            sizes = {}
            for line in out.splitlines():
                line = line.strip().removeprefix("(bootloader)").strip()
                if line.startswith("partition-size") and ":" in line:
                    k, _, v = line.partition(":")
                    sizes[k.split(":", 1)[-1]] = v.strip()
            if sizes:
                result["partition_sizes"] = sizes
        result["summary"] = (
            f"{result.get('count', len(result.get('partition_sizes', {})))} partitions listées "
            "(lecture seule, aucune modification)."
        )
        if not result.get("by_name") and not result.get("partition_sizes"):
            result["summary"] = (
                "Pas d'inventaire partitions accessible (ADB sans privilèges en system normal "
                "→ passer en recovery pour by-name)."
            )
        return result

    # ------------------------------------------ 7. firmwares officiels
    def firmware_status(self, snap: DeviceSnapshot) -> dict:
        did = snap.identity.db_id
        items = self.firmware.list_firmware(did) if did else self.firmware.list_firmware()
        ready = [i for i in items if i.get("meta", {}).get("fdl_ok")]
        out = {
            "device_id": did or "",
            "stored": [{"device_id": i["device_id"], "pacs": i["pac_files"], "fdl_ok": i["meta"].get("fdl_ok", False)} for i in items],
            "summary": (
                f"{len(items)} entrée(s) firmware locale, {len(ready)} avec FDL vérifiés."
                if items
                else "Aucun firmware importé — `--cli fw import officiel.pac`."
            ),
        }
        if snap.identity.unisoc_profile_id:
            prof = get_profile(snap.identity.unisoc_profile_id)
            out["profile_ready"] = bool(prof and prof.readiness()[0])
        return out

    # --------------------------- 8. réinitialisation d'usine autorisée
    def factory_reset(
        self,
        *,
        owner_attested: bool = False,
        confirm: bool = False,
        method: str = "auto",
    ) -> OpResult:
        """
        Réinitialisation d'usine autorisée (propriétaire/mandat + confirmation).
        Méthodes : recovery (guidé + reboot) ou fastboot -w (efface userdata/
        metadata/cache uniquement). N'atteint jamais frp/persist : le compte
        Google d'origine restera demandé après le reset — c'est la protection
        antivol, et elle est conservée volontairement.
        """
        op = "factory_reset"
        if not owner_attested:
            return OpResult(
                OpStatus.BLOCKED, op,
                "AUTORISATION REQUISE — attestation propriétaire/mandaté manquante.",
                RiskLevel.HIGH,
            )
        if not confirm:
            return OpResult(
                OpStatus.BLOCKED, op,
                "Confirmation explicite requise (toutes les données utilisateur seront effacées).",
                RiskLevel.HIGH,
                steps=["Relancer avec confirm=True / case GUI."],
            )
        snap = self._ensure_snap()
        if not snap:
            return OpResult(OpStatus.ERROR, op, "Aucun appareil détecté.", RiskLevel.HIGH)

        serial = self._adb_serial(snap)
        fb_serial = self._fastboot_serial(snap)
        steps = [
            "Rappel : après ce wipe, l'appareil demandera le compte Google déjà synchronisé (FRP).",
            "Si l'utilisateur a perdu son compte → procédures section récupération de compte.",
        ]

        if method in ("auto", "fastboot") and fb_serial:
            code, out = self._fastboot(fb_serial, "-w", timeout=120)
            ok = code == 0 and "FAILED" not in out.upper()
            self.op.event("factory_reset_fastboot", {"code": code, "out": out[:500]},
                          level="info" if ok else "error", message="fastboot -w")
            return OpResult(
                OpStatus.OK if ok else OpStatus.ERROR, op,
                "Wipe userdata/metadata/cache effectué (fastboot -w)." if ok else f"Échec fastboot -w : {out[:200]}",
                RiskLevel.HIGH,
                steps=steps + ["Redémarrer : fastboot reboot."],
            )
        if method in ("auto", "recovery") and serial:
            args = self.adb.cmd("-s", serial, "reboot", "recovery")
            code, _, _ = run(args, timeout=30) if args else (-1, "", "")
            ok = code == 0
            steps += [
                "Dans le menu recovery : Wipe data/factory reset → confirmer.",
                "Puis Reboot system now.",
            ]
            self.op.event("factory_reset_recovery", {"code": code}, level="info" if ok else "error",
                          message="Reboot recovery pour wipe manuel")
            return OpResult(
                OpStatus.OK if ok else OpStatus.ERROR, op,
                "Redémarrage en recovery envoyé — wipe à valider sur l'appareil." if ok
                else "Échec du redémarrage recovery.",
                RiskLevel.HIGH,
                steps=steps,
            )
        return OpResult(
            OpStatus.BLOCKED, op,
            "Aucun canal compatible (ADB autorisé ou fastboot) — mode download non supporté pour le reset.",
            RiskLevel.MEDIUM,
        )

    # ---------------------- 9. procédures officielles récupération compte
    def account_recovery_procedures(self, snap: Optional[DeviceSnapshot] = None) -> list[str]:
        steps = list(ACCOUNT_RECOVERY_STEPS)
        brand = (snap.identity.brand if snap else "").lower()
        steps.extend(BRAND_SUPPORT.get(brand, []))
        steps.append(
            "Appareil d'occasion : le vendeur doit retirer son compte (Paramètres → Comptes) "
            "ou à distance via android.com/find ; sinon garantie vendeur / SAV."
        )
        return steps

    # ---------------------------- 10. vérification après redémarrage
    def verify_after_reboot(self, wait_boot_sec: int = 90, previous_serial: str = "") -> dict:
        """
        Attend sys.boot_completed puis passe par le Verification Engine strict
        (SUCCESS uniquement sur preuves croisées — jamais de faux SUCCESS).
        """
        deadline = time.time() + wait_boot_sec
        booted = False
        serial = ""
        while time.time() < deadline:
            snap = self._ensure_snap(refresh=True)
            if snap:
                serial = self._adb_serial(snap)
                if serial and self._getprop(serial, "sys.boot_completed") == "1":
                    booted = True
                    break
            time.sleep(5)
        vrep: VerificationReport = self.verify_eng.verify_after_intervention(
            expect_boot=booted, previous_serial=previous_serial or None
        )
        payload = vrep.to_dict()
        payload["boot_completed"] = booted
        self.op.event("recovery_verify", payload, message=f"Verify : {vrep.result.value} (boot={booted})")
        return payload

    # ------------------------------------------------------------ analyse complète
    def analyze(self, owner_attested: bool = False) -> RecoveryReport:
        from datetime import datetime, timezone

        rep = RecoveryReport(created_at=datetime.now(timezone.utc).isoformat())
        snap = self._ensure_snap()
        if not snap:
            rep.notes.append("Aucun appareil détecté.")
            rep.procedures = self.account_recovery_procedures(None)
            return rep
        rep.mode = snap.primary_mode.value
        ident = snap.identity
        rep.serial = self._adb_serial(snap) or self._fastboot_serial(snap)
        rep.identity = {
            "label": ident.label(),
            "brand": ident.brand,
            "model": ident.model,
            "codename": ident.codename,
            "android": ident.android,
            "sdk": ident.sdk,
            "build": ident.build,
            "chipset": ident.chipset_name or ident.chipset_family.value,
            "db_id": ident.db_id,
        }
        serial = self._adb_serial(snap)
        fb_serial = self._fastboot_serial(snap)

        if snap.primary_mode in (UsbMode.ADB, UsbMode.RECOVERY) and serial:
            rep.recovery_commands = self.analyze_recovery_commands(serial)
        rep.security = self.security_restrictions(snap, serial, fb_serial)
        rep.frp = self.frp_diagnosis(snap, owner_attested=owner_attested)
        rep.partitions = self.partitions_readonly(snap, serial, fb_serial)
        rep.firmware = self.firmware_status(snap)

        procs: list[str] = []
        if snap.primary_mode == UsbMode.RECOVERY:
            procs.append("Mode recovery actif : menu de l'appareil ou `adb sideload` du package officiel.")
        procs.extend(rep.frp.get("official_procedures", []))
        procs.extend(self.account_recovery_procedures(snap))
        rep.procedures = procs

        if rep.frp.get("restrictions"):
            rep.notes.extend(rep.frp["restrictions"])
        return rep


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def run_recovery_cli(argv: list[str]) -> int:
    """
    --cli recovery scan
    --cli recovery analyze [--attested]
    --cli recovery partitions
    --cli recovery firmware
    --cli recovery reset --attested --confirm [--method auto|recovery|fastboot]
    --cli recovery account
    --cli recovery verify [--wait SEC]
    """
    eng = RecoveryEngine()
    cmd = argv[0] if argv else "analyze"

    if cmd == "scan":
        print(json.dumps(eng.detect_recovery_mode(), indent=2, ensure_ascii=False))
        return 0

    if cmd == "analyze":
        attested = "--attested" in argv
        rep = eng.analyze(owner_attested=attested)
        print("\n".join(rep.summary_lines()))
        return 0

    if cmd == "partitions":
        snap = eng._ensure_snap()
        if not snap:
            print("Aucun appareil.")
            return 1
        print(json.dumps(
            eng.partitions_readonly(snap, eng._adb_serial(snap), eng._fastboot_serial(snap)),
            indent=2, ensure_ascii=False,
        ))
        return 0

    if cmd == "firmware":
        snap = eng._ensure_snap()
        print(json.dumps(eng.firmware_status(snap) if snap else {"summary": "Aucun appareil"},
                         indent=2, ensure_ascii=False))
        return 0

    if cmd == "reset":
        # Extraire la méthode proprement
        method = "auto"
        if "--method" in argv:
            try:
                idx = argv.index("--method") + 1
                if idx < len(argv) and argv[idx]:
                    method = argv[idx]
            except (ValueError, IndexError):
                pass
        
        res = eng.factory_reset(
            owner_attested="--attested" in argv,
            confirm="--confirm" in argv,
            method=method,
        )
        print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
        return 0 if res.status == OpStatus.OK else 2

    if cmd == "account":
        snap = eng.last_snap
        for s in eng.account_recovery_procedures(snap):
            print(" • " + s)
        return 0

    if cmd == "verify":
        wait = 90
        if "--wait" in argv:
            try:
                wait = int(argv[argv.index("--wait") + 1])
            except (ValueError, IndexError):
                pass
        print(json.dumps(eng.verify_after_reboot(wait_boot_sec=wait), indent=2, ensure_ascii=False))
        return 0

    print("Sous-commandes : scan | analyze | partitions | firmware | reset | account | verify")
    return 1


if __name__ == "__main__":
    import sys

    sys.exit(run_recovery_cli(sys.argv[1:]))

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FRP Verification Engine — résultats SUCCESS / FAILED / NOT_VERIFIED uniquement.
Aucun faux SUCCESS : une commande exécutée ≠ FRP levé.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Callable, Optional

from core_types import UsbMode
from device_detector import DeviceDetector
from frp_backend import AdbManager, run

LogFn = Callable[[str], None]


class VerifyResult(str, Enum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    NOT_VERIFIED = "NOT_VERIFIED"


@dataclass
class VerificationReport:
    result: VerifyResult
    message: str
    checks: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["result"] = self.result.value
        return d


class FrpVerificationEngine:
    def __init__(self, log: Optional[LogFn] = None):
        self.log = log or print
        self.detector = DeviceDetector(log=self.log)
        self.adb = AdbManager(self.log)

    def verify_after_intervention(
        self,
        *,
        expect_boot: bool = True,
        previous_serial: str | None = None,
    ) -> VerificationReport:
        """
        Re-sonde le téléphone. SUCCESS seulement si preuves positives croisées.
        """
        checks: list[str] = []
        evidence: dict = {}

        snap = self.detector.detect()
        evidence["primary_mode"] = snap.primary_mode.value
        evidence["identity"] = {
            "brand": snap.identity.brand,
            "model": snap.identity.model,
            "android": snap.identity.android,
        }

        if snap.primary_mode == UsbMode.NONE:
            checks.append("Aucun mode USB après intervention.")
            return VerificationReport(
                VerifyResult.NOT_VERIFIED,
                "Impossible de confirmer : téléphone non visible (éteint, driver, câble).",
                checks,
                evidence,
            )

        if snap.primary_mode in (
            UsbMode.DOWNLOAD_UNISOC,
            UsbMode.DOWNLOAD_QUALCOMM,
            UsbMode.DOWNLOAD_MTK,
            UsbMode.FASTBOOT,
        ):
            checks.append(f"Toujours en mode {snap.primary_mode.value} — boot Android non confirmé.")
            return VerificationReport(
                VerifyResult.NOT_VERIFIED,
                "NOT_VERIFIED : appareil en mode download/fastboot, pas de preuve d'écran setup libre.",
                checks,
                evidence,
            )

        # ADB / recovery
        serial = previous_serial
        for ep in snap.endpoints:
            if ep.mode.value in ("adb", "recovery") and ep.serial and ep.detail != "unauthorized":
                serial = ep.serial
                break

        if not serial:
            checks.append("Pas de session ADB authorized.")
            return VerificationReport(
                VerifyResult.NOT_VERIFIED,
                "NOT_VERIFIED : pas d'ADB pour lire l'état setup/FRP.",
                checks,
                evidence,
            )

        evidence["serial"] = serial
        setup = self._settings(serial, "secure", "user_setup_complete")
        prov = self._settings(serial, "global", "device_provisioned")
        evidence["user_setup_complete"] = setup
        evidence["device_provisioned"] = prov
        checks.append(f"user_setup_complete={setup!r}")
        checks.append(f"device_provisioned={prov!r}")

        # Boot OK?
        boot = self._getprop(serial, "sys.boot_completed")
        evidence["sys.boot_completed"] = boot
        checks.append(f"sys.boot_completed={boot!r}")

        if expect_boot and boot not in ("1", "true"):
            return VerificationReport(
                VerifyResult.NOT_VERIFIED,
                "NOT_VERIFIED : boot Android non confirmé (sys.boot_completed).",
                checks,
                evidence,
            )

        # FRP Google account still required? We cannot fully know without UI.
        # Positive SUCCESS only if setup flags show completed AND device was previously suspected incomplete
        # OR setup complete with accounts_db heuristic unavailable → still NOT_VERIFIED for Google lock
        google = self._shell(serial, "pm", "list", "users")
        evidence["users"] = google[:200]
        checks.append("pm list users lu (ne prouve pas l'absence de FRP Google).")

        # Strict policy: never claim SUCCESS solely because erase_part returned 0
        if setup == "1" and prov == "1" and boot in ("1", "true"):
            checks.append(
                "Setup flags à 1 — l'appareil a peut-être passé l'assistant, "
                "MAIS l'écran peut encore exiger le compte Google d'origine."
            )
            return VerificationReport(
                VerifyResult.NOT_VERIFIED,
                "NOT_VERIFIED : flags système OK, mais authentification Google non prouvable sans validation opérateur.",
                checks,
                evidence,
            )

        if setup in ("0", "null", None) or prov in ("0", "null", None):
            return VerificationReport(
                VerifyResult.FAILED,
                "FAILED : setup toujours incomplet après intervention.",
                checks,
                evidence,
            )

        return VerificationReport(
            VerifyResult.NOT_VERIFIED,
            "NOT_VERIFIED : données insuffisantes pour confirmer la levée du FRP.",
            checks,
            evidence,
        )

    def _getprop(self, serial: str, prop: str) -> str:
        args = self.adb.cmd("-s", serial, "shell", "getprop", prop)
        if not args:
            return ""
        _, out, _ = run(args, timeout=15)
        return (out or "").strip()

    def _settings(self, serial: str, namespace: str, key: str) -> str | None:
        args = self.adb.cmd("-s", serial, "shell", "settings", "get", namespace, key)
        if not args:
            return None
        _, out, _ = run(args, timeout=15)
        return (out or "").strip() or None

    def _shell(self, serial: str, *cmd: str) -> str:
        args = self.adb.cmd("-s", serial, "shell", *cmd)
        if not args:
            return ""
        _, out, _ = run(args, timeout=20)
        return (out or "").strip()

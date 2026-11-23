#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vérification de compatibilité et protection anti-brick avant opérations."""

from __future__ import annotations

from typing import Optional

from core_types import (
    ChipsetFamily,
    DeviceSnapshot,
    OpResult,
    OpStatus,
    RiskLevel,
    UsbMode,
)
from device_db import DeviceDatabase, DeviceRecord


class SafetyGate:
    """Bloque ou avertit selon risque / compatibilité."""

    DESTRUCTIVE_OPS = {
        "unisoc_erase_frp",
        "fastboot_erase_frp",
        "adb_frp_generic",
        "flash_partition",
        "erase_partition",
    }

    def __init__(self, db: Optional[DeviceDatabase] = None):
        self.db = db or DeviceDatabase()

    def record_for(self, snap: DeviceSnapshot) -> Optional[DeviceRecord]:
        if snap.identity.db_id:
            return self.db.get(snap.identity.db_id)
        text = f"{snap.identity.model} {snap.identity.codename}"
        return self.db.find(text)

    def check(self, snap: DeviceSnapshot, operation: str, **ctx) -> OpResult:
        steps: list[str] = []
        risk = RiskLevel.LOW
        rec = self.record_for(snap)

        if operation in self.DESTRUCTIVE_OPS:
            risk = RiskLevel.HIGH
            steps.append("Opération potentiellement destructive — confirmation requise.")

        # Compat chipset / module
        if operation.startswith("unisoc_"):
            if snap.identity.chipset_family not in (ChipsetFamily.UNISOC, ChipsetFamily.UNKNOWN):
                return OpResult(
                    OpStatus.BLOCKED,
                    operation,
                    f"Chipset {snap.identity.chipset_family.value} incompatible avec module Unisoc.",
                    RiskLevel.CRITICAL,
                    steps=steps,
                )
            if snap.primary_mode not in (UsbMode.DOWNLOAD_UNISOC, UsbMode.NONE, UsbMode.ADB):
                steps.append(
                    f"Mode actuel={snap.primary_mode.value} — pour erase FRP Unisoc, passez en download SPRD."
                )
            if not ctx.get("fdl_ready"):
                if operation == "unisoc_erase_frp":
                    return OpResult(
                        OpStatus.BLOCKED,
                        operation,
                        "FDL manquants. Importez d'abord un .PAC compatible.",
                        RiskLevel.HIGH,
                        steps=steps + ["Importer PAC → extraction FDL → re-vérifier."],
                    )
            risk = RiskLevel.HIGH

        if operation.startswith("mediatek_"):
            if snap.identity.chipset_family not in (ChipsetFamily.MEDIATEK, ChipsetFamily.UNKNOWN):
                return OpResult(
                    OpStatus.BLOCKED,
                    operation,
                    "Chipset non MediaTek.",
                    RiskLevel.CRITICAL,
                )
            risk = RiskLevel.MEDIUM

        if operation.startswith("qualcomm_"):
            if snap.identity.chipset_family not in (ChipsetFamily.QUALCOMM, ChipsetFamily.UNKNOWN):
                return OpResult(
                    OpStatus.BLOCKED,
                    operation,
                    "Chipset non Qualcomm.",
                    RiskLevel.CRITICAL,
                )
            if operation == "qualcomm_flash" and snap.primary_mode != UsbMode.DOWNLOAD_QUALCOMM:
                return OpResult(
                    OpStatus.BLOCKED,
                    operation,
                    "EDL 9008 requis pour les opérations Qualcomm download.",
                    RiskLevel.HIGH,
                )

        if operation == "fastboot_erase_frp":
            # Périmètre test atelier : Realme C30 uniquement (flag DB).
            if not rec or not rec.frp.get("fastboot_erase"):
                return OpResult(
                    OpStatus.BLOCKED,
                    operation,
                    "Fastboot erase FRP réservé au modèle de test Realme C30 (flag DB).",
                    RiskLevel.HIGH,
                    steps=steps,
                )
            if snap.primary_mode not in (UsbMode.FASTBOOT, UsbMode.NONE, UsbMode.ADB):
                steps.append(
                    f"Mode actuel={snap.primary_mode.value} — passez en fastboot/bootloader."
                )
            if snap.primary_mode != UsbMode.FASTBOOT:
                return OpResult(
                    OpStatus.BLOCKED,
                    operation,
                    "Mode FASTBOOT requis (reboot bootloader puis rebrancher).",
                    RiskLevel.HIGH,
                    steps=steps + ["adb reboot bootloader  OU  Vol− + Power sur C30."],
                )
            risk = RiskLevel.HIGH

        if operation == "adb_frp_generic":
            if snap.primary_mode != UsbMode.ADB:
                return OpResult(
                    OpStatus.BLOCKED,
                    operation,
                    "ADB authorized requis.",
                    RiskLevel.MEDIUM,
                )
            if rec and not rec.frp.get("adb_generic", True):
                return OpResult(
                    OpStatus.BLOCKED,
                    operation,
                    f"Sur {rec.model}, ADB générique est marqué inefficace — utiliser Unisoc/procédure officielle.",
                    RiskLevel.MEDIUM,
                    data={"hint": "unisoc_erase_frp" if rec.frp.get("unisoc_erase") else "official_recovery"},
                    steps=(rec.frp.get("official_recovery") or []) + steps,
                )

        if rec and rec.brick_notes:
            steps.append(f"Anti-brick : {rec.brick_notes}")

        # Android version soft check
        if rec and snap.identity.android and rec.android_versions:
            if snap.identity.android not in rec.android_versions:
                steps.append(
                    f"⚠ Android {snap.identity.android} hors liste DB {rec.android_versions} — prudence."
                )
                if risk == RiskLevel.LOW:
                    risk = RiskLevel.MEDIUM

        return OpResult(
            OpStatus.OK,
            operation,
            "Compatibilité OK — vous pouvez continuer avec prudence.",
            risk,
            data={"device_id": rec.id if rec else "", "mode": snap.primary_mode.value},
            steps=steps,
        )

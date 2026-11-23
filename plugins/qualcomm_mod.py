#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plugin Qualcomm : détection EDL 9008 + diagnostic compatibilité (non destructif)."""

from __future__ import annotations

from core_types import ChipsetFamily, DeviceSnapshot, OpResult, OpStatus, RiskLevel, UsbMode
from plugin_system import Plugin


class QualcommPlugin(Plugin):
    id = "qualcomm"
    name = "Qualcomm (EDL)"
    families = (ChipsetFamily.QUALCOMM,)
    description = "Détection QDLoader 9008 et diagnostic — pas de firehose flash embarqué."

    def diagnose(self, snap: DeviceSnapshot) -> OpResult:
        steps = []
        data = {
            "chipset": snap.identity.chipset_name,
            "platform": snap.identity.platform,
        }
        edl = [e for e in snap.endpoints if e.mode == UsbMode.DOWNLOAD_QUALCOMM]
        if edl:
            steps.append("Mode EDL (05c6:9008) détecté.")
            data["edl"] = [e.label() for e in edl]
            status = OpStatus.OK
            msg = f"EDL actif — appareil Qualcomm compatible diagnostic ({snap.identity.chipset_name})."
            steps.append(
                "Flash/FRP EDL requiert un programmeur firehose signé OEM (non livré ici)."
            )
        else:
            steps.append(
                "Pas d'EDL. Entrée typique : adb reboot edl, ou test point / Vol− selon modèle."
            )
            if snap.identity.chipset_family == ChipsetFamily.QUALCOMM:
                status = OpStatus.WARN
                msg = "Chipset Qualcomm identifié, EDL non connecté."
            else:
                status = OpStatus.SKIPPED
                msg = "Pas un appareil Qualcomm (ou non détecté)."

        steps.append("Procédure officielle : recovery / compte Google / SAV constructeur.")
        return OpResult(status, "qualcomm_diagnose", msg, RiskLevel.LOW, data=data, steps=steps)

    def actions(self):
        return [
            {"id": "qualcomm_diagnose", "label": "Diagnostic Qualcomm EDL", "risk": "low", "destructive": False},
        ]

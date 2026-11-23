#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plugin MediaTek : identification processeur + diagnostic communication (non destructif)."""

from __future__ import annotations

from core_types import ChipsetFamily, DeviceSnapshot, OpResult, OpStatus, RiskLevel, UsbMode
from plugin_system import Plugin


class MediatekPlugin(Plugin):
    id = "mediatek"
    name = "MediaTek"
    families = (ChipsetFamily.MEDIATEK,)
    description = "Identification SoC et présence Preloader/BROM USB — pas de flash intégré."

    def diagnose(self, snap: DeviceSnapshot) -> OpResult:
        steps = []
        data = {
            "chipset": snap.identity.chipset_name,
            "platform": snap.identity.platform,
            "hardware": snap.identity.hardware,
        }
        preloader = [e for e in snap.endpoints if e.mode == UsbMode.DOWNLOAD_MTK]
        if preloader:
            steps.append("Interface MediaTek Preloader/BROM détectée.")
            data["preloader"] = [e.label() for e in preloader]
            status = OpStatus.OK
            msg = f"Communication MTK possible — SoC : {snap.identity.chipset_name or 'MediaTek'}."
        else:
            steps.append(
                "Aucun Preloader USB. Pour y entrer : éteint → brancher USB (parfois Vol−), "
                "drivers VCOM MediaTek requis."
            )
            if snap.identity.chipset_family == ChipsetFamily.MEDIATEK:
                status = OpStatus.WARN
                msg = "Chipset MediaTek identifié, mais pas en mode download."
            else:
                status = OpStatus.SKIPPED
                msg = "Pas un appareil MediaTek (ou non détecté)."

        steps.append(
            "Les opérations flash/FRP MTK avancées nécessitent un plugin DA dédié "
            "(non inclus — sécurité / auth OEM)."
        )
        steps.append(
            "Procédure officielle : recovery fabricant → wipe, ou compte Google connu."
        )
        return OpResult(status, "mediatek_diagnose", msg, RiskLevel.LOW, data=data, steps=steps)

    def actions(self):
        return [
            {"id": "mediatek_diagnose", "label": "Diagnostic MediaTek", "risk": "low", "destructive": False},
        ]

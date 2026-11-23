#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Module FRP : état FRP + procédures de récupération autorisées
(recovery officielle, compte Google, Unisoc si propriétaire).
"""

from __future__ import annotations

from core_types import ChipsetFamily, DeviceSnapshot, OpResult, OpStatus, RiskLevel, UsbMode
from device_db import DeviceDatabase
from plugin_system import Plugin


class FrpPlugin(Plugin):
    id = "frp"
    name = "Module FRP"
    families = ()  # toutes familles
    description = "Diagnostic FRP et accompagnement procédures officielles / maintenance autorisée."

    def diagnose(self, snap: DeviceSnapshot) -> OpResult:
        db = DeviceDatabase()
        rec = db.get(snap.identity.db_id) if snap.identity.db_id else db.find(
            f"{snap.identity.model} {snap.identity.codename}"
        )
        steps: list[str] = [
            "⚠ Usage légal : appareil dont vous êtes propriétaire ou mandaté.",
        ]
        data = {
            "suspected": snap.frp.suspected,
            "user_setup_complete": snap.frp.user_setup_complete,
            "device_provisioned": snap.frp.device_provisioned,
            "mode": snap.primary_mode.value,
        }

        if snap.frp.notes:
            steps.extend(snap.frp.notes)

        if snap.primary_mode == UsbMode.NONE:
            steps.append("Aucun mode USB — impossible de diagnostiquer le FRP maintenant.")
            return OpResult(
                OpStatus.WARN,
                "frp_diagnose",
                "Pas d'appareil connecté pour le diagnostic FRP.",
                RiskLevel.LOW,
                data=data,
                steps=steps,
            )

        if snap.frp.suspected:
            msg = "Indices de verrouillage FRP / setup incomplet."
            status = OpStatus.WARN
        elif snap.primary_mode in (
            UsbMode.DOWNLOAD_UNISOC,
            UsbMode.DOWNLOAD_QUALCOMM,
            UsbMode.DOWNLOAD_MTK,
        ):
            msg = "Mode download : FRP non lisible via ADB — suivre procédure chipset + guide officiel."
            status = OpStatus.WARN
            steps.append("Le mode download ne permet pas de lire user_setup_complete.")
        elif snap.frp.user_setup_complete == "1" and snap.frp.device_provisioned == "1":
            msg = "Setup semble complété (FRP Google peut quand même exiger le compte d'origine)."
            status = OpStatus.OK
        else:
            msg = "État FRP indéterminé (permissions ADB limitées ou écran verrouillé)."
            status = OpStatus.WARN

        # Procédures officielles depuis DB
        if rec and rec.frp.get("official_recovery"):
            steps.append("--- Procédures de récupération recommandées ---")
            for line in rec.frp["official_recovery"]:
                steps.append(f"• {line}")
            data["adb_generic_ok"] = bool(rec.frp.get("adb_generic"))
            data["unisoc_erase_ok"] = bool(rec.frp.get("unisoc_erase"))
        else:
            steps.append("--- Procédures génériques ---")
            steps.append("• Recovery fabricant → wipe data / factory reset")
            steps.append("• Si compte Google connu : connexion après reset")
            steps.append("• Sinon : SAV / preuve d'achat constructeur")
            if snap.identity.chipset_family == ChipsetFamily.UNISOC:
                steps.append("• Maintenance Unisoc (PAC+FDL) si vous êtes autorisé")

        return OpResult(status, "frp_diagnose", msg, RiskLevel.LOW, data=data, steps=steps)

    def actions(self):
        return [
            {"id": "frp_diagnose", "label": "Diagnostic FRP", "risk": "low", "destructive": False},
            {"id": "adb_frp_generic", "label": "FRP ADB (si autorisé DB)", "risk": "medium", "destructive": True},
        ]

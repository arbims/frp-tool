#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plugin Unisoc / SPD : chipset, PAC, FDL, diagnostic download."""

from __future__ import annotations

from core_types import ChipsetFamily, DeviceSnapshot, OpResult, OpStatus, RiskLevel, UsbMode
from plugin_system import Plugin
from unisoc_backend import UnisocTool
from unisoc_profiles import get_profile, match_profile_by_model


class UnisocPlugin(Plugin):
    id = "unisoc"
    name = "Unisoc / Spreadtrum (SPD)"
    families = (ChipsetFamily.UNISOC,)
    description = "Détection SPRD, analyse PAC, vérification FDL, erase FRP contrôlé."

    def diagnose(self, snap: DeviceSnapshot) -> OpResult:
        steps = []
        data = {}
        tool = UnisocTool(log=self.log)
        tool.check_toolchain()

        dl = [e for e in snap.endpoints if e.mode == UsbMode.DOWNLOAD_UNISOC]
        if dl:
            steps.append(f"Mode download Unisoc détecté ({len(dl)} interface(s)).")
            data["download"] = [e.label() for e in dl]
        else:
            steps.append("Pas de SPRD download — éteint + Vol− + USB pour y entrer.")

        pid = snap.identity.unisoc_profile_id
        profile = get_profile(pid) if pid else match_profile_by_model(
            f"{snap.identity.model} {snap.identity.codename}"
        )
        if profile:
            data["profile"] = profile.id
            ready, msgs = profile.readiness()
            steps.extend(msgs)
            data["fdl_ready"] = ready
            status = OpStatus.OK if ready else OpStatus.WARN
            msg = f"Profil {profile.id} — FDL {'prêts' if ready else 'manquants (importer PAC)'}."
        else:
            status = OpStatus.WARN
            msg = "Aucun profil Unisoc lié — importez un PAC pour en créer un."
            steps.append("python frp_tool.py --cli fw import fichier.pac")

        return OpResult(status, "unisoc_diagnose", msg, RiskLevel.LOW, data=data, steps=steps)

    def actions(self):
        return [
            {"id": "unisoc_diagnose", "label": "Diagnostic Unisoc", "risk": "low", "destructive": False},
            {"id": "unisoc_erase_frp", "label": "Effacer FRP (Unisoc)", "risk": "high", "destructive": True},
        ]

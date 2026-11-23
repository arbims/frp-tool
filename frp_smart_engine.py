#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FRP Smart Engine — diagnostic intelligent (Phase 3 CDC).
Ne contourne aucune auth antivol. Verdicts explicites.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Optional

from core_types import ChipsetFamily, DeviceSnapshot, UsbMode
from device_db import DeviceDatabase, DeviceRecord
from unisoc_profiles import get_profile


class FrpVerdict(str, Enum):
    COMPATIBLE = "COMPATIBLE"
    INCOMPATIBLE = "INCOMPATIBLE"
    NOT_SUPPORTED = "NON PRISE EN CHARGE"
    AUTH_REQUIRED = "AUTORISATION REQUISE"
    NEEDS_CHECK = "VÉRIFICATION NÉCESSAIRE"


@dataclass
class FrpSmartReport:
    verdict: FrpVerdict
    brand: str = ""
    model: str = ""
    chipset: str = ""
    android: str = ""
    security_notes: list[str] = field(default_factory=list)
    official_procedures: list[str] = field(default_factory=list)
    maintenance_options: list[str] = field(default_factory=list)
    restrictions: list[str] = field(default_factory=list)
    owner_attestation_required: bool = True
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["verdict"] = self.verdict.value
        return d


class FrpSmartEngine:
    """Analyse l'état et les options — sans exécuter d'effacement."""

    SUPPORTED_BRANDS = ("realme", "zte")

    def __init__(self, db: Optional[DeviceDatabase] = None):
        self.db = db or DeviceDatabase()

    def analyze(self, snap: DeviceSnapshot, owner_attested: bool = False) -> FrpSmartReport:
        ident = snap.identity
        rec = self.db.get(ident.db_id) if ident.db_id else self.db.find(
            f"{ident.model} {ident.codename} {ident.brand}"
        )

        report = FrpSmartReport(
            verdict=FrpVerdict.NEEDS_CHECK,
            brand=ident.brand,
            model=ident.model or (rec.model if rec else ""),
            chipset=ident.chipset_name or (rec.chipset_name if rec else ident.chipset_family.value),
            android=ident.android,
            owner_attestation_required=True,
        )

        if ident.brand and ident.brand not in self.SUPPORTED_BRANDS:
            report.verdict = FrpVerdict.NOT_SUPPORTED
            report.restrictions.append(
                f"Marque '{ident.brand}' hors périmètre v1 (Realme & ZTE Blade uniquement)."
            )
            return report

        if not owner_attested:
            report.verdict = FrpVerdict.AUTH_REQUIRED
            report.restrictions.append(
                "Attestation propriétaire/mandaté non fournie — aucune intervention destructive."
            )
            report.maintenance_options.append("Cocher l'autorisation dans l'UI / Settings.")
            if rec and rec.frp.get("official_recovery"):
                report.official_procedures = list(rec.frp["official_recovery"])
            return report

        if snap.primary_mode == UsbMode.NONE:
            report.verdict = FrpVerdict.NEEDS_CHECK
            report.security_notes.append("Aucun appareil USB — branchez puis rescanner.")
            return report

        # Sécurité / FRP indices
        if snap.frp.suspected:
            report.security_notes.append("Setup incomplet détecté — FRP Google probable.")
        if snap.frp.user_setup_complete:
            report.security_notes.append(f"user_setup_complete={snap.frp.user_setup_complete}")
        if snap.frp.device_provisioned:
            report.security_notes.append(f"device_provisioned={snap.frp.device_provisioned}")
        report.security_notes.append(f"Mode USB: {snap.primary_mode.value}")
        if ident.build:
            report.security_notes.append(f"Build: {ident.build}")

        if rec and rec.frp.get("official_recovery"):
            report.official_procedures = list(rec.frp["official_recovery"])
        else:
            report.official_procedures = [
                "Recovery fabricant → wipe data / factory reset",
                "Si compte Google connu → reconnexion après reset",
                "Sinon SAV constructeur avec preuve d'achat",
            ]

        fam = ident.chipset_family
        if rec:
            report.data["device_id"] = rec.id
            if rec.frp.get("unisoc_erase") and fam in (ChipsetFamily.UNISOC, ChipsetFamily.UNKNOWN):
                pid = rec.unisoc_profile_id
                prof = get_profile(pid) if pid else None
                ready = bool(prof and prof.readiness()[0])
                if ready and snap.primary_mode in (UsbMode.DOWNLOAD_UNISOC, UsbMode.ADB, UsbMode.NONE):
                    report.maintenance_options.append(
                        "Maintenance Unisoc autorisée : PAC/FDL prêts — mode download + erase frp/persist"
                    )
                    report.verdict = FrpVerdict.COMPATIBLE
                elif not ready:
                    report.maintenance_options.append("Importer firmware PAC officiel compatible avant Unisoc FRP")
                    report.verdict = FrpVerdict.NEEDS_CHECK
                    report.restrictions.append("FDL non vérifiés / absents")
                else:
                    report.verdict = FrpVerdict.NEEDS_CHECK
            if rec.frp.get("adb_generic"):
                report.maintenance_options.append("FRP ADB générique (souvent inefficace Android récent)")
            else:
                report.restrictions.append("ADB générique marqué inefficace pour ce modèle en DB")

            if fam == ChipsetFamily.MEDIATEK:
                report.verdict = FrpVerdict.NOT_SUPPORTED
                report.restrictions.append("Module MTK : diagnostic seul en v1 — pas d'intervention FRP flash.")
            if fam == ChipsetFamily.QUALCOMM:
                report.verdict = FrpVerdict.NOT_SUPPORTED
                report.restrictions.append("Module Qualcomm : diagnostic EDL seul en v1.")
        else:
            report.verdict = FrpVerdict.NEEDS_CHECK
            report.restrictions.append("Modèle absent de data/devices.json — ajouter avant intervention.")
            report.maintenance_options.append("Procédures officielles génériques uniquement")

        # Incompatibilité firmware soft
        if rec and ident.android and rec.android_versions and ident.android not in rec.android_versions:
            report.restrictions.append(
                f"Android {ident.android} hors versions DB {rec.android_versions}"
            )
            if report.verdict == FrpVerdict.COMPATIBLE:
                report.verdict = FrpVerdict.NEEDS_CHECK

        report.data["frp_state"] = {
            "suspected": snap.frp.suspected,
            "user_setup_complete": snap.frp.user_setup_complete,
            "device_provisioned": snap.frp.device_provisioned,
        }
        return report

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Profils Unisoc / Spreadtrum connus.

Les adresses FDL pour la famille ums9230 (T606 / T612 / T616) sont documentées
publiquement (ex. ums9230_1h10.xml / outils open-source spd_dump).

Les binaires FDL eux-mêmes ne sont PAS fournis : placez ceux extraits de
VOTRE firmware stock (.pac) dans loaders/<id>/ — voir loaders/README.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
LOADERS_DIR = TOOL_DIR / "loaders"

# VID/PID couramment vus en mode download Unisoc
SPRD_USB_IDS = (
    (0x1782, 0x4D00),  # BootROM / SPRD U2S Diag (le plus fréquent)
    (0x1782, 0x4D03),
    (0x1782, 0x4D04),
    (0x0525, 0xA4A7),  # soft-download CDC (certains modules)
)


@dataclass(frozen=True)
class UnisocProfile:
    id: str
    brand: str
    model: str
    codenames: tuple[str, ...]
    chipset: str
    platform: str
    fdl1_addr: int
    fdl2_addr: int
    fdl1_names: tuple[str, ...] = ("fdl1-sign.bin", "fdl1.bin", "FDL1.bin")
    fdl2_names: tuple[str, ...] = ("fdl2-sign.bin", "lk-fdl2-sign.bin", "fdl2.bin", "FDL2.bin")
    # Partitions FRP typiques — on essaie dans l'ordre
    frp_partitions: tuple[str, ...] = ("frp", "persist", "persist_1")
    boot_hint: str = "Éteint → maintenir Vol− → brancher USB (parfois Vol− + Vol+)."
    notes: str = ""

    def loader_dir(self) -> Path:
        return LOADERS_DIR / self.id

    def resolve_fdl(self, stage: int) -> Path | None:
        names = self.fdl1_names if stage == 1 else self.fdl2_names
        d = self.loader_dir()
        for name in names:
            p = d / name
            if p.is_file() and p.stat().st_size > 0:
                return p
        return None

    def manifest_path(self) -> Path:
        return self.loader_dir() / "manifest.json"

    def load_manifest(self) -> dict | None:
        import json

        p = self.manifest_path()
        if not p.is_file():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None

    def effective_addrs(self) -> tuple[int, int]:
        """Adresses FDL : manifest PAC prioritaire, sinon profil."""
        man = self.load_manifest()
        a1, a2 = self.fdl1_addr, self.fdl2_addr
        if man:
            try:
                if man.get("fdl1", {}).get("addr"):
                    a1 = int(man["fdl1"]["addr"])
                if man.get("fdl2", {}).get("addr"):
                    a2 = int(man["fdl2"]["addr"])
            except (TypeError, ValueError):
                pass
        return a1, a2

    def readiness(self) -> tuple[bool, list[str]]:
        """Retourne (ok, messages)."""
        msgs: list[str] = []
        d = self.loader_dir()
        if not d.is_dir():
            msgs.append(f"Dossier loaders manquant : {d}")
            msgs.append("Importez un .pac (GUI) ou : python frp_tool.py --cli pac extract fichier.pac")
            return False, msgs
        f1 = self.resolve_fdl(1)
        f2 = self.resolve_fdl(2)
        if not f1:
            msgs.append(f"FDL1 introuvable dans {d} (attendu : {', '.join(self.fdl1_names)})")
        else:
            msgs.append(f"FDL1 OK : {f1.name}")
        if not f2:
            msgs.append(f"FDL2 introuvable dans {d} (attendu : {', '.join(self.fdl2_names)})")
        else:
            msgs.append(f"FDL2 OK : {f2.name}")
        man = self.load_manifest()
        if man:
            msgs.append(f"Manifest PAC : {man.get('product_name')} / {man.get('firmware_name')}")
            msgs.append(f"Chipset (PAC) : {man.get('chipset')} ({man.get('platform')})")
        a1, a2 = self.effective_addrs()
        msgs.append(f"Adresses effectives : FDL1=0x{a1:X}  FDL2=0x{a2:X}")
        return bool(f1 and f2), msgs


# ---------------------------------------------------------------------------
# Catalogue — commencer par le téléphone de test Realme C30
# ---------------------------------------------------------------------------

PROFILES: dict[str, UnisocProfile] = {
    "realme_c30": UnisocProfile(
        id="realme_c30",
        brand="realme",
        model="C30",
        codenames=("RMX3581", "RMX3623", "RE5887"),
        chipset="Unisoc Tiger T612",
        platform="ums9230 / T612_64",
        fdl1_addr=0x65000800,
        fdl2_addr=0x9EFFFE00,
        notes=(
            "Android 11 typique. La méthode ADB générique échoue souvent. "
            "FRP via mode Spreadtrum (SPRD3) + erase partition frp/persist. "
            "Certains firmwares Realme exigent des FDL signés du même modèle."
        ),
    ),
    "zte_blade_8045": UnisocProfile(
        id="zte_blade_8045",
        brand="zte",
        model="Blade V40 Vita",
        codenames=("8045", "ZTE 8045", "Blade V40 Vita", "V40 Vita"),
        chipset="Unisoc Tiger T606",
        platform="ums9230 / T606_64",
        fdl1_addr=0x65000800,
        fdl2_addr=0x9EFFFE00,
        notes=(
            "Téléphone de test ZTE. Même famille ums9230 que le C30 (T612). "
            "FRP via mode Spreadtrum : importer le .PAC 8045 → FDL, puis "
            "éteint + Vol− + USB. ADB générique peu fiable."
        ),
    ),
}


def list_profiles() -> list[UnisocProfile]:
    return list(PROFILES.values())


def get_profile(profile_id: str) -> UnisocProfile | None:
    return PROFILES.get(profile_id)


def match_profile_by_model(text: str) -> UnisocProfile | None:
    low = (text or "").lower()
    for p in PROFILES.values():
        if p.model.lower() in low:
            return p
        for c in p.codenames:
            if c.lower() in low:
                return p
        if p.id.replace("_", " ") in low or p.id in low:
            return p
    return None

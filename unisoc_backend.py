#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Backend Unisoc / Spreadtrum — détection USB + pilotage de spd_dump.

S'appuie sur l'outil open-source spd_dump (ilyakurdyukov/spreadtrum_flash
ou forks compatibles). Aucun loader propriétaire n'est embarqué.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from unisoc_profiles import (
    LOADERS_DIR,
    SPRD_USB_IDS,
    UnisocProfile,
    get_profile,
    list_profiles,
)

LogFn = Callable[[str], None]
TOOL_DIR = Path(__file__).resolve().parent
BIN_DIR = TOOL_DIR / "bin"

# Partitions crypto / TEE : refusées dans un plan de flash firmware.
# Les partitions FRP (frp / persist / …) restent gérées par erase_frp().
SECURITY_PARTITIONS = {
    "keystore", "tee", "tz", "trustos", "secvm", "dsp_sec",
}


@dataclass
class SprdDevice:
    bus: int
    address: int
    vid: int
    pid: int
    product: str = ""

    def label(self) -> str:
        name = self.product or "SPRD download"
        return f"{name}  USB {self.vid:04X}:{self.pid:04X}  bus={self.bus} addr={self.address}"


class UnisocTool:
    def __init__(self, log: LogFn):
        self.log = log
        self._spd_dump: str | None = None

    # ---------------------------------------------------------------- USB
    def scan_usb(self) -> list[SprdDevice]:
        """Liste les appareils Unisoc en mode download (libusb / pyusb)."""
        try:
            import usb.core  # type: ignore
            import usb.util  # type: ignore
        except ImportError:
            self.log("pyusb non installé — `pip install pyusb`")
            self.log("Sur Linux : sudo apt install libusb-1.0-0")
            return []

        found: list[SprdDevice] = []
        for vid, pid in SPRD_USB_IDS:
            try:
                devices = list(usb.core.find(find_all=True, idVendor=vid, idProduct=pid) or [])
            except Exception as e:  # noqa: BLE001
                self.log(f"Erreur scan USB {vid:04X}:{pid:04X} : {e}")
                continue
            for dev in devices:
                product = ""
                try:
                    product = usb.util.get_string(dev, dev.iProduct) or ""
                except Exception:  # noqa: BLE001
                    product = ""
                found.append(
                    SprdDevice(
                        bus=int(getattr(dev, "bus", 0) or 0),
                        address=int(getattr(dev, "address", 0) or 0),
                        vid=vid,
                        pid=pid,
                        product=product,
                    )
                )
        return found

    def wait_and_scan(self) -> list[SprdDevice]:
        self.log("Recherche d'un appareil Unisoc en mode download ...")
        self.log("  Attendu : VID 1782:4D00 (SPRD U2S Diag / BootROM)")
        devices = self.scan_usb()
        if not devices:
            self.log("Aucun appareil SPRD détecté.")
            self.log("Procédure : téléphone ÉTEINT → maintenir Vol− → brancher USB.")
            self.log("Linux : règles udev dans udev/99-unisoc-spd.rules (+ replug).")
        else:
            for d in devices:
                self.log(f"  Trouvé : {d.label()}")
        return devices

    # ---------------------------------------------------------------- spd_dump
    def find_spd_dump(self) -> str | None:
        if self._spd_dump and Path(self._spd_dump).exists():
            return self._spd_dump
        candidates = [
            BIN_DIR / "spd_dump",
            BIN_DIR / "spd_dump.exe",
            TOOL_DIR / "spd_dump",
        ]
        for c in candidates:
            if c.is_file():
                self._spd_dump = str(c)
                return self._spd_dump
        which = shutil.which("spd_dump")
        if which:
            self._spd_dump = which
            return which
        return None

    def check_toolchain(self) -> bool:
        ok = True
        spd = self.find_spd_dump()
        if spd:
            self.log(f"spd_dump : {spd}")
        else:
            ok = False
            self.log("spd_dump introuvable.")
            self.log("  Placez le binaire dans ./bin/spd_dump")
            self.log("  Sources : https://github.com/ilyakurdyukov/spreadtrum_flash")
            self.log("  ou fork TomKing062 (compatibles erase_part).")
        try:
            import usb.core  # noqa: F401
            self.log("pyusb : OK")
        except ImportError:
            ok = False
            self.log("pyusb : manquant (`pip install pyusb`)")
        return ok

    def _run_spd(self, args: list[str], timeout: int = 300) -> int:
        spd = self.find_spd_dump()
        if not spd:
            self.log("Impossible d'exécuter : spd_dump absent.")
            return -1
        cmd = [spd, *args]
        self.log("Commande : " + " ".join(cmd))
        p = None
        try:
            p = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                cwd=str(TOOL_DIR),
            )
            assert p.stdout is not None
            try:
                out, _ = p.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill()
                try:
                    out, _ = p.communicate(timeout=5)
                except Exception:  # noqa: BLE001
                    out = ""
                self.log("Timeout spd_dump.")
                return -2
            for line in (out or "").splitlines():
                line = line.rstrip()
                if line:
                    self.log("  " + line)
            return p.returncode if p.returncode is not None else -3
        except Exception as e:  # noqa: BLE001
            if p is not None and p.poll() is None:
                p.kill()
            self.log(f"Échec spd_dump : {e}")
            return -3

    # ---------------------------------------------------------------- actions
    def show_profile(self, profile: UnisocProfile) -> None:
        self.log(f"--- Profil {profile.brand} {profile.model} ---")
        self.log(f"  ID        : {profile.id}")
        self.log(f"  Codes     : {', '.join(profile.codenames)}")
        self.log(f"  Chipset   : {profile.chipset} ({profile.platform})")
        self.log(f"  FDL1 addr : 0x{profile.fdl1_addr:X}")
        self.log(f"  FDL2 addr : 0x{profile.fdl2_addr:X}")
        self.log(f"  Boot      : {profile.boot_hint}")
        if profile.notes:
            self.log(f"  Notes     : {profile.notes}")
        ready, msgs = profile.readiness()
        for m in msgs:
            self.log("  " + m)
        self.log("  État loaders : " + ("PRÊT" if ready else "INCOMPLET"))

    def _fdl_args(self, profile: UnisocProfile) -> list[str] | None:
        """Retourne les args `fdl <f1> <a1> fdl <f2> <a2>` ou None si loaders absents."""
        ready, msgs = profile.readiness()
        for m in msgs:
            self.log("  " + m)
        if not ready:
            self.log("Placez les FDL avant de continuer (voir loaders/README.md).")
            return None
        fdl1 = profile.resolve_fdl(1)
        fdl2 = profile.resolve_fdl(2)
        assert fdl1 and fdl2
        addr1, addr2 = profile.effective_addrs()
        self.log(f"  Utilisation FDL1@0x{addr1:X}  FDL2@0x{addr2:X}")
        return ["fdl", str(fdl1), f"0x{addr1:X}", "fdl", str(fdl2), f"0x{addr2:X}"]

    def install_pac(
        self,
        profile: UnisocProfile,
        flash_plan: list[dict],
        wait_sec: int = 120,
    ) -> bool:
        """
        Réinstallation firmware via spd_dump à partir d'un plan PAC
        (`--cli pac plan firmware/xx/xxx.pac`).

        flash_plan = [{"partition": "bootloader", "file": "/abs/bootloader.bin"}, ...]

        Refuse les partitions crypto/TEE ; l'effacement FRP passe par erase_frp().
        """
        self.log(f"[{profile.model}] Réinstallation firmware Unisoc ({len(flash_plan)} partitions) ...")
        if not flash_plan:
            self.log("Plan de flash vide — rien à faire.")
            return False
        for item in flash_plan:
            part = str(item.get("partition", "")).lower()
            if part in SECURITY_PARTITIONS:
                self.log(f"REFUSÉ : partition crypto/TEE '{part}' dans le plan de flash.")
                return False
            if not Path(item.get("file", "")).is_file():
                self.log(f"Image manquante : {item}")
                return False
        if not self.check_toolchain():
            return False

        fdl_args = self._fdl_args(profile)
        if not fdl_args:
            return False

        devices = self.wait_and_scan()
        if not devices:
            self.log("Branchez le téléphone maintenant, puis relancez —")
            self.log(f"ou laissez spd_dump attendre jusqu'à {wait_sec}s (--wait).")

        exec_args: list[str] = []
        for item in flash_plan:
            exec_args.extend(["w", str(item["partition"]), str(item["file"])])

        args = [
            "--wait",
            str(wait_sec),
            *fdl_args,
            "exec",
            *exec_args,
            "reset",
        ]
        code = self._run_spd(args, timeout=wait_sec + 600)
        if code == 0:
            self.log("Réinstallation terminée (code 0).")
            return True

        self.log("Échec. Causes fréquentes :")
        self.log("  - FDL non signés / mauvais firmware (prendre le .pac du même build)")
        self.log("  - droits USB (udev / sudo)")
        self.log("  - téléphone pas en BootROM (repasser Vol− + USB)")
        self.log("  - auth constructeur supplémentaire (voir docs/B2B_PROGRAMS.md)")
        return False

    def backup_partition(self, profile: UnisocProfile, partition: str, dest: Path, wait_sec: int = 120) -> bool:
        """Sauvegarde (`r <part> <file>`) d'une partition — lecture seule, pratique atelier."""
        if not self.check_toolchain():
            return False
        fdl_args = self._fdl_args(profile)
        if not fdl_args:
            return False
        partition = str(partition).lower()
        dest = Path(dest).expanduser()
        dest.parent.mkdir(parents=True, exist_ok=True)
        args = ["--wait", str(wait_sec), *fdl_args, "exec", "r", partition, str(dest), "reset"]
        code = self._run_spd(args, timeout=wait_sec + 300)
        ok = code == 0 and dest.is_file() and dest.stat().st_size > 0
        self.log("Sauvegarde OK." if ok else f"Échec sauvegarde (code {code}).")
        return ok

    def erase_frp(self, profile: UnisocProfile, wait_sec: int = 120) -> bool:
        """
        Charge FDL1/FDL2 puis efface les partitions FRP typiques via spd_dump.

        Prérequis :
          - téléphone en mode download (SPRD)
          - FDL du modèle dans loaders/<id>/
          - spd_dump dans PATH ou ./bin/

        Branché depuis : GUI (« Effacer FRP Unisoc »), diagnose_service,
        force_frp_engine (FORCE RECOVERY) et CLI `--cli unisoc frp`.
        """
        self.log(f"[{profile.model}] Effacement FRP Unisoc ...")
        if not self.check_toolchain():
            return False

        fdl_args = self._fdl_args(profile)
        if not fdl_args:
            return False

        devices = self.wait_and_scan()
        if not devices:
            self.log("Branchez le téléphone maintenant, puis relancez —")
            self.log(f"ou laissez spd_dump attendre jusqu'à {wait_sec}s (--wait).")

        # Syntaxe compatible ilyakurdyukov / TomKing forks :
        #   spd_dump --wait N fdl <f1> <addr> fdl <f2> <addr> exec erase_part frp ...
        # Certaines builds utilisent le raccourci `e frp`.
        parts = list(profile.frp_partitions)
        erase_args: list[str] = []
        for part in parts:
            erase_args.extend(["erase_part", part])

        args = ["--wait", str(wait_sec), *fdl_args, "exec", *erase_args, "reset"]
        code = self._run_spd(args, timeout=wait_sec + 180)
        if code == 0:
            self.log("Terminé (code 0). Vérifiez le démarrage sans écran Google FRP.")
            return True

        # Repli : syntaxe courte `e <part>` (forks TomKing)
        self.log(f"spd_dump a renvoyé {code} — tentative syntaxe courte `e` ...")
        short: list[str] = []
        for part in parts:
            short.extend(["e", part])
        args2 = ["--wait", str(wait_sec), *fdl_args, "exec", *short, "reset"]
        code2 = self._run_spd(args2, timeout=wait_sec + 180)
        if code2 == 0:
            self.log("Terminé (syntaxe courte). Vérifiez le démarrage.")
            return True

        self.log("Échec. Causes fréquentes sur Realme C30 :")
        self.log("  - FDL non signés / mauvais firmware (prendre le .pac du même build)")
        self.log("  - droits USB (udev / sudo)")
        self.log("  - téléphone pas en BootROM (repasser Vol− + USB)")
        self.log("  - auth Realme supplémentaire (outil commercial avec loader auth)")
        return False


def run_unisoc_cli(argv: list[str]) -> int:
    """
    CLI :
      --cli unisoc list
      --cli unisoc scan
      --cli unisoc check [profile]
      --cli unisoc frp realme_c30
    """
    tool = UnisocTool(log=print)
    if not argv:
        print("Usage : unisoc list|scan|check|frp [profile_id]")
        return 1

    cmd = argv[0]
    if cmd == "list":
        for p in list_profiles():
            print(f"{p.id:16}  {p.brand} {p.model}  ({p.chipset})  codes={','.join(p.codenames)}")
        return 0

    if cmd == "scan":
        tool.check_toolchain()
        tool.wait_and_scan()
        return 0

    if cmd == "check":
        pid = argv[1] if len(argv) > 1 else "realme_c30"
        profile = get_profile(pid)
        if not profile:
            print(f"Profil inconnu : {pid}")
            return 1
        tool.check_toolchain()
        tool.show_profile(profile)
        return 0 if profile.readiness()[0] and tool.find_spd_dump() else 1

    if cmd == "frp":
        pid = argv[1] if len(argv) > 1 else "realme_c30"
        profile = get_profile(pid)
        if not profile:
            print(f"Profil inconnu : {argv[1] if len(argv) > 1 else 'realme_c30'}")
            return 1
        ok = tool.erase_frp(profile)
        return 0 if ok else 1

    if cmd == "flash":
        import json

        if len(argv) < 3:
            print("Usage : unisoc flash <profile> <flash_plan.json>")
            print("Plan généré par : frp_tool.py --cli pac plan <firmware.pac>")
            return 1
        profile = get_profile(argv[1])
        if not profile:
            print(f"Profil inconnu : {argv[1]}")
            return 1
        try:
            plan = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"Plan illisible : {e}")
            return 1
        ok = tool.install_pac(profile, plan.get("flash_plan", []))
        return 0 if ok else 1

    if cmd == "backup":
        if len(argv) < 4:
            print("Usage : unisoc backup <profile> <partition> <dest.bin>")
            return 1
        profile = get_profile(argv[1])
        if not profile:
            print(f"Profil inconnu : {argv[1]}")
            return 1
        ok = tool.backup_partition(profile, argv[2], Path(argv[3]))
        return 0 if ok else 1

    print(f"Sous-commande inconnue : {cmd}")
    return 1


if __name__ == "__main__":
    sys.exit(run_unisoc_cli(sys.argv[1:]))

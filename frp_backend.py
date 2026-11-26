#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Backend FRP-Tool — AdbManager + FrpTool (sans GUI).
Testable en CLI et réutilisable par l'interface Qt.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

IS_WINDOWS = platform.system() == "Windows"

TOOL_DIR = Path(__file__).resolve().parent
BIN_DIR = TOOL_DIR / "bin"

BRANDS = {
    "realme": ["realme", "rmx"],
    "xiaomi": ["xiaomi", "redmi", "poco", "mi"],
    "zte": ["zte", "blade", "nubia"],
    "samsung": ["samsung"],
    "huawei": ["huawei", "honor"],
    "oppo": ["oppo", "oneplus"],
}


def run(cmd, timeout=120):
    """Exécute une commande, retourne (code, stdout, stderr)."""
    try:
        kwargs = {
            "capture_output": True,
            "text": True,
            "timeout": timeout,
        }
        if IS_WINDOWS:
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        p = subprocess.run(cmd, **kwargs)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except FileNotFoundError:
        return -1, "", f"Commande introuvable : {cmd[0]}"
    except subprocess.TimeoutExpired:
        return -2, "", "Timeout"
    except Exception as e:  # noqa: BLE001
        return -3, "", str(e)


def detect_brand(props_output: str) -> str:
    low = (props_output or "").lower()
    for brand, keys in BRANDS.items():
        for k in keys:
            if k in low:
                return brand
    return "inconnue"


class Device:
    def __init__(self, serial, model="", brand="", android=""):
        self.serial = serial
        self.model = model
        self.brand = brand
        self.android = android

    def label(self) -> str:
        parts = [self.serial]
        if self.brand:
            parts.append(self.brand.upper())
        if self.model:
            parts.append(self.model)
        if self.android:
            parts.append("Android " + self.android)
        return " | ".join(parts)


class AdbManager:
    """Localise ou télécharge le binaire adb."""

    def __init__(self, log):
        self.log = log
        self._path = None

    def _adb_name(self) -> str:
        return "adb.exe" if IS_WINDOWS else "adb"

    def _candidates(self):
        name = self._adb_name()
        yield BIN_DIR / name
        yield BIN_DIR / "platform-tools" / name
        for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
            root = os.environ.get(var)
            if root:
                yield Path(root) / "platform-tools" / name
        which = shutil.which("adb")
        if which:
            yield Path(which)

    def find(self, auto_download=True):
        """Retourne le chemin d'adb, ou None."""
        if self._path and Path(self._path).exists():
            return self._path

        for cand in self._candidates():
            if cand and cand.exists():
                self._path = str(cand)
                return self._path

        if auto_download:
            return self.download()
        return None

    def download(self):
        plat = "windows" if IS_WINDOWS else "linux"
        url = f"https://dl.google.com/android/repository/platform-tools-latest-{plat}.zip"
        zip_path = BIN_DIR / "platform-tools.zip"
        BIN_DIR.mkdir(parents=True, exist_ok=True)
        self.log(f"Téléchargement d'adb depuis {url} ...")
        try:
            urllib.request.urlretrieve(url, zip_path)
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(BIN_DIR)
            zip_path.unlink(missing_ok=True)
            adb = BIN_DIR / "platform-tools" / self._adb_name()
            if adb.exists():
                if not IS_WINDOWS:
                    adb.chmod(0o755)
                self._path = str(adb)
                self.log("adb installé avec succès.")
                return self._path
            self.log("Archive téléchargée mais adb introuvable dedans.")
        except Exception as e:  # noqa: BLE001
            self.log(f"Échec du téléchargement : {e}")
        return None

    def cmd(self, *args):
        """Construit la liste argv pour adb, ou None si adb absent."""
        adb = self.find()
        if not adb:
            return None
        return [adb, *args]

    def _first_serial(self) -> str:
        """Premier appareil ADB prêt (state=device)."""
        args = self.cmd("devices")
        if not args:
            return ""
        code, out, _ = run(args, timeout=15)
        if code != 0 or not out:
            return ""
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                return parts[0]
        return ""

    def shell(self, command: str, serial: str | None = None, timeout: int = 30) -> str:
        """
        Exécute `adb shell <command>` et retourne stdout (chaîne).
        Si serial est omis, prend le premier appareil prêt.
        """
        serial = serial or self._first_serial()
        if not serial:
            return ""
        # command peut être "settings get global device_provisioned"
        parts = command.split() if isinstance(command, str) else list(command)
        args = self.cmd("-s", serial, "shell", *parts)
        if not args:
            return ""
        _code, out, _err = run(args, timeout=timeout)
        return (out or "").strip()


class FrpTool:
    """Actions FRP / maintenance — indépendantes de la GUI."""

    def __init__(self, log):
        self.log = log
        self.adb = AdbManager(log)
        self.devices: list[Device] = []

    def _run(self, args, timeout=120):
        if not args:
            self.log("ERREUR : adb indisponible.")
            return -1, ""
        code, out, err = run(args, timeout)
        if err:
            for line in err.splitlines():
                if line.strip():
                    self.log("  " + line)
        return code, out

    def _shell(self, serial, *shell_cmd, timeout=120):
        args = self.adb.cmd("-s", serial, "shell", *shell_cmd)
        return self._run(args, timeout=timeout)

    def start_server(self) -> bool:
        args = self.adb.cmd("start-server")
        if args is None:
            self.log("ERREUR : adb indisponible. Vérifiez la connexion Internet")
            self.log("        pour le téléchargement automatique, ou installez adb.")
            return False
        code, _ = self._run(args)
        return code == 0

    def refresh_devices(self) -> list[Device]:
        args = self.adb.cmd("devices", "-l")
        if args is None:
            return []
        code, out = self._run(args)
        self.devices = []
        if code != 0 or not out:
            return []

        for line in out.splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            if "offline" in line or "unauthorized" in line:
                self.log(f"Périphérique non prêt : {line}")
                continue
            parts = line.split()
            if len(parts) < 2 or parts[1] != "device":
                continue

            serial = parts[0]
            _, model = self._shell(serial, "getprop", "ro.product.model")
            _, brandprop = self._shell(serial, "getprop", "ro.product.brand")
            _, release = self._shell(serial, "getprop", "ro.build.version.release")
            brand = detect_brand(brandprop or model)
            self.devices.append(Device(serial, model, brand, release))
        return self.devices

    def info(self, serial: str) -> None:
        self.log(f"--- Informations {serial} ---")
        props = [
            ("Marque", "ro.product.brand"),
            ("Modèle", "ro.product.model"),
            ("Fabricant", "ro.product.manufacturer"),
            ("Android", "ro.build.version.release"),
            ("SDK", "ro.build.version.sdk"),
            ("Build", "ro.build.display.id"),
            ("Puce", "ro.hardware"),
            ("Opérateur", "ro.carrier"),
            ("Bootloader", "ro.boot.verifiedbootstate"),
        ]
        for name, prop in props:
            _, val = self._shell(serial, "getprop", prop)
            self.log(f"  {name:<12}: {val or 'n/a'}")

    def frp_remove_generic(self, serial: str) -> bool:
        """
        Nettoyage ADB post-reset (écran de configuration initiale + débogage USB).
        Sur Android récent non-root, certaines étapes peuvent échouer → recovery.
        """
        self.log(f"[{serial}] Suppression FRP générique ...")
        steps = [
            ("user_setup_complete → 0", ["settings", "put", "secure", "user_setup_complete", "0"]),
            ("device_provisioned → 0", ["settings", "put", "global", "device_provisioned", "0"]),
            ("Reset SetupWizard", ["pm", "clear", "com.google.android.setupwizard"]),
            ("Reset Google Play Services", ["pm", "clear", "com.google.android.gms"]),
            ("Reset Google Account Manager", ["pm", "clear", "com.google.android.gsf"]),
            ("Clear WebView", ["pm", "clear", "com.android.webview"]),
        ]
        ok = True
        for label, cmd in steps:
            self.log("  -> " + label)
            code, _ = self._shell(serial, *cmd)
            if code != 0:
                ok = False
        if ok:
            self.log("Opérations terminées. Redémarrez l'appareil.")
        else:
            self.log("Certaines opérations ont échoué : la méthode Recovery est requise.")
        return ok

    def reboot_bootloader(self, serial: str) -> None:
        code, _ = self._run(self.adb.cmd("-s", serial, "reboot", "bootloader"))
        if code == 0:
            self.log(f"[{serial}] Redémarrage en mode bootloader/download ...")
        else:
            self.log(f"[{serial}] Échec du redémarrage bootloader.")

    # Alias conservé pour compatibilité
    def reboot_download(self, serial: str) -> None:
        self.reboot_bootloader(serial)

    def reboot_recovery(self, serial: str) -> None:
        self.log("Envoi de la commande de redémarrage recovery ...")
        code, _ = self._run(self.adb.cmd("-s", serial, "reboot", "recovery"))
        if code != 0:
            self.log(f"[{serial}] Échec du redémarrage recovery.")

    # Alias conservé
    def sideload_recovery(self, serial: str) -> None:
        self.reboot_recovery(serial)


def run_cli(argv: list[str]) -> int:
    """Mode CLI : detect | info | frp | bootloader | recovery."""
    tool = FrpTool(log=print)
    if not tool.start_server():
        return 1
    devs = tool.refresh_devices()
    if not devs:
        print("Aucun appareil prêt (débogage USB activé ?)")
        return 1
    for i, d in enumerate(devs):
        print(f"[{i}] {d.label()}")

    action = argv[0] if argv else "detect"
    if action == "detect":
        return 0

    dev = devs[0]
    if action == "info":
        tool.info(dev.serial)
    elif action == "frp":
        tool.frp_remove_generic(dev.serial)
    elif action == "bootloader":
        tool.reboot_bootloader(dev.serial)
    elif action == "recovery":
        tool.reboot_recovery(dev.serial)
    else:
        print(f"Action inconnue : {action}")
        print("Actions : detect | info | frp | bootloader | recovery")
        return 1
    return 0

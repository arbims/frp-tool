#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vérification des pilotes / outils host (Phase 1 CDC)."""

from __future__ import annotations

import platform
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from frp_backend import BIN_DIR, IS_WINDOWS, AdbManager, run

LogFn = Callable[[str], None]


@dataclass
class DriverItem:
    name: str
    ok: bool
    detail: str
    required: bool = True


class DriversCheck:
    def __init__(self, log: Optional[LogFn] = None):
        self.log = log or print

    def run(self) -> list[DriverItem]:
        items: list[DriverItem] = []
        adb = AdbManager(self.log)
        path = adb.find(auto_download=False)
        if not path:
            path = adb.find(auto_download=True)
        if path:
            code, out, err = run([path, "version"], timeout=15)
            ver = (out or err or "").splitlines()[0] if (out or err) else ""
            items.append(DriverItem("ADB", True, f"{path} — {ver}"))
        else:
            items.append(DriverItem("ADB", False, "Introuvable (bin/platform-tools ou PATH)"))

        fb_name = "fastboot.exe" if IS_WINDOWS else "fastboot"
        fb = BIN_DIR / "platform-tools" / fb_name
        fb_path = str(fb) if fb.exists() else shutil.which("fastboot")
        if fb_path:
            items.append(DriverItem("Fastboot", True, fb_path))
        else:
            items.append(DriverItem("Fastboot", False, "Introuvable — fourni avec platform-tools"))

        spd = BIN_DIR / ("spd_dump.exe" if IS_WINDOWS else "spd_dump")
        if spd.exists() or shutil.which("spd_dump"):
            items.append(DriverItem("spd_dump (Unisoc)", True, str(spd if spd.exists() else shutil.which("spd_dump"))))
        else:
            items.append(
                DriverItem(
                    "spd_dump (Unisoc)",
                    False,
                    "Optionnel Phase 2 — placer dans ./bin/spd_dump",
                    required=False,
                )
            )

        try:
            import usb.core  # noqa: F401

            items.append(DriverItem("pyusb / libusb", True, "Module Python OK"))
        except ImportError:
            items.append(DriverItem("pyusb / libusb", False, "pip install pyusb (+ libusb système)"))

        udev = Path("/etc/udev/rules.d/99-unisoc-spd.rules")
        if not IS_WINDOWS:
            if udev.exists():
                items.append(DriverItem("udev Unisoc", True, str(udev), required=False))
            else:
                items.append(
                    DriverItem(
                        "udev Unisoc",
                        False,
                        "sudo cp udev/99-unisoc-spd.rules /etc/udev/rules.d/",
                        required=False,
                    )
                )
        else:
            items.append(
                DriverItem(
                    "WinUSB / Zadig (SPRD)",
                    False,
                    "Sous Windows : lier 1782:4D00 à WinUSB via Zadig si libusb requis",
                    required=False,
                )
            )

        items.append(
            DriverItem(
                "OS",
                True,
                f"{platform.system()} {platform.release()} ({platform.machine()})",
                required=False,
            )
        )

        for it in items:
            mark = "OK" if it.ok else "MANQUANT"
            self.log(f"[{mark}] {it.name}: {it.detail}")
        return items

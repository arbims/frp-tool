#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Détection automatique Realme / ZTE Blade :
modèle, chipset, modes USB (ADB, Fastboot, Recovery, Download).
"""

from __future__ import annotations

import re
import shutil
from typing import Callable, Optional

from core_types import (
    ChipsetFamily,
    DeviceIdentity,
    DeviceSnapshot,
    FrpState,
    UsbEndpoint,
    UsbMode,
)
from device_db import DeviceDatabase, DeviceRecord
from frp_backend import AdbManager, run

LogFn = Callable[[str], None]

# Heuristiques chipset depuis getprop / chaînes
UNISOC_HINTS = ("unisoc", "spreadtrum", "ums9230", "ums312", "sc9863", "sc9832", "tiger t6", "t612", "t606", "t616", "t610")
MTK_HINTS = ("mt67", "mt68", "mt65", "mediatek", "mtk", "helio")
QCOM_HINTS = ("qcom", "qualcomm", "msm", "sdm", "sm8", "sm7", "sm6", "snapdragon", "trinket", "bengal")


class DeviceDetector:
    def __init__(self, log: Optional[LogFn] = None, db: Optional[DeviceDatabase] = None):
        self.log = log or print
        self.db = db or DeviceDatabase()
        self.adb = AdbManager(self.log)

    # ---------------------------------------------------------------- USB scan
    def _pyusb_devices(self) -> list[tuple[int, int, int, int, str]]:
        out = []
        try:
            import usb.core
            import usb.util
        except ImportError:
            self.log("pyusb absent — scan USB limité (ADB/fastboot uniquement).")
            return out
        try:
            for dev in usb.core.find(find_all=True) or []:
                product = ""
                try:
                    product = usb.util.get_string(dev, dev.iProduct) or ""
                except Exception:  # noqa: BLE001
                    pass
                out.append(
                    (
                        int(dev.idVendor),
                        int(dev.idProduct),
                        int(getattr(dev, "bus", 0) or 0),
                        int(getattr(dev, "address", 0) or 0),
                        product,
                    )
                )
        except Exception as e:  # noqa: BLE001
            self.log(f"Scan USB erreur : {e}")
        return out

    def _match_usb_mode(self, vid: int, pid: int, product: str) -> UsbMode:
        ids = self.db.usb_ids
        for v, p in ids.get("unisoc_download", []):
            if vid == v and pid == p:
                return UsbMode.DOWNLOAD_UNISOC
        for v, p in ids.get("qualcomm_edl", []):
            if vid == v and pid == p:
                return UsbMode.DOWNLOAD_QUALCOMM
        for v, p in ids.get("mediatek_preloader", []):
            if vid == v and pid == p:
                return UsbMode.DOWNLOAD_MTK
        prod = (product or "").lower()
        if "sprd" in prod or "unisoc" in prod:
            return UsbMode.DOWNLOAD_UNISOC
        if "qdloader" in prod or "9008" in prod:
            return UsbMode.DOWNLOAD_QUALCOMM
        if "preloader" in prod or "mediatek" in prod:
            return UsbMode.DOWNLOAD_MTK
        return UsbMode.UNKNOWN_USB

    def scan_usb_endpoints(self) -> list[UsbEndpoint]:
        eps: list[UsbEndpoint] = []
        for vid, pid, bus, addr, product in self._pyusb_devices():
            mode = self._match_usb_mode(vid, pid, product)
            if mode == UsbMode.UNKNOWN_USB:
                # ignorer le bruit USB quotidien sauf ADB-like Google
                if vid not in (0x18D1, 0x22D9, 0x0BB4, 0x04E8, 0x2717, 0x2A45, 0x19D2, 0x0FCE):
                    continue
                mode = UsbMode.ADB  # heuristique OEM en mode système
            eps.append(
                UsbEndpoint(mode=mode, vid=vid, pid=pid, bus=bus, address=addr, product=product)
            )
        return eps

    # ---------------------------------------------------------------- adb / fastboot
    def _fastboot_bin(self) -> Optional[str]:
        from frp_backend import BIN_DIR, IS_WINDOWS

        name = "fastboot.exe" if IS_WINDOWS else "fastboot"
        for cand in (BIN_DIR / "platform-tools" / name, BIN_DIR / name):
            if cand.exists():
                return str(cand)
        return shutil.which("fastboot")

    def scan_adb(self) -> list[UsbEndpoint]:
        eps = []
        if not self.adb.find(auto_download=False):
            self.adb.find(auto_download=True)
        args = self.adb.cmd("devices", "-l")
        if not args:
            return eps
        code, out, _ = run(args, timeout=30)
        if code != 0 or not out:
            return eps
        for line in out.splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            serial = parts[0]
            state = parts[1] if len(parts) > 1 else ""
            if state == "device":
                mode = UsbMode.ADB
                detail = "authorized"
            elif state == "recovery":
                mode = UsbMode.RECOVERY
                detail = "recovery"
            elif state == "sideload":
                mode = UsbMode.RECOVERY
                detail = "sideload"
            elif state == "unauthorized":
                mode = UsbMode.ADB
                detail = "unauthorized"
            else:
                continue
            eps.append(UsbEndpoint(mode=mode, serial=serial, detail=detail, product="adb"))
        return eps

    def scan_fastboot(self) -> list[UsbEndpoint]:
        eps = []
        fb = self._fastboot_bin()
        if not fb:
            return eps
        code, out, err = run([fb, "devices"], timeout=15)
        text = (out or "") + "\n" + (err or "")
        for line in text.splitlines():
            line = line.strip()
            if not line or "fastboot" not in line.lower():
                # format: SERIAL\tfastboot
                parts = line.split()
                if len(parts) >= 2 and parts[1].lower() == "fastboot":
                    eps.append(UsbEndpoint(mode=UsbMode.FASTBOOT, serial=parts[0], detail="fastboot"))
                continue
            parts = line.split()
            if len(parts) >= 2 and "fastboot" in parts[1].lower():
                eps.append(UsbEndpoint(mode=UsbMode.FASTBOOT, serial=parts[0], detail="fastboot"))
        return eps

    # ---------------------------------------------------------------- identity
    def _getprop(self, serial: str, prop: str) -> str:
        args = self.adb.cmd("-s", serial, "shell", "getprop", prop)
        if not args:
            return ""
        _, out, _ = run(args, timeout=20)
        return (out or "").strip()

    def identify_from_adb(self, serial: str) -> DeviceIdentity:
        keys = [
            "ro.product.brand",
            "ro.product.manufacturer",
            "ro.product.model",
            "ro.product.device",
            "ro.product.name",
            "ro.build.version.release",
            "ro.build.version.sdk",
            "ro.build.display.id",
            "ro.board.platform",
            "ro.hardware",
            "ro.boot.hardware",
            "ro.hardware.chipname",
            "ro.soc.model",
            "ro.soc.manufacturer",
        ]
        props = {k: self._getprop(serial, k) for k in keys}
        brand_raw = (props.get("ro.product.brand") or props.get("ro.product.manufacturer") or "").lower()
        model = props.get("ro.product.model") or ""
        codename = props.get("ro.product.device") or props.get("ro.product.name") or ""

        brand = ""
        if any(x in brand_raw for x in ("realme", "oppo")) or model.upper().startswith("RMX"):
            brand = "realme"
        elif any(x in brand_raw for x in ("zte", "nubia", "blade")) or "blade" in model.lower():
            brand = "zte"
        elif brand_raw:
            brand = brand_raw.split()[0]

        chip_family, chip_name, platform = self._infer_chipset(props)
        ident = DeviceIdentity(
            brand=brand,
            model=model,
            codename=codename,
            android=props.get("ro.build.version.release", ""),
            sdk=props.get("ro.build.version.sdk", ""),
            build=props.get("ro.build.display.id", ""),
            chipset_family=chip_family,
            chipset_name=chip_name,
            platform=platform,
            hardware=props.get("ro.hardware") or props.get("ro.boot.hardware") or "",
            props=props,
        )
        self._apply_db(ident)
        return ident

    def _infer_chipset(self, props: dict[str, str]) -> tuple[ChipsetFamily, str, str]:
        blob = " ".join(props.values()).lower()
        platform = props.get("ro.board.platform") or props.get("ro.hardware") or ""
        soc = props.get("ro.soc.model") or props.get("ro.hardware.chipname") or ""

        if any(h in blob for h in UNISOC_HINTS) or platform.lower().startswith("ums"):
            name = soc or platform or "Unisoc"
            if "t612" in blob or "rmx3581" in blob:
                name = "Unisoc Tiger T612"
            elif "t606" in blob or "8045" in blob:
                name = "Unisoc Tiger T606"
            return ChipsetFamily.UNISOC, name, platform or "ums9230?"
        if any(h in blob for h in MTK_HINTS):
            m = re.search(r"mt[0-9]{4}", blob)
            name = (m.group(0).upper() if m else soc or platform or "MediaTek")
            return ChipsetFamily.MEDIATEK, name, platform
        if any(h in blob for h in QCOM_HINTS):
            name = soc or platform or "Qualcomm"
            return ChipsetFamily.QUALCOMM, name, platform
        return ChipsetFamily.UNKNOWN, soc or platform or "inconnu", platform

    def _apply_db(self, ident: DeviceIdentity) -> Optional[DeviceRecord]:
        text = " ".join([ident.model, ident.codename, ident.brand, ident.build])
        rec = self.db.find(text)
        if not rec and ident.model:
            rec = self.db.find(ident.model)
        if rec:
            ident.db_id = rec.id
            ident.brand = ident.brand or rec.brand
            if not ident.model:
                ident.model = rec.model
            ident.chipset_family = rec.chipset_family
            ident.chipset_name = rec.chipset_name
            ident.platform = rec.platform or ident.platform
            ident.unisoc_profile_id = rec.unisoc_profile_id
            return rec
        return None

    def identify_from_download(self, mode: UsbMode) -> DeviceIdentity:
        """Sans ADB : identité partielle selon le mode download."""
        ident = DeviceIdentity()
        if mode == UsbMode.DOWNLOAD_UNISOC:
            ident.chipset_family = ChipsetFamily.UNISOC
            ident.chipset_name = "Unisoc (mode download)"
            ident.platform = "SPRD BootROM"
        elif mode == UsbMode.DOWNLOAD_QUALCOMM:
            ident.chipset_family = ChipsetFamily.QUALCOMM
            ident.chipset_name = "Qualcomm (EDL 9008)"
            ident.platform = "sahara/firehose"
        elif mode == UsbMode.DOWNLOAD_MTK:
            ident.chipset_family = ChipsetFamily.MEDIATEK
            ident.chipset_name = "MediaTek (Preloader/BROM)"
            ident.platform = "brom"
        return ident

    def probe_frp_adb(self, serial: str) -> FrpState:
        frp = FrpState()
        setup = self._getprop(serial, "ro.setupwizard.mode")
        # settings may fail without permission
        args = self.adb.cmd(
            "-s", serial, "shell", "settings", "get", "secure", "user_setup_complete"
        )
        if args:
            _, out, _ = run(args, timeout=15)
            frp.user_setup_complete = (out or "").strip() or None
        args2 = self.adb.cmd(
            "-s", serial, "shell", "settings", "get", "global", "device_provisioned"
        )
        if args2:
            _, out2, _ = run(args2, timeout=15)
            frp.device_provisioned = (out2 or "").strip() or None

        # None = lecture impossible → inconnu, pas « FRP suspecté »
        setup_incomplete = frp.user_setup_complete in ("0", "null")
        not_provisioned = frp.device_provisioned in ("0", "null")
        if setup_incomplete or not_provisioned:
            frp.suspected = True
            frp.notes.append("Setup incomplet / appareil potentiellement en post-reset (FRP possible).")
        elif frp.user_setup_complete is None and frp.device_provisioned is None:
            frp.notes.append("Statut FRP inconnu (settings non lisibles).")
        if setup:
            frp.notes.append(f"setupwizard.mode={setup}")
        return frp

    # ---------------------------------------------------------------- orchestrate
    def detect(self) -> DeviceSnapshot:
        self.log("=== Détection appareils (Realme / ZTE Blade prioritaires) ===")
        endpoints: list[UsbEndpoint] = []
        endpoints.extend(self.scan_adb())
        endpoints.extend(self.scan_fastboot())
        # USB download modes
        for ep in self.scan_usb_endpoints():
            if ep.mode in (
                UsbMode.DOWNLOAD_UNISOC,
                UsbMode.DOWNLOAD_QUALCOMM,
                UsbMode.DOWNLOAD_MTK,
            ):
                endpoints.append(ep)

        snap = DeviceSnapshot(endpoints=endpoints)
        if not endpoints:
            snap.messages.append("Aucun appareil détecté. Branchez USB / activez débogage / mode download.")
            snap.primary_mode = UsbMode.NONE
            return snap

        # Priorité modes
        priority = [
            UsbMode.ADB,
            UsbMode.RECOVERY,
            UsbMode.FASTBOOT,
            UsbMode.DOWNLOAD_UNISOC,
            UsbMode.DOWNLOAD_QUALCOMM,
            UsbMode.DOWNLOAD_MTK,
        ]
        for mode in priority:
            if any(e.mode == mode for e in endpoints):
                snap.primary_mode = mode
                break
        else:
            snap.primary_mode = endpoints[0].mode

        # Identité
        adb_eps = [e for e in endpoints if e.mode in (UsbMode.ADB, UsbMode.RECOVERY) and e.serial and e.detail != "unauthorized"]
        if adb_eps:
            serial = adb_eps[0].serial
            self.log(f"Identification ADB : {serial}")
            snap.identity = self.identify_from_adb(serial)
            if adb_eps[0].mode == UsbMode.ADB:
                snap.frp = self.probe_frp_adb(serial)
        else:
            snap.identity = self.identify_from_download(snap.primary_mode)
            snap.messages.append(
                "Mode download sans ADB : modèle exact inconnu jusqu'à import PAC ou boot ADB."
            )

        # Modules supportés via DB
        rec = self.db.get(snap.identity.db_id) if snap.identity.db_id else None
        if rec:
            snap.supported_modules = list(rec.modules)
            snap.messages.append(f"Base : {rec.id} — {rec.chipset_name}")
        else:
            fam = snap.identity.chipset_family
            if fam == ChipsetFamily.UNISOC:
                snap.supported_modules = ["unisoc", "frp"]
            elif fam == ChipsetFamily.MEDIATEK:
                snap.supported_modules = ["mediatek", "frp"]
            elif fam == ChipsetFamily.QUALCOMM:
                snap.supported_modules = ["qualcomm", "frp"]
            else:
                snap.supported_modules = ["frp"]
            if snap.identity.brand in ("realme", "zte"):
                snap.messages.append(
                    f"{snap.identity.brand} détecté mais modèle absent de la DB — ajoutez-le dans data/devices.json"
                )

        self.log(f"Mode principal : {snap.primary_mode.value}")
        self.log(f"Identité : {snap.identity.label()}")
        for ep in endpoints:
            self.log(f"  USB : {ep.label()}")
        return snap

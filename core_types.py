#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Types partagés : modes USB, chipsets, résultats, risques."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Optional


class UsbMode(str, Enum):
    NONE = "none"
    ADB = "adb"
    FASTBOOT = "fastboot"
    RECOVERY = "recovery"
    DOWNLOAD_UNISOC = "download_unisoc"  # SPRD / BootROM
    DOWNLOAD_QUALCOMM = "download_qualcomm"  # EDL 9008
    DOWNLOAD_MTK = "download_mtk"  # Preloader / BROM
    UNKNOWN_USB = "unknown_usb"


class ChipsetFamily(str, Enum):
    UNKNOWN = "unknown"
    UNISOC = "unisoc"
    MEDIATEK = "mediatek"
    QUALCOMM = "qualcomm"


class RiskLevel(str, Enum):
    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class OpStatus(str, Enum):
    OK = "ok"
    WARN = "warn"
    BLOCKED = "blocked"
    ERROR = "error"
    SKIPPED = "skipped"


@dataclass
class UsbEndpoint:
    mode: UsbMode
    vid: int = 0
    pid: int = 0
    bus: int = 0
    address: int = 0
    product: str = ""
    serial: str = ""
    detail: str = ""

    def label(self) -> str:
        usb = f"{self.vid:04X}:{self.pid:04X}" if self.vid else "-"
        bits = [self.mode.value, usb]
        if self.serial:
            bits.append(self.serial)
        if self.product:
            bits.append(self.product)
        if self.detail:
            bits.append(self.detail)
        return " | ".join(bits)


@dataclass
class DeviceIdentity:
    brand: str = ""
    model: str = ""
    codename: str = ""
    android: str = ""
    sdk: str = ""
    build: str = ""
    chipset_family: ChipsetFamily = ChipsetFamily.UNKNOWN
    chipset_name: str = ""
    platform: str = ""
    hardware: str = ""
    db_id: str = ""  # entrée data/devices.json
    unisoc_profile_id: str = ""
    props: dict[str, str] = field(default_factory=dict)

    def label(self) -> str:
        parts = [p for p in (self.brand.upper() if self.brand else "", self.model, self.codename) if p]
        chip = self.chipset_name or self.chipset_family.value
        base = " ".join(parts) or "Appareil inconnu"
        return f"{base} [{chip}]"


@dataclass
class FrpState:
    suspected: bool = False
    user_setup_complete: Optional[str] = None
    device_provisioned: Optional[str] = None
    notes: list[str] = field(default_factory=list)


@dataclass
class DeviceSnapshot:
    """État consolidé après détection complète."""

    identity: DeviceIdentity = field(default_factory=DeviceIdentity)
    endpoints: list[UsbEndpoint] = field(default_factory=list)
    primary_mode: UsbMode = UsbMode.NONE
    frp: FrpState = field(default_factory=FrpState)
    supported_modules: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["primary_mode"] = self.primary_mode.value
        d["identity"]["chipset_family"] = self.identity.chipset_family.value
        for ep in d.get("endpoints", []):
            if isinstance(ep.get("mode"), UsbMode):
                ep["mode"] = ep["mode"].value
            elif hasattr(ep.get("mode"), "value"):
                ep["mode"] = ep["mode"].value
        # asdict already converts Enum to value in Python 3.11+ for str Enum... handle manually
        for i, ep in enumerate(self.endpoints):
            d["endpoints"][i]["mode"] = ep.mode.value
        return d


@dataclass
class OpResult:
    status: OpStatus
    operation: str
    message: str
    risk: RiskLevel = RiskLevel.NONE
    data: dict[str, Any] = field(default_factory=dict)
    steps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "operation": self.operation,
            "message": self.message,
            "risk": self.risk.value,
            "data": self.data,
            "steps": self.steps,
        }

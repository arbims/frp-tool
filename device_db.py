#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Base de compatibilité modèles / chipsets / Android (data/devices.json)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from core_types import ChipsetFamily

TOOL_DIR = Path(__file__).resolve().parent
DB_PATH = TOOL_DIR / "data" / "devices.json"


@dataclass
class DeviceRecord:
    id: str
    brand: str
    model: str
    codenames: list[str]
    chipset_family: ChipsetFamily
    chipset_name: str
    platform: str
    android_versions: list[str] = field(default_factory=list)
    unisoc_profile_id: str = ""
    modules: list[str] = field(default_factory=list)
    firmware: dict[str, Any] = field(default_factory=dict)
    frp: dict[str, Any] = field(default_factory=dict)
    brick_notes: str = ""

    def matches_text(self, text: str) -> bool:
        low = (text or "").lower()
        if self.id.lower() in low:
            return True
        if self.model.lower() in low:
            return True
        return any(c.lower() in low for c in self.codenames)


class DeviceDatabase:
    def __init__(self, path: Path | None = None):
        self.path = path or DB_PATH
        self.version = 0
        self.devices: list[DeviceRecord] = []
        self.usb_ids: dict[str, list[tuple[int, int]]] = {}
        self.reload()

    def reload(self) -> None:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.version = int(raw.get("version", 0))
        self.devices = []
        for d in raw.get("devices", []):
            fam = ChipsetFamily(d.get("chipset_family", "unknown"))
            self.devices.append(
                DeviceRecord(
                    id=d["id"],
                    brand=d.get("brand", ""),
                    model=d.get("model", ""),
                    codenames=list(d.get("codenames", [])),
                    chipset_family=fam,
                    chipset_name=d.get("chipset_name", ""),
                    platform=d.get("platform", ""),
                    android_versions=list(d.get("android_versions", [])),
                    unisoc_profile_id=d.get("unisoc_profile_id", ""),
                    modules=list(d.get("modules", [])),
                    firmware=dict(d.get("firmware", {})),
                    frp=dict(d.get("frp", {})),
                    brick_notes=d.get("brick_notes", ""),
                )
            )
        self.usb_ids = {}
        for key, pairs in (raw.get("usb_ids") or {}).items():
            self.usb_ids[key] = [(int(a, 16), int(b, 16)) for a, b in pairs]

    def get(self, device_id: str) -> Optional[DeviceRecord]:
        for d in self.devices:
            if d.id == device_id:
                return d
        return None

    def find(self, text: str) -> Optional[DeviceRecord]:
        # Priorité codenames exacts
        low = (text or "").lower()
        for d in self.devices:
            for c in d.codenames:
                if c.lower() == low or c.lower() in low.split():
                    return d
        for d in self.devices:
            if d.matches_text(text):
                return d
        return None

    def list_brand(self, brand: str) -> list[DeviceRecord]:
        b = brand.lower()
        return [d for d in self.devices if d.brand.lower() == b or (b == "blade" and d.brand == "zte")]

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gestion des firmwares officiels (stockage local + import PAC Unisoc).
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from device_db import DeviceDatabase
from op_log import OperationLog
from pac_extractor import PacError, PacExtractor

LogFn = Callable[[str], None]
TOOL_DIR = Path(__file__).resolve().parent
FW_DIR = TOOL_DIR / "firmware"


class FirmwareManager:
    """
    Catalogue local :
      firmware/<device_id>/original.pac
      firmware/<device_id>/meta.json
    Les FDL restent dans loaders/ via PacExtractor.
    """

    def __init__(
        self,
        log: Optional[LogFn] = None,
        op_log: Optional[OperationLog] = None,
        db: Optional[DeviceDatabase] = None,
    ):
        self.op = op_log
        self.log: LogFn = log or (op_log.as_print() if op_log else print)
        self.db = db or DeviceDatabase()
        FW_DIR.mkdir(parents=True, exist_ok=True)

    def device_dir(self, device_id: str) -> Path:
        d = FW_DIR / device_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def list_firmware(self, device_id: str | None = None) -> list[dict]:
        items = []
        roots = [self.device_dir(device_id)] if device_id else [p for p in FW_DIR.iterdir() if p.is_dir()]
        if device_id:
            roots = [FW_DIR / device_id] if (FW_DIR / device_id).is_dir() else []
        for root in FW_DIR.iterdir() if not device_id else roots:
            if not root.is_dir():
                continue
            meta_p = root / "meta.json"
            meta = {}
            if meta_p.exists():
                try:
                    meta = json.loads(meta_p.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    meta = {}
            pacs = list(root.glob("*.pac"))
            items.append(
                {
                    "device_id": root.name,
                    "path": str(root),
                    "pac_files": [p.name for p in pacs],
                    "meta": meta,
                }
            )
        return items

    def import_pac(self, pac_path: Path | str, device_id: str | None = None) -> dict:
        pac_path = Path(pac_path).expanduser().resolve()
        self.log(f"Import firmware PAC : {pac_path}")
        ext = PacExtractor(op_log=self.op or OperationLog(sink=self.log, session_name="fw_import"))
        try:
            info = ext.analyze(pac_path)
        except PacError as e:
            raise

        # Résoudre device_id
        did = device_id or info.matched_profile_id
        if not did:
            rec = self.db.find(f"{info.product_name} {info.firmware_name} {info.product_alias}")
            did = rec.id if rec else f"from_pac_{PacExtractor._slug(info.product_name or pac_path.stem)}"

        rec = self.db.get(did)
        fw_type = (rec.firmware.get("type") if rec else None) or "pac"
        if fw_type != "pac":
            self.log(f"⚠ Entrée DB firmware.type={fw_type} — import PAC forcé quand même.")

        dest_dir = self.device_dir(did)
        dest_pac = dest_dir / pac_path.name
        if dest_pac.resolve() != pac_path.resolve():
            shutil.copy2(pac_path, dest_pac)
            self.log(f"PAC copié → {dest_pac}")

        profile_id = (rec.unisoc_profile_id if rec else None) or info.matched_profile_id or did
        result = ext.extract_fdl(dest_pac, profile_id=profile_id)

        meta = {
            "imported_at": datetime.now(timezone.utc).isoformat(),
            "source": str(pac_path),
            "stored_as": str(dest_pac),
            "device_id": did,
            "profile_id": profile_id,
            "product_name": info.product_name,
            "firmware_name": info.firmware_name,
            "chipset": info.chipset,
            "platform": info.platform,
            "fdl_ok": result.ok,
            "loaders_dir": str(result.out_dir),
            "compatibility": result.compatibility,
        }
        (dest_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        if self.op:
            self.op.event("firmware_imported", meta, message="Firmware PAC importé")
        return meta

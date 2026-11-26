#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Licence locale (Phase 4/5 scaffold utilisable dès Phase 1).
Activation hors-ligne par clé liée à l'empreinte machine.
Pas de contournement de protections téléphone.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import platform
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

TOOL_DIR = Path(__file__).resolve().parent
LICENSE_PATH = TOOL_DIR / "license.json"

# Secret de signature locale — depuis env var ou fichier non versionné
# Ne pas hardcoder en prod ! Utiliser: export FRP_TOOL_SECRET="votre-secret"
def _get_secret() -> bytes:
    import os
    # 1. Variable d'environnement (prioritaire)
    env_secret = os.environ.get("FRP_TOOL_SECRET")
    if env_secret:
        return env_secret.encode()
    
    # 2. Fichier local non versionné
    secret_file = TOOL_DIR / ".secret"
    if secret_file.exists():
        return secret_file.read().strip().encode()
    
    # 3. Fallback (开发用 - ne pas utiliser en prod)
    return b"ART-REALME-ZTE-PHASE1-LOCAL-SIGN"

_SIGN_SECRET = _get_secret()


@dataclass
class LicenseInfo:
    valid: bool
    license_id: str = ""
    holder: str = ""
    expires: str = ""
    machine_id: str = ""
    message: str = ""
    max_devices: int = 0


def machine_id() -> str:
    raw = f"{platform.node()}|{uuid.getnode()}|{platform.system()}|{platform.machine()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32].upper()


def _sign(payload: dict) -> str:
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(_SIGN_SECRET, body, hashlib.sha256).hexdigest()


def issue_dev_license(holder: str = "Dev Team", days: int = 365, max_devices: int = 10) -> LicenseInfo:
    """Génère une licence de développement liée à cette machine."""
    mid = machine_id()
    exp = datetime.now(timezone.utc).timestamp() + days * 86400
    payload = {
        "license_id": "DEV-" + mid[:8],
        "holder": holder,
        "machine_id": mid,
        "expires": datetime.fromtimestamp(exp, timezone.utc).strftime("%Y-%m-%d"),
        "max_devices": max_devices,
        "brands": ["realme", "zte"],
    }
    payload["signature"] = _sign({k: payload[k] for k in payload if k != "signature"})
    LICENSE_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return validate()


def validate(path: Optional[Path] = None) -> LicenseInfo:
    mid = machine_id()
    p = path or LICENSE_PATH
    if not p.exists():
        return LicenseInfo(False, machine_id=mid, message="Aucune licence — Settings → Activer (dev).")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return LicenseInfo(False, machine_id=mid, message=f"Licence illisible : {e}")

    sig = data.get("signature", "")
    check = {k: data[k] for k in data if k != "signature"}
    if not hmac.compare_digest(sig, _sign(check)):
        return LicenseInfo(False, machine_id=mid, message="Signature de licence invalide.")

    if data.get("machine_id") != mid:
        return LicenseInfo(
            False,
            license_id=data.get("license_id", ""),
            machine_id=mid,
            message="Licence liée à une autre machine.",
        )

    try:
        # Expire en fin de journée UTC (inclus), pas à 00:00
        exp = datetime.strptime(data["expires"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        exp_end = exp + timedelta(days=1)
        if datetime.now(timezone.utc) >= exp_end:
            return LicenseInfo(
                False,
                license_id=data.get("license_id", ""),
                holder=data.get("holder", ""),
                expires=data["expires"],
                machine_id=mid,
                message="Licence expirée.",
            )
    except Exception:  # noqa: BLE001
        return LicenseInfo(False, machine_id=mid, message="Date d'expiration invalide.")

    return LicenseInfo(
        True,
        license_id=data.get("license_id", ""),
        holder=data.get("holder", ""),
        expires=data.get("expires", ""),
        machine_id=mid,
        max_devices=int(data.get("max_devices", 0)),
        message="Licence valide.",
    )

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Préparation environnement Qt — avant tout import PySide6 de préférence."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def prepare_gui_environment() -> None:
    """
    Sous WSL : forcer xcb (X11/WSLg). Wayland reste souvent bloqué sans fenêtre.
    Neutralise QT_LOGGING_RULES=*=true qui rend l'UI inutilisable.
    """
    os.environ.pop("QT_DEBUG_PLUGINS", None)
    rules = os.environ.get("QT_LOGGING_RULES", "")
    if rules in ("*=true", "*.debug=true") or "*=true" in rules:
        os.environ.pop("QT_LOGGING_RULES", None)

    if os.environ.get("QT_QPA_PLATFORM"):
        return

    if sys.platform != "linux":
        return

    ver = ""
    try:
        ver = Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        pass
    is_wsl = (
        "microsoft" in ver
        or bool(os.environ.get("WSL_DISTRO_NAME"))
        or bool(os.environ.get("WSL_INTEROP"))
    )
    if is_wsl:
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        os.environ.pop("WAYLAND_DISPLAY", None)
        if not os.environ.get("DISPLAY"):
            os.environ["DISPLAY"] = ":0"

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FRP-Tool — Maintenance Android (architecture plugins)
Realme / ZTE Blade — Unisoc / MediaTek / Qualcomm

USAGE LEGAL : propriétaire ou mandaté uniquement.
"""

from __future__ import annotations

import os
import sys


def main() -> int:
    argv = sys.argv[1:]

    if "--cli" in argv:
        args = [a for a in argv if a != "--cli"]
        if not args:
            print(
                "Usage : --cli diagnose|plugins|db|fw|unisoc|pac|detect|info|frp|..."
            )
            return 1
        head, rest = args[0], args[1:]
        if head == "diagnose":
            from diagnose_service import run_diagnose_cli

            return run_diagnose_cli(rest or ["full"])
        if head == "plugins":
            from diagnose_service import run_diagnose_cli

            return run_diagnose_cli(["plugins"])
        if head == "db":
            from diagnose_service import run_diagnose_cli

            return run_diagnose_cli(["db"])
        if head == "fw":
            from diagnose_service import run_fw_cli

            return run_fw_cli(rest)
        if head == "unisoc":
            from unisoc_backend import run_unisoc_cli

            return run_unisoc_cli(rest)
        if head == "pac":
            from pac_extractor import run_pac_cli

            return run_pac_cli(rest)
        if head == "recovery":
            from recovery_engine import run_recovery_cli

            return run_recovery_cli(rest)
        if head in ("force-frp", "force_frp", "forcefrp"):
            from force_frp_engine import run_force_frp_cli

            return run_force_frp_cli(rest)
        from frp_backend import run_cli

        return run_cli(args)

    # GUI — préparer l'env AVANT import Qt
    from qt_env import prepare_gui_environment

    prepare_gui_environment()
    print(
        "Démarrage GUI… "
        f"QT_QPA_PLATFORM={os.environ.get('QT_QPA_PLATFORM', '?')} "
        f"DISPLAY={os.environ.get('DISPLAY', '?')}",
        flush=True,
    )
    try:
        from frp_gui import run_gui
    except ImportError as e:
        print("PySide6 requis : pip install -r requirements.txt", file=sys.stderr)
        print(f"Détail : {e}", file=sys.stderr)
        print("CLI : python frp_tool.py --cli diagnose", file=sys.stderr)
        return 1

    return run_gui()


if __name__ == "__main__":
    sys.exit(main())

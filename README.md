# Android Repair Tool — Realme & ZTE Blade

Logiciel de maintenance Android (équipe de test), inspiré des outils pro type UnlockTool.
**Périmètre v1 : Realme + ZTE Blade uniquement.**

> Usage légal : propriétaire ou mandaté. Aucun contournement d’antivol / auth Google.

## Démarrage sous WSL / Linux

```bash
cd frp-tool
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python frp_tool.py                 # GUI
```

## Démarrage sous Windows (PowerShell)

Utilisez un environnement distinct de celui de WSL, même si le projet est
ouvert depuis `\\wsl.localhost\...` :

```powershell
py -m venv .venv-windows
.\.venv-windows\Scripts\python.exe -m pip install -r requirements.txt
.\.venv-windows\Scripts\python.exe frp_tool.py
```

Si `QT_QPA_PLATFORM` a été défini manuellement sur `xcb`, supprimez cette
variable dans PowerShell avant le lancement : `Remove-Item Env:QT_QPA_PLATFORM`.
Le plugin `xcb` est destiné à Linux ; Qt choisit normalement `windows` sous
Windows.

## Cahier des charges → code

| Module CDC | Fichiers |
|------------|----------|
| Device Scanner | `device_detector.py`, GUI Scanner |
| Chipsets | `plugins/unisoc_mod.py`, `mtk_mod.py`, `qualcomm_mod.py` |
| PAC Extractor | `pac_extractor.py` |
| Firmware Manager | `firmware_mgr.py` |
| FRP Smart Engine | `frp_smart_engine.py` |
| FRP Verification | `frp_verify_engine.py` (SUCCESS / FAILED / NOT_VERIFIED) |
| Drivers | `drivers_check.py` |
| License | `license_mgr.py` |
| DB modèles | `data/devices.json` |
| UI 14 menus | `frp_gui.py` |

Voir `docs/PHASE1.md` pour l’état des tests.

## FORCE FRP Recovery

Module `force_frp_engine.py` — commandes : AUTO DETECT, FRP SCAN, FRP STATUS,
FIRMWARE CHECK, FORCE RECOVERY, VERIFY FRP STATUS.

```bash
python frp_tool.py --cli force-frp detect
python frp_tool.py --cli force-frp scan --owner
python frp_tool.py --cli force-frp firmware
python frp_tool.py --cli force-frp recover --owner   # attestation obligatoire
python frp_tool.py --cli force-frp verify            # jamais de faux SUCCESS
```

Rapports : `logs/force_frp_reports/*.json`

## CLI

```bash
python frp_tool.py --cli diagnose
python frp_tool.py --cli db
python frp_tool.py --cli fw import fichier.pac --device realme_c30
python frp_tool.py --cli pac extract fichier.pac --profile zte_blade_8045
```

## Appareils de test

- Realme C30 — RMX3581 — Unisoc T612
- ZTE Blade 8045 — V40 Vita — Unisoc T606

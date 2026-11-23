# Phase 1 — Résultats (Android Repair Tool)

## Périmètre livré

| Exigence CDC | État |
|--------------|------|
| Interface graphique menu 14 entrées | OK (`frp_gui.py`) |
| Détection USB / ADB / Fastboot / Recovery / Download | OK (`device_detector.py`) |
| Identification Realme & ZTE | OK (`data/devices.json` + detector) |
| Gestion pilotes | OK (`drivers_check.py`) |
| Samsung / Xiaomi | **Hors scope** v1 |

## Modules déjà branchés (Phases 2–3 partielles)

- PAC Extractor + FDL + Firmware Manager (backends réels)
- Plugins Unisoc / MTK / Qualcomm (diag)
- FRP Smart Engine + Verification Engine (pas de faux SUCCESS)
- Licence locale DEV (`license_mgr.py`)
- Safety anti-brick

## Tests automatisés (host sans téléphone)

```bash
source .venv/bin/activate
python frp_tool.py --cli plugins
python frp_tool.py --cli db
python frp_tool.py --cli diagnose
python -c "from drivers_check import DriversCheck; DriversCheck().run()"
python -c "from license_mgr import issue_dev_license, validate; print(issue_dev_license()); print(validate())"
```

## Tests physiques restants (équipe)

1. Realme C30 — ADB + download SPRD + PAC officiel
2. ZTE Blade 8045 — idem T606
3. Vérifier qu’aucun SUCCESS FRP n’apparaît sans validation opérateur

## Non-objectifs (CDC §10)

Aucun contournement d’authentification Google / antivol fabricant.

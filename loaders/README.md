# Loaders Unisoc (FDL)

Remplis automatiquement via **Importer firmware .PAC** (GUI) ou :

```bash
python frp_tool.py --cli pac extract /chemin/firmware.pac --profile realme_c30
```

## Contenu typique après import

```text
loaders/realme_c30/
  fdl1-sign.bin
  fdl2-sign.bin
  manifest.json      # adresses, chipset, sha256, source PAC
  pac_config.xml     # XML embarqué si présent
```

Ne versionnez pas les `.bin` (déjà dans `.gitignore`).

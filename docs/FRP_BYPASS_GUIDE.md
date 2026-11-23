# Guide FRP Bypass - Realme C30 & ZTE Blade 8045

**Avertissement : Ce guide est destiné aux propriétaires d'appareils ou personnes mandatées. L'utilisation非 autorisée est interdite.**

---

## 📋 Prérequis

### Logiciels requis

| Logiciel | Emplacement | Status |
|----------|-------------|--------|
| spd_dump | `./bin/spd_dump` | ✅ Inclus |
| FDL Realme C30 | `./loaders/realme_c30/` | ✅ Inclus |
| FDL ZTE Blade 8045 | `./loaders/zte_blade_8045/` | ❌ À ajouter |

### Installation

```bash
cd /home/elarbi/perso/mobile-tools/frp-tool
source .venv/bin/activate
python3 frp_tool.py
```

---

## 🔧 Étape 1 : Vérifier l'environnement

1. Lancez l'application : `python3 frp_tool.py`
2. Allez à la page **"10. FRP Bypass"**
3. Sélectionnez **"Unisoc"** dans la catégorie
4. Cliquez sur `unisoc_check_toolchain`
5. Cliquez sur **"▶ Exécuter le bypass"**

**Résultat attendu :**
```
✅ spd_dump trouvé: ./bin/spd_dump
✅ FDL Realme C30 trouvés
```

---

## 📱 Étape 2 : Mettre le téléphone en mode Download

### Realme C30

1. **Éteignez** complètement le téléphone
2. **Débranchez** le câble USB
3. **Appuyez et maintenez** le bouton **VOLUME BAS (-)**
4. **Branchez** le câble USB au PC (tout en maintenant VOL-)
5. **Continuez** à maintenir VOL- pendant **5-10 secondes**
6. Le téléphone vibre et démarre en mode Download

### ZTE Blade 8045 / V40 Vita

1. **Éteignez** complètement le téléphone
2. **Appuyez et maintenez** **VOLUME HAUT (+)** + **VOLUME BAS (-)** ensemble
3. **Branchez** le câble USB
4. Maintenez jusqu'à ce que le téléphone soit détecté

### Vérification Linux

```bash
lsusb | grep -i sprd
# ou
lsusb | grep -i 1782
```

Vous devriez voir un appareil **Spreadtrum** ou **1782:0cd9**.

---

## 🧹 Étape 3 : Effacer FRP

### Via l'interface (Recommandé)

1. Dans la page **FRP Bypass**, sélectionnez `unisoc_erase_frp`
2. Cochez la case d'attestation
3. Cliquez sur **"▶ Exécuter le bypass"**
4. Suivez les instructions à l'écran

### Via ligne de commande

```bash
# Mode interactif (attend l'appareil)
./bin/spd_dump --wait 60 fdl ./loaders/realme_c30/fdl1-sign.bin 0x10000 fdl ./loaders/realme_c30/fdl2-sign.bin 0x20000 exec erase_part frp reset
```

### Via Fastboot (si disponible)

```bash
# Si l'appareil est en fastboot
fastboot erase frp
fastboot erase persist
fastboot reboot
```

---

## ✅ Étape 4 : Vérifier le bypass

Après l'effacement :

1. **Débranchez** le téléphone
2. **Allumez** le téléphone
3. L'écran de configuration Google **ne devrait plus apparaître**

### Vérification manuelle

```bash
# Connexion ADB après démarrage
adb shell getprop ro.frp.pst
# Doit être vide ou ne rien retourner
```

---

## 📧 Étape 5 : Configurer un nouveau compte Google

### Si FRP est contourné :

1. **Suivez l'assistant de configuration**
2. **Connectez-vous** à votre nouveau compte Google
3. C'est terminé !

### Si FRP demande encore un compte :

1. Essayez une autre méthode :
   - `unisoc_fastboot_erase` (si fastboot disponible)
   - `unisoc_erase_frp_zte` (pour ZTE)
2. Ou utilisez la page **"11. FORCE FRP Recovery"**

---

## 🔧 Dépannage

### Problème : spd_dump non détecté

```bash
# Vérifier les droits
ls -la ./bin/spd_dump
chmod +x ./bin/spd_dump

# Tester
./bin/spd_dump --wait 1
```

### Problème : FDL non trouvés

Les FDL (Flash Download Loaders) sont nécessaires pour communiquer avec le téléphone.

Pour **Realme C30** : Ils sont inclus dans `./loaders/realme_c30/`

Pour **ZTE Blade 8045** : Vous devez les extraire du firmware PAC officiel.

### Problème : Droits USB

```bash
# Ajouter les règles udev
sudo nano /etc/udev/rules.d/51-android.rules
```

Contenu :
```
SUBSYSTEM=="usb", ATTR{idVendor}=="1782", MODE="0666", GROUP="plugdev"
SUBSYSTEM=="usb", ATTR{idVendor}=="0e8d", MODE="0666", GROUP="plugdev"
```

Puis :
```bash
sudo udevadm control --reload-rules
sudo udevadm trigger
```

### Problème : L'appareil n'est pas détecté

1. Vérifiez le cable USB
2. Essayez un autre port USB
3. Utilisez un cable USB de données (pas uniquement chargement)
4. Sur Windows, installez les drivers Spreadtrum

---

## 📦 Méthodes disponibles

| Méthode | Description | Appareil |
|---------|-------------|----------|
| `unisoc_check_toolchain` | Vérifie spd_dump + FDL | Tous |
| `unisoc_download_mode` | Instructions mode BootROM | Tous |
| `unisoc_erase_frp` | Efface FRP via spd_dump | Realme C30 |
| `unisoc_erase_frp_zte` | Efface FRP via spd_dump | ZTE Blade |
| `unisoc_fastboot_erase` | Fastboot erase frp/persist | Realme C30 |

---

## ⚠️ Avertissements

1. **Sauvegardez vos données** avant toute manipulation
2. Cette opération **efface le FRP**, pas les données utilisateur
3. Certains appareils nécessitent un **firmware signé** pour le bypass
4. **Realme** peut avoir des protections supplémentaires (compte Realme)
5. Ce guide est pour **usage personnel légal**

---

## 📞 Support

Pour les erreurs :
1. Vérifiez les logs dans `./logs/`
2. Utilisez `--cli diagnose` pour un diagnostic complet
3. Utilisez `--cli unisoc scan` pour scanner les appareils

---

**Document mis à jour : Novembre 2026**
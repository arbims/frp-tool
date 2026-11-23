# Installation FRP-Tool sur macOS

Guide d'installation complet pour faire fonctionner l'outil FRP Bypass sur macOS (Apple Silicon et Intel).

---

## Prérequis

- **macOS 12.0 (Monterey)** ou supérieur
- **Compte administrateur** (pour installer Homebrew)
- **Câble USB** pour connecter le téléphone

---

## Étape 1 : Installer Homebrew

Homebrew est un gestionnaire de paquets pour macOS.

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

Suivez les instructions à l'écran. Il peut demander votre mot de passe.

**Vérification :**
```bash
brew --version
# Homebrew 4.x.x
```

---

## Étape 2 : Installer les dépendances système

```bash
# Python 3, ADB, libusb et gcc
brew install python3 adb libusb gcc
```

**Vérification :**
```bash
python3 --version
# Python 3.12.x
adb version
# Android Debug Bridge version 1.0.x
```

---

## Étape 3 : Récupérer le projet

### Option A : Via Git (recommandé)

```bash
cd ~/Documents
git clone https://github.com/votre-repo/frp-tool.git
cd frp-tool
```

### Option B : Copie manuelle

1. Copiez le dossier `frp-tool` depuis votre PC vers votre Mac
2. Placez-le dans `~/Documents/frp-tool`

---

## Étape 4 : Compiler spd_dump

spd_dump est un outil nécessaire pour communiquer avec les appareils Unisoc en mode Download.

```bash
# Aller dans le dossier temporaire
cd /tmp

# Cloner le dépôt
git clone https://github.com/ilyakurdyukov/spreadtrum_flash.git
cd spreadtrum_flash

# Modifier le Makefile pour compiler sans libusb
sed -i '' 's/LIBUSB = 1/LIBUSB = 0/' Makefile

# Compiler
make
```

**Si la compilation échoue avec gcc, essayez :**
```bash
# Utiliser clang au lieu de gcc
sed -i '' 's/$(CC)/clang/' Makefile
make CC=clang
```

**Copier dans le projet :**
```bash
# Créer le dossier bin
mkdir -p ~/Documents/frp-tool/bin

# Copier spd_dump
cp spd_dump ~/Documents/frp-tool/bin/

# Rendre exécutable
chmod +x ~/Documents/frp-tool/bin/spd_dump
```

**Vérification :**
```bash
~/Documents/frp-tool/bin/spd_dump --wait 1
# Devrait afficher "Waiting for connection (1s)"
```

---

## Étape 5 : Créer l'environnement virtuel Python

```bash
cd ~/Documents/frp-tool

# Créer l'environnement virtuel
python3 -m venv .venv

# Activer l'environnement
source .venv/bin/activate

# Installer les dépendances
pip install -r requirements.txt
```

**Vérification :**
```bash
# L'invite doit montrer (.venv)
# (frp-tool) user@mac ~ %
```

---

## Étape 6 : Configurer les droits USB

Pour que l'ordinateur détecte le téléphone en mode Download, vous pouvez avoir besoin de configurer les droits USB.

### Option A : Sans configuration (la plupart des cas)

macOS détecte généralement automatiquement les appareils USB.

### Option B : Si problème de permissions

```bash
# Créer le fichier de règles
sudo nano /etc/udev/rules.d/51-android.rules
```

**Pour Apple Silicon (M1/M2/M3) :**
```
# Pas de configuration nécessaire
```

**Pour Intel :**
```
# Pas de configuration nécessaire
```

---

## Étape 7 : Lancer l'application

```bash
cd ~/Documents/frp-tool
source .venv/bin/activate
python3 frp_tool.py
```

L'interface graphique devrait s'ouvrir.

---

## Étape 8 : Vérifier l'environnement

1. Dans l'application, allez à **"10. FRP Bypass"**
2. Sélectionnez **"Unisoc"** dans la catégorie
3. Cliquez sur `unisoc_check_toolchain`
4. Cliquez sur **"▶ Exécuter le bypass"**

**Résultat attendu :**
```
✅ spd_dump trouvé: ./bin/spd_dump
✅ FDL Realme C30 trouvés
```

---

## Dépannage

### Problème : "Command not found: brew"

```bash
# Redémarrer le terminal
source ~/.zshrc

# Ou
export PATH="/opt/homebrew/bin:$PATH"
```

### Problème : spd_dump ne se compile pas

```bash
# Essayer avec clang
cd /tmp/spreadtrum_flash
make clean
make CC=clang
```

### Problème : L'application ne se lance pas

```bash
# Vérifier PySide6
source ~/Documents/frp-tool/.venv
python3 -c "from PySide6.QtWidgets import QApplication; print('OK')"

# Si erreur, réinstaller
pip install --upgrade PySide6
```

### Problème : Le téléphone n'est pas détecté

1. **Vérifier le cable** : Utilisez un cable USB de données (pas seulement chargement)
2. **Vérifier le port USB** : Essayez un autre port
3. **Mode Download** : Assurez-vous d'être en mode Download (Vol- + USB)

### Problème : Permission denied sur spd_dump

```bash
chmod +x ~/Documents/frp-tool/bin/spd_dump
```

---

## Commandes rapides

```bash
# Activer l'environnement
cd ~/Documents/frp-tool
source .venv/bin/activate

# Lancer l'application
python3 frp_tool.py

# Quitter l'environnement
deactivate
```

---

## Étape suivante

Une fois installé, consultez le guide d'utilisation :

📄 **[FRP_BYPASS_GUIDE.md](./FRP_BYPASS_GUIDE.md)**

---

## Support

Pour toute question ou problème :
1. Vérifiez les logs dans `./logs/`
2. Utilisez `--cli diagnose` pour un diagnostic
3. Utilisez `--cli unisoc scan` pour scanner les appareils

---

**Document mis à jour : Novembre 2026**
# Programmes B2B / constructeurs — opérations nécessitant une autorisation

Document de veille pour Android Repair Tool. Les opérations listées ci-dessous
**ne sont pas réalisables par un outil indépendant** : elles exigent un compte
professionnel auprès du constructeur ou de Google, avec dossier de propriété.

## 1. Google (FRP / anti-vol)

Google ne propose **pas de programme B2B de retrait FRP** pour les réparateurs.
Les seules voies officielles :

| Situation | Voie officielle |
|---|---|
| Client connaît son compte | `accounts.google.com/signin/recovery` |
| Compte encore connecté | `android.com/find` (effacement à distance → l'appareil redemande quand même le compte) |
| Compte d'entreprise/school | Administrateur Google Workspace du client |
| Preuve d'achat + SAV | Support Google Help / constructeur mandataire |

Référence politique : https://source.android.com/docs/security/features/frp

## 2. realme / OPPO / OnePlus

- Pas de portail public d'unlock pour réparateurs indépendants.
- Réseau agréé : accès aux outils de service **realme/OPPO Service Center**
  (licence payante, formation, casier judiciaire vierge, assurances).
  Contact : https://support.realme.com → « Service Centers » → programme partenaire.
- En atelier indépendant : le dossier passe par le centre agréé (le client
  apporte facture + pièce d'identité).

## 3. ZTE / ZTE Blade

- ZTE ne publie pas de programme unlock indépendant.
- Appareils vendus par opérateur : le lien compte est celui de l'opérateur
  (procédure SAV opérateur).
- Support : https://www.ztedevices.com — SAV avec preuve d'achat.

## 4. Samsung (référence du marché)

- **Samsung Knowledge Library / Partners** + centres agréés : déverrouillage
  sur dossier (facture + prouve d'achat + ID).
- Utile comme modèle de ce que nos clients réparateurs paient déjà chez
  UnlockTool/Hydra — à terme, un module « génération de dossier + suivi
  ticket centre agréé » a de la valeur.

## 5. Chipset vendors (utile pour le flash, pas pour l'auth)

| Vendor | Programme | Ce qu'il apporte |
|---|---|---|
| Unisoc | Partenaire SDK/loader auth | Loaders signés pour plates-formes protégées (T606/T612) — nécessite société + NDA |
| MediaTek | MTK Partner / DA auth (ChipID-based) | DA authentifiés pour flash des puces récentes (Auth V1/V2) — compte distributeur |
| Qualcomm | EDL + programmer OEM | Programmateurs firehose signés livrés par l'OEM (realme) uniquement |

Sans ces comptes, le flash des puces récentes (MTK auth, Qualcomm secure boot)
reste limité aux appareils dont le firmware officiel est disponible — c'est
exactement ce que couvre notre module PAC/FDL Unisoc.

## 6. Positionnement produit recommandé

1. **Ne jamais vendre un « FRP bypass »** — risque pénal (323-1 s.) et
   rejet App Store/payment processors. Vendre : diagnostic, flash, atelier.
2. Le module FRP d'Android Repair Tool = **tri + guidage + dossier** :
   verdict de l'appareil, checklist récupération compte, génération d'un PDF
   de dossier (modèle, IMEI*, Android, verdict) à transmettre au centre agréé.
   (* IMEI : lecture uniquement si l'opérateur du client le demande, à stocker
   chiffré — RGPD.)
3. Prévoir un écran « Mandat » : le réparateur enregistre le nom du client et
   le motif (rejoint l'attestation propriétaire de la GUI).

> Veille à faire avant toute intégration : les CGV des programmes ci-dessus
> évoluent ; seule la page officielle du constructeur fait foi.

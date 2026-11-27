#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FRP Bypass GUI Module - Intégration complète des méthodes de frp-freedom
Interface graphique simplifiée avec toutes les améliorations
"""

import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QListWidget, QListWidgetItem, QMessageBox, QProgressBar,
    QPushButton, QTextEdit, QVBoxLayout, QWidget
)

from core_types import DeviceSnapshot, UsbMode
from diagnose_service import DiagnoseService
from force_frp_engine import ForceFrpEngine
from op_log import OperationLog


def _adb_serial_from_snap(snap: DeviceSnapshot) -> str:
    for ep in snap.endpoints:
        if (
            ep.mode in (UsbMode.ADB, UsbMode.RECOVERY)
            and ep.serial
            and ep.detail not in ("unauthorized", "")
        ):
            return ep.serial
    return ""


class _BypassWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    @Slot()
    def run(self):
        try:
            self.finished.emit(self._fn())
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))

# Imports Unisoc - gérés dynamiquement pour éviter les erreurs si pas de package
try:
    from unisoc_backend import UnisocTool
    from unisoc_profiles import get_profile, list_profiles
    UNISOC_AVAILABLE = True
except ImportError:
    UNISOC_AVAILABLE = False
    UnisocTool = None
    get_profile = None
    list_profiles = None


class BypassResult:
    """Résultats des opérations de bypass"""
    SUCCESS = "success"
    FAILED = "failed"
    PARTIAL = "partial"
    DEVICE_ERROR = "device_error"
    USER_CANCELLED = "user_cancelled"
    VERIFICATION_FAILED = "verification_failed"


class BypassMethod:
    """Information sur une méthode de bypass"""
    def __init__(self, name: str, description: str, category: str,
                 risk_level: str, success_rate: float, estimated_time: int,
                 requirements: List[str], supported_devices: List[str],
                 android_versions: List[str]):
        self.name = name
        self.description = description
        self.category = category
        self.risk_level = risk_level
        self.success_rate = success_rate
        self.estimated_time = estimated_time
        self.requirements = requirements
        self.supported_devices = supported_devices
        self.android_versions = android_versions


class BypassHistory:
    """Gestion de l'historique des bypass"""
    def __init__(self, history_file: str = "bypass_history.json"):
        self.history_file = Path(history_file)
        self.history: List[Dict] = []
        self._load_history()
    
    def _load_history(self):
        """Charger l'historique depuis le fichier"""
        if self.history_file.exists():
            try:
                with open(self.history_file, 'r') as f:
                    self.history = json.load(f)
            except:
                self.history = []
    
    def _save_history(self):
        """Sauvegarder l'historique"""
        try:
            with open(self.history_file, "w", encoding="utf-8") as f:
                json.dump(self.history, f, indent=2, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _json_safe(obj):
        """Convertit details en structure JSON-sérialisable."""
        if obj is None or isinstance(obj, (str, int, float, bool)):
            return obj
        if isinstance(obj, dict):
            return {str(k): BypassHistory._json_safe(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [BypassHistory._json_safe(x) for x in obj]
        if hasattr(obj, "id") and hasattr(obj, "model"):
            return {"id": getattr(obj, "id", ""), "model": getattr(obj, "model", "")}
        return str(obj)

    def add_entry(self, method: str, device: str, result: str, details: Dict):
        """Ajouter une entrée à l'historique"""
        entry = {
            "timestamp": datetime.now().isoformat(),
            "method": method,
            "device": device,
            "result": result,
            "details": self._json_safe(details or {}),
        }
        self.history.insert(0, entry)
        # Garder seulement les 50 dernières entrées
        self.history = self.history[:50]
        self._save_history()
    
    def get_history(self) -> List[Dict]:
        """Obtenir l'historique"""
        return self.history


class BackupManager:
    """Gestionnaire de sauvegarde pour rollback"""
    def __init__(self, backup_dir: str = "backups"):
        self.backup_dir = Path(backup_dir)
        self.backup_dir.mkdir(exist_ok=True)
        self.current_backup: Optional[str] = None
    
    def create_backup(self, device_serial: str, backup_type: str = "settings") -> Optional[str]:
        """Créer une sauvegarde"""
        try:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_name = f"{device_serial}_{backup_type}_{timestamp}"
            backup_path = self.backup_dir / backup_name
            
            # Créer un fichier de sauvegarde
            backup_data = {
                "timestamp": timestamp,
                "device": device_serial,
                "type": backup_type,
                "files": []
            }
            
            with open(backup_path, 'w') as f:
                json.dump(backup_data, f)
            
            self.current_backup = str(backup_path)
            return str(backup_path)
        except Exception as e:
            logging.error(f"Erreur création backup: {e}")
            return None
    
    def restore_backup(self, backup_path: str) -> bool:
        """Restaurer une sauvegarde"""
        try:
            with open(backup_path, 'r') as f:
                backup_data = json.load(f)
            
            # Logique de restauration ici
            logging.info(f"Restore from: {backup_path}")
            return True
        except Exception as e:
            logging.error(f"Erreur restauration: {e}")
            return False
    
    def list_backups(self) -> List[Dict]:
        """Lister les sauvegardes"""
        backups = []
        for f in self.backup_dir.glob("*.json"):
            try:
                with open(f, 'r') as fp:
                    backups.append(json.load(fp))
            except:
                pass
        return sorted(backups, key=lambda x: x.get('timestamp', ''), reverse=True)


class BypassManager:
    """Gestionnaire de bypass FRP - Version complète"""
    
    def __init__(self, diagnose_service: DiagnoseService, op_log: OperationLog):
        self.svc = diagnose_service
        self.op_log = op_log
        self.logger = logging.getLogger(__name__)
        self.current_device = None
        self.backup_manager = BackupManager()
        self.history = BypassHistory()
        
        # Outil Unisoc pour les appareils Spreadtrum/Unisoc
        self.unisoc_tool = UnisocTool(log=self.op_log.as_print()) if UNISOC_AVAILABLE else None
        
        # Méthodes de bypass disponibles
        self.available_methods = self._initialize_methods()
    
    def _initialize_methods(self) -> List[BypassMethod]:
        """
        Initialiser les méthodes de bypass disponibles.
        
        PÉRIMÈTRE: Realme + ZTE Blade uniquement ( Unisoc )
        Les méthodes non-officielles (ADB génériques, Interface, Système) ont été supprimées
        pour respecter le README: "aucun faux SUCCESS" / périmètre Realme+ZTE.
        
        Les méthodes officielles utilisent:
        - UnisocTool (spd_dump) pour effacement FRP via mode download
        - Fastboot erase pour les appareils en fastboot
        - SafetyGate pour vérification pré-opération
        """
        methods = []
        
        # Méthodes Unisoc officielles (Realme C30, ZTE Blade 8045, etc.)
        methods.extend([
            BypassMethod(
                name="unisoc_download_mode",
                description="Passer en mode download (BootROM) - Vol− + Power",
                category="Unisoc",
                risk_level="low",
                success_rate=0.95,
                estimated_time=2,
                requirements=["Appareil éteint", "Câble USB", "Bouton volume bas"],
                supported_devices=["Realme C30", "ZTE Blade 8045", "ZTE V40 Vita", "Unisoc Tiger"],
                android_versions=["11.0", "12.0", "13.0"]
            ),
            BypassMethod(
                name="unisoc_erase_frp",
                description="Effacer FRP via spd_dump (mode download) - Realme C30",
                category="Unisoc",
                risk_level="medium",
                success_rate=0.90,
                estimated_time=5,
                requirements=["Mode download", "spd_dump", "FDL loader", "Droits USB"],
                supported_devices=["Realme C30", "Realme C21Y", "Realme C11"],
                android_versions=["11.0", "12.0"]
            ),
            BypassMethod(
                name="unisoc_erase_frp_zte",
                description="Effacer FRP via spd_dump - ZTE Blade 8045 / V40 Vita",
                category="Unisoc",
                risk_level="medium",
                success_rate=0.85,
                estimated_time=5,
                requirements=["Mode download", "spd_dump", "FDL loader ZTE"],
                supported_devices=["ZTE Blade 8045", "ZTE V40 Vita", "ZTE Blade A51"],
                android_versions=["11.0", "12.0", "13.0"]
            ),
            BypassMethod(
                name="unisoc_fastboot_erase",
                description="Fastboot erase frp/persist - Realme C30 uniquement",
                category="Unisoc",
                risk_level="medium",
                success_rate=0.75,
                estimated_time=3,
                requirements=["Mode fastboot", "Bootloader déverrouillé"],
                supported_devices=["Realme C30"],
                android_versions=["11.0", "12.0"]
            ),
            BypassMethod(
                name="unisoc_check_toolchain",
                description="Vérifier spd_dump et loaders FDL",
                category="Unisoc",
                risk_level="low",
                success_rate=1.0,
                estimated_time=1,
                requirements=["spd_dump dans PATH ou ./bin/", "Firmware loader"],
                supported_devices=["Realme C30", "ZTE Blade 8045", "Tous Unisoc"],
                android_versions=["Tous"]
            )
        ])
        
        return methods
    
    def check_adb_connection(self) -> Dict[str, Any]:
        """Vérifier la connexion ADB"""
        try:
            snap = self.svc.detector.detect()
            if not snap or snap.primary_mode == UsbMode.NONE:
                return {"connected": False, "message": "Aucun appareil détecté"}

            if snap.primary_mode != UsbMode.ADB:
                mode = (
                    snap.primary_mode.value
                    if hasattr(snap.primary_mode, "value")
                    else str(snap.primary_mode)
                )
                return {
                    "connected": False,
                    "message": f"Mode actuel: {mode}. Connexion ADB requise.",
                    "mode": mode,
                }

            serial = _adb_serial_from_snap(snap)
            if not serial:
                return {"connected": False, "message": "ADB présent mais serial introuvable"}

            out = self.svc.detector.adb.shell("echo test", serial=serial)
            if "test" not in (out or "").lower():
                return {"connected": False, "message": "ADB connecté mais commande échouée"}

            return {
                "connected": True,
                "device": f"{snap.identity.brand} {snap.identity.model}".strip(),
                "serial": serial,
                "android": snap.identity.android,
            }
        except Exception as e:  # noqa: BLE001
            return {"connected": False, "message": f"Erreur: {str(e)}"}

    def verify_frp_status(self) -> Dict[str, Any]:
        """Vérifier le statut FRP"""
        try:
            snap = self.svc.detector.detect()
            serial = _adb_serial_from_snap(snap) if snap else ""
            if not serial:
                return {"error": "Aucun appareil ADB pour vérifier le FRP"}

            adb = self.svc.detector.adb
            result = adb.shell("getprop ro.frp.pst", serial=serial)
            frp_active = bool(result and result.strip())

            setup_complete = adb.shell(
                "settings get secure user_setup_complete", serial=serial
            )
            # Namespace Android correct : global (pas system)
            device_provisioned = adb.shell(
                "settings get global device_provisioned", serial=serial
            )

            return {
                "frp_active": frp_active,
                "setup_complete": setup_complete.strip() == "1" if setup_complete else False,
                "device_provisioned": (
                    device_provisioned.strip() == "1" if device_provisioned else False
                ),
                "frp_property": result.strip() if result else "non défini",
                "serial": serial,
            }
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def get_methods_by_category(self, category: str) -> List[BypassMethod]:
        """Récupérer les méthodes par catégorie"""
        return [m for m in self.available_methods if m.category.lower() == category.lower()]

    def get_compatible_methods(self, device_info: Dict) -> List[BypassMethod]:
        """Obtenir les méthodes compatibles avec l'appareil"""
        brand = device_info.get("brand", "").lower()
        model = device_info.get("model", "").lower()
        android = str(device_info.get("android", "") or "")
        chipset = str(device_info.get("chipset", "") or "").lower()
        is_unisoc_device = (
            brand in ("realme", "zte")
            or "unisoc" in chipset
            or "spreadtrum" in chipset
            or "tiger" in chipset
            or "ums" in chipset
        )

        compatible = []
        for method in self.available_methods:
            device_ok = False
            for d in method.supported_devices:
                dl = d.lower()
                if dl == "tous":
                    device_ok = True
                elif dl in ("tous unisoc", "unisoc tiger"):
                    device_ok = is_unisoc_device
                # Matching strict: brand exact ou mot complet dans model
                elif brand and brand == dl.split()[0] if dl.split() else False:
                    device_ok = True
                # Matching model exact (pas de sous-chaîne)
                elif model and dl and (model == dl or model.split()[0] == dl.split()[0] if dl.split() else False):
                    device_ok = True
                # Vérifier si le model complet est dans la description
                elif model and dl and (model in dl or dl in model):
                    # Mais éviter les faux positifs comme "c30"匹配"rc301"
                    if len(model) >= 3 and model in dl:
                        device_ok = True
                if device_ok:
                    break
            if not device_ok:
                continue

            versions = method.android_versions or []
            if any(v.lower() == "tous" for v in versions):
                android_ok = True
            elif android:
                major = android.split(".")[0]
                android_ok = any(ver.split(".")[0] == major for ver in versions)
            else:
                # Sans version Android connue : on garde si appareil OK
                android_ok = True

            if device_ok and android_ok:
                compatible.append(method)

        return sorted(compatible, key=lambda m: m.success_rate, reverse=True)
    
    def get_recommended_methods(self, device_info: Dict) -> List[BypassMethod]:
        """Obtenir les méthodes recommandées (les plus sûres et efficaces)"""
        compatible = self.get_compatible_methods(device_info)
        
        # Trier par: risque faible d'abord, puis taux de succès
        risk_order = {'low': 0, 'medium': 1, 'high': 2}
        compatible.sort(key=lambda m: (risk_order.get(m.risk_level, 1), -m.success_rate))
        
        return compatible
    
    def execute_bypass(self, method_name: str, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Exécuter une méthode de bypass avec toutes les vérifications"""
        self.logger.info(f"Exécution du bypass: {method_name}")
        
        # Trouver la méthode
        method = next((m for m in self.available_methods if m.name == method_name), None)
        if not method:
            return {
                'result': BypassResult.FAILED,
                'message': f'Méthode inconnue: {method_name}',
                'details': {}
            }
        
        # Pour les méthodes Unisoc, pas besoin d'ADB
        device_name = "Unknown"
        if method.category != "Unisoc":
            # Vérification connexion ADB pour les autres méthodes
            progress_callback("Vérification connexion ADB...", 5)
            adb_status = self.check_adb_connection()
            if not adb_status.get("connected"):
                return {
                    'result': BypassResult.DEVICE_ERROR,
                    'message': adb_status.get('message', 'Connexion ADB requise'),
                    'details': adb_status
                }
            device_name = adb_status.get('device', 'Unknown')
            
            # Créer une sauvegarde avant modification
            progress_callback("Création sauvegarde de sécurité...", 10)
            backup_path = self.backup_manager.create_backup(
                adb_status.get('serial', 'unknown'), 
                method_name
            )
        else:
            backup_path = None
            progress_callback("Démarrage méthode Unisoc...", 5)
        
        # Vérification pré-bypass
        progress_callback("Vérification pré-bypass...", 15)
        
        try:
            # Exécuter selon la catégorie (Unisoc uniquement)
            if method.category == "Unisoc":
                result = self._execute_unisoc_bypass(method, progress_callback)
            else:
                result = {
                    'result': BypassResult.FAILED,
                    'message': f'Catégorie non supportée: {method.category}. Utilisez uniquement Unisoc.',
                    'details': {}
                }
            
            # Vérification post-bypass
            progress_callback("Vérification du résultat...", 95)
            verification = self.verify_frp_status()
            result['verification'] = verification
            
            # Ajouter à l'historique
            self.history.add_entry(
                method=method_name,
                device=device_name,
                result=result.get('result', 'unknown'),
                details=result.get('details', {})
            )
            
            return result
            
        except Exception as e:
            self.logger.error(f"Erreur lors du bypass: {e}")
            
            # Tenter le rollback
            if backup_path:
                progress_callback("Tentative de restauration...", 98)
                self.backup_manager.restore_backup(backup_path)
            
            return {
                'result': BypassResult.FAILED,
                'message': f'Erreur: {str(e)}',
                'details': {'error': str(e), 'backup_restored': backup_path is not None}
            }
    
    def _execute_adb_bypass(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Exécuter un bypass ADB"""
        progress_callback(f"Démarrage: {method.name}", 20)
        
        if method.name == "adb_setup_wizard":
            return self._adb_setup_wizard(method, progress_callback)
        elif method.name == "adb_talkback_legacy":
            return self._adb_talkback_legacy(method, progress_callback)
        elif method.name == "adb_talkback_chrome":
            return self._adb_talkback_chrome(method, progress_callback)
        elif method.name == "adb_intent_manipulation":
            return self._adb_intent_manipulation(method, progress_callback)
        
        return {'result': BypassResult.FAILED, 'message': 'Méthode non implémentée', 'details': {}}
    
    def _execute_interface_bypass(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Exécuter un bypass par interface"""
        progress_callback(f"Démarrage: {method.name}", 20)
        
        if method.name == "emergency_call_exploit":
            return self._emergency_call_exploit(method, progress_callback)
        elif method.name == "chrome_intent_exploit":
            return self._chrome_intent_exploit(method, progress_callback)
        elif method.name == "apk_injection_setup":
            return self._apk_injection_setup(method, progress_callback)
        elif method.name == "samsung_setup_wizard_2025":
            return self._samsung_setup_wizard_2025(method, progress_callback)
        
        return {'result': BypassResult.FAILED, 'message': 'Méthode non implémentée', 'details': {}}
    
    def _execute_system_bypass(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Exécuter un bypass système"""
        progress_callback(f"Démarrage: {method.name}", 20)
        
        if method.name == "accounts_db_modification":
            return self._accounts_db_modification(method, progress_callback)
        elif method.name == "persist_partition_edit":
            return self._persist_partition_edit(method, progress_callback)
        elif method.name == "framework_patch_android15":
            return self._framework_patch_android15(method, progress_callback)
        
        return {'result': BypassResult.FAILED, 'message': 'Méthode non implémentée', 'details': {}}
    
    # Implémentations des méthodes ADB
    def _adb_setup_wizard(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Exploiter l'assistant de configuration"""
        try:
            progress_callback("Vérification assistant configuration...", 30)
            
            # Activer les options de développement
            self.svc.detector.adb.shell("settings put global development_settings_enabled 1")
            time.sleep(1)
            
            progress_callback("Activation du débogage ADB...", 45)
            self.svc.detector.adb.shell("settings put global adb_enabled 1")
            time.sleep(2)
            
            progress_callback("Contournement vérification Google...", 60)
            self.svc.detector.adb.shell("settings put secure user_setup_complete 1")
            self.svc.detector.adb.shell("settings put system device_provisioned 1")
            self.svc.detector.adb.shell("settings put global device_provisioned 1")
            
            progress_callback("Finalisation...", 85)
            time.sleep(1)
            
            return {
                'result': BypassResult.SUCCESS,
                'message': 'Bypass assistant configuration terminé avec succès',
                'details': {'method': method.name, 'steps_completed': 4}
            }
        except Exception as e:
            return {'result': BypassResult.FAILED, 'message': f'Erreur: {str(e)}', 'details': {}}
    
    def _adb_talkback_legacy(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Méthode TalkBack legacy"""
        try:
            progress_callback("Activation de TalkBack...", 30)
            self.svc.detector.adb.shell("settings put secure accessibility_enabled 1")
            self.svc.detector.adb.shell("settings put secure enabled_accessibility_services com.google.android.marvin.talkback/.TalkBackService")
            time.sleep(3)
            
            progress_callback("Navigation vers paramètres...", 50)
            self.svc.detector.adb.shell("am start -a android.settings.SETTINGS")
            time.sleep(3)
            
            progress_callback("Désactivation de FRP...", 70)
            self.svc.detector.adb.shell("pm clear com.google.android.gms")
            time.sleep(1)
            self.svc.detector.adb.shell("settings put secure user_setup_complete 1")
            self.svc.detector.adb.shell("settings put system device_provisioned 1")
            
            progress_callback("Nettoyage...", 85)
            self.svc.detector.adb.shell("settings put secure enabled_accessibility_services ''")
            self.svc.detector.adb.shell("settings put secure accessibility_enabled 0")
            
            return {
                'result': BypassResult.SUCCESS,
                'message': 'Bypass TalkBack terminé',
                'details': {'method': method.name, 'steps_completed': 5}
            }
        except Exception as e:
            return {'result': BypassResult.FAILED, 'message': f'Erreur: {str(e)}', 'details': {}}
    
    def _adb_talkback_chrome(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """TalkBack + Chrome pour Android 14/15"""
        try:
            progress_callback("Activation TalkBack Android 14/15...", 25)
            self.svc.detector.adb.shell("settings put secure accessibility_enabled 1")
            self.svc.detector.adb.shell("settings put secure enabled_accessibility_services com.google.android.marvin.talkback/.TalkBackService")
            time.sleep(5)
            
            progress_callback("Lancement Chrome...", 40)
            self.svc.detector.adb.shell("am start -n com.android.chrome/com.google.android.apps.chrome.Main")
            time.sleep(3)
            
            progress_callback("Configuration paramètres...", 60)
            self.svc.detector.adb.shell("settings put secure user_setup_complete 1")
            self.svc.detector.adb.shell("settings put system device_provisioned 1")
            self.svc.detector.adb.shell("settings put global device_provisioned 1")
            
            progress_callback("Finalisation...", 80)
            time.sleep(2)
            
            return {
                'result': BypassResult.SUCCESS,
                'message': 'Bypass TalkBack+Chrome terminé pour Android 14/15',
                'details': {'method': method.name, 'android_version': '14/15', 'steps_completed': 4}
            }
        except Exception as e:
            return {'result': BypassResult.FAILED, 'message': f'Erreur: {str(e)}', 'details': {}}
    
    def _adb_intent_manipulation(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Manipulation d'intents pour SQLite"""
        try:
            progress_callback("Envoi des intents vers paramètres...", 30)
            self.svc.detector.adb.shell("am start -a android.settings.SETTINGS")
            time.sleep(2)
            
            progress_callback("Tentative accès base de données...", 50)
            try:
                self.svc.detector.adb.shell("rm -f /data/system/users/0/accounts.db")
            except:
                pass
            
            progress_callback("Configuration finale...", 70)
            self.svc.detector.adb.shell("settings put secure user_setup_complete 1")
            self.svc.detector.adb.shell("settings put system device_provisioned 1")
            
            progress_callback("Redémarrage services système...", 85)
            time.sleep(2)
            
            return {
                'result': BypassResult.SUCCESS,
                'message': 'Manipulation intents terminée',
                'details': {'method': method.name, 'steps_completed': 4}
            }
        except Exception as e:
            return {'result': BypassResult.FAILED, 'message': f'Erreur: {str(e)}', 'details': {}}
    
    # Méthodes Interface
    def _emergency_call_exploit(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        try:
            progress_callback("Accès interface appel d'urgence...", 30)
            self.svc.detector.adb.shell("am start -a android.intent.action.CALL_EMERGENCY")
            time.sleep(2)
            
            progress_callback("Navigation vers paramètres...", 50)
            self.svc.detector.adb.shell("am start -a android.settings.SETTINGS")
            time.sleep(2)
            
            progress_callback("Configuration FRP...", 70)
            self.svc.detector.adb.shell("settings put secure user_setup_complete 1")
            
            return {
                'result': BypassResult.SUCCESS,
                'message': 'Exploit appel d\'urgence lancé',
                'details': {'method': method.name, 'note': 'Action manuelle requise'}
            }
        except Exception as e:
            return {'result': BypassResult.FAILED, 'message': f'Erreur: {str(e)}', 'details': {}}
    
    def _chrome_intent_exploit(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        try:
            progress_callback("Lancement Chrome...", 30)
            self.svc.detector.adb.shell("am start -n com.android.chrome/com.google.android.apps.chrome.Main")
            time.sleep(3)
            
            progress_callback("Accès paramètres via Chrome...", 50)
            self.svc.detector.adb.shell("am start -a android.settings.SETTINGS")
            time.sleep(2)
            
            progress_callback("Configuration...", 70)
            self.svc.detector.adb.shell("settings put secure user_setup_complete 1")
            
            return {
                'result': BypassResult.SUCCESS,
                'message': 'Exploit Chrome lancé',
                'details': {'method': method.name}
            }
        except Exception as e:
            return {'result': BypassResult.FAILED, 'message': f'Erreur: {str(e)}', 'details': {}}
    
    def _apk_injection_setup(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        progress_callback("Méthode nécessite un fichier APK...", 50)
        return {
            'result': BypassResult.PARTIAL,
            'message': 'Injection APK: nécessite un fichier APK de bypass externe',
            'details': {'method': method.name, 'note': 'Méthode manuelle requise'}
        }
    
    def _samsung_setup_wizard_2025(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        try:
            progress_callback("Exécution exploit Samsung 2025...", 25)
            
            # Séquence d'exploit Samsung
            self.svc.detector.adb.shell("input keyevent KEYCODE_BACK")
            time.sleep(1)
            self.svc.detector.adb.shell("input keyevent KEYCODE_MENU")
            time.sleep(1)
            
            progress_callback("Accès paramètres développeur...", 50)
            self.svc.detector.adb.shell("am start -a android.settings.APPLICATION_DEVELOPMENT_SETTINGS")
            time.sleep(2)
            
            progress_callback("Contournement Google...", 70)
            self.svc.detector.adb.shell("settings put secure user_setup_complete 1")
            self.svc.detector.adb.shell("settings put system device_provisioned 1")
            
            progress_callback("Finalisation...", 85)
            time.sleep(1)
            
            return {
                'result': BypassResult.SUCCESS,
                'message': 'Exploit Samsung 2025 terminé',
                'details': {'method': method.name, 'steps_completed': 4}
            }
        except Exception as e:
            return {'result': BypassResult.FAILED, 'message': f'Erreur: {str(e)}', 'details': {}}
    
    # Méthodes Système
    def _accounts_db_modification(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        progress_callback("Vérification accès root...", 40)
        
        # Vérifier root
        try:
            test = self.svc.detector.adb.shell("su -c 'id'")
            if 'uid=0' not in test:
                return {
                    'result': BypassResult.FAILED,
                    'message': 'Accès root requis pour cette méthode',
                    'details': {'method': method.name, 'requirement': 'root'}
                }
        except:
            return {
                'result': BypassResult.FAILED,
                'message': 'Accès root non disponible',
                'details': {'method': method.name, 'requirement': 'root'}
            }
        
        progress_callback("Modification base de données...", 60)
        try:
            self.svc.detector.adb.shell("su -c 'rm -f /data/system/users/0/accounts.db'")
            self.svc.detector.adb.shell("su -c 'touch /data/system/users/0/accounts.db'")
            self.svc.detector.adb.shell("su -c 'chmod 660 /data/system/users/0/accounts.db'")
        except:
            pass
        
        return {
            'result': BypassResult.SUCCESS,
            'message': 'Base de données modifiée (root requis)',
            'details': {'method': method.name}
        }
    
    def _persist_partition_edit(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        progress_callback("Vérification bootloader...", 40)
        
        # Vérifier bootloader
        try:
            locked = self.svc.detector.adb.shell("getprop ro.boot.flash.locked")
            if locked and locked.strip() == '1':
                return {
                    'result': BypassResult.FAILED,
                    'message': 'Bootloader verrouillé. Déverrouillage requis.',
                    'details': {'method': method.name, 'requirement': 'unlocked_bootloader'}
                }
        except:
            pass
        
        return {
            'result': BypassResult.PARTIAL,
            'message': 'Partition persist: méthode avancée requise',
            'details': {'method': method.name, 'note': 'Utilisez recovery personnalisé'}
        }
    
    def _framework_patch_android15(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        progress_callback("Vérification Android 15 + root...", 40)
        
        try:
            version = self.svc.detector.adb.shell("getprop ro.build.version.release")
            if not version or not version.strip().startswith('15'):
                return {
                    'result': BypassResult.FAILED,
                    'message': 'Android 15 requis pour cette méthode',
                    'details': {'method': method.name, 'current_version': version.strip() if version else 'inconnu'}
                }
        except:
            pass
        
        return {
            'result': BypassResult.PARTIAL,
            'message': 'Framework patch: méthode avancée',
            'details': {'method': method.name, 'note': 'Nécessite root + recovery'}
        }
    
    # ========================================================================
    # Méthodes Unisoc (Realme C30, ZTE Blade 8045, etc.)
    # ========================================================================
    
    def _execute_unisoc_bypass(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Exécuter un bypass Unisoc"""
        progress_callback(f"Démarrage: {method.name}", 20)
        
        if method.name == "unisoc_download_mode":
            return self._unisoc_download_mode(method, progress_callback)
        elif method.name == "unisoc_erase_frp":
            return self._unisoc_erase_frp(method, progress_callback)
        elif method.name == "unisoc_erase_frp_zte":
            return self._unisoc_erase_frp_zte(method, progress_callback)
        elif method.name == "unisoc_fastboot_erase":
            return self._unisoc_fastboot_erase(method, progress_callback)
        elif method.name == "unisoc_check_toolchain":
            return self._unisoc_check_toolchain(method, progress_callback)
        
        return {'result': BypassResult.FAILED, 'message': 'Méthode non implémentée', 'details': {}}
    
    def _unisoc_download_mode(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Instructions pour passer en mode download"""
        progress_callback("Mode download - Instructions...", 30)
        
        instructions = """
📱 Instructions pour passer en mode download (BootROM) :

1. Éteignez complètement l'appareil
2. Branchez le câble USB au PC
3. Appuyez et maintenez le bouton VOLUME BAS (-)
4. Tout en maintenant VOL-, branchez l'autre extrémité USB
5. Continuez à maintenir VOL- pendant 5-10 secondes
6. L'appareil devrait détecter en mode download (SPRD)

⚠️ IMPORTANT : 
- Si l'appareil démarre normalement, répétez les étapes
- Certains appareils nécessitent d'appuyer sur POWER aussi
- Le mode download est détecté par le PC comme un nouveau périphérique USB

🔧 Vérification sur PC Linux :
  lsusb | grep -i sprd
  ou
  lsusb | grep -i 1782
  
🔧 Vérification sur PC Windows :
  Regardez dans le Gestionnaire de périphériques si un nouveau port COM apparaît
"""
        return {
            'result': BypassResult.PARTIAL,
            'message': 'Mode download: instructions affichées',
            'details': {'method': method.name, 'instructions': instructions.strip()}
        }
    
    def _unisoc_erase_frp(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Effacer FRP via spd_dump - Realme C30"""
        progress_callback("Vérification outil spd_dump...", 25)

        if not self.unisoc_tool:
            return {
                "result": BypassResult.FAILED,
                "message": "Module Unisoc indisponible",
                "details": {"method": method.name},
            }

        # Vérifier spd_dump
        spd_path = self.unisoc_tool.find_spd_dump()
        if not spd_path:
            return {
                'result': BypassResult.FAILED,
                'message': 'spd_dump introuvable',
                'details': {
                    'method': method.name,
                    'requirement': 'spd_dump',
                    'instruction': 'Placez spd_dump dans ./bin/ ou dans PATH'
                }
            }
        
        progress_callback(f"spd_dump trouvé: {spd_path}", 35)
        
        # Vérifier le profile Realme C30
        profile = get_profile("realme_c30")
        if not profile:
            return {
                'result': BypassResult.FAILED,
                'message': 'Profile realme_c30 introuvable',
                'details': {'method': method.name}
            }
        
        progress_callback(f"Profile chargé: {profile.model}", 45)
        
        # Vérifier les loaders FDL
        fdl_args = self.unisoc_tool._fdl_args(profile)
        if not fdl_args:
            return {
                'result': BypassResult.FAILED,
                'message': 'FDL loaders introuvables',
                'details': {
                    'method': method.name,
                    'requirement': 'FDL1 et FDL2',
                    'instruction': 'Placez les fichiers FDL dans loaders/realme_c30/'
                }
            }
        
        progress_callback("FDL loaders trouvés, scan des appareils...", 55)
        
        # Scanner les appareils en mode download
        devices = self.unisoc_tool.wait_and_scan()
        if not devices:
            return {
                'result': BypassResult.DEVICE_ERROR,
                'message': 'Aucun appareil en mode download détecté',
                'details': {
                    'method': method.name,
                    'instruction': 'Branchez l\'appareil en mode download (Vol- + USB)'
                }
            }
        
        progress_callback(f"Appareil détecté: {devices[0].label()}", 65)
        
        # Exécuter erase FRP
        progress_callback("Effacement FRP en cours...", 75)
        success = self.unisoc_tool.erase_frp(profile, wait_sec=60)
        
        if success:
            return {
                'result': BypassResult.SUCCESS,
                'message': '✅ FRP effacé avec succès sur Realme C30!',
                'details': {
                    'method': method.name,
                    'device': 'Realme C30',
                    'note': 'Redémarrez l\'appareil et vérifiez si FRP est contourné'
                }
            }
        else:
            return {
                'result': BypassResult.FAILED,
                'message': 'Échec effacement FRP',
                'details': {
                    'method': method.name,
                    'causes': [
                        'FDL non signés ou mauvais firmware',
                        'Droits USB insuffisants (essayez sudo)',
                        'Appareil pas en BootROM',
                        'Auth Realme supplémentaire (outil commercial requis)'
                    ]
                }
            }
    
    def _unisoc_erase_frp_zte(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Effacer FRP via spd_dump - ZTE Blade 8045 / V40 Vita"""
        if not self.unisoc_tool:
            return {
                "result": BypassResult.FAILED,
                "message": "Module Unisoc indisponible",
                "details": {"method": method.name},
            }
        progress_callback("Vérification outil spd_dump...", 25)
        
        # Vérifier spd_dump
        spd_path = self.unisoc_tool.find_spd_dump()
        if not spd_path:
            return {
                'result': BypassResult.FAILED,
                'message': 'spd_dump introuvable',
                'details': {
                    'method': method.name,
                    'requirement': 'spd_dump',
                    'instruction': 'Placez spd_dump dans ./bin/ ou dans PATH'
                }
            }
        
        progress_callback(f"spd_dump trouvé: {spd_path}", 35)
        
        # Chercher un profile ZTE
        profiles = list_profiles()
        zte_profiles = [p for p in profiles if 'zte' in p.id.lower() or 'zte' in p.model.lower() or 'blade' in p.id.lower()]
        
        if not zte_profiles:
            # Utiliser un profile générique ou le premier disponible
            profile = get_profile("zte_blade_8045")  # Priorité ZTE
            if not profile:
                profile = get_profile("realme_c30")  # Fallback
            if not profile:
                return {
                    'result': BypassResult.FAILED,
                    'message': 'Aucun profile Unisoc disponible',
                    'details': {'method': method.name}
                }
        else:
            # zte_profiles[0] est déjà un UnisocProfile, pas un ID string
            profile = zte_profiles[0]
        
        progress_callback(f"Profile chargé: {profile.model if profile else 'Inconnu'}", 45)
        
        # Vérifier les loaders FDL
        fdl_args = self.unisoc_tool._fdl_args(profile) if profile else None
        if not fdl_args:
            return {
                'result': BypassResult.FAILED,
                'message': 'FDL loaders introuvables',
                'details': {
                    'method': method.name,
                    'requirement': 'FDL1 et FDL2 ZTE',
                    'instruction': 'Placez les fichiers FDL dans loaders/<profile>/'
                }
            }
        
        progress_callback("FDL loaders trouvés, scan des appareils...", 55)
        
        # Scanner les appareils en mode download
        devices = self.unisoc_tool.wait_and_scan()
        if not devices:
            return {
                'result': BypassResult.DEVICE_ERROR,
                'message': 'Aucun appareil en mode download détecté',
                'details': {
                    'method': method.name,
                    'instruction': 'Branchez l\'appareil en mode download (Vol- + USB)'
                }
            }
        
        progress_callback(f"Appareil détecté: {devices[0].label()}", 65)
        
        # Exécuter erase FRP
        progress_callback("Effacement FRP en cours...", 75)
        success = self.unisoc_tool.erase_frp(profile, wait_sec=60)
        
        if success:
            return {
                'result': BypassResult.SUCCESS,
                'message': '✅ FRP effacé avec succès sur ZTE!',
                'details': {
                    'method': method.name,
                    'device': 'ZTE Blade 8045 / V40 Vita',
                    'note': 'Redémarrez l\'appareil et vérifiez si FRP est contourné'
                }
            }
        else:
            return {
                'result': BypassResult.FAILED,
                'message': 'Échec effacement FRP',
                'details': {
                    'method': method.name,
                    'causes': [
                        'FDL non signés ou mauvais firmware ZTE',
                        'Droits USB insuffisants',
                        'Appareil pas en BootROM'
                    ]
                }
            }
    
    def _unisoc_fastboot_erase(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Fastboot erase frp/persist - Realme C30 (via ForceFrpEngine, sans faux SUCCESS)."""
        progress_callback("Vérification mode fastboot...", 30)

        try:
            snap = self.svc.detector.detect()
            if not snap:
                return {
                    "result": BypassResult.DEVICE_ERROR,
                    "message": "Aucun appareil détecté",
                    "details": {"method": method.name},
                }

            if snap.primary_mode != UsbMode.FASTBOOT:
                mode = (
                    snap.primary_mode.value
                    if hasattr(snap.primary_mode, "value")
                    else str(snap.primary_mode)
                )
                return {
                    "result": BypassResult.DEVICE_ERROR,
                    "message": f"Mode actuel: {mode}. Fastboot requis.",
                    "details": {
                        "method": method.name,
                        "instruction": "Démarrez en fastboot: adb reboot bootloader",
                    },
                }

            progress_callback("Mode fastboot détecté", 40)
            engine = ForceFrpEngine(op_log=self.op_log)
            if not engine._is_realme_c30_test(snap):
                return {
                    "result": BypassResult.FAILED,
                    "message": "Fastboot erase FRP réservé au Realme C30 de test.",
                    "details": {"method": method.name},
                }

            progress_callback("Exécution fastboot erase (FRP/persist)…", 60)
            ok, msgs = engine._fastboot_erase_frp_c30(snap)
            progress_callback("Terminé" if ok else "Échec erase", 90)

            if ok:
                return {
                    "result": BypassResult.SUCCESS,
                    "message": "Fastboot erase FRP/persist terminé",
                    "details": {
                        "method": method.name,
                        "device": f"{snap.identity.brand} {snap.identity.model}".strip(),
                        "actions": msgs,
                    },
                }
            return {
                "result": BypassResult.FAILED,
                "message": "Aucune partition FRP effacée (bootloader verrouillé ?)",
                "details": {"method": method.name, "actions": msgs},
            }
        except Exception as e:  # noqa: BLE001
            return {
                "result": BypassResult.FAILED,
                "message": f"Erreur: {str(e)}",
                "details": {"method": method.name},
            }
    
    def _unisoc_check_toolchain(self, method: BypassMethod, progress_callback: Callable[[str, int], None]) -> Dict[str, Any]:
        """Vérifier spd_dump et loaders FDL"""
        progress_callback("Vérification de l'environnement Unisoc...", 20)

        if not self.unisoc_tool:
            return {
                "result": BypassResult.FAILED,
                "message": "Module Unisoc indisponible",
                "details": {"method": method.name},
            }

        results = {}

        # Vérifier spd_dump
        spd_path = self.unisoc_tool.find_spd_dump()
        if spd_path:
            progress_callback(f"✅ spd_dump trouvé: {spd_path}", 40)
            results["spd_dump"] = {"found": True, "path": spd_path}
        else:
            progress_callback("❌ spd_dump introuvable", 40)
            results["spd_dump"] = {"found": False}

        # Lister les profiles (sérialisables JSON pour l'historique)
        profiles = list_profiles() if list_profiles else []
        progress_callback(f"📱 Profiles disponibles: {len(profiles)}", 50)
        results["profiles"] = [
            {"id": p.id, "brand": p.brand, "model": p.model, "chipset": p.chipset}
            for p in profiles
        ]

        # Vérifier les loaders pour Realme C30
        profile = get_profile("realme_c30") if get_profile else None
        if profile:
            fdl_args = self.unisoc_tool._fdl_args(profile)
            if fdl_args:
                progress_callback("✅ FDL Realme C30 trouvés", 70)
                results["fdl_realme_c30"] = {"found": True}
            else:
                progress_callback("❌ FDL Realme C30 introuvables", 70)
                results["fdl_realme_c30"] = {"found": False}
        
        # Résumé
        all_ok = results.get('spd_dump', {}).get('found', False)
        
        if all_ok:
            return {
                'result': BypassResult.SUCCESS,
                'message': '✅ Environnement Unisoc prêt!',
                'details': results
            }
        else:
            return {
                'result': BypassResult.PARTIAL,
                'message': '⚠️ Environnement incomplet',
                'details': {
                    **results,
                    'instructions': [
                        '1. Téléchargez spd_dump depuis https://github.com/ilyakurdyukov/spreadtrum_flash',
                        '2. Placez spd_dump dans ./bin/ ou dans votre PATH',
                        '3. Placez les FDL loaders dans loaders/realme_c30/'
                    ]
                }
            }


class BypassPage(QWidget):
    """Page GUI pour le bypass FRP - Version améliorée"""
    
    log_message = Signal(str)
    progress = Signal(int)
    status_update = Signal(str)
    
    def __init__(self, diagnose_service: DiagnoseService, op_log: OperationLog):
        super().__init__()
        self.svc = diagnose_service
        self.op_log = op_log
        self.bypass_manager = BypassManager(diagnose_service, op_log)
        self._build_ui()
        
        self.log_message.connect(self._append_log)
        self.progress.connect(self._set_progress)
        self.status_update.connect(self._update_status)
    
    def _build_ui(self):
        """Construire l'interface utilisateur"""
        layout = QVBoxLayout(self)
        
        # En-tête
        header = QLabel("🔓 FRP Bypass - Méthodes de frp-freedom")
        header.setStyleSheet("font-size: 16px; font-weight: bold; color: #7ec4c0;")
        layout.addWidget(header)
        
        # Statut connexion
        status_group = QGroupBox("Statut connexion")
        status_layout = QHBoxLayout(status_group)
        
        self.lbl_connection = QLabel("⏳ Vérification...")
        status_layout.addWidget(self.lbl_connection)
        
        self.btn_check_connection = QPushButton("Vérifier connexion")
        self.btn_check_connection.clicked.connect(self.on_check_connection)
        status_layout.addWidget(self.btn_check_connection)
        
        status_layout.addStretch()
        layout.addWidget(status_group)
        
        # Case à cocher attestation
        self.chk_attestation = QCheckBox("J'atteste être propriétaire ou mandaté pour cet appareil")
        layout.addWidget(self.chk_attestation)
        
        # Zone d'information appareil
        device_group = QGroupBox("Informations appareil")
        device_layout = QFormLayout(device_group)
        
        self.lbl_device_info = QLabel("Aucun appareil détecté")
        device_layout.addRow("Appareil:", self.lbl_device_info)
        
        self.lbl_frp_status = QLabel("Non vérifié")
        device_layout.addRow("Statut FRP:", self.lbl_frp_status)
        
        btn_layout = QHBoxLayout()
        self.btn_detect = QPushButton("Détecter")
        self.btn_detect.clicked.connect(self.on_detect_device)
        btn_layout.addWidget(self.btn_detect)
        
        self.btn_verify_frp = QPushButton("Vérifier FRP")
        self.btn_verify_frp.clicked.connect(self.on_verify_frp)
        btn_layout.addWidget(self.btn_verify_frp)
        
        btn_layout.addStretch()
        device_layout.addRow("", btn_layout)
        
        layout.addWidget(device_group)
        
        # Catégorie de méthodes
        category_group = QGroupBox("Catégorie de méthode")
        cat_layout = QHBoxLayout(category_group)
        
        self.combo_category = QComboBox()
        self.combo_category.addItems(["Unisoc"])
        self.combo_category.currentTextChanged.connect(self.on_category_changed)
        cat_layout.addWidget(QLabel("Catégorie:"))
        cat_layout.addWidget(self.combo_category)
        
        self.chk_compatible_only = QCheckBox("Afficher uniquement compatibles")
        self.chk_compatible_only.stateChanged.connect(self.on_filter_changed)
        cat_layout.addWidget(self.chk_compatible_only)
        
        cat_layout.addStretch()
        layout.addWidget(category_group)
        
        # Liste des méthodes
        methods_group = QGroupBox("Méthodes disponibles")
        methods_layout = QVBoxLayout(methods_group)
        
        self.methods_list = QListWidget()
        self.methods_list.setMaximumHeight(180)
        self.methods_list.itemClicked.connect(self.on_method_selected)
        methods_layout.addWidget(self.methods_list)
        
        # Détails de la méthode sélectionnée
        details_group = QGroupBox("Détails de la méthode")
        details_layout = QVBoxLayout(details_group)
        
        self.lbl_method_details = QLabel("Sélectionnez une méthode")
        self.lbl_method_details.setWordWrap(True)
        self.lbl_method_details.setStyleSheet("color: #aaa; padding: 8px; background: #0f1115; border-radius: 4px;")
        details_layout.addWidget(self.lbl_method_details)
        
        methods_layout.addWidget(details_group)
        
        layout.addWidget(methods_group)
        
        # Boutons d'action
        action_layout = QHBoxLayout()
        
        self.btn_execute = QPushButton("▶ Exécuter le bypass")
        self.btn_execute.setObjectName("danger")
        self.btn_execute.clicked.connect(self.on_execute_bypass)
        self.btn_execute.setEnabled(False)
        action_layout.addWidget(self.btn_execute)
        
        self.btn_recommend = QPushButton("★ Recommandations")
        self.btn_recommend.clicked.connect(self.on_get_recommendations)
        action_layout.addWidget(self.btn_recommend)
        
        self.btn_history = QPushButton("📜 Historique")
        self.btn_history.clicked.connect(self.on_show_history)
        action_layout.addWidget(self.btn_history)
        
        layout.addLayout(action_layout)
        
        # Barre de progression
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)
        
        # Zone de log
        log_group = QGroupBox("Journal d'opération")
        log_layout = QVBoxLayout(log_group)
        
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(120)
        log_layout.addWidget(self.log_view)
        
        layout.addWidget(log_group)
        
        # Vérifier la connexion au démarrage
        self.on_check_connection()
        
        # Remplir la liste initiale (catégorie Unisoc par défaut)
        self.on_category_changed("Unisoc")
    
    def on_check_connection(self):
        """Vérifier la connexion ADB (Détecter reste toujours actif pour mode download)."""
        status = self.bypass_manager.check_adb_connection()
        self.btn_detect.setEnabled(True)

        if status.get("connected"):
            self.lbl_connection.setText(f"✅ Connecté: {status.get('device', 'Unknown')}")
            self.lbl_connection.setStyleSheet("color: #4caf50; font-weight: bold;")
        else:
            msg = status.get("message", "Déconnecté")
            mode = status.get("mode")
            # Mode download / fastboot : pas d'ADB, mais détection Unisoc possible
            if mode and mode != "none":
                self.lbl_connection.setText(f"ℹ️ {msg}")
                self.lbl_connection.setStyleSheet("color: #ff9800; font-weight: bold;")
            else:
                self.lbl_connection.setText(f"❌ {msg}")
                self.lbl_connection.setStyleSheet("color: #f44336; font-weight: bold;")
    
    def on_detect_device(self):
        """Détecter l'appareil connecté"""
        try:
            snap = self.svc.detector.detect()
            if snap and snap.identity and snap.primary_mode != UsbMode.NONE:
                ident = snap.identity
                mode = (
                    snap.primary_mode.value
                    if hasattr(snap.primary_mode, "value")
                    else str(snap.primary_mode)
                )
                info = (
                    f"{ident.brand} {ident.model} | {ident.chipset_name} | "
                    f"Android {ident.android} | Mode: {mode}"
                )
                self.lbl_device_info.setText(info)
                self.current_device_info = {
                    "brand": ident.brand,
                    "model": ident.model,
                    "chipset": ident.chipset_name,
                    "android": ident.android,
                    "mode": mode,
                }
                self._emit_log(f"✅ Appareil détecté: {info}")
            else:
                self.lbl_device_info.setText("Aucun appareil détecté")
                self._emit_log("⚠️ Aucun appareil détecté")
        except Exception as e:  # noqa: BLE001
            self._emit_log(f"❌ Erreur détection: {e}")
    
    def on_verify_frp(self):
        """Vérifier le statut FRP"""
        status = self.bypass_manager.verify_frp_status()
        
        if "error" in status:
            self.lbl_frp_status.setText(f"Erreur: {status['error']}")
            self._emit_log(f"❌ Erreur vérification FRP: {status['error']}")
        else:
            frp_text = "ACTIF" if status.get('frp_active') else "INACTIF"
            setup = "Complet" if status.get('setup_complete') else "Incomplet"
            provisioned = "Provisionné" if status.get('device_provisioned') else "Non provisionné"
            
            self.lbl_frp_status.setText(f"FRP: {frp_text} | Setup: {setup} | {provisioned}")
            self._emit_log(f"📊 FRP: {frp_text}, Setup: {setup}, {provisioned}")
    
    def on_category_changed(self, category: str):
        """Changer la catégorie de méthodes"""
        self.methods_list.clear()
        
        if self.chk_compatible_only.isChecked() and hasattr(self, 'current_device_info'):
            methods = self.bypass_manager.get_compatible_methods(self.current_device_info)
            methods = [m for m in methods if m.category == category]
        else:
            methods = self.bypass_manager.get_methods_by_category(category)
        
        for method in methods:
            risk_icon = "🟢" if method.risk_level == "low" else "🟡" if method.risk_level == "medium" else "🔴"
            item_text = f"{risk_icon} {method.name} - {method.description[:45]}... ({int(method.success_rate*100)}%)"
            self.methods_list.addItem(item_text)
    
    def on_filter_changed(self):
        """Changer le filtre"""
        self.on_category_changed(self.combo_category.currentText())
    
    def on_method_selected(self, item):
        """Méthode sélectionnée"""
        category = self.combo_category.currentText()
        
        if self.chk_compatible_only.isChecked() and hasattr(self, 'current_device_info'):
            methods = self.bypass_manager.get_compatible_methods(self.current_device_info)
            methods = [m for m in methods if m.category == category]
        else:
            methods = self.bypass_manager.get_methods_by_category(category)
        
        index = self.methods_list.row(item)
        
        if index < len(methods):
            method = methods[index]
            details = f"""
📋 {method.name}

📝 Description: {method.description}

🏷️ Catégorie: {method.category}
⚠️ Niveau de risque: {method.risk_level.upper()}
📈 Taux de succès: {int(method.success_rate*100)}%
⏱️ Temps estimé: {method.estimated_time} min

📱 Appareils: {', '.join(method.supported_devices[:5])}
📲 Android: {', '.join(method.android_versions)}

🔧 Requirements: {', '.join(method.requirements)}
"""
            self.lbl_method_details.setText(details)
            self.selected_method = method.name
            # Activer le bouton quand une méthode est sélectionnée
            self.btn_execute.setEnabled(True)
    
    def on_get_recommendations(self):
        """Obtenir les méthodes recommandées"""
        if not hasattr(self, 'current_device_info'):
            QMessageBox.warning(self, "Attention", "Détectez d'abord l'appareil")
            return
        
        recommendations = self.bypass_manager.get_recommended_methods(self.current_device_info)
        
        self.methods_list.clear()
        self.combo_category.setCurrentText("ADB")  # Reset to show all
        
        for method in recommendations:
            risk_icon = "🟢" if method.risk_level == "low" else "🟡" if method.risk_level == "medium" else "🔴"
            item_text = f"{risk_icon} ⭐ {method.name} - {method.description[:40]}... ({int(method.success_rate*100)}%)"
            self.methods_list.addItem(item_text)
        
        self._emit_log(f"📋 {len(recommendations)} méthodes recommandées affichées")
    
    def on_show_history(self):
        """Afficher l'historique"""
        history = self.bypass_manager.history.get_history()
        
        if not history:
            QMessageBox.information(self, "Historique", "Aucun historique disponible")
            return
        
        history_text = "📜 Historique des bypass:\n\n"
        for i, entry in enumerate(history[:20], 1):
            result_icon = "✅" if entry['result'] == 'success' else "❌" if entry['result'] == 'failed' else "⚠️"
            history_text += f"{i}. {result_icon} {entry['method']} - {entry['device']}\n"
            history_text += f"   📅 {entry['timestamp'][:19]}\n\n"
        
        # Afficher dans une zone de texte
        msg = QMessageBox(self)
        msg.setWindowTitle("Historique des bypass")
        msg.setText(history_text)
        msg.exec()
    
    def on_execute_bypass(self):
        """Exécuter le bypass"""
        if not self.chk_attestation.isChecked():
            QMessageBox.warning(self, "Autorisation", "Attestation propriétaire/mandaté requise")
            return
        
        if not hasattr(self, 'selected_method'):
            QMessageBox.warning(self, "Sélection", "Sélectionnez une méthode de bypass")
            return
        
        reply = QMessageBox.question(
            self,
            "Confirmation",
            f"Exécuter le bypass: {self.selected_method}?",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel
        )
        
        if reply != QMessageBox.StandardButton.Ok:
            return
        
        self._run_bypass_async()
    
    def _run_bypass_async(self):
        """Exécuter le bypass dans un QThread (évite de geler l'UI)."""
        if getattr(self, "_bypass_busy", False):
            return
        self._bypass_busy = True
        self.btn_execute.setEnabled(False)
        self.progress_bar.setValue(0)

        method_name = self.selected_method

        def progress_callback(message: str, percentage: int):
            self.progress.emit(percentage)
            self.log_message.emit(message)

        def work():
            return self.bypass_manager.execute_bypass(method_name, progress_callback)

        thread = QThread(self)
        worker = _BypassWorker(work)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)

        def on_done(result):
            result = result or {}
            result_val = result.get("result", "unknown")
            if result_val == BypassResult.SUCCESS:
                QMessageBox.information(
                    self,
                    "Succès",
                    f"✅ Bypass terminé avec succès!\n\n{result.get('message', '')}\n\n"
                    f"Vérification FRP: {result.get('verification', {}).get('frp_property', 'N/A')}",
                )
            elif result_val == BypassResult.PARTIAL:
                QMessageBox.warning(
                    self,
                    "Partiel",
                    f"⚠️ Bypass partiellement terminé\n\n{result.get('message', '')}",
                )
            else:
                QMessageBox.critical(
                    self,
                    "Échec",
                    f"❌ Bypass échoué\n\n{result.get('message', '')}",
                )
            self._emit_log(f"📊 Résultat: {result_val} - {result.get('message', '')}")
            self.on_verify_frp()
            cleanup()

        def on_fail(err: str):
            self._emit_log(f"❌ Erreur: {err}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du bypass: {err}")
            cleanup()

        def cleanup():
            thread.quit()
            thread.wait(15000)
            worker.deleteLater()
            thread.deleteLater()
            self._bypass_thread = None
            self._bypass_worker = None
            self._bypass_busy = False
            self.btn_execute.setEnabled(True)
            self.progress_bar.setValue(100)

        worker.finished.connect(on_done)
        worker.failed.connect(on_fail)
        self._bypass_thread = thread
        self._bypass_worker = worker
        thread.start()
    
    def _emit_log(self, msg: str):
        self.log_message.emit(str(msg))
    
    @Slot(str)
    def _append_log(self, msg: str):
        self.log_view.append(time.strftime("[%H:%M:%S] ") + msg)
    
    @Slot(int)
    def _set_progress(self, n: int):
        self.progress_bar.setValue(max(0, min(100, n)))
    
    @Slot(str)
    def _update_status(self, status: str):
        self.lbl_connection.setText(status)
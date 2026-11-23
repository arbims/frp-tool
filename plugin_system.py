#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Système de plugins : nouveaux modules sans reconstruire le cœur.

Chaque plugin expose : id, nom, familles chipset, diagnose(), actions sûres.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, Optional

from core_types import ChipsetFamily, DeviceSnapshot, OpResult
from op_log import OperationLog

LogFn = Callable[[str], None]


class Plugin(ABC):
    id: str = "base"
    name: str = "Base"
    families: tuple[ChipsetFamily, ...] = ()
    description: str = ""

    def __init__(self, log: Optional[LogFn] = None, op_log: Optional[OperationLog] = None):
        self.op = op_log
        self.log: LogFn = log or (op_log.as_print() if op_log else print)

    def supports(self, snap: DeviceSnapshot) -> bool:
        fam = snap.identity.chipset_family
        if not self.families:
            return True
        return fam in self.families or fam == ChipsetFamily.UNKNOWN

    @abstractmethod
    def diagnose(self, snap: DeviceSnapshot) -> OpResult:
        """Diagnostic non destructif."""

    def actions(self) -> list[dict]:
        """Liste d'actions exposées {id, label, risk, destructive}."""
        return []


class PluginRegistry:
    def __init__(self):
        self._plugins: dict[str, Plugin] = {}

    def register(self, plugin: Plugin) -> None:
        self._plugins[plugin.id] = plugin

    def get(self, plugin_id: str) -> Optional[Plugin]:
        return self._plugins.get(plugin_id)

    def all(self) -> list[Plugin]:
        return list(self._plugins.values())

    def for_device(self, snap: DeviceSnapshot) -> list[Plugin]:
        return [p for p in self._plugins.values() if p.supports(snap)]


def load_builtin_plugins(log: Optional[LogFn] = None, op_log: Optional[OperationLog] = None) -> PluginRegistry:
    """Charge les modules livrés avec l'outil."""
    from plugins.frp_mod import FrpPlugin
    from plugins.mtk_mod import MediatekPlugin
    from plugins.qualcomm_mod import QualcommPlugin
    from plugins.unisoc_mod import UnisocPlugin

    reg = PluginRegistry()
    for cls in (UnisocPlugin, MediatekPlugin, QualcommPlugin, FrpPlugin):
        reg.register(cls(log=log, op_log=op_log))
    return reg

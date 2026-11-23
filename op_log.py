#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Journalisation des opérations (fichier + callback GUI/CLI)."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

TOOL_DIR = Path(__file__).resolve().parent
LOG_DIR = TOOL_DIR / "logs"

LogFn = Callable[[str], None]


class OperationLog:
    """
    Double sortie : callback temps réel + fichier JSONL horodaté.
    Thread-safe pour les workers Qt.
    """

    def __init__(self, sink: Optional[LogFn] = None, session_name: str = "session"):
        self._sink = sink or (lambda _m: None)
        self._lock = threading.Lock()
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in session_name)[:48]
        self.path = LOG_DIR / f"{stamp}_{safe}.jsonl"
        self._start = time.monotonic()
        self.event("session_start", {"file": str(self.path)})

    def bind(self, sink: LogFn) -> None:
        self._sink = sink

    def _write(self, record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            msg = record.get("message") or record.get("event", "")
            detail = record.get("detail")
            if detail:
                self._sink(f"{msg} — {detail}")
            elif msg:
                self._sink(str(msg))

    def event(self, event: str, data: Optional[dict] = None, level: str = "info", message: str = "") -> None:
        rec = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "elapsed_s": round(time.monotonic() - self._start, 3),
            "level": level,
            "event": event,
            "message": message or event,
        }
        if data:
            rec["data"] = data
            # résumé lisible
            if not message:
                bits = [f"{k}={v}" for k, v in list(data.items())[:6]]
                rec["detail"] = ", ".join(bits)
        self._write(rec)

    def info(self, message: str, **data) -> None:
        self.event("log", data or None, level="info", message=message)

    def warn(self, message: str, **data) -> None:
        self.event("log", data or None, level="warn", message=message)

    def error(self, message: str, **data) -> None:
        self.event("log", data or None, level="error", message=message)

    def as_print(self) -> LogFn:
        """Adaptateur FrpTool/UnisocTool(log=...)."""

        def _print(msg: str) -> None:
            self.info(str(msg))

        return _print

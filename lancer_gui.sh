#!/usr/bin/env bash
# Lanceur GUI fiable sous WSL/WSLg
set -euo pipefail
cd "$(dirname "$0")"

# Tuer d'anciennes instances bloquées (Wayland hang)
pkill -f '[p]ython3 frp_tool.py' 2>/dev/null || true
pkill -f '[p]ython frp_tool.py' 2>/dev/null || true
sleep 0.3

# Env Qt propre
unset WAYLAND_DISPLAY QT_DEBUG_PLUGINS || true
# Couper le flood debug qui bloque l'UI
if [[ "${QT_LOGGING_RULES:-}" == *"=true"* ]]; then
  unset QT_LOGGING_RULES
fi
export QT_QPA_PLATFORM=xcb
export DISPLAY="${DISPLAY:-:0}"

if [[ -f .venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

echo "DISPLAY=$DISPLAY QT_QPA_PLATFORM=$QT_QPA_PLATFORM"
echo "Lancement… (une fenêtre Windows doit s'ouvrir)"
exec python3 frp_tool.py

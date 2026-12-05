#!/usr/bin/env bash
# Renderiza una escena de Blender con BlendTrace (Vulkan, GPU NVIDIA).
# uso: ./render.sh escena.blend [salida.png] [spp] [ancho] [alto] [salida.exr]
#      BTR_EXR=1 ./render.sh ... escribe tambien <salida>.exr con los pases
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
BLENDER="${BLENDER:-$HOME/blender-5.3.0-linux-x64/blender}"

if [ $# -lt 1 ]; then
  echo "uso: $0 escena.blend [salida.png] [spp] [ancho] [alto] [salida.exr]"
  echo "ejemplo: $0 escenas/cornell.blend ~/cornell.png 256 1280 720"
  exit 1
fi

ENTRADA="$1"
BASE="$(basename "${ENTRADA%.*}")"
SALIDA="${2:-$HOME/$BASE.png}"
SPP="${3:-128}"
W="${4:-1280}"
H="${5:-720}"
BTR="${TMPDIR:-/tmp}/blendtrace_$BASE.btr"
EXR="${6:-}"

echo "== exportando $ENTRADA"
"$BLENDER" -b "$ENTRADA" --python "$DIR/tools/exportar_btr.py" -- "$BTR" 2>&1 \
  | grep -E "^BTR:|procedural|horneado" || true

echo "== renderizando $SPP spp a ${W}x${H}"
time "$DIR/blendtrace_vk" "$BTR" "$SALIDA" "$SPP" "$W" "$H" ${EXR:+"$EXR"}

echo "== listo: $SALIDA"
if [ -n "$EXR" ]; then echo "== pases: $EXR"; fi
if [ -n "${DISPLAY:-}" ]; then
  xdg-open "$SALIDA" >/dev/null 2>&1 || true
fi

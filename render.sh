#!/usr/bin/env bash
# Renderiza una escena de Blender con BlendTrace (Vulkan).
# uso: ./render.sh escena.blend [salida.png] [spp] [ancho] [alto] [salida.exr]
#      BTR_EXR=1 ./render.sh ... escribe tambien <salida>.exr con los pases
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
# Blender: variable BLENDER, o el primero que aparezca (el mas nuevo si hay varios)
if [ -z "${BLENDER:-}" ]; then
  BLENDER="$(command -v blender || true)"
fi
if [ -z "${BLENDER:-}" ]; then
  # "|| true" adentro: con pipefail el ls que no encuentra /usr/bin/blender
  # devuelve 2 y con set -e el script moria antes de imprimir la ayuda
  BLENDER="$( { ls -d "$HOME"/Descargas/blender-*/blender "$HOME"/blender-*/blender \
                /usr/bin/blender 2>/dev/null || true; } | sort -V | tail -1)"
fi
if [ -z "${BLENDER:-}" ] || [ ! -x "$BLENDER" ]; then
  echo "no encuentro Blender: define BLENDER=/ruta/al/blender" >&2
  exit 1
fi

if [ $# -lt 1 ]; then
  echo "uso: $0 escena.blend [salida.png] [spp] [ancho] [alto] [salida.exr]"
  echo "ejemplo: $0 escenas/cornell.blend ~/cornell.png 256 1280 720"
  exit 1
fi

ENTRADA="$1"
BASE="$(basename "${ENTRADA%.*}")"
SALIDA="${2:-$HOME/$BASE.png}"
SPP="${3:-0}"
W="${4:-0}"
H="${5:-0}"
TRABAJO="$(mktemp -d "${TMPDIR:-/tmp}/blendtrace.XXXXXXXX")"
trap 'rm -rf -- "$TRABAJO"' EXIT
BTR="$TRABAJO/escena.btr"
EXR="${6:-}"

echo "== exportando $ENTRADA"
"$BLENDER" -b "$ENTRADA" --python-exit-code 1 --python "$DIR/tools/exportar_btr.py" -- "$BTR" "$SPP"

echo "== renderizando (0 conserva el archivo): $SPP spp a ${W}x${H}"
time "$DIR/blendtrace_vk" "$BTR" "$SALIDA" "$SPP" "$W" "$H" ${EXR:+"$EXR"}

echo "== listo: $SALIDA"
if [ -n "$EXR" ]; then echo "== pases: $EXR"; fi
if [ -n "${DISPLAY:-}" ]; then
  xdg-open "$SALIDA" >/dev/null 2>&1 || true
fi

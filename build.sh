#!/usr/bin/env bash
# Compila BlendTrace en Linux: regenera el SPIR-V embebido y el binario.
# Requiere glslc y los headers de Vulkan con vk_video (ver la skill blendtrace).
set -euo pipefail
cd "$(dirname "$0")"
GLSLC=${GLSLC:-glslc}
VKINC=${VKINC:-$HOME/.local/opt/vkinc}
IMATH=${IMATH:-/usr/include/Imath}

"$GLSLC" vulkan/trace.comp -o vulkan/trace.spv
"$GLSLC" vulkan/denoise.comp -o vulkan/denoise.spv
python3 - <<'EOF'
import struct


def volcar(spv, cabecera):
    d = open(spv, 'rb').read()
    w = struct.unpack('<%dI' % (len(d) // 4), d)
    out = ["// generado desde %s - no editar a mano" % spv, "#pragma once",
           "#include <cstdint>", "static const uint32_t %s[] = {" % cabecera]
    for i in range(0, len(w), 8):
        out.append("  " + " ".join("0x%08xu," % x for x in w[i:i + 8]))
    out.append("};")
    out.append("static const size_t %s_tam = sizeof(%s);" % (cabecera, cabecera))
    return "\n".join(out) + "\n", len(w) * 4


# OJO: cada shader tiene su header. Si se olvida uno, el binario usa el SPIR-V
# viejo y los cambios del .comp no llegan a correr (paso en silencio).
texto, n = volcar('vulkan/trace.spv', 'shader_spv')
open('src/shader_spv.h', 'w').write(texto)
print("shader_spv.h:", n, "bytes")
texto, n = volcar('vulkan/denoise.spv', 'denoise_spv')
open('src/denoise_spv.h', 'w').write(texto)
print("denoise_spv.h:", n, "bytes")
EOF

g++ -O2 -std=c++17 src/vulkan_render.cpp \
    -I"$VKINC" -I"$IMATH" ${EXTRA_INC:-} \
    -l:libvulkan.so.1 -l:libOpenEXR-3_1.so.30 -l:libImath-3_1.so.29 \
    -l:libIex-3_1.so.30 -l:libIlmThread-3_1.so.30 -lz \
    -o blendtrace_vk
echo "ok: ./blendtrace_vk"

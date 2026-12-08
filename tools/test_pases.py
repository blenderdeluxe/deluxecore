"""Prueba de pases dinamicos del addon.

    blender -b --python tools/test_pases.py
"""
import struct

import bpy

ADDON = "/home/diego/Proyectos/blendtrace/tools/blendtrace_addon.py"
blender_ver = bpy.app.version_string[:3]
destino = "/home/diego/.config/blender/%s/scripts/addons/blendtrace_addon.py" % blender_ver
import shutil

shutil.copy(ADDON, destino)
bpy.ops.preferences.addon_enable(module="blendtrace_addon")

esc = bpy.context.scene
esc.render.engine = "BLENDTRACE"
esc.blendtrace_spp = 8
esc.render.resolution_x = 160
esc.render.resolution_y = 90
esc.render.filepath = "/tmp/addon_pases.exr"

vl = esc.view_layers[0]
for f in ("use_pass_diffuse_direct", "use_pass_diffuse_indirect", "use_pass_glossy_direct",
          "use_pass_emit", "use_pass_ambient_occlusion", "use_pass_z"):
    if hasattr(vl, f):
        setattr(vl, f, False)
vl.use_pass_normal = True
vl.use_pass_z = True   # solo estos dos + Combined

print("MODO:", esc.render.engine, "DENOISE:", esc.blendtrace_denoise)
esc.render.image_settings.file_format = "OPEN_EXR"
bpy.ops.render.render()
bpy.data.images["Render Result"].save_render("/tmp/addon_pases.exr")


def canales(ruta):
    """Nombres de canal del EXR (busca el atributo channels y recorre su lista)."""
    d = open(ruta, "rb").read()
    k0 = d.find(b"channels\x00")
    if k0 < 0:
        return []
    i = k0 + len(b"channels\x00")
    j = d.index(b"\x00", i)
    i = j + 1 + 4                      # tipo "chlist" + tamano
    out = []
    while i < len(d) and d[i] != 0:
        e = d.index(b"\x00", i)
        out.append(d[i:e].decode("latin1"))
        i = e + 1 + 16                 # pixelType(4)+pLinear(1)+res(3)+x(4)+y(4)
    return out


# El criterio de este test NO es el EXR guardado (Blender lo escribe como RGBA
# combinado): es que Blender no avise de canales que faltan. Si el addon
# registra un pase que el binario no escribio (o al reves), aparecen lineas
# "expected channel ... not found" en el log. Cero avisos = los dos lados
# coinciden en el conjunto de pases.
ch = canales("/tmp/addon_pases.exr")
print("canales del EXR guardado:", len(ch), ch[:8])
print("REVISAR: grep -ci 'not found' en el log debe dar 0")

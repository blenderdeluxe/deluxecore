"""Texturas HDR: EXR con valores >1 en Base Color, junto a dos texturas LDR de
tamaños distintos. Prueba el tipo 2 (medio float, BTR9) y los buckets mixtos:
512x512 tipo 0, 128x64 tipo 2 y 257x131 tipo 0."""
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)

# --- HDR (EXR de 32 bits) con degradado radial hasta 12
W, H = 128, 64
hdr = bpy.data.images.new("hdr_radial", W, H, alpha=False, float_buffer=True)
hdr.colorspace_settings.name = "Linear Rec.709"
px = [0.0] * (W * H * 4)
for y in range(H):
    for x in range(W):
        r = (((x / W - 0.5) * 2.0) ** 2 + ((y / H - 0.5) * 2.0) ** 2) ** 0.5
        v = max(0.0, 12.0 * (1.0 - r))
        o = (y * W + x) * 4
        px[o], px[o + 1], px[o + 2], px[o + 3] = v, v * 0.5, v * 0.15, 1.0
hdr.pixels = px
hdr.filepath_raw = "/tmp/blendtrace_hdr_radial.exr"
hdr.file_format = "OPEN_EXR"
hdr.save()
hdr.pack()   # viaja dentro del .blend


def imagen(nombre, w, h, fn):
    img = bpy.data.images.new(nombre, w, h, alpha=False)
    px = [0.0] * (w * h * 4)
    for y in range(h):
        for x in range(w):
            r, g, b = fn(x / w, y / h, x, y)
            o = (y * w + x) * 4
            px[o], px[o + 1], px[o + 2], px[o + 3] = r, g, b, 1.0
    img.pixels = px
    img.pack()
    return img


def mate(nombre, img, rough):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = rough
    t = nt.nodes.new("ShaderNodeTexImage")
    t.image = img
    nt.links.new(t.outputs["Color"], b.inputs["Base Color"])
    return m


cuadros = imagen("cuadros", 512, 512,
                 lambda u, v, x, y: (0.85, 0.8, 0.7) if ((x // 32) + (y // 32)) % 2 == 0
                 else (0.1, 0.12, 0.2))
aros = imagen("aros", 257, 131,
              lambda u, v, x, y: (0.1, 0.4, 0.9) if (((x % 40) - 20) ** 2 + ((y % 40) - 20) ** 2) < 100
              else (0.9, 0.9, 0.2))

bpy.ops.mesh.primitive_plane_add(size=10, location=(0, 0, 0))
bpy.context.object.data.materials.append(mate("piso_cuadros", cuadros, 0.7))

bpy.ops.mesh.primitive_uv_sphere_add(location=(-1.8, 0, 1.3), radius=1.3, segments=64, ring_count=32)
bpy.context.object.data.materials.append(mate("esfera_hdr", hdr, 0.25))
bpy.ops.object.shade_smooth()

bpy.ops.mesh.primitive_uv_sphere_add(location=(1.9, 0.4, 1.1), radius=1.1, segments=64, ring_count=32)
bpy.context.object.data.materials.append(mate("esfera_aros", aros, 0.4))
bpy.ops.object.shade_smooth()

bpy.ops.object.light_add(type="AREA", location=(-2.0, -4.0, 6.0))
L = bpy.context.object
L.data.energy = 600
L.data.size = 4.0
d = Vector((0, 0, 0.8)) - L.location
L.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -7.5, 2.6))
cam = bpy.context.object
d = Vector((0, 0, 0.9)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.angle = 0.75
bpy.context.scene.camera = cam

bpy.context.scene.world = bpy.data.worlds.new("mundo")
bpy.context.scene.world.use_nodes = True
bpy.context.scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.04, 0.04, 0.05, 1)

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else \
    "/home/diego/Proyectos/blendtrace/escenas/hdr.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

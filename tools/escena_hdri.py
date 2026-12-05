"""HDRI sintetico: cielo con degradado y disco solar, sin luces analiticas.
Todo el render viene del mapa de entorno (equirect + NEE por importancia)."""
import math
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)

W, H = 512, 256
img = bpy.data.images.new("cielo", W, H, alpha=False, float_buffer=True)
img.colorspace_settings.name = "Linear Rec.709"
px = [0.0] * (W * H * 4)

# sol: elevacion 35 grados, azimut 40 (en coordenadas de mundo Z arriba)
elev, azim = math.radians(35.0), math.radians(40.0)
sol = Vector((math.cos(elev) * math.cos(azim), math.cos(elev) * math.sin(azim), math.sin(elev)))

for y in range(H):
    # fila 0 = abajo de la imagen; en el equirect el zenit esta arriba
    v = (y + 0.5) / H
    theta = (1.0 - v) * math.pi
    for x in range(W):
        phi = ((x + 0.5) / W - 0.5) * 2.0 * math.pi
        d = Vector((math.sin(theta) * math.cos(phi), math.sin(theta) * math.sin(phi),
                    math.cos(theta)))
        t = max(0.0, d.z)
        r = 0.25 + 0.55 * (1.0 - t) ** 2
        g = 0.35 + 0.45 * (1.0 - t) ** 2
        b = 0.75 + 0.10 * (1.0 - t) ** 2
        if d.z < 0.0:                       # suelo del entorno
            r, g, b = 0.10, 0.08, 0.06
        c = d.dot(sol)
        if c > 0.9995:                      # disco solar
            k = (c - 0.9995) / 0.0005
            r += 60.0 * k
            g += 55.0 * k
            b += 45.0 * k
        o = (y * W + x) * 4
        px[o], px[o + 1], px[o + 2], px[o + 3] = r, g, b, 1.0

img.pixels = px
img.filepath_raw = "/tmp/blendtrace_hdri.exr"
img.file_format = "OPEN_EXR"
img.save()
img.pack()

m = bpy.data.materials.new("suelo")
m.use_nodes = True
b = m.node_tree.nodes["Principled BSDF"]
b.inputs["Base Color"].default_value = (0.55, 0.52, 0.45, 1)
b.inputs["Roughness"].default_value = 0.7
bpy.ops.mesh.primitive_plane_add(size=40, location=(0, 0, 0))
bpy.context.object.data.materials.append(m)

m2 = bpy.data.materials.new("esfera")
m2.use_nodes = True
b2 = m2.node_tree.nodes["Principled BSDF"]
b2.inputs["Base Color"].default_value = (0.85, 0.28, 0.2, 1)
b2.inputs["Roughness"].default_value = 0.35
bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 1.4), radius=1.4, segments=64, ring_count=32)
bpy.context.object.data.materials.append(m2)
bpy.ops.object.shade_smooth()

bpy.ops.object.camera_add(location=(6.5, -6.5, 3.2))
cam = bpy.context.object
cam.rotation_euler = (Vector((0, 0, 1.1)) - cam.location).to_track_quat("-Z", "Y").to_euler()
cam.data.angle = 0.75
bpy.context.scene.camera = cam

w = bpy.data.worlds.new("mundo")
bpy.context.scene.world = w
w.use_nodes = True
fondo = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
env = w.node_tree.nodes.new("ShaderNodeTexEnvironment")
env.image = img
w.node_tree.links.new(env.outputs["Color"], fondo.inputs["Color"])
fondo.inputs["Strength"].default_value = 1.0

bpy.context.scene.render.engine = "CYCLES"
salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else \
    "/home/diego/Proyectos/blendtrace/escenas/hdri.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

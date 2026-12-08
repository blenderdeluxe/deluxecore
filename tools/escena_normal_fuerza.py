"""Fuerza del nodo Normal Map: tres planos con el mismo mapa y strength 0, 0.5 y 1.

    blender -b --python tools/escena_normal_fuerza.py -- escenas/normal_fuerza.blend
"""
import math
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"

# Mapa de normales sinusoidal (tangente), 128x128.
TAM = 128
img = bpy.data.images.new("normal_onda", TAM, TAM, alpha=False)
px = []
for y in range(TAM):
    for x in range(TAM):
        u = x / TAM
        v = y / TAM
        nx = 0.55 * math.sin(u * math.pi * 8.0)
        ny = 0.55 * math.sin(v * math.pi * 8.0)
        nz = 1.0
        l = math.sqrt(nx * nx + ny * ny + nz * nz)
        px += [0.5 + 0.5 * nx / l, 0.5 + 0.5 * ny / l, 0.5 + 0.5 * nz / l, 1.0]
img.pixels = px
img.pack()
try:
    img.colorspace_settings.name = "Non-Color"
except Exception:
    pass


def plano(x, nombre, fuerza):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.7, 0.7, 0.7, 1)
    b.inputs["Roughness"].default_value = 0.45
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.interpolation = "Closest"
    nm = nt.nodes.new("ShaderNodeNormalMap")
    nm.inputs["Strength"].default_value = fuerza
    nt.links.new(tex.outputs["Color"], nm.inputs["Color"])
    nt.links.new(nm.outputs["Normal"], b.inputs["Normal"])

    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(x, 0, 0))
    ob = bpy.context.object
    ob.name = nombre
    ob.rotation_euler = (1.5707963267948966, 0, 0)
    ob.data.materials.append(m)
    return ob


plano(-2.4, "Fuerza0", 0.0)
plano(0.0, "Fuerza05", 0.5)
plano(2.4, "Fuerza1", 1.0)

bpy.ops.object.light_add(type="AREA", location=(-2.5, -4.0, 2.0))
luz = bpy.context.object
luz.data.energy = 900
luz.data.size = 3.0
d = Vector((0, 0, 0)) - luz.location
luz.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -7, 0))
cam = bpy.context.object
d = Vector((0, 0, 0)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.type = "ORTHO"
cam.data.ortho_scale = 7.0
esc.camera = cam
esc.render.resolution_x = 900
esc.render.resolution_y = 360
esc.cycles.samples = 64

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else \
    "/home/diego/Proyectos/blendtrace/escenas/normal_fuerza.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

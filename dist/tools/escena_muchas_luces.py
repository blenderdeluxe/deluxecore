"""Escena con muchas luces: mide el muestreo por importancia (base de ReSTIR DI)."""
import math
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"


def mate(nombre, color, rough=0.5, metallic=0.0, emision=0.0):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metallic
    if emision:
        b.inputs["Emission Color"].default_value = (*color, 1)
        b.inputs["Emission Strength"].default_value = emision
    return m


# recinto cerrado 10 x 10 x 5 abierto al frente
bpy.ops.mesh.primitive_plane_add(size=10, location=(0, 0, 0))
bpy.context.object.data.materials.append(mate("piso", (0.62, 0.6, 0.58), 0.4))
bpy.ops.mesh.primitive_plane_add(size=10, location=(0, 0, 5))
p = bpy.context.object
p.rotation_euler = (math.pi, 0, 0)
p.data.materials.append(mate("techo", (0.55, 0.55, 0.55), 0.5))
bpy.ops.mesh.primitive_cube_add(size=1, location=(-5, 0, 2.5))
p = bpy.context.object
p.scale = (0.2, 10, 5)
p.data.materials.append(mate("izq", (0.6, 0.1, 0.09), 0.5))
bpy.ops.mesh.primitive_cube_add(size=1, location=(5, 0, 2.5))
p = bpy.context.object
p.scale = (0.2, 10, 5)
p.data.materials.append(mate("der", (0.1, 0.5, 0.15), 0.5))
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 5, 2.5))
p = bpy.context.object
p.scale = (10, 0.2, 5)
p.data.materials.append(mate("fondo", (0.6, 0.6, 0.58), 0.5))

# 3 esferas
for i, x in enumerate((-2.2, 0.0, 2.2)):
    bpy.ops.mesh.primitive_uv_sphere_add(location=(x, 0.6, 0.85), radius=0.85, segments=48, ring_count=24)
    ob = bpy.context.object
    col = [(0.9, 0.9, 0.92), (0.95, 0.64, 0.35), (0.3, 0.5, 0.9)][i]
    ob.data.materials.append(mate("esf%d" % i, col, rough=0.15 + i * 0.25, metallic=0.0 if i == 2 else 1.0))
    bpy.ops.object.shade_smooth()

# 64 luces de area pequeñas en rejilla sobre el techo, potencias distintas
N = 64
lado = 8
for i in range(N):
    gx = i % lado
    gy = i // lado
    x = -3.9 + 7.8 * gx / (lado - 1)
    y = -3.9 + 7.8 * gy / (lado - 1)
    bpy.ops.object.light_add(type="AREA", location=(x, y, 4.85))
    L = bpy.context.object
    # potencias muy desiguales: pocas luces fuertes, muchas debiles
    L.data.energy = 40.0 if i % 16 == 0 else 6.0
    L.data.size = 0.35
    L.data.color = (1.0, 0.92 + 0.08 * (i % 3) * 0.5, 0.85)

# una luz principal para que la escena no sea solo practicos
bpy.ops.object.light_add(type="AREA", location=(0, -4.5, 4.6))
L = bpy.context.object
L.data.energy = 1200
L.data.size = 2.0
d = Vector((0, 0, 1.0)) - L.location
L.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -9.2, 2.4))
cam = bpy.context.object
d = Vector((0, 0, 1.0)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 32
esc.camera = cam

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/muchas_luces.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

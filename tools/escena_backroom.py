"""Escena tipo 'backroom' para cazar fireflies: sala cerrada con tiras emisivas
en el techo, suelo brillante, paredes difusas y una fila de esferas claras
('dientes'). Es el caso que revienta la NEE sin MIS y el denoiser que protege el
centro brillante.

    blender -b --factory-startup --python tools/escena_backroom.py -- escenas/backroom.blend
"""
import math
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)


def mat(nombre, color, rough, emi=0.0, metal=0.0):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if emi > 0:
        b.inputs["Emission Color"].default_value = (*color, 1)
        b.inputs["Emission Strength"].default_value = emi
    return m


m_pared = mat("pared", (0.62, 0.58, 0.30), 0.85)      # amarillo backroom
m_suelo = mat("suelo", (0.45, 0.42, 0.38), 0.12)      # brillante: refleja los tubos
m_diente = mat("diente", (0.86, 0.84, 0.78), 0.35, metal=0.0)
m_encia = mat("encia", (0.55, 0.12, 0.14), 0.25)      # glossy: el caso que hace fireflies
m_tubo = mat("tubo", (1.0, 0.98, 0.92), 0.4, emi=18.0)

# sala 8 x 3.2 x 8
W, H, D = 8.0, 3.2, 8.0


def caja(nombre, escala, pos, material, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=pos, rotation=rot)
    o = bpy.context.object
    o.name = nombre
    o.scale = escala
    o.data.materials.append(material)
    return o


caja("suelo", (W, D, 0.1), (0, 0, -0.05), m_suelo)
caja("techo", (W, D, 0.1), (0, 0, H + 0.05), m_pared)
caja("pared_n", (W, 0.1, H), (0, D / 2, H / 2), m_pared)
caja("pared_s", (W, 0.1, H), (0, -D / 2, H / 2), m_pared)
caja("pared_e", (0.1, D, H), (W / 2, 0, H / 2), m_pared)
caja("pared_o", (0.1, D, H), (-W / 2, 0, H / 2), m_pared)

# tiras emisivas pegadas al techo, una fila en el centro
for i in range(5):
    caja("tubo%d" % i, (W * 0.55, 0.25, 0.04),
         (0, -2.4 + i * 1.2, H - 0.03), m_tubo)

# 'dientes': fila de esferas claras sobre una encia glossy
for i in range(6):
    bpy.ops.mesh.primitive_uv_sphere_add(location=(-1.5 + i * 0.6, 1.6, 1.1), radius=0.28,
                                         segments=48, ring_count=24)
    bpy.context.object.data.materials.append(m_diente)
    bpy.ops.object.shade_smooth()

bpy.ops.mesh.primitive_cylinder_add(location=(0.0, 1.6, 0.72), radius=2.2, depth=0.5,
                                    vertices=128)
bpy.context.object.data.materials.append(m_encia)

# un par de esferas metalicas para glossy de verdad
bpy.ops.mesh.primitive_uv_sphere_add(location=(2.2, -2.0, 0.9), radius=0.9,
                                     segments=64, ring_count=32)
m_metal = bpy.data.materials.new("metal")
m_metal.use_nodes = True
bm = m_metal.node_tree.nodes["Principled BSDF"]
bm.inputs["Base Color"].default_value = (0.9, 0.9, 0.9, 1)
bm.inputs["Metallic"].default_value = 1.0
bm.inputs["Roughness"].default_value = 0.08
bpy.context.object.data.materials.append(m_metal)
bpy.ops.object.shade_smooth()

bpy.ops.object.camera_add(location=(2.9, -3.5, 1.75))
cam = bpy.context.object
cam.rotation_euler = (Vector((0.2, 1.0, 1.15)) - cam.location).to_track_quat("-Z", "Y").to_euler()
cam.data.angle = 1.35
bpy.context.scene.camera = cam

w = bpy.data.worlds.new("mundo")
bpy.context.scene.world = w
w.use_nodes = True
fondo = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
fondo.inputs["Color"].default_value = (0.02, 0.02, 0.025, 1)
fondo.inputs["Strength"].default_value = 1.0

bpy.context.scene.render.engine = "CYCLES"
bpy.context.scene.cycles.samples = 256
bpy.context.scene.view_settings.view_transform = "Standard"

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else \
    "/home/diego/Proyectos/blendtrace/escenas/backroom.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

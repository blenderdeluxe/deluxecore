"""Esferas metalicas con rugosidad creciente, para validar GGX/VNDF."""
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


bpy.ops.mesh.primitive_plane_add(size=24, location=(0, 0, 0))
piso = bpy.context.object
piso.data.materials.append(mate("piso", (0.55, 0.55, 0.55), 0.35))

# panel de color detras para que se vea el reflejo
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 4.2, 3))
panel = bpy.context.object
panel.scale = (7, 0.1, 6)
panel.data.materials.append(mate("panel", (0.75, 0.12, 0.08), 0.6))

rugosidades = [0.02, 0.15, 0.3, 0.5, 0.8]
for i, r in enumerate(rugosidades):
    x = (i - 2) * 2.1
    bpy.ops.mesh.primitive_uv_sphere_add(location=(x, 0, 1.0), radius=0.95, segments=64, ring_count=32)
    ob = bpy.context.object
    ob.name = "esfera_%.2f" % r
    color = (0.95, 0.64, 0.35) if i % 2 == 0 else (0.9, 0.9, 0.92)
    ob.data.materials.append(mate("metal_%.2f" % r, color, rough=r, metallic=1.0))
    bpy.ops.object.shade_smooth()

bpy.ops.object.light_add(type="AREA", location=(0, -3.5, 5.5))
luz = bpy.context.object
luz.data.energy = 900
luz.data.size = 3.0
d = Vector((0, 0, 0)) - luz.location
luz.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -8.5, 2.6))
cam = bpy.context.object
d = Vector((0, 0, 1.1)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 40
esc.camera = cam

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/metales.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

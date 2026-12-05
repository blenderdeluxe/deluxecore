"""Esfera de vidrio con objetos detras: prueba de refraccion."""
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene


def mate(nombre, color, rough=0.5, metallic=0.0, transmision=0.0, ior=1.45):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metallic
    if transmision > 0:
        if "Transmission Weight" in b.inputs:
            b.inputs["Transmission Weight"].default_value = transmision
        if "IOR" in b.inputs:
            b.inputs["IOR"].default_value = ior
    return m


bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 0, 0))
bpy.context.object.data.materials.append(mate("piso", (0.22, 0.22, 0.24), 0.55))

# patron de esferas de color al fondo
colores = [(0.9, 0.15, 0.1), (0.95, 0.6, 0.05), (0.15, 0.8, 0.2),
           (0.05, 0.7, 0.8), (0.1, 0.3, 0.95), (0.7, 0.1, 0.8)]
for i, col in enumerate(colores):
    x = -2.5 + i * 1.0
    bpy.ops.mesh.primitive_uv_sphere_add(location=(x, 3.2, 0.55), radius=0.42, segments=32, ring_count=16)
    bpy.context.object.data.materials.append(mate("c%d" % i, col, 0.4))
    bpy.ops.object.shade_smooth()

# esfera de vidrio lisa
bpy.ops.mesh.primitive_uv_sphere_add(location=(-1.15, 0.4, 0.95), radius=0.75, segments=96, ring_count=48)
v = bpy.context.object
v.data.materials.append(mate("vidrio", (1.0, 1.0, 1.0), 0.02, 0.0, transmision=1.0, ior=1.45))
bpy.ops.object.shade_smooth()

# esfera de vidrio esmerilado (misma refraccion, rugosidad alta)
bpy.ops.mesh.primitive_uv_sphere_add(location=(1.15, 0.4, 0.95), radius=0.75, segments=96, ring_count=48)
v2 = bpy.context.object
v2.data.materials.append(mate("vidrio_rugoso", (1.0, 1.0, 1.0), 0.35, 0.0, transmision=1.0, ior=1.45))
bpy.ops.object.shade_smooth()

# luz
bpy.ops.object.light_add(type="AREA", location=(-3.5, -4.5, 5.0))
L = bpy.context.object
L.data.energy = 500
L.data.size = 4.0
d = Vector((0, 0, 1.0)) - L.location
L.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -5.2, 1.15))
cam = bpy.context.object
d = Vector((0, 0.4, 0.75)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 55
esc.camera = cam
esc.world = bpy.data.worlds.new("mundo")
esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs[0].default_value = (0.03, 0.03, 0.035, 1)

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/vidrio.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

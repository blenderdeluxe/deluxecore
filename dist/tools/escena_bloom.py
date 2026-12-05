"""Esfera emisiva brillante: prueba de glare/bloom."""
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)


def mate(nombre, color, rough=0.5, emision=0.0):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    if emision > 0:
        b.inputs["Emission Color"].default_value = (*color, 1)
        b.inputs["Emission Strength"].default_value = emision
    return m


bpy.ops.mesh.primitive_plane_add(size=40, location=(0, 0, 0))
bpy.context.object.data.materials.append(mate("piso", (0.18, 0.18, 0.2), 0.4))

# esfera emisiva (la fuente que debe halar)
bpy.ops.mesh.primitive_uv_sphere_add(location=(1.6, 1.2, 1.2), radius=0.55, segments=48, ring_count=24)
bpy.context.object.data.materials.append(mate("emisor", (1.0, 0.55, 0.15), 0.3, emision=80.0))
bpy.ops.object.shade_smooth()

# esfera difusa para ver el contraste
bpy.ops.mesh.primitive_uv_sphere_add(location=(-1.4, 0.2, 1.1), radius=1.1, segments=64, ring_count=32)
bpy.context.object.data.materials.append(mate("mate", (0.75, 0.75, 0.78), 0.6))
bpy.ops.object.shade_smooth()

bpy.ops.object.light_add(type="AREA", location=(-2.5, -3.5, 4.0))
L = bpy.context.object
L.data.energy = 120
L.data.size = 3.0
d = Vector((0, 0, 1)) - L.location
L.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -7.0, 2.4))
cam = bpy.context.object
d = Vector((0, 0.4, 1.0)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 55
bpy.context.scene.camera = cam

bpy.context.scene.world = bpy.data.worlds.new("mundo")
bpy.context.scene.world.use_nodes = True
bpy.context.scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.01, 0.01, 0.012, 1)

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/bloom.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

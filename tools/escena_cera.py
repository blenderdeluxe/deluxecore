"""Esfera de cera con luz por detras: prueba de SSS / transmision difusa."""
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"


def mate(nombre, color, rough=0.5, metallic=0.0, sss=0.0, radio=0.4):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metallic
    if sss > 0:
        if "Subsurface Weight" in b.inputs:
            b.inputs["Subsurface Weight"].default_value = sss
        if "Subsurface Radius" in b.inputs:
            b.inputs["Subsurface Radius"].default_value = (radio, radio, radio)
        if "Subsurface Scale" in b.inputs:
            b.inputs["Subsurface Scale"].default_value = radio
    return m


bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 0, 0))
bpy.context.object.data.materials.append(mate("piso", (0.25, 0.24, 0.23), 0.6))

# esfera de cera
bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 1.4), radius=1.1, segments=64, ring_count=32)
e = bpy.context.object
e.data.materials.append(mate("cera", (0.95, 0.75, 0.55), 0.35, 0.0, sss=1.0, radio=0.35))
bpy.ops.object.shade_smooth()

# luz detras de la esfera, apuntando a la camara
bpy.ops.object.light_add(type="AREA", location=(0, 2.2, 1.6))
L = bpy.context.object
L.data.energy = 600
L.data.size = 1.2
d = Vector((0, -2, 1.5)) - L.location
L.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

# relleno suave delante
bpy.ops.object.light_add(type="AREA", location=(-3.5, -4.0, 4.0))
L2 = bpy.context.object
L2.data.energy = 120
L2.data.size = 3.0

bpy.ops.object.camera_add(location=(0, -7.5, 1.7))
cam = bpy.context.object
d = Vector((0, 0, 1.4)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 50
esc.camera = cam
esc.world = bpy.data.worlds.new("mundo")
esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs[0].default_value = (0.02, 0.02, 0.025, 1)

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/cera.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

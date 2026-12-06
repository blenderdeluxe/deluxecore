"""Esfera de pocos poligonos bajo una luz de area: sirve para ver la banda
oscura del terminador (el borde donde la normal de sombreado se separa de la
geometrica) y comprobarla contra Cycles.

    blender -b --factory-startup --python tools/escena_terminador.py -- escenas/terminador.blend
"""
import math
import sys

import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"
destino = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "escenas/terminador.blend"

m = bpy.data.materials.new("Gris")
m.use_nodes = True
b = m.node_tree.nodes["Principled BSDF"]
b.inputs["Base Color"].default_value = (0.7, 0.7, 0.72, 1)
b.inputs["Roughness"].default_value = 0.55

# esfera de 16 segmentos y 8 anillos: el terminador se ve a simple vista
bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 1.0), radius=1.0,
                                     segments=10, ring_count=5)
sph = bpy.context.object
sph.data.materials.append(m)
bpy.ops.object.shade_smooth()

bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, 0))
bpy.context.object.data.materials.append(m)

datos = bpy.data.lights.new("area", type="AREA")
datos.shape = "SQUARE"
datos.size = 1.0
datos.energy = 300
luz = bpy.data.objects.new("area", datos)
esc.collection.objects.link(luz)
luz.location = (1.8, -2.4, 2.6)
luz.rotation_euler = (math.radians(55), 0, math.radians(38))

bpy.ops.object.camera_add(location=(0.0, -4.2, 1.35))
cam = bpy.context.object
cam.rotation_euler = (math.radians(88), 0.0, 0.0)
cam.data.lens = 60
esc.camera = cam

esc.world = bpy.data.worlds.new("mundo")
esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs[0].default_value = (0.02, 0.02, 0.02, 1)
esc.render.resolution_x = 640
esc.render.resolution_y = 640
esc.cycles.samples = 256

bpy.ops.wm.save_as_mainfile(filepath=destino)
print("escena guardada:", destino)

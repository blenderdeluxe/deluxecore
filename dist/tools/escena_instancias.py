"""200 copias de la misma malla: prueba de instancing."""
import math
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)

m = bpy.data.materials.new("cubos")
m.use_nodes = True
b = m.node_tree.nodes["Principled BSDF"]
b.inputs["Base Color"].default_value = (0.2, 0.55, 0.85, 1)
b.inputs["Roughness"].default_value = 0.35

base = bpy.data.meshes.new("cubo")
bpy.ops.mesh.primitive_cube_add(size=0.35)
cubo = bpy.context.object
cubo.data.materials.append(m)
mesh_compartida = cubo.data
cubo.location = (0, 0, 0.2)

N = 200
for i in range(N):
    ob = bpy.data.objects.new("copia_%03d" % i, mesh_compartida)
    ang = i * 0.37
    radio = 1.2 + 2.6 * math.sqrt(i / N) * 2.2
    ob.location = (math.cos(ang) * radio, math.sin(ang) * radio, 0.2 + 0.1 * (i % 5))
    ob.rotation_euler = (0.0, 0.0, ang * 1.7)
    bpy.context.collection.objects.link(ob)

bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 0, 0))
mp = bpy.data.materials.new("piso")
mp.use_nodes = True
mp.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.35, 0.34, 0.33, 1)
bpy.context.object.data.materials.append(mp)

bpy.ops.object.light_add(type="AREA", location=(-4.0, -5.0, 8.0))
L = bpy.context.object
L.data.energy = 1600
L.data.size = 5.0
d = Vector((0, 0, 0)) - L.location
L.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -9.5, 4.6))
cam = bpy.context.object
d = Vector((0, 0, 0.4)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 45
bpy.context.scene.camera = cam

bpy.context.scene.world = bpy.data.worlds.new("mundo")
bpy.context.scene.world.use_nodes = True
bpy.context.scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.03, 0.03, 0.04, 1)

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/instancias.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida, "objetos:", N + 2)

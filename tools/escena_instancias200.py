"""Escena de instancing para medir la linea base de TLAS/BLAS.

Una sola malla pesada (icosphere subdiv 4 = 5.120 tris) repetida en 200 objetos
con transformaciones distintas. El .btr guarda UNA malla + 200 matrices; el
motor actual expande las 200 copias al cargar (1.024.000 tris), que es lo que
TLAS/BLAS tiene que evitar.

    blender -b --python tools/escena_instancias200.py -- /tmp/inst200.blend
"""
import math
import random
import sys

import bpy
from mathutils import Euler, Vector

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/tmp/inst200.blend"
bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
random.seed(7)

bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=4, radius=0.25)
base = bpy.context.object
base.name = "Proto"
mat = bpy.data.materials.new("M")
mat.use_nodes = True
mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.45
base.data.materials.append(mat)

# 200 copias con la MISMA malla (instancing real: data enlazada)
for i in range(199):
    ob = base.copy()          # comparte data
    ob.name = "Inst_%03d" % i
    esc.collection.objects.link(ob)
    a = random.uniform(0, 2 * math.pi)
    r = 0.9 + 0.55 * random.random()
    ob.location = (r * math.cos(a), r * math.sin(a), random.uniform(-0.15, 0.15))
    ob.rotation_euler = Euler((random.random() * 3, random.random() * 3, random.random() * 3))
    ob.scale = (random.uniform(0.6, 1.4),) * 3

bpy.ops.object.camera_add(location=(0, -4.2, 1.5))
cam = bpy.context.object
cam.rotation_euler = (Vector((0, 0, 0.1)) - cam.location).to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 40
esc.camera = cam
esc.render.resolution_x = 480
esc.render.resolution_y = 270
if esc.world is None:
    esc.world = bpy.data.worlds.new("Mundo")
    esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 1.2

print("MALLAS UNICAS:", len(bpy.data.meshes), "OBJETOS:", len(esc.objects),
      "TRIS/MALLA:", len(base.data.polygons))
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("ESCENA", salida)

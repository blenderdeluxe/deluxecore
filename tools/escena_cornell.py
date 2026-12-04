"""Cornell box clasica para probar el motor."""
import math
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"


def caja(nombre, centro, tam, material):
    bpy.ops.mesh.primitive_cube_add(size=1, location=centro)
    ob = bpy.context.object
    ob.name = nombre
    ob.scale = tam
    ob.data.materials.append(material)
    return ob


def mate(nombre, color, rough=0.6):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    return m


blanco = mate("Blanco", (0.75, 0.75, 0.75))
rojo = mate("Rojo", (0.75, 0.06, 0.06))
verde = mate("Verde", (0.06, 0.6, 0.08))
gris = mate("Gris", (0.55, 0.55, 0.55), 0.25)

# caja de 6 x 6 x 6, abierta al frente (-Y)
caja("piso", (0, 1, -0.05), (6, 6, 0.1), blanco)
caja("techo", (0, 1, 6.05), (6, 6, 0.1), blanco)
caja("izq", (-3.05, 1, 3), (0.1, 6, 6), rojo)
caja("der", (3.05, 1, 3), (0.1, 6, 6), verde)
caja("fondo", (0, 4.05, 3), (6, 0.1, 6), blanco)

bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 1, 1.2), radius=1.2, segments=64, ring_count=32)
esf = bpy.context.object
esf.data.materials.append(gris)
bpy.ops.object.shade_smooth()

bpy.ops.object.light_add(type="AREA", location=(0, 1, 5.85))
luz = bpy.context.object
luz.data.energy = 320
luz.data.size = 2.2
d = Vector((0, 1, 0)) - luz.location
luz.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -5.6, 2.6))
cam = bpy.context.object
d = Vector((0, 1.2, 2.4)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 32
esc.camera = cam

esc.render.resolution_x = 640
esc.render.resolution_y = 480
esc.cycles.samples = 128
esc.render.filepath = "/home/diego/Proyectos/blendtrace/escenas/cornell_cycles.png"
esc.render.image_settings.file_format = "PNG"

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/cornell.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

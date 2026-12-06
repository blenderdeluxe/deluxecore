"""Caja cerrada con una ventana al cielo y un sol chico en el HDRI: mide cuanto
resuelve la CDF del entorno (64x32 contra 256x128) un sol de ~1 grado.

    blender -b --factory-startup --python tools/escena_sol.py -- escenas/sol.blend
"""
import math
import sys

import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"
destino = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "escenas/sol.blend"


def caja(nombre, centro, tam, material=None):
    bpy.ops.mesh.primitive_cube_add(size=1, location=centro)
    ob = bpy.context.object
    ob.name = nombre
    ob.scale = tam
    if material:
        ob.data.materials.append(material)
    return ob


m = bpy.data.materials.new("Gris")
m.use_nodes = True
b = m.node_tree.nodes["Principled BSDF"]
b.inputs["Base Color"].default_value = (0.72, 0.72, 0.70, 1)
b.inputs["Roughness"].default_value = 0.55

# habitacion de 4x4x3 con un hueco en el techo (dos losas y un vano central)
caja("piso", (0, 0, -0.05), (4, 4, 0.1), m)
caja("techo_a", (-1.6, 0, 3.05), (0.8, 4, 0.1), m)
caja("techo_b", (1.6, 0, 3.05), (0.8, 4, 0.1), m)
caja("techo_c", (0, -1.7, 3.05), (2.4, 0.6, 0.1), m)
caja("techo_d", (0, 1.7, 3.05), (2.4, 0.6, 0.1), m)
caja("izq", (-2.05, 0, 1.5), (0.1, 4, 3), m)
caja("der", (2.05, 0, 1.5), (0.1, 4, 3), m)
caja("fondo", (0, 2.05, 1.5), (4, 0.1, 3), m)
caja("frente", (0, -2.05, 1.5), (4, 0.1, 3), m)

bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0.6, 0.75), radius=0.75,
                                     segments=48, ring_count=24)
bpy.context.object.data.materials.append(m)

bpy.ops.object.camera_add(location=(0.0, -1.5, 1.35))
cam = bpy.context.object
cam.rotation_euler = (math.radians(80), 0.0, 0.0)
cam.data.lens = 28
esc.camera = cam

esc.world = bpy.data.worlds.new("mundo")
esc.world.use_nodes = True
nt = esc.world.node_tree
fondo = nt.nodes["Background"]
tex = nt.nodes.new("ShaderNodeTexEnvironment")
tex.image = bpy.data.images.load("/tmp/sol.hdr")
tex.image.colorspace_settings.name = "Linear Rec.709"
nt.links.new(tex.outputs["Color"], fondo.inputs["Color"])
fondo.inputs["Strength"].default_value = 1.0

esc.render.resolution_x = 640
esc.render.resolution_y = 480
esc.cycles.samples = 256

bpy.ops.wm.save_as_mainfile(filepath=destino)
print("escena guardada:", destino)

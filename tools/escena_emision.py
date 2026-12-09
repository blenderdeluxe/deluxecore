"""Escena con emisivos de malla (para el instrumento del MIS).

Un piso, dos cajas glossy y una tira emisiva arriba. La emision va en el
material (Emission), no en un objeto Light: asi el exportador la convierte en
luces tipo 3 y se puede medir el reparto NEE / BSDF.

    blender -b --python tools/escena_emision.py -- /tmp/emision.blend
"""
import sys

import bpy
from mathutils import Vector

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/tmp/emision.blend"

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene


def caja(nombre, loc, escala, mat):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=loc)
    ob = bpy.context.object
    ob.name = nombre
    ob.scale = escala
    ob.data.materials.append(mat)
    return ob


# Piso claro y difuso
piso = bpy.data.materials.new("Piso")
piso.use_nodes = True
piso.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.6, 0.6, 0.6, 1)
piso.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.6

# Caja glossy (la que refleja el emisor)
glossy = bpy.data.materials.new("Glossy")
glossy.use_nodes = True
gb = glossy.node_tree.nodes["Principled BSDF"]
gb.inputs["Base Color"].default_value = (0.85, 0.85, 0.9, 1)
gb.inputs["Metallic"].default_value = 1.0
gb.inputs["Roughness"].default_value = 0.12

# Emisor: material con Emission pura
emisor = bpy.data.materials.new("Emisor")
emisor.use_nodes = True
nt = emisor.node_tree
nt.nodes.clear()
sal = nt.nodes.new("ShaderNodeOutputMaterial")
em = nt.nodes.new("ShaderNodeEmission")
em.inputs["Color"].default_value = (1.0, 0.95, 0.85, 1)
em.inputs["Strength"].default_value = 18.0
nt.links.new(em.outputs["Emission"], sal.inputs["Surface"])

bpy.ops.mesh.primitive_plane_add(size=12.0, location=(0, 0, 0))
bpy.context.object.data.materials.append(piso)
caja("Caja", (0.9, 0.6, 0.75), (1.2, 1.2, 1.5), glossy)

bpy.ops.mesh.primitive_plane_add(size=2.4, location=(0.2, 0.4, 2.6),
                                 rotation=(3.14159265, 0.0, 0.0))
bpy.context.object.name = "Tira"
bpy.context.object.data.materials.append(emisor)

bpy.ops.object.light_add(type="AREA", location=(3.0, -3.0, 3.0))
luz = bpy.context.object
luz.data.energy = 30.0
luz.data.size = 1.0

bpy.ops.object.camera_add(location=(0.0, -4.5, 1.7))
cam = bpy.context.object
cam.rotation_euler = (Vector((0.2, 0.3, 0.9)) - cam.location).to_track_quat("-Z", "Y").to_euler()
esc.camera = cam
esc.render.resolution_x = 320
esc.render.resolution_y = 180
esc.render.engine = "CYCLES"
esc.cycles.samples = 64
esc.world = bpy.data.worlds.new("Mundo")
esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.05

bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("ESCENA", salida)

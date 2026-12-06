"""Plano calado con textura RGBA (alpha cutout) e luz detras, para comprobar
que los rayos y las sombras atraviesan los texeles transparentes.

    blender -b --factory-startup --python tools/escena_calado.py -- escenas/calado.blend
"""
import math
import sys

import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"
destino = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "escenas/calado.blend"

# material con la textura en Base Color y Alpha
mat = bpy.data.materials.new("Calado")
mat.use_nodes = True
nt = mat.node_tree
bsdf = nt.nodes["Principled BSDF"]
tex = nt.nodes.new("ShaderNodeTexImage")
tex.image = bpy.data.images.load("/tmp/calado.png")
tex.image.colorspace_settings.name = "sRGB"
nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
bsdf.inputs["Roughness"].default_value = 0.6

suelo_mat = bpy.data.materials.new("Suelo")
suelo_mat.use_nodes = True
sb = suelo_mat.node_tree.nodes["Principled BSDF"]
sb.inputs["Base Color"].default_value = (0.7, 0.7, 0.7, 1)
sb.inputs["Roughness"].default_value = 0.6

bpy.ops.mesh.primitive_plane_add(size=24, location=(0, 0, 0))
bpy.context.object.data.materials.append(suelo_mat)

# plano vertical calado, mirando a la camara
bpy.ops.mesh.primitive_plane_add(size=3.0, location=(0, 0.6, 1.5),
                                 rotation=(math.radians(90), 0, 0))
bpy.context.object.data.materials.append(mat)

# luz de area DETRAS del plano: solo se ve por los agujeros
datos = bpy.data.lights.new("detras", type="AREA")
datos.shape = "SQUARE"
datos.size = 2.0
datos.energy = 900
luz = bpy.data.objects.new("detras", datos)
esc.collection.objects.link(luz)
luz.location = (0, 2.2, 2.0)
luz.rotation_euler = (math.radians(-70), 0, 0)

# segunda luz delante, tenue, para ver el plano
datos2 = bpy.data.lights.new("delante", type="AREA")
datos2.size = 2.0
datos2.energy = 60
luz2 = bpy.data.objects.new("delante", datos2)
esc.collection.objects.link(luz2)
luz2.location = (0, -3.0, 2.4)
luz2.rotation_euler = (math.radians(55), 0, 0)

bpy.ops.object.camera_add(location=(0, -5.0, 1.6))
cam = bpy.context.object
cam.rotation_euler = (math.radians(85), 0.0, 0.0)
cam.data.lens = 50
esc.camera = cam

esc.world = bpy.data.worlds.new("mundo")
esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs[0].default_value = (0.01, 0.01, 0.012, 1)
esc.render.resolution_x = 640
esc.render.resolution_y = 480
esc.cycles.samples = 256

bpy.ops.wm.save_as_mainfile(filepath=destino)
print("escena guardada:", destino)

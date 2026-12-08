"""Coordenadas por objeto: dos cubos que comparten material.

    blender -b --python tools/escena_coords_objeto.py -- <modo> <salida.blend>

modo = generated | object. El degradado va de negro (u=0) a blanco (u=1) segun
la coordenada, asi que con la correccion cada cubo muestra el degradado completo
y no un trozo del degradado comun.
"""
import sys

import bpy
from mathutils import Vector

modo = sys.argv[-2] if sys.argv[-1].endswith(".blend") else "generated"
salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/tmp/coords.blend"

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"

mat = bpy.data.materials.new("Compartido")
mat.use_nodes = True
nt = mat.node_tree
b = nt.nodes["Principled BSDF"]
b.inputs["Roughness"].default_value = 0.7
coord = nt.nodes.new("ShaderNodeTexCoord")
sep = nt.nodes.new("ShaderNodeSeparateXYZ")
ramp = nt.nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements[0].color = (0.02, 0.02, 0.02, 1)
ramp.color_ramp.elements[1].color = (0.95, 0.95, 0.95, 1)
nt.links.new(coord.outputs["Generated" if modo == "generated" else "Object"], sep.inputs["Vector"])
nt.links.new(sep.outputs["X"], ramp.inputs["Fac"])
if modo.endswith("_emi"):
    # sin luz: la imagen muestra directamente la coordenada (prueba exacta)
    emi = nt.nodes.new("ShaderNodeEmission")
    emi.inputs["Strength"].default_value = 1.0
    nt.links.new(ramp.outputs["Color"], emi.inputs["Color"])
    sal = nt.nodes["Material Output"]
    nt.links.new(emi.outputs["Emission"], sal.inputs["Surface"])
else:
    nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])

for i, x in enumerate((-1.6, 1.6)):
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(x, 0, 1.0))
    ob = bpy.context.object
    ob.name = "Cubo%d" % i
    ob.rotation_euler = (0, 0, 0.35 if i else 0.0)   # uno rotado: Object debe seguir funcionando
    ob.data.materials.append(mat)

plano = modo.endswith("_flat")
if not plano:
    bpy.ops.object.light_add(type="AREA", location=(0, -3.5, 7))
if not plano:
    luz = bpy.context.object
    luz.data.energy = 260
    luz.data.size = 8
    d = Vector((0, 0, 1)) - luz.location
    luz.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -9, 2.0))
cam = bpy.context.object
d = Vector((0, 0, 1)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.type = "ORTHO"
cam.data.ortho_scale = 7.5
esc.camera = cam
esc.render.resolution_x = 640
esc.render.resolution_y = 320
esc.cycles.samples = 48
if esc.world is None:
    esc.world = bpy.data.worlds.new("Mundo")
    esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 2.0 if plano else 0.05

bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("ESCENA", modo, salida)

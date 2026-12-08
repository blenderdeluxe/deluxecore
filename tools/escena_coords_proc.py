"""Coordenadas por objeto con cadena procedural REAL (la que ejecuta la GPU).

Dos cubos iguales, separados, SIN rotar, con el mismo material:
TexCoord(Object) -> Mapping -> Noise -> ColorRamp -> Base Color.

Si la coordenada es por objeto, los dos cubos muestran el MISMO patron (la
correlacion entre sus parches es alta). Si se resuelve con la posicion en mundo
o con la caja comun del material, cada cubo cae en una zona distinta del ruido y
la correlacion se va a cero.
"""
import sys

import bpy
from mathutils import Vector

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/tmp/coords_proc.blend"

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene

mat = bpy.data.materials.new("Proc")
mat.use_nodes = True
nt = mat.node_tree
b = nt.nodes["Principled BSDF"]
b.inputs["Roughness"].default_value = 1.0
b.inputs["Metallic"].default_value = 0.0

coord = nt.nodes.new("ShaderNodeTexCoord")
mp = nt.nodes.new("ShaderNodeMapping")
noise = nt.nodes.new("ShaderNodeTexNoise")
noise.inputs["Scale"].default_value = 4.0
noise.inputs["Detail"].default_value = 2.0
ramp = nt.nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements[0].color = (0.02, 0.02, 0.02, 1)
ramp.color_ramp.elements[1].color = (0.95, 0.95, 0.95, 1)
nt.links.new(coord.outputs["Object"], mp.inputs["Vector"])
nt.links.new(mp.outputs["Vector"], noise.inputs["Vector"])
nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])

for i, x in enumerate((-1.6, 1.6)):
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(x, 0, 1.0))
    ob = bpy.context.object
    ob.name = "Cubo%d" % i
    ob.data.materials.append(mat)

bpy.ops.object.camera_add(location=(0, -40, 1.0))
cam = bpy.context.object
d = Vector((0, 0, 1)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.type = "ORTHO"
cam.data.lens = 200.0   # casi ortografico: los dos cubos se ven igual
esc.camera = cam
esc.render.resolution_x = 640
esc.render.resolution_y = 320
esc.cycles.samples = 16
if esc.world is None:
    esc.world = bpy.data.worlds.new("Mundo")
    esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 2.0

bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("ESCENA", salida)

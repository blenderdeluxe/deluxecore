"""Bump por VM (BTRH): plano con Noise -> Bump -> Normal.

    blender -b --python tools/escena_vm_bump.py -- /tmp/bump.blend
"""
import sys

import bpy
from mathutils import Vector

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/tmp/bump.blend"
bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene

mat = bpy.data.materials.new("VMB")
mat.use_nodes = True
nt = mat.node_tree
b = nt.nodes["Principled BSDF"]
b.inputs["Base Color"].default_value = (0.6, 0.6, 0.6, 1)
b.inputs["Roughness"].default_value = 0.7

coord = nt.nodes.new("ShaderNodeTexCoord")
ruido = nt.nodes.new("ShaderNodeTexNoise")
ruido.inputs["Scale"].default_value = 8.0
ruido.inputs["Detail"].default_value = 4.0
bump = nt.nodes.new("ShaderNodeBump")
bump.inputs["Strength"].default_value = 0.6
bump.inputs["Distance"].default_value = 0.05
nt.links.new(coord.outputs["Object"], ruido.inputs["Vector"])
nt.links.new(ruido.outputs["Fac"], bump.inputs["Height"])
nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])

bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0, 0, 0))
bpy.context.object.data.materials.append(mat)

# luz de area baja y rasante para que el relieve se note
bpy.ops.object.light_add(type="AREA", location=(-2.5, -1.0, 0.6))
luz = bpy.context.object
luz.data.energy = 400.0
luz.data.size = 2.0
d = Vector((0, 0, 0)) - luz.location
luz.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -3.2, 1.6))
cam = bpy.context.object
d = Vector((0, 0, 0.2)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 50.0
esc.camera = cam
esc.render.resolution_x = 400
esc.render.resolution_y = 300
if esc.world is None:
    esc.world = bpy.data.worlds.new("Mundo")
    esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.15

bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("ESCENA", salida)

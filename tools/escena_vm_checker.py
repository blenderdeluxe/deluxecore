"""VM de nodos: Checker -> ColorRamp -> Base Color, sin hornear.

    blender -b --python tools/escena_vm_checker.py -- /tmp/vm.blend
"""
import sys

import bpy
from mathutils import Vector

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/tmp/vm.blend"

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene

mat = bpy.data.materials.new("VM")
mat.use_nodes = True
nt = mat.node_tree
b = nt.nodes["Principled BSDF"]
b.inputs["Roughness"].default_value = 1.0
b.inputs["Metallic"].default_value = 0.0

coord = nt.nodes.new("ShaderNodeTexCoord")
chk = nt.nodes.new("ShaderNodeTexChecker")
chk.inputs["Scale"].default_value = 3.0
chk.inputs["Color1"].default_value = (0.05, 0.05, 0.05, 1)
chk.inputs["Color2"].default_value = (0.9, 0.9, 0.9, 1)
ramp = nt.nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements[0].color = (0.02, 0.1, 0.6, 1)
ramp.color_ramp.elements[1].color = (1.0, 0.45, 0.05, 1)
nt.links.new(coord.outputs["Object"], chk.inputs["Vector"])
nt.links.new(chk.outputs["Fac"], ramp.inputs["Fac"])
nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])

bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0, 0, 0))
ob = bpy.context.object
ob.name = "PlanoVM"
ob.rotation_euler = (1.5707963, 0, 0)
ob.data.materials.append(mat)

bpy.ops.object.camera_add(location=(0, -30, 0))
cam = bpy.context.object
d = Vector((0, 0, 0)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 160.0
esc.camera = cam
esc.render.resolution_x = 480
esc.render.resolution_y = 480
esc.cycles.samples = 16
if esc.world is None:
    esc.world = bpy.data.worlds.new("Mundo")
    esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 2.0

bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("ESCENA", salida)

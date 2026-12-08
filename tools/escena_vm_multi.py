"""Noise multifractal (antiguo Musgrave) por la VM.

    blender -b --python tools/escena_vm_multi.py -- /tmp/vmm.blend
"""
import sys

import bpy
from mathutils import Vector

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/tmp/vmm.blend"
bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene

mat = bpy.data.materials.new("VMM")
mat.use_nodes = True
nt = mat.node_tree
b = nt.nodes["Principled BSDF"]
b.inputs["Roughness"].default_value = 1.0

coord = nt.nodes.new("ShaderNodeTexCoord")
ruido = nt.nodes.new("ShaderNodeTexNoise")
ruido.noise_type = "MULTIFRACTAL"
ruido.inputs["Scale"].default_value = 3.0
ruido.inputs["Detail"].default_value = 6.0
ramp = nt.nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements[0].color = (0.02, 0.05, 0.3, 1)
ramp.color_ramp.elements[1].color = (0.95, 0.8, 0.25, 1)
nt.links.new(coord.outputs["Object"], ruido.inputs["Vector"])
nt.links.new(ruido.outputs["Fac"], ramp.inputs["Fac"])
nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])

bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0, 0, 0))
ob = bpy.context.object
ob.rotation_euler = (1.5707963, 0, 0)
ob.data.materials.append(mat)

bpy.ops.object.camera_add(location=(0, -8, 0))
cam = bpy.context.object
d = Vector((0, 0, 0)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 55.0
esc.camera = cam
esc.render.resolution_x = 400
esc.render.resolution_y = 400
if esc.world is None:
    esc.world = bpy.data.worlds.new("Mundo")
    esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 2.0

bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("ESCENA", salida)

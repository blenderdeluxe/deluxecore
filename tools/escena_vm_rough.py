"""VM2 (BTRG): Roughness desde un Noise -> MapRange, con Checker en Base Color.

    blender -b --python tools/escena_vm_rough.py -- /tmp/vmr.blend
"""
import sys

import bpy
from mathutils import Vector

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/tmp/vmr.blend"

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene

mat = bpy.data.materials.new("VMR")
mat.use_nodes = True
nt = mat.node_tree
b = nt.nodes["Principled BSDF"]
b.inputs["Metallic"].default_value = 0.0

coord = nt.nodes.new("ShaderNodeTexCoord")
chk = nt.nodes.new("ShaderNodeTexChecker")
chk.inputs["Scale"].default_value = 2.0
nt.links.new(coord.outputs["Object"], chk.inputs["Vector"])
nt.links.new(chk.outputs["Color"], b.inputs["Base Color"])

# Roughness: Noise -> MapRange 0..1 -> 0.05..0.55
ruido = nt.nodes.new("ShaderNodeTexNoise")
ruido.inputs["Scale"].default_value = 6.0
ruido.inputs["Detail"].default_value = 2.0
mr = nt.nodes.new("ShaderNodeMapRange")
mr.inputs["From Min"].default_value = 0.0
mr.inputs["From Max"].default_value = 1.0
mr.inputs["To Min"].default_value = 0.05
mr.inputs["To Max"].default_value = 0.55
nt.links.new(coord.outputs["Object"], ruido.inputs["Vector"])
nt.links.new(ruido.outputs["Fac"], mr.inputs["Value"])
nt.links.new(mr.outputs["Result"], b.inputs["Roughness"])

bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0, 0, 0))
ob = bpy.context.object
ob.rotation_euler = (1.5707963, 0, 0)
ob.data.materials.append(mat)

# Dos luces de area para que el brillo especular se vea (con un mundo uniforme
# la rugosidad no cambiaria nada).
for i, x in enumerate((-1.6, 1.6)):
    bpy.ops.object.light_add(type="AREA", location=(x, -3.5, 1.4))
    luz = bpy.context.object
    luz.data.energy = 220
    luz.data.size = 1.2
    d2 = Vector((x, 0.0, 0.0)) - luz.location
    luz.rotation_euler = d2.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -9, 0))
cam = bpy.context.object
d = Vector((0, 0, 0)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 55.0
esc.camera = cam
esc.render.resolution_x = 480
esc.render.resolution_y = 360
esc.cycles.samples = 32
if esc.world is None:
    esc.world = bpy.data.worlds.new("Mundo")
    esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.15

bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("ESCENA", salida)

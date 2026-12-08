"""VM extendida: Voronoi->MapRange->Ramp y Wave->Ramp->Mix(Gradient).

    blender -b --python tools/escena_vm_nodos.py -- /tmp/vmn.blend
"""
import sys

import bpy
from mathutils import Vector

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/tmp/vmn.blend"

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene


def _base(nombre):
    mat = bpy.data.materials.new(nombre)
    mat.use_nodes = True
    nt = mat.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = 1.0
    b.inputs["Metallic"].default_value = 0.0
    return mat, nt, b


# --- material A: Voronoi -> MapRange -> ColorRamp -------------------------
matA, ntA, bA = _base("VMA")
coord = ntA.nodes.new("ShaderNodeTexCoord")
vor = ntA.nodes.new("ShaderNodeTexVoronoi")
vor.inputs["Scale"].default_value = 2.5
mr = ntA.nodes.new("ShaderNodeMapRange")
mr.inputs["From Min"].default_value = 0.0
mr.inputs["From Max"].default_value = 0.7
rampA = ntA.nodes.new("ShaderNodeValToRGB")
rampA.color_ramp.elements[0].color = (0.02, 0.05, 0.35, 1)
rampA.color_ramp.elements[1].color = (0.95, 0.75, 0.1, 1)
ntA.links.new(coord.outputs["Object"], vor.inputs["Vector"])
ntA.links.new(vor.outputs["Distance"], mr.inputs["Value"])
ntA.links.new(mr.outputs["Result"], rampA.inputs["Fac"])
ntA.links.new(rampA.outputs["Color"], bA.inputs["Base Color"])

# --- material B: Wave -> Ramp, mezclado con Gradient radial ----------------
matB, ntB, bB = _base("VMB")
coordB = ntB.nodes.new("ShaderNodeTexCoord")
mapB = ntB.nodes.new("ShaderNodeMapping")
mapB.inputs["Scale"].default_value = (0.5, 0.5, 0.5)
mapB.inputs["Location"].default_value = (0.0, 0.0, 0.0)
onda = ntB.nodes.new("ShaderNodeTexWave")
onda.wave_type = "BANDS"
onda.inputs["Scale"].default_value = 4.0
rampB = ntB.nodes.new("ShaderNodeValToRGB")
rampB.color_ramp.elements[0].color = (0.05, 0.35, 0.15, 1)
rampB.color_ramp.elements[1].color = (0.9, 0.95, 0.9, 1)
grad = ntB.nodes.new("ShaderNodeTexGradient")
grad.gradient_type = "RADIAL"
mezcla = ntB.nodes.new("ShaderNodeMix")
mezcla.data_type = "RGBA"
mezcla.blend_type = "MULTIPLY"
def _sock(nodo, ident, nombre=None):
    for e in nodo.inputs:
        if e.identifier == ident:
            return e
    raise KeyError(ident)


_sock(mezcla, "Factor_Float", "Factor").default_value = 0.65
ntB.links.new(coordB.outputs["Object"], mapB.inputs["Vector"])
ntB.links.new(mapB.outputs["Vector"], onda.inputs["Vector"])
ntB.links.new(onda.outputs["Fac"], rampB.inputs["Fac"])
ntB.links.new(mapB.outputs["Vector"], grad.inputs["Vector"])
ntB.links.new(rampB.outputs["Color"], _sock(mezcla, "A_Color", "A"))
ntB.links.new(grad.outputs["Color"], _sock(mezcla, "B_Color", "B"))
salida_mezcla = next(o for o in mezcla.outputs if o.identifier in ("Result_Color", "Result"))
ntB.links.new(salida_mezcla, bB.inputs["Base Color"])

# --- material C: Brick -> Bright/Contrast -> Gamma -------------------------
matC, ntC, bC = _base("VMC")
coordC = ntC.nodes.new("ShaderNodeTexCoord")
lad = ntC.nodes.new("ShaderNodeTexBrick")
lad.inputs["Scale"].default_value = 6.0
lad.inputs["Mortar Size"].default_value = 0.03
bc = ntC.nodes.new("ShaderNodeBrightContrast")
bc.inputs["Contrast"].default_value = 0.35
gm = ntC.nodes.new("ShaderNodeGamma")
gm.inputs["Gamma"].default_value = 1.6
ntC.links.new(coordC.outputs["Object"], lad.inputs["Vector"])
ntC.links.new(lad.outputs["Color"], bc.inputs["Color"])
ntC.links.new(bc.outputs["Color"], gm.inputs["Color"])
ntC.links.new(gm.outputs["Color"], bC.inputs["Base Color"])

# --- tres planos ----------------------------------------------------------
for i, mat in enumerate((matA, matB, matC)):
    bpy.ops.mesh.primitive_plane_add(size=2.6, location=(-3.0 + i * 3.0, 0, 0))
    ob = bpy.context.object
    ob.rotation_euler = (1.5707963, 0, 0)
    ob.data.materials.append(mat)

bpy.ops.object.camera_add(location=(0, -12, 0))
cam = bpy.context.object
d = Vector((0, 0, 0)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 52.0
esc.camera = cam
esc.render.resolution_x = 720
esc.render.resolution_y = 240
esc.cycles.samples = 16
if esc.world is None:
    esc.world = bpy.data.worlds.new("Mundo")
    esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 2.0

bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("ESCENA", salida)

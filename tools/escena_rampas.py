"""ColorRamp completo: 6 planos con la misma cadena de ruido y distinta
interpolacion / modo de color, para comparar los modos en un solo render.

    blender -b --python tools/escena_rampas.py -- escenas/rampas.blend
"""
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"


def plano(x, z, nombre, modo, colmodo, hue="NEAR"):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = 0.8
    ruido = nt.nodes.new("ShaderNodeTexNoise")
    ruido.inputs["Scale"].default_value = 3.0
    ruido.inputs["Detail"].default_value = 2.0
    coordenadas = nt.nodes.new("ShaderNodeTexCoord")
    mapa = nt.nodes.new("ShaderNodeMapping")
    mapa.inputs["Location"].default_value = (0.0, 0.0, 0.0)
    nt.links.new(coordenadas.outputs["UV"], mapa.inputs["Vector"])
    nt.links.new(mapa.outputs["Vector"], ruido.inputs["Vector"])
    rampa = nt.nodes.new("ShaderNodeValToRGB")
    rampa.color_ramp.interpolation = modo
    rampa.color_ramp.color_mode = colmodo
    rampa.color_ramp.hue_interpolation = hue
    rampa.color_ramp.elements[0].position = 0.25
    rampa.color_ramp.elements[0].color = (0.8, 0.05, 0.02, 1)
    rampa.color_ramp.elements[1].position = 0.75
    rampa.color_ramp.elements[1].color = (0.02, 0.1, 0.8, 1)
    nt.links.new(ruido.outputs["Fac"], rampa.inputs["Fac"])
    nt.links.new(rampa.outputs["Color"], b.inputs["Base Color"])

    bpy.ops.mesh.primitive_plane_add(size=1.0, location=(x, 0, z))
    ob = bpy.context.object
    ob.name = nombre
    ob.rotation_euler = (1.5707963267948966, 0, 0)   # mira a -Y (camara)
    ob.data.materials.append(m)
    return ob


planos = [
    (-1.7, 0.9, "CONSTANT", "CONSTANT", "RGB"),
    (0.0, 0.9, "LINEAR", "LINEAR", "RGB"),
    (1.7, 0.9, "EASE", "EASE", "RGB"),
    (-1.7, -0.9, "CARDINAL", "CARDINAL", "RGB"),
    (0.0, -0.9, "HSV_NEAR", "LINEAR", "HSV", "NEAR"),
    (1.7, -0.9, "HSV_CW", "LINEAR", "HSV", "CW"),
]
for p in planos:
    plano(*p)

bpy.ops.object.light_add(type="AREA", location=(0, -4, 0))
luz = bpy.context.object
luz.data.energy = 45
luz.data.size = 6
d = Vector((0, 0, 0)) - luz.location
luz.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -6, 0))
cam = bpy.context.object
d = Vector((0, 0, 0)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.type = "ORTHO"
cam.data.ortho_scale = 5.2
esc.camera = cam
esc.render.resolution_x = 900
esc.render.resolution_y = 600
esc.cycles.samples = 64

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else \
    "/home/diego/Proyectos/blendtrace/escenas/rampas.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

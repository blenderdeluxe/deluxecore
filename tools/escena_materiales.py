"""Escena de prueba de materiales: Glass, Emission, Mix con Transparent,
Node Group y un Mapping de UV sobre una textura.

    blender -b --python tools/escena_materiales.py -- escenas/materiales.blend
"""
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"


def caja(nombre, centro, tam, material):
    bpy.ops.mesh.primitive_cube_add(size=1, location=centro)
    ob = bpy.context.object
    ob.name = nombre
    ob.scale = tam
    ob.data.materials.append(material)
    return ob


def mate(nombre, color, rough=0.6):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    return m


def esfera(nombre, x, material, radio=0.55, z=0.55):
    bpy.ops.mesh.primitive_uv_sphere_add(location=(x, 1.2, z), radius=radio,
                                         segments=64, ring_count=32)
    ob = bpy.context.object
    ob.name = nombre
    ob.data.materials.append(material)
    bpy.ops.object.shade_smooth()
    return ob


blanco = mate("Blanco", (0.75, 0.75, 0.75))
caja("piso", (0, 1, -0.05), (6, 6, 0.1), blanco)
caja("techo", (0, 1, 6.05), (6, 6, 0.1), blanco)
caja("izq", (-3.05, 1, 3), (0.1, 6, 6), blanco)
caja("der", (3.05, 1, 3), (0.1, 6, 6), blanco)
caja("fondo", (0, 4.05, 3), (6, 0.1, 6), blanco)

# --- Glass BSDF directo a la salida (antes tiraba RuntimeError) -------------
vidrio = bpy.data.materials.new("Vidrio")
vidrio.use_nodes = True
nt = vidrio.node_tree
nt.nodes.clear()
sal = nt.nodes.new("ShaderNodeOutputMaterial")
gl = nt.nodes.new("ShaderNodeBsdfGlass")
gl.inputs["Color"].default_value = (1, 1, 1, 1)
gl.inputs["Roughness"].default_value = 0.02
gl.inputs["IOR"].default_value = 1.45
nt.links.new(gl.outputs[0], sal.inputs["Surface"])
esfera("EsferaVidrio", -1.9, vidrio)

# --- Emission pura ---------------------------------------------------------
emision = bpy.data.materials.new("Emisor")
emision.use_nodes = True
nt = emision.node_tree
nt.nodes.clear()
sal = nt.nodes.new("ShaderNodeOutputMaterial")
em = nt.nodes.new("ShaderNodeEmission")
em.inputs["Color"].default_value = (1.0, 0.45, 0.1, 1)
em.inputs["Strength"].default_value = 6.0
nt.links.new(em.outputs[0], sal.inputs["Surface"])
esfera("EsferaEmisiva", -0.65, emision)

# --- Mix Shader(Transparent, Principled) a fac constante -------------------
mezcla = bpy.data.materials.new("Mezcla")
mezcla.use_nodes = True
b = mezcla.node_tree.nodes["Principled BSDF"]
b.inputs["Base Color"].default_value = (0.1, 0.3, 0.8, 1)
nt = mezcla.node_tree
mix = nt.nodes.new("ShaderNodeMixShader")
tr = nt.nodes.new("ShaderNodeBsdfTransparent")
mix.inputs[0].default_value = 0.35
nt.links.new(tr.outputs[0], mix.inputs[1])
nt.links.new(b.outputs[0], mix.inputs[2])
nt.links.new(mix.outputs[0], nt.nodes["Material Output"].inputs["Surface"])
esfera("EsferaMezcla", 0.65, mezcla)

# --- Node Group que envuelve un Principled --------------------------------
grupo = bpy.data.node_groups.new("GrupoVerde", "ShaderNodeTree")
grupo.interface.new_socket("Surface", in_out="OUTPUT", socket_type="NodeSocketShader")
ent = grupo.nodes.new("NodeGroupInput")
sal_g = grupo.nodes.new("NodeGroupOutput")
pri = grupo.nodes.new("ShaderNodeBsdfPrincipled")
pri.inputs["Base Color"].default_value = (0.05, 0.6, 0.1, 1)
pri.inputs["Roughness"].default_value = 0.3
grupo.links.new(pri.outputs[0], sal_g.inputs["Surface"])
gm = bpy.data.materials.new("Grupo")
gm.use_nodes = True
nt = gm.node_tree
nt.nodes.clear()
sal = nt.nodes.new("ShaderNodeOutputMaterial")
gn = nt.nodes.new("ShaderNodeGroup")
gn.node_tree = grupo
nt.links.new(gn.outputs[0], sal.inputs["Surface"])
esfera("EsferaGrupo", 1.9, gm)

# --- Piso con textura + Mapping (escala 4,4) ------------------------------
img = bpy.data.images.new("cuadros", 8, 8, alpha=False)
px = []
for y in range(8):
    for x in range(8):
        v = 0.9 if (x + y) % 2 == 0 else 0.15
        px += [v, v, v, 1.0]
img.pixels = px
img.pack()

suelo = bpy.data.materials.new("Suelo")
suelo.use_nodes = True
nt = suelo.node_tree
b = nt.nodes["Principled BSDF"]
b.inputs["Roughness"].default_value = 0.35
tex = nt.nodes.new("ShaderNodeTexImage")
tex.image = img
mapa = nt.nodes.new("ShaderNodeMapping")
mapa.inputs["Scale"].default_value = (6.0, 6.0, 1.0)
coord = nt.nodes.new("ShaderNodeTexCoord")
nt.links.new(coord.outputs["UV"], mapa.inputs["Vector"])
nt.links.new(mapa.outputs["Vector"], tex.inputs["Vector"])
nt.links.new(tex.outputs["Color"], b.inputs["Base Color"])
caja("suelo_tex", (0, 1.2, 0.001), (1.6, 1.6, 0.002), suelo)

bpy.ops.object.light_add(type="AREA", location=(0, 1, 5.85))
luz = bpy.context.object
luz.data.energy = 420
luz.data.size = 2.2
d = Vector((0, 1, 0)) - luz.location
luz.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -5.6, 2.4))
cam = bpy.context.object
d = Vector((0, 1.2, 2.0)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 32
esc.camera = cam

esc.render.resolution_x = 640
esc.render.resolution_y = 480
esc.cycles.samples = 128

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else \
    "/home/diego/Proyectos/blendtrace/escenas/materiales.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

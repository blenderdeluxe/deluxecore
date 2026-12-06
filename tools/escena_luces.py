"""Escena de prueba para las luces de Blender por tipo: rectangulo de area con
spread, spot con borde suave, punto con radio y disco.

    blender -b --factory-startup --python tools/escena_luces.py -- escenas/luces.blend

La idea es compararla contra Cycles en Standard para ver que la energia y las
sombras coincidan.
"""
import math
import sys

import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene
esc.render.engine = "CYCLES"

destino = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "escenas/luces.blend"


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


blanco = mate("Blanco", (0.75, 0.75, 0.75))
rojo = mate("Rojo", (0.75, 0.06, 0.06))
verde = mate("Verde", (0.06, 0.6, 0.08))
metal = mate("Metal", (0.9, 0.9, 0.9), 0.18)
metal.node_tree.nodes["Principled BSDF"].inputs["Metallic"].default_value = 1.0

# caja de 5 x 5 x 5 abierta al frente (-Y)
caja("piso", (0, 1, -0.05), (5, 5, 0.1), blanco)
caja("techo", (0, 1, 5.05), (5, 5, 0.1), blanco)
caja("izq", (-2.55, 1, 2.5), (0.1, 5, 5), rojo)
caja("der", (2.55, 1, 2.5), (0.1, 5, 5), verde)
caja("fondo", (0, 3.55, 2.5), (5, 0.1, 5), blanco)

bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 1.2, 0.9), radius=0.9, segments=64, ring_count=32)
bpy.context.object.data.materials.append(metal)

# --- luz de area RECTANGLE con spread de 60 grados, colgada del techo ---
datos = bpy.data.lights.new("area_rect", type="AREA")
datos.shape = "RECTANGLE"
datos.size = 1.6          # X
datos.size_y = 0.6        # Y
datos.energy = 400
datos.spread = math.radians(60)
datos.color = (1.0, 0.95, 0.85)
area = bpy.data.objects.new("area_rect", datos)
esc.collection.objects.link(area)
area.location = (0.0, 1.0, 4.4)

# --- disco a la izquierda, apuntando al centro ---
datos_d = bpy.data.lights.new("area_disco", type="AREA")
datos_d.shape = "DISK"
datos_d.size = 1.2
datos_d.energy = 250
datos_d.color = (0.85, 0.9, 1.0)
disco = bpy.data.objects.new("area_disco", datos_d)
esc.collection.objects.link(disco)
disco.location = (-1.6, 0.2, 3.4)
disco.rotation_euler = (math.radians(35), 0.0, math.radians(35))

# --- spot con borde suave contra el fondo ---
datos_s = bpy.data.lights.new("spot", type="SPOT")
datos_s.energy = 600
datos_s.spot_size = math.radians(50)
datos_s.spot_blend = 0.35
datos_s.shadow_soft_size = 0.12
datos_s.color = (1.0, 0.85, 0.7)
spot = bpy.data.objects.new("spot", datos_s)
esc.collection.objects.link(spot)
spot.location = (1.4, -0.6, 3.9)
spot.rotation_euler = (math.radians(28), 0.0, math.radians(150))

# --- punto con radio (sombras suaves) ---
datos_p = bpy.data.lights.new("punto", type="POINT")
datos_p.energy = 120
datos_p.shadow_soft_size = 0.4
datos_p.color = (0.9, 1.0, 0.9)
punto = bpy.data.objects.new("punto", datos_p)
esc.collection.objects.link(punto)
punto.location = (-1.2, 1.6, 1.0)

# camara mirando al fondo, como la de cornell
bpy.ops.object.camera_add(location=(0.0, -6.4, 2.2))
cam = bpy.context.object
cam.rotation_euler = (math.radians(84), 0.0, 0.0)
esc.camera = cam
esc.world = bpy.data.worlds.new("mundo")
esc.world.use_nodes = True
esc.world.node_tree.nodes["Background"].inputs[0].default_value = (0.02, 0.02, 0.025, 1)
esc.world.node_tree.nodes["Background"].inputs[1].default_value = 1.0
esc.render.resolution_x = 960
esc.render.resolution_y = 720
esc.cycles.samples = 256

bpy.ops.wm.save_as_mainfile(filepath=destino)
print("escena guardada:", destino)

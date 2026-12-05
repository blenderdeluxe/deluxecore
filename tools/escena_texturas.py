"""Texturas procedurales en Blender: prueba de UV + muestreo."""
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)


def imagen(nombre, w, h, fn):
    img = bpy.data.images.new(nombre, w, h, alpha=False)
    px = [0.0] * (w * h * 4)
    for y in range(h):
        for x in range(w):
            r, g, b = fn(x / w, y / h, x, y)
            o = (y * w + x) * 4
            px[o] = r
            px[o + 1] = g
            px[o + 2] = b
            px[o + 3] = 1.0
    img.pixels = px
    img.pack()
    return img


def cuadros(u, v, x, y):
    c = 0.92 if ((x // 32) + (y // 32)) % 2 == 0 else 0.08
    return (c, c * 0.55, c * 0.25)


def rayas(u, v, x, y):
    c = 0.95 if (x // 16) % 2 == 0 else 0.10
    return (c * 0.25, c * 0.65, c)


def mate_con_textura(nombre, img, rough=0.5):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = rough
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.location = (-400, 200)
    nt.links.new(tex.outputs["Color"], b.inputs["Base Color"])
    return m


img1 = imagen("cuadros", 256, 256, cuadros)
img2 = imagen("rayas", 256, 256, rayas)

bpy.ops.mesh.primitive_plane_add(size=14, location=(0, 0, 0))
bpy.context.object.data.materials.append(mate_con_textura("piso_tex", img1, 0.55))

bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 1.3), radius=1.3, segments=64, ring_count=32)
bpy.context.object.data.materials.append(mate_con_textura("esfera_tex", img2, 0.25))
bpy.ops.object.shade_smooth()

bpy.ops.object.light_add(type="AREA", location=(-3.0, -4.0, 6.0))
L = bpy.context.object
L.data.energy = 700
L.data.size = 4.0
d = Vector((0, 0, 1)) - L.location
L.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -6.5, 2.0))
cam = bpy.context.object
d = Vector((0, 0, 1.1)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 50
bpy.context.scene.camera = cam

bpy.context.scene.world = bpy.data.worlds.new("mundo")
bpy.context.scene.world.use_nodes = True
bpy.context.scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.04, 0.04, 0.05, 1)

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/texturas.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

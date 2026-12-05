"""Esfera lisa con normal map de baches: prueba de TBN y normal mapping."""
import math
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)

W = H = 256
ALT = 0.35
FREQ = 14.0


def altura(u, v):
    return ALT * math.sin(u * math.pi * FREQ) * math.sin(v * math.pi * FREQ)


img = bpy.data.images.new("normales", W, H, alpha=False)
img.colorspace_settings.name = "Non-Color"
px = [0.0] * (W * H * 4)
for y in range(H):
    for x in range(W):
        u = x / W
        v = y / H
        du = 1.0 / W
        dv = 1.0 / H
        hx = (altura(u + du, v) - altura(u - du, v)) / (2 * du)
        hy = (altura(u, v + dv) - altura(u, v - dv)) / (2 * dv)
        nx, ny, nz = -hx, -hy, 1.0
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        o = (y * W + x) * 4
        px[o] = nx / ln * 0.5 + 0.5
        px[o + 1] = ny / ln * 0.5 + 0.5
        px[o + 2] = nz / ln * 0.5 + 0.5
        px[o + 3] = 1.0
img.pixels = px
img.pack()

m = bpy.data.materials.new("baches")
m.use_nodes = True
nt = m.node_tree
b = nt.nodes["Principled BSDF"]
b.inputs["Base Color"].default_value = (0.75, 0.35, 0.2, 1)
b.inputs["Roughness"].default_value = 0.45

tex = nt.nodes.new("ShaderNodeTexImage")
tex.image = img
tex.location = (-500, 100)
nodo = nt.nodes.new("ShaderNodeNormalMap")
nodo.location = (-200, -100)
nt.links.new(tex.outputs["Color"], nodo.inputs["Color"])
nt.links.new(nodo.outputs["Normal"], b.inputs["Normal"])

bpy.ops.mesh.primitive_plane_add(size=12, location=(0, 0, 0))
bpy.context.object.data.materials.append(m)

bpy.ops.mesh.primitive_uv_sphere_add(location=(0, 0, 1.4), radius=1.4, segments=96, ring_count=48)
bpy.context.object.data.materials.append(m)
bpy.ops.object.shade_smooth()

bpy.ops.object.light_add(type="AREA", location=(-3.0, -4.0, 6.0))
L = bpy.context.object
L.data.energy = 900
L.data.size = 3.0
d = Vector((0, 0, 1)) - L.location
L.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -6.5, 2.2))
cam = bpy.context.object
d = Vector((0, 0, 1.2)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 50
bpy.context.scene.camera = cam

bpy.context.scene.world = bpy.data.worlds.new("mundo")
bpy.context.scene.world.use_nodes = True
bpy.context.scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.04, 0.04, 0.05, 1)

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/normal.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

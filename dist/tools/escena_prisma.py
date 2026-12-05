"""Prisma de vidrio con luz: prueba de dispersion cromatica."""
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)


def mate(nombre, color, rough=0.5, transmision=0.0, ior=1.45):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    if transmision > 0:
        b.inputs["Transmission Weight"].default_value = transmision
        b.inputs["IOR"].default_value = ior
    return m


# pared de fondo
bpy.ops.mesh.primitive_plane_add(size=14, location=(0, 3.0, 2.0), rotation=(1.5708, 0, 0))
bpy.context.object.data.materials.append(mate("pared", (0.88, 0.88, 0.88), 0.7))
bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, 0))
bpy.context.object.data.materials.append(mate("piso", (0.2, 0.2, 0.22), 0.6))

# prisma
bpy.ops.mesh.primitive_cylinder_add(vertices=3, radius=0.9, depth=2.4,
                                    location=(0, 0, 1.6), rotation=(0.0, 1.5708, 0.0))
p = bpy.context.object
p.data.materials.append(mate("vidrio", (1.0, 1.0, 1.0), 0.02, transmision=1.0, ior=1.52))
bpy.ops.object.shade_flat()

# luz puntual a la izquierda, hacia el prisma y la pared
bpy.ops.object.light_add(type="POINT", location=(-2.3, -1.6, 2.1))
L = bpy.context.object
L.data.energy = 900
L.data.shadow_soft_size = 0.05

bpy.ops.object.camera_add(location=(0, -5.5, 1.9))
cam = bpy.context.object
d = Vector((0, 2.0, 1.8)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 50
bpy.context.scene.camera = cam

bpy.context.scene.world = bpy.data.worlds.new("mundo")
bpy.context.scene.world.use_nodes = True
bpy.context.scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.01, 0.01, 0.012, 1)

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/prisma.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

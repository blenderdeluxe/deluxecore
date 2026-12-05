"""Materiales procedurales: Texture Coordinate, Mapping, Noise, Color Ramp y Mix."""
import sys

import bpy
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)


def material_procedural(nombre, escala_noise, c1, c2, usar_generado=True):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = 0.45

    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (-1100, 200)
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.location = (-900, 200)
    mp.inputs["Scale"].default_value = (3.0, 3.0, 3.0)
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.location = (-700, 200)
    noise.inputs["Scale"].default_value = escala_noise
    noise.inputs["Detail"].default_value = 4.0
    noise.inputs["Roughness"].default_value = 0.55

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.location = (-450, 200)
    ramp.color_ramp.elements[0].position = 0.44
    ramp.color_ramp.elements[0].color = (*c1, 1)
    ramp.color_ramp.elements[1].position = 0.50
    ramp.color_ramp.elements[1].color = (*c2, 1)

    nt.links.new(tc.outputs["Generated" if usar_generado else "UV"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])

    # rugosidad procedural: otra escala del mismo noise, rampa 0.12 -> 0.75
    noise2 = nt.nodes.new("ShaderNodeTexNoise")
    noise2.location = (-700, -200)
    noise2.inputs["Scale"].default_value = escala_noise * 0.6
    noise2.inputs["Detail"].default_value = 2.0
    ramp2 = nt.nodes.new("ShaderNodeValToRGB")
    ramp2.location = (-450, -200)
    ramp2.color_ramp.elements[0].position = 0.35
    ramp2.color_ramp.elements[0].color = (0.12, 0.12, 0.12, 1)
    ramp2.color_ramp.elements[1].position = 0.65
    ramp2.color_ramp.elements[1].color = (0.75, 0.75, 0.75, 1)
    nt.links.new(mp.outputs["Vector"], noise2.inputs["Vector"])
    nt.links.new(noise2.outputs["Fac"], ramp2.inputs["Fac"])
    nt.links.new(ramp2.outputs["Color"], b.inputs["Roughness"])
    return m


def material_mix(nombre):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = 0.3

    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (6.0, 6.0, 6.0)
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 5.0
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.inputs["A"].default_value = (0.05, 0.1, 0.8, 1)
    mix.inputs["B"].default_value = (1.0, 0.85, 0.05, 1)
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.492
    ramp.color_ramp.elements[1].position = 0.508
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], mix.inputs["Factor"])
    nt.links.new(mix.outputs["Result"], b.inputs["Base Color"])
    return m


bpy.ops.mesh.primitive_plane_add(size=14, location=(0, 0, 0))
bpy.context.object.data.materials.append(material_procedural("piso_ruido", 8.0, (0.08, 0.07, 0.06), (0.7, 0.68, 0.62), usar_generado=False))

bpy.ops.mesh.primitive_uv_sphere_add(location=(-1.6, 0.2, 1.3), radius=1.3, segments=64, ring_count=32)
bpy.context.object.data.materials.append(material_procedural("esfera_rampa", 9.0, (0.9, 0.15, 0.03), (0.05, 0.2, 0.9), usar_generado=False))
bpy.ops.object.shade_smooth()

bpy.ops.mesh.primitive_uv_sphere_add(location=(1.7, 0.6, 1.1), radius=1.1, segments=64, ring_count=32)
bpy.context.object.data.materials.append(material_mix("esfera_mix"))
bpy.ops.object.shade_smooth()

bpy.ops.object.light_add(type="AREA", location=(-3.0, -4.5, 6.0))
L = bpy.context.object
L.data.energy = 900
L.data.size = 3.0
d = Vector((0, 0, 1)) - L.location
L.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()

bpy.ops.object.camera_add(location=(0, -7.0, 2.6))
cam = bpy.context.object
d = Vector((0, 0, 1.0)) - cam.location
cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
cam.data.lens = 50
bpy.context.scene.camera = cam

bpy.context.scene.world = bpy.data.worlds.new("mundo")
bpy.context.scene.world.use_nodes = True
bpy.context.scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.03, 0.03, 0.04, 1)

salida = sys.argv[-1] if sys.argv[-1].endswith(".blend") else "/home/diego/Proyectos/blendtrace/escenas/procedural.blend"
bpy.ops.wm.save_as_mainfile(filepath=salida, compress=False)
print("escena:", salida)

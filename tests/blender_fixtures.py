"""Fixtures reales de Blender; se ejecuta desde test_pipeline.py."""
import os
from pathlib import Path
import sys

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import exportar_btr as exporter

out = Path(sys.argv[sys.argv.index('--') + 1])
scene = bpy.context.scene
scene.render.resolution_x = 64
scene.render.resolution_y = 48
scene.render.resolution_percentage = 100
scene.cycles.samples = 9
scene.render.film_transparent = True

# Un Principled desconectado anterior no debe ganar al conectado a Surface.
mat = bpy.data.materials.new('Active surface')
mat.use_nodes = True
nodes = mat.node_tree.nodes
nodes.get('Principled BSDF').inputs['Base Color'].default_value = (0, 1, 0, 1)
real = nodes.new('ShaderNodeBsdfPrincipled')
real.inputs['Base Color'].default_value = (0.7, 0.2, 0.1, 1)
reroute = nodes.new('NodeReroute')
mat.node_tree.links.new(real.outputs[0], reroute.inputs[0])
mat.node_tree.links.new(reroute.outputs[0], nodes.get('Material Output').inputs['Surface'])
bpy.data.objects['Cube'].data.materials.clear()
bpy.data.objects['Cube'].data.materials.append(mat)
assert exporter._principled(mat) == real
np.testing.assert_allclose(exporter.material_de(mat)[0], (0.7, 0.2, 0.1))

world = scene.world.node_tree
bg = world.nodes.get('Background')
bg.inputs['Color'].default_value = (0.5, 0.6, 0.8, 1)
bg.inputs['Strength'].default_value = 0.7
decoy = world.nodes.new('ShaderNodeBackground')
decoy.inputs['Strength'].default_value = 100
assert abs(exporter.mundo_de(scene)[1] - 0.7) < 1e-6

def export(name):
    sys.argv = ['blender', '--', str(out / (name + '.btr')), '9']
    exporter.main()

export('transparent')
scene.render.film_transparent = False
export('opaque')
scene.render.film_transparent = True
scene.frame_set(2, subframe=0.25)
export('frame2')
assert scene.frame_current == 2 and scene.frame_subframe == 0.25

# Sky Nishita se evalua a HDR y conserva valores mayores que uno.
sky = world.nodes.new('ShaderNodeTexSky')
sky.sky_type = 'NISHITA'
world.links.new(sky.outputs[0], bg.inputs['Color'])
original = (scene.render.engine, scene.camera, scene.world, len(bpy.data.scenes))
color, strength, img = exporter.mundo_de(scene)
assert tuple(img.size) == (128, 64)
assert max(img.pixels[:]) > 1.0
assert original == (scene.render.engine, scene.camera, scene.world, len(bpy.data.scenes))
export('nishita')

# Pipeline del addon: Blender guarda JPEG/PNG y todos los pases en EXR multilayer.
world.links.remove(bg.inputs['Color'].links[0])
import blendtrace_addon as addon
addon.register()
scene.render.engine = 'BLENDTRACE'
scene.blendtrace_spp = 9
scene.view_settings.view_transform = 'Standard'
scene.render.resolution_x = 48
scene.render.resolution_y = 32
for fmt, ext, mode in [('PNG', 'png', 'RGBA'), ('JPEG', 'jpg', 'RGB'),
                       ('OPEN_EXR_MULTILAYER', 'exr', 'RGBA')]:
    scene.render.image_settings.file_format = fmt
    scene.render.image_settings.color_mode = mode
    scene.render.image_settings.color_depth = '32' if ext == 'exr' else '8'
    scene.render.filepath = str(out / ('addon.' + ext))
    bpy.ops.render.render(write_still=True)
    assert scene.render.engine == 'BLENDTRACE'
    assert exporter._principled(mat) == real
    assert scene.frame_current == 2 and scene.frame_subframe == 0.25
print('BLENDER_FIXTURES_OK', flush=True)

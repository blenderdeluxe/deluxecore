"""Prueba del addon: registra BlendTrace como motor y renderiza una escena."""
import importlib.util
import os
import sys

import bpy

RUTA = os.path.join(os.path.dirname(__file__), "blendtrace_addon.py")
spec = importlib.util.spec_from_file_location("blendtrace_addon", RUTA)
mod = importlib.util.module_from_spec(spec)
sys.modules["blendtrace_addon"] = mod
spec.loader.exec_module(mod)
mod.register()

esc = bpy.context.scene
esc.render.engine = "BLENDTRACE"
esc.render.resolution_x = 320
esc.render.resolution_y = 240
esc.render.resolution_percentage = 100
esc.blendtrace_spp = 32
esc.render.filepath = "/tmp/addon_cornell.png"
esc.render.image_settings.file_format = "PNG"

bpy.ops.render.render(write_still=True)
print("RENDER_ADDON_OK", os.path.exists("/tmp/addon_cornell.png"))

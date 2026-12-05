"""
BlendTrace para Blender: registra el motor de render BlendTrace en Blender.

Exporta la escena a .btr, llama al binario de BlendTrace y muestra el PNG
resultante en el visor. No pretende ser interactivo: es render final.

Instalacion:
    Preferencias > Add-ons > Install from Disk > blendtrace_addon.py
    Luego elegir "BlendTrace" como motor en Propiedades > Render.

Rutas (en las preferencias del addon):
    Binario    ruta a blendtrace_vk (Linux) o blendtrace.exe (Windows)
    Exportador ruta a tools/exportar_btr.py
"""
import os
import runpy
import subprocess
import sys
import tempfile

import bpy

bl_info = {
    "name": "BlendTrace",
    "author": "Diego Cortes",
    "version": (1, 1, 0),
    "blender": (4, 0, 0),
    "location": "Properties > Render > Engine",
    "description": "Motor de render propio (Vulkan compute + CPU)",
    "category": "Render",
}


def _raiz_addon():
    return os.path.dirname(os.path.abspath(__file__))


def _primero_existente(candidatos):
    for c in candidatos:
        if os.path.exists(c):
            return c
    return candidatos[0]


def _binario_defecto():
    raiz = _raiz_addon()
    padre = os.path.dirname(raiz)
    if os.name == "nt":
        candidatos = [
            os.path.join(raiz, "blendtrace.exe"),
            os.path.join(padre, "dist", "blendtrace.exe"),
            os.path.join(raiz, "blendtrace_vk"),
            os.path.join(padre, "blendtrace_vk"),
        ]
    else:
        candidatos = [
            os.path.join(raiz, "blendtrace_vk"),
            os.path.join(padre, "blendtrace_vk"),
            os.path.join(raiz, "blendtrace"),
            os.path.join(padre, "blendtrace"),
        ]
    return _primero_existente(candidatos)


def _exportador_defecto():
    raiz = _raiz_addon()
    return _primero_existente([
        os.path.join(raiz, "exportar_btr.py"),
        os.path.join(raiz, "tools", "exportar_btr.py"),
        os.path.join(os.path.dirname(raiz), "tools", "exportar_btr.py"),
    ])


def _prefs(contexto):
    addon = contexto.preferences.addons.get(__name__)
    return addon.preferences if addon else None


class BlendTracePreferences(bpy.types.AddonPreferences):
    bl_idname = __name__

    binario: bpy.props.StringProperty(
        name="Binario",
        subtype="FILE_PATH",
        default=_binario_defecto(),
    )
    exportador: bpy.props.StringProperty(
        name="Exportador",
        subtype="FILE_PATH",
        default=_exportador_defecto(),
    )

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "binario")
        col.prop(self, "exportador")


class BlendTraceEngine(bpy.types.RenderEngine):
    bl_idname = "BLENDTRACE"
    bl_label = "BlendTrace"
    bl_use_preview = False
    bl_use_shading_nodes = False

    def render(self, depsgraph):
        escena = depsgraph.scene
        prefs = _prefs(bpy.context)

        escala = escena.render.resolution_percentage / 100.0
        ancho = max(1, int(escena.render.resolution_x * escala))
        alto = max(1, int(escena.render.resolution_y * escala))
        spp = int(getattr(escena, "blendtrace_spp", 64))

        binario = prefs.binario if prefs else _binario_defecto()
        exportador = prefs.exportador if prefs else _exportador_defecto()

        if not os.path.exists(binario):
            self.report({"ERROR"}, "No existe el binario: %s" % binario)
            return
        if not os.path.exists(exportador):
            self.report({"ERROR"}, "No existe el exportador: %s" % exportador)
            return

        tmp = tempfile.mkdtemp(prefix="blendtrace_")
        btr = os.path.join(tmp, "escena.btr")
        png = os.path.join(tmp, "salida.png")

        # exportar con el mismo script que usa la linea de comandos
        viejo = sys.argv
        sys.argv = ["blender", "--", btr]
        try:
            runpy.run_path(exportador, run_name="__main__")
        finally:
            sys.argv = viejo

        if not os.path.exists(btr):
            self.report({"ERROR"}, "El exportador no genero el .btr")
            return

        cmd = [binario, btr, png, str(spp), str(ancho), str(alto)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 or not os.path.exists(png):
            self.report({"ERROR"}, "BlendTrace fallo: %s" % (proc.stderr or proc.stdout)[-400:])
            return

        img = bpy.data.images.load(png)
        resultado = self.begin_result(0, 0, ancho, alto)
        capa = resultado.layers[0]
        pixels = list(img.pixels)
        pase = capa.passes["Combined"] if "Combined" in capa.passes else capa.passes[0]
        pase.rect.foreach_set(pixels)
        self.end_result(resultado)
        bpy.data.images.remove(img)

        for f in (btr, png):
            try:
                os.remove(f)
            except OSError:
                pass


def register():
    bpy.utils.register_class(BlendTracePreferences)
    bpy.utils.register_class(BlendTraceEngine)
    bpy.types.Scene.blendtrace_spp = bpy.props.IntProperty(
        name="Muestras", default=64, min=1, max=4096,
        description="Muestras por pixel de BlendTrace",
    )


def unregister():
    del bpy.types.Scene.blendtrace_spp
    bpy.utils.unregister_class(BlendTraceEngine)
    bpy.utils.unregister_class(BlendTracePreferences)


if __name__ == "__main__":
    register()

"""
BlendTrace para Blender: registra el motor de render BlendTrace en Blender.

Exporta la escena a .btr, llama al binario y entrega pases HDR lineales
a Blender para su gestion de color y salida PNG, JPEG y OpenEXR. No pretende ser interactivo: es render final.

Instalacion:
    Preferencias > Add-ons > Install from Disk > blendtrace_addon.py
    Luego elegir "BlendTrace" como motor en Propiedades > Render.

Rutas (en las preferencias del addon):
    Binario    ruta a blendtrace_vk (Linux) o blendtrace.exe (Windows)
    Exportador ruta a tools/exportar_btr.py
"""
import os
import subprocess
import tempfile

import bpy

bl_info = {
    "name": "BlendTrace",
    "author": "Diego Cortes",
    "version": (1, 2, 0),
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


def _voltear_pases(resultado, ancho, alto):
    """Invierte cada pase en vertical.

    El EXR se escribe de arriba hacia abajo (convencion OpenEXR, la que leen
    ffmpeg, Nuke y AE), pero el RenderResult de Blender guarda las lineas de
    abajo hacia arriba y load_from_file() NO convierte: sin esto la imagen sale
    espejada en vertical (la esfera del Cornell aparece pegada al techo).
    """
    try:
        import numpy as np
    except ImportError:
        return
    for capa in resultado.layers:
        for pase in capa.passes:
            canales = pase.channels
            if canales <= 0:
                continue
            total = ancho * alto * canales
            if len(pase.rect) != total:
                continue
            buf = np.empty(total, dtype=np.float32)
            pase.rect.foreach_get(buf)
            buf = np.ascontiguousarray(buf.reshape(alto, ancho, canales)[::-1])
            pase.rect.foreach_set(buf.ravel())


class BlendTraceEngine(bpy.types.RenderEngine):
    bl_idname = "BLENDTRACE"
    bl_label = "BlendTrace"
    bl_use_preview = False
    bl_use_shading_nodes = True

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

        try:
            with tempfile.TemporaryDirectory(prefix="blendtrace_") as tmp:
                btr = os.path.join(tmp, "escena.btr")
                exr = os.path.join(tmp, "salida.exr")
                snapshot = os.path.join(tmp, "escena.blend")
                bpy.data.libraries.write(snapshot, {escena}, path_remap='ABSOLUTE')
                env = os.environ.copy()
                env["BTR_BLENDER_LAYER"] = depsgraph.view_layer.name
                env["BTR_DENOISE"] = "1" if escena.blendtrace_denoise else "0"
                env["BTR_VIEW_LAYER"] = depsgraph.view_layer.name
                export_cmd = [bpy.app.binary_path, '-b', snapshot, '--python-exit-code', '1',
                    '--python-expr', 'import bpy,os; bpy.context.scene.render.engine="CYCLES"; '
                    'bpy.context.window.view_layer=bpy.context.scene.view_layers[os.environ["BTR_VIEW_LAYER"]]',
                    '--python', exportador, '--', btr, str(spp)]
                # Exportar/hornear en otro proceso protege materiales, seleccion y motor.
                for cmd, expected in ((export_cmd, btr),
                        ([binario, btr, exr, str(spp), str(ancho), str(alto)], exr)):
                    with open(os.path.join(tmp, "render.log"), "w+") as log:
                        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
                        try:
                            while proc.poll() is None:
                                if self.test_break():
                                    proc.terminate()
                                    return
                                try:
                                    proc.wait(timeout=0.1)
                                except subprocess.TimeoutExpired:
                                    pass
                        finally:
                            if proc.poll() is None:
                                proc.terminate()
                                try:
                                    proc.wait(timeout=5)
                                except subprocess.TimeoutExpired:
                                    proc.kill()
                                    proc.wait()
                        if proc.returncode != 0 or not os.path.exists(expected):
                            log.seek(0)
                            raise RuntimeError(log.read()[-2000:])

                resultado = self.begin_result(0, 0, ancho, alto, layer=depsgraph.view_layer.name)
                try:
                    resultado.load_from_file(exr)
                    _voltear_pases(resultado, ancho, alto)
                finally:
                    self.end_result(resultado)
        except Exception as exc:
            self.report({"ERROR"}, "BlendTrace: %s" % exc)

    def update_render_passes(self, scene, renderlayer):
        for name, channels, ids, kind in PASSES:
            self.register_pass(scene, renderlayer, name, channels, ids, kind)


PASSES = (
    ("Combined", 4, "RGBA", "COLOR"),
    ("Noisy Image", 4, "RGBA", "COLOR"),
    ("Denoised Image", 4, "RGBA", "COLOR"),
    ("DiffDir", 3, "RGB", "COLOR"),
    ("DiffInd", 3, "RGB", "COLOR"),
    ("GlossDir", 3, "RGB", "COLOR"),
    ("GlossInd", 3, "RGB", "COLOR"),
    ("Emit", 3, "RGB", "COLOR"),
    ("DiffCol", 3, "RGB", "COLOR"),
    ("Normal", 3, "XYZ", "VECTOR"),
    ("Depth", 1, "Z", "VALUE"),
    ("AO", 1, "R", "VALUE"),
)


class BlendTracePanel(bpy.types.Panel):
    bl_label = "BlendTrace"
    bl_idname = "RENDER_PT_blendtrace"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "render"

    @classmethod
    def poll(cls, context):
        return context.scene.render.engine == "BLENDTRACE"

    def draw(self, context):
        self.layout.prop(context.scene, "blendtrace_spp")
        self.layout.prop(context.scene, "blendtrace_denoise")
        self.layout.prop(context.scene.render, "film_transparent")


def register():
    bpy.utils.register_class(BlendTracePreferences)
    bpy.utils.register_class(BlendTraceEngine)
    bpy.utils.register_class(BlendTracePanel)
    bpy.types.Scene.blendtrace_denoise = bpy.props.BoolProperty(name="Denoise", default=True)
    bpy.types.Scene.blendtrace_spp = bpy.props.IntProperty(
        name="Muestras", default=64, min=1, max=4096,
        description="Muestras por pixel de BlendTrace",
    )


def unregister():
    del bpy.types.Scene.blendtrace_denoise
    bpy.utils.unregister_class(BlendTracePanel)
    del bpy.types.Scene.blendtrace_spp
    bpy.utils.unregister_class(BlendTraceEngine)
    bpy.utils.unregister_class(BlendTracePreferences)


if __name__ == "__main__":
    register()

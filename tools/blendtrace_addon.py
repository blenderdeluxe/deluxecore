"""
DeluxeCore para Blender: registra el motor de render DeluxeCore en Blender.

Exporta la escena a .btr, llama al binario y entrega pases HDR lineales
a Blender para su gestion de color y salida PNG, JPEG y OpenEXR. No pretende ser interactivo: es render final.

Instalacion:
    Preferencias > Add-ons > Install from Disk > blendtrace_addon.py
    Luego elegir "DeluxeCore" como motor en Propiedades > Render.

Rutas (en las preferencias del addon):
    Binario    ruta a blendtrace_vk (Linux) o blendtrace.exe (Windows)
    Exportador ruta a tools/exportar_btr.py
"""
import os
import re
import subprocess
import tempfile

import bpy

bl_info = {
    "name": "DeluxeCore",
    "author": "Diego Cortes",
    "version": (1, 7, 2),
    "blender": (4, 0, 0),
    "location": "Properties > Render > Engine",
    "description": "DeluxeCore: motor de render propio (Vulkan compute + CPU)",
    "category": "Render",
}


def _raiz_addon():
    return os.path.dirname(os.path.abspath(__file__))


def _primero_existente(candidatos):
    for c in candidatos:
        if os.path.exists(c):
            return c
    return candidatos[0]


def _carpetas_extra():
    """Clones de trabajo donde suele estar el motor compilado."""
    casa = os.path.expanduser("~")
    return [os.path.join(casa, "Proyectos", n) for n in ("deluxecore", "blendtrace")] + \
           [os.path.join(casa, n) for n in ("deluxecore", "blendtrace")]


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
        candidatos += [os.path.join(c, "blendtrace_vk") for c in _carpetas_extra()]
    return _primero_existente(candidatos)


def _exportador_defecto():
    raiz = _raiz_addon()
    return _primero_existente([
        os.path.join(raiz, "exportar_btr.py"),
        os.path.join(raiz, "tools", "exportar_btr.py"),
        os.path.join(os.path.dirname(raiz), "tools", "exportar_btr.py"),
    ] + [os.path.join(c, "tools", "exportar_btr.py") for c in _carpetas_extra()])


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


_CLASES = {
    "BSDF_PRINCIPLED": "principled",
    "BSDF_GLASS": "glass",
    "EMISSION": "emission",
    "BSDF_EMISSION": "emission",
    "BSDF_TRANSPARENT": "transparent",
}


def _origen(socket):
    """Sigue el enlace hasta el nodo real (los reroute se saltan)."""
    vistos = set()
    while socket and socket.is_linked:
        nodo = socket.links[0].from_node
        if nodo.type != "REROUTE":
            return nodo
        if nodo.as_pointer() in vistos:
            return None
        vistos.add(nodo.as_pointer())
        socket = nodo.inputs[0]
    return None


def _superficie(arbol):
    """Closure de la salida Surface: (clase, nodo) o ('mix', nodo, fac, a, b)."""
    salida = arbol.get_output_node("ALL")
    if not salida:
        return None
    return _closure(_origen(salida.inputs.get("Surface")), 0)


def _closure(nodo, prof):
    if nodo is None or prof > 8:
        return None
    if nodo.type == "GROUP" and nodo.node_tree:
        for n in nodo.node_tree.nodes:
            if n.type == "GROUP_OUTPUT":
                return _closure(_origen(n.inputs.get("Surface")), prof + 1)
        return None
    if nodo.type in _CLASES:
        return (_CLASES[nodo.type], nodo)
    if nodo.type == "MIX_SHADER":
        a = _closure(_origen(nodo.inputs[1]), prof + 1)
        b = _closure(_origen(nodo.inputs[2]), prof + 1)
        fac = nodo.inputs[0]
        if a and b:
            return ("mix", nodo, fac, a, b)
    return None


def _sumar(sup, w, acc):
    clase = sup[0]
    if clase == "mix":
        fac = sup[2]
        if fac.is_linked:
            _sumar(sup[3], w, acc)
            _sumar(sup[4], w, acc)
        else:
            f = float(fac.default_value)
            _sumar(sup[3], w * (1.0 - f), acc)
            _sumar(sup[4], w * f, acc)
        return
    if clase == "transparent":
        return
    nodo = sup[1]
    if clase == "emission":
        c = nodo.inputs.get("Color")
        f = nodo.inputs.get("Strength")
        acc["emi"] = [acc["emi"][k] + (c.default_value[k] if c else 1.0) * w for k in range(3)]
        acc["fuerza"] += (f.default_value if f else 1.0) * w
        return
    if clase == "glass":
        acc["transmision"] += w
        acc["rough"] = nodo.inputs["Roughness"].default_value
        acc["ior"] = nodo.inputs["IOR"].default_value
        c = nodo.inputs.get("Color")
        if c:
            acc["base"] = [acc["base"][k] * (1 - w) + c.default_value[k] * w for k in range(3)]
        return
    # Principled
    b = nodo.inputs
    misma_cola = nodo.id_data is acc.get("_arbol")
    if misma_cola:
        acc["principled"] = acc.get("principled") or nodo
    if "Base Color" in b:
        c = b["Base Color"]
        if not c.is_linked:
            acc["base"] = [acc["base"][k] * (1 - w) + c.default_value[k] * w for k in range(3)]
        elif w >= 0.5 and misma_cola:
            acc["color_link"] = c
    for nombre, clave in (("Metallic", "metallic"), ("Roughness", "rough"),
                          ("IOR", "ior"), ("Transmission Weight", "transmision")):
        if nombre in b:
            acc[clave] = acc.get(clave, 0.0) + float(b[nombre].default_value) * w
    if "Emission Color" in b:
        c = b["Emission Color"]
        acc["emi"] = [acc["emi"][k] + c.default_value[k] * w for k in range(3)]
    if "Emission Strength" in b:
        acc["fuerza"] += float(b["Emission Strength"].default_value) * w


class BLENDTRACE_OT_convertir_materiales(bpy.types.Operator):
    """Deja cada material con un solo Principled equivalente.

    Traduce Glass, Emission, Diffuse/Glossy, Mix Shader con Transparent y los
    Node Groups a un Principled con los mismos valores, para que el arbol se
    pueda editar como uno solo (y Cycles y DeluxeCore muestren lo mismo). No
    borra los nodos viejos: solo reconecta la salida.
    """

    bl_idname = "blendtrace.convertir_materiales"
    bl_label = "Convertir materiales a DeluxeCore"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        hechos = 0
        for mat in bpy.data.materials:
            try:
                if mat.use_nodes and _convertir_material(mat):
                    hechos += 1
            except Exception as exc:  # noqa: BLE001
                self.report({"WARNING"}, "DeluxeCore: %s: %s" % (mat.name, exc))
        self.report({"INFO"}, "DeluxeCore: %d materiales convertidos" % hechos)
        return {"FINISHED"}


def _convertir_material(mat):
    arbol = mat.node_tree
    salida = arbol.get_output_node("ALL")
    nodo_sup = _origen(salida.inputs.get("Surface")) if salida else None
    if nodo_sup is not None and nodo_sup.type == "BSDF_PRINCIPLED":
        return False                      # ya es un solo Principled
    sup = _superficie(arbol)
    if sup is None:
        return False
    acc = {"base": [0.8, 0.8, 0.8], "metallic": 0.0, "rough": 0.5,
           "ior": 1.45, "transmision": 0.0, "emi": [0.0, 0.0, 0.0], "fuerza": 0.0,
           "_arbol": arbol}
    _sumar(sup, 1.0, acc)
    principled = acc.get("principled")
    if principled is None:
        principled = arbol.nodes.new("ShaderNodeBsdfPrincipled")
        principled.location = (arbol.nodes.get("Material Output").location.x - 320,
                               arbol.nodes.get("Material Output").location.y)
    b = principled.inputs
    if "color_link" in acc:
        enlace = acc["color_link"]
        for l in list(b["Base Color"].links):
            arbol.links.remove(l)
        arbol.links.new(enlace.links[0].from_socket, b["Base Color"])
    else:
        b["Base Color"].default_value = (acc["base"][0], acc["base"][1], acc["base"][2], 1.0)
    if "Metallic" in b:
        b["Metallic"].default_value = min(1.0, max(0.0, acc["metallic"]))
    if "Roughness" in b:
        b["Roughness"].default_value = min(1.0, max(0.0, acc["rough"]))
    if "IOR" in b:
        b["IOR"].default_value = acc["ior"]
    if "Transmission Weight" in b:
        b["Transmission Weight"].default_value = min(1.0, max(0.0, acc["transmision"]))
    if "Emission Color" in b:
        b["Emission Color"].default_value = (acc["emi"][0], acc["emi"][1], acc["emi"][2], 1.0)
    if "Emission Strength" in b:
        b["Emission Strength"].default_value = acc["fuerza"]
    salida = arbol.get_output_node("ALL")
    for l in list(salida.inputs["Surface"].links):
        arbol.links.remove(l)
    arbol.links.new(principled.outputs[0], salida.inputs["Surface"])
    return True


class BlendTraceEngine(bpy.types.RenderEngine):
    bl_idname = "BLENDTRACE"      # id interno: no cambiar, los .blend guardan esto
    bl_label = "DeluxeCore"       # nombre visible en el selector de motor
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
                env["BTR_BOUNCES"] = str(int(getattr(escena, "blendtrace_rebotes", 8)))
                env["BTR_CLAMP_IND"] = str(float(getattr(escena, "blendtrace_clamp", 8.0)))
                env["BTR_VIEW_LAYER"] = depsgraph.view_layer.name
                export_cmd = [bpy.app.binary_path, '-b', snapshot, '--python-exit-code', '1',
                    '--python-expr', 'import bpy,os; bpy.context.scene.render.engine="CYCLES"; '
                    'bpy.context.window.view_layer=bpy.context.scene.view_layers[os.environ["BTR_VIEW_LAYER"]]',
                    '--python', exportador, '--', btr, str(spp)]
                # Exportar/hornear en otro proceso protege materiales, seleccion y motor.
                ruta_log = os.path.join(tmp, "render.log")
                for cmd, expected in ((export_cmd, btr),
                        ([binario, btr, exr, str(spp), str(ancho), str(alto)], exr)):
                    with open(ruta_log, "w+") as log, open(ruta_log, "rb") as lector:
                        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
                        # El motor escribe "pasada k/N\r" en cada pasada: se lee
                        # el log aparte (otro descriptor, no se pelea con el
                        # offset del hijo) y se mueve la barra de Blender. Sin
                        # esto el render era una espera a ciegas y cancelar no
                        # daba ninguna senal.
                        self.update_progress(0.0)
                        pos = 0
                        resto = ""
                        try:
                            while proc.poll() is None:
                                if self.test_break():
                                    proc.terminate()
                                    return
                                parte = b""
                                try:
                                    lector.seek(pos)
                                    parte = lector.read()
                                    pos = lector.tell()
                                except OSError:
                                    parte = b""
                                if parte:
                                    texto = resto + parte.decode("utf-8", "replace")
                                    corte = max(texto.rfind("\r"), texto.rfind("\n"))
                                    if corte >= 0:
                                        resto = texto[corte + 1:]
                                        for trozo in texto[:corte].replace("\r", "\n").split("\n"):
                                            m = re.search(r"pasada (\d+)/(\d+)", trozo)
                                            if m:
                                                total = max(1, int(m.group(2)))
                                                hechas = int(m.group(1))
                                                self.update_progress(min(1.0, hechas / total))
                                                # Blender rotula la linea como "Sample k/N": si se
                                                # manda el numero de PASADAS el usuario lee "16 de 16"
                                                # cuando pidio 64 muestras. Se informa en muestras.
                                                muestras = min(spp, int(round(spp * hechas / total)))
                                                self.update_stats("DeluxeCore", "muestra %d/%d" % (muestras, spp))
                                    else:
                                        resto = texto[-64:]
                                try:
                                    proc.wait(timeout=0.1)
                                except subprocess.TimeoutExpired:
                                    pass
                            self.update_progress(1.0)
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
                    # El volteo va SOLO en el motor (BTR_BLENDER_LAYER): hacerlo
                    # tambien aca invertia los pases de un canal (Depth/AO) y
                    # dejaba el Combined bien, con lo que el bug no se veia.
                    resultado.load_from_file(exr)
                finally:
                    self.end_result(resultado)
        except Exception as exc:
            self.report({"ERROR"}, "DeluxeCore: %s" % exc)

    def update_render_passes(self, scene, renderlayer):
        """Registra solo los pases marcados en View Layer > Passes.

        Antes se registraban los 12 siempre, aunque el usuario no los quisiera:
        el EXR salia con canales de mas y el compositor tenia que ignorarlos.
        Ahora manda la casilla nativa de Blender y BTR_PASSES se lo dice al
        binario para que ni siquiera los escriba.
        """
        self.register_pass(scene, renderlayer, "Combined", 4, "RGBA", "COLOR")
        activos = ["Combined"]
        # Noisy/Denoised Image acompanan al denoiser: sin el no existen.
        if getattr(scene, "blendtrace_denoise", True):
            self.register_pass(scene, renderlayer, "Noisy Image", 4, "RGBA", "COLOR")
            self.register_pass(scene, renderlayer, "Denoised Image", 4, "RGBA", "COLOR")
            activos += ["Noisy Image", "Denoised Image"]
        for bandera, nombre, ch, ids, kind in PASSES_OPCIONALES:
            if getattr(renderlayer, bandera, False):
                self.register_pass(scene, renderlayer, nombre, ch, ids, kind)
                activos.append(nombre)
        # Cryptomatte: son DOS opciones independientes (objeto y material).
        # Cada una pide sus capas (2 ids por capa RGBA) y su bloque en el
        # binario; apagada se manda 0 para que no reserve ni un byte.
        prof = int(getattr(renderlayer, "pass_cryptomatte_depth", 6) or 6)
        ranks = max(1, (prof + 1) // 2)
        for bandera, nombre in (("use_pass_cryptomatte_object", "CryptoObject"),
                                ("use_pass_cryptomatte_material", "CryptoMaterial")):
            activo = bool(getattr(renderlayer, bandera, False))
            if activo:
                for i in range(ranks):
                    self.register_pass(scene, renderlayer, "%s%02d" % (nombre, i),
                                       4, "RGBA", "COLOR")
                activos.append(nombre)
        os.environ["BTR_CRYPTO_OBJ"] = str(ranks) if getattr(
            renderlayer, "use_pass_cryptomatte_object", False) else "0"
        os.environ["BTR_CRYPTO_MAT"] = str(ranks) if getattr(
            renderlayer, "use_pass_cryptomatte_material", False) else "0"
        # El binario escribe solo estos canales (sin la variable, todos).
        os.environ["BTR_PASSES"] = ",".join(activos)


# Pases opcionales: bandera nativa del View Layer -> nombre del pase.
# Combined y Noisy/Denoised se registran aparte (siempre / con el denoiser).
PASSES_OPCIONALES = (
    ("use_pass_diffuse_direct", "DiffDir", 3, "RGB", "COLOR"),
    ("use_pass_diffuse_indirect", "DiffInd", 3, "RGB", "COLOR"),
    ("use_pass_diffuse_color", "DiffCol", 3, "RGB", "COLOR"),
    ("use_pass_glossy_direct", "GlossDir", 3, "RGB", "COLOR"),
    ("use_pass_glossy_indirect", "GlossInd", 3, "RGB", "COLOR"),
    ("use_pass_emit", "Emit", 3, "RGB", "COLOR"),
    ("use_pass_normal", "Normal", 3, "XYZ", "VECTOR"),
    ("use_pass_z", "Depth", 1, "Z", "VALUE"),
    ("use_pass_ambient_occlusion", "AO", 1, "R", "VALUE"),
)


class BlendTracePanel(bpy.types.Panel):
    bl_label = "DeluxeCore"
    bl_idname = "RENDER_PT_blendtrace"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "render"

    @classmethod
    def poll(cls, context):
        return context.scene.render.engine == "BLENDTRACE"

    def draw(self, context):
        self.layout.prop(context.scene, "blendtrace_spp")
        fila = self.layout.row(align=True)
        fila.prop(context.scene, "blendtrace_rebotes")
        fila.prop(context.scene, "blendtrace_clamp")
        self.layout.prop(context.scene, "blendtrace_denoise")
        self.layout.prop(context.scene.render, "film_transparent")
        self.layout.separator()
        self.layout.operator("blendtrace.convertir_materiales", icon="MATERIAL")
        # Los grafos procedurales de Base Color (Noise, Checker, Wave, Voronoi,
        # Gradient, Math, Map Range, Mix...) se compilan a bytecode y se
        # evaluan por impacto: no hace falta hornear nada para verlos nitidos.
        self.layout.label(text="Procedural base color runs on the GPU", icon="NODETREE")


class BLENDTRACE_OT_nuevo_material(bpy.types.Operator):
    """Crea un material con un Principled BSDF listo para DeluxeCore."""

    bl_idname = "blendtrace.nuevo_material"
    bl_label = "Crear material DeluxeCore"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mat = bpy.data.materials.new("DeluxeCore")
        mat.use_nodes = True
        arbol = mat.node_tree
        salida = arbol.get_output_node("ALL")
        principled = next((n for n in arbol.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if principled is None:
            principled = arbol.nodes.new("ShaderNodeBsdfPrincipled")
            if salida is not None:
                for enlace in list(salida.inputs["Surface"].links):
                    arbol.links.remove(enlace)
                arbol.links.new(principled.outputs[0], salida.inputs["Surface"])
        ob = getattr(context, "object", None)
        if ob is None:
            vl = getattr(context, "view_layer", None)
            ob = getattr(vl, "objects", None).active if vl is not None else None
        if ob is None:
            seleccion = list(getattr(context, "selected_objects", None) or [])
            ob = seleccion[0] if seleccion else None
        if ob is not None and hasattr(getattr(ob, "data", None), "materials"):
            if len(ob.material_slots) == 0:
                ob.data.materials.append(mat)
            else:
                indice = min(ob.active_material_index, len(ob.material_slots) - 1)
                ob.material_slots[indice].material = mat
        self.report({"INFO"}, "DeluxeCore: material creado")
        return {"FINISHED"}


class BlendTraceMaterialPanel(bpy.types.Panel):
    """Estado del material activo para DeluxeCore (Pestana de material)."""

    bl_label = "DeluxeCore"
    bl_idname = "MATERIAL_PT_deluxecore"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "material"

    @classmethod
    def poll(cls, context):
        return context.scene.render.engine == "BLENDTRACE"

    def draw(self, context):
        col = self.layout.column(align=True)
        mat = getattr(context, "material", None)
        nombres = {"principled": "Principled", "glass": "Glass", "emission": "Emission",
                   "transparent": "Transparent", "mix": "Mix Shader"}
        if mat is None:
            col.label(text="Sin material activo", icon="INFO")
        elif not mat.use_nodes or mat.node_tree is None:
            col.label(text="Material sin nodos", icon="ERROR")
        else:
            try:
                sup = _superficie(mat.node_tree)
            except Exception:
                sup = None
            if sup is None:
                col.label(text="Superficie no reconocida", icon="ERROR")
                col.label(text="Usa Principled, Glass, Emission o Mix Shader")
            else:
                col.label(text="Superficie: %s" % nombres.get(sup[0], sup[0]), icon="CHECKMARK")
        col.separator()
        col.label(text="DeluxeCore lee los nodos de Blender.")
        col.label(text="No hay un shader propietario.")
        col.operator("blendtrace.nuevo_material", icon="ADD")
        col.operator("blendtrace.convertir_materiales", icon="MATERIAL")


# Paneles NATIVOS que Blender registra solo para EEVEE/Workbench/Cycles. Con el
# id del motor fuera de su COMPAT_ENGINES quedan invisibles: eso dejaba Output
# Properties COMPLETAMENTE VACIO (resolucion, ruta, formato) y en View Layer
# solo la casilla de Cryptomatte. Los nombres cambian entre versiones (en 5.3
# los subpaneles de pases se llaman VIEWLAYER_PT_eevee_layer_passes_*), asi que
# se descubren por patron en vez de listarlos a mano.
def _iter_paneles():
    for nombre in dir(bpy.types):
        t = getattr(bpy.types, nombre)
        if isinstance(t, type) and issubclass(t, bpy.types.Panel):
            yield nombre, t


def _marcar_compat(agregar, filtro):
    tocados = []
    for nombre, t in _iter_paneles():
        if not filtro(nombre, t):
            continue
        ce = set(getattr(t, "COMPAT_ENGINES", ()) or ())
        if agregar == ("BLENDTRACE" in ce):
            continue
        if agregar:
            ce.add("BLENDTRACE")
        else:
            ce.discard("BLENDTRACE")
        try:
            t.COMPAT_ENGINES = ce
            tocados.append(nombre)
        except (AttributeError, TypeError):
            pass
    return tocados


def _es_panel_pases(nombre, t):
    # El nombre de la CLASE es el que aparece en bpy.types: los paneles del
    # nucleo no siempre exponen bl_idname como atributo de clase.
    return "layer_passes" in nombre


def _es_panel_salida(nombre, t):
    return (getattr(t, "bl_context", "") == "output"
            and nombre.startswith("RENDER_PT_"))


def _paneles_nativos(agregar):
    _marcar_compat(agregar, _es_panel_pases)
    _marcar_compat(agregar, _es_panel_salida)


def register():
    _paneles_nativos(True)
    bpy.utils.register_class(BlendTracePreferences)
    bpy.utils.register_class(BlendTraceEngine)
    bpy.utils.register_class(BlendTracePanel)
    bpy.utils.register_class(BLENDTRACE_OT_convertir_materiales)
    bpy.utils.register_class(BLENDTRACE_OT_nuevo_material)
    bpy.utils.register_class(BlendTraceMaterialPanel)
    bpy.types.Scene.blendtrace_denoise = bpy.props.BoolProperty(name="Denoise", default=True)
    bpy.types.Scene.blendtrace_spp = bpy.props.IntProperty(
        name="Muestras", default=64, min=1, max=4096,
        description="Muestras por pixel de DeluxeCore",
    )
    # Rebotes y clamp estaban solo como variable de entorno: habia que lanzar
    # Blender desde consola para cambiarlos.
    bpy.types.Scene.blendtrace_rebotes = bpy.props.IntProperty(
        name="Rebotes", default=8, min=1, max=64,
        description="Profundidad maxima de camino (BTR_BOUNCES)",
    )
    bpy.types.Scene.blendtrace_clamp = bpy.props.FloatProperty(
        name="Clamp indirecto", default=8.0, min=0.0, max=10000.0,
        description="Tope de la contribucion indirecta por muestra (BTR_CLAMP_IND). 0 = sin tope",
    )


def unregister():
    _paneles_nativos(False)
    del bpy.types.Scene.blendtrace_denoise
    del bpy.types.Scene.blendtrace_rebotes
    del bpy.types.Scene.blendtrace_clamp
    bpy.utils.unregister_class(BlendTraceMaterialPanel)
    bpy.utils.unregister_class(BLENDTRACE_OT_nuevo_material)
    bpy.utils.unregister_class(BLENDTRACE_OT_convertir_materiales)
    bpy.utils.unregister_class(BlendTracePanel)
    del bpy.types.Scene.blendtrace_spp
    bpy.utils.unregister_class(BlendTraceEngine)
    bpy.utils.unregister_class(BlendTracePreferences)


if __name__ == "__main__":
    register()

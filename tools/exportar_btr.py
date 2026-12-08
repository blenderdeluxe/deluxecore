"""
Exporta una escena de Blender a .btr (BlendTrace), formato binario simple.

Uso:
    blender -b escena.blend --python exportar_btr.py -- salida.btr [muestras]

Formato (little endian):
    "BTR1" u32
    u32 ancho, u32 alto, u32 muestras, u32 rebotes
    camara: 3f pos, 3f target, 3f up, f fov_y_grados
    mundo:  3f color, f fuerza
    materiales u32; c/u: 3f base, f metallic, f roughness, 3f emision, f fuerza, f subsurface
    mallas u32; c/u: u32 nverts, verts(3f pos, 3f normal), u32 ntris, tris(3u32 idx, u32 mat)
    luces u32; c/u: u32 tipo(0=area,1=punto,2=sol), 3f pos, 3f dir, 3f color,
                    f potencia, f tamano, f angulo
"""
import struct
import os
import sys
import math
import subprocess
import tempfile

# Tope de resolucion al hornear una textura en el .btr. Las de ambientcg suelen
# venir a 2048: recortarlas a 1024 era la mitad del detalle que se perdia.
TEX_MAX = int(os.environ.get("BTR_TEX_MAX", "8192"))

import bpy
from mathutils import Vector


def args():
    argv = sys.argv
    if "--" in argv:
        resto = argv[argv.index("--") + 1:]
    else:
        resto = []
    salida = resto[0] if resto else "/tmp/escena.btr"
    muestras = int(resto[1]) if len(resto) > 1 else 0
    return salida, muestras


def color_nodo(entrada, por_defecto=(0.8, 0.8, 0.8)):
    """Color de un socket: valor directo o promedio de la textura conectada."""
    if not entrada:
        return por_defecto
    if not entrada.is_linked:
        v = entrada.default_value
        return (v[0], v[1], v[2])
    nodo = entrada.links[0].from_node
    if nodo.type == "TEX_IMAGE" and nodo.image:
        px = list(nodo.image.pixels)
        if px:
            n = len(px) // 4
            paso = max(1, n // 4096)
            r = g = b = 0.0
            c = 0
            for i in range(0, n, paso):
                r += px[i * 4]
                g += px[i * 4 + 1]
                b += px[i * 4 + 2]
                c += 1
            if c:
                return (r / c, g / c, b / c)
    if nodo.type == "RGB":
        v = nodo.outputs[0].default_value
        return (v[0], v[1], v[2])
    return por_defecto


def material_de(mat):
    """Parametros del material en el formato del motor.

    Acepta Principled, Glass, Emission, Transparent, Diffuse y Glossy, y los
    combina si la superficie es un Mix/Add Shader (con Transparent = opacidad)
    o un Node Group (se aplana). Devuelve tambien la imagen del Fac cuando el
    Mix usa una textura (alpha cutout) y la transformacion de UV.
    """
    base = (0.8, 0.8, 0.8)
    metallic = 0.0
    rough = 0.5
    emision = (0.0, 0.0, 0.0)
    fuerza = 0.0
    subsurface = 0.0
    radio = 0.1
    transmision = 0.0
    ior = 1.45
    spec_level = 0.5
    coat_w, coat_rough, coat_ior, coat_tint = 0.0, 0.03, 1.5, (1.0, 1.0, 1.0)
    sheen_w, sheen_rough, sheen_tint = 0.0, 0.5, (1.0, 1.0, 1.0)
    alpha_img = None
    if mat and mat.use_nodes:
        sup = _superficie(mat)
        if sup is None:
            raise RuntimeError(
                "Material '%s': superficie no soportada. Usa Principled, Glass, "
                "Emission, Diffuse, Glossy o un Mix/Add Shader de esos nodos "
                "(un Node Group se aplana solo)." % mat.name)
        acc = {"transparente": 0.0, "_nombre": mat.name}
        _sumar_closure(sup, 1.0, acc)
        base = tuple(acc.get("base", base))
        metallic = acc.get("metallic", metallic)
        rough = acc.get("rough", rough)
        emision = tuple(acc.get("emi", emision))
        fuerza = acc.get("fuerza", fuerza)
        subsurface = acc.get("subsurface", subsurface)
        radio = acc.get("radio", radio)
        transmision = acc.get("transmision", transmision)
        ior = acc.get("ior", ior)
        spec_level = acc.get("spec_level", spec_level)
        coat_w = acc.get("coat_w", coat_w)
        coat_rough = acc.get("coat_rough", coat_rough)
        coat_ior = acc.get("coat_ior", coat_ior)
        coat_tint = acc.get("coat_tint", coat_tint)
        sheen_w = acc.get("sheen_w", sheen_w)
        sheen_rough = acc.get("sheen_rough", sheen_rough)
        sheen_tint = acc.get("sheen_tint", sheen_tint)
        alpha_img = acc.get("alfa_img")
    return (base, metallic, rough, emision, fuerza, subsurface, radio, transmision, ior,
            spec_level, coat_w, coat_rough, coat_ior, coat_tint, sheen_w, sheen_rough,
            sheen_tint, alpha_img, _uv_xform(mat))


def _sumar_closure(sup, w, acc):
    """Vuelca una closure (o una mezcla) en el acumulador con su peso."""
    clase = sup[0]
    if clase in ("mix", "add"):
        if clase == "add":
            _sumar_closure(sup[3], w, acc)
            _sumar_closure(sup[4], w, acc)
            return
        fac, a, b = sup[2], sup[3], sup[4]
        if not isinstance(fac, float):
            # Fac conectado a una textura: alpha cutout. El motor descarta el
            # texel cuando el alfa baja del corte; las dos ramas se suman con
            # peso 1 porque el corte decide por pixel.
            nodo_fac = fac
            if nodo_fac.type == "TEX_IMAGE" and nodo_fac.image:
                acc["alfa_img"] = nodo_fac.image
            _sumar_closure(a, w, acc)
            _sumar_closure(b, w, acc)
            return
        if a[0] == "transparent" or b[0] == "transparent":
            # Mix con Transparent a fac constante: el motor no tiene alfa
            # estocastico, asi que se exporta la rama opaca completa.
            otro = b if a[0] == "transparent" else a
            if 0.02 < fac < 0.98:
                print("BTR: material '%s' mezcla Transparent con fac=%.2f; "
                      "se exporta opaco (usa una textura en Fac para cutout)"
                      % (acc.get("_nombre", "?"), fac), flush=True)
            _sumar_closure(otro, w, acc)
            return
        _sumar_closure(a, w * (1.0 - fac), acc)
        _sumar_closure(b, w * fac, acc)
        return
    nodo = sup[1]
    if clase == "transparent":
        return                      # el Mix ya reparte el peso
    if clase == "emission":
        c = color_nodo(nodo.inputs.get("Color"), (1.0, 1.0, 1.0))
        f = nodo.inputs.get("Strength")
        e = (f.default_value if f else 1.0) * w
        acc["emi"] = tuple(acc.get("emi", (0, 0, 0))[k] + c[k] * w for k in range(3))
        acc["fuerza"] = acc.get("fuerza", 0.0) + e
        return
    if clase == "glass":
        acc["transmision"] = acc.get("transmision", 0.0) + w
        acc["ior"] = _leer(nodo, "IOR", acc.get("ior", 1.45))
        acc["rough"] = _leer(nodo, "Roughness", acc.get("rough", 0.05))
        acc["base"] = _mezcla(acc.get("base", (0.8, 0.8, 0.8)),
                              color_nodo(nodo.inputs.get("Color"), (1, 1, 1)), w)
        return
    if clase == "diffuse":
        acc["base"] = _mezcla(acc.get("base", (0.8, 0.8, 0.8)),
                              color_nodo(nodo.inputs.get("Color"), (0.8, 0.8, 0.8)), w)
        acc["metallic"] = acc.get("metallic", 0.0)
        return
    if clase == "glossy":
        acc["base"] = _mezcla(acc.get("base", (0.8, 0.8, 0.8)),
                              color_nodo(nodo.inputs.get("Color"), (1, 1, 1)), w)
        acc["metallic"] = 1.0
        acc["rough"] = _leer(nodo, "Roughness", acc.get("rough", 0.2))
        return
    # Principled: los campos del nodo, ponderados por el peso de la rama.
    base_n = color_nodo(nodo.inputs.get("Base Color"), (0.8, 0.8, 0.8))
    acc["base"] = _mezcla(acc.get("base", (0.8, 0.8, 0.8)), base_n, w)
    em = nodo.inputs.get("Emission Color") or nodo.inputs.get("Emission")
    if em:
        c = color_nodo(em, (0, 0, 0))
        acc["emi"] = tuple(acc.get("emi", (0, 0, 0))[k] + c[k] * w for k in range(3))
    e = nodo.inputs.get("Emission Strength")
    acc["fuerza"] = acc.get("fuerza", 0.0) + (e.default_value if e else 0.0) * w
    acc["metallic"] = acc.get("metallic", 0.0) + _leer(nodo, "Metallic", 0.0) * w
    acc["rough"] = acc.get("rough", 0.0) + _leer(nodo, "Roughness", 0.5) * w
    ss = nodo.inputs.get("Subsurface Weight")
    if ss:
        acc["subsurface"] = acc.get("subsurface", 0.0) + ss.default_value * w
    sr = nodo.inputs.get("Subsurface Radius")
    sc = nodo.inputs.get("Subsurface Scale")
    if sr:
        r = sr.default_value
        esc = sc.default_value if sc else 1.0
        acc["radio"] = (r[0] + r[1] + r[2]) / 3.0 * esc
    tw = nodo.inputs.get("Transmission Weight")
    if tw:
        acc["transmision"] = acc.get("transmision", 0.0) + tw.default_value * w
    acc["ior"] = _leer(nodo, "IOR", acc.get("ior", 1.45))
    sl = nodo.inputs.get("Specular IOR Level")
    if sl:
        acc["spec_level"] = acc.get("spec_level", 0.0) + sl.default_value * w
    cw = nodo.inputs.get("Coat Weight")
    if cw:
        acc["coat_w"] = acc.get("coat_w", 0.0) + cw.default_value * w
    cr = nodo.inputs.get("Coat Roughness")
    if cr:
        acc["coat_rough"] = cr.default_value
    ci = nodo.inputs.get("Coat IOR")
    if ci:
        acc["coat_ior"] = ci.default_value
    ct = nodo.inputs.get("Coat Tint")
    if ct:
        acc["coat_tint"] = color_nodo(ct, (1, 1, 1))
    sw = nodo.inputs.get("Sheen Weight")
    if sw:
        acc["sheen_w"] = acc.get("sheen_w", 0.0) + sw.default_value * w
    sr2 = nodo.inputs.get("Sheen Roughness")
    if sr2:
        acc["sheen_rough"] = sr2.default_value
    st = nodo.inputs.get("Sheen Tint")
    if st:
        acc["sheen_tint"] = color_nodo(st, (1, 1, 1))


def _leer(nodo, socket, defecto):
    entrada = nodo.inputs.get(socket)
    if entrada is None:
        return defecto
    return entrada.default_value


def _mezcla(a, b, w):
    return tuple(a[k] * (1.0 - w) + b[k] * w for k in range(3))


def _principled(mat):
    """Nodo BSDF de la superficie, para leer texturas y procedurales.

    Con Mix Shader se prefiere la rama que no sea Transparent. Devuelve None
    si el material no tiene ninguno (emision/vidrio puros): sus texturas no se
    exportan, pero el material se escribe igual.
    """
    return _bsdf_de(_superficie(mat))


def _bsdf_de(sup):
    if sup is None:
        return None
    if sup[0] in ("mix", "add"):
        a, b = sup[3], sup[4]
        if a[0] == "transparent":
            return _bsdf_de(b)
        if b[0] == "transparent":
            return _bsdf_de(a)
        return _bsdf_de(a) or _bsdf_de(b)
    return sup[1]



HORNEADAS = {}


def _sock(nodo, ident):
    for s in nodo.inputs:
        if s.identifier == ident:
            return s
    return None


_CLOSURES = {
    "BSDF_PRINCIPLED": "principled",
    "BSDF_GLASS": "glass",
    "EMISSION": "emission",
    "BSDF_EMISSION": "emission",
    "BSDF_TRANSPARENT": "transparent",
    "BSDF_DIFFUSE": "diffuse",
    "BSDF_GLOSSY": "glossy",
}


def _salida_grupo(nodo):
    """Nodo conectado a la salida Surface de un Node Group."""
    arbol = getattr(nodo, "node_tree", None)
    if not arbol:
        return None
    for n in arbol.nodes:
        if n.type == "GROUP_OUTPUT":
            return _origen(n.inputs.get("Surface"))
    return None


def _closure(nodo, prof=0):
    """Aplana la superficie a una closure simple.

    Devuelve ('principled'|'glass'|'emission'|'transparent'|'diffuse'|'glossy',
    nodo) o ('mix'|'add', nodo, fac, a, b) con fac None si viene de una textura.
    Un Node Group se sigue por su salida Surface.
    """
    if nodo is None or prof > 8:
        return None
    if nodo.type == "GROUP":
        return _closure(_salida_grupo(nodo), prof + 1)
    if nodo.type in _CLOSURES:
        return (_CLOSURES[nodo.type], nodo)
    if nodo.type in ("MIX_SHADER", "ADD_SHADER"):
        if nodo.type == "MIX_SHADER":
            # inputs: 0 = Fac, 1 y 2 = Shader
            a = _closure(_origen(nodo.inputs[1]), prof + 1)
            b = _closure(_origen(nodo.inputs[2]), prof + 1)
            fac = 0.5
            entrada = nodo.inputs[0]
            if entrada.is_linked:
                fac = _origen(entrada)   # textura: se resuelve como cutout
            else:
                fac = float(entrada.default_value)
        else:
            a = _closure(_origen(nodo.inputs[0]), prof + 1)
            b = _closure(_origen(nodo.inputs[1]), prof + 1)
            fac = 1.0
        if a is None or b is None:
            return None
        return ("mix" if nodo.type == "MIX_SHADER" else "add", nodo, fac, a, b)
    return None


def _superficie(mat):
    if not mat or not mat.use_nodes:
        return None
    output = mat.node_tree.get_output_node('ALL')
    if not output:
        return None
    return _closure(_origen(output.inputs.get("Surface")))


def _uv_xform(mat):
    """(escala_u, escala_v, offset_u, offset_v) del nodo Mapping del material."""
    if not mat or not mat.use_nodes:
        return (1.0, 1.0, 0.0, 0.0)
    for n in mat.node_tree.nodes:
        if n.type == "MAPPING":
            s = n.inputs.get("Scale")
            l = n.inputs.get("Location")
            if s and l:
                return (float(s.default_value[0]), float(s.default_value[1]),
                        float(l.default_value[0]), float(l.default_value[1]))
    return (1.0, 1.0, 0.0, 0.0)


def _origen(socket):
    """Sigue el enlace real, incluyendo reroutes; ignora nodos desconectados."""
    seen = set()
    while socket and socket.is_linked:
        node = socket.links[0].from_node
        if node.type != 'REROUTE':
            return node
        if node.as_pointer() in seen:
            raise RuntimeError("Ciclo de reroutes")
        seen.add(node.as_pointer())
        socket = node.inputs[0]
    return None


def _hornear_world(escena):
    """Evalua el World con Blender en un proceso aislado, sin tocar la escena.

    Es un mapa HDR de compatibilidad (Nishita, Mapping, Mix, grupos), no un
    modelo atmosferico propio. El trazado de la escena sigue siendo BlendTrace.
    """
    tam = max(64, int(os.environ.get("BTR_ENV_MAX", "2048")))
    temporal = bpy.data.scenes.new("BlendTrace World Bake")
    camera_data = bpy.data.cameras.new("BlendTrace World Bake")
    camera = bpy.data.objects.new("BlendTrace World Bake", camera_data)
    temporal.collection.objects.link(camera)
    temporal.camera = camera
    temporal.world = escena.world
    camera.rotation_euler = (math.pi / 2, 0, -math.pi / 2)
    camera_data.type = 'PANO'
    if hasattr(camera_data, 'panorama_type'):
        camera_data.panorama_type = 'EQUIRECTANGULAR'
    else:
        camera_data.cycles.panorama_type = 'EQUIRECTANGULAR'
    temporal.render.engine = 'CYCLES'
    temporal.cycles.samples = max(1, int(os.environ.get('BTR_ENV_SAMPLES', '16')))
    temporal.cycles.use_denoising = False
    temporal.render.resolution_x = tam
    temporal.render.resolution_y = tam // 2
    temporal.render.resolution_percentage = 100
    temporal.render.image_settings.file_format = 'OPEN_EXR'
    temporal.render.image_settings.color_depth = '32'
    temporal.render.image_settings.color_mode = 'RGB'
    temporal.frame_set(escena.frame_current, subframe=escena.frame_subframe)
    try:
        with tempfile.TemporaryDirectory(prefix='btr_world_') as tmp:
            blend = os.path.join(tmp, 'world.blend')
            exr = os.path.join(tmp, 'world.exr')
            temporal.render.filepath = exr
            bpy.data.libraries.write(blend, {temporal}, path_remap='ABSOLUTE')
            print('BTR: horneando World conectado a HDR %dx%d' % (tam, tam // 2), flush=True)
            proc = subprocess.run([bpy.app.binary_path, '-b', blend, '--python-exit-code', '1',
                '--python-expr', 'import bpy; bpy.ops.render.render(write_still=True)'],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            if proc.returncode or not os.path.isfile(exr):
                raise RuntimeError('No se pudo hornear World: ' + proc.stdout[-2000:])
            image = bpy.data.images.load(exr, check_existing=False)
            image.pack()  # conservar pixeles despues de borrar el temporal
            return image
    finally:
        bpy.data.scenes.remove(temporal)
        bpy.data.objects.remove(camera, do_unlink=True)
        bpy.data.cameras.remove(camera_data)


def mundo_de(escena):
    world = escena.world
    if world is None:
        return (0.0, 0.0, 0.0), 0.0, None
    if not world.use_nodes:
        return tuple(world.color), 1.0, None
    output = world.node_tree.get_output_node('ALL')
    if output is None:
        return (0.0, 0.0, 0.0), 0.0, None
    if output.inputs['Volume'].is_linked:
        raise RuntimeError('World Volume por nodos aun no soportado')
    node = _origen(output.inputs['Surface'])
    if node is None:
        return (0.0, 0.0, 0.0), 0.0, None
    if node.type == 'BACKGROUND' and not node.inputs['Strength'].is_linked:
        strength = node.inputs['Strength'].default_value
        source = _origen(node.inputs['Color'])
        if source is None:
            return tuple(node.inputs['Color'].default_value[:3]), strength, None
        if (source.type == 'TEX_ENVIRONMENT' and source.image and
                source.projection == 'EQUIRECTANGULAR' and not source.inputs['Vector'].is_linked):
            return (1.0, 1.0, 1.0), strength, source.image
    # Un mapa no puede representar iluminacion distinta segun el tipo de rayo.
    def verificar(tree, seen):
        if tree.as_pointer() in seen:
            return
        seen.add(tree.as_pointer())
        for n in tree.nodes:
            if n.type == 'LIGHT_PATH':
                raise RuntimeError('World con Light Path aun no soportado por el mapa HDR')
            if n.type == 'GROUP' and n.node_tree:
                verificar(n.node_tree, seen)
    verificar(world.node_tree, set())
    return (1.0, 1.0, 1.0), 1.0, _hornear_world(escena)


def necesita_horneado(mat):
    """Base Color conectado a algo que no es una sola Image Texture."""
    b = _principled(mat)
    if not b:
        return False
    ent = b.inputs.get("Base Color")
    if not ent or not ent.is_linked:
        return False
    origen = ent.links[0].from_node
    return not (origen.type == "TEX_IMAGE" and origen.image)


def hornear_socket(ob, mat, socket, tam=512):
    """Hornea el arbol de Base Color (noise, ramps, mapping, mix...) a una imagen.

    Se sustituye la salida por un Emission con el socket pedido y se hace un
    bake EMIT: asi Blender evalua exactamente sus propios nodos.
    """
    copia = mat.copy()
    nt = copia.node_tree
    b = _principled(copia)
    salida = nt.get_output_node('ALL')
    if not b or not salida:
        return None
    ent = b.inputs.get(socket)
    if ent is None:
        return None
    emi = nt.nodes.new("ShaderNodeEmission")
    if ent.is_linked:
        nt.links.new(ent.links[0].from_socket, emi.inputs["Color"])
    else:
        emi.inputs["Color"].default_value = ent.default_value
    nt.links.new(emi.outputs["Emission"], salida.inputs["Surface"])

    img = bpy.data.images.new("bake_%s_%s" % (mat.name, socket), tam, tam, alpha=False)
    try:
        img.colorspace_settings.name = "Non-Color"
    except Exception:
        pass
    nodo = nt.nodes.new("ShaderNodeTexImage")
    nodo.image = img
    nt.nodes.active = nodo

    idx = None
    for i, ms in enumerate(ob.material_slots):
        if ms.material == mat:
            idx = i
            break
    if idx is None:
        return None
    ob.material_slots[idx].material = copia

    esc = bpy.context.scene
    esc.render.engine = "CYCLES"
    try:
        esc.cycles.device = "CPU"
        esc.cycles.samples = 1
    except Exception:
        pass
    esc.render.bake.use_clear = True
    esc.render.bake.margin = 4

    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    ok = True
    try:
        bpy.ops.object.bake(type="EMIT")
    except Exception as e:
        print("BTR: bake fallo en", mat.name, e)
        ok = False

    ob.material_slots[idx].material = mat
    if not ok:
        bpy.data.images.remove(img)
        return None
    img.pack()
    try:
        import numpy as _np
        px = _np.array(img.pixels[:], dtype=_np.float32).reshape(-1, 4)[:, :3]
        print("BTR: bake %s/%s min=%.3f max=%.3f desv=%.4f" %
              (mat.name, socket, px.min(), px.max(), px.std()))
    except Exception as e:
        print("BTR: no pude medir el bake", e)
    return img


def canal_de(mat, socket):
    """Imagen horneada o Image Texture conectada a un socket escalar."""
    if mat and HORNEADAS.get(mat.name, {}).get({"Roughness": "rough", "Metallic": "metal"}.get(socket, "")):
        return HORNEADAS[mat.name][{"Roughness": "rough", "Metallic": "metal"}[socket]]
    b = _principled(mat)
    if not b:
        return None
    ent = b.inputs.get(socket)
    if ent and ent.is_linked:
        o = ent.links[0].from_node
        if o.type == "TEX_IMAGE" and o.image:
            return o.image
    return None



PROCEDURALES = {}


def _coord_de(nodo):
    """Devuelve (tipo, loc, rot, scale) siguiendo Mapping hasta TexCoord."""
    loc = (0.0, 0.0, 0.0)
    rot = (0.0, 0.0, 0.0)
    sc = (1.0, 1.0, 1.0)
    coord = 1  # por defecto Generated
    if nodo is None:
        return coord, loc, rot, sc
    if nodo.type == "MAPPING":
        loc = tuple(nodo.inputs["Location"].default_value)
        rot = tuple(nodo.inputs["Rotation"].default_value)
        sc = tuple(nodo.inputs["Scale"].default_value)
        ent = nodo.inputs["Vector"]
        if ent.is_linked:
            return _coord_de(ent.links[0].from_node)[0], loc, rot, sc
        return coord, loc, rot, sc
    if nodo.type == "TEX_COORD":
        if nodo.outputs["UV"].is_linked:
            coord = 0
        elif nodo.outputs["Object"].is_linked:
            coord = 2
        else:
            coord = 1
    return coord, loc, rot, sc


def _noise_de(nodo):
    d = {"scale": 5.0, "detail": 2.0, "rough": 0.5, "dist": 0.0, "lac": 2.0, "w": 0.0}
    if nodo is not None and nodo.type == "TEX_NOISE":
        d["scale"] = nodo.inputs["Scale"].default_value
        d["detail"] = nodo.inputs["Detail"].default_value
        d["rough"] = nodo.inputs["Roughness"].default_value
        d["dist"] = nodo.inputs["Distortion"].default_value
        if "Lacunarity" in nodo.inputs:
            d["lac"] = nodo.inputs["Lacunarity"].default_value
        if "W" in nodo.inputs and nodo.inputs["W"].is_linked is False:
            d["w"] = nodo.inputs["W"].default_value
    return d


def detectar_procedural(mat, socket="Base Color"):
    """Base Color <- [ColorRamp|Mix] <- Noise <- [Mapping] <- TexCoord."""
    b = _principled(mat)
    if not b:
        return None
    ent = b.inputs.get(socket)
    if not ent or not ent.is_linked:
        return None
    nodo = ent.links[0].from_node
    paradas = []
    tipo = 0
    mixa = (0.0, 0.0, 0.0)
    mixb = (0.0, 0.0, 0.0)
    modo_rampa, color_rampa, hue_rampa = "LINEAR", "RGB", "NEAR"

    def _leer_rampa(ramp):
        nonlocal modo_rampa, color_rampa, hue_rampa
        modo_rampa = getattr(ramp, "interpolation", "LINEAR")
        color_rampa = getattr(ramp, "color_mode", "RGB")
        hue_rampa = getattr(ramp, "hue_interpolation", "NEAR")

    if nodo.type == "VALTORGB":
        _leer_rampa(nodo.color_ramp)
        for el in nodo.color_ramp.elements:
            paradas.append((el.position, tuple(el.color[:3])))
        e = nodo.inputs["Fac"]
        nodo = e.links[0].from_node if e.is_linked else None
    elif nodo.type == "MIX" and nodo.data_type == "RGBA":
        tipo = 1
        sa, sb = _sock(nodo, "A_Color"), _sock(nodo, "B_Color")
        mixa = tuple(sa.default_value[:3]) if sa else (0.0, 0.0, 0.0)
        mixb = tuple(sb.default_value[:3]) if sb else (1.0, 1.0, 1.0)
        e = _sock(nodo, "Factor_Float") or nodo.inputs["Factor"]
        nodo = e.links[0].from_node if e.is_linked else None
        if nodo is not None and nodo.type == "VALTORGB":
            _leer_rampa(nodo.color_ramp)
            for el in nodo.color_ramp.elements:
                paradas.append((el.position, tuple(el.color[:3])))
            e = nodo.inputs["Fac"]
            nodo = e.links[0].from_node if e.is_linked else None
    if nodo is None or nodo.type != "TEX_NOISE":
        return None
    noise = _noise_de(nodo)
    vec = nodo.inputs["Vector"]
    coord, loc, rot, sc = _coord_de(vec.links[0].from_node if vec.is_linked else None)
    return {"coord": coord, "loc": loc, "rot": rot, "scale": sc,
            "noise": noise, "paradas": paradas[:8], "tipo": tipo,
            "mixa": mixa, "mixb": mixb,
            "modo_rampa": {"LINEAR": 0, "CONSTANT": 1, "EASE": 2,
                           "B_SPLINE": 3, "CARDINAL": 4}.get(modo_rampa, 0),
            "color_rampa": {"RGB": 0, "HSV": 1, "HSL": 2}.get(color_rampa, 0),
            "hue_rampa": {"NEAR": 0, "FAR": 1, "CW": 2, "CCW": 3}.get(hue_rampa, 0)}


# ---------------------------------------------------------------- VM de nodos
# Primer tramo de la maquina virtual: SetC, Coord, Mapping, Checker, Ramp, Noise
# y BW. Cada instruccion son 8 floats: op, dst, s1, s2, s3, const_off, p1, p2.
VM_MAX_REGS = 16
VM_OPS = {"SETC": 1, "COORD": 2, "MAPPING": 3, "CHECKER": 4, "RAMP": 5,
          "NOISE": 6, "BW": 7, "MATH": 8, "VECT": 9, "MAPR": 10, "CLAMP": 11,
          "SEPA": 12, "COMB": 13, "GEOM": 19, "MIXC": 20, "HSV": 21,
          "INVERT": 22, "GRAD": 23, "WAVE": 24, "VORONOI": 25,
          "BRIGHT": 27, "GAMMA": 28, "BRICK": 29, "MUSGRAVE": 26}

# Operaciones de ShaderNodeMath -> indice del interprete (trace.comp, op 8)
MATH_OPS = {"ADD": 0, "SUBTRACT": 1, "MULTIPLY": 2, "DIVIDE": 3, "POWER": 4,
            "LOGARITHM": 5, "SQRT": 6, "ABSOLUTE": 7, "EXPONENT": 8,
            "MINIMUM": 9, "MAXIMUM": 10, "LESS_THAN": 11, "GREATER_THAN": 12,
            "SIGN": 13, "ROUND": 14, "FLOOR": 15, "CEIL": 16, "FRACT": 17,
            "MODULO": 18, "SINE": 19, "COSINE": 20, "TANGENT": 21,
            "ARCTAN2": 22, "MULTIPLY_ADD": 23}
# ShaderNodeVectorMath -> indice (trace.comp, op 9)
VECT_OPS = {"ADD": 0, "SUBTRACT": 1, "MULTIPLY": 2, "DIVIDE": 3, "CROSS_PRODUCT": 4,
            "PROJECT": 5, "REFLECT": 6, "DOT_PRODUCT": 7, "DISTANCE": 8,
            "LENGTH": 9, "NORMALIZE": 10, "FLOOR": 11, "CEIL": 12, "ABSOLUTE": 13,
            "FRACTION": 14, "MINIMUM": 15, "MAXIMUM": 16, "SCALE": 17}
VM = {}          # nombre de material -> (instr_off, n_instr, out_reg)
VM2 = {}         # nombre de material -> (instr_off, n_instr, out_reg, socket)
VM3 = {}         # nombre de material -> (instr_off, n_instr, out_reg, fuerza)  BTRH
# socket del segundo programa: 0 = Roughness, 1 = Metallic
VM_INSTR = []    # floats
VM_CONST = []    # floats


class _VM:
    def __init__(self):
        self.instr = []
        self.consts = []
        self.n = 0

    def reg(self):
        r = self.n
        self.n += 1
        if self.n > VM_MAX_REGS:
            raise ValueError("grafo demasiado grande para la VM")
        return r

    def const(self, vals):
        off = len(self.consts)
        self.consts.extend(float(v) for v in vals)
        return off

    def emit(self, op, dst, s1=-1, s2=-1, s3=-1, coff=-1, p1=0.0, p2=0.0):
        self.instr.extend([float(VM_OPS[op]), float(dst), float(s1), float(s2),
                           float(s3), float(coff), float(p1), float(p2)])


def _color_socket(sock):
    if sock is None or sock.is_linked:
        return None
    return tuple(sock.default_value[:3])


def _sock_valor(sock, defecto=0.0):
    """Valor escalar de un socket sin enlazar."""
    if sock is None or sock.is_linked:
        return float(defecto)
    v = sock.default_value
    return float(v[0]) if hasattr(v, "__len__") else float(v)


def _compilar_vec(vm, sock):
    """TexCoord o Mapping -> registro con el vector."""
    if sock is None or not sock.is_linked:
        return None
    nodo = sock.links[0].from_node
    if nodo.type == "MAPPING":
        loc = tuple(nodo.inputs["Location"].default_value)
        rot = tuple(nodo.inputs["Rotation"].default_value)
        sc = tuple(nodo.inputs["Scale"].default_value)
        base = _compilar_vector(vm, nodo.inputs["Vector"])
        if base is None:
            return None
        d = vm.reg()
        vm.emit("MAPPING", d, base, coff=vm.const(list(loc) + list(rot) + list(sc)))
        return d
    if nodo.type == "TEX_COORD":
        if nodo.outputs["Object"].is_linked:
            modo = 2
        elif nodo.outputs["UV"].is_linked:
            modo = 0
        elif nodo.outputs["Generated"].is_linked:
            modo = 1
        else:
            return None
        d = vm.reg()
        vm.emit("COORD", d, p1=modo)
        return d
    return None


def _const_vec(vm, v):
    d = vm.reg()
    vm.emit("SETC", d, coff=vm.const([float(v[0]), float(v[1]), float(v[2])]))
    return d


def _const_scalar(vm, x):
    return _const_vec(vm, (x, x, x))


def _compilar_vector(vm, sock):
    """Socket de vector -> registro con xyz."""
    if sock is None:
        return None
    if not sock.is_linked:
        v = sock.default_value
        if hasattr(v, "__len__"):
            return _const_vec(vm, v[:3])
        return _const_scalar(vm, v)
    nodo = sock.links[0].from_node
    if nodo.type in ("TEX_COORD", "MAPPING"):
        return _compilar_vec(vm, sock)
    if nodo.type == "COMBINE_XYZ":
        x = _compilar_scalar(vm, nodo.inputs[0])
        y = _compilar_scalar(vm, nodo.inputs[1])
        z = _compilar_scalar(vm, nodo.inputs[2])
        if x is None or y is None or z is None:
            return None
        d = vm.reg()
        vm.emit("COMB", d, x, y, z)
        return d
    if nodo.type == "VECT_MATH":
        op = VECT_OPS.get(nodo.operation)
        if op is None:
            return None
        a = _compilar_vector(vm, nodo.inputs[0])
        if a is None:
            return None
        entradas = [e for e in nodo.inputs if e.enabled]
        if op == 17:                       # SCALE: segundo socket escalar
            b = _compilar_scalar(vm, entradas[-1] if entradas else nodo.inputs[1])
            if b is None:
                return None
            d = vm.reg()
            vm.emit("VECT", d, a, b, coff=vm.const([0.0]), p1=op)
            return d
        b = _compilar_vector(vm, nodo.inputs[1])
        if b is None:
            return None
        d = vm.reg()
        vm.emit("VECT", d, a, b, p1=op)
        return d
    if nodo.type == "NEW_GEOMETRY":
        nombre = sock.name
        idx = {"Position": 0, "Normal": 1, "Incoming": 2}.get(nombre, 0)
        d = vm.reg()
        vm.emit("GEOM", d, p1=idx)
        return d
    if nodo.type == "SEPARATE_XYZ":
        pass
    return None


def _compilar_scalar(vm, sock):
    """Color o Fac de un nodo -> registro cuyo .x es el escalar."""
    if sock is None:
        return None
    if not sock.is_linked:
        return _const_scalar(vm, _sock_valor(sock))
    nodo = sock.links[0].from_node
    if nodo.type == "TEX_CHECKER":
        col = _compilar_color(vm, nodo)
        if col is None:
            return None
        d = vm.reg()
        vm.emit("BW", d, col)
        return d
    if nodo.type == "TEX_NOISE":
        vec = _compilar_vector(vm, nodo.inputs["Vector"])
        if vec is None:
            return None
        # Blender 4.1+ metio los tipos de Musgrave dentro del nodo Noise.
        # Multifractal y multifractal con crestas se aproximan con el fractal
        # elevado a "Dimension" (op 26); FBM sigue por el camino exacto.
        tipo = getattr(nodo, "noise_type", "FBM")
        if tipo in ("MULTIFRACTAL", "RIDGED_MULTIFRACTAL", "HYBRID_MULTIFRACTAL"):
            dim = _sock_valor(nodo.inputs.get("Dimension"), 2.0)
            d = vm.reg()
            vm.emit("MUSGRAVE", d, vec, coff=vm.const([
                _sock_valor(nodo.inputs["Scale"], 5.0),
                _sock_valor(nodo.inputs["Detail"], 2.0),
                dim]))
            return d
        d = vm.reg()
        vm.emit("NOISE", d, vec, coff=vm.const([
            _sock_valor(nodo.inputs["Scale"], 5.0),
            _sock_valor(nodo.inputs["Detail"], 2.0),
            _sock_valor(nodo.inputs["Roughness"], 0.5),
            _sock_valor(nodo.inputs["Distortion"], 0.0)]))
        return d
    if nodo.type == "VALTORGB":
        fac = _compilar_scalar(vm, nodo.inputs["Fac"])
        if fac is None:
            return None
        col = _rampa(vm, nodo, fac)
        d = vm.reg()
        vm.emit("BW", d, col)
        return d
    if nodo.type == "MATH":
        op = MATH_OPS.get(nodo.operation)
        if op is None:
            return None
        a = _compilar_scalar(vm, nodo.inputs[0])
        b = _compilar_scalar(vm, nodo.inputs[1])
        if a is None or b is None:
            return None
        s3 = -1
        if op == 23:                       # MULTIPLY_ADD: A*B + C
            s3 = _compilar_scalar(vm, nodo.inputs[2])
            if s3 is None:
                return None
        usa = bool(getattr(nodo, "use_clamp", False))
        cm, cmin, cmax = (3, 0.0, 1.0) if usa else (0, 0.0, 0.0)
        d = vm.reg()
        vm.emit("MATH", d, a, b, s3, vm.const([0.0, 0.0, cmin, cmax]), p1=op, p2=cm)
        return d
    if nodo.type == "MAP_RANGE":
        for nombre in ("From Min", "From Max", "To Min", "To Max"):
            e = nodo.inputs.get(nombre)
            if e is not None and e.is_linked:
                return None
        v = _compilar_scalar(vm, nodo.inputs["Value"])
        if v is None:
            return None
        def val(nombre, defec):
            e = nodo.inputs.get(nombre)
            return _sock_valor(e, defec) if e is not None else float(defec)
        d = vm.reg()
        vm.emit("MAPR", d, v, coff=vm.const([
            val("From Min", 0.0), val("From Max", 1.0),
            val("To Min", 0.0), val("To Max", 1.0),
            1.0 if getattr(nodo, "clamp", True) else 0.0]))
        return d
    if nodo.type == "CLAMP":
        for nombre in ("Min", "Max"):
            e = nodo.inputs.get(nombre)
            if e is not None and e.is_linked:
                return None
        v = _compilar_scalar(vm, nodo.inputs["Value"])
        if v is None:
            return None
        d = vm.reg()
        vm.emit("CLAMP", d, v, coff=vm.const([_sock_valor(nodo.inputs["Min"], 0.0),
                                              _sock_valor(nodo.inputs["Max"], 1.0)]))
        return d
    if nodo.type == "SEPARATE_XYZ":
        vec = _compilar_vector(vm, nodo.inputs["Vector"])
        if vec is None:
            return None
        canal = {"X": 0, "Y": 1, "Z": 2}.get(sock.name, 0)
        d = vm.reg()
        vm.emit("SEPA", d, vec, p1=canal)
        return d
    if nodo.type in ("HUE_SAT", "INVERT", "TEX_WAVE", "TEX_VORONOI", "TEX_GRADIENT",
                     "BRIGHTCONTRAST", "GAMMA", "TEX_BRICK"):
        col = _compilar_color(vm, nodo)
        if col is None:
            return None
        d = vm.reg()
        vm.emit("BW", d, col)
        return d
    return None


def _rampa(vm, nodo, fac):
    paradas = nodo.color_ramp.elements
    n = min(8, len(paradas))
    modo = {"LINEAR": 0, "CONSTANT": 1}.get(getattr(nodo.color_ramp, "interpolation", "LINEAR"), 0)
    vals = [float(n), float(modo), 0.0, 0.0]
    for el in list(paradas)[:n]:
        vals.extend([float(el.position)] + [float(c) for c in el.color[:3]])
    d = vm.reg()
    vm.emit("RAMP", d, fac, coff=vm.const(vals))
    return d


MEZCLAS = {"MIX": 0, "ADD": 1, "MULTIPLY": 2, "SCREEN": 3, "OVERLAY": 4,
           "DIFFERENCE": 5, "DARKEN": 6, "LIGHTEN": 7}


def _sock_nodo(nodo, nombre, respaldo=None):
    """Socket por identificador estable ("A_Color"), con respaldo por nombre."""
    for e in nodo.inputs:
        if e.identifier == nombre:
            return e
    if respaldo:
        for e in nodo.inputs:
            if e.identifier == respaldo:
                return e
        return nodo.inputs.get(respaldo)
    return None


def _compilar_color(vm, nodo):
    if nodo is None:
        return None
    if nodo.type == "TEX_CHECKER":
        vec = _compilar_vector(vm, nodo.inputs["Vector"])
        if vec is None:
            return None
        c1 = _color_socket(nodo.inputs["Color1"]) or (0.0, 0.0, 0.0)
        c2 = _color_socket(nodo.inputs["Color2"]) or (1.0, 1.0, 1.0)
        d = vm.reg()
        vm.emit("CHECKER", d, vec, coff=vm.const(
            [_sock_valor(nodo.inputs["Scale"], 5.0)] + list(c1) + list(c2)))
        return d
    if nodo.type == "VALTORGB":
        fac = _compilar_scalar(vm, nodo.inputs["Fac"])
        if fac is None:
            return None
        return _rampa(vm, nodo, fac)
    if nodo.type == "MIX" and getattr(nodo, "data_type", "") == "RGBA":
        fac = _compilar_scalar(vm, _sock_nodo(nodo, "Factor_Float", "Factor"))
        a = _compilar_color(vm, _sock_nodo(nodo, "A_Color", "A").links[0].from_node) \
            if _sock_nodo(nodo, "A_Color", "A").is_linked else \
            _const_vec(vm, _color_socket(_sock_nodo(nodo, "A_Color", "A")) or (0, 0, 0))
        b_sock = _sock_nodo(nodo, "B_Color", "B")
        b = _compilar_color(vm, b_sock.links[0].from_node) if b_sock.is_linked else \
            _const_vec(vm, _color_socket(b_sock) or (1, 1, 1))
        if fac is None or a is None or b is None:
            return None
        d = vm.reg()
        vm.emit("MIXC", d, fac, a, b, p1=MEZCLAS.get(getattr(nodo, "blend_type", "MIX"), 0))
        return d
    if nodo.type == "HUE_SAT":
        col = _compilar_color(vm, nodo.inputs["Color"].links[0].from_node) \
            if nodo.inputs["Color"].is_linked else \
            _const_vec(vm, _color_socket(nodo.inputs["Color"]) or (1, 1, 1))
        if col is None:
            return None
        d = vm.reg()
        vm.emit("HSV", d, col, coff=vm.const([
            _sock_valor(nodo.inputs["Hue"], 0.5) - 0.5,
            _sock_valor(nodo.inputs["Saturation"], 1.0) - 1.0,
            _sock_valor(nodo.inputs["Value"], 1.0) - 1.0,
            _sock_valor(nodo.inputs["Fac"], 1.0)]))
        return d
    if nodo.type == "INVERT":
        col = _compilar_color(vm, nodo.inputs["Color"].links[0].from_node) \
            if nodo.inputs["Color"].is_linked else \
            _const_vec(vm, _color_socket(nodo.inputs["Color"]) or (0, 0, 0))
        if col is None:
            return None
        d = vm.reg()
        vm.emit("INVERT", d, col, coff=vm.const([_sock_valor(nodo.inputs["Fac"], 1.0)]))
        return d
    if nodo.type == "TEX_GRADIENT":
        vec = _compilar_vector(vm, nodo.inputs["Vector"])
        if vec is None:
            return None
        tipo = {"LINEAR": 0, "QUADRATIC": 1, "EASING": 2, "DIAGONAL": 3,
                "RADIAL": 4, "QUADRATIC_SPHERE": 5, "SPHERICAL": 6}.get(
            getattr(nodo, "gradient_type", "LINEAR"), 0)
        d = vm.reg()
        vm.emit("GRAD", d, vec, p1=tipo)
        return d
    if nodo.type == "TEX_WAVE":
        vec = _compilar_vector(vm, nodo.inputs["Vector"])
        if vec is None:
            return None
        tipo = 1 if getattr(nodo, "wave_type", "BANDS") == "RINGS" else 0
        d = vm.reg()
        vm.emit("WAVE", d, vec, coff=vm.const([
            _sock_valor(nodo.inputs["Scale"], 5.0),
            _sock_valor(nodo.inputs["Distortion"], 0.0),
            _sock_valor(nodo.inputs["Detail"], 2.0),
            _sock_valor(nodo.inputs["Detail Scale"], 1.0),
            _sock_valor(nodo.inputs["Detail Roughness"], 0.5),
            _sock_valor(nodo.inputs["Phase Offset"], 0.0)]), p1=tipo)
        return d
    if nodo.type == "BRIGHTCONTRAST":
        col = _compilar_color(vm, nodo.inputs["Color"].links[0].from_node) \
            if nodo.inputs["Color"].is_linked else \
            _const_vec(vm, _color_socket(nodo.inputs["Color"]) or (0.5, 0.5, 0.5))
        if col is None:
            return None
        d = vm.reg()
        vm.emit("BRIGHT", d, col, coff=vm.const([
            _sock_valor(nodo.inputs["Bright"], 0.0),
            _sock_valor(nodo.inputs["Contrast"], 0.0)]))
        return d
    if nodo.type == "GAMMA":
        col = _compilar_color(vm, nodo.inputs["Color"].links[0].from_node) \
            if nodo.inputs["Color"].is_linked else \
            _const_vec(vm, _color_socket(nodo.inputs["Color"]) or (0.5, 0.5, 0.5))
        if col is None:
            return None
        d = vm.reg()
        vm.emit("GAMMA", d, col, coff=vm.const([_sock_valor(nodo.inputs["Gamma"], 1.0)]))
        return d
    if nodo.type == "TEX_BRICK":
        vec = _compilar_vector(vm, nodo.inputs["Vector"])
        if vec is None:
            return None
        c1 = _color_socket(nodo.inputs["Color1"]) or (0.5, 0.2, 0.1)
        c2 = _color_socket(nodo.inputs["Color2"]) or (0.3, 0.1, 0.05)
        mo = _color_socket(nodo.inputs["Mortar"]) or (0.8, 0.8, 0.8)
        d = vm.reg()
        vm.emit("BRICK", d, vec, coff=vm.const([
            _sock_valor(nodo.inputs["Scale"], 5.0),
            _sock_valor(nodo.inputs["Mortar Size"], 0.02),
            _sock_valor(nodo.inputs["Mortar Smooth"], 0.1),
            0.0,
            _sock_valor(nodo.inputs.get("Offset"), getattr(nodo, "offset", 0.5)),
        ] + list(c1) + list(c2) + list(mo)))
        return d
    if nodo.type == "TEX_VORONOI":
        vec = _compilar_vector(vm, nodo.inputs["Vector"])
        if vec is None:
            return None
        d = vm.reg()
        vm.emit("VORONOI", d, vec, coff=vm.const([
            _sock_valor(nodo.inputs["Scale"], 5.0),
            _sock_valor(nodo.inputs["Randomness"], 1.0)]))
        return d
    if nodo.type in ("TEX_NOISE", "MATH", "MAP_RANGE", "CLAMP"):
        # nodos escalares usados como color: se replican en rgb
        return _compilar_scalar(vm, nodo.outputs[0])
    if nodo.type == "COMBINE_COLOR":
        r = _compilar_scalar(vm, nodo.inputs[0])
        g = _compilar_scalar(vm, nodo.inputs[1])
        b = _compilar_scalar(vm, nodo.inputs[2])
        if r is None or g is None or b is None:
            return None
        d = vm.reg()
        vm.emit("COMB", d, r, g, b)
        return d
    if nodo.type == "RGB":
        return _const_vec(vm, tuple(nodo.outputs[0].default_value[:3]))
    return None


def compilar_vm3(mat):
    """Tercer programa de la VM: altura del nodo Bump (BTRH)."""
    global VM_INSTR, VM_CONST
    b = _principled(mat)
    if not b:
        return None
    ent = b.inputs.get("Normal")
    if not ent or not ent.is_linked:
        return None
    nodo = ent.links[0].from_node
    if nodo.type != "BUMP":
        return None
    altura = nodo.inputs.get("Height")
    if not altura or not altura.is_linked:
        return None
    # Cycles escala el relieve por strength * distance (el "Distance" del nodo,
    # 1 m por defecto). Sin la distancia el relieve sale ~20x mas fuerte.
    fuerza = float(_sock_valor(nodo.inputs.get("Strength"), 1.0)) * \
             float(_sock_valor(nodo.inputs.get("Distance"), 1.0))
    vm = _VM()
    try:
        out = _compilar_scalar(vm, altura.links[0].from_node.outputs[0])
    except (ValueError, KeyError, AttributeError):
        out = None
    if out is None or not vm.instr:
        return None
    off = len(VM_INSTR) // 8
    base_const = len(VM_CONST)
    for i in range(5, len(vm.instr), 8):
        if vm.instr[i] >= 0.0:
            vm.instr[i] += float(base_const)
    VM_INSTR.extend(vm.instr)
    VM_CONST.extend(vm.consts)
    VM3[mat.name] = (off, len(vm.instr) // 8, out, fuerza)
    print("BTR: vm3", mat.name, "Bump instrucciones", len(vm.instr) // 8, "fuerza", round(fuerza, 3))
    return VM3[mat.name]


def compilar_vm2(mat):
    """Segundo programa de la VM: Roughness (o Metallic) sin hornear."""
    global VM_INSTR, VM_CONST
    b = _principled(mat)
    if not b:
        return None
    # Roughness tiene prioridad: es el socket que mas se mueve en un grafo.
    for socket, nombre, indice in (("Roughness", "Roughness", 0), ("Metallic", "Metallic", 1)):
        ent = b.inputs.get(nombre)
        if not ent or not ent.is_linked:
            continue
        vm = _VM()
        try:
            out = _compilar_scalar(vm, ent.links[0].from_node.outputs[0])
        except (ValueError, KeyError, AttributeError):
            out = None
        if out is None or not vm.instr:
            continue
        off = len(VM_INSTR) // 8
        base_const = len(VM_CONST)
        for i in range(5, len(vm.instr), 8):
            if vm.instr[i] >= 0.0:
                vm.instr[i] += float(base_const)
        VM_INSTR.extend(vm.instr)
        VM_CONST.extend(vm.consts)
        VM2[mat.name] = (off, len(vm.instr) // 8, out, indice)
        print("BTR: vm2", mat.name, nombre, "instrucciones", len(vm.instr) // 8)
        return VM2[mat.name]
    return None


def compilar_vm(mat):
    """Bytecode para Base Color, o None si el grafo no entra en este tramo."""
    global VM_INSTR, VM_CONST
    b = _principled(mat)
    if not b:
        return None
    ent = b.inputs.get("Base Color")
    if not ent or not ent.is_linked:
        return None
    vm = _VM()
    try:
        out = _compilar_color(vm, ent.links[0].from_node)
    except (ValueError, KeyError, AttributeError):
        return None
    if out is None or not vm.instr:
        return None
    off = len(VM_INSTR) // 8
    # Los offsets del pool son relativos a ESTE material; el interprete suma
    # una sola base para todo el pool, asi que se pasan a absolutos.
    base_const = len(VM_CONST)
    for i in range(5, len(vm.instr), 8):
        if vm.instr[i] >= 0.0:
            vm.instr[i] += float(base_const)
    VM_INSTR.extend(vm.instr)
    VM_CONST.extend(vm.consts)
    VM[mat.name] = (off, len(vm.instr) // 8, out)
    print("BTR: vm", mat.name, "instrucciones", len(vm.instr) // 8, "regs", vm.n)
    return VM[mat.name]


def escribir_procedural(f, mat):
    d = PROCEDURALES.get(mat.name) if mat else None
    datos = [0.0] * 72
    if d:
        n = d["noise"]
        datos[0] = 1.0
        datos[1] = float(d["coord"])
        datos[2] = float(len(d["paradas"]))
        datos[3] = float(d["tipo"])
        datos[4:7] = d["loc"]
        datos[8:11] = d["rot"]
        datos[12:15] = d["scale"]
        datos[16] = n["scale"]; datos[17] = n["detail"]; datos[18] = n["rough"]; datos[19] = n["dist"]
        datos[20] = n["lac"]; datos[21] = n["w"]
        # 7 = modo de color de la rampa (RGB/HSV/HSL), 22 = interpolacion
        # (LINEAR/CONSTANT/EASE/B_SPLINE/CARDINAL), 23 = paso del tono.
        datos[7] = float(d.get("color_rampa", 0))
        datos[22] = float(d.get("modo_rampa", 0))
        datos[23] = float(d.get("hue_rampa", 0))
        for i, (pos, col) in enumerate(d["paradas"][:8]):
            base = 24 + i * 4
            datos[base] = pos
            datos[base + 1:base + 4] = col
        datos[56:59] = d["mixa"]
        datos[60:63] = d["mixb"]
        datos[64:67] = d.get("bbmin", (0.0, 0.0, 0.0))
        datos[68:71] = d.get("bbmax", (1.0, 1.0, 1.0))
    f.write(struct.pack("<72f", *datos))


def normal_de(mat):
    """Imagen de normal map conectada al Principled, si la hay."""
    return normal_info(mat)[0]


def normal_info(mat):
    """(imagen de normal, fuerza del nodo Normal Map)."""
    if not mat or not mat.use_nodes:
        return None, 1.0
    for n in [_principled(mat)]:
        if n is None:
            continue
        if n.type == "BSDF_PRINCIPLED":
            ent = n.inputs.get("Normal")
            if ent and ent.is_linked:
                nodo = ent.links[0].from_node
                if nodo.type == "NORMAL_MAP":
                    fuerza = nodo.inputs["Strength"].default_value if "Strength" in nodo.inputs else 1.0
                    c = nodo.inputs.get("Color")
                    if c and c.is_linked and c.links[0].from_node.type == "TEX_IMAGE":
                        return c.links[0].from_node.image, float(fuerza)
                    return None, float(fuerza)
                if nodo.type == "TEX_IMAGE" and nodo.image:
                    return nodo.image, 1.0
            break
    return None, 1.0


def textura_de(mat):
    """Imagen de Base Color: horneada si el arbol es procedural."""
    if mat and HORNEADAS.get(mat.name, {}).get("base"):
        return HORNEADAS[mat.name]["base"]
    if not mat or not mat.use_nodes:
        return None
    for n in [_principled(mat)]:
        if n is None:
            continue
        if n.type == "BSDF_PRINCIPLED":
            ent = n.inputs.get("Base Color")
            if ent and ent.is_linked:
                origen = ent.links[0].from_node
                if origen.type == "TEX_IMAGE" and origen.image:
                    return origen.image
            break
    return None


def main():
    salida, muestras_forzadas = args()
    escena = bpy.context.scene
    deps = bpy.context.evaluated_depsgraph_get()

    escala = escena.render.resolution_percentage / 100.0
    ancho = max(1, int(escena.render.resolution_x * escala))
    alto = max(1, int(escena.render.resolution_y * escala))
    muestras = muestras_forzadas or getattr(escena.cycles, "samples", 64)
    rebotes = max(1, int(getattr(escena.cycles, "max_bounces", 8)))

    # camara
    cam = escena.camera
    if cam is None:
        print("ERROR: la escena no tiene camara")
        sys.exit(1)
    m = cam.matrix_world
    pos = m.translation
    # mira hacia -Z local; el up es +Y local
    target = pos + (m.to_3x3() @ Vector((0.0, 0.0, -1.0)))
    up = (m.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized()
    sensor = cam.data.sensor_width
    sensor_h = cam.data.sensor_height
    lens = cam.data.lens
    fit = cam.data.sensor_fit          # AUTO, HORIZONTAL o VERTICAL
    # El motor espera el FOV VERTICAL. Blender con sensor_fit AUTO ajusta el
    # sensor al lado mayor de la imagen, asi que en 16:9 hay que convertir.
    if fit == "VERTICAL":
        fov_y = 2.0 * math.atan((sensor_h * 0.5) / lens)
    else:
        fov_x = 2.0 * math.atan((sensor * 0.5) / lens)
        if fit == "AUTO" and alto > ancho:
            fov_y = fov_x              # AUTO en vertical: el sensor mapea el alto
        else:
            fov_y = 2.0 * math.atan(math.tan(fov_x * 0.5) * (float(alto) / float(ancho)))
    fov = fov_y

    # Camara del frame anterior, para el pase de motion vector. Si la escena no
    # tiene animacion, es la misma y el motion sale en cero (correcto).
    pos_prev, target_prev, up_prev = pos.copy(), target.copy(), up.copy()
    f_actual = escena.frame_current
    subframe_actual = escena.frame_subframe
    if f_actual > 1 or cam.animation_data is not None:
        try:
            escena.frame_set(max(1, f_actual - 1))
            bpy.context.view_layer.update()
            m2 = cam.matrix_world
            pos_prev = m2.translation.copy()
            target_prev = pos_prev + (m2.to_3x3() @ Vector((0.0, 0.0, -1.0)))
            up_prev = (m2.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized()
        except Exception as e:
            print("BTR: no pude leer el frame anterior:", e)
        finally:
            escena.frame_set(f_actual, subframe=subframe_actual)
            bpy.context.view_layer.update()

    mundo, fuerza_mundo, img_entorno = mundo_de(escena)

    # materiales: indice estable por nombre
    mats = []
    indice = {}
    for ob in escena.objects:
        if ob.type != "MESH":
            continue
        for ms in ob.material_slots:
            if ms.material and ms.material.name not in indice:
                indice[ms.material.name] = len(mats)
                mats.append(ms.material)

    bbmin = [1e30, 1e30, 1e30]
    bbmax = [-1e30, -1e30, -1e30]
    for ob in escena.objects:
        if ob.type != "MESH":
            continue
        for v in ob.data.vertices:
            w = ob.matrix_world @ v.co
            for k in range(3):
                bbmin[k] = min(bbmin[k], w[k])
                bbmax[k] = max(bbmax[k], w[k])
    if bbmin[0] > 1e29:
        bbmin = [0.0, 0.0, 0.0]
        bbmax = [1.0, 1.0, 1.0]

    forzar = bool(os.environ.get("BTR_FORZAR_BAKE"))
    if not forzar:
        for mat in mats:
            compilar_vm(mat)
            compilar_vm2(mat)
            compilar_vm3(mat)
    for mat in mats:
        d = None if (forzar or mat.name in VM) else detectar_procedural(mat)
        if d:
            b0 = [1e30, 1e30, 1e30]
            b1 = [-1e30, -1e30, -1e30]
            for ob in escena.objects:
                if ob.type != "MESH":
                    continue
                if not any(ms.material == mat for ms in ob.material_slots):
                    continue
                for v in ob.data.vertices:
                    w = ob.matrix_world @ v.co
                    for k in range(3):
                        b0[k] = min(b0[k], w[k])
                        b1[k] = max(b1[k], w[k])
            if b0[0] > 1e29:
                b0, b1 = bbmin, bbmax
            d["bbmin"] = tuple(b0)
            d["bbmax"] = tuple(b1)
        if d:
            PROCEDURALES[mat.name] = d
            print("BTR: procedural", mat.name, "coord", d["coord"], "paradas", len(d["paradas"]))

    # hornear materiales procedurales (noise, ramp, mapping, mix...)
    for ob in escena.objects:
        if ob.type != "MESH":
            continue
        for ms in ob.material_slots:
            mat = ms.material
            if not mat or mat.name in HORNEADAS:
                continue
            if mat.name in PROCEDURALES:
                continue
            if len(ob.data.uv_layers) == 0:
                continue
            b = _principled(mat)
            if not b:
                continue
            hechos = HORNEADAS.setdefault(mat.name, {})
            for socket, clave in (("Base Color", "base"), ("Roughness", "rough"), ("Metallic", "metal")):
                if clave in hechos:
                    continue
                ent = b.inputs.get(socket)
                if ent is None or not ent.is_linked:
                    continue
                origen = ent.links[0].from_node
                if origen.type == "TEX_IMAGE" and origen.image:
                    continue   # ya es una imagen: no hay que hornear
                img = hornear_socket(ob, mat, socket)
                if img:
                    hechos[clave] = img
                    print("BTR: horneado", mat.name, socket)

    texturas = []
    tex_indice = {}
    mallas = []
    clave_indice = {}
    total_tris = 0
    # Bordes biselados: en la vida real ninguna arista es infinitamente filosa y
    # una esquina redondeada atrapa un reflejo especular que es de las mejores
    # pistas de fotorrealismo. Se hace con un modificador Bevel limitado por
    # angulo (en una esfera suave no toca nada) y se evalua con el resto de la
    # pila. BTR_BEVEL en metros; 0 = apagado.
    bevel = float(os.environ.get("BTR_BEVEL", "0"))
    if bevel > 0.0:
        seg = int(os.environ.get("BTR_BEVEL_SEG", "2"))
        ang = math.radians(float(os.environ.get("BTR_BEVEL_ANG", "30")))
        n = 0
        for ob in escena.objects:
            if ob.type != "MESH" or ob.data.shape_keys:
                continue
            if any(m.type == "BEVEL" for m in ob.modifiers):
                continue
            m = ob.modifiers.new("BTR_bevel", "BEVEL")
            m.width = bevel
            m.segments = max(1, seg)
            m.limit_method = "ANGLE"
            m.angle_limit = ang
            m.harden_normals = False
            m.use_clamp_overlap = True
            # El bisel solo se ve bien con sombreado suave por angulo: las caras
            # planas del box siguen planas y la franja del bisel interpola la
            # normal (sin esto son dos facetas y la arista se lee como un filo
            # oscuro en vez de un reflejo).
            try:
                with bpy.context.temp_override(object=ob, active_object=ob,
                                               selected_objects=[ob],
                                               selected_editable_objects=[ob]):
                    bpy.ops.object.shade_auto_smooth(angle=ang)
            except Exception as e:
                print("BTR: sin smooth por angulo en", ob.name, "-", e)
            n += 1
        if n:
            print("BTR: bisel %.4f m (%d segmentos) en %d mallas" % (bevel, seg, n))
            bpy.context.view_layer.update()
            deps = bpy.context.evaluated_depsgraph_get()
    nombres_obj = []          # BTRI: nombre de cada instancia, en orden de expansion
    for ob in escena.objects:
        if ob.type != "MESH":
            continue
        ev = ob.evaluated_get(deps)
        try:
            me = ev.to_mesh()
        except Exception:
            continue
        if not me or not me.polygons:
            ev.to_mesh_clear()
            continue
        me.calc_loop_triangles()
        mw = ev.matrix_world

        nombres_mat = []
        for ms in ob.material_slots:
            nombres_mat.append(ms.material.name if ms.material else "")
        clave = (me.name, tuple(nombres_mat))

        matriz = tuple(float(mw[r][c]) for r in range(4) for c in range(4))
        if clave in clave_indice:
            mallas[clave_indice[clave]]["matrices"].append(matriz)
            nombres_obj.append(ob.name)
            total_tris += len(mallas[clave_indice[clave]]["tris"])
            ev.to_mesh_clear()
            continue

        uvo = me.uv_layers.active
        verts = []
        loop_a_vert = {}
        tris = []
        for lt in me.loop_triangles:
            mi = 0
            if me.polygons and lt.polygon_index < len(me.polygons):
                pi = me.polygons[lt.polygon_index].material_index
                if pi < len(ob.material_slots) and ob.material_slots[pi].material:
                    mi = indice.get(ob.material_slots[pi].material.name, 0)
            idxs = []
            for li in lt.loops:
                if li not in loop_a_vert:
                    loop_a_vert[li] = len(verts)
                    v = me.vertices[me.loops[li].vertex_index]
                    p = v.co
                    try:
                        nl = me.loops[li].normal
                        n = Vector((nl[0], nl[1], nl[2])).normalized()
                    except Exception:
                        n = v.normal.normalized()
                    if uvo:
                        uv = uvo.data[li].uv
                        uv0, uv1 = uv[0], uv[1]
                    else:
                        uv0, uv1 = 0.0, 0.0
                    verts.append((p.x, p.y, p.z, n.x, n.y, n.z, uv0, uv1))
                idxs.append(loop_a_vert[li])
            tris.append((idxs[0], idxs[1], idxs[2], mi))

        if tris:
            clave_indice[clave] = len(mallas)
            mallas.append({"verts": verts, "tris": tris, "matrices": [matriz]})
            nombres_obj.append(ob.name)
            total_tris += len(tris)
        ev.to_mesh_clear()

    luces = []
    for ob in escena.objects:
        if ob.type != "LIGHT":
            continue
        d = ob.data
        p = ob.matrix_world.translation
        direccion = (ob.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
        # Blender: shape 0 = SQUARE, 1 = RECTANGLE, 2 = DISK, 3 = ELLIPSE
        FORMAS = {"SQUARE": 0, "RECTANGLE": 1, "DISK": 2, "ELLIPSE": 3}
        if d.type == "SUN":
            luces.append((2, p, direccion, (d.color[0], d.color[1], d.color[2]),
                          d.energy, 0.0, 0.0, d.angle, (1.0, 0.0, 0.0), 0.0, 0.0,
                          0.0, 0))
        elif d.type == "POINT":
            luces.append((1, p, direccion, (d.color[0], d.color[1], d.color[2]),
                          d.energy, d.shadow_soft_size, d.shadow_soft_size, 0.0,
                          (1.0, 0.0, 0.0), 0.0, 0.0, d.shadow_soft_size, 0))
        elif d.type == "AREA":
            forma = FORMAS.get(d.shape, 0)
            sx = float(d.size)
            # en SQUARE/DISK el alto es igual al ancho (Blender no expone size_y)
            sy = float(d.size_y) if forma in (1, 3) else float(d.size)
            eje_u = (ob.matrix_world.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized()
            luces.append((0, p, direccion, (d.color[0], d.color[1], d.color[2]),
                          d.energy, sx, sy, float(getattr(d, "spread", 3.14159265)),
                          (eje_u.x, eje_u.y, eje_u.z), 0.0, 0.0, 0.0, forma))
        elif d.type == "SPOT":
            luces.append((4, p, direccion, (d.color[0], d.color[1], d.color[2]),
                          d.energy, d.shadow_soft_size, d.shadow_soft_size, 0.0,
                          (1.0, 0.0, 0.0), float(d.spot_size), float(d.spot_blend),
                          d.shadow_soft_size, 0))

    # textura de entorno (equirect) del mundo, si el fondo no es un color plano
    entorno_tex = None
    if img_entorno is not None:
        copia = img_entorno.copy()
        w0, h0 = copia.size
        tope = int(os.environ.get("BTR_ENV_MAX", "2048"))
        if max(w0, h0) > tope:
            esc_e = float(tope) / max(w0, h0)
            copia.scale(max(1, int(w0 * esc_e)), max(1, int(h0 * esc_e)))
        entorno_tex = copia

    temporal = salida + ".tmp"
    with open(temporal, "wb") as f:
        # el entorno va primero para que su indice sea 0 y no dependa de los
        # materiales; el bucle de escritura decide si es HDR por el contenido
        idx_entorno = -1
        if entorno_tex is not None:
            texturas.append((entorno_tex, 2))
            idx_entorno = len(texturas) - 1
        # BTRC (12): frame y Film Transparent despues de las dimensiones.
        f.write(b"BTRI")
        f.write(struct.pack("<4I", ancho, alto, int(muestras), rebotes))
        f.write(struct.pack("<2I", escena.frame_current & 0xffffffff,
                            int(escena.render.film_transparent)))
        f.write(struct.pack("<3f", pos.x, pos.y, pos.z))
        f.write(struct.pack("<3f", target.x, target.y, target.z))
        f.write(struct.pack("<3f", up.x, up.y, up.z))
        f.write(struct.pack("<f", fov))
        f.write(struct.pack("<3f", pos_prev.x, pos_prev.y, pos_prev.z))
        f.write(struct.pack("<3f", target_prev.x, target_prev.y, target_prev.z))
        f.write(struct.pack("<3f", up_prev.x, up_prev.y, up_prev.z))
        f.write(struct.pack("<3f", *mundo))
        f.write(struct.pack("<f", fuerza_mundo))
        f.write(struct.pack("<i", idx_entorno))
        # BTR8: camara de lente delgada (radio del diafragma y distancia de foco)
        dof = cam.data.dof
        apertura, foco = 0.0, 5.0
        if getattr(dof, "use_dof", False):
            fstop = max(0.5, float(dof.aperture_fstop))
            apertura = 0.5 * (float(cam.data.lens) / 1000.0) / fstop
            foco = float(dof.focus_distance)
            if dof.focus_object is not None and getattr(dof.focus_object, "type", "") == "MESH":
                d = (dof.focus_object.matrix_world.translation - pos).length
                if d > 0.01:
                    foco = d
        f.write(struct.pack("<2f", apertura, max(0.05, foco)))

        for mat in mats:
            nm = normal_de(mat)
            if nm and nm.name not in tex_indice:
                copia = nm.copy()
                w0, h0 = copia.size
                if max(w0, h0) > TEX_MAX:
                    esc = float(TEX_MAX) / max(w0, h0)
                    copia.scale(max(1, int(w0 * esc)), max(1, int(h0 * esc)))
                texturas.append((copia, 1))   # normal: dato lineal
                tex_indice[nm.name] = len(texturas) - 1
            for canal_img in (canal_de(mat, "Roughness"), canal_de(mat, "Metallic")):
                if canal_img and canal_img.name not in tex_indice:
                    copia = canal_img.copy()
                    w0, h0 = copia.size
                    if max(w0, h0) > TEX_MAX:
                        esc = float(TEX_MAX) / max(w0, h0)
                        copia.scale(max(1, int(w0 * esc)), max(1, int(h0 * esc)))
                    texturas.append((copia, 1))   # roughness/metallic: dato
                    tex_indice[canal_img.name] = len(texturas) - 1
            img = textura_de(mat)
            if img and img.name not in tex_indice:
                # HDR (EXR/HDR de 32 bits): se exporta en medio float sin curva
                # ni clamp, o el rango se pierde y un emisor de 20 sale a 1.
                hdr = bool(getattr(img, "is_float", False)) or int(getattr(img, "depth", 8) or 8) > 8
                copia = img.copy()
                if not hdr:
                    try:
                        copia.colorspace_settings.name = "sRGB"
                    except Exception:
                        pass
                w0, h0 = copia.size
                if max(w0, h0) > TEX_MAX:
                    esc = float(TEX_MAX) / max(w0, h0)
                    copia.scale(max(1, int(w0 * esc)), max(1, int(h0 * esc)))
                texturas.append((copia, 2 if hdr else 0))   # 2 = HDR, 0 = color sRGB
                tex_indice[img.name] = len(texturas) - 1

        f.write(struct.pack("<I", len(mats)))
        for mat in mats:
            base, met, rough, emi, fuerza, sss, radio, transmision, ior, spec_level, \
                coat_w, coat_rough, coat_ior, coat_tint, sheen_w, sheen_rough, sheen_tint, \
                alpha_img, uvs = material_de(mat)
            img = textura_de(mat)
            ti = tex_indice.get(img.name, -1) if img else -1
            if ti >= 0:
                base = (1.0, 1.0, 1.0)   # el color lo pone la textura, no el promedio
            nm, nfuerza = normal_info(mat)
            ni = tex_indice.get(nm.name, -1) if nm else -1
            rimg = canal_de(mat, "Roughness")
            mimg = canal_de(mat, "Metallic")
            ri = tex_indice.get(rimg.name, -1) if rimg else -1
            mi = tex_indice.get(mimg.name, -1) if mimg else -1
            # Alpha cutout (Mix Shader con Fac conectado a una textura)
            ai = -1
            if alpha_img is not None:
                if alpha_img.name not in tex_indice:
                    copia = alpha_img.copy()
                    w0, h0 = copia.size
                    if max(w0, h0) > TEX_MAX:
                        esc = float(TEX_MAX) / max(w0, h0)
                        copia.scale(max(1, int(w0 * esc)), max(1, int(h0 * esc)))
                    texturas.append((copia, 1))   # alfa: dato lineal
                    tex_indice[alpha_img.name] = len(texturas) - 1
                ai = tex_indice[alpha_img.name]
            f.write(struct.pack("<3f", *base))
            f.write(struct.pack("<f", met))
            f.write(struct.pack("<f", rough))
            f.write(struct.pack("<3f", *emi))
            f.write(struct.pack("<f", fuerza))
            f.write(struct.pack("<f", sss))
            f.write(struct.pack("<f", radio))
            f.write(struct.pack("<f", transmision))
            f.write(struct.pack("<f", ior))
            f.write(struct.pack("<f", spec_level))
            # BTR7: coat (capa dielectrica) y sheen (fibras, LTC Zeltner 2022)
            f.write(struct.pack("<3f", coat_w, coat_rough, coat_ior))
            f.write(struct.pack("<3f", *coat_tint))
            f.write(struct.pack("<2f", sheen_w, sheen_rough))
            f.write(struct.pack("<3f", *sheen_tint))
            # BTRF: UV (4), alpha cutout (indice + corte), fuerza del normal map,
            # y la VM de nodos: offset de instrucciones, cantidad y registro de
            # salida (0 = el material no usa la VM).
            f.write(struct.pack("<4f", *uvs))
            f.write(struct.pack("<4f", float(ai), 0.5, float(nfuerza), 0.0))
            vmo, vmn, vmr = VM.get(mat.name, (0, 0, 0))
            f.write(struct.pack("<4f", float(vmo), float(vmn), float(vmr), 0.0))
            # BTRG: segundo programa de la VM (Roughness o Metallic)
            v2 = VM2.get(mat.name, (0, 0, 0, 0))
            f.write(struct.pack("<4f", float(v2[0]), float(v2[1]), float(v2[2]), float(v2[3])))
            # BTRH: tercer programa de la VM (altura del nodo Bump) y su fuerza
            v3 = VM3.get(mat.name, (0, 0, 0, 0.0))
            f.write(struct.pack("<4f", float(v3[0]), float(v3[1]), float(v3[2]), float(v3[3])))
            f.write(struct.pack("<i", ti))
            f.write(struct.pack("<i", ni))
            f.write(struct.pack("<i", ri))
            f.write(struct.pack("<i", mi))

        f.write(struct.pack("<I", len(mats)))
        for mat in mats:
            escribir_procedural(f, mat)

        try:
            import numpy as np
        except ImportError:
            np = None
        f.write(struct.pack("<I", len(texturas)))
        for img, tipo_tex in texturas:
            w, h = img.size
            px4 = None
            if np is not None:
                px4 = np.array(img.pixels[:], dtype=np.float32).reshape(h, w, 4)
                # Una imagen float puede ser solo un horneado LDR (el bake de
                # procedurales usa buffer float): el tipo real lo decide el
                # contenido, no el buffer.
                if tipo_tex == 2 and float(px4[:, :, :3].max()) <= 1.0001:
                    tipo_tex = 0
            if tipo_tex == 2:
                # HDR: 4 medios float por texel (8 B), lineal y sin clamp.
                # El clip evita el inf de medio float (max 65504).
                if px4 is not None:
                    datos = np.clip(px4, 0.0, 65504.0).astype("<f2").tobytes()
                else:
                    px = img.pixels[:]
                    datos = b"".join(struct.pack("<4e", *(min(65504.0, max(0.0, px[i + k])) for k in range(4)))
                                     for i in range(0, len(px), 4))
            elif px4 is not None:
                px = np.clip(px4[:, :, :3], 0.0, 1.0)
                if tipo_tex == 0:
                    # el .pixels de Blender es lineal: se codifica a sRGB para
                    # que 8 bits no hagan banding en las sombras
                    px = np.where(px <= 0.0031308, px * 12.92,
                                  1.055 * np.power(px, 1.0 / 2.4) - 0.055)
                q = (np.clip(px, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint32)
                # el cuarto byte es el alfa: se copia de la imagen (cutout de
                # hojas, rejas y calados). Si la imagen es opaca queda 255, que
                # es lo que hacian todas las texturas antes.
                px_alfa = np.clip(px4[:, :, 3], 0.0, 1.0)
                if float(px_alfa.min()) >= 0.99:
                    alfa8 = np.full(px_alfa.shape, 255, dtype=np.uint32)
                else:
                    alfa8 = (px_alfa * 255.0 + 0.5).astype(np.uint32)
                emp = q[:, :, 0] | (q[:, :, 1] << 8) | (q[:, :, 2] << 16) | (alfa8 << 24)
                datos = emp.astype("<u4").tobytes()
            else:
                px = img.pixels[:]
                trozos = []
                for i in range(0, len(px), 4):
                    vals = []
                    for k in range(3):
                        v = min(1.0, max(0.0, px[i + k]))
                        if tipo_tex == 0:
                            v = v * 12.92 if v <= 0.0031308 else 1.055 * (v ** (1 / 2.4)) - 0.055
                        vals.append(min(255, max(0, int(v * 255.0 + 0.5))))
                    bits = vals[0] | (vals[1] << 8) | (vals[2] << 16) | (255 << 24)
                    trozos.append(struct.pack("<I", bits))
                datos = b"".join(trozos)
            f.write(struct.pack("<III", w, h, tipo_tex))
            f.write(datos)
            if img.users == 0 or img.users == 1:
                bpy.data.images.remove(img)

        f.write(struct.pack("<I", len(mallas)))
        for m in mallas:
            verts, tris = m["verts"], m["tris"]
            f.write(struct.pack("<I", len(verts)))
            for v in verts:
                f.write(struct.pack("<8f", *v))
            f.write(struct.pack("<I", len(tris)))
            for t in tris:
                f.write(struct.pack("<4I", *t))
            f.write(struct.pack("<I", len(m["matrices"])))
            for mat in m["matrices"]:
                f.write(struct.pack("<16f", *mat))

        f.write(struct.pack("<I", len(luces)))
        for (tipo, p, d, c, pot, sx, sy, spread, eu, spot_size, spot_blend,
             soft, forma) in luces:
            f.write(struct.pack("<I", tipo))
            f.write(struct.pack("<3f", p.x, p.y, p.z))
            f.write(struct.pack("<3f", d.x, d.y, d.z))
            f.write(struct.pack("<3f", *c))
            # BTRB: pot, size_x, size_y, spread, eje_u(3), spot_size,
            # spot_blend, soft, shape (20 floats despues de `tipo`)
            f.write(struct.pack("<10f", pot, sx, sy, spread, eu[0], eu[1], eu[2],
                                spot_size, spot_blend, soft))
            f.write(struct.pack("<f", float(forma)))

        # Bloque de la VM de nodos: n_instr (en instrucciones), n_const (floats)
        # y despues las instrucciones (8 floats cada una) y el pool de constantes.
        f.write(struct.pack("<2I", len(VM_INSTR) // 8, len(VM_CONST)))
        for v in VM_INSTR:
            f.write(struct.pack("<f", v))
        for v in VM_CONST:
            f.write(struct.pack("<f", v))

        # BTRI: tablas de nombres para Cryptomatte. Van al final para que los
        # .btr BTRH y anteriores (sin ellas) se sigan leyendo igual.
        nombres_mat_total = [m.name for m in mats]
        f.write(struct.pack("<I", len(nombres_mat_total)))
        for nom in nombres_mat_total:
            b = nom.encode("utf-8")[:65535]
            f.write(struct.pack("<H", len(b)) + b)
        f.write(struct.pack("<I", len(nombres_obj)))
        for nom in nombres_obj:
            b = nom.encode("utf-8")[:65535]
            f.write(struct.pack("<H", len(b)) + b)

    os.replace(temporal, salida)

    total_inst = sum(len(m["matrices"]) for m in mallas)
    tris_unicos = sum(len(m["tris"]) for m in mallas)
    print("BTR: instancias: %d | tris unicos: %d | expandidos: %d (%.1fx)"
          % (total_inst, tris_unicos, total_tris, total_tris / max(1, tris_unicos)))
    print("BTR: %s | %dx%d | %d muestras | %d materiales | %d mallas | %d tris | %d luces"
          % (salida, ancho, alto, muestras, len(mats), len(mallas), total_tris, len(luces)))


if __name__ == "__main__":
    main()

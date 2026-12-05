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
import sys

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
    base = (0.8, 0.8, 0.8)
    metallic = 0.0
    rough = 0.5
    emision = (0.0, 0.0, 0.0)
    fuerza = 0.0
    subsurface = 0.0
    radio = 0.1
    transmision = 0.0
    ior = 1.45
    if mat and mat.use_nodes:
        bsdf = None
        for n in mat.node_tree.nodes:
            if n.type == "BSDF_PRINCIPLED":
                bsdf = n
                break
        if bsdf:
            base = color_nodo(bsdf.inputs.get("Base Color"))
            metallic = bsdf.inputs["Metallic"].default_value
            rough = bsdf.inputs["Roughness"].default_value
            em = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
            if em:
                emision = color_nodo(em, (0, 0, 0))
            e = bsdf.inputs.get("Emission Strength")
            fuerza = e.default_value if e else 0.0
            ss = bsdf.inputs.get("Subsurface Weight")
            if ss:
                subsurface = ss.default_value
            sr = bsdf.inputs.get("Subsurface Radius")
            sc = bsdf.inputs.get("Subsurface Scale")
            if sr:
                r = sr.default_value
                esc = sc.default_value if sc else 1.0
                radio = (r[0] + r[1] + r[2]) / 3.0 * esc
            tw = bsdf.inputs.get("Transmission Weight")
            if tw:
                transmision = tw.default_value
            io = bsdf.inputs.get("IOR")
            if io:
                ior = io.default_value
    return base, metallic, rough, emision, fuerza, subsurface, radio, transmision, ior


def main():
    salida, muestras_forzadas = args()
    escena = bpy.context.scene
    deps = bpy.context.evaluated_depsgraph_get()

    ancho = escena.render.resolution_x
    alto = escena.render.resolution_y
    muestras = muestras_forzadas or getattr(escena.cycles, "samples", 64)
    rebotes = 8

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
    lens = cam.data.lens
    fov = 2.0 * __import__("math").atan((sensor * 0.5) / lens)

    # mundo
    mundo = (0.05, 0.05, 0.06)
    fuerza_mundo = 1.0
    if escena.world and escena.world.use_nodes:
        for n in escena.world.node_tree.nodes:
            if n.type == "BACKGROUND":
                c = n.inputs["Color"].default_value
                mundo = (c[0], c[1], c[2])
                fuerza_mundo = n.inputs["Strength"].default_value
                break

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

    mallas = []
    total_tris = 0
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
        rot = mw.to_3x3().inverted().transposed()

        verts = []
        for v in me.vertices:
            p = mw @ v.co
            n = (rot @ v.normal).normalized()
            verts.append((p.x, p.y, p.z, n.x, n.y, n.z))

        tris = []
        for lt in me.loop_triangles:
            mi = 0
            if me.polygons and lt.polygon_index < len(me.polygons):
                pi = me.polygons[lt.polygon_index].material_index
                if pi < len(ob.material_slots) and ob.material_slots[pi].material:
                    mi = indice.get(ob.material_slots[pi].material.name, 0)
            tris.append((lt.vertices[0], lt.vertices[1], lt.vertices[2], mi))

        if tris:
            mallas.append((verts, tris))
            total_tris += len(tris)
        ev.to_mesh_clear()

    luces = []
    for ob in escena.objects:
        if ob.type != "LIGHT":
            continue
        d = ob.data
        p = ob.matrix_world.translation
        direccion = (ob.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
        if d.type == "SUN":
            luces.append((2, p, direccion, (d.color[0], d.color[1], d.color[2]),
                          d.energy, 0.0, d.angle))
        elif d.type == "POINT":
            luces.append((1, p, direccion, (d.color[0], d.color[1], d.color[2]),
                          d.energy, d.shadow_soft_size, 0.0))
        elif d.type == "AREA":
            luces.append((0, p, direccion, (d.color[0], d.color[1], d.color[2]),
                          d.energy, d.size, 0.0))
        # SPOT se aproxima como punto

    with open(salida, "wb") as f:
        f.write(b"BTR1")
        f.write(struct.pack("<4I", ancho, alto, int(muestras), rebotes))
        f.write(struct.pack("<3f", pos.x, pos.y, pos.z))
        f.write(struct.pack("<3f", target.x, target.y, target.z))
        f.write(struct.pack("<3f", up.x, up.y, up.z))
        f.write(struct.pack("<f", fov))
        f.write(struct.pack("<3f", *mundo))
        f.write(struct.pack("<f", fuerza_mundo))

        f.write(struct.pack("<I", len(mats)))
        for mat in mats:
            base, met, rough, emi, fuerza, sss, radio, transmision, ior = material_de(mat)
            f.write(struct.pack("<3f", *base))
            f.write(struct.pack("<f", met))
            f.write(struct.pack("<f", rough))
            f.write(struct.pack("<3f", *emi))
            f.write(struct.pack("<f", fuerza))
            f.write(struct.pack("<f", sss))
            f.write(struct.pack("<f", radio))
            f.write(struct.pack("<f", transmision))
            f.write(struct.pack("<f", ior))

        f.write(struct.pack("<I", len(mallas)))
        for verts, tris in mallas:
            f.write(struct.pack("<I", len(verts)))
            for v in verts:
                f.write(struct.pack("<6f", *v))
            f.write(struct.pack("<I", len(tris)))
            for t in tris:
                f.write(struct.pack("<4I", *t))

        f.write(struct.pack("<I", len(luces)))
        for tipo, p, d, c, pot, tam, ang in luces:
            f.write(struct.pack("<I", tipo))
            f.write(struct.pack("<3f", p.x, p.y, p.z))
            f.write(struct.pack("<3f", d.x, d.y, d.z))
            f.write(struct.pack("<3f", *c))
            f.write(struct.pack("<3f", pot, tam, ang))

    print("BTR: %s | %dx%d | %d muestras | %d materiales | %d mallas | %d tris | %d luces"
          % (salida, ancho, alto, muestras, len(mats), len(mallas), total_tris, len(luces)))


main()

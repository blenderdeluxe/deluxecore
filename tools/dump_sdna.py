"""Volcado del SDNA de un .blend: structs, campos y offsets."""
import struct
import sys


def leer(ruta):
    b = open(ruta, "rb").read()
    assert b[:7] == b"BLENDER", "no es un .blend"
    ptr = 8 if b[7:8] == b"-" else 4
    endian = "<" if b[8:9] == b"v" else ">"
    ver = b[9:12].decode()
    print("version", ver, "| puntero", ptr * 8, "bits | endian", endian)
    off = 12
    bloques = []
    dna = None
    while off + 4 <= len(b):
        code = b[off:off + 4]
        if code not in (b"DATA", b"DNA1", b"ENDB", b"REND", b"TEST", b"GLOB"):
            pass
        tam = struct.unpack(endian + "i", b[off + 4:off + 8])[0]
        if ptr == 8:
            old = struct.unpack(endian + "q", b[off + 8:off + 16])[0]
            sdna = struct.unpack(endian + "i", b[off + 16:off + 20])[0]
            cnt = struct.unpack(endian + "i", b[off + 20:off + 24])[0]
            ini = off + 24
        else:
            old = struct.unpack(endian + "i", b[off + 8:off + 12])[0]
            sdna = struct.unpack(endian + "i", b[off + 12:off + 16])[0]
            cnt = struct.unpack(endian + "i", b[off + 16:off + 20])[0]
            ini = off + 20
        if code == b"DNA1":
            dna = b[ini:ini + tam]
        bloques.append((code, tam, old, sdna, cnt, ini))
        off = ini + tam
        if code == b"ENDB":
            break

    if dna is None:
        print("sin DNA1")
        return
    p = 0
    assert dna[p:p + 4] == b"SDNA"
    p += 4
    assert dna[p:p + 4] == b"NAME"
    p += 4
    nombres = []
    while dna[p:p + 1] != b"\0":
        f = dna.index(b"\0", p)
        nombres.append(dna[p:f].decode("ascii", "ignore"))
        p = f + 1
    p += 1
    p = (p + 3) & ~3
    assert dna[p:p + 4] == b"TYPE"
    p += 4
    tipos = []
    while dna[p:p + 1] != b"\0":
        f = dna.index(b"\0", p)
        tipos.append(dna[p:f].decode("ascii", "ignore"))
        p = f + 1
    p += 1
    p = (p + 3) & ~3
    assert dna[p:p + 4] == b"TLEN"
    p += 4
    largos = list(struct.unpack(endian + "%dh" % len(tipos), dna[p:p + 2 * len(tipos)]))
    p += 2 * len(tipos)
    p = (p + 3) & ~3
    assert dna[p:p + 4] == b"STRC"
    p += 4
    nstr = struct.unpack(endian + "i", dna[p:p + 4])[0]
    p += 4
    print("structs:", nstr, "| tipos:", len(tipos), "| nombres:", len(nombres))

    structs = {}
    for _ in range(nstr):
        t = struct.unpack(endian + "h", dna[p:p + 2])[0]
        p += 2
        nf = struct.unpack(endian + "h", dna[p:p + 2])[0]
        p += 2
        campos = []
        for _ in range(nf):
            ft = struct.unpack(endian + "h", dna[p:p + 2])[0]
            p += 2
            fn = struct.unpack(endian + "h", dna[p:p + 2])[0]
            p += 2
            campos.append((tipos[ft], nombres[fn]))
        structs[tipos[t]] = campos

    for nombre in ("Scene", "Camera", "Object", "Mesh", "Material", "Light", "World",
                   "CustomData", "CustomDataLayer", "MeshGeometry"):
        if nombre not in structs:
            print("--", nombre, "NO EXISTE")
            continue
        print("\n==", nombre, "==")
        off_campo = 0
        for tipo, campo in structs[nombre]:
            print("   %5d  %-28s %s" % (off_campo, tipo, campo))
            off_campo += largos[tipos.index(tipo)] if tipos.index(tipo) < len(largos) else 0

    print("\n== bloques por tipo ==", len(bloques))
    vistos = {}
    for code, tam, old, sdna, cnt, ini in bloques:
        vistos[code] = vistos.get(code, 0) + 1
    print(sorted(vistos.items(), key=lambda x: -x[1])[:15])


if __name__ == "__main__":
    leer(sys.argv[1])

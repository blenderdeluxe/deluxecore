"""Lector minimo de EXR (sin dependencias) para verificar la salida del motor.

Soporta compresion NONE/ZIPS/ZIP, que es lo que escribe BlendTrace y lo que
usaba Cycles en las pruebas. Devuelve {canal: array (h, w)} en el orden de filas
del archivo (fila 0 = primera scanline escrita).
"""
import struct
import sys
import zlib

import numpy as np


def _leer_cabecera(d):
    if d[:4] != b"\x76\x2f\x31\x01":
        raise ValueError("no es EXR: magic %r" % d[:4])
    pos = 8
    attrs = {}
    while True:
        fin = d.index(b"\x00", pos)
        nombre = d[pos:fin].decode("latin1")
        pos = fin + 1
        if nombre == "":
            break
        fin = d.index(b"\x00", pos)
        tipo = d[pos:fin].decode("latin1")
        pos = fin + 1
        (tam,) = struct.unpack_from("<i", d, pos)
        pos += 4
        attrs[nombre] = (tipo, d[pos:pos + tam])
        pos += tam
    return attrs, pos


def _canales(attrs):
    tipo, datos = attrs["channels"]
    canales = []
    pos = 0
    while datos[pos] != 0:
        fin = datos.index(b"\x00", pos)
        nombre = datos[pos:fin].decode("latin1")
        pos = fin + 1
        (ptype,) = struct.unpack_from("<i", datos, pos)
        pos += 4 + 1 + 3 + 4 + 4  # tipo, pLinear, reservado, xSampling, ySampling
        canales.append((nombre, ptype))
    return canales


def _deshacer_zip(bloque, nbytes):
    # OpenEXR: inflate, luego deshacer el predictor y el reordenamiento.
    crudo = zlib.decompress(bloque)
    t = np.frombuffer(crudo, dtype=np.uint8).astype(np.int32)
    # predictor: t[i] = t[i-1] + t[i] - 128
    for i in range(1, t.size):
        t[i] = (t[i - 1] + t[i] - 128) & 0xFF
    # reordenamiento: primero las posiciones pares, luego las impares
    mitades = (t.size + 1) // 2
    salida = np.empty(t.size, dtype=np.uint8)
    salida[0::2] = t[:mitades]
    salida[1::2] = t[mitades:]
    return salida.tobytes()[:nbytes]


def leer(ruta):
    d = open(ruta, "rb").read()
    attrs, pos = _leer_cabecera(d)
    x0, y0d, x1, y1d = struct.unpack("<iiii", attrs["dataWindow"][1])
    w = x1 - x0 + 1
    h = y1d - y0d + 1
    comp = attrs["compression"][1][0]
    canales = _canales(attrs)
    filas_por_bloque = {0: 1, 2: 1, 3: 16}.get(comp, 1)

    tipos = {0: np.uint32, 1: np.float16, 2: np.float32}
    nb = {0: 4, 1: 2, 2: 4}
    salida = {n: np.zeros((h, w), dtype=tipos[t]) for n, t in canales}

    nbloques = (h + filas_por_bloque - 1) // filas_por_bloque
    tabla = struct.unpack_from("<%dq" % nbloques, d, pos)
    for off in tabla:
        y0, tam = struct.unpack_from("<ii", d, off)
        bloque = d[off + 8:off + 8 + tam]
        nfilas = min(filas_por_bloque, h - y0)
        esperado = sum(w * nb[t] for _n, t in canales) * nfilas
        if comp in (2, 3):
            plano = _deshacer_zip(bloque, esperado)
        elif comp == 0:
            plano = bloque
        else:
            raise ValueError("compresion %d no soportada" % comp)
        p = 0
        for f in range(nfilas):
            for nombre, t in canales:
                cant = w * nb[t]
                vals = np.frombuffer(plano[p:p + cant], dtype=tipos[t])
                salida[nombre][y0 + f, :] = vals
                p += cant
    return salida, w, h


if __name__ == "__main__":
    s, w, h = leer(sys.argv[1])
    print("canales:", len(s), "tamano:", w, "x", h)
    for n in sys.argv[2:]:
        if n in s:
            print(n, "min %.4f max %.4f" % (s[n].min(), s[n].max()))

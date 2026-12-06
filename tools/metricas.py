#!/usr/bin/env python3
"""Metricas de ruido/energia para comparar renders de BlendTrace.

uso: met.py ref.png imagen.png [imagen2.png ...]

grano   = desviacion de la luminancia lineal contra su mediana 3x3 (lo que
          quitaria un filtro perfecto de 3x3). Mide ruido, no estructura.
media   = luminancia lineal media (control de energia: no debe moverse).
p99     = percentil 99 de la luminancia (control de fireflies).
"""
import sys
import numpy as np
from PIL import Image

LU = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def lin(f):
    a = np.asarray(Image.open(f).convert("RGB"), dtype=np.float32) / 255.0
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


def med3(l):
    p = np.pad(l, 1, mode="edge")
    v = np.stack([p[d:d + l.shape[0], e:e + l.shape[1]]
                  for d in range(3) for e in range(3)], 0)
    return np.median(v, 0)


def metricas(f):
    a = lin(f)
    lum = (a * LU).sum(2)
    r = lum - med3(lum)
    return dict(grano=float(r.std()), media=float(lum.mean()),
                p99=float(np.percentile(lum, 99.0)))


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    ref = metricas(sys.argv[1])
    print("%-42s grano %.5f  media %.4f  p99 %.3f" %
          (sys.argv[1].split("/")[-1], ref["grano"], ref["media"], ref["p99"]))
    for f in sys.argv[2:]:
        m = metricas(f)
        print("%-42s grano %.5f  media %.4f  p99 %.3f   (media %+.1f%%)" %
              (f.split("/")[-1], m["grano"], m["media"], m["p99"],
               100.0 * (m["media"] / ref["media"] - 1.0) if ref["media"] else 0.0))

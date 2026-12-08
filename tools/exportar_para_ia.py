#!/usr/bin/env python3
"""Genera un unico .txt con el codigo del motor para pasarselo a una IA.

Uso:  python3 tools/exportar_para_ia.py [salida.txt]

Deja fuera lo que no aporta y solo infla el contexto:
  - dist/          copia congelada de v1.9 + headers de Vulkan (30k lineas)
  - .spv, .zip, .exe, .blend, .png, binarios
  - src/shader_spv.h y src/denoise_spv.h  (SPIR-V volcado a C, ~640 KB de hex)
  - la tabla LTC de src/ltc_sheen.h se recorta: queda la cabecera y una nota
Todo lo omitido se nombra en la cabecera para que el modelo sepa que existe.
"""
import os
import subprocess
import sys
import time

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SALIDA = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/blendtrace_para_ia.txt")

# orden: el modelo lee primero el nucleo, despues los scripts
DIRS = ["src", "vulkan", "tools"]
RAIZ_ARCHIVOS = ["README.md", "build.sh", "render.sh"]

EXCLUIR_DIRS = {".git", "dist", "escenas", "__pycache__", "build"}
EXCLUIR_NOMBRES = {"pedido_ia.txt", "shader_spv.h", "denoise_spv.h", "blendtrace_vk", "blendtrace",
                   "blendtrace_tmp.btr"}
EXCLUIR_EXT = {".zip", ".exe", ".spv", ".png", ".jpg", ".btr", ".blend", ".blend1",
               ".pyc", ".so", ".a", ".obj", ".ppm"}

RECORTES = {
    # tabla de datos: 350 lineas de numeros que el modelo no puede aprovechar
    "src/ltc_sheen.h": 14,
}


def git(*args):
    try:
        return subprocess.check_output(["git"] + list(args), cwd=RAIZ,
                                       stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return "?"


def recolectar():
    archivos = []
    # primero la documentacion de la raiz (README), despues el codigo
    for n in RAIZ_ARCHIVOS:
        if os.path.isfile(os.path.join(RAIZ, n)):
            archivos.append(n)
    for d in DIRS:
        base = os.path.join(RAIZ, d)
        if not os.path.isdir(base):
            continue
        for raiz, dirs, nombres in os.walk(base):
            dirs[:] = sorted(x for x in dirs if x not in EXCLUIR_DIRS)
            for n in sorted(nombres):
                if n in EXCLUIR_NOMBRES:
                    continue
                if os.path.splitext(n)[1].lower() in EXCLUIR_EXT:
                    continue
                archivos.append(os.path.relpath(os.path.join(raiz, n), RAIZ))
    return archivos


def leer(rel):
    ruta = os.path.join(RAIZ, rel)
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            return f.read()
    except UnicodeDecodeError:
        return None


def cabecera(n_archivos, lineas, bytes_total):
    commit = git("rev-parse", "--short", "HEAD")
    rama = git("rev-parse", "--abbrev-ref", "HEAD")
    sucio = git("status", "--porcelain")
    fecha = time.strftime("%Y-%m-%d %H:%M")
    return f"""================================================================================
BLENDTRACE - MOTOR DE RENDER PROPIO (C++17 + Vulkan compute)
Volcado completo de codigo para revision por IA
================================================================================
commit {commit} (rama {rama}), generado {fecha}
arbol: {'con cambios sin commitear' if sucio else 'limpio'}
{ n_archivos} archivos de codigo, {lineas} lineas, {bytes_total/1024:.0f} KB (~{bytes_total//4//1000}k tokens)

QUE ES
  Path tracer escrito desde cero: C++17 sin dependencias externas (PNG y EXR
  propios, BVH propio, sin Embree ni OptiX). Dos backends sobre el mismo
  formato de escena .btr: CPU multihilo (src/blendtrace.cpp) y GPU por Vulkan
  compute (src/vulkan_render.cpp + vulkan/trace.comp). Blender exporta la
  escena con tools/exportar_btr.py (bpy): mallas evaluadas, materiales
  Principled, texturas horneadas si el material es procedural.

  Pipeline:  escena.blend -> tools/exportar_btr.py -> escena.btr -> render
  El .btr es un binario little-endian con cabecera "BTRx" (version actual BTRI=17):
  camara, mundo/entorno, materiales (Tres programas de VM: color, rugosidad/metal
  y altura del Bump), cadena procedural legacy, texturas (RGBA8 o medio float
  para HDR), mallas, luces y, al final, las tablas de nombres de material y de
  objeto que usa Cryptomatte.

MODELO DE RENDER
  Path tracing unidireccional por muestreo de BSDF + NEE de luces y entorno,
  MIS por heuristica de potencia. Blue noise para jitter de pixel y direccion.
  Acumulacion por pasadas (BTR_POR_PASADA muestras por dispatch) en un SSBO.
  Principled: difuso + GGX VNDF (Smith separable, compensacion de
  multiscattering de Turquin) + especular dielectrico + coat + sheen (LTC de
  Zeltner 2022) + transmision/vidrio + subsurface aproximado.
  Extras: Light BVH con conos, pases separados (difusa/especular directa e
  indirecta + emision), G-buffer para denoiser a-trous (CPU y GPU), motion
  vector de camara, EXR con capas, bloom, tonemap ACES/AgX/lineal,
  volumetrico por delta tracking y causticas por photon mapping en CPU.

HARDWARE Y MEDICIONES REALES (no estimaciones)
  - iGPU Intel UHD 620 (14 storage buffers y 8 samplers por stage, sin indexado
    dinamico de descriptores) y RTX 3090 en el equipo de escritorio.
  - Cornell 128 spp 640x360: 2,0 s (3090). backroom2 256 spp 1280x720:
    11 s con los SSBO en VRAM (antes 49 s por leer por PCIe), 6,8 s con
    Light BVH.
  - Texturas como VkImage + mips (reemplazo del muestreo manual en SSBO):
    escena sin texturas bit-identica, con texturas +0,1% de media.
  - HDRI de entorno: contra Cycles 1,002 de energia; ruido a 64 spp RMSE
    5,36 con NEE vs 11,16 sin NEE.
  - Verificaciones contra Cycles ya hechas: coat 1,02-1,03, sheen dentro del
    4%, mallas emisivas 1,9%, Denoiser GPU 8,8x mas rapido que el de CPU.
  - Denoiser, medido como grano (desviacion contra la mediana 3x3 de la propia
    imagen, escenas/backroom a 128 spp 480x300): 0,0358 sin denoise, 0,0250 con
    el filtro unico y **0,0074** con la varianza real por pixel bien acumulada
    + prepaso anti-firefly con umbral en lineal + jitter gaussiano (-70%). La
    separacion difusa/especular no cambia el ruido pero conserva el reflejo:
    gradiente 0,0315 contra 0,0195 del filtro unico.
  - Reparto de lobulos: en dielectricos la eleccion especular/difuso era 0,5
    fijo (con el difuso multiplicado por 2). Con la probabilidad proporcional a
    la energia real de cada lobulo el grano SIN denoise baja de 0,03424 a
    0,02197 (-36%) en el backroom a 128 spp, con la media intacta.
  - Clamp: BTR_CLAMP (64) sobre directa+emision y BTR_CLAMP_IND (8) sobre la
    indirecta. Un solo limite de 64 dejaba pasar los fireflies de rebotes
    secundarios; separarlo cuesta 1,2% de energia.
  - OJO al comparar ruido: RMSE contra una referencia de 1024 spp se satura si
    la referencia tambien tiene grano, y cualquier diferencia de tonemap o de
    autoexposicion entre las dos imagenes mete errores del 60% que no son bugs.

PERILLAS EN TIEMPO DE RENDER (todas por variable de entorno)
  Calidad/coste: BTR_BOUNCES, BTR_CLAMP (clamp por muestra, 64),
  BTR_POR_PASADA. Denoiser: BTR_DENOISE=0, BTR_DENOISE_ITER (5),
  BTR_DENOISE_JUNTO=1 (un solo filtro, como antes), BTR_DENOISE_VAR=0,
  BTR_FIREFLY=0 / BTR_FIREFLY_K (3), BTR_DENOISE_CPU=1.
  Lado BSDF/camara: BTR_ROUGH_MIN (path simplification, 0 = off),
  BTR_JITTER_GAUSS=0 (vuelve al jitter uniforme), BTR_EMI_GLOSSY (0 = NEE
  siempre; medido que 0.35 empeora), BTR_ENV_NEE=0 (entorno solo por BSDF).
  Imagen: BTR_TONEMAP=aces|agx|lineal, BTR_EXPOSURE, BTR_EXPO_MODO=media,
  BTR_BLOOM / BTR_BLOOM_UMBRAL / BTR_BLOOM_RADIO, BTR_SAT, BTR_HC.
  Salidas: BTR_PNG_CRUDO=<ruta|1> (PNG sin denoise, misma exposicion),
  BTR_PNG_EMISION=<ruta|1> (PNG solo del pase emission), BTR_EXPOSURE.
  Texturas: BTR_TEX_LOD, BTR_TEX_MIP, BTR_TEX_MAX, BTR_TEX_DUMP.
  Exportador (bpy): BTR_BEVEL / BTR_BEVEL_SEG / BTR_BEVEL_ANG, BTR_ENV_MAX,
  BTR_TEX_MAX.

REGLAS DEL PROYECTO (respetarlas en cualquier propuesta)
  - Sin dependencias ni librerias nuevas: se aprende la tecnica, no se gana a
    Cycles. Nada de OptiX, Embree, DLSS ni SDK de Vulkan completo.
  - Codigo y comentarios en espanol; identificadores en espanol
    (crear_buffer, muestrear_textura, medir...). Los comentarios explican el
    POR QUE y llevan la medicion que justifica la decision.
  - Toda afirmacion de rendimiento o de correccion se mide contra Cycles con
    view_transform 'Standard' y sin denoise, o contra una referencia propia
    convergida a muchas muestras.

LIMITACIONES CONOCIDAS (no proponer lo que ya se intento)
  - Sin TLAS/BLAS: el instancing expande matrices en el host (200 esferas =
    10M tris, 27 s y 5,6 GB de RAM al cargar). Hay una rama 'instancing-tlas'
    abandonada: bajaba a 2,8 s / 275 MB pero con mas de una instancia el rayo
    solo golpeaba la primera; la pista era revisar el campo 'raiz' en el quinto
    vec4 de la instancia y recorrer todas antes de aceptar el impacto.
  - Motion vector solo de camara (los objetos animados necesitan la matriz
    previa por instancia, que llega con el TLAS).
  - HDRI: la CDF del entorno es una rejilla 64x32 con una muestra por rebote;
    un sol muy concentrado sigue siendo ruidoso (no hay muestreo jerarquico
    ni conos para el entorno).
  - La iGPU no da bindless: los 8 samplers son un switch constante y todo lo
    demas (CDF de luces, metadata de texturas, CDF del entorno, tabla de
    sheen) vive fusionado en un unico SSBO 'extra'.
  - Causticas por photon mapping solo en el camino CPU.

QUE NO ESTA EN ESTE VOLCADO (y por que)
  - src/shader_spv.h (619 KB) y src/denoise_spv.h (23 KB): son el SPIR-V de
    vulkan/trace.comp y vulkan/denoise.comp volcado a arrays de C. Se
    regeneran con ./build.sh. Aqui esta el GLSL, que es lo que hay que leer.
  - dist/: copia congelada de la v1.9 (su vulkan_render.cpp pesa la mitad) mas
    los headers de Vulkan de Khronos (30.911 lineas). NO es el codigo vivo.
  - escenas/*.blend, *.zip de release, binarios y .spv.
  - src/ltc_sheen.h: tabla de 32x32x3 floats de la LTC de sheen; abajo queda
    la cabecera y una nota (son ~9k tokens de numeros).
  - Referencias historicas: no estan en el repo; abajo queda el resumen de
    lo ya probado y descartado con medicion.

INTENTOS YA DESCARTADOS (reintentar solo con un enfoque distinto)
  - Dispersion cromatica: elegir al azar uno de tres IOR (R/G/B) por rebote y
    ponderar peso *= 3*canal no da un espectro legible, solo grano de color en
    los bordes del vidrio. Necesita transporte espectral, no un parche.
  - Random walk SSS: entrar en el objeto, avanzar -log(1-u)*radio y salir sin
    NEE dentro del medio mata la energia (media lineal 0,40 -> 0,10). Hace
    falta NEE en cada punto de dispersion + Fresnel de entrada y salida. El SSS
    por transmision difusa (v0.9) es lo que se entrega.
  - ReSTIR DI: un ReSTIR naive no mejora, empeora. Con 1 candidato + 3 vecinos
    revalidados (f, pdf y sombra recalculados) el ruido sube frente a 8 luces
    estratificadas; con 8 candidatos + filtro por normal tampoco. Antes de
    integrar reservorios: comparar contra el baseline a los mismos spp y
    revertir si empeora.

YA CORREGIDO EN ESTA VERSION (no reportar como hallazgo)
  - LOD de texturas: el footprint se calculaba inflando los dos ejes con 1/cos
    y metia ~2 octavas de blur en angulos rasantes; ahora sale del jacobiano
    UV del triangulo con los diferenciales del punto de impacto.
  - Tipo de textura: se decidia con img.is_float, pero el horneado de
    procedurales tambien usa buffer float; ahora lo decide el contenido
    (max > 1) y las escenas sin HDR salen bit-identicas.
  - Entorno: mapeo equirect corregido (u = atan2(-y,x)/2pi+0.5, v = 1-acos(z)/pi),
    el 1/pdf va dentro de 'le' como en las luces de area, y la rama del
    entorno tira rayo de sombra a 1e29 (sin eso la geometria no ocluia el
    cielo y todo salia entre 3% y 8% de mas).
  - MIS: en el ultimo rebote el peso del entorno es 1 (no existe la tecnica
    complementaria) y el entorno se muestrea como tecnica propia, una
    direccion por rebote, para que el MIS no dependa de la CDF de luces.
  - Fireflies: el clamp es por muestra (BTR_CLAMP=64), no por dispatch; con el
    clamp por dispatch el brillo dependia de BTR_POR_PASADA.
  - build.sh compilaba SOLO vulkan/trace.comp: el denoise.spv y su header
    estaban congelados y cualquier cambio en denoise.comp se perdia en silencio.
    Ahora compila los dos shaders y regenera los dos headers.
  - Denoiser: el peso del a-trous se normaliza por la luminancia del CENTRO, asi
    que un firefly rechaza a todos sus vecinos y sobrevive al filtro. Hay un
    prepaso (paso 0) que reemplaza por la mediana del vecindario 3x3.
  - Light BVH: los triangulos emisivos ya no se tratan como omni (llevan cono de
    hemisferio por su normal geometrica) y la caja del nodo cubre los tres
    vertices, no solo v0.
  - Camara: autoexposicion por media geometrica (log) y bloom con el umbral en
    unidades de pantalla. AgX se probo como default y se descarto con medicion
    (lava los colores), ACES sigue por defecto.
  - Dielectricos: el reparto especular/difuso era una moneda (0,5 fijo) con el
    difuso pesado por 2; ahora sale de Fresnel contra el albedo, y pdf_bsdf()
    usa el mismo valor para que el MIS cuadre (recibe el albedo, y el MIS del
    cielo necesita alb_ant).
  - Un solo clamp para todo el pixel: ahora la indirecta tiene el suyo
    (BTR_CLAMP_IND=8), que es donde viven los fireflies de rebotes.
  - La varianza por pixel se suaviza 3x3 antes del denoiser: donde salia
    subestimada quedaba una mota sin filtrar.
  - Any-hit en ocluido(): probado y DESCARTADO, medido 0,0682 contra 0,0653
    s/spp. Al no poder achicar tmax no poda las cajas de atras.
  - Luces (BTRB): area con 4 formas y spread, spot con spot_blend, radio en las
    de punto y angulo en el sol. El spread se normaliza por pi*sin^2(theta_c)
    con el perfil cos aparte: con 1/(1-cos) salia 7,7% oscuro. Validado contra
    Cycles en Standard: +0,9% de media.
  - BTR_K1/BTR_K2: luces por muestra (8/2). Con 2/1 es ~18% mas rapido pero
    pierde 3% de energia con muchas luces, causa sin determinar.
  - Denoiser guiado por la varianza real del render (L y L^2 en el canal w del
    mismo buffer) y filtrado separado de difusa y especular. La L^2 se acumula
    POR MUESTRA: al principio se elevaba al cuadrado la suma del lote de 4 y el
    coeficiente de variacion salia 1.73 constante en toda la imagen (el filtro
    no medía nada y filtraba 2.7x de mas en todas partes).
  - Prepaso anti-firefly: el umbral absoluto es 1e-4 (en lineal las paredes
    valen 0.005-0.02; con +0.1 un firefly de 0.09 pasaba intacto). La emision
    no pasa por el filtro especular (se suma al final) para no comerse el borde
    de las luces.

INDICE
El primer archivo es README.md: requisitos, build, uso, formato .btr, perillas,
verificacion contra Cycles y limitaciones. Despues viene el codigo.
"""


def main():
    archivos = recolectar()
    bloques = []
    total_lineas = 0
    total_bytes = 0
    for rel in archivos:
        texto = leer(rel)
        if texto is None:
            continue
        recorte = RECORTES.get(rel)
        if recorte:
            lineas = texto.splitlines()
            omitidas = len(lineas) - recorte
            texto = "\n".join(lineas[:recorte])
            texto += (f"\n\n// ... tabla de {omitidas} lineas omitida "
                      f"(32x32 x 3 floats: transformA, transformB, albedo de la LTC de sheen; "
                      f"se genera con el script de titzian/ltc-sheen) ...\n")
        bloques.append((rel, texto))
        total_lineas += texto.count("\n") + 1
        total_bytes += len(texto.encode("utf-8"))

    cab = cabecera(len(bloques), total_lineas, total_bytes)
    indice = "\n".join(f"  {i+1:2d}. {rel}" for i, (rel, _) in enumerate(bloques))

    pedido = ""
    ruta_pedido = os.path.join(RAIZ, "tools", "pedido_ia.txt")
    if os.path.exists(ruta_pedido):
        with open(ruta_pedido, encoding="utf-8") as fp:
            pedido = fp.read()
    partes = [pedido, cab, indice, "\n"]
    for i, (rel, texto) in enumerate(bloques):
        n = texto.count("\n") + 1
        partes.append(f"\n{'='*80}\nARCHIVO {i+1}/{len(bloques)}: {rel}   ({n} lineas)\n{'='*80}\n")
        partes.append(texto if texto.endswith("\n") else texto + "\n")

    with open(SALIDA, "w", encoding="utf-8") as f:
        f.write("".join(partes))

    kb = os.path.getsize(SALIDA) / 1024
    print(f"escrito {SALIDA}")
    print(f"{len(bloques)} archivos, {total_lineas} lineas, {kb:.0f} KB (~{kb*1024//4//1000}k tokens)")
    for rel, texto in bloques:
        print(f"  {len(texto.encode('utf-8'))//1024:5d} KB  {rel}")


if __name__ == "__main__":
    main()

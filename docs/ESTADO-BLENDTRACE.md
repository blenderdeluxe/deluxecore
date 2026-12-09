# BlendTrace — estado y pendientes (handoff)

Fecha: 2026-12-08, fin de sesion. Este archivo es el punto de arranque de la
proxima sesion: que esta hecho, como se mide y que falta.

## Como compilar y medir

```bash
cd ~/Proyectos/blendtrace
export PATH="$HOME/.local/opt/glslang/usr/bin:$PATH"
export LD_LIBRARY_PATH="$HOME/.local/opt/glslang/usr/lib/x86_64-linux-gnu:$LD_LIBRARY_PATH"
GLSLC=glslc VKINC="$HOME/.local/opt/vkinc" IMATH=/usr/include/Imath ./build.sh
```

Render CLI: `./blendtrace_vk escena.btr salida.png <spp> <w> <h>`

**Regresion obligatoria** (480x270, 64 spp): cornell media **93,38** desv 54,36;
vidrio **106,62** desv 47,26. Si se mueve mas de 0,05, algo se rompio.

## OJO: la semilla es aleatoria por defecto

`semilla_render()` usa entropia + reloj. Dos corridas NUNCA son comparables
pixel a pixel salvo que se fije:

```bash
BTR_SEED=777 ./blendtrace_vk ...
```

Con semilla fija, dos builds se comparan de verdad. Las medias solas se pueden
comparar sin semilla, pero **cualquier afirmacion de "solo cambian los bordes"
exige BTR_SEED**.

## OJO: la iGPU se puede quedar colgada

Al final de esta sesion la UHD 620 dejo de completar workgroups: el proceso
gasta CPU esperando y no hay salida. El mismo binario que funcionaba antes
tambien se cuelga, asi que es el dispositivo, no el codigo.

- Sintoma: se queda despues de imprimir la lista de dispositivos Vulkan.
- Workaround: `BTR_DEVICE=llvmpipe` (funciona, mas lento).
- Arreglo real: reiniciar la laptop (o resetear el device con root).

## Hecho y verificado en esta tanda

1. **Bugs del informe externo** (todos verificados contra el codigo antes):
   - Capas Cryptomatte sin voltear en modo addon (el Pick apuntaba al objeto
     espejado). Verificado: la esfera estaba en mitades opuestas en Normal y en
     CryptoObject; ahora coinciden.
   - Manifiesto JSON con `escapar_json()`.
   - `vm2_*` se leia dentro de `magic[3] >= 'H'`; ahora en `>= 'G'` (los .btr
     BTRG habian perdido su VM de rugosidad/metal).
   - `aov()` usaba el metal como rugosidad cuando vm2 escribe Metallic.
   - `luz_medio()` sumaba emisivos (tipo 3) y entorno (tipo 4) como si fueran
     luz direccional, sin direccion ni oclusion.
   - Descartado por medicion: el prefijo hex de Cryptomatte (`& 0x0fffffff`
     reproduce los prefijos de Cycles) y el clamp de registros de la VM (las 26
     lecturas ya usan `clamp(s,0,15)`).

2. **TLAS/BLAS** (instancing real): mallas repetidas no emisivas se suben una vez
   en local; cada instancia guarda w2o/o2w/cajas/raiz/obj en 32 floats dentro de
   `extra` (0 bindings nuevos); el shader recorre TLAS->BLAS, lleva el rayo a
   local sin normalizar `d` y devuelve el triangulo a mundo antes de sombrear.

   Medido en inst200 (200 x 1.280 tris): 256.000 -> 1.280 tris subidos, RSS
   168.028 -> 76.840 KB, 1,85 -> 1,34 s. Con `BTR_SEED=777`: media 104,7273 vs
   104,7274 (0,00012%) y 17 pixeles distintos de 57.600 (siluetas, float).
   `BTR_TLAS_OFF=1` vuelve al camino viejo.

3. **Addon 1.7.1**: Rebotes y Clamp indirecto en el panel; barra de progreso
   leyendo `pasada k/N` (16 pasadas en 64 spp) y estado "muestra k/N".
   Publicado y confirmado por la API (22.258 B).

4. **Instrumento del MIS** (`BTR_DEBUG_MIS_CAMINO=1`, CSV en `BTR_MIS_CSV`):
   por camino anota aportes y pesos de NEE y de los impactos por BSDF. Con
   `BTR_SEED` fija el render es **pixel-identico** con el instrumento encendido
   y apagado (verificado).

   Medido en `tools/escena_emision.py` (64x36, 4 spp): 4.896 eventos de NEE con
   peso medio 0,993; 65 impactos por BSDF con peso medio 0,260; 59 pixeles con
   las dos tecnicas. Suma ~1,25 => **el +25% es doble conteo del mismo emisor**,
   no un error de `pdf_luz_bvh` ni del factor K.

5. **BTR_SEED** y **BTR_DEVICE** (`<trozo del nombre>` para forzar GPU).

## Pendientes, en orden

1. **MIS correcto**. Ya se sabe de donde viene el +25%. Falta el reparto que sume
   1 por evento: la pdf de la NEE tiene que incluir la probabilidad de haber
   elegido ESA luz (`p_sel(L)`) y el impacto por BSDF solo puede llevar peso si
   esa luz estaba en el conjunto muestreado; si no, peso 1. Verificar con el
   instrumento: peso medio NEE + BSDF ~ 1 y la media debe quedarse en 1,1437
   (backroom 128 spp), no en 1,4262.

2. **Regresion completa tras el reinicio**: correr cornell/vidrio en la iGPU y
   confirmar 93,38 / 106,62 (en esta sesion la ultima corrida valida en GPU fue
   antes del cuelgue; las de llvmpipe dan lo mismo pero mas lento).

3. **TLAS con movimiento**: el hueco [20..23] de la tabla de instancias quedo
   reservado para la matriz del frame anterior (motion vectors por objeto y
   SVGF). Requiere que el .btr lleve dos frames.

4. **`--frames` en el addon**: exportar un .btr por frame y fijar la exposicion
   del primero (la del motor ya se puede fijar con `BTR_EXPOSURE`; en modo addon
   el EXR es lineal y la exposicion la pone Blender).

5. **Cryptomatte**: falta la prueba del cuentagotas en el compositor (es
   interactiva; lo automatizable ya esta verificado).

6. **CDF del entorno a 512x256**: sin medir; solo ayudaria con soles puntuales.

## Trampas ya pagadas (no repetir)

- Editar `src/shader_spv.h` a mano no sirve: se regenera en `build.sh`; si se
  edita el `.comp` y no se recompila, el binario corre el SPIR-V viejo.
- `str.replace()` sobre una variable de Python no escribe el archivo: verificar
  con `count()` despues de `open(p,'w').write(s)`.
- El EXR del motor va en ZIP: `tools/leer_exr.py` lo lee sin dependencias (el
  modulo `OpenEXR` no esta instalado).
- Comparar imagenes sin `BTR_SEED` es comparar ruido.

# DeluxeCore (BlendTrace)

Path tracer propio para escenas exportadas de Blender: C++17 y Vulkan compute, sin
Embree, sin OptiX y sin librerías de terceros más allá de la carga de Vulkan,
OpenEXR/Imath (solo para el EXR multicapa) y zlib.

El objetivo del proyecto es entender y controlar el pipeline completo —formato de
escena, BVH, BSDF, muestreo, denoise y salida—, no ganarle a Cycles. Las
comparaciones que aparecen acá están medidas, no estimadas.

## Integración con Blender y salida HDR

Instala `tools/blendtrace_addon.py` y configura las rutas al binario Vulkan y a
`tools/exportar_btr.py` en sus preferencias. Selecciona **DeluxeCore** como motor.
El panel de render permite ajustar muestras, denoise y **Film Transparent**.

El complemento entrega **pases lineales float**, no un PNG ya tonemapeado.
Blender aplica su gestión de color al guardar PNG/JPEG. Selecciona
**OpenEXR Multilayer** para conservar `Noisy Image`, `Denoised Image`, `Combined`
y los pases de iluminación, albedo, normal, profundidad y AO. Las dos imágenes
HDR se conservan antes de bloom, exposición y tonemapping; con denoise apagado
son idénticas. JPEG guarda RGB; usa PNG RGBA o EXR para transparencia.

La exportación del complemento se ejecuta en otro proceso para evitar que el
horneado cambie materiales, selección o motor de la escena abierta. Lee la
superficie conectada al Material Output activo, incluso a través de reroutes,
**Node Groups** (se aplanan por su salida Surface) y **Mix/Add Shader**. Acepta
Principled, Glass, Emission, Diffuse, Glossy y Transparent: la Glass se traduce
a transmisión con su IOR y rugosidad, la Emission a emisor, y un Mix Shader con
Transparent a opacidad (rama opaca) o a **alpha cutout** si el Fac viene de una
textura. Un nodo Mapping antes de la textura se guarda como escala/offset de UV
por material y se aplica en la GPU (también a los gradientes del mipmap). Un
árbol que no encaje en esos casos informa un error en vez de exportar cualquier
cosa.

La cadena procedural que corre en la GPU admite **Object y Generated por
objeto**: el motor guarda, por triángulo, el índice de la instancia, y una tabla
con su matriz mundo→objeto y su caja local. Así dos objetos que comparten
material y están rotados o separados reciben cada uno su propia coordenada, como
en Blender, en vez de compartir la caja del material. `BTR_SIN_OBJETOS=1` apaga
la tabla para comparar contra el comportamiento anterior.

El World usa su salida activa. Un HDRI equirectangular directo se exporta sin
horneado; Nishita, Mapping y otros árboles de World se evalúan con Cycles en una
escena vacía y un proceso aislado, generando un mapa HDR que ilumina el trazador
Vulkan. `BTR_ENV_MAX` controla la resolución (2048 por defecto) y
`BTR_ENV_SAMPLES` el horneado (16 por defecto). Esta es una ruta de compatibilidad,
**no un modelo de cielo propio superior a Nishita**. World Volume y World con
Light Path no están soportados por esta representación.

Film Transparent oculta el fondo para cámara y conserva la iluminación del World
y su presencia en reflejos. El alpha se integra por muestra, con el mismo jitter
blue noise y la misma lente que el color: incluye cobertura parcial en bordes.
No implementa todavía las opciones especiales de transparencia de vidrio de
Cycles. El EXR lleva RGB premultiplicado; el PNG lleva alpha recto.

Cada invocación combina entropía del sistema, tiempo y frame para cambiar la
semilla del trazador y la transformación de la tabla blue noise. La semilla se
imprime y se guarda en `blendtrace:seed` del EXR nativo. La tabla base reutiliza
un patrón fijo; la secuencia efectiva del render nunca usa una semilla fija.
Cambiar la semilla evita repetir el patrón, pero no reemplaza aumentar muestras
ni constituye un denoiser temporal para animación.

El ejecutable nativo acepta `.png` y `.exr`; JPEG se genera desde Blender.
`render.sh` conserva muestras y resolución del archivo cuando se omiten sus
argumentos. El último lote calcula solo las muestras restantes (9 spp son 9).
La exportación fallida detiene el wrapper y no reutiliza escenas temporales viejas.

Prueba de integración (Blender, Vulkan, Python con numpy, Pillow y OpenEXR):

```bash
python3 tests/test_pipeline.py
```

Comprueba alpha, suma de pases, semillas variables, Nishita, selección del nodo
activo, lectura BTRB y guardado PNG/JPEG/EXR desde el complemento. La velocidad
y la calidad comparativa requieren benchmarks con las escenas y GPU objetivo.

```
escena.blend ──(tools/exportar_btr.py, bpy)──▶ escena.btr ──▶ blendtrace_vk ──▶ PNG / EXR
```

---

## Requisitos

| Componente | Uso | Versión probada |
|---|---|---|
| g++ con C++17 | compilar | 13.x |
| Vulkan loader + headers | render | 1.3 (`libvulkan.so.1`) |
| `glslc` (glslang) | compilar los shaders | 15.x |
| OpenEXR + Imath | EXR multicapa | 3.1 |
| zlib | PNG | 1.2 |
| Blender | exportar la escena | 5.2 / 5.3 |

Probado en Linux (Intel UHD 620 y RTX 3090) y en Windows con MinGW.

## Compilar

```bash
./build.sh
```

Compila `vulkan/trace.comp` y `vulkan/denoise.comp` a SPIR-V, genera los headers
`src/shader_spv.h` y `src/denoise_spv.h` desde ese SPIR-V y enlaza
`./blendtrace_vk`.

Variables útiles: `GLSLC` (ruta a glslc), `VKINC` (headers de Vulkan, por defecto
`~/.local/opt/vkinc`), `IMATH` (`/usr/include/Imath`).

> Los dos shaders se compilan **siempre**. Si se agrega un `.comp` nuevo hay que
> sumarlo a `build.sh` y a su header: con un `denoise.spv` congelado los cambios
> al shader del denoiser no llegan a correr y el síntoma es "mi cambio no hace
> nada".

## Uso

Lo más cómodo es el wrapper, que exporta y renderiza en un paso:

```bash
./render.sh escenas/cornell.blend ~/cornell.png 256 1280 720
BTR_EXR=1 ./render.sh escenas/cornell.blend ~/cornell.png 256 1280 720 ~/cornell.exr
```

A mano:

```bash
blender -b escenas/cornell.blend --python tools/exportar_btr.py -- /tmp/cornell.btr
./blendtrace_vk /tmp/cornell.btr ~/cornell.png 256 1280 720
```

`BTR_EXR=1` escribe además un EXR multicapa con `beauty` (crudo, sin denoise),
`beauty_denoised`, los cinco pases (`diffuse_direct`, `diffuse_indirect`,
`specular_direct`, `specular_indirect`, `emission`) y los AOVs (albedo, normal,
position, ao, depth, alpha, motion).

## Formato `.btr`

Binario little-endian escrito por `tools/exportar_btr.py`. Cabecera `BTRC`
(versión 12; el lector acepta BTR5..BTRC), dimensiones/muestras/rebotes y dos
`uint32` nuevos: frame y flags (bit 0 = Film Transparent). Después:

1. **cámara** — posición, objetivo, up, fov, apertura y distancia de foco (DOF).
2. **mundo** — color y fuerza; si el `Background` tiene una textura de entorno,
   su índice y su fuerza.
3. **materiales** — base, emisión, rugosidad, metalicidad, transmisión, IOR,
   coat, sheen y los índices de textura (base, emisión, rugosidad, metal, normal).
4. **cadena procedural** — 18 `vec4` por material (ruido, checker, gradiente, etc.).
5. **texturas** — `w`, `h`, `tipo` y los texeles: RGBA8 (color sRGB o dato lineal)
   o 4 medios float por texel en las HDR.
6. **mallas** — vértices con normal, triángulos con índice de material y la lista
   de matrices de instancia.
7. **luces** — desde BTRB cada luz ocupa 20 floats: `tipo`, posición, dirección,
   color, potencia, `size_x`, `size_y`, `spread`, eje X local, `spot_size`,
   `spot_blend`, radio de sombra suave y forma (0 cuadrado, 1 rectángulo,
   2 disco, 3 elipse). El lector acepta BTR5..BTRC; en los archivos viejos las
   áreas se muestrean como disco de diámetro `size`.

## Qué hace el motor

**Materiales (Principled).** Difuso, GGX con muestreo VNDF y Smith separable,
compensación de multiscattering (Turquin) para que el metal rugoso no se apague,
especular dieléctrico, coat (con su propia rugosidad e IOR), sheen por LTC
(Zeltner et al. 2022), transmisión/vidrio con Fresnel y reflexión/refracción, y
un subsurface aproximado por transmisión difusa. Las texturas procedurales de
Blender se hornean a imagen en el exportador.

**Luces y muestreo.** NEE para luces de área (cuadrado, rectángulo, disco y
elipse, con el eje X del objeto y el recorte por `spread` normalizado por
π·sin²θ), punto (con `shadow_soft_size` para sombras suaves), sol (con su
diámetro angular) y spot (`spot_size`/`spot_blend`); las mallas emisivas se
muestrean como triángulos (hasta 8192; más que eso y el Light BVH se hace caro).
El Light BVH agrupa luces por mediana de potencia y lleva un **cono de emisión**
por nodo para no gastar rayos de sombra en paneles que apuntan al otro lado. El
entorno HDRI equirect se muestrea por importancia con una CDF 2D de 256×128
(luminancia × sin θ) y entra al MIS contra la BSDF. El emisor de área/disco que
ve la cámara se intersecta analíticamente en el rayo primario y entra al pase
`emission`: sin eso una lámpara no aparecía en el pase y el bloom de post no
tenía de dónde salir.

**Cámara.** Pinhole con jitter de píxel; `BTR_JITTER_GAUSS=1` (por defecto) usa
Filter Importance Sampling con una gaussiana truncada en vez de jitter uniforme.
DOF de lente delgada con apertura y plano de foco.

**Texturas.** `VkImage` con mipmaps generados en CPU (en espacio lineal para las
sRGB), filtrado trilineal con anisotropía hasta 16× y LOD calculado desde el
jacobiano UV del triángulo en el punto de impacto. El tipo de textura lo decide el
contenido: RGBA8 sRGB para color, UNORM para datos y medio float para HDR.

**Denoiser.** Filtro a-trous (wavelet) sobre la iluminación demodulada por albedo,
guiado por normal, albedo y **varianza real por píxel**. Antes de la cadena corre
un prepaso anti-firefly (un píxel que se dispara sobre la mediana 3×3 de su
vecindario se reemplaza por el promedio de los vecinos) y la difusa y la
especular se filtran por separado: la difusa con la cadena completa, la especular
con menos iteraciones y sin guía de albedo, para no borrar los reflejos. Corre en
GPU y tiene versión de CPU como respaldo.

**Salida.** PNG con tonemap ACES (por defecto), AgX o lineal; autoexposición por
media geométrica; compresión de altas luces (estilo Corona) opcional; saturación
y bloom. EXR multicapa en HDR lineal antes de los efectos de salida. Blender
gestiona su propia salida y color al usar el complemento.

**Extras.** Niebla volumétrica por delta tracking con NEE en cada dispersión,
cáusticas por photon mapping en CPU, bloom multi-escala y clamp de fireflies por
muestra.

## Variables de entorno

Todas son opcionales; entre paréntesis el valor por defecto.

**Calidad y coste**
`BTR_BOUNCES` (8), `BTR_POR_PASADA` (4), `BTR_CLAMP` (64, clamp por muestra),
`BTR_EXPOSURE` (auto).

**Denoiser**
`BTR_DENOISE=0` apaga, `BTR_DENOISE_ITER` (5), `BTR_DENOISE_JUNTO=1` filtra todo
junto (como antes), `BTR_DENOISE_VAR=0` apaga la guía de varianza,
`BTR_FIREFLY=0` apaga el prepaso, `BTR_FIREFLY_K` (3), `BTR_DENOISE_ALB` (0.20),
`BTR_DENOISE_CPU=1`.

**BSDF y cámara**
`BTR_ROUGH_MIN` (0, path simplification), `BTR_JITTER_GAUSS` (1),
`BTR_EMI_GLOSSY` (0), `BTR_TEX_LOD` (0), `BTR_APERTURA`, `BTR_FOCO`.

**Denoiser (guías)**
`BTR_DENOISE_PROF` (0,05): diferencia relativa de profundidad a partir de la cual
dos píxeles no se mezclan. Evita que el filtro pase iluminación entre dos
superficies paralelas (una pared delante de otra). 0 lo apaga.

**Denoiser (por lóbulo y rugosidad)**
La difusa y el especular se filtran con su **propia varianza** (el shader
acumula L² de cada lóbulo) y el especular va guiado por la rugosidad del primer
impacto: con `BTR_DENOISE_ROUGH` (0,05) o menos no se filtra (un vidrio pulido
es un espejo y el a-trous borraba el reflejo), y por encima el peso del vecino
cae con la diferencia de rugosidad (caída 0,08). `BTR_DENOISE_PISO` (0,005) es
el piso absoluto de la tolerancia de luminancia; con 0,02 las paredes de un
interior (0,005-0,02 en lineal) se aplanaban.

**Salidas de imagen**
`BTR_PNG_CRUDO=<ruta>` escribe además el beauty **sin denoise**; con `1` el nombre
sale de la salida (`<salida>_crudo.png`). Se revela con la MISMA exposición que el
PNG final, así la única diferencia entre las dos imágenes es el denoiser (más el
bloom y las cáusticas, que solo lleva la final). No cuesta un segundo render: el
beauty crudo ya se conserva para el EXR. Es el par que usa el panel para el
comparador sin/con denoise.
`BTR_PNG_EMISION=<ruta>` escribe **solo el pase de emisión** (`1` →
`<salida>_emision.png`), para difuminar el bloom en post. En el EXR el mismo pase
va en FLOAT como `emission.R/G/B`; el PNG es una vista previa a 8 bits.

**Alpha cutout.** Las texturas se empaquetan RGBA8 (un `uint32` por texel) y el
cuarto byte es el alfa de la imagen. Si un material tiene algún texel con A<250
se marca con `alpha_tex` y corta a 0.5, igual que Cycles: el rayo atraviesa el
texel y la sombra también. Ojo: las luces de área no son geometría, así que un
foco visto a través de un calado sale negro (en Cycles sale blanco).

**AOV y AO**
`BTR_AOV_INTERVALO` (4): cada cuántas pasadas se muestrean el albedo, la normal y
un rayo de AO. Con 4 salen 8 muestras de AO a 128 spp (+0,5 % de tiempo); con 1
una por pasada (+12,5 %) y es lo que conviene para el EXR.

**Muestreo de luces**
`BTR_K1` (8, luces por muestra en el primer rebote), `BTR_K2` (2, en los
siguientes), `BTR_CLAMP` (64, clamp por muestra de directa+emisión),
`BTR_CLAMP_IND` (8, clamp de la contribución indirecta).

**Entorno**
`BTR_ENV_NEE=0` apaga la NEE del entorno (solo BSDF), `BTR_ENV_MAX` (2048 al
exportar).

**Imagen**
`BTR_TONEMAP=aces|agx|lineal`, `BTR_EXPO_MODO=media|log`, `BTR_SAT` (1),
`BTR_HC` (0), `BTR_BLOOM` (0.05), `BTR_BLOOM_UMBRAL` (1.2), `BTR_BLOOM_RADIO` (3).
Al pedir EXR el bloom se apaga solo (el halo se hace en post con el pase
`emission`); `BTR_BLOOM=1` lo fuerza.

**Texturas**
`BTR_TEX_MAX` (8192), `BTR_TEX_MIP`, `BTR_TEX_ANISO_OFF`, `BTR_TEX_DUMP`.

**Exportador (bpy)**
`BTR_BEVEL` (0, metros), `BTR_BEVEL_SEG` (2), `BTR_BEVEL_ANG` (30°).

**Extras**
`BTR_CAUSTICS` (0, cantidad de fotones), `BTR_CAUSTICS_ESC` (1),
`BTR_FOG_G`, `BTR_FOG_H`.

## Escenas de ejemplo

`escenas/*.blend` se regeneran con los scripts de `tools/escena_*.py`:

```bash
BL=$HOME/Descargas/blender-5.2.0-linux-x64/blender
$BL -b --factory-startup --python tools/escena_cornell.py -- escenas/cornell.blend
```

Hay escenas de Cornell, metales, vidrio/prisma, cera (SSS), texturas, HDR,
entorno HDRI, muchas luces, bloom, instancias, procedural, normal map y un
`backroom` pensado para cazar fireflies (tiras emisivas en el techo, suelo
brillante y un metal pulido que las refleja).

## Bump por VM (BTRH)

El nodo `Bump` no hornea: su entrada `Height` se compila como un **tercer
programa** de la VM por material y el shader la evalua en tres puntos del plano
tangente para sacar el gradiente (diferencias finitas). El relieve se aplica a
la normal de sombreado antes de cualquier lobulo, asi que afecta a difusa,
especular y NEE a la vez.

- Formato **BTRH**: el bloque de material pasa de 16 a 20 floats
  (`vm3_off, vm3_cnt, vm3_out, bump_strength`).
- Escala: `strength * distance` del nodo, igual que Cycles, con un factor 2,8
  porque el gradiente se mide sobre `1e-3 * tamano del objeto` en vez del pie
  de pixel que usa Cycles. Medido con `tools/escena_vm_bump.py` contra Cycles
  (detalle de alta frecuencia sobre el plano): Cycles **10,5**; motor **5,94**
  con factor 2 y **11,9** con 3. Ajustable con `BTR_BUMP_ESCALA`.
- Escena de prueba: `tools/escena_vm_bump.py` (Noise -> Bump -> Normal,
  correlacion **0,992** contra el render de Cycles del mismo `.blend`).

## Cryptomatte (BTRI)

Dos pases **independientes**, como en Blender: `CryptoObject` y
`CryptoMaterial`. Se piden con `BTR_CRYPTO_OBJ` / `BTR_CRYPTO_MAT` y el valor
es el numero de capas (ranks); 0 o sin variable = apagado y no reserva ni un
byte. El addon los mapea desde las casillas nativas del View Layer
(`use_pass_cryptomatte_object` / `..._material`) con
`pass_cryptomatte_depth` (6 por defecto -> 3 capas -> 6 ids por pixel).

Cada capa es un RGBA float con dos pares (id, cobertura) ordenados de mayor a
menor. El id es `hash_a_float(murmur3_32(nombre))`, y el EXR lleva los cuatro
metadatos que Blender necesita: `cryptomatte/<hex7>/{name,hash,conversion,
manifest}` (MurmurHash3_32, uint32_to_float32). Verificado: los hashes del
manifiesto coinciden con la implementacion de referencia de MurmurHash3_x86_32
y la cobertura de un pixel de silueta suma 1,00.

## Instrumento del MIS de emisivos (BTR_DEBUG_MIS_CAMINO)

Con `BTR_DEBUG_MIS_CAMINO=1` el shader reserva un `vec4` por pixel al final de
`b_pases` y, solo en la muestra 0 (un hilo por pixel, sin atomics), anota:

- `x` = aportes de NEE sobre triangulos emisivos en ese camino
- `y` = suma de los pesos que habria puesto la heuristica de potencia (lado NEE)
- `z` = impactos emisivos encontrados por el rayo de BSDF
- `w` = suma de los pesos del lado BSDF

El host lo vuelca a un CSV (`BTR_MIS_CSV`, por defecto `mis_camino.csv`) con una
linea por pixel que recibio algo y un resumen por stdout.

Medido en `tools/escena_emision.py` (tira emisiva mirando hacia abajo, 64x36,
4 spp): 4.896 eventos de NEE con peso medio 0,993 y 65 impactos por BSDF con
peso medio 0,260; 59 pixeles con las dos tecnicas en el mismo camino. Sumar los
dos lados da ~1,25: ahi esta el +25% de energia que se veia al encender el MIS.
O sea: no era un error de `pdf_luz_bvh` ni del factor K, era doble conteo del
mismo emisor.

## Elegir GPU (BTR_DEVICE)

`BTR_DEVICE=<trozo del nombre>` fuerza un dispositivo Vulkan concreto (por
ejemplo `BTR_DEVICE=llvmpipe` para seguir trabajando si el driver de la iGPU se
queda colgado). Sin la variable se elige por tipo: discreta > integrada > resto.

## Instancias (TLAS/BLAS)

Una malla que se repite se sube **una sola vez** en espacio local y cada
instancia guarda su matriz (w2o y o2w, caja local, raiz de su BLAS e id de
objeto) en la tabla de instancias dentro de `extra`: 32 floats por instancia,
`params.tlas` con base y cantidad. No agrega ningun binding.

El shader recorre TLAS -> BLAS con el rayo llevado a local por w2o y `d` **sin
normalizar** (asi `t` sigue en unidades de mundo y se compara directo contra el
resto). Al golpear, el triangulo se devuelve a mundo con o2w y las normales con
la inversa traspuesta, de modo que `normal_mapeada()`, `gradientes_uv()` y el
Bump siguen viendo lo mismo que antes.

Las mallas **emisivas** no se deduplican: el Light BVH las muestrea y necesita
sus triangulos en mundo.

Medido en `tools/escena_instancias200.py` (200 copias de 1.280 tris, 160x90):

- geometria subida: 256.000 -> 1.280 tris
- RSS: 168.028 KB -> 76.840 KB
- tiempo total: 1,85 s -> 1,34 s
- con `BTR_SEED=777` fija (sin ella la semilla es aleatoria y el A/B es ruido):
  media 104,7273 contra 104,7274 (0,00012%) y **17 pixeles distintos de 57.600**,
  todos en siluetas por redondeo de float

`BTR_TLAS_OFF=1` vuelve a la expansion en CPU para comparar A/B.

## Nombres en el .btr (BTRI)

Los `.btr` desde la version BTRI terminan con dos tablas de nombres, escritas
despues del bloque de bytecode de la VM:

```
u32 n_mat_names;  por cada nombre: u16 len + len bytes UTF-8
u32 n_obj_names;  por cada nombre: u16 len + len bytes UTF-8
```

`n_obj_names` sigue **el mismo orden en que el exportador expande las
matrices de instancia**, que es el orden en que el motor reparte los indices
de objeto: por eso una malla repetida 200 veces da 200 nombres y cada
triangulo expandido conserva su objeto. Medido: `inst200.blend` ->
`nombres: 1 materiales, 200 objetos`.

Los `.btr` anteriores a BTRI (BTRH y hacia atras) se leen igual: los vectores
quedan vacios y el nombre del objeto se sintetiza cuando haga falta. Verificado
con un `.btr` BTRG: misma imagen (93,40) que su equivalente BTRI (93,39).

## VM de nodos (BTRF)

Los materiales con grafo procedural ya no dependen de hornear a textura: el
exportador compila Base Color a bytecode y el motor lo interpreta por impacto.
Cada instrucción son 8 floats (`op, dst, s1, s2, s3, const_off, p1, p2`) y hay
16 registros `vec4`; el bytecode y el pool de constantes van al final del SSBO
`extra`, así que no se agrega ningún binding (sigue entrando en la UHD 620).

Nodos compilados hoy:

- Coordenadas: `TexCoord` (UV, Object, Generated por objeto), `Mapping`,
  `New Geometry` (Position, Normal, Incoming).
- Texturas: `Noise`, `Checker`, `Wave` (bandas y anillos), `Voronoi` (F1),
  `Gradient` (lineal, cuadrático, easing, diagonal, radial, esférico), `Brick`
  pendiente.
- Color: `Color Ramp` (LINEAR/CONSTANT, N paradas), `Mix` (MIX, ADD, MULTIPLY,
  SCREEN, OVERLAY, DIFFERENCE, DARKEN, LIGHTEN), `Hue/Saturation`, `Invert`,
  `RGB`.
- Matemática: `Math` (24 operaciones + clamp), `Vector Math` (suma a producto
  punto, longitud, normalizar, reflect, project, scale), `Map Range`, `Clamp`,
  `Separate XYZ`, `Combine XYZ`, `Separate/Combine Color`.

Cómo se prueba: `tools/escena_vm_checker.py` (Checker→Ramp) y
`tools/escena_vm_nodos.py` (Voronoi→MapRange→Ramp y Wave→Ramp→Mix) exportan sin
hornear y se comparan contra la versión horneada con `BTR_FORZAR_BAKE=1`; la
correlación del damero VM contra el horneado de Cycles dio 0,995–0,998.

Aviso de implementación: la paridad del `Checker` se calcula con `fract` y un
sesgo de `1e-4`, no con `floor()` directo. Un plano apoyado en `z = 0` tiene
`z = ±1e-6` por cancelación en `o + d·t`, y el signo cambiaba por píxel: la
paridad salía aleatoria en una zona circular alrededor del centro. El sesgo deja
`z = 0` siempre del lado de `floor(0) = 0`, igual que Blender.

`BTR_VM_DEBUG=n` pinta el registro n al terminar el bytecode (1 = coordenada,
2 = escala del checker, 3 = bases del bloque, 4 = registro 1) y
`BTR_DEBUG_VM=1` vuelca el bytecode desde el host.

## Verificación

Todo cambio de energía o de ruido se mide contra Cycles (`view_transform =
"Standard"`, sin denoise) o contra una referencia propia convergida:

```bash
BTR_TONEMAP=lineal BTR_EXPOSURE=1 BTR_DENOISE=0 ./blendtrace_vk escena.btr out.png 256 320 240
```

Últimas mediciones (Intel UHD 620 si no se dice otra cosa):

| Qué | Resultado |
|---|---|
| Cornell 128 spp 640×360 (RTX 3090) | 2,0 s |
| Texturas como `VkImage` + mips | escena sin texturas bit-idéntica; con texturas +0,1 % de media |
| HDRI de entorno vs Cycles | razón de medias 1,002 |
| Mallas emisivas vs Cycles | 1,9 % |
| Coat / sheen vs Cycles | 1,02–1,03 / dentro del 4 % |
| Ruido a 64 spp en el HDRI | RMSE 5,36 con NEE vs 11,16 sin NEE |
| Grano del denoiser (backroom, 128 spp) | 0,0358 sin filtro → 0,0250 filtro único → **0,0074** con varianza real + prepaso + FIS (−70 %) |
| Reparto Fresnel de lóbulos (sin denoise, 128 spp) | 0,03424 → 0,02197 (−36 %) con la media intacta |
| Clamp de la indirecta en 8 | cuesta 1,2 % de energía y quita los fireflies de rebotes |
| Luces completas (escena `luces`) vs Cycles | +0,9 % de media (rectángulo con spread 60°, disco, spot con `blend` 0,35 y punto con radio 0,4) |

Aviso para medir ruido: un RMSE contra una referencia de 1024 spp se satura si la
referencia todavía tiene grano, y cualquier diferencia de tonemap o de
autoexposición entre las dos imágenes introduce errores del 60 % que no son bugs.

## Limitaciones conocidas

- La compatibilidad de materiales cubre Principled, Glass, Emission, Diffuse,
  Glossy, Transparent, Mix/Add Shader y Node Groups. No es un evaluador general
  de todos los nodos: un Mix entre dos superficies opacas se promedia en sus
  parámetros, un Fac constante intermedio con Transparent se exporta opaco y
  hay una sola transformación de UV (Mapping) por material. SSS es aproximado.
- El cielo horneado pierde detalle según su resolución; el muestreo del entorno
  sigue limitado por la CDF descrita más abajo. No se afirma superioridad frente
  a Nishita, Corona, RenderMan o Hyperion.
- El muestreo adaptativo se desactiva con Film Transparent: hasta medir también
  la varianza de cobertura, parar por luminancia puede dejar bordes sin converger.

- **Sin TLAS/BLAS.** El instancing expande las matrices en el host: 200 esferas son
  10 M de triángulos y 27 s de carga. La rama `instancing-tlas` quedó abandonada
  (con más de una instancia el rayo golpeaba solo la primera).
- **Sin MIS para mallas emisivas.** La NEE de triángulos usa peso 1: en un metal
  pulido que refleja un panel chico queda grano (se ve en el borde de la esfera
  del backroom a 128 spp). La infraestructura ya está (`pdf_luz_bvh()` con la
  ruta de cada hoja en `Tri.md.y/.z`), pero al aplicar el peso complementario en
  el impacto la emisión se cuenta dos veces y la media sube 25 %: falta depurar
  por qué no cierra la suma de los dos pesos.
- **`BTR_K2` por debajo de 2 pierde energía** con muchas luces (~3 % medido a
  512 spp en el backroom): la probabilidad que devuelve el Light BVH no cuadra
  exactamente con la del estimador. Por eso el default sigue en 8/2.
- **Motion vector solo de cámara.**
- **`BTR_EMI_GLOSSY` no conviene subirlo.** El txt de mejoras proponía 0,35
  para las mallas emisivas; medido en backroom a 128 spp con el denoiser, el
  default 0 (NEE del emisivo en todos los rebotes y el BSDF solo para los
  caminos delta) da grano 0,00724, mientras que 0,25 da 0,02863 y 0,35 da
  0,03077 — cuatro veces más ruido a cambio de 0,3 % de energía. El umbral
  existe solo para depurar.
- **HDRI con sol muy chico.** La CDF de 256×128 (celda de 1,4°) sigue sin
  muestreo jerárquico ni conos: un sol más fino que una celda se reparte:
  un sol concentrado sigue siendo ruidoso.
- **iGPU con 11 storage buffers por stage y sin bindless.** Todo lo que no es
  textura va en un único SSBO y los ocho samplers son un `switch` constante.
- **El trazador de CPU (`src/blendtrace.cpp`) es legacy**: solo lee BTR1. El motor
  vivo es el de Vulkan; del camino CPU se usa el denoiser como respaldo.

## Estructura

```
src/vulkan_render.cpp   host Vulkan: carga .btr, BVH, luces, texturas, denoise, salida
vulkan/trace.comp       shader del path tracer (BSDF, NEE, MIS, entorno)
vulkan/denoise.comp     a-trous + prepaso anti-firefly
src/png.h               PNG sin zlib externo, tonemap ACES/AgX, bloom
src/causticas.h         photon mapping (CPU)
tools/exportar_btr.py   exportador de Blender (mallas, materiales, texturas, luces)
tools/escena_*.py       generadores de las escenas de prueba
tools/ui.py             visor/ajustes rápidos
tools/exportar_para_ia.py  volcado del código en un .txt para revisión externa
escenas/                escenas de prueba en .blend
```

## Historial corto

- v4.14 — **adaptive sampling opcional** (`BTR_ADAPT`, apagado): los píxeles
  con error relativo por debajo del umbral dejan de trazar y repiten su media,
  así el divisor no cambia y la imagen sale idéntica. Escena `luces` 256 spp:
  35,2 → 32,7 s (−7 %); backroom 256 spp: sin cambio (casi ningún píxel llega
  al 5 % de error), por eso queda apagado por defecto.
- v4.13 — **alpha cutout**: el cuarto byte de la textura lleva el alfa real de
  la imagen y el material corta a 0.5 cuando encuentra algún texel
  semitransparente (hojas, rejas, calados). El corte vale también para las
  sombras: `ocluido()` reanuda el rayo tras un texel transparente. Sin cambio
  de formato; las texturas opacas siguen escribiendo 255.
- v4.12 — el pase especular del denoiser usa las mismas 5 iteraciones que el
  difuso (antes 3). Escena backroom 128 spp: grano 0,00724 → 0,00686 (4 it.) →
  0,00666 (5 it.), media −0,3 %, denoise 41,9 → 49,3 ms. Se corta en 5 y no se
  sube más porque `grano` no mide nitidez: más iteraciones siempre bajan la
  métrica aunque el reflejo se ablande.
- v4.11 — barrido de `BTR_EMI_GLOSSY` (0, 0,25, 0,35, 0,5): el default 0 es
  el más limpio por 4×; el umbral del txt empeora. MIS de emisivos sigue
  abierto: con los pesos puestos la energía sube +25 % aunque la pdf de los dos
  lados coincide.
- v4.10 — CDF del entorno a 256×128 (antes 64×32): un sol de 1° ya no se
  reparte dentro de una celda. Escena `sol.blend`, 64 spp: grano 0,1257 →
  0,1203 (−4,3 %) por 128 KB más de buffer.
- v4.9 — luces de Blender completas: área con las cuatro formas y `spread`,
  spot con borde suave, radio en las de punto y ángulo en el sol (`.btr` BTRB).
- v4.8 — guía de profundidad en el denoiser: dos superficies paralelas a
  distinta distancia ya no se mezclan.
- v4.7 — el `aov()` aplica el normal map (el pase `normal`, el `ao` y la guía
  del denoiser estaban ciegos al relieve), el AO se acumula por pasadas, la
  bitangente lleva el signo de `det` y el Light BVH guarda la ruta de cada hoja
  emisiva (`pdf_luz_bvh()`), base del MIS de emisivos.
- v4.6 — reparto de lóbulos por Fresnel (sin cambiar la media), clamp separado
  de la indirecta, varianza suavizada 3×3 y recorrido ordenado del BVH con el
  tnear en la pila. `BTR_K1`/`BTR_K2` para las luces por muestra.
- v4.5 — la varianza del denoiser se acumula por muestra (antes elevaba al
  cuadrado la suma del lote y daba un valor constante), el prepaso anti-firefly
  usa un umbral absoluto en lineal (1e-4) y la emisión ya no pasa por el filtro
  especular. Grano 0,0250 → 0,0074 a 128 spp. README nuevo.
- v4.4 — denoise separado difusa/especular, varianza real por píxel, FIS y bisel
  de bordes en el exportador.
- v4.3 — prepaso anti-firefly, cono y caja correcta de los triángulos en el Light
  BVH, exposición logarítmica y bloom con umbral en unidades de pantalla.
- v4.2 — entorno HDRI equirect con NEE por importancia y MIS.
- v4.1 — texturas HDR en medio float.
- v4.0 — texturas como `VkImage` con mipmaps y LOD por diferenciales.

# Traza por camino para cerrar el MIS de emisivos

Estado: el MIS está implementado y apagado. Las tres piezas de la matemática
están verificadas y coinciden exactamente:

| pieza | medición | resultado |
|---|---|---|
| `p_sel` vivo vs `pdf_luz_bvh()` | 64.000 px, instrumento del buffer de posiciones | **1,000** (media y mediana) |
| `pdf_bsdf` en el impacto vs en la NEE | misma dirección (`dot > 0.999`) | **0,0742 = 0,0742** |
| `K` de la NEE | `min(reb == 0 ? k1 : k2, nluces)` en el código | **8 / 2**, confirmado |

Con los pesos activos la media sube **+25 %** (1,1437 → 1,4262 en backroom, 64
spp, 320×200). Descartados con número: el factor `K` en la pdf del impacto
(implementado completo), `k_ant` forzado a 8, la distancia reconstruida con
`t` en vez de `p_ant`, `abs(cos_l)`, el «misma luz / otra luz» (+68 %, peor) y
la doble suma en el parche (verificado reemplazo por reemplazo).

O sea: **no es la matemática, es la contabilidad.** Hay que ver, para un mismo
camino, cuántos eventos de emisión recibe, cuántas muestras de NEE hizo y con
qué peso cada uno.

## Por qué no sirve el instrumento actual

El buffer de posiciones guarda **un** `vec4` por píxel: se queda con el último
evento y pierde el resto. Para contar hace falta un registro por invocación.

## Diseño

### 1. Buffer de traza

Un SSBO nuevo con contador atómico y capacidad acotada. Ojo con el límite de
la iGPU: **11 storage buffers por stage**, y ya están los 14 bindings de
buffers ocupados en `trace.comp`, así que **no** se puede añadir uno suelto.

Salida barata: reutilizar un buffer que ya exista y sea grande, o limitar la
traza a las primeras N invocaciones escribiendo en el hueco libre de `extra`
(es 1 float por binding: no cabe).

Alternativa recomendada, la que menos toca el shader: **una variable de entorno
que limite la traza a un píxel concreto** (`BTR_TRAZA=x,y`). La invocación de
ese píxel escribe su traza en `posicion[]` reutilizando el buffer de
posiciones como ring: primero escribe `(n_bounces, n_eventos_emi, suma_pesos, 1)`
y después, en los rebotes 0..3, un `vec4` por rebote con
`(w_nee, w_bsdf, pdf_nee, pdf_del_hit)`. Con un solo píxel alcanza para ver si
los pesos suman 1 y cuántas emisiones se acumulan.

### 2. Qué registrar por rebote

- `w_nee` del muestreo que tocó ese rebote (0 si no hubo NEE)
- `w_bsdf` que se aplicó a la emisión de ese rebote (1 si no se aplicó)
- `pd` de la NEE y `pd` recalculada en el impacto (deben coincidir)
- si el impacto fue en la misma luz que muestreó la NEE

### 3. Criterio de aceptación

Un camino difuso que rebota 3 veces y golpea la luz una vez debe acumular
**exactamente un** peso total de 1 para esa luz. Si suma 1,25, ahí está el
bug y se ve en qué rebote se duplica.

### 4. Verificación posterior

Con el MIS corregido: backroom 64 spp debe dar **1,1437 ± 0,5 %** de media
(el valor de la regla vieja, que está validada contra Cycles) y el grano tiene
que bajar; si sube, no se acepta aunque la media cuadre.

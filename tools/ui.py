#!/usr/bin/env python3
"""Panel local para BlendTrace: elegir escena, ajustes y renderizar.

Uso:  python3 tools/ui.py [--puerto 8765] [--host 127.0.0.1]
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(BASE, "blendtrace_vk")
EXPORTADOR = os.path.join(BASE, "tools", "exportar_btr.py")
SALIDAS = os.path.expanduser("~/Imágenes/blendtrace")

ESTADO = {
    "fase": "idle", "escena": "", "log": "", "error": None,
    "paso": 0, "total": 0, "inicio": 0, "fin": 0, "png": None, "png_sin": None,
}
CANDADO = threading.Lock()
PROCESO = None


def blender():
    import glob
    cands = [os.environ.get("BLENDER"),
             os.path.expanduser("~/blender-5.3.0-linux-x64/blender"),
             os.path.expanduser("~/blender-5.2.1-linux-x64/blender")]
    cands += sorted(glob.glob(os.path.expanduser("~/Descargas/blender-*/blender")), reverse=True)
    cands.append("/usr/bin/blender")
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return "blender"


def buscar_escenas():
    vistos, salida = set(), []
    raices = [
        (os.path.join(BASE, "escenas"), 1),
        (os.path.expanduser("~/"), 2),
        (os.path.expanduser("~/Descargas"), 2),
        (os.path.expanduser("~/Documentos"), 2),
    ]
    for raiz, prof in raices:
        if not os.path.isdir(raiz):
            continue
        base_prof = raiz.rstrip("/").count("/")
        for dp, dns, fns in os.walk(raiz):
            if dp.count("/") - base_prof >= prof:
                dns[:] = []
            dns[:] = [d for d in dns if not d.startswith(".")]
            for f in fns:
                if f.lower().endswith(".blend"):
                    ruta = os.path.join(dp, f)
                    if ruta not in vistos:
                        vistos.add(ruta)
                        salida.append({"ruta": ruta, "nombre": f,
                                       "carpeta": os.path.basename(dp)})
    salida.sort(key=lambda x: (x["carpeta"] != "escenas", x["nombre"].lower()))
    return salida


def log(texto):
    with CANDADO:
        ESTADO["log"] = (ESTADO["log"] + texto)[-20000:]


def fijar(**kw):
    with CANDADO:
        ESTADO.update(kw)


def trabajar(escena, spp, w, h, con_exr, comparar=True):
    global PROCESO
    os.makedirs(SALIDAS, exist_ok=True)
    nombre = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(os.path.basename(escena))[0])
    btr = os.path.join("/tmp", "blendtrace_%s.btr" % nombre)
    marca = int(time.time())
    png = os.path.join(SALIDAS, "%s_%d.png" % (nombre, marca))
    png_sin = os.path.join(SALIDAS, "%s_%d_sin.png" % (nombre, marca)) if comparar else ""
    exr = os.path.join(SALIDAS, "%s_%d.exr" % (nombre, marca)) if con_exr else ""
    fijar(fase="exportando", escena=escena, log="", error=None, paso=0, total=0,
          inicio=time.time(), fin=0, png=None, png_sin=None, exr=None)
    try:
        exp = subprocess.run(
            [blender(), "-b", escena, "--python", EXPORTADOR, "--", btr],
            capture_output=True, text=True, timeout=1800)
        log(exp.stdout or "")
        log(exp.stderr or "")
        if not os.path.isfile(btr):
            raise RuntimeError("no se pudo exportar el .btr (revisa el log)")

        fijar(fase="renderizando")
        orden = [BIN, btr, png, str(spp), str(w), str(h)]
        if exr:
            orden.append(exr)
        # El "sin denoise" NO cuesta un segundo render: el binario conserva el
        # beauty crudo y con BTR_PNG_CRUDO escribe el segundo PNG en la misma
        # pasada, revelado con la misma exposicion.
        entorno = dict(os.environ)
        if png_sin:
            entorno["BTR_PNG_CRUDO"] = png_sin
        PROCESO = subprocess.Popen(
            orden, env=entorno,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        buf = b""
        while True:
            trozo = PROCESO.stdout.read(4096)
            if not trozo:
                break
            buf += trozo
            texto = buf.decode("utf-8", "replace")
            m = re.findall(r"pasada (\d+)\s*/\s*(\d+)", texto)
            if m:
                p, t = m[-1]
                fijar(paso=int(p), total=int(t))
            log(texto[-4000:])
        codigo = PROCESO.wait()
        PROCESO = None
        if codigo != 0:
            raise RuntimeError("el render terminó con código %d" % codigo)
        if not os.path.isfile(png):
            raise RuntimeError("no se generó el PNG")
        fijar(fase="listo", png=png,
              png_sin=(png_sin if png_sin and os.path.isfile(png_sin) else None),
              exr=(exr if exr and os.path.isfile(exr) else None),
              fin=time.time())
    except Exception as e:  # noqa: BLE001
        fijar(fase="error", error=str(e), fin=time.time())
        log("\nERROR: %s\n" % e)
        PROCESO = None


HTML = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BlendTrace</title>
<style>
:root{--bg:#14161a;--panel:#1c1f25;--borde:#2c313a;--texto:#e8eaed;--suave:#9aa3af;
--acento:#f3a712;--ok:#3ecf8e;--err:#ff6b6b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--texto);font:16px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
header{padding:20px 24px;border-bottom:1px solid var(--borde);display:flex;align-items:center;gap:12px}
h1{font-size:20px;margin:0;font-weight:600}
h1 span{color:var(--acento)}
.wrap{max-width:1100px;margin:0 auto;padding:24px;display:grid;grid-template-columns:340px 1fr;gap:24px}
@media(max-width:820px){.wrap{grid-template-columns:1fr}}
.tarjeta{background:var(--panel);border:1px solid var(--borde);border-radius:12px;padding:18px}
label{display:block;font-size:14px;color:var(--suave);margin:14px 0 6px}
label:first-child{margin-top:0}
select,input{width:100%;padding:12px;border-radius:8px;border:1px solid var(--borde);
background:#12141a;color:var(--texto);font-size:16px;min-height:44px}
.fila{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.fila3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px}
button{width:100%;margin-top:18px;padding:14px;border:0;border-radius:8px;background:var(--acento);
color:#20180a;font-size:16px;font-weight:700;cursor:pointer;min-height:48px}
button:disabled{opacity:.45;cursor:not-allowed}
.barra{height:10px;background:#12141a;border-radius:6px;overflow:hidden;margin-top:14px}
input[type=file]{padding:9px;font-size:14px}
input[type=file]::file-selector-button{background:#2c313a;color:var(--texto);border:0;
padding:9px 12px;border-radius:6px;margin-right:10px;cursor:pointer;font-size:14px}
.campo label{margin:0 0 5px;font-size:12.5px}
.barra i{display:block;height:100%;width:0;background:var(--acento);transition:width .25s}
.estado{font-size:14px;color:var(--suave);margin-top:10px;display:flex;justify-content:space-between}
.visor{min-height:320px;display:flex;align-items:center;justify-content:center;flex-direction:column;
gap:12px;overflow:auto;max-height:78vh;position:relative;width:100%}
.par{display:none;width:100%;gap:14px}
.par.on{display:grid;grid-template-columns:1fr 1fr;align-items:start}
.par figure{margin:0;min-width:0}
.par figcaption{font-size:13px;color:var(--suave);padding:2px 0 6px;display:flex;
justify-content:space-between;gap:8px}
.par figcaption b{color:var(--texto);font-weight:600}
.par img{display:block;width:100%;max-width:100%;border-radius:8px}
.visor.fit .par img{max-height:70vh;object-fit:contain;margin:0 auto}
.visor.real .par{grid-template-columns:none;grid-auto-flow:column;width:max-content;justify-content:start}
.visor.real .par img{width:auto;max-width:none;max-height:none;cursor:grab}
.zoom{display:none;align-items:center;gap:6px;flex-wrap:wrap;justify-content:center;
position:sticky;top:0;background:var(--panel);padding:6px 0;z-index:2;border-bottom:1px solid var(--borde);width:100%}
.zoom button{margin:0;width:auto;padding:8px 12px;min-height:38px;font-size:14px;
background:#2c313a;color:var(--texto);font-weight:600}
.zoom button.on{background:var(--acento);color:#20180a}
.zoom span{font-size:13px;color:var(--suave);min-width:52px;text-align:center}
.res{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin-top:10px}
.res button{margin:0;background:#2c313a;color:var(--texto);font-weight:600;padding:10px;min-height:42px;font-size:14px}
.res button:hover{background:#3a404b}
.res button.on{background:var(--acento);color:#20180a}
.visor .pista{color:var(--suave);text-align:center;padding:40px 20px}
pre{margin:14px 0 0;max-height:190px;overflow:auto;background:#0e1014;border:1px solid var(--borde);
border-radius:8px;padding:12px;font-size:12.5px;color:#b9c0cb;white-space:pre-wrap}
details{margin-top:12px}summary{cursor:pointer;color:var(--suave);font-size:14px}
.ok{color:var(--ok)}.err{color:var(--err)}
</style></head><body>
<header><h1>Blend<span>Trace</span></h1>
<span style="color:var(--suave);font-size:14px">motor de render Vulkan</span></header>
<div class="wrap">
  <div class="tarjeta">
    <label for="escena">Escena .blend</label>
    <select id="escena"></select>
    <label for="archivo">…o subir una</label>
    <input type="file" id="archivo" accept=".blend">
    <div class="fila3" style="margin-top:16px">
      <div class="campo"><label>Muestras</label>
        <input type="number" id="spp" value="128" min="1" max="8192"></div>
      <div class="campo"><label>Ancho</label>
        <input type="number" id="ancho" value="1280" min="64" max="7680"></div>
      <div class="campo"><label>Alto</label>
        <input type="number" id="alto" value="720" min="64" max="4320"></div>
    </div>
    <div class="res">
      <button data-res="720">720p</button>
      <button data-res="1080">1080p</button>
      <button data-res="2160">4K</button>
    </div>
    <label style="display:flex;align-items:center;gap:10px;margin-top:16px;color:var(--texto);font-size:15px">
      <input type="checkbox" id="exr" style="width:20px;height:20px;min-height:0">
      Guardar EXR con pases
    </label>
    <label style="display:flex;align-items:center;gap:10px;margin-top:10px;color:var(--texto);font-size:15px">
      <input type="checkbox" id="comparar" checked style="width:20px;height:20px;min-height:0">
      Mostrar sin / con denoise
    </label>
    <button id="render">Renderizar</button>
    <div class="barra"><i id="prog"></i></div>
    <div class="estado"><span id="fase">Listo para renderizar</span><span id="tiempo"></span></div>
  </div>
  <div class="tarjeta">
    <div class="zoom" id="zoom">
      <button data-z="fit">Ajustar</button>
      <button data-z="1">1:1</button>
      <button data-z="menos">−</button>
      <button data-z="mas">+</button>
      <span id="zinfo">—</span>
    </div>
    <div class="visor fit" id="visor">
      <div class="pista" id="pista">Elige una escena y pulsa Renderizar.<br>El resultado aparecerá aquí.</div>
      <div class="par" id="par">
        <figure><figcaption><b>Sin denoise</b><span>crudo, sin bloom</span></figcaption>
          <img id="imgsin" alt="render sin denoise"></figure>
        <figure><figcaption><b>Con denoise</b><span>PNG final</span></figcaption>
          <img id="img" alt="render"></figure>
      </div>
    </div>
    <a id="lnkexr" href="#" style="display:none;margin-top:12px;color:var(--acento);font-size:14px">
      Descargar EXR con pases</a>
    <details><summary>Log</summary><pre id="log"></pre></details>
  </div>
</div>
<script>
const $ = id => document.getElementById(id);
let ocupado = false, t0 = 0, eligio = false;

function pintarEscenas(lista){
  const sel = $('escena');
  sel.innerHTML = '';
  if (!lista.length){ sel.innerHTML = '<option value="">(sin escenas .blend)</option>'; return; }
  for (const e of lista){
    const o = document.createElement('option');
    o.value = e.ruta; o.textContent = e.carpeta + ' / ' + e.nombre;
    sel.appendChild(o);
  }
}
async function cargarEscenas(){
  const r = await fetch('/api/escenas'); pintarEscenas(await r.json());
}
$('escena').addEventListener('change', () => { eligio = true; });
$('archivo').addEventListener('change', async ev => {
  const f = ev.target.files[0]; if (!f) return;
  const r = await fetch('/api/subir?nombre=' + encodeURIComponent(f.name), {method:'POST', body: f});
  const j = await r.json();
  if (j.ruta){ await cargarEscenas(); $('escena').value = j.ruta; }
});
function marcarRes(){
  const h = parseInt($('alto').value) || 0;
  document.querySelectorAll('[data-res]').forEach(b => b.classList.toggle('on', +b.dataset.res === h));
}
$('alto').addEventListener('input', marcarRes);
marcarRes();
document.querySelectorAll('[data-res]').forEach(b => b.addEventListener('click', () => {
  $('alto').value = +b.dataset.res;
  $('ancho').value = Math.round(+b.dataset.res * 16 / 9);
  document.querySelectorAll('[data-res]').forEach(o => o.classList.remove('on'));
  b.classList.add('on');
}));
$('render').addEventListener('click', async () => {
  if (ocupado) return;
  const escena = $('escena').value;
  if (!escena){ alert('Elige una escena .blend'); return; }
  ocupado = true; t0 = Date.now(); eligio = false;
  $('render').disabled = true;
  $('par').classList.remove('on');
  $('pista').style.display = 'block'; $('pista').textContent = 'Preparando…';
  $('log').textContent = '';
  await fetch('/api/render', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({escena, spp:+$('spp').value, ancho:+$('ancho').value,
                          alto:+$('alto').value, exr:$('exr').checked,
                          comparar:$('comparar').checked})});
});
async function refrescar(){
  try{
    const e = await (await fetch('/api/estado')).json();
    $('log').textContent = e.log || '';
    if (!eligio && e.escena && $('escena').value !== e.escena &&
        [...$('escena').options].some(o => o.value === e.escena)) {
      $('escena').value = e.escena;
    }
    $('prog').style.width = e.total ? (100 * e.paso / e.total) + '%' : (e.fase === 'exportando' ? '4%' : '0%');
    if (e.fase === 'renderizando') $('fase').textContent = 'Renderizando ' + e.paso + '/' + e.total;
    else if (e.fase === 'exportando') $('fase').textContent = 'Exportando escena…';
    else if (e.fase === 'listo') { $('fase').textContent = 'Listo'; $('fase').className = 'ok'; }
    else if (e.fase === 'error') { $('fase').textContent = 'Error'; $('fase').className = 'err'; }
    else $('fase').textContent = 'Listo para renderizar';
    if (e.fase === 'exportando' || e.fase === 'renderizando') $('tiempo').textContent = ((Date.now()-t0)/1000).toFixed(0) + ' s';
    if (e.fase === 'listo' && e.png){
      const con = $('img'), sin = $('imgsin');
      const url = ruta => '/api/imagen?ruta=' + encodeURIComponent(ruta) + '&t=' + Date.now();
      if (!con.dataset.ruta || con.dataset.ruta !== e.png){
        con.dataset.ruta = e.png; con.src = url(e.png);
      }
      // Sin denoise: si el binario no lo generó, se oculta el panel izquierdo
      // en vez de dejar un hueco con la imagen rota.
      const figSin = sin.parentElement;
      if (e.png_sin){
        if (sin.dataset.ruta !== e.png_sin){ sin.dataset.ruta = e.png_sin; sin.src = url(e.png_sin); }
        figSin.style.display = '';
      } else { figSin.style.display = 'none'; }
      $('par').classList.add('on');
      barra.style.display = 'flex';
      $('pista').style.display = 'none';
      $('tiempo').textContent = (e.fin - e.inicio).toFixed(1) + ' s';
      const lnk = document.getElementById('lnkexr');
      if (e.exr){ lnk.href = '/api/exr?ruta=' + encodeURIComponent(e.exr);
                  lnk.textContent = 'Descargar EXR con pases'; lnk.style.display = 'inline-block'; }
      else if (lnk) lnk.style.display = 'none';
      if (ocupado){ ocupado = false; eligio = false; $('render').disabled = false; }
    }
    if (e.fase === 'error' && ocupado){ ocupado = false; $('render').disabled = false;
      $('pista').style.display = 'block'; $('pista').textContent = e.error || 'Error'; }
  }catch(_){}
}
// ---- zoom de la imagen ----
let zoom = 'fit';
const visor = $('visor'), img = $('img'), imgsin = $('imgsin'), barra = $('zoom');
const PASOS = [0.25, 0.5, 0.75, 1, 1.5, 2, 3, 4];

function aplicarZoom(){
  const pares = [img, imgsin];
  if (zoom === 'fit'){
    visor.classList.add('fit'); visor.classList.remove('real');
    pares.forEach(i => { i.style.width = ''; i.style.maxWidth = ''; i.style.maxHeight = ''; });
    $('zinfo').textContent = 'ajustar';
  } else {
    visor.classList.remove('fit'); visor.classList.add('real');
    pares.forEach(i => {
      i.style.maxWidth = 'none'; i.style.maxHeight = 'none';
      i.style.width = Math.round((i.naturalWidth || 0) * zoom) + 'px';
    });
    $('zinfo').textContent = Math.round(zoom * 100) + '%';
  }
  document.querySelectorAll('[data-z]').forEach(b => b.classList.remove('on'));
  const activo = document.querySelector('[data-z="' + (zoom === 'fit' ? 'fit' : '1') + '"]');
  if (activo && (zoom === 'fit' || zoom === 1)) activo.classList.add('on');
}
document.querySelectorAll('[data-z]').forEach(b => b.addEventListener('click', () => {
  const v = b.dataset.z;
  if (v === 'fit') zoom = 'fit';
  else if (v === '1') zoom = 1;
  else if (v === 'mas') {
    zoom = PASOS.find(p => p > (zoom === 'fit' ? 1 : zoom)) || PASOS[PASOS.length - 1];
  } else if (v === 'menos') {
    const act = zoom === 'fit' ? 1 : zoom;
    zoom = [...PASOS].reverse().find(p => p < act) || PASOS[0];
  }
  aplicarZoom();
}));

// arrastrar para moverse cuando está ampliada
let pan = false, px = 0, py = 0, sl = 0, st = 0, movido = 0;
visor.addEventListener('mousedown', e => {
  if (zoom === 'fit') return;
  pan = true; movido = 0; px = e.clientX; py = e.clientY;
  sl = visor.scrollLeft; st = visor.scrollTop;
  e.preventDefault();
});
window.addEventListener('mousemove', e => {
  if (!pan) return;
  movido += Math.abs(e.clientX - px) + Math.abs(e.clientY - py);
  visor.scrollLeft = sl - (e.clientX - px);
  visor.scrollTop = st - (e.clientY - py);
});
window.addEventListener('mouseup', () => { pan = false; });
img.addEventListener('click', () => {
  if (movido > 6) { movido = 0; return; }
  zoom = (zoom === 'fit') ? 1 : 'fit';
  aplicarZoom();
});
imgsin.addEventListener('click', () => {
  if (movido > 6) { movido = 0; return; }
  zoom = (zoom === 'fit') ? 1 : 'fit';
  aplicarZoom();
});

cargarEscenas(); setInterval(refrescar, 700);
</script></body></html>
"""


class Manejador(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, codigo=200):
        datos = json.dumps(obj).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(datos)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            datos = HTML.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(datos)
        elif u.path == "/api/escenas":
            self._json(buscar_escenas())
        elif u.path == "/api/estado":
            with CANDADO:
                e = dict(ESTADO)
            e["log"] = e["log"][-8000:]
            self._json(e)
        elif u.path == "/api/exr":
            q = urllib.parse.parse_qs(u.query)
            ruta = os.path.abspath(q.get("ruta", [""])[0])
            if not ruta.startswith(SALIDAS) or not os.path.isfile(ruta):
                self._json({"error": "no encontrada"}, 404)
                return
            with open(ruta, "rb") as f:
                datos = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % os.path.basename(ruta))
            self.end_headers()
            self.wfile.write(datos)
        elif u.path == "/api/imagen":
            q = urllib.parse.parse_qs(u.query)
            ruta = os.path.abspath(q.get("ruta", [""])[0])
            if not ruta.startswith(SALIDAS) or not os.path.isfile(ruta):
                self._json({"error": "no encontrada"}, 404)
                return
            with open(ruta, "rb") as f:
                datos = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(datos)
        else:
            self._json({"error": "no existe"}, 404)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        largo = int(self.headers.get("Content-Length") or 0)
        if u.path == "/api/render":
            if ESTADO["fase"] in ("exportando", "renderizando"):
                self._json({"error": "ya hay un render en curso"}, 409)
                return
            cuerpo = json.loads(self.rfile.read(largo) or b"{}")
            escena = cuerpo.get("escena", "")
            if not os.path.isfile(escena):
                self._json({"error": "escena no encontrada"}, 400)
                return
            hilo = threading.Thread(target=trabajar, args=(
                escena, int(cuerpo.get("spp", 128)),
                int(cuerpo.get("ancho", 1280)), int(cuerpo.get("alto", 720)),
                bool(cuerpo.get("exr", False)),
                bool(cuerpo.get("comparar", True))), daemon=True)
            hilo.start()
            self._json({"ok": True})
        elif u.path == "/api/subir":
            q = urllib.parse.parse_qs(u.query)
            nombre = os.path.basename(q.get("nombre", ["escena.blend"])[0])
            if not nombre.lower().endswith(".blend"):
                self._json({"error": "debe ser .blend"}, 400)
                return
            destino_dir = os.path.join(BASE, "escenas", "subidas")
            os.makedirs(destino_dir, exist_ok=True)
            destino = os.path.join(destino_dir, nombre)
            with open(destino, "wb") as f:
                f.write(self.rfile.read(largo))
            self._json({"ruta": destino})
        else:
            self._json({"error": "no existe"}, 404)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--puerto", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    if not os.path.isfile(BIN):
        print("falta el binario:", BIN, file=sys.stderr)
        sys.exit(1)
    srv = ThreadingHTTPServer((a.host, a.puerto), Manejador)
    print("BlendTrace UI en http://%s:%d" % (a.host, a.puerto), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()

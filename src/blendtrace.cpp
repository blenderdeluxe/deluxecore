// BlendTrace - motor de render propio para escenas exportadas de Blender (.btr)
// Path tracing con BVH, muestreo de luces (NEE), multihilo y salida PNG sin dependencias.
//
// Uso:
//   blendtrace escena.btr salida.png [muestras] [ancho] [alto]
//   blendtrace escena.blend salida.png [muestras] [ancho] [alto]   (exporta con Blender)

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cctype>
#include <cstring>
#include <filesystem>
#include <string>
#include <thread>
#include <vector>

// ---------------------------------------------------------------- vectores
namespace fs = std::filesystem;

// Busca Blender en las rutas tipicas (Windows) o en el PATH.
static std::string buscar_blender() {
  const char *env = std::getenv("BLENDER_EXE");
  if (env && *env) return env;
  std::vector<std::string> cands;
  std::error_code ec;
#ifdef _WIN32
  const char *pf = std::getenv("ProgramFiles");
  fs::path base = pf ? pf : "C:/Program Files";
  base /= "Blender Foundation";
  if (fs::is_directory(base, ec))
    for (auto &e : fs::directory_iterator(base, ec)) {
      fs::path exe = e.path() / "blender.exe";
      if (fs::exists(exe)) cands.push_back(exe.string());
    }
#else
  for (const char *c : {"/usr/bin/blender", "/usr/local/bin/blender", "/snap/bin/blender"})
    cands.push_back(c);
  const char *home = std::getenv("HOME");
  if (home) {
    fs::path descargas = fs::path(home) / "Descargas";
    if (fs::is_directory(descargas, ec))
      for (auto &e : fs::directory_iterator(descargas, ec)) {
        fs::path exe = e.path() / "blender";
        if (fs::exists(exe)) cands.push_back(exe.string());
      }
  }
#endif
  std::sort(cands.begin(), cands.end());
  for (auto it = cands.rbegin(); it != cands.rend(); ++it)
    if (fs::exists(*it)) return *it;
  return "blender";
}

struct Vec3 {
  float x = 0, y = 0, z = 0;
  Vec3() {}
  Vec3(float a, float b, float c) : x(a), y(b), z(c) {}
  Vec3 operator+(const Vec3 &o) const { return Vec3(x + o.x, y + o.y, z + o.z); }
  Vec3 operator-(const Vec3 &o) const { return Vec3(x - o.x, y - o.y, z - o.z); }
  Vec3 operator*(float s) const { return Vec3(x * s, y * s, z * s); }
  Vec3 operator*(const Vec3 &o) const { return Vec3(x * o.x, y * o.y, z * o.z); }
  Vec3 &operator+=(const Vec3 &o) { x += o.x; y += o.y; z += o.z; return *this; }
  float dot(const Vec3 &o) const { return x * o.x + y * o.y + z * o.z; }
  Vec3 cross(const Vec3 &o) const {
    return Vec3(y * o.z - z * o.y, z * o.x - x * o.z, x * o.y - y * o.x);
  }
  float len() const { return std::sqrt(x * x + y * y + z * z); }
  Vec3 norm() const { float l = len(); return l > 1e-20f ? Vec3(x / l, y / l, z / l) : Vec3(0, 0, 1); }
};

// ---------------------------------------------------------------- azar
static inline uint32_t hash32(uint32_t x) {
  x ^= x >> 16; x *= 0x7feb352dU; x ^= x >> 15; x *= 0x846ca68bU; x ^= x >> 16;
  return x;
}

struct Rng {
  uint32_t s;
  explicit Rng(uint32_t seed) : s(hash32(seed | 1)) {}
  uint32_t next() { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return s; }
  float f() { return (next() >> 8) * (1.0f / 16777216.0f); }
  Vec3 esfera() {
    float z = 1.0f - 2.0f * f();
    float r = std::sqrt(std::max(0.0f, 1.0f - z * z));
    float a = 6.2831853f * f();
    return Vec3(r * std::cos(a), r * std::sin(a), z);
  }
};

// ---------------------------------------------------------------- escena
struct Material {
  Vec3 base{0.8f, 0.8f, 0.8f};
  float metallic = 0.0f;
  float rough = 0.5f;
  Vec3 emi{0, 0, 0};
  float emi_pow = 0.0f;
};

struct Tri {
  Vec3 a, b, c;
  Vec3 na, nb, nc;
  int mat = 0;
};

struct Light {
  int tipo = 1;  // 0 area, 1 punto, 2 sol
  Vec3 pos, dir{0, 0, -1}, color{1, 1, 1};
  float power = 100.0f, size = 1.0f, angle = 0.1f;
};

struct Camera {
  Vec3 pos{0, -5, 1}, target{0, 0, 0}, up{0, 0, 1};
  float fov = 0.7f;
};

struct Scene {
  int w = 800, h = 600, spp = 64, bounces = 8;
  Camera cam;
  Vec3 world{0.05f, 0.05f, 0.06f};
  float world_pow = 1.0f;
  std::vector<Material> mats;
  std::vector<Tri> tris;
  std::vector<Light> lights;
};

static bool leer_btr(const char *ruta, Scene &s, std::string &error) {
  FILE *f = std::fopen(ruta, "rb");
  if (!f) { error = "no se puede abrir"; return false; }
  char magic[4];
  if (std::fread(magic, 1, 4, f) != 4 || std::memcmp(magic, "BTR1", 4) != 0) {
    std::fclose(f); error = "no es un archivo BTR (exportalo con exportar_btr.py)"; return false;
  }
  uint32_t cab[4];
  std::fread(cab, 4, 4, f);
  s.w = (int)cab[0]; s.h = (int)cab[1]; s.spp = (int)cab[2]; s.bounces = (int)cab[3];
  float cam[10];
  std::fread(cam, 4, 10, f);
  s.cam.pos = Vec3(cam[0], cam[1], cam[2]);
  s.cam.target = Vec3(cam[3], cam[4], cam[5]);
  s.cam.up = Vec3(cam[6], cam[7], cam[8]);
  s.cam.fov = cam[9];
  float mundo[4];
  std::fread(mundo, 4, 4, f);
  s.world = Vec3(mundo[0], mundo[1], mundo[2]);
  s.world_pow = mundo[3];

  uint32_t nm = 0;
  std::fread(&nm, 4, 1, f);
  s.mats.resize(nm);
  for (uint32_t i = 0; i < nm; i++) {
    float v[9];
    std::fread(v, 4, 9, f);
    s.mats[i].base = Vec3(v[0], v[1], v[2]);
    s.mats[i].metallic = v[3];
    s.mats[i].rough = v[4];
    s.mats[i].emi = Vec3(v[5], v[6], v[7]);
    s.mats[i].emi_pow = v[8];
  }

  uint32_t nmallas = 0;
  std::fread(&nmallas, 4, 1, f);
  for (uint32_t m = 0; m < nmallas; m++) {
    uint32_t nv = 0;
    std::fread(&nv, 4, 1, f);
    std::vector<Vec3> p(nv), n(nv);
    for (uint32_t i = 0; i < nv; i++) {
      float v[6];
      std::fread(v, 4, 6, f);
      p[i] = Vec3(v[0], v[1], v[2]);
      n[i] = Vec3(v[3], v[4], v[5]);
    }
    uint32_t nt = 0;
    std::fread(&nt, 4, 1, f);
    for (uint32_t i = 0; i < nt; i++) {
      uint32_t t[4];
      std::fread(t, 4, 4, f);
      if (t[0] >= nv || t[1] >= nv || t[2] >= nv) continue;
      Tri tri;
      tri.a = p[t[0]]; tri.b = p[t[1]]; tri.c = p[t[2]];
      tri.na = n[t[0]]; tri.nb = n[t[1]]; tri.nc = n[t[2]];
      tri.mat = (int)t[3];
      s.tris.push_back(tri);
    }
  }

  uint32_t nl = 0;
  std::fread(&nl, 4, 1, f);
  s.lights.resize(nl);
  for (uint32_t i = 0; i < nl; i++) {
    uint32_t tipo = 0;
    float v[12];
    std::fread(&tipo, 4, 1, f);
    std::fread(v, 4, 12, f);
    s.lights[i].tipo = (int)tipo;
    s.lights[i].pos = Vec3(v[0], v[1], v[2]);
    s.lights[i].dir = Vec3(v[3], v[4], v[5]);
    s.lights[i].color = Vec3(v[6], v[7], v[8]);
    s.lights[i].power = v[9];
    s.lights[i].size = v[10];
    s.lights[i].angle = v[11];
  }
  std::fclose(f);
  if (s.mats.empty()) s.mats.push_back(Material());
  return true;
}

// ---------------------------------------------------------------- BVH
struct BVHNode {
  Vec3 bmin, bmax;
  int start = 0, count = 0, left = -1, right = -1;
};

struct BVH {
  std::vector<BVHNode> nodes;
  std::vector<int> idx;

  static void caja(const Tri &t, Vec3 &mn, Vec3 &mx) {
    mn = Vec3(std::min(t.a.x, std::min(t.b.x, t.c.x)), std::min(t.a.y, std::min(t.b.y, t.c.y)),
              std::min(t.a.z, std::min(t.b.z, t.c.z)));
    mx = Vec3(std::max(t.a.x, std::max(t.b.x, t.c.x)), std::max(t.a.y, std::max(t.b.y, t.c.y)),
              std::max(t.a.z, std::max(t.b.z, t.c.z)));
  }

  int construir(std::vector<Tri> &tris, int inicio, int fin) {
    int nodo = (int)nodes.size();
    nodes.push_back(BVHNode());
    Vec3 mn(1e30f, 1e30f, 1e30f), mx(-1e30f, -1e30f, -1e30f);
    for (int i = inicio; i < fin; i++) {
      Vec3 a, b;
      caja(tris[idx[i]], a, b);
      mn = Vec3(std::min(mn.x, a.x), std::min(mn.y, a.y), std::min(mn.z, a.z));
      mx = Vec3(std::max(mx.x, b.x), std::max(mx.y, b.y), std::max(mx.z, b.z));
    }
    nodes[nodo].bmin = mn;
    nodes[nodo].bmax = mx;
    nodes[nodo].start = inicio;
    nodes[nodo].count = fin - inicio;

    if (fin - inicio <= 4) return nodo;

    Vec3 ext = mx - mn;
    int eje = 0;
    if (ext.y > ext.x && ext.y >= ext.z) eje = 1;
    else if (ext.z > ext.x && ext.z > ext.y) eje = 2;

    int medio = (inicio + fin) / 2;
    std::nth_element(idx.begin() + inicio, idx.begin() + medio, idx.begin() + fin,
                     [&](int a, int b) {
                       const Tri &ta = tris[a], &tb = tris[b];
                       float ca = (eje == 0 ? ta.a.x : eje == 1 ? ta.a.y : ta.a.z);
                       float cb = (eje == 0 ? tb.a.x : eje == 1 ? tb.a.y : tb.a.z);
                       return ca < cb;
                     });
    nodes[nodo].count = 0;
    int izq = construir(tris, inicio, medio);
    int der = construir(tris, medio, fin);
    nodes[nodo].left = izq;
    nodes[nodo].right = der;
    return nodo;
  }

  void armar(std::vector<Tri> &tris) {
    idx.resize(tris.size());
    for (size_t i = 0; i < tris.size(); i++) idx[i] = (int)i;
    if (!tris.empty()) construir(tris, 0, (int)tris.size());
  }

  static bool rayo_caja(const Vec3 &o, const Vec3 &inv, const Vec3 &mn, const Vec3 &mx, float tmax) {
    float t0 = 0.0f, t1 = tmax;
    float a[3] = {o.x, o.y, o.z}, d[3] = {inv.x, inv.y, inv.z};
    float b0[3] = {mn.x, mn.y, mn.z}, b1[3] = {mx.x, mx.y, mx.z};
    for (int i = 0; i < 3; i++) {
      float ta = (b0[i] - a[i]) * d[i];
      float tb = (b1[i] - a[i]) * d[i];
      if (ta > tb) std::swap(ta, tb);
      t0 = std::max(t0, ta);
      t1 = std::min(t1, tb);
      if (t0 > t1) return false;
    }
    return true;
  }

  // devuelve true y llena t, u, v, indice
  bool intersecar(const std::vector<Tri> &tris, const Vec3 &o, const Vec3 &d, float tmax,
                  float &t_sal, int &tri_sal, float &u_sal, float &v_sal) const {
    if (nodes.empty()) return false;
    Vec3 inv(1.0f / (d.x != 0 ? d.x : 1e-20f), 1.0f / (d.y != 0 ? d.y : 1e-20f),
             1.0f / (d.z != 0 ? d.z : 1e-20f));
    int pila[64];
    int sp = 0;
    pila[sp++] = 0;
    float mejor = tmax;
    bool hay = false;
    while (sp > 0) {
      const BVHNode &n = nodes[pila[--sp]];
      if (!rayo_caja(o, inv, n.bmin, n.bmax, mejor)) continue;
      if (n.count > 0) {
        for (int i = n.start; i < n.start + n.count; i++) {
          const Tri &tr = tris[idx[i]];
          Vec3 e1 = tr.b - tr.a, e2 = tr.c - tr.a;
          Vec3 p = d.cross(e2);
          float det = e1.dot(p);
          if (std::fabs(det) < 1e-12f) continue;
          float inv_det = 1.0f / det;
          Vec3 tv = o - tr.a;
          float u = tv.dot(p) * inv_det;
          if (u < 0.0f || u > 1.0f) continue;
          Vec3 q = tv.cross(e1);
          float v = d.dot(q) * inv_det;
          if (v < 0.0f || u + v > 1.0f) continue;
          float t = e2.dot(q) * inv_det;
          if (t > 1e-4f && t < mejor) {
            mejor = t; tri_sal = idx[i]; u_sal = u; v_sal = v; hay = true;
          }
        }
      } else {
        if (sp + 2 <= 64) {
          pila[sp++] = n.left;
          pila[sp++] = n.right;
        }
      }
    }
    if (hay) t_sal = mejor;
    return hay;
  }

  bool ocluido(const std::vector<Tri> &tris, const Vec3 &o, const Vec3 &d, float dist) const {
    float t; int ti; float u, v;
    return intersecar(tris, o, d, dist * 0.999f, t, ti, u, v);
  }
};

// ---------------------------------------------------------------- utilidades
static inline Vec3 normal_tri(const Tri &t, float u, float v) {
  float w = 1.0f - u - v;
  return (t.na * w + t.nb * u + t.nc * v).norm();
}

static Vec3 hemisferio(const Vec3 &n, Rng &rng) {
  // muestreo por coseno: menos ruido que el uniforme
  float r1 = rng.f(), r2 = rng.f();
  float r = std::sqrt(r1);
  float phi = 6.2831853f * r2;
  float x = r * std::cos(phi), y = r * std::sin(phi), z = std::sqrt(std::max(0.0f, 1.0f - r1));
  Vec3 t = std::fabs(n.z) < 0.9f ? n.cross(Vec3(0, 0, 1)).norm() : n.cross(Vec3(1, 0, 0)).norm();
  Vec3 b = n.cross(t).norm();
  return (t * x + b * y + n * z).norm();
}

static Vec3 reflejar(const Vec3 &d, const Vec3 &n) { return d - n * (2.0f * d.dot(n)); }

// ---------------------------------------------------------------- trazado
struct Motor {
  const Scene &s;
  const BVH &bvh;

  Motor(const Scene &esc, const BVH &b) : s(esc), bvh(b) {}

  Vec3 emitancia(const Tri &t) const {
    const Material &m = s.mats[std::min((size_t)t.mat, s.mats.size() - 1)];
    return m.emi * m.emi_pow;
  }

  // aporte directo de una luz muestreada
  Vec3 luz_directa(const Vec3 &p, const Vec3 &n, const Vec3 &vista, const Material &mat, Rng &rng) const {
    Vec3 acum(0, 0, 0);
    for (const Light &L : s.lights) {
      Vec3 dir;
      float dist = 0.0f;
      Vec3 le;
      float pdf_solido = 1.0f;

      if (L.tipo == 2) {  // sol
        dir = (L.dir * -1.0f).norm();
        le = L.color * L.power;
        pdf_solido = 1.0f;
      } else if (L.tipo == 1) {  // punto
        Vec3 d = L.pos - p;
        dist = d.len();
        if (dist < 1e-6f) continue;
        dir = d * (1.0f / dist);
        le = L.color * (L.power / (4.0f * 3.14159265f * dist * dist));
        pdf_solido = 1.0f;
      } else {  // area: disco orientado segun la normal de emision
        float radio = std::max(0.001f, L.size * 0.5f);
        Vec3 nL = L.dir.norm();
        if (nL.len() < 0.5f) nL = Vec3(0, 0, -1);
        Vec3 t1 = std::fabs(nL.z) < 0.9f ? nL.cross(Vec3(0, 0, 1)).norm() : nL.cross(Vec3(1, 0, 0)).norm();
        Vec3 t2 = nL.cross(t1).norm();
        float r = radio * std::sqrt(rng.f());
        float a = 6.2831853f * rng.f();
        Vec3 q = L.pos + t1 * (r * std::cos(a)) + t2 * (r * std::sin(a));
        Vec3 dq = q - p;
        dist = dq.len();
        if (dist < 1e-6f) continue;
        dir = dq * (1.0f / dist);
        float cos_l = nL.dot(dir * -1.0f);
        if (cos_l <= 0.0f) continue;
        float area = 3.14159265f * radio * radio;
        // radiancia emitida (lambertiano) * area * cos_l / d^2
        le = L.color * (L.power / (area * 3.14159265f)) * (area * cos_l / (dist * dist));
      }

      (void)pdf_solido;
      float cos_s = n.dot(dir);
      if (cos_s <= 0.0f) continue;
      if (bvh.ocluido(s.tris, p + n * 1e-3f, dir, dist)) continue;

      // BRDF difusa: f = albedo/pi
      Vec3 f = mat.base * (1.0f / 3.14159265f);
      acum += le * f * cos_s;
    }
    return acum;
  }

  Vec3 traza(Vec3 o, Vec3 d, Rng &rng) const {
    Vec3 aporte(0, 0, 0), peso(1, 1, 1);
    for (int reb = 0; reb < s.bounces; reb++) {
      float t; int ti; float u, v;
      if (!bvh.intersecar(s.tris, o, d, 1e30f, t, ti, u, v)) {
        aporte += peso * (s.world * s.world_pow);
        break;
      }
      const Tri &tr = s.tris[ti];
      Vec3 p = o + d * t;
      Vec3 n = normal_tri(tr, u, v);
      if (n.dot(d) > 0) n = n * -1.0f;

      Vec3 emi = emitancia(tr);
      if (emi.x > 0 || emi.y > 0 || emi.z > 0) aporte += peso * emi;

      const Material &mat = s.mats[std::min((size_t)tr.mat, s.mats.size() - 1)];

      // luz directa (solo superficies no metalicas ni emisivas fuertes)
      if (mat.emi_pow < 1.0f && mat.metallic < 0.9f)
        aporte += peso * luz_directa(p, n, d, mat, rng);

      // rebote
      if (mat.metallic > 0.5f) {
        Vec3 r = reflejar(d, n);
        // rugosidad: perturba el reflejo
        Vec3 rr = (r + rng.esfera() * (mat.rough * mat.rough)).norm();
        if (rr.dot(n) < 0) rr = reflejar(rr, n);
        d = rr;
        peso = peso * mat.base;
      } else {
        d = hemisferio(n, rng);
        peso = peso * mat.base;  // Lambert ya lleva el coseno en el muestreo
      }

      o = p + n * 1e-3f;

      // ruleta rusa
      float pv = std::max(peso.x, std::max(peso.y, peso.z));
      if (reb > 2) {
        if (rng.f() > pv) break;
        peso = peso * (1.0f / std::max(1e-3f, pv));
      }
      if (pv < 1e-4f) break;
    }
    return aporte;
  }
};

// ---------------------------------------------------------------- PNG
static uint32_t crc32_tab[256];
static void crc32_init() {
  for (uint32_t i = 0; i < 256; i++) {
    uint32_t c = i;
    for (int k = 0; k < 8; k++) c = (c & 1) ? 0xEDB88320U ^ (c >> 1) : c >> 1;
    crc32_tab[i] = c;
  }
}

static uint32_t crc32_buf(const uint8_t *p, size_t n, uint32_t c = 0xFFFFFFFFU) {
  for (size_t i = 0; i < n; i++) c = crc32_tab[(c ^ p[i]) & 0xFF] ^ (c >> 8);
  return c;
}

static void escribir_chunk(FILE *f, const char *tipo, const std::vector<uint8_t> &datos) {
  uint32_t n = (uint32_t)datos.size();
  uint8_t buf[4];
  buf[0] = n >> 24; buf[1] = n >> 16; buf[2] = n >> 8; buf[3] = n;
  std::fwrite(buf, 1, 4, f);
  std::fwrite(tipo, 1, 4, f);
  if (n) std::fwrite(datos.data(), 1, n, f);
  uint32_t c = crc32_buf((const uint8_t *)tipo, 4);
  c = crc32_buf(datos.empty() ? (const uint8_t *)"" : datos.data(), n, c);
  c ^= 0xFFFFFFFFU;
  buf[0] = c >> 24; buf[1] = c >> 16; buf[2] = c >> 8; buf[3] = c;
  std::fwrite(buf, 1, 4, f);
}

static bool escribir_png(const char *ruta, int w, int h, const std::vector<uint8_t> &rgb) {
  FILE *f = std::fopen(ruta, "wb");
  if (!f) return false;
  static const uint8_t firma[8] = {137, 80, 78, 71, 13, 10, 26, 10};
  std::fwrite(firma, 1, 8, f);

  std::vector<uint8_t> ihdr(13);
  ihdr[0] = w >> 24; ihdr[1] = w >> 16; ihdr[2] = w >> 8; ihdr[3] = w;
  ihdr[4] = h >> 24; ihdr[5] = h >> 16; ihdr[6] = h >> 8; ihdr[7] = h;
  ihdr[8] = 8; ihdr[9] = 2; ihdr[10] = 0; ihdr[11] = 0; ihdr[12] = 0;
  escribir_chunk(f, "IHDR", ihdr);

  // filas con filtro 0
  std::vector<uint8_t> crudo;
  crudo.reserve((size_t)h * (1 + (size_t)w * 3));
  for (int y = 0; y < h; y++) {
    crudo.push_back(0);
    crudo.insert(crudo.end(), rgb.begin() + (size_t)y * w * 3, rgb.begin() + (size_t)(y + 1) * w * 3);
  }

  // zlib con bloques sin comprimir
  std::vector<uint8_t> z;
  z.push_back(0x78); z.push_back(0x01);
  size_t pos = 0;
  while (pos < crudo.size()) {
    size_t n = std::min<size_t>(65535, crudo.size() - pos);
    bool final = pos + n >= crudo.size();
    z.push_back(final ? 1 : 0);
    z.push_back((uint8_t)(n & 0xFF)); z.push_back((uint8_t)(n >> 8));
    z.push_back((uint8_t)(~n & 0xFF)); z.push_back((uint8_t)((~n >> 8) & 0xFF));
    z.insert(z.end(), crudo.begin() + pos, crudo.begin() + pos + n);
    pos += n;
  }
  uint32_t a = 1, b = 0;
  for (uint8_t c : crudo) { a = (a + c) % 65521; b = (b + a) % 65521; }
  uint32_t adler = (b << 16) | a;
  z.push_back(adler >> 24); z.push_back(adler >> 16); z.push_back(adler >> 8); z.push_back(adler);
  escribir_chunk(f, "IDAT", z);
  escribir_chunk(f, "IEND", std::vector<uint8_t>());
  std::fclose(f);
  return true;
}

// ---------------------------------------------------------------- tonemap
static inline uint8_t a_srgb(float x) {
  x = x < 0 ? 0 : (x > 1 ? 1 : x);
  float s = x <= 0.0031308f ? 12.92f * x : 1.055f * std::pow(x, 1.0f / 2.4f) - 0.055f;
  return (uint8_t)std::lround(std::min(1.0f, std::max(0.0f, s)) * 255.0f);
}

int main(int argc, char **argv) {
  if (argc < 3) {
    std::printf("BlendTrace - motor de render propio\n");
    std::printf("Uso: %s escena.btr salida.png [muestras] [ancho] [alto]\n", argv[0]);
    std::printf("     %s escena.blend salida.png [...]: exporta con Blender y renderiza\n", argv[0]);
    return 1;
  }
  std::string entrada = argv[1];
  const char *salida = argv[2];
  int spp = argc > 3 ? std::atoi(argv[3]) : 0;
  int aw = argc > 4 ? std::atoi(argv[4]) : 0;
  int ah = argc > 5 ? std::atoi(argv[5]) : 0;

  std::string btr = entrada;
  std::string ext = fs::path(entrada).extension().string();
  std::transform(ext.begin(), ext.end(), ext.begin(), [](unsigned char c) { return (char)std::tolower(c); });
  if (ext == ".blend") {
    btr = "blendtrace_tmp.btr";
    char cmd[2048];
    // buscar exportar_btr.py junto al ejecutable y si no en el directorio actual
    std::string base(argv[0]);
    size_t corte = base.find_last_of("/\\");
    if (corte != std::string::npos) base = base.substr(0, corte + 1); else base.clear();
    std::string py = base + "tools/exportar_btr.py";
    if (FILE *prueba = std::fopen(py.c_str(), "rb")) std::fclose(prueba);
    else py = "tools/exportar_btr.py";
    std::string blender = buscar_blender();
    std::snprintf(cmd, sizeof(cmd),
                  "\"%s\" -b \"%s\" --python \"%s\" -- \"%s\" %d",
                  blender.c_str(), entrada.c_str(), py.c_str(), btr.c_str(), spp);
    std::printf("Exportando con Blender...\n");
    if (std::system(cmd) != 0) {
      std::printf("ERROR: no pude exportar. Pasa un .btr o define BLENDER_EXE.\n");
      return 2;
    }
  }

  Scene s;
  std::string err;
  if (!leer_btr(btr.c_str(), s, err)) {
    std::printf("ERROR: %s (%s)\n", err.c_str(), btr.c_str());
    return 2;
  }
  if (spp > 0) s.spp = spp;
  if (aw > 0) s.w = aw;
  if (ah > 0) s.h = ah;

  float exposicion = std::getenv("BTR_EXPOSURE") ? (float)std::atof(std::getenv("BTR_EXPOSURE")) : 1.0f;
  std::printf("BlendTrace | %dx%d | %d spp | %zu tris | %zu luces | %zu materiales | exposicion %.2f\n",
              s.w, s.h, s.spp, s.tris.size(), s.lights.size(), s.mats.size(), exposicion);

  BVH bvh;
  bvh.armar(s.tris);
  Motor motor(s, bvh);

  std::vector<uint8_t> pix((size_t)s.w * s.h * 3);
  std::vector<float> hdr((size_t)s.w * s.h * 3, 0.0f);
  std::atomic<int> filas{0};
  unsigned hilos = std::max(1u, std::thread::hardware_concurrency());
  auto trabajo = [&](unsigned id) {
    for (;;) {
      int y = filas.fetch_add(1);
      if (y >= s.h) break;
      for (int x = 0; x < s.w; x++) {
        Rng rng(hash32((uint32_t)(y * 73856093 ^ x * 19349663 ^ id * 83492791)));
        Vec3 color(0, 0, 0);

        // base de camara
        static thread_local bool init = false;
        Vec3 fw = (s.cam.target - s.cam.pos).norm();
        Vec3 rt = fw.cross(s.cam.up).norm();
        Vec3 up = rt.cross(fw).norm();
        float mitad = std::tan(s.cam.fov * 0.5f);
        (void)init;

        for (int k = 0; k < s.spp; k++) {
          float u = (x + rng.f()) / s.w;
          float v = (y + rng.f()) / s.h;
          float sx = (2.0f * u - 1.0f) * mitad * ((float)s.w / s.h);
          float sy = (1.0f - 2.0f * v) * mitad;
          Vec3 dir = (fw + rt * sx + up * sy).norm();
          color += motor.traza(s.cam.pos, dir, rng);
        }
        color = color * (1.0f / std::max(1, s.spp));
        size_t o = ((size_t)y * s.w + x) * 3;
        hdr[o] = color.x; hdr[o + 1] = color.y; hdr[o + 2] = color.z;
      }
    }
  };

  std::vector<std::thread> hilos_v;
  for (unsigned i = 0; i < hilos; i++) hilos_v.emplace_back(trabajo, i);
  for (auto &t : hilos_v) t.join();

  // autoexposicion: lleva la luminancia media al gris medio
  double suma = 0.0;
  for (size_t i = 0; i < hdr.size(); i += 3)
    suma += 0.2126 * hdr[i] + 0.7152 * hdr[i + 1] + 0.0722 * hdr[i + 2];
  float media = (float)(suma / std::max<size_t>(1, hdr.size() / 3));
  float auto_exp = media > 1e-6f ? 0.18f / media : 1.0f;
  auto_exp = std::min(8.0f, std::max(0.005f, auto_exp));
  if (std::getenv("BTR_EXPOSURE")) auto_exp = exposicion;
  std::printf("Exposicion aplicada: %.4f (media lineal %.4f)\n", auto_exp, media);

  for (int y = 0; y < s.h; y++) {
    for (int x = 0; x < s.w; x++) {
      size_t o = ((size_t)y * s.w + x) * 3;
      auto aces = [auto_exp](float v) {
        float x2 = v * 0.6f * auto_exp;
        return (x2 * (2.51f * x2 + 0.03f)) / (x2 * (2.43f * x2 + 0.59f) + 0.14f);
      };
      pix[o] = a_srgb(aces(hdr[o]));
      pix[o + 1] = a_srgb(aces(hdr[o + 1]));
      pix[o + 2] = a_srgb(aces(hdr[o + 2]));
    }
  }

  crc32_init();
  if (!escribir_png(salida, s.w, s.h, pix)) {
    std::printf("ERROR: no pude escribir %s\n", salida);
    return 3;
  }
  std::printf("Listo: %s\n", salida);
  return 0;
}

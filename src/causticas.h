// Pase de causticas por photon mapping (CPU, sobre el mismo BVH del render).
// Solo deposita fotones que han atravesado al menos un dielectrico, y solo si
// el punto es visible desde la camara (evita brillos a traves de paredes).
#pragma once

#include <cmath>
#include <cstdint>
#include <vector>

static inline Vec3 vadd(const Vec3 &a, const Vec3 &b) { return Vec3(a.x + b.x, a.y + b.y, a.z + b.z); }
static inline Vec3 vsub(const Vec3 &a, const Vec3 &b) { return Vec3(a.x - b.x, a.y - b.y, a.z - b.z); }
static inline Vec3 vmul(const Vec3 &a, float k) { return Vec3(a.x * k, a.y * k, a.z * k); }
static inline float vdot(const Vec3 &a, const Vec3 &b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
static inline Vec3 vcross(const Vec3 &a, const Vec3 &b) {
  return Vec3(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x);
}
static inline float vlen(const Vec3 &a) { return std::sqrt(vdot(a, a)); }
static inline Vec3 vnorm(const Vec3 &a) {
  float l = vlen(a);
  return l > 1e-12f ? vmul(a, 1.0f / l) : Vec3(0, 0, 0);
}

struct RngF {
  uint32_t s;
  explicit RngF(uint32_t semilla) : s(semilla ? semilla : 1u) {}
  float next() {
    s = s * 1664525u + 1013904223u;
    return (float)((s >> 8) & 0xFFFFFFu) * (1.0f / 16777216.0f);
  }
};

static bool itri_cpu(const Tri &t, const Vec3 &o, const Vec3 &d, float &tout) {
  Vec3 e1 = vsub(t.b, t.a), e2 = vsub(t.c, t.a);
  Vec3 pv = vcross(d, e2);
  float det = vdot(e1, pv);
  if (std::fabs(det) < 1e-9f) return false;
  float inv = 1.0f / det;
  Vec3 tv = vsub(o, t.a);
  float u = vdot(tv, pv) * inv;
  if (u < 0.0f || u > 1.0f) return false;
  Vec3 qv = vcross(tv, e1);
  float v = vdot(d, qv) * inv;
  if (v < 0.0f || u + v > 1.0f) return false;
  float tt = vdot(e2, qv) * inv;
  if (tt < 1e-4f) return false;
  tout = tt;
  return true;
}

static bool caja_cpu(const NodoBVH &n, const Vec3 &o, const Vec3 &d, float tmax) {
  float t0 = 0.0f, t1 = tmax;
  const float *oo = &o.x, *dd = &d.x;
  for (int i = 0; i < 3; i++) {
    float inv = 1.0f / (std::fabs(dd[i]) > 1e-12f ? dd[i] : 1e-12f);
    float a = (n.bmin[i] - oo[i]) * inv;
    float b = (n.bmax[i] - oo[i]) * inv;
    if (a > b) { float tmp = a; a = b; b = tmp; }
    if (a > t0) t0 = a;
    if (b < t1) t1 = b;
    if (t0 > t1) return false;
  }
  return true;
}

static bool trazar_cpu(const std::vector<Tri> &tris, const std::vector<int> &idx,
                       const std::vector<NodoBVH> &nodos, const Vec3 &o, const Vec3 &d,
                       float &tout, int &hit) {
  if (nodos.empty()) return false;
  int pila[96];
  int sp = 0;
  pila[sp++] = 0;
  float mejor = 1e30f;
  int mejor_hit = -1;
  while (sp > 0) {
    const NodoBVH &n = nodos[pila[--sp]];
    if (!caja_cpu(n, o, d, mejor)) continue;
    if (n.hijos[3] >= 0) {
      if (sp + 2 < 96) { pila[sp++] = n.hijos[2]; pila[sp++] = n.hijos[3]; }
    } else {
      int ini = n.hijos[0], cnt = n.hijos[1];
      for (int k = 0; k < cnt; k++) {
        int ti = idx[ini + k];
        float t;
        if (itri_cpu(tris[ti], o, d, t) && t < mejor) { mejor = t; mejor_hit = ti; }
      }
    }
  }
  if (mejor_hit < 0) return false;
  tout = mejor;
  hit = mejor_hit;
  return true;
}

static Vec3 refractar_cpu(const Vec3 &I, const Vec3 &N, float eta) {
  float cosi = -vdot(N, I);
  float k = 1.0f - eta * eta * (1.0f - cosi * cosi);
  if (k < 0.0f) return Vec3(0, 0, 0);
  return vnorm(vadd(vmul(I, eta), vmul(N, eta * cosi - std::sqrt(k))));
}

// Devuelve cuantos fotones se depositaron (para diagnostico).
static int pase_causticas(std::vector<float> &hdr, int w, int h, const Scene &s,
                          const std::vector<Tri> &tris, const std::vector<int> &idx,
                          const std::vector<NodoBVH> &nodos, int nfotones, float escala) {
  if (nfotones <= 0 || s.lights.empty() || tris.empty()) return 0;

  const Vec3 pos = s.cam.pos, target = s.cam.target, upv = s.cam.up;
  Vec3 fw = vnorm(vsub(target, pos));
  Vec3 rt = vnorm(vcross(fw, upv));
  Vec3 up = vnorm(vcross(rt, fw));
  float mitad = std::tan(s.cam.fov * 0.5f);   // fov ya viene en radianes
  float aspecto = (float)w / (float)h;

  float pot_total = 0.0f;
  for (const Light &L : s.lights) pot_total += std::max(1e-4f, L.power);

  RngF rng(9781u);
  int depositados = 0;

  for (const Light &L : s.lights) {
    int n = (int)(nfotones * (std::max(1e-4f, L.power) / pot_total));
    if (n <= 0) continue;
    float peso_base = L.power / (float)n;

    Vec3 nL = vnorm(L.dir);
    Vec3 t1 = std::fabs(nL.z) < 0.9f ? vnorm(vcross(nL, Vec3(0, 0, 1))) : vnorm(vcross(nL, Vec3(1, 0, 0)));
    Vec3 t2 = vnorm(vcross(nL, t1));
    float lado = std::max(0.001f, L.size);

    for (int i = 0; i < n; i++) {
      // punto en el rectangulo de la luz
      float a = (rng.next() - 0.5f) * lado;
      float b = (rng.next() - 0.5f) * lado;
      Vec3 origen = vadd(L.pos, vadd(vmul(t1, a), vmul(t2, b)));

      // direccion: hemisferio de -nL con peso coseno
      float u1 = rng.next(), u2 = rng.next();
      float r = std::sqrt(u1);
      float phi = 2.0f * 3.14159265f * u2;
      Vec3 dir = vnorm(vadd(vmul(t1, r * std::cos(phi)), vadd(vmul(t2, r * std::sin(phi)),
                                                   vmul(nL, std::sqrt(std::max(0.0f, 1.0f - u1))))));

      Vec3 o = origen, d = dir;
      float peso = peso_base;
      bool atraveso = false;
      bool valido = true;

      for (int reb = 0; reb < 6; reb++) {
        float t;
        int hit;
        if (!trazar_cpu(tris, idx, nodos, o, d, t, hit)) { valido = false; break; }
        const Tri &tr = tris[hit];
        const Material &m = s.mats[std::min((size_t)tr.mat, s.mats.size() - 1)];
        Vec3 p = vadd(o, vmul(d, t));
        Vec3 ng = vnorm(vcross(vsub(tr.b, tr.a), vsub(tr.c, tr.a)));
        if (vdot(ng, d) > 0.0f) ng = vmul(ng, -1.0f);

        if (m.transmision > 0.5f) {
          float eta = vdot(ng, d) > 0.0f ? m.ior : 1.0f / std::max(1e-3f, m.ior);
          Vec3 rd = refractar_cpu(d, ng, eta);
          if (vlen(rd) < 1e-6f) { d = vnorm(vsub(d, vmul(ng, 2.0f * vdot(d, ng)))); }
          else { d = rd; }
          o = vadd(p, vmul(d, 1e-3f));
          atraveso = true;
          continue;
        }

        if (atraveso) {
          // depositar: proyectar a pantalla y validar visibilidad
          Vec3 v = vsub(p, pos);
          float z = vdot(v, fw);
          if (z <= 1e-3f) break;
          float xn = vdot(v, rt) / (z * mitad * aspecto);
          float yn = vdot(v, up) / (z * mitad);
          float u = 0.5f + 0.5f * xn;
          float vv = 0.5f - 0.5f * yn;
          if (u < 0.0f || u >= 1.0f || vv < 0.0f || vv >= 1.0f) break;

          float tc;
          int hc;
          Vec3 dc = vnorm(vsub(p, pos));
          if (!trazar_cpu(tris, idx, nodos, vadd(pos, vmul(dc, 1e-3f)), dc, tc, hc)) break;
          if (hc != hit) break;   // tapado por otra geometria

          int cx = (int)(u * w), cy = (int)(vv * h);
          int rad = 4;
          float sigma = (float)rad * 0.6f;
          float suma_w = 0.0f;
          float pesos[9][9];
          for (int dy = -rad; dy <= rad; dy++) {
            for (int dx = -rad; dx <= rad; dx++) {
              float d2 = (float)(dx * dx + dy * dy) / (2.0f * sigma * sigma);
              pesos[dy + rad][dx + rad] = std::exp(-d2);
              suma_w += pesos[dy + rad][dx + rad];
            }
          }
          float aporte = peso * escala / suma_w;
          for (int dy = -rad; dy <= rad; dy++) {
            for (int dx = -rad; dx <= rad; dx++) {
              int xx = cx + dx, yy = cy + dy;
              if (xx < 0 || xx >= w || yy < 0 || yy >= h) continue;
              float wgt = pesos[dy + rad][dx + rad];
              float *q = &hdr[((size_t)yy * w + xx) * 4];
              q[0] += aporte * wgt;
              q[1] += aporte * wgt;
              q[2] += aporte * wgt;
            }
          }
          depositados++;
          break;
        }
        break;   // primer impacto difuso sin haber atravesado vidrio: no es caustica
      }
    }
  }
  return depositados;
}

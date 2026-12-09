// BlendTrace Vulkan - path tracer en GPU (compute)
// Misma escena .btr que la version CPU; blue noise para jitter y direcciones.

#include <vulkan/vulkan.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <functional>
#include <numeric>
#include <random>
#include <string>
#include <vector>

#include <OpenEXR/ImfChannelList.h>
#include <OpenEXR/ImfFrameBuffer.h>
#include <OpenEXR/ImfHeader.h>
#include <OpenEXR/ImfOutputFile.h>
#include <OpenEXR/ImfStringAttribute.h>
#include <Imath/half.h>

#include "png.h"
#include "shader_spv.h"
#include "denoise_spv.h"
#include "ltc_sheen.h"

namespace fs = std::filesystem;

// ---------------------------------------------------------------- escena
struct Vec2 { float x = 0, y = 0; };

struct Vec3 {
  float x = 0, y = 0, z = 0;
  Vec3() {}
  Vec3(float a, float b, float c) : x(a), y(b), z(c) {}
};

struct Material {
  Vec3 base{0.8f, 0.8f, 0.8f};
  float metallic = 0, rough = 0.5f;
  Vec3 emi{0, 0, 0};
  float emi_pow = 0;
  float subsurface = 0;
  float sss_radio = 0.1f;
  float transmision = 0.0f;
  float ior = 1.45f;
  float spec_level = 0.5f;
  // BTR7: capa de coat (dielectrico encima) y sheen (fibras)
  float coat_w = 0.0f, coat_rough = 0.03f, coat_ior = 1.5f;
  Vec3 coat_tint{1, 1, 1};
  float sheen_w = 0.0f, sheen_rough = 0.5f;
  Vec3 sheen_tint{1, 1, 1};
  int textura = -1;
  int normal_tex = -1;
  int alpha_tex = -1;        // textura cuyo canal A corta el material
  float alpha_corte = 0.5f;
  int rough_tex = -1;
  int metal_tex = -1;
  // BTRD: transformacion de UV por material (escala u, escala v, offset u,
  // offset v). Sale de un nodo Mapping entre la coordenada y la textura.
  float uv_escala_u = 1.0f, uv_escala_v = 1.0f, uv_offset_u = 0.0f, uv_offset_v = 0.0f;
  // BTRE: fuerza del nodo Normal Map (1 = tal cual, 0 = sin relieve)
  float normal_strength = 1.0f;
  // BTRF: VM de nodos (offset de instrucciones, cantidad y registro de salida)
  int vm_off = 0, vm_cnt = 0, vm_out = 0;
  int vm2_off = 0, vm2_cnt = 0, vm2_out = 0, vm2_socket = 0;
  // BTRH: tercer programa de la VM para el nodo Bump (altura) y su fuerza
  int vm3_off = 0, vm3_cnt = 0, vm3_out = 0;
  float bump_strength = 0.0f;
  float proc[72] = {0};
};

struct TexMeta { int w = 0, h = 0, offset = 0, tipo = 0; };   // tipo: 0 color sRGB, 1 dato

// Transformacion inversa y caja de un objeto/instancia. Permite que las
// coordenadas Object y Generated sean por objeto (con dos objetos que comparten
// material y rotan, la posicion en mundo no sirve como coordenada local).
struct ObjXform {
  float w2o[12] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0};  // 3 filas (xyz + t)
  float bmin[3] = {0, 0, 0};
  float bmax[3] = {1, 1, 1};
};

struct Tri {
  Vec3 a, b, c, na, nb, nc;
  Vec2 ua, ub, uc;
  int mat = 0;
  int obj = -1;   // indice en Scene::objetos
};

// TLAS/BLAS: una malla que se repite se sube UNA vez en espacio local y cada
// instancia guarda su matriz. El shader convierte el triangulo a mundo al
// golpearlo, asi normal_mapeada/gradientes_uv/bump siguen viendo lo mismo.
struct InstanciaBLAS {
  float o2w[12] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0};   // 3 filas (xyz + t)
  float w2o[12] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0};
  float bmin[3] = {0, 0, 0}, bmax[3] = {1, 1, 1};            // caja local
  float wmin[3] = {0, 0, 0}, wmax[3] = {0, 0, 0};            // caja en mundo (TLAS)
  int rango = -1;     // indice en Scene::blas_rangos
  int obj_id = -1;    // indice en Scene::objetos
};

struct RangoBLAS {
  int ini = 0, fin = 0;   // indices en Scene::tris (ya desplazados)
  int raiz = -1;          // nodo raiz dentro del arbol compartido
};

struct Light {
  int tipo = 1;
  Vec3 pos, dir{0, 0, -1}, color{1, 1, 1};
  float power = 100, size = 1, angle = 0.1f;
  Vec3 rad{0, 0, 0};   // solo tipo 3: radiancia del triangulo emisivo
  // BTRB: forma (0 cuadrado, 1 rectangulo, 2 disco, 3 elipse), alto, spread,
  // eje X local, cono del spot y radio de sombra suave
  int forma = 0;
  float size_y = 1.0f, spread = 3.14159265f;
  Vec3 eje_u{1, 0, 0};
  float spot_size = 0.0f, spot_blend = 0.0f, soft = 0.0f;
};

struct Camera {
  Vec3 pos{0, -5, 1}, target{0, 0, 0}, up{0, 1, 0};
  float fov = 0.7f;
};

struct Scene {
  int w = 800, h = 600, spp = 64, bounces = 8;
  uint32_t frame = 1;
  bool transparent = false;
  Camera cam;
  Camera cam_prev;      // para motion vector (frame anterior)
  Vec3 world{0.05f, 0.05f, 0.06f};
  float world_pow = 1;
  std::vector<Material> mats;
  float cam_apertura = 0.0f;   // radio del diafragma en metros (BTR8)
  float cam_foco = 5.0f;       // distancia de foco en metros (BTR8)
  std::vector<Tri> tris;
  std::vector<ObjXform> objetos;
  std::vector<float> vm_instr, vm_const;   // BTRF: bytecode de nodos
  // TLAS/BLAS: mallas unicas + instancias. n_mundo separa los triangulos en
  // mundo (los que van al BVH de siempre) de los que viven en local (BLAS).
  std::vector<RangoBLAS> blas_rangos;
  std::vector<InstanciaBLAS> instancias;
  int n_mundo = 0;
  std::vector<std::string> nombres_mat, nombres_obj;   // BTRI: Cryptomatte
  std::vector<Light> lights;
  std::vector<float> tex_data;          // BTR5/6: RGBA8 empaquetado en 1 float
  std::vector<uint16_t> tex_data16;     // BTR9: tipos HDR, 4 medios float por texel
  std::vector<TexMeta> tex_metas;
  int tex_entorno = -1;                 // indice de la textura equirect del mundo (BTRA)
};

static bool leer_btr(const char *ruta, Scene &s, std::string &error) {
  FILE *f = std::fopen(ruta, "rb");
  if (!f) { error = "no se puede abrir"; return false; }
  char magic[4];
  if (std::fread(magic, 1, 4, f) != 4 || std::memcmp(magic, "BTR", 3) != 0 || magic[3] < '5' || magic[3] > 'I') {
    std::fclose(f);
    error = "formato .btr no soportado (BTR5 a BTRI=17): reexporta con tools/exportar_btr.py";
    return false;
  }
  uint32_t cab[4];
  if (std::fread(cab, 4, 4, f) != 4) { std::fclose(f); error = "cabecera corta"; return false; }
  s.w = (int)cab[0]; s.h = (int)cab[1]; s.spp = (int)cab[2]; s.bounces = (int)cab[3];
  if (magic[3] >= 'C') {
    uint32_t film[2];
    if (std::fread(film, 4, 2, f) != 2) { std::fclose(f); error = "film corto"; return false; }
    s.frame = film[0];
    s.transparent = (film[1] & 1u) != 0;
  }
  float cam[10];
  if (std::fread(cam, 4, 10, f) != 10) { std::fclose(f); error = "camara corta"; return false; }
  s.cam.pos = Vec3(cam[0], cam[1], cam[2]);
  s.cam.target = Vec3(cam[3], cam[4], cam[5]);
  s.cam.up = Vec3(cam[6], cam[7], cam[8]);
  s.cam.fov = cam[9];
  float camp[9];
  if (std::fread(camp, 4, 9, f) == 9) {
    s.cam_prev.pos = Vec3(camp[0], camp[1], camp[2]);
    s.cam_prev.target = Vec3(camp[3], camp[4], camp[5]);
    s.cam_prev.up = Vec3(camp[6], camp[7], camp[8]);
    s.cam_prev.fov = s.cam.fov;
  } else {
    s.cam_prev = s.cam;
  }
  float mundo[4];
  if (std::fread(mundo, 4, 4, f) != 4) { std::fclose(f); error = "mundo corto"; return false; }
  s.world = Vec3(mundo[0], mundo[1], mundo[2]);
  s.world_pow = mundo[3];
  // BTR10: indice de la textura equirect del mundo (-1 = fondo plano)
  if (magic[3] >= 'A') {
    int32_t ie = -1;
    if (std::fread(&ie, 4, 1, f) != 1) { std::fclose(f); error = "entorno corto"; return false; }
    s.tex_entorno = (int)ie;
  }
  // BTR8: apertura del diafragma y distancia de foco
  if (magic[3] >= '8') {
    float dof[2] = {0.0f, 5.0f};
    if (std::fread(dof, 4, 2, f) != 2) { std::fclose(f); error = "bloque de camara corto"; return false; }
    s.cam_apertura = dof[0];
    s.cam_foco = dof[1] > 0.01f ? dof[1] : 5.0f;
  }

  uint32_t nm = 0;
  std::fread(&nm, 4, 1, f);
  s.mats.resize(nm);
  for (uint32_t i = 0; i < nm; i++) {
    float v[14];
    if (std::fread(v, 4, 14, f) != 14) break;
    // BTR7: coat y sheen van entre los floats del material y los indices
    float cy[11] = {0};
    if (magic[3] >= '7' && std::fread(cy, 4, 11, f) != 11) { error = "bloque de materiales truncado"; return false; }
    int32_t tex_idx = -1, nrm_idx = -1, r_idx = -1, m_idx = -1;
    // BTRD: transformacion de UV del material + alpha cutout
    float uvt[20] = {1.0f, 1.0f, 0.0f, 0.0f, -1.0f, 0.5f, 1.0f, 0.0f,
                     0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f,
                     0.0f, 0.0f, 0.0f, 0.0f};
    if (magic[3] >= 'H') {
      // BTRH: + tercer programa de la VM (bump) y su fuerza
      if (std::fread(uvt, 4, 20, f) != 20) { error = "bloque uv truncado"; return false; }
    } else if (magic[3] >= 'G') {
      // BTRG: + segundo programa de la VM (roughness/metallic)
      if (std::fread(uvt, 4, 16, f) != 16) { error = "bloque uv truncado"; return false; }
    } else if (magic[3] >= 'F') {
      if (std::fread(uvt, 4, 12, f) != 12) { error = "bloque uv truncado"; return false; }
    } else if (magic[3] >= 'E') {
      if (std::fread(uvt, 4, 8, f) != 8) { error = "bloque uv truncado"; return false; }
    } else if (magic[3] >= 'D') {
      if (std::fread(uvt, 4, 6, f) != 6) { error = "bloque uv truncado"; return false; }
    }
    if (std::fread(&tex_idx, 4, 1, f) != 1) break;
    if (std::fread(&nrm_idx, 4, 1, f) != 1) break;
    if (std::fread(&r_idx, 4, 1, f) != 1) break;
    if (std::fread(&m_idx, 4, 1, f) != 1) break;
    s.mats[i].base = Vec3(v[0], v[1], v[2]);
    s.mats[i].metallic = v[3];
    s.mats[i].rough = v[4];
    s.mats[i].emi = Vec3(v[5], v[6], v[7]);
    s.mats[i].emi_pow = v[8];
    s.mats[i].subsurface = v[9];
    s.mats[i].sss_radio = v[10];
    s.mats[i].transmision = v[11];
    s.mats[i].ior = v[12];
    s.mats[i].spec_level = v[13];
    s.mats[i].coat_w = cy[0]; s.mats[i].coat_rough = cy[1]; s.mats[i].coat_ior = cy[2];
    s.mats[i].coat_tint = Vec3(cy[3], cy[4], cy[5]);
    s.mats[i].sheen_w = cy[6]; s.mats[i].sheen_rough = cy[7];
    s.mats[i].sheen_tint = Vec3(cy[8], cy[9], cy[10]);
    s.mats[i].textura = tex_idx;
    s.mats[i].normal_tex = nrm_idx;
    s.mats[i].rough_tex = r_idx;
    s.mats[i].metal_tex = m_idx;
    s.mats[i].uv_escala_u = uvt[0];
    s.mats[i].uv_escala_v = uvt[1];
    s.mats[i].uv_offset_u = uvt[2];
    s.mats[i].uv_offset_v = uvt[3];
    s.mats[i].alpha_tex = (int)uvt[4];
    s.mats[i].alpha_corte = uvt[5];
    s.mats[i].normal_strength = (magic[3] >= 'E') ? uvt[6] : 1.0f;
    if (magic[3] >= 'F') {
      s.mats[i].vm_off = (int)uvt[8];
      s.mats[i].vm_cnt = (int)uvt[9];
      s.mats[i].vm_out = (int)uvt[10];
    }
    if (magic[3] >= 'G') {
      s.mats[i].vm2_off = (int)uvt[11];
      s.mats[i].vm2_cnt = (int)uvt[12];
      s.mats[i].vm2_out = (int)uvt[13];
      s.mats[i].vm2_socket = (int)uvt[14];
    }
    if (magic[3] >= 'H') {
      s.mats[i].vm3_off = (int)uvt[16];
      s.mats[i].vm3_cnt = (int)uvt[17];
      s.mats[i].vm3_out = (int)uvt[18];
      // Escala global del Bump. La formula del shader es la de Cycles
      // (strength * distance * gradiente), pero el gradiente se mide sobre un
      // eps fijo de 1 mm por metro de objeto, mas fino que el pie de pixel que
      // usa Cycles: la perilla compensa esa diferencia y es lo unico que se
      // calibra. Medido en tools/escena_vm_bump.py contra Cycles (detalle de
      // alta frecuencia sobre el plano): Cycles 10.5, motor 5.94 con 2 y 11.9
      // con 3 -> 2.8. Por debajo de 2 el relieve desaparece; por encima de 4
      // el plano se quema en blanco y negro.
      s.mats[i].bump_strength = uvt[19] *
          (std::getenv("BTR_BUMP_ESCALA") ? (float)std::atof(std::getenv("BTR_BUMP_ESCALA")) : 2.8f);
    }
  }

  // datos procedurales (64 floats por material, BTR5)
  if (magic[3] >= '5') {
    uint32_t np = 0;
    if (std::fread(&np, 4, 1, f) != 1) { error = "bloque procedural truncado"; return false; }
    for (uint32_t i = 0; i < np && i < s.mats.size(); i++)
      if (std::fread(s.mats[i].proc, 4, 72, f) != 72) { error = "bloque procedural truncado"; return false; }
  }

  // texturas: w, h y w*h*3 floats RGB
  std::vector<TexMeta> metas;
  if (magic[3] >= '2') {
    uint32_t nt = 0;
    std::fread(&nt, 4, 1, f);
    metas.resize(nt);
    for (uint32_t i = 0; i < nt; i++) {
      uint32_t tw = 0, th = 0, tipo = 1;
      std::fread(&tw, 4, 1, f);
      std::fread(&th, 4, 1, f);
      metas[i].w = (int)tw; metas[i].h = (int)th;
      metas[i].offset = (int)s.tex_data.size();
      if (magic[3] >= '6') {
        std::fread(&tipo, 4, 1, f);
        metas[i].tipo = (int)tipo;
        if (magic[3] >= '9' && tipo == 2) {
          // BTR9 HDR: 4 medios float por texel, lineales y sin clamp
          std::vector<uint16_t> h16((size_t)tw * th * 4);
          if (std::fread(h16.data(), 2, h16.size(), f) != h16.size()) break;
          metas[i].offset = (int)s.tex_data16.size();
          s.tex_data16.insert(s.tex_data16.end(), h16.begin(), h16.end());
        } else {
          // BTR5/6/7: w*h uint32 empaquetados RGBA8 (1 float por texel, mismos bytes)
          std::vector<uint32_t> emp((size_t)tw * th);
          if (std::fread(emp.data(), 4, emp.size(), f) != emp.size()) break;
          metas[i].offset = (int)s.tex_data.size();
          s.tex_data.resize(s.tex_data.size() + emp.size());
          std::memcpy(s.tex_data.data() + metas[i].offset, emp.data(), emp.size() * 4);
        }
      } else {
        s.tex_data.resize(s.tex_data.size() + size_t(tw) * th * 3);
        if (std::fread(s.tex_data.data() + metas[i].offset, 4, size_t(tw) * th * 3, f) !=
            size_t(tw) * th * 3) break;
      }
    }
    // Alpha cutout: si el canal A de la textura base tiene algun texel
    // semitransparente, el material corta ahi con umbral 0.5 (como Cycles).
    // Las texturas opacas (A = 255, lo normal) no se tocan.
    for (auto &m : s.mats) {
      if (m.textura < 0 || m.textura >= (int)metas.size()) continue;
      const TexMeta &tm = metas[m.textura];
      if (tm.offset < 0 || tm.w <= 0 || tm.h <= 0) continue;
      if (tm.tipo == 2) continue;   // HDR: vive en tex_data16, sin alfa
      if ((size_t)tm.offset + (size_t)tm.w * tm.h > s.tex_data.size()) continue;
      // tex_data guarda los RGBA8 empaquetados dentro de un float por texel.
      // Con texturas grandes no se recorren los 16M de texeles de una 4K: basta
      // con muestrear 1 de cada 4 (una mascara de corte nunca ocupa un solo
      // texel) y se corta en el primero que aparezca.
      const uint32_t *emp = (const uint32_t *)(s.tex_data.data() + tm.offset);
      const long total = (long)tm.w * tm.h;
      const long paso = total > 1 << 20 ? 4 : 1;
      bool corta = false;
      for (long k = 0; k < total; k += paso)
        if ((emp[k] >> 24) < 250u) { corta = true; break; }
      if (corta) { m.alpha_tex = m.textura; m.alpha_corte = 0.5f; }
    }
    s.tex_metas = metas;
  }

  // Triangulos de las mallas deduplicadas: se agregan al final para no mover
  // los indices de los triangulos en mundo que ya usa el BVH.
  std::vector<Tri> blas_pend;
  uint32_t nmallas = 0;
  std::fread(&nmallas, 4, 1, f);
  for (uint32_t m = 0; m < nmallas; m++) {
    uint32_t nv = 0;
    std::fread(&nv, 4, 1, f);
    std::vector<Vec3> p(nv), n(nv);
    std::vector<Vec2> uv(nv);
    bool con_uv = (magic[3] >= '2');
    for (uint32_t i = 0; i < nv; i++) {
      float v[8] = {0, 0, 0, 0, 0, 1, 0, 0};
      size_t cuantos = con_uv ? 8 : 6;
      if (std::fread(v, 4, cuantos, f) != cuantos) break;
      p[i] = Vec3(v[0], v[1], v[2]);
      n[i] = Vec3(v[3], v[4], v[5]);
      if (con_uv) uv[i] = Vec2{v[6], v[7]};
    }
    uint32_t nt = 0;
    std::fread(&nt, 4, 1, f);
    struct TLocal { uint32_t a, b, c, mat; };
    std::vector<TLocal> tris(nt);
    for (uint32_t i = 0; i < nt; i++) {
      uint32_t t4[4];
      if (std::fread(t4, 4, 4, f) != 4) break;
      tris[i] = {t4[0], t4[1], t4[2], t4[3]};
    }

    // instancias: una malla puede repetirse con distintas matrices
    std::vector<float> mats;
    uint32_t ninst = 1;
    if (magic[3] >= '3') {
      std::fread(&ninst, 4, 1, f);
      if (ninst == 0) ninst = 1;
      mats.resize(size_t(ninst) * 16);
      if (std::fread(mats.data(), 4, mats.size(), f) != mats.size()) break;
    }

    // caja de la malla en espacio local (la usan Generated y el Object ID)
    float lmin[3] = {1e30f, 1e30f, 1e30f}, lmax[3] = {-1e30f, -1e30f, -1e30f};
    for (uint32_t i = 0; i < nv; i++) {
      const Vec3 &q = p[i];
      lmin[0] = std::min(lmin[0], q.x); lmax[0] = std::max(lmax[0], q.x);
      lmin[1] = std::min(lmin[1], q.y); lmax[1] = std::max(lmax[1], q.y);
      lmin[2] = std::min(lmin[2], q.z); lmax[2] = std::max(lmax[2], q.z);
    }
    if (nv == 0) { lmin[0] = lmin[1] = lmin[2] = 0; lmax[0] = lmax[1] = lmax[2] = 1; }

    // Deduplicar: la malla se sube una sola vez en espacio local y cada
    // instancia aporta su matriz (TLAS). Las emisivas NO se deduplican porque
    // el Light BVH las muestrea y necesita sus triangulos en mundo.
    bool malla_emite = false;
    for (const TLocal &tl : tris)
      if (tl.mat < s.mats.size() && s.mats[tl.mat].emi_pow > 1e-4f) { malla_emite = true; break; }
    const bool dedupe = ninst >= 2 && !malla_emite && !std::getenv("BTR_TLAS_OFF");
    int rango_blas = -1;
    if (dedupe) {
      rango_blas = (int)s.blas_rangos.size();
      RangoBLAS rango;
      rango.ini = (int)blas_pend.size();
      for (const TLocal &tl : tris) {
        if (tl.a >= nv || tl.b >= nv || tl.c >= nv) continue;
        Tri tri;
        tri.a = p[tl.a]; tri.b = p[tl.b]; tri.c = p[tl.c];
        tri.na = n[tl.a]; tri.nb = n[tl.b]; tri.nc = n[tl.c];
        tri.ua = uv[tl.a]; tri.ub = uv[tl.b]; tri.uc = uv[tl.c];
        tri.mat = (int)tl.mat; tri.obj = -1;
        blas_pend.push_back(tri);
      }
      rango.fin = (int)blas_pend.size();
      s.blas_rangos.push_back(rango);
    }

    for (uint32_t ins = 0; ins < ninst; ins++) {
      float M[16];
      if (ninst == 1 && mats.empty()) {
        for (int k = 0; k < 16; k++) M[k] = (k % 5 == 0) ? 1.0f : 0.0f;
      } else {
        for (int k = 0; k < 16; k++) M[k] = mats[ins * 16 + k];
      }
      auto xf = [&](const Vec3 &q) {
        return Vec3(M[0] * q.x + M[1] * q.y + M[2] * q.z + M[3],
                    M[4] * q.x + M[5] * q.y + M[6] * q.z + M[7],
                    M[8] * q.x + M[9] * q.y + M[10] * q.z + M[11]);
      };
      // Objeto de esta instancia: inversa afin 3x4 + caja local.
      ObjXform obj;
      {
        double a00 = M[0], a01 = M[1], a02 = M[2];
        double a10 = M[4], a11 = M[5], a12 = M[6];
        double a20 = M[8], a21 = M[9], a22 = M[10];
        double det = a00 * (a11 * a22 - a12 * a21) - a01 * (a10 * a22 - a12 * a20) +
                     a02 * (a10 * a21 - a11 * a20);
        if (std::fabs(det) > 1e-12) {
          double id = 1.0 / det;
          double i00 = (a11 * a22 - a12 * a21) * id, i01 = (a02 * a21 - a01 * a22) * id,
                 i02 = (a01 * a12 - a02 * a11) * id;
          double i10 = (a12 * a20 - a10 * a22) * id, i11 = (a00 * a22 - a02 * a20) * id,
                 i12 = (a02 * a10 - a00 * a12) * id;
          double i20 = (a10 * a21 - a11 * a20) * id, i21 = (a01 * a20 - a00 * a21) * id,
                 i22 = (a00 * a11 - a01 * a10) * id;
          double t0 = M[3], t1 = M[7], t2 = M[11];
          obj.w2o[0] = (float)i00; obj.w2o[1] = (float)i01; obj.w2o[2] = (float)i02;
          obj.w2o[3] = (float)-(i00 * t0 + i01 * t1 + i02 * t2);
          obj.w2o[4] = (float)i10; obj.w2o[5] = (float)i11; obj.w2o[6] = (float)i12;
          obj.w2o[7] = (float)-(i10 * t0 + i11 * t1 + i12 * t2);
          obj.w2o[8] = (float)i20; obj.w2o[9] = (float)i21; obj.w2o[10] = (float)i22;
          obj.w2o[11] = (float)-(i20 * t0 + i21 * t1 + i22 * t2);
        }
        for (int k = 0; k < 3; k++) { obj.bmin[k] = lmin[k]; obj.bmax[k] = lmax[k]; }
      }
      const int idx_obj = (int)s.objetos.size();
      s.objetos.push_back(obj);
      if (dedupe) {
        InstanciaBLAS ib;
        for (int k = 0; k < 12; k++) ib.o2w[k] = M[k];
        for (int k = 0; k < 12; k++) ib.w2o[k] = obj.w2o[k];
        for (int k = 0; k < 3; k++) { ib.bmin[k] = lmin[k]; ib.bmax[k] = lmax[k]; }
        ib.rango = rango_blas;
        ib.obj_id = idx_obj;
        // caja en mundo: los 8 vertices de la caja local transformados
        float mnw[3] = {1e30f, 1e30f, 1e30f}, mxw[3] = {-1e30f, -1e30f, -1e30f};
        for (int c = 0; c < 8; c++) {
          Vec3 q((c & 1) ? lmax[0] : lmin[0], (c & 2) ? lmax[1] : lmin[1], (c & 4) ? lmax[2] : lmin[2]);
          Vec3 w = xf(q);
          mnw[0] = std::min(mnw[0], w.x); mxw[0] = std::max(mxw[0], w.x);
          mnw[1] = std::min(mnw[1], w.y); mxw[1] = std::max(mxw[1], w.y);
          mnw[2] = std::min(mnw[2], w.z); mxw[2] = std::max(mxw[2], w.z);
        }
        for (int k = 0; k < 3; k++) { ib.wmin[k] = mnw[k]; ib.wmax[k] = mxw[k]; }
        s.instancias.push_back(ib);
        continue;   // no se expande: vive en el BLAS
      }
      auto xfn = [&](const Vec3 &q) {
        Vec3 r(M[0] * q.x + M[1] * q.y + M[2] * q.z,
               M[4] * q.x + M[5] * q.y + M[6] * q.z,
               M[8] * q.x + M[9] * q.y + M[10] * q.z);
        float l = std::sqrt(r.x * r.x + r.y * r.y + r.z * r.z);
        if (l > 1e-12f) { r.x /= l; r.y /= l; r.z /= l; }
        return r;
      };
      for (const TLocal &tl : tris) {
        if (tl.a >= nv || tl.b >= nv || tl.c >= nv) continue;
        Tri tri;
        tri.a = xf(p[tl.a]); tri.b = xf(p[tl.b]); tri.c = xf(p[tl.c]);
        tri.na = xfn(n[tl.a]); tri.nb = xfn(n[tl.b]); tri.nc = xfn(n[tl.c]);
        tri.ua = uv[tl.a]; tri.ub = uv[tl.b]; tri.uc = uv[tl.c];
        tri.mat = (int)tl.mat;
        tri.obj = idx_obj;
        s.tris.push_back(tri);
      }
    }
  }

  uint32_t nl = 0;
  std::fread(&nl, 4, 1, f);
  s.lights.resize(nl);
  // BTRB (11) escribe 20 floats por luz (forma, ejes, spread, spot, radio);
  // las versiones viejas 12, y las de area eran discos de diametro `size`.
  const bool ancho = magic[3] >= 'B';
  for (uint32_t i = 0; i < nl; i++) {
    uint32_t tipo = 0;
    float v[20] = {0};
    int nf = ancho ? 20 : 12;
    if (std::fread(&tipo, 4, 1, f) != 1) break;
    if (std::fread(v, 4, (size_t)nf, f) != (size_t)nf) break;
    Light &L = s.lights[i];
    L.tipo = (int)tipo;
    L.pos = Vec3(v[0], v[1], v[2]);
    L.dir = Vec3(v[3], v[4], v[5]);
    L.color = Vec3(v[6], v[7], v[8]);
    L.power = v[9];
    if (ancho) {
      L.size = v[10];
      L.size_y = v[11];
      L.spread = v[12];
      L.eje_u = Vec3(v[13], v[14], v[15]);
      L.spot_size = v[16];
      L.spot_blend = v[17];
      L.soft = v[18];
      L.forma = (int)(v[19] + 0.5f);
      L.angle = (L.tipo == 2) ? v[12] : 0.1f;   // sol: diametro angular en spread
    } else {
      L.size = v[10];
      L.size_y = v[10];
      L.soft = (L.tipo == 1) ? v[10] : 0.0f;
      L.angle = v[11];
      L.forma = 2;              // antes el area se muestreaba como disco
      L.spread = 3.14159265f;
    }
  }
  if (magic[3] >= 'F') {
    uint32_t vm_n[2] = {0, 0};
    if (std::fread(vm_n, 4, 2, f) == 2) {
      uint32_t n_instr = vm_n[0] * 8, n_const = vm_n[1];
      if (n_instr < (1u << 22) && n_const < (1u << 22)) {
        s.vm_instr.resize(n_instr);
        s.vm_const.resize(n_const);
        if (n_instr && std::fread(s.vm_instr.data(), 4, n_instr, f) != n_instr) {
          s.vm_instr.clear(); s.vm_const.clear();
        }
        if (n_const && std::fread(s.vm_const.data(), 4, n_const, f) != n_const) {
          s.vm_instr.clear(); s.vm_const.clear();
        }
      }
    }
  }
  // BTRI: tablas de nombres (material y objeto) para Cryptomatte. En los .btr
  // anteriores no existen y los vectores quedan vacios: el nombre se sintetiza.
  if (magic[3] >= 'I') {
    auto leer_nombres = [&](std::vector<std::string> &dst) {
      uint32_t n = 0;
      if (std::fread(&n, 4, 1, f) != 1 || n > (1u << 20)) return;
      dst.reserve(n);
      for (uint32_t i = 0; i < n; i++) {
        uint16_t len = 0;
        if (std::fread(&len, 2, 1, f) != 1) return;
        std::string nom(len, '\0');
        if (len && std::fread(&nom[0], 1, len, f) != len) return;
        dst.push_back(nom);
      }
    };
    leer_nombres(s.nombres_mat);
    leer_nombres(s.nombres_obj);
  }
  std::fclose(f);
  if (!blas_pend.empty()) {
    const int base = (int)s.tris.size();
    for (auto &r : s.blas_rangos) { r.ini += base; r.fin += base; }
    s.tris.insert(s.tris.end(), blas_pend.begin(), blas_pend.end());
  }
  s.n_mundo = (int)s.tris.size() - (int)blas_pend.size();
  if (s.mats.empty()) s.mats.push_back(Material());
  return true;
}

// ---------------------------------------------------------------- BVH
struct NodoBVH {
  float bmin[4], bmax[4];
  int32_t hijos[4];  // start, count, left, right
};

static void caja_tri(const Tri &t, float mn[3], float mx[3]) {
  mn[0] = std::min(t.a.x, std::min(t.b.x, t.c.x));
  mn[1] = std::min(t.a.y, std::min(t.b.y, t.c.y));
  mn[2] = std::min(t.a.z, std::min(t.b.z, t.c.z));
  mx[0] = std::max(t.a.x, std::max(t.b.x, t.c.x));
  mx[1] = std::max(t.a.y, std::max(t.b.y, t.c.y));
  mx[2] = std::max(t.a.z, std::max(t.b.z, t.c.z));
}

static inline float centro_eje(const Tri &t, int eje) {
  return eje == 0 ? (t.a.x + t.b.x + t.c.x) / 3.0f
       : eje == 1 ? (t.a.y + t.b.y + t.c.y) / 3.0f
                  : (t.a.z + t.b.z + t.c.z) / 3.0f;
}

static inline float area_caja(const float mn[3], const float mx[3]) {
  float dx = mx[0] - mn[0], dy = mx[1] - mn[1], dz = mx[2] - mn[2];
  if (dx < 0 || dy < 0 || dz < 0) return 0.0f;
  return 2.0f * (dx * dy + dy * dz + dz * dx);
}

// BVH con Surface Area Heuristic y binning de 12 cortes por eje.
static int construir_bvh(std::vector<Tri> &tris, std::vector<int> &idx, std::vector<NodoBVH> &nodos,
                         int inicio, int fin) {
  int nodo = (int)nodos.size();
  nodos.push_back(NodoBVH());
  float mn[3] = {1e30f, 1e30f, 1e30f}, mx[3] = {-1e30f, -1e30f, -1e30f};
  for (int i = inicio; i < fin; i++) {
    float a[3], b[3];
    caja_tri(tris[idx[i]], a, b);
    for (int k = 0; k < 3; k++) { mn[k] = std::min(mn[k], a[k]); mx[k] = std::max(mx[k], b[k]); }
  }
  nodos[nodo].bmin[0] = mn[0]; nodos[nodo].bmin[1] = mn[1]; nodos[nodo].bmin[2] = mn[2];
  nodos[nodo].bmax[0] = mx[0]; nodos[nodo].bmax[1] = mx[1]; nodos[nodo].bmax[2] = mx[2];
  nodos[nodo].hijos[0] = inicio;
  nodos[nodo].hijos[1] = fin - inicio;
  nodos[nodo].hijos[2] = -1;
  nodos[nodo].hijos[3] = -1;

  if (fin - inicio <= 4) return nodo;

  const int B = 12;
  float mejor_costo = 1e30f;
  int mejor_eje = -1, mejor_bin = -1;
  float mejor_mn = 0, mejor_mx = 0;

  for (int eje = 0; eje < 3; eje++) {
    float cmn = 1e30f, cmx = -1e30f;
    for (int i = inicio; i < fin; i++) {
      float c = centro_eje(tris[idx[i]], eje);
      cmn = std::min(cmn, c);
      cmx = std::max(cmx, c);
    }
    if (cmx - cmn < 1e-9f) continue;

    int cnt[B] = {0};
    float bmn[B][3], bmx[B][3];
    for (int b = 0; b < B; b++) {
      bmn[b][0] = bmn[b][1] = bmn[b][2] = 1e30f;
      bmx[b][0] = bmx[b][1] = bmx[b][2] = -1e30f;
    }
    for (int i = inicio; i < fin; i++) {
      const Tri &tr = tris[idx[i]];
      float c = centro_eje(tr, eje);
      int b = (int)((c - cmn) / (cmx - cmn) * B);
      if (b < 0) b = 0;
      if (b >= B) b = B - 1;
      cnt[b]++;
      float a[3], bb[3];
      caja_tri(tr, a, bb);
      for (int k = 0; k < 3; k++) {
        bmn[b][k] = std::min(bmn[b][k], a[k]);
        bmx[b][k] = std::max(bmx[b][k], bb[k]);
      }
    }

    float area_izq[B];int n_izq[B];
    float area_der[B];int n_der[B];
    {
      float amn[3] = {1e30f, 1e30f, 1e30f}, amx[3] = {-1e30f, -1e30f, -1e30f};
      int n = 0;
      for (int b = 0; b < B; b++) {
        if (cnt[b]) {
          for (int k = 0; k < 3; k++) { amn[k] = std::min(amn[k], bmn[b][k]); amx[k] = std::max(amx[k], bmx[b][k]); }
          n += cnt[b];
        }
        area_izq[b] = n ? area_caja(amn, amx) : 0.0f;
        n_izq[b] = n;
      }
      float zmn[3] = {1e30f, 1e30f, 1e30f}, zmx[3] = {-1e30f, -1e30f, -1e30f};
      n = 0;
      for (int b = B - 1; b >= 0; b--) {
        if (cnt[b]) {
          for (int k = 0; k < 3; k++) { zmn[k] = std::min(zmn[k], bmn[b][k]); zmx[k] = std::max(zmx[k], bmx[b][k]); }
          n += cnt[b];
        }
        area_der[b] = n ? area_caja(zmn, zmx) : 0.0f;
        n_der[b] = n;
      }
    }

    for (int s = 0; s < B - 1; s++) {
      if (n_izq[s] == 0 || n_der[s + 1] == 0) continue;
      float costo = area_izq[s] * n_izq[s] + area_der[s + 1] * n_der[s + 1];
      if (costo < mejor_costo) {
        mejor_costo = costo; mejor_eje = eje; mejor_bin = s;
        mejor_mn = cmn; mejor_mx = cmx;
      }
    }
  }

  int medio = (inicio + fin) / 2;
  if (mejor_eje >= 0) {
    float rango = mejor_mx - mejor_mn;
    int eje = mejor_eje, corte = mejor_bin;
    auto it = std::partition(idx.begin() + inicio, idx.begin() + fin, [&](int i) {
      float c = centro_eje(tris[i], eje);
      int b = (int)((c - mejor_mn) / rango * B);
      if (b < 0) b = 0;
      if (b >= B) b = B - 1;
      return b <= corte;
    });
    medio = (int)(it - idx.begin());
    if (medio <= inicio || medio >= fin) {
      medio = (inicio + fin) / 2;
      std::nth_element(idx.begin() + inicio, idx.begin() + medio, idx.begin() + fin,
                       [&](int a, int b) { return centro_eje(tris[a], eje) < centro_eje(tris[b], eje); });
    }
  } else {
    std::nth_element(idx.begin() + inicio, idx.begin() + medio, idx.begin() + fin,
                     [&](int a, int b) { return centro_eje(tris[a], 0) < centro_eje(tris[b], 0); });
  }

  nodos[nodo].hijos[1] = 0;
  int izq = construir_bvh(tris, idx, nodos, inicio, medio);
  int der = construir_bvh(tris, idx, nodos, medio, fin);
  nodos[nodo].hijos[2] = izq;
  nodos[nodo].hijos[3] = der;
  return nodo;
}

// TLAS: mismo nodo que el BVH (hijos[1] > 0 = hoja con (start, count) de
// instancias). Se parte por la mediana del centroide en el eje mas largo.
static int construir_tlas(std::vector<InstanciaBLAS> &inst, std::vector<NodoBVH> &nodos,
                          std::vector<int> &idx, int inicio, int fin) {
  int nodo = (int)nodos.size();
  nodos.push_back(NodoBVH());
  float mn[3] = {1e30f, 1e30f, 1e30f}, mx[3] = {-1e30f, -1e30f, -1e30f};
  for (int i = inicio; i < fin; i++) {
    const InstanciaBLAS &b = inst[idx[i]];
    for (int k = 0; k < 3; k++) { mn[k] = std::min(mn[k], b.wmin[k]); mx[k] = std::max(mx[k], b.wmax[k]); }
  }
  NodoBVH &n = nodos[nodo];
  for (int k = 0; k < 3; k++) { n.bmin[k] = mn[k]; n.bmax[k] = mx[k]; }
  n.bmin[3] = n.bmax[3] = 0.0f;
  n.hijos[0] = inicio; n.hijos[1] = fin - inicio; n.hijos[2] = -1; n.hijos[3] = -1;
  if (fin - inicio <= 4) return nodo;

  int eje = 0;
  float mejor = -1.0f;
  for (int k = 0; k < 3; k++) {
    float d = mx[k] - mn[k];
    if (d > mejor) { mejor = d; eje = k; }
  }
  auto centro = [&](int i) {
    const InstanciaBLAS &b = inst[i];
    return eje == 0 ? (b.wmin[0] + b.wmax[0]) * 0.5f
         : eje == 1 ? (b.wmin[1] + b.wmax[1]) * 0.5f
                    : (b.wmin[2] + b.wmax[2]) * 0.5f;
  };
  std::sort(idx.begin() + inicio, idx.begin() + fin,
            [&](int a, int b) { return centro(a) < centro(b); });
  int medio = (inicio + fin) / 2;
  int izq = construir_tlas(inst, nodos, idx, inicio, medio);
  int der = construir_tlas(inst, nodos, idx, medio, fin);
  nodos[nodo].hijos[2] = izq;
  nodos[nodo].hijos[3] = der;
  return nodo;
}

// ---------------------------------------------------------------- blue noise
// Mitchell's best candidate: cada punto nuevo es el candidato mas lejos de los
// ya colocados (distancia toroidal). Se generan dos redes independientes.
static std::vector<uint8_t> generar_blue_noise(int n, int candidatos, uint32_t semilla) {
  std::vector<uint8_t> out((size_t)n * n * 4, 0);
  std::vector<float> valores((size_t)n * n * 4);

  for (int conjunto = 0; conjunto < 2; conjunto++) {
    std::vector<float> px, py;
    px.reserve(n * n);
    py.reserve(n * n);
    uint32_t estado = semilla + conjunto * 7919u;

    auto rnd = [&]() {
      estado ^= estado << 13;
      estado ^= estado >> 17;
      estado ^= estado << 5;
      return (estado >> 8) * (1.0f / 16777216.0f);
    };

    px.push_back(rnd());
    py.push_back(rnd());

    for (int i = 1; i < n * n; i++) {
      float mejor_x = 0, mejor_y = 0, mejor_d = -1.0f;
      for (int c = 0; c < candidatos; c++) {
        float cx = rnd(), cy = rnd();
        float dmin = 1e9f;
        for (size_t k = 0; k < px.size(); k++) {
          float dx = std::fabs(cx - px[k]);
          float dy = std::fabs(cy - py[k]);
          if (dx > 0.5f) dx = 1.0f - dx;
          if (dy > 0.5f) dy = 1.0f - dy;
          float d = dx * dx + dy * dy;
          if (d < dmin) dmin = d;
        }
        if (dmin > mejor_d) { mejor_d = dmin; mejor_x = cx; mejor_y = cy; }
      }
      px.push_back(mejor_x);
      py.push_back(mejor_y);
    }

    // cada texel toma el punto blue noise mas cercano (Voronoi): asi no
    // quedan huecos cuando dos puntos caen en el mismo texel
    //
    // Se guarda el RANGO del punto (su posicion en el orden de insercion), no
    // sus coordenadas. Guardar (px,py) hacia que la tabla fuera una rampa 2D
    // suave: el jitter quedaba como funcion continua del pixel y eso metia
    // rayas diagonales en la imagen. Con el rango, el campo umbralizado en k
    // devuelve los primeros k puntos, que son justamente un conjunto blue
    // noise progresivo: histograma uniforme y vecinos decorrelacionados.
    const float inv_rango = (n * n > 1) ? 1.0f / float(n * n - 1) : 0.0f;
    for (int ty = 0; ty < n; ty++) {
      for (int tx = 0; tx < n; tx++) {
        float cx = (tx + 0.5f) / n, cy = (ty + 0.5f) / n;
        int mejor = 0;
        float dmin = 1e9f;
        for (int i = 0; i < n * n; i++) {
          float dx = std::fabs(cx - px[i]);
          float dy = std::fabs(cy - py[i]);
          if (dx > 0.5f) dx = 1.0f - dx;
          if (dy > 0.5f) dy = 1.0f - dy;
          float d = dx * dx + dy * dy;
          if (d < dmin) { dmin = d; mejor = i; }
        }
        // La segunda coordenada es un hash del rango: independiente del
        // primero y de alta frecuencia (antes era la y del punto, que volvia
        // a ser una rampa).
        uint32_t h = (uint32_t)mejor * 2654435761u;
        h ^= h >> 15; h *= 2246822519u; h ^= h >> 13;
        valores[((size_t)ty * n + tx) * 4 + conjunto * 2] = float(mejor) * inv_rango;
        valores[((size_t)ty * n + tx) * 4 + conjunto * 2 + 1] = float(h >> 24) * (1.0f / 255.0f);
      }
    }
  }
  for (size_t i = 0; i < valores.size(); i++)
    out[i] = (uint8_t)std::lround(std::min(1.0f, std::max(0.0f, valores[i])) * 255.0f);
  return out;
}

// ---------------------------------------------------------------- Vulkan util
#define VK_CHECK(x)                                                                     \
  do {                                                                                  \
    VkResult _r = (x);                                                                   \
    if (_r != VK_SUCCESS) {                                                              \
      std::printf("Vulkan fallo %d en %s:%d\n", (int)_r, __FILE__, __LINE__);            \
      return false;                                                                      \
    }                                                                                    \
  } while (0)

struct Buffer {
  VkBuffer buf = VK_NULL_HANDLE;
  VkDeviceMemory mem = VK_NULL_HANDLE;
  void *map = nullptr;
  VkDeviceSize size = 0;
};

struct VkCtx {
  VkInstance inst = VK_NULL_HANDLE;
  VkPhysicalDevice phys = VK_NULL_HANDLE;
  VkDevice dev = VK_NULL_HANDLE;
  VkQueue cola = VK_NULL_HANDLE;
  uint32_t familia = 0;
  VkCommandPool pool = VK_NULL_HANDLE;
  VkDescriptorPool dpool = VK_NULL_HANDLE;
  VkDescriptorSetLayout dlayout = VK_NULL_HANDLE;
  VkDescriptorSet dset = VK_NULL_HANDLE;
  VkPipelineLayout playout = VK_NULL_HANDLE;
  VkPipeline pipeline = VK_NULL_HANDLE;
  VkImage img_blue = VK_NULL_HANDLE;
  VkDeviceMemory mem_blue = VK_NULL_HANDLE;
  VkImageView view_blue = VK_NULL_HANDLE;
  VkSampler sampler = VK_NULL_HANDLE;
  VkSampler sampler_tex = VK_NULL_HANDLE;
  std::vector<Buffer> buffers;
};


// Sube un buffer de escena a VRAM. Los SSBO de geometria/BVH/texturas se crean
// HOST_VISIBLE y el shader los leia por PCIe en cada rayo; con DEVICE_LOCAL se
// leen a ancho de banda de GDDR. El staging es temporal.
static bool mover_a_vram(VkCtx &c, Buffer &b) {
  if (!b.buf || b.size == 0) return true;

  VkBufferCreateInfo ci{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
  ci.size = b.size;
  ci.usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT;
  ci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
  VkBuffer dst = VK_NULL_HANDLE;
  if (vkCreateBuffer(c.dev, &ci, nullptr, &dst) != VK_SUCCESS) return false;

  VkMemoryRequirements req;
  vkGetBufferMemoryRequirements(c.dev, dst, &req);
  VkPhysicalDeviceMemoryProperties props;
  vkGetPhysicalDeviceMemoryProperties(c.phys, &props);
  uint32_t tipo = UINT32_MAX;
  for (uint32_t i = 0; i < props.memoryTypeCount; i++) {
    if ((req.memoryTypeBits & (1u << i)) &&
        (props.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) {
      tipo = i;
      break;
    }
  }
  if (tipo == UINT32_MAX) { vkDestroyBuffer(c.dev, dst, nullptr); return false; }

  VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
  ai.allocationSize = req.size;
  ai.memoryTypeIndex = tipo;
  VkDeviceMemory mem = VK_NULL_HANDLE;
  if (vkAllocateMemory(c.dev, &ai, nullptr, &mem) != VK_SUCCESS) {
    vkDestroyBuffer(c.dev, dst, nullptr);
    return false;
  }
  vkBindBufferMemory(c.dev, dst, mem, 0);

  // staging con los datos que ya estan mapeados
  VkBufferCreateInfo si{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
  si.size = b.size;
  si.usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT;
  si.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
  VkBuffer stg = VK_NULL_HANDLE;
  vkCreateBuffer(c.dev, &si, nullptr, &stg);
  VkMemoryRequirements rq2;
  vkGetBufferMemoryRequirements(c.dev, stg, &rq2);
  uint32_t t2 = UINT32_MAX;
  for (uint32_t i = 0; i < props.memoryTypeCount; i++) {
    if ((rq2.memoryTypeBits & (1u << i)) &&
        (props.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) &&
        (props.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT)) {
      t2 = i;
      break;
    }
  }
  VkMemoryAllocateInfo ai2{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
  ai2.allocationSize = rq2.size;
  ai2.memoryTypeIndex = t2;
  VkDeviceMemory mem2 = VK_NULL_HANDLE;
  vkAllocateMemory(c.dev, &ai2, nullptr, &mem2);
  vkBindBufferMemory(c.dev, stg, mem2, 0);
  void *m2 = nullptr;
  vkMapMemory(c.dev, mem2, 0, b.size, 0, &m2);
  std::memcpy(m2, b.map, (size_t)b.size);
  vkUnmapMemory(c.dev, mem2);

  VkCommandBufferAllocateInfo cbai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
  cbai.commandPool = c.pool;
  cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
  cbai.commandBufferCount = 1;
  VkCommandBuffer cb = VK_NULL_HANDLE;
  vkAllocateCommandBuffers(c.dev, &cbai, &cb);
  VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
  bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
  vkBeginCommandBuffer(cb, &bi);
  VkBufferCopy copia{0, 0, b.size};
  vkCmdCopyBuffer(cb, stg, dst, 1, &copia);
  vkEndCommandBuffer(cb);
  VkSubmitInfo sub{VK_STRUCTURE_TYPE_SUBMIT_INFO};
  sub.commandBufferCount = 1;
  sub.pCommandBuffers = &cb;
  vkQueueSubmit(c.cola, 1, &sub, VK_NULL_HANDLE);
  vkQueueWaitIdle(c.cola);
  vkFreeCommandBuffers(c.dev, c.pool, 1, &cb);

  vkDestroyBuffer(c.dev, stg, nullptr);
  vkFreeMemory(c.dev, mem2, nullptr);
  vkUnmapMemory(c.dev, b.mem);
  vkDestroyBuffer(c.dev, b.buf, nullptr);
  vkFreeMemory(c.dev, b.mem, nullptr);

  b.buf = dst;
  b.mem = mem;
  b.map = nullptr;
  return true;
}

static bool crear_buffer(VkCtx &c, VkDeviceSize tam, VkBufferUsageFlags uso, Buffer &b) {
  b.size = tam;
  VkBufferCreateInfo ci{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
  ci.size = tam;
  ci.usage = uso;
  ci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
  VK_CHECK(vkCreateBuffer(c.dev, &ci, nullptr, &b.buf));

  VkMemoryRequirements req;
  vkGetBufferMemoryRequirements(c.dev, b.buf, &req);
  VkPhysicalDeviceMemoryProperties props;
  vkGetPhysicalDeviceMemoryProperties(c.phys, &props);

  uint32_t tipo = 0;
  VkMemoryPropertyFlags deseadas = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
  for (uint32_t i = 0; i < props.memoryTypeCount; i++) {
    if ((req.memoryTypeBits & (1u << i)) &&
        (props.memoryTypes[i].propertyFlags & deseadas) == deseadas) { tipo = i; break; }
  }

  VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
  ai.allocationSize = req.size;
  ai.memoryTypeIndex = tipo;
  VK_CHECK(vkAllocateMemory(c.dev, &ai, nullptr, &b.mem));
  VK_CHECK(vkBindBufferMemory(c.dev, b.buf, b.mem, 0));
  VK_CHECK(vkMapMemory(c.dev, b.mem, 0, tam, 0, &b.map));
  std::memset(b.map, 0, (size_t)tam);
  return true;
}

// ---------------------------------------------------------------- texturas
// Cada textura vive en una capa de una VkImage array, agrupadas por (w,h,tipo):
// todas las capas de una imagen comparten tamaño y formato. Del SSBO queda solo
// la metadata (w, h, capa, bucket). Ventajas contra el muestreo manual: filtrado
// bilineal y anisotropico del hardware, conversion sRGB gratis y mipmaps (LOD
// calculado en el shader con el jacobiano UV<->mundo).
static const int MAX_TEX_BUCKETS = 8;

struct BucketTex {
  int w = 0, h = 0, tipo = 0, mips = 1, capas = 0;   // tipo: 0 color sRGB, 1 dato lineal
  VkImage img = VK_NULL_HANDLE;
  VkDeviceMemory mem = VK_NULL_HANDLE;
  VkImageView view = VK_NULL_HANDLE;
  std::vector<uint32_t> datos;      // todas las capas y niveles, contiguos
  std::vector<VkDeviceSize> desp;   // offset de cada (capa, nivel)
};

static float srgb_lin[256];
static bool srgb_lin_lista = false;

static void preparar_tabla_srgb() {
  if (srgb_lin_lista) return;
  for (int i = 0; i < 256; i++) {
    float c = (float)i / 255.0f;
    srgb_lin[i] = (c <= 0.04045f) ? c / 12.92f : std::pow((c + 0.055f) / 1.055f, 2.4f);
  }
  srgb_lin_lista = true;
}

static uint8_t lineal_srgb8(float v) {
  v = std::min(1.0f, std::max(0.0f, v));
  float c = (v <= 0.0031308f) ? v * 12.92f : 1.055f * std::pow(v, 1.0f / 2.4f) - 0.055f;
  return (uint8_t)std::min(255.0f, std::max(0.0f, c * 255.0f + 0.5f));
}

// Cadena de mips con box filter. Las texturas de color se promedian en LINEAL:
// promediar los bytes sRGB oscurece los bordes y deja bandas en las sombras.
// Las de dato (normal/rough/metal) se filtran tal cual, sin curva.
static void generar_mips(const uint32_t *src, int w, int h, bool srgb,
                         std::vector<std::vector<uint32_t>> &niveles) {
  niveles.clear();
  niveles.emplace_back(src, src + (size_t)w * h);
  if (srgb) preparar_tabla_srgb();
  int aw = w, ah = h;
  while (aw > 1 || ah > 1) {
    int nw = std::max(1, aw / 2), nh = std::max(1, ah / 2);
    const std::vector<uint32_t> &ant = niveles.back();
    std::vector<uint32_t> sig((size_t)nw * nh);
    for (int y = 0; y < nh; y++) {
      int y0 = (int)((int64_t)y * ah / nh);
      int y1 = std::max(y0 + 1, (int)((int64_t)(y + 1) * ah / nh));
      for (int x = 0; x < nw; x++) {
        int x0 = (int)((int64_t)x * aw / nw);
        int x1 = std::max(x0 + 1, (int)((int64_t)(x + 1) * aw / nw));
        float r = 0, g = 0, b = 0;
        int n = 0;
        for (int yy = y0; yy < y1; yy++) {
          for (int xx = x0; xx < x1; xx++) {
            uint32_t p = ant[(size_t)yy * aw + xx];
            if (srgb) {
              r += srgb_lin[p & 255u];
              g += srgb_lin[(p >> 8) & 255u];
              b += srgb_lin[(p >> 16) & 255u];
            } else {
              r += (float)(p & 255u);
              g += (float)((p >> 8) & 255u);
              b += (float)((p >> 16) & 255u);
            }
            n++;
          }
        }
        float inv = 1.0f / (float)std::max(1, n);
        uint32_t q;
        if (srgb) {
          q = (uint32_t)lineal_srgb8(r * inv) | ((uint32_t)lineal_srgb8(g * inv) << 8) |
              ((uint32_t)lineal_srgb8(b * inv) << 16) | (255u << 24);
        } else {
          q = (uint32_t)std::min(255.0f, r * inv + 0.5f) |
              ((uint32_t)std::min(255.0f, g * inv + 0.5f) << 8) |
              ((uint32_t)std::min(255.0f, b * inv + 0.5f) << 16) | (255u << 24);
        }
        sig[(size_t)y * nw + x] = q;
      }
    }
    niveles.push_back(std::move(sig));
    aw = nw;
    ah = nh;
  }
}

// Medio float (IEEE 754 binary16) <-> float, para las texturas HDR (BTR9).
static float medio_a_float(uint16_t h) {
  uint32_t signo = (uint32_t)(h & 0x8000u) << 16;
  uint32_t expo = (h >> 10) & 0x1Fu;
  uint32_t mant = h & 0x3FFu;
  uint32_t bits;
  if (expo == 0) {
    if (mant == 0) {
      bits = signo;
    } else {                       // subnormal: se normaliza a mano
      float v = (float)mant / 1024.0f;
      v *= std::ldexp(1.0f, -14);
      return (h & 0x8000u) ? -v : v;
    }
  } else if (expo == 31) {         // inf / nan
    bits = signo | 0x7F800000u | (mant << 13);
  } else {
    bits = signo | ((expo - 15 + 127) << 23) | (mant << 13);
  }
  float r;
  std::memcpy(&r, &bits, 4);
  return r;
}

static uint16_t float_a_medio(float v) {
  uint32_t bits;
  std::memcpy(&bits, &v, 4);
  uint16_t signo = (uint16_t)((bits >> 16) & 0x8000u);
  int expo = (int)((bits >> 23) & 0xFFu) - 127 + 15;
  uint32_t mant = bits & 0x7FFFFFu;
  if (((bits >> 23) & 0xFFu) == 0xFFu) return (uint16_t)(signo | 0x7C00u);   // inf/nan
  if (expo >= 31) return (uint16_t)(signo | 0x7BFFu);                        // saturado
  if (expo <= 0) {
    if (expo < -10) return signo;                                            // ~0
    mant |= 0x800000u;
    int desp = 14 - expo;
    uint32_t m = mant >> desp;
    if ((mant >> (desp - 1)) & 1u) m++;                                      // redondeo
    return (uint16_t)(signo | m);
  }
  uint32_t m = mant >> 13;
  if (mant & 0x1000u) m++;                                                   // redondeo
  return (uint16_t)(signo | ((uint32_t)expo << 10) | (m & 0x3FFu));
}

// Mips de una textura HDR: mismo box filter, pero en float y sin curva ni
// clamp (ese es justo el punto: conservar valores >1).
static void generar_mips_hdr(const uint16_t *src, int w, int h,
                             std::vector<std::vector<uint32_t>> &niveles) {
  niveles.clear();
  std::vector<float> ant((size_t)w * h * 4);
  for (size_t k = 0; k < (size_t)w * h * 4; k++) ant[k] = medio_a_float(src[k]);
  auto empaquetar = [](const std::vector<float> &v) {
    std::vector<uint32_t> out(v.size() / 2);
    for (size_t k = 0; k < v.size(); k += 2)
      out[k / 2] = (uint32_t)float_a_medio(v[k]) | ((uint32_t)float_a_medio(v[k + 1]) << 16);
    return out;
  };
  niveles.push_back(empaquetar(ant));
  int aw = w, ah = h;
  while (aw > 1 || ah > 1) {
    int nw = std::max(1, aw / 2), nh = std::max(1, ah / 2);
    std::vector<float> sig((size_t)nw * nh * 4, 0.0f);
    for (int y = 0; y < nh; y++) {
      int y0 = (int)((int64_t)y * ah / nh);
      int y1 = std::max(y0 + 1, (int)((int64_t)(y + 1) * ah / nh));
      for (int x = 0; x < nw; x++) {
        int x0 = (int)((int64_t)x * aw / nw);
        int x1 = std::max(x0 + 1, (int)((int64_t)(x + 1) * aw / nw));
        float acc[4] = {0, 0, 0, 0};
        int n = 0;
        for (int yy = y0; yy < y1; yy++)
          for (int xx = x0; xx < x1; xx++, n++)
            for (int c = 0; c < 4; c++) acc[c] += ant[((size_t)yy * aw + xx) * 4 + c];
        float inv = 1.0f / (float)std::max(1, n);
        for (int c = 0; c < 4; c++) sig[((size_t)y * nw + x) * 4 + c] = acc[c] * inv;
      }
    }
    niveles.push_back(empaquetar(sig));
    ant.swap(sig);
    aw = nw;
    ah = nh;
  }
}

// Bilineal simple sobre bytes codificados: solo para el caso raro de que una
// escena tenga mas de MAX_TEX_BUCKETS tamaños distintos.
static void remuestrear(const uint32_t *src, int sw, int sh, uint32_t *dst, int dw, int dh) {
  for (int y = 0; y < dh; y++) {
    float fy = ((float)y + 0.5f) * (float)sh / (float)dh - 0.5f;
    int y0 = (int)std::floor(fy);
    float ty = fy - y0;
    int ya = std::min(sh - 1, std::max(0, y0)), yb = std::min(sh - 1, std::max(0, y0 + 1));
    for (int x = 0; x < dw; x++) {
      float fx = ((float)x + 0.5f) * (float)sw / (float)dw - 0.5f;
      int x0 = (int)std::floor(fx);
      float tx = fx - x0;
      int xa = std::min(sw - 1, std::max(0, x0)), xb = std::min(sw - 1, std::max(0, x0 + 1));
      uint32_t p00 = src[(size_t)ya * sw + xa], p10 = src[(size_t)ya * sw + xb];
      uint32_t p01 = src[(size_t)yb * sw + xa], p11 = src[(size_t)yb * sw + xb];
      uint32_t q = 0;
      for (int k = 0; k < 3; k++) {
        float a = (float)((p00 >> (k * 8)) & 255u), b = (float)((p10 >> (k * 8)) & 255u);
        float c = (float)((p01 >> (k * 8)) & 255u), d = (float)((p11 >> (k * 8)) & 255u);
        float v = (a * (1 - tx) + b * tx) * (1 - ty) + (c * (1 - tx) + d * tx) * ty;
        q |= (uint32_t)std::min(255.0f, std::max(0.0f, v + 0.5f)) << (k * 8);
      }
      dst[(size_t)y * dw + x] = q | (255u << 24);
    }
  }
}

static bool crear_blanca(VkCtx &c, VkImageView &vista) {
  // 1x1 blanca para los bindings de textura que la escena no usa
  std::vector<uint32_t> pix{0xFFFFFFFFu};
  std::vector<std::vector<uint32_t>> niveles;
  generar_mips(pix.data(), 1, 1, false, niveles);
  VkImageCreateInfo ci{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
  ci.imageType = VK_IMAGE_TYPE_2D;
  ci.format = VK_FORMAT_R8G8B8A8_UNORM;
  ci.extent = {1, 1, 1};
  ci.mipLevels = 1;
  ci.arrayLayers = 1;
  ci.samples = VK_SAMPLE_COUNT_1_BIT;
  ci.tiling = VK_IMAGE_TILING_OPTIMAL;
  ci.usage = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT;
  ci.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
  VkImage img = VK_NULL_HANDLE;
  VK_CHECK(vkCreateImage(c.dev, &ci, nullptr, &img));
  VkMemoryRequirements req;
  vkGetImageMemoryRequirements(c.dev, img, &req);
  VkPhysicalDeviceMemoryProperties props;
  vkGetPhysicalDeviceMemoryProperties(c.phys, &props);
  uint32_t tipo = 0;
  for (uint32_t i = 0; i < props.memoryTypeCount; i++)
    if ((req.memoryTypeBits & (1u << i)) &&
        (props.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) { tipo = i; break; }
  VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
  ai.allocationSize = req.size;
  ai.memoryTypeIndex = tipo;
  VkDeviceMemory mem = VK_NULL_HANDLE;
  VK_CHECK(vkAllocateMemory(c.dev, &ai, nullptr, &mem));
  VK_CHECK(vkBindImageMemory(c.dev, img, mem, 0));

  Buffer stg;
  crear_buffer(c, 4, VK_BUFFER_USAGE_TRANSFER_SRC_BIT, stg);
  std::memcpy(stg.map, pix.data(), 4);
  VkCommandBufferAllocateInfo cbai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
  cbai.commandPool = c.pool;
  cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
  cbai.commandBufferCount = 1;
  VkCommandBuffer cb = VK_NULL_HANDLE;
  VK_CHECK(vkAllocateCommandBuffers(c.dev, &cbai, &cb));
  VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
  bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
  vkBeginCommandBuffer(cb, &bi);
  VkImageMemoryBarrier b{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
  b.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED;
  b.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
  b.srcQueueFamilyIndex = b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
  b.image = img;
  b.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
  b.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
  vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                       0, 0, nullptr, 0, nullptr, 1, &b);
  VkBufferImageCopy copia{};
  copia.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
  copia.imageExtent = {1, 1, 1};
  vkCmdCopyBufferToImage(cb, stg.buf, img, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &copia);
  b.oldLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
  b.newLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
  b.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
  b.dstAccessMask = VK_ACCESS_SHADER_READ_BIT;
  vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                       0, 0, nullptr, 0, nullptr, 1, &b);
  vkEndCommandBuffer(cb);
  VkSubmitInfo sub{VK_STRUCTURE_TYPE_SUBMIT_INFO};
  sub.commandBufferCount = 1;
  sub.pCommandBuffers = &cb;
  vkQueueSubmit(c.cola, 1, &sub, VK_NULL_HANDLE);
  vkQueueWaitIdle(c.cola);
  vkFreeCommandBuffers(c.dev, c.pool, 1, &cb);
  vkDestroyBuffer(c.dev, stg.buf, nullptr);
  vkFreeMemory(c.dev, stg.mem, nullptr);

  VkImageViewCreateInfo vci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
  vci.image = img;
  vci.viewType = VK_IMAGE_VIEW_TYPE_2D;
  vci.format = VK_FORMAT_R8G8B8A8_UNORM;
  vci.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
  VK_CHECK(vkCreateImageView(c.dev, &vci, nullptr, &vista));
  return true;
}

// Sube las texturas de la escena a VkImage con cadena de mips. Devuelve, por
// textura, el bucket y la capa donde quedo (la metadata que lee el shader).
static bool crear_texturas_vk(VkCtx &c, Scene &s, std::vector<BucketTex> &buckets,
                              std::vector<int> &bucket_de, std::vector<int> &capa_de) {
  const int nt = (int)s.tex_metas.size();
  bucket_de.assign(nt, -1);
  capa_de.assign(nt, 0);
  bool con_mips = true;
  if (const char *e = std::getenv("BTR_TEX_MIP")) con_mips = std::atoi(e) != 0;

  // sampler compartido: trilineal, anisotropico si la GPU lo soporta. Se crea
  // siempre (aunque la escena no tenga texturas) para que los bindings 14..21
  // tengan un sampler valido.
  VkPhysicalDeviceFeatures f{};
  vkGetPhysicalDeviceFeatures(c.phys, &f);
  VkPhysicalDeviceProperties pr{};
  vkGetPhysicalDeviceProperties(c.phys, &pr);
  // Validacion de arranque: el shader declara 14 SSBO y 8 samplers por stage.
  // Si la GPU no llega, el fallo tiene que ser un mensaje claro y no un error
  // opaco del driver al crear el descriptor set.
  // Ojo: en esta Mesa (anv, UHD 620) esos dos campos llegan con un valor raro
  // (0x0C000000 y 0x18000000). El limite real que importa es que el descriptor
  // set se cree, y eso se comprueba mas abajo; aqui solo se avisa si la GPU
  // declara abiertamente menos de lo que el shader pide.
  const uint32_t kSSBO = 14, kSamplers = 8;
  std::fprintf(stderr, "[vk] %s | SSBO/stage %u (necesita %u) | samplers/stage %u (necesita %u)"
               " | img2D %u | storageRange %llu\n",
               pr.deviceName, pr.limits.maxPerStageDescriptorStorageBuffers, kSSBO,
               pr.limits.maxPerStageDescriptorSamplers, kSamplers,
               pr.limits.maxImageDimension2D,
               (unsigned long long)pr.limits.maxStorageBufferRange);
  if (pr.limits.maxPerStageDescriptorStorageBuffers < kSSBO ||
      pr.limits.maxPerStageDescriptorSamplers < kSamplers) {
    std::fprintf(stderr,
                 "GPU no soportada: el motor necesita %u SSBO y %u samplers por stage.\n",
                 kSSBO, kSamplers);
    return false;
  }
  VkSamplerCreateInfo sci{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
  sci.magFilter = VK_FILTER_LINEAR;
  sci.minFilter = VK_FILTER_LINEAR;
  sci.mipmapMode = VK_SAMPLER_MIPMAP_MODE_LINEAR;
  sci.addressModeU = VK_SAMPLER_ADDRESS_MODE_REPEAT;
  sci.addressModeV = VK_SAMPLER_ADDRESS_MODE_REPEAT;
  sci.addressModeW = VK_SAMPLER_ADDRESS_MODE_REPEAT;
  sci.minLod = 0.0f;
  sci.maxLod = VK_LOD_CLAMP_NONE;
  if (f.samplerAnisotropy && !std::getenv("BTR_TEX_ANISO_OFF")) {
    sci.anisotropyEnable = VK_TRUE;
    sci.maxAnisotropy = std::min(16.0f, pr.limits.maxSamplerAnisotropy);
  }
  VK_CHECK(vkCreateSampler(c.dev, &sci, nullptr, &c.sampler_tex));
  std::fprintf(stderr, "[tex] sampler: anisotropia %s (max %.0f) trilineal\n",
               f.samplerAnisotropy ? "si" : "NO", pr.limits.maxSamplerAnisotropy);

  for (int i = 0; i < nt; i++) {
    const TexMeta &m = s.tex_metas[i];
    if (m.w <= 0 || m.h <= 0) continue;
    if (m.tipo == 2 ? s.tex_data16.empty() : s.tex_data.empty()) continue;
    for (size_t k = 0; k < buckets.size(); k++)
      if (buckets[k].w == m.w && buckets[k].h == m.h && buckets[k].tipo == m.tipo) {
        bucket_de[i] = (int)k;
        break;
      }
    if (bucket_de[i] >= 0) continue;
    if ((int)buckets.size() < MAX_TEX_BUCKETS) {
      BucketTex nb;
      nb.w = m.w; nb.h = m.h; nb.tipo = m.tipo;
      nb.mips = con_mips ? (int)std::floor(std::log2((double)std::max(m.w, m.h))) + 1 : 1;
      if (nb.mips < 1) nb.mips = 1;
      if (nb.mips > 16) nb.mips = 16;
      buckets.push_back(nb);
      bucket_de[i] = (int)buckets.size() - 1;
    } else {
      int mejor = -1;
      size_t area = 0;
      for (size_t k = 0; k < buckets.size(); k++)
        if (buckets[k].tipo == m.tipo && (size_t)buckets[k].w * buckets[k].h > area) {
          area = (size_t)buckets[k].w * buckets[k].h;
          mejor = (int)k;
        }
      if (mejor >= 0) {
        bucket_de[i] = mejor;
        std::fprintf(stderr, "[tex] aviso: %d tamaños distintos (>%d), textura %d reescalada a %dx%d\n",
                     (int)buckets.size() + 1, MAX_TEX_BUCKETS, i, buckets[mejor].w, buckets[mejor].h);
      }
    }
  }

  // capas + cadena de mips de cada textura
  for (int i = 0; i < nt; i++) {
    int bi = bucket_de[i];
    if (bi < 0) continue;
    BucketTex &bk = buckets[bi];
    const TexMeta &m = s.tex_metas[i];
    bool hdr = (m.tipo == 2);
    const uint32_t *pix = (const uint32_t *)(s.tex_data.data() + m.offset);
    const uint16_t *pix16 = s.tex_data16.data() + m.offset;
    std::vector<uint32_t> reesc;
    if (!hdr && (m.w != bk.w || m.h != bk.h)) {
      reesc.resize((size_t)bk.w * bk.h);
      remuestrear(pix, m.w, m.h, reesc.data(), bk.w, bk.h);
      pix = reesc.data();
    }
    int capa = 0;
    std::vector<std::vector<uint32_t>> niveles;
    if (hdr) {
      if (m.w != bk.w || m.h != bk.h) {
        std::fprintf(stderr, "[tex] aviso: textura HDR %d de %dx%d no cabe en el bucket %dx%d, se omite\n",
                     i, m.w, m.h, bk.w, bk.h);
        capa_de[i] = -1;
        continue;
      }
      capa = bk.capas++;
      capa_de[i] = capa;
      generar_mips_hdr(pix16, bk.w, bk.h, niveles);
    } else {
      capa = bk.capas++;
      capa_de[i] = capa;
      generar_mips(pix, bk.w, bk.h, bk.tipo == 0, niveles);
    }
    if (std::getenv("BTR_TEX_DUMP") && i == 0 && !hdr) {
      for (size_t l = 0; l < niveles.size(); l++) {
        int lw = std::max(1, bk.w >> l), lh = std::max(1, bk.h >> l);
        char ruta[256];
        std::snprintf(ruta, sizeof(ruta), "/tmp/mip_tex0_%02zu.ppm", l);
        FILE *o = std::fopen(ruta, "wb");
        if (o) {
          std::fprintf(o, "P6\n%d %d\n255\n", lw, lh);
          for (int k = 0; k < lw * lh; k++) {
            uint32_t p = niveles[l][k];
            unsigned char c[3] = {(unsigned char)(p & 255u), (unsigned char)((p >> 8) & 255u),
                                  (unsigned char)((p >> 16) & 255u)};
            std::fwrite(c, 1, 3, o);
          }
          std::fclose(o);
        }
      }
      std::fprintf(stderr, "[tex] dump: %zu niveles de la textura 0 en /tmp/mip_tex0_*.ppm\n",
                   niveles.size());
    }
    if ((int)niveles.size() > bk.mips) niveles.resize(bk.mips);
    for (size_t l = 0; l < niveles.size(); l++) {
      bk.desp.push_back((VkDeviceSize)bk.datos.size() * 4);
      bk.datos.insert(bk.datos.end(), niveles[l].begin(), niveles[l].end());
    }
  }

  if (buckets.empty()) return true;

  VkCommandBufferAllocateInfo cbai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
  cbai.commandPool = c.pool;
  cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
  cbai.commandBufferCount = 1;
  VkCommandBuffer cb = VK_NULL_HANDLE;
  VK_CHECK(vkAllocateCommandBuffers(c.dev, &cbai, &cb));
  VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
  bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
  vkBeginCommandBuffer(cb, &bi);

  VkPhysicalDeviceMemoryProperties props;
  vkGetPhysicalDeviceMemoryProperties(c.phys, &props);
  std::vector<Buffer> staging;
  for (auto &bk : buckets) {
    if (bk.capas == 0) continue;
    VkImageCreateInfo ci{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
    ci.imageType = VK_IMAGE_TYPE_2D;
    ci.format = (bk.tipo == 2) ? VK_FORMAT_R16G16B16A16_SFLOAT
                               : (bk.tipo == 0 ? VK_FORMAT_R8G8B8A8_SRGB : VK_FORMAT_R8G8B8A8_UNORM);
    ci.extent = {(uint32_t)bk.w, (uint32_t)bk.h, 1};
    ci.mipLevels = (uint32_t)bk.mips;
    ci.arrayLayers = (uint32_t)bk.capas;
    ci.samples = VK_SAMPLE_COUNT_1_BIT;
    ci.tiling = VK_IMAGE_TILING_OPTIMAL;
    ci.usage = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT;
    ci.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    VK_CHECK(vkCreateImage(c.dev, &ci, nullptr, &bk.img));

    VkMemoryRequirements req;
    vkGetImageMemoryRequirements(c.dev, bk.img, &req);
    uint32_t tipo = UINT32_MAX;
    for (uint32_t i = 0; i < props.memoryTypeCount; i++)
      if ((req.memoryTypeBits & (1u << i)) &&
          (props.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) { tipo = i; break; }
    VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
    ai.allocationSize = req.size;
    ai.memoryTypeIndex = tipo;
    VK_CHECK(vkAllocateMemory(c.dev, &ai, nullptr, &bk.mem));
    VK_CHECK(vkBindImageMemory(c.dev, bk.img, bk.mem, 0));

    Buffer stg;
    crear_buffer(c, (VkDeviceSize)bk.datos.size() * 4, VK_BUFFER_USAGE_TRANSFER_SRC_BIT, stg);
    std::memcpy(stg.map, bk.datos.data(), (size_t)bk.datos.size() * 4);
    staging.push_back(stg);

    VkImageMemoryBarrier b{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
    b.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    b.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
    b.srcQueueFamilyIndex = b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.image = bk.img;
    b.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, (uint32_t)bk.mips, 0, (uint32_t)bk.capas};
    b.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
    vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                         0, 0, nullptr, 0, nullptr, 1, &b);

    for (int capa = 0; capa < bk.capas; capa++) {
      for (int l = 0; l < bk.mips; l++) {
        size_t di = (size_t)capa * bk.mips + l;
        if (di >= bk.desp.size()) break;   // cadena mas corta que lo declarado
        VkBufferImageCopy copia{};
        copia.bufferOffset = bk.desp[di];
        copia.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, (uint32_t)l, (uint32_t)capa, 1};
        copia.imageExtent = {(uint32_t)std::max(1, bk.w >> l), (uint32_t)std::max(1, bk.h >> l), 1};
        vkCmdCopyBufferToImage(cb, stg.buf, bk.img,
                               VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &copia);
      }
    }

    b.oldLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
    b.newLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    b.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
    b.dstAccessMask = VK_ACCESS_SHADER_READ_BIT;
    vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                         0, 0, nullptr, 0, nullptr, 1, &b);

    VkImageViewCreateInfo vci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
    vci.image = bk.img;
    vci.viewType = VK_IMAGE_VIEW_TYPE_2D_ARRAY;
    vci.format = ci.format;
    vci.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, (uint32_t)bk.mips, 0, (uint32_t)bk.capas};
    VK_CHECK(vkCreateImageView(c.dev, &vci, nullptr, &bk.view));

    std::fprintf(stderr, "[tex] bucket %dx%d tipo %d: %d capas, %d mips\n",
                 bk.w, bk.h, bk.tipo, bk.capas, bk.mips);
  }

  vkEndCommandBuffer(cb);
  VkSubmitInfo sub{VK_STRUCTURE_TYPE_SUBMIT_INFO};
  sub.commandBufferCount = 1;
  sub.pCommandBuffers = &cb;
  vkQueueSubmit(c.cola, 1, &sub, VK_NULL_HANDLE);
  vkQueueWaitIdle(c.cola);
  vkFreeCommandBuffers(c.dev, c.pool, 1, &cb);
  for (auto &st : staging) {
    vkDestroyBuffer(c.dev, st.buf, nullptr);
    vkFreeMemory(c.dev, st.mem, nullptr);
  }
  // liberar la copia en RAM de los pixeles: ya estan en las VkImage
  for (auto &bk : buckets) {
    std::vector<uint32_t>().swap(bk.datos);
    std::vector<VkDeviceSize>().swap(bk.desp);
  }
  std::vector<float>().swap(s.tex_data);
  return true;
}

static bool crear_imagen_blue(VkCtx &c, const std::vector<uint8_t> &datos, int n) {
  VkImageCreateInfo ci{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
  ci.imageType = VK_IMAGE_TYPE_2D;
  ci.format = VK_FORMAT_R8G8B8A8_UNORM;
  ci.extent = {(uint32_t)n, (uint32_t)n, 1};
  ci.mipLevels = 1;
  ci.arrayLayers = 1;
  ci.samples = VK_SAMPLE_COUNT_1_BIT;
  ci.tiling = VK_IMAGE_TILING_OPTIMAL;
  ci.usage = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT;
  ci.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
  VK_CHECK(vkCreateImage(c.dev, &ci, nullptr, &c.img_blue));

  VkMemoryRequirements req;
  vkGetImageMemoryRequirements(c.dev, c.img_blue, &req);
  VkPhysicalDeviceMemoryProperties props;
  vkGetPhysicalDeviceMemoryProperties(c.phys, &props);
  uint32_t tipo = 0;
  for (uint32_t i = 0; i < props.memoryTypeCount; i++)
    if ((req.memoryTypeBits & (1u << i)) &&
        (props.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) { tipo = i; break; }

  VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
  ai.allocationSize = req.size;
  ai.memoryTypeIndex = tipo;
  VK_CHECK(vkAllocateMemory(c.dev, &ai, nullptr, &c.mem_blue));
  VK_CHECK(vkBindImageMemory(c.dev, c.img_blue, c.mem_blue, 0));

  Buffer staging;
  if (!crear_buffer(c, datos.size(), VK_BUFFER_USAGE_TRANSFER_SRC_BIT, staging)) return false;
  std::memcpy(staging.map, datos.data(), datos.size());

  VkCommandBufferAllocateInfo cbai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
  cbai.commandPool = c.pool;
  cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
  cbai.commandBufferCount = 1;
  VkCommandBuffer cb;
  VK_CHECK(vkAllocateCommandBuffers(c.dev, &cbai, &cb));
  VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
  bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
  vkBeginCommandBuffer(cb, &bi);

  VkImageMemoryBarrier barr{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
  barr.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED;
  barr.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
  barr.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
  barr.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
  barr.image = c.img_blue;
  barr.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
  barr.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
  vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                       0, 0, nullptr, 0, nullptr, 1, &barr);

  VkBufferImageCopy copia{};
  copia.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
  copia.imageExtent = {(uint32_t)n, (uint32_t)n, 1};
  vkCmdCopyBufferToImage(cb, staging.buf, c.img_blue, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &copia);

  barr.oldLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
  barr.newLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
  barr.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
  barr.dstAccessMask = VK_ACCESS_SHADER_READ_BIT;
  vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                       0, 0, nullptr, 0, nullptr, 1, &barr);
  vkEndCommandBuffer(cb);

  VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
  si.commandBufferCount = 1;
  si.pCommandBuffers = &cb;
  VK_CHECK(vkQueueSubmit(c.cola, 1, &si, VK_NULL_HANDLE));
  VK_CHECK(vkQueueWaitIdle(c.cola));
  vkFreeCommandBuffers(c.dev, c.pool, 1, &cb);

  VkImageViewCreateInfo vci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
  vci.image = c.img_blue;
  vci.viewType = VK_IMAGE_VIEW_TYPE_2D;
  vci.format = VK_FORMAT_R8G8B8A8_UNORM;
  vci.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
  VK_CHECK(vkCreateImageView(c.dev, &vci, nullptr, &c.view_blue));

  VkSamplerCreateInfo sci{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
  sci.magFilter = VK_FILTER_NEAREST;
  sci.minFilter = VK_FILTER_NEAREST;
  sci.addressModeU = VK_SAMPLER_ADDRESS_MODE_REPEAT;
  sci.addressModeV = VK_SAMPLER_ADDRESS_MODE_REPEAT;
  sci.addressModeW = VK_SAMPLER_ADDRESS_MODE_REPEAT;
  VK_CHECK(vkCreateSampler(c.dev, &sci, nullptr, &c.sampler));
  return true;
}

static bool crear_pipeline(VkCtx &c) {
  const int NBUF = 14, NTEX = 8;
  VkDescriptorSetLayoutBinding binds[NBUF + NTEX]{};
  for (int i = 0; i < NBUF; i++) {
    binds[i].binding = i;
    binds[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
    binds[i].descriptorCount = 1;
    binds[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
  }
  // bindings 14..21: una sampler2DArray por bucket de textura
  for (int i = 0; i < NTEX; i++) {
    binds[NBUF + i].binding = NBUF + i;
    binds[NBUF + i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
    binds[NBUF + i].descriptorCount = 1;
    binds[NBUF + i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
  }

  VkDescriptorSetLayoutCreateInfo li{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
  li.bindingCount = NBUF + NTEX;
  li.pBindings = binds;
  VK_CHECK(vkCreateDescriptorSetLayout(c.dev, &li, nullptr, &c.dlayout));

  // El pool tiene que igualar el numero de bindings: si reserva menos,
  // vkUpdateDescriptorSets escribe fuera de lo asignado (UB). En NVIDIA suele
  // pasar, en Intel/AMD o con Validation Layers falla al instante.
  VkDescriptorPoolSize tamanos[2] = {
      {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, NBUF},
      {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, NTEX}};
  VkDescriptorPoolCreateInfo pi{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
  pi.maxSets = 1;
  pi.poolSizeCount = 2;
  pi.pPoolSizes = tamanos;
  VK_CHECK(vkCreateDescriptorPool(c.dev, &pi, nullptr, &c.dpool));

  VkDescriptorSetAllocateInfo ai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
  ai.descriptorPool = c.dpool;
  ai.descriptorSetCount = 1;
  ai.pSetLayouts = &c.dlayout;
  VK_CHECK(vkAllocateDescriptorSets(c.dev, &ai, &c.dset));

  VkPipelineLayoutCreateInfo pli{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
  pli.setLayoutCount = 1;
  pli.pSetLayouts = &c.dlayout;
  VK_CHECK(vkCreatePipelineLayout(c.dev, &pli, nullptr, &c.playout));

  VkShaderModuleCreateInfo smci{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
  smci.codeSize = shader_spv_tam;
  smci.pCode = shader_spv;
  VkShaderModule modulo;
  VK_CHECK(vkCreateShaderModule(c.dev, &smci, nullptr, &modulo));

  VkComputePipelineCreateInfo pci{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
  pci.stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
  pci.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
  pci.stage.module = modulo;
  pci.stage.pName = "main";
  pci.layout = c.playout;
  VK_CHECK(vkCreateComputePipelines(c.dev, VK_NULL_HANDLE, 1, &pci, nullptr, &c.pipeline));
  vkDestroyShaderModule(c.dev, modulo, nullptr);
  return true;
}

static bool iniciar_vulkan(VkCtx &c) {
  VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
  app.pApplicationName = "BlendTrace";
  app.apiVersion = VK_API_VERSION_1_1;
  VkInstanceCreateInfo ici{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
  ici.pApplicationInfo = &app;
  if (vkCreateInstance(&ici, nullptr, &c.inst) != VK_SUCCESS) {
    std::printf("ERROR: no hay Vulkan en este equipo\n");
    return false;
  }

  uint32_t n = 0;
  vkEnumeratePhysicalDevices(c.inst, &n, nullptr);
  if (!n) { std::printf("ERROR: sin dispositivos Vulkan\n"); return false; }
  std::vector<VkPhysicalDevice> devs(n);
  vkEnumeratePhysicalDevices(c.inst, &n, devs.data());

  int elegido = -1, puntaje = -1;
  for (uint32_t i = 0; i < n; i++) {
    VkPhysicalDeviceProperties p{};
    vkGetPhysicalDeviceProperties(devs[i], &p);
    uint32_t qn = 0;
    vkGetPhysicalDeviceQueueFamilyProperties(devs[i], &qn, nullptr);
    std::vector<VkQueueFamilyProperties> q(qn);
    vkGetPhysicalDeviceQueueFamilyProperties(devs[i], &qn, q.data());
    int fam = -1;
    for (uint32_t j = 0; j < qn; j++)
      if (q[j].queueFlags & VK_QUEUE_COMPUTE_BIT) { fam = (int)j; break; }
    if (fam < 0) continue;
    // BTR_DEVICE=<trozo del nombre> fuerza un dispositivo (util cuando el
    // driver de la iGPU se queda colgado y hay que seguir con llvmpipe).
    if (const char *pedido = std::getenv("BTR_DEVICE"))
      if (std::strstr(p.deviceName, pedido) == nullptr) continue;
    int pts = p.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU ? 1000
              : p.deviceType == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ? 500 : 100;
    std::printf("  Vulkan: %s\n", p.deviceName);
    if (pts > puntaje) { puntaje = pts; elegido = (int)i; c.familia = (uint32_t)fam; }
  }
  if (elegido < 0) { std::printf("ERROR: ningun dispositivo con compute\n"); return false; }
  c.phys = devs[elegido];

  float prioridad = 1.0f;
  VkDeviceQueueCreateInfo qci{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
  qci.queueFamilyIndex = c.familia;
  qci.queueCount = 1;
  qci.pQueuePriorities = &prioridad;
  VkDeviceCreateInfo dci{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
  dci.queueCreateInfoCount = 1;
  dci.pQueueCreateInfos = &qci;
  // anisotropia de texturas: filtrado a lo largo de la direccion de minificacion
  VkPhysicalDeviceFeatures disp{};
  vkGetPhysicalDeviceFeatures(c.phys, &disp);
  VkPhysicalDeviceFeatures pedidas{};
  pedidas.samplerAnisotropy = disp.samplerAnisotropy;
  dci.pEnabledFeatures = &pedidas;
  VK_CHECK(vkCreateDevice(c.phys, &dci, nullptr, &c.dev));
  vkGetDeviceQueue(c.dev, c.familia, 0, &c.cola);

  VkCommandPoolCreateInfo cpci{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
  cpci.queueFamilyIndex = c.familia;
  cpci.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
  VK_CHECK(vkCreateCommandPool(c.dev, &cpci, nullptr, &c.pool));
  return true;
}

// ---------------------------------------------------------------- render
// Denoiser a-trous en GPU: el mismo filtro que denoise_atrous(), pero en 4
// dispatches con paso 1,2,4,8 y ping-pong entre dos buffers. El host demodula
// antes (dividir por albedo) y remodula despues, igual que la version CPU.
// Ruta de escape: BTR_DENOISE_CPU=1 fuerza la version de CPU.
static bool denoise_gpu(VkCtx &c, Buffer &alb_buf, Buffer &nor_buf,
                        std::vector<float> &ilum, int w, int h, int iters,
                        const std::vector<float> *varianza = nullptr,
                        float peso_var = 1.0f,
                        Buffer *pos_buf = nullptr,
                        float rough_min = 0.0f, float rough_caida = 0.08f) {
  Buffer a, b;
  if (!crear_buffer(c, ilum.size() * sizeof(float), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, a)) return false;
  if (!crear_buffer(c, ilum.size() * sizeof(float), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b)) return false;
  std::memcpy(a.map, ilum.data(), ilum.size() * sizeof(float));
  // sin varianza el shader lee ceros (var buffer obligatorio: el layout tiene 5)
  Buffer varb;
  std::vector<float> ceros;
  if (!varianza) ceros.assign((size_t)w * h, 0.0f);
  const std::vector<float> &vv = varianza ? *varianza : ceros;
  if (!crear_buffer(c, vv.size() * sizeof(float), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, varb)) return false;
  std::memcpy(varb.map, vv.data(), vv.size() * sizeof(float));

  VkDescriptorSetLayoutBinding binds[6]{};
  for (int i = 0; i < 6; i++) {
    binds[i].binding = (uint32_t)i;
    binds[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
    binds[i].descriptorCount = 1;
    binds[i].stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
  }
  VkDescriptorSetLayoutCreateInfo li{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
  li.bindingCount = 6;
  li.pBindings = binds;
  VkDescriptorSetLayout dlayout = VK_NULL_HANDLE;
  if (vkCreateDescriptorSetLayout(c.dev, &li, nullptr, &dlayout) != VK_SUCCESS) return false;

  VkDescriptorPoolSize tam{VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 12};
  VkDescriptorPoolCreateInfo pi{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
  pi.maxSets = 2;
  pi.poolSizeCount = 1;
  pi.pPoolSizes = &tam;
  VkDescriptorPool dpool = VK_NULL_HANDLE;
  if (vkCreateDescriptorPool(c.dev, &pi, nullptr, &dpool) != VK_SUCCESS) return false;

  VkDescriptorSet sets[2] = {VK_NULL_HANDLE, VK_NULL_HANDLE};
  VkDescriptorSetLayout layouts[2] = {dlayout, dlayout};   // uno por set, no uno solo
  VkDescriptorSetAllocateInfo ai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
  ai.descriptorPool = dpool;
  ai.descriptorSetCount = 2;
  ai.pSetLayouts = layouts;
  if (vkAllocateDescriptorSets(c.dev, &ai, sets) != VK_SUCCESS) return false;

  // set 0: a -> b / set 1: b -> a (asi no hay que reescribir descriptores)
  for (int s = 0; s < 2; s++) {
    VkDescriptorBufferInfo infos[6] = {
        {s == 0 ? a.buf : b.buf, 0, VK_WHOLE_SIZE},
        {s == 0 ? b.buf : a.buf, 0, VK_WHOLE_SIZE},
        {alb_buf.buf, 0, VK_WHOLE_SIZE},
        {nor_buf.buf, 0, VK_WHOLE_SIZE},
        {varb.buf, 0, VK_WHOLE_SIZE},
        {pos_buf ? pos_buf->buf : nor_buf.buf, 0, VK_WHOLE_SIZE}};
    VkWriteDescriptorSet esc[6]{};
    for (int i = 0; i < 6; i++) {
      esc[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
      esc[i].dstSet = sets[s];
      esc[i].dstBinding = (uint32_t)i;
      esc[i].descriptorCount = 1;
      esc[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
      esc[i].pBufferInfo = &infos[i];
    }
    vkUpdateDescriptorSets(c.dev, 6, esc, 0, nullptr);
  }

  VkPushConstantRange rango{VK_SHADER_STAGE_COMPUTE_BIT, 0, 48};
  VkPipelineLayoutCreateInfo pli{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
  pli.setLayoutCount = 1;
  pli.pSetLayouts = &dlayout;
  pli.pushConstantRangeCount = 1;
  pli.pPushConstantRanges = &rango;
  VkPipelineLayout playout = VK_NULL_HANDLE;
  if (vkCreatePipelineLayout(c.dev, &pli, nullptr, &playout) != VK_SUCCESS) return false;

  VkShaderModuleCreateInfo smci{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
  smci.codeSize = denoise_spv_tam;
  smci.pCode = denoise_spv;
  VkShaderModule modulo = VK_NULL_HANDLE;
  if (vkCreateShaderModule(c.dev, &smci, nullptr, &modulo) != VK_SUCCESS) return false;
  VkComputePipelineCreateInfo pci{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
  pci.stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
  pci.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
  pci.stage.module = modulo;
  pci.stage.pName = "main";
  pci.layout = playout;
  VkPipeline pipeline = VK_NULL_HANDLE;
  VkResult rp = vkCreateComputePipelines(c.dev, VK_NULL_HANDLE, 1, &pci, nullptr, &pipeline);
  vkDestroyShaderModule(c.dev, modulo, nullptr);
  if (rp != VK_SUCCESS) return false;

  VkCommandBufferAllocateInfo cbai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
  cbai.commandPool = c.pool;
  cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
  cbai.commandBufferCount = 1;
  VkCommandBuffer cb = VK_NULL_HANDLE;
  vkAllocateCommandBuffers(c.dev, &cbai, &cb);
  VkFenceCreateInfo fci{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
  VkFence fence = VK_NULL_HANDLE;
  vkCreateFence(c.dev, &fci, nullptr, &fence);

  const char *ea = std::getenv("BTR_DENOISE_ALB");
  float umbral_alb = ea ? (float)std::atof(ea) : 0.20f;
  const char *kff = std::getenv("BTR_FIREFLY_K");
  float k_firefly = kff ? (float)std::atof(kff) : 3.0f;
  struct { int32_t dims[4]; float umbrales[4]; float extra[4]; } pc{};
  pc.dims[0] = w; pc.dims[1] = h;
  pc.umbrales[0] = umbral_alb;
  pc.umbrales[1] = 0.9f;              // dot(normal) minimo
  pc.umbrales[2] = k_firefly;         // cuanto tiene que superar la mediana
  pc.umbrales[3] = peso_var;          // cuanto pesa la varianza (1 = todo)
  // Guia de rugosidad: solo el pase especular la enciende (rough_min > 0).
  pc.extra[0] = rough_min > 0.0f ? 1.0f : 0.0f;
  pc.extra[1] = rough_min;
  pc.extra[2] = rough_caida;
  // Piso absoluto del peso de luminancia. 0,02 aplanaba el detalle fino de las
  // paredes (los valores lineales de un interior son 0,005-0,02); 1e-4 deja
  // demasiado grano. 0,005 medido como el punto medio. Perilla por si acaso.
  const char *piso_e = std::getenv("BTR_DENOISE_PISO");
  float piso_lum = piso_e ? (float)std::atof(piso_e) : 0.005f;
  pc.extra[3] = piso_lum;
  // guia de profundidad: no mezclar superficies paralelas a distinta distancia
  const char *ep = std::getenv("BTR_DENOISE_PROF");
  float umbral_prof = ep ? (float)std::atof(ep) : 0.05f;   // 5% relativo
  pc.dims[3] = (int32_t)(umbral_prof * 1000.0f);
  uint32_t grupos_x = (uint32_t)((w + 7) / 8), grupos_y = (uint32_t)((h + 7) / 8);

  bool ok = true;
  // Prepaso anti-firefly (paso 0) antes de la cadena a-trous: el a-trous
  // normaliza el peso por la luminancia del centro y por eso conserva los
  // puntos blancos aislados. BTR_FIREFLY=0 lo apaga.
  const char *ff = std::getenv("BTR_FIREFLY");
  bool con_ff = !(ff && std::atoi(ff) == 0);
  int total = iters + (con_ff ? 1 : 0);
  for (int it = 0; it < total && ok; it++) {
    pc.dims[2] = (con_ff && it == 0) ? 0 : (1 << (con_ff ? it - 1 : it));
    VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    if (vkBeginCommandBuffer(cb, &bi) != VK_SUCCESS) { ok = false; break; }
    vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_COMPUTE, pipeline);
    vkCmdBindDescriptorSets(cb, VK_PIPELINE_BIND_POINT_COMPUTE, playout, 0, 1, &sets[it & 1], 0, nullptr);
    vkCmdPushConstants(cb, playout, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(pc), &pc);
    vkCmdDispatch(cb, grupos_x, grupos_y, 1);
    if (vkEndCommandBuffer(cb) != VK_SUCCESS) { ok = false; break; }
    VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
    si.commandBufferCount = 1;
    si.pCommandBuffers = &cb;
    if (vkQueueSubmit(c.cola, 1, &si, fence) != VK_SUCCESS) { ok = false; break; }
    vkWaitForFences(c.dev, 1, &fence, VK_TRUE, UINT64_MAX);
    vkResetFences(c.dev, 1, &fence);
  }

  if (ok) {
    // con un numero par de dispatches el resultado quedo en `a`
    Buffer &fin = (total % 2 == 0) ? a : b;
    std::memcpy(ilum.data(), fin.map, ilum.size() * sizeof(float));
  }

  vkDestroyFence(c.dev, fence, nullptr);
  vkFreeCommandBuffers(c.dev, c.pool, 1, &cb);
  vkDestroyPipeline(c.dev, pipeline, nullptr);
  vkDestroyPipelineLayout(c.dev, playout, nullptr);
  vkDestroyDescriptorPool(c.dev, dpool, nullptr);   // libera los sets
  vkDestroyDescriptorSetLayout(c.dev, dlayout, nullptr);
  vkDestroyBuffer(c.dev, a.buf, nullptr); vkFreeMemory(c.dev, a.mem, nullptr);
  vkDestroyBuffer(c.dev, b.buf, nullptr); vkFreeMemory(c.dev, b.mem, nullptr);
  vkDestroyBuffer(c.dev, varb.buf, nullptr); vkFreeMemory(c.dev, varb.mem, nullptr);
  return ok;
}

// Filtro a-trous (wavelet) guiado por albedo y normal. Sin historial temporal:
// quita el ruido de Monte Carlo conservando bordes de geometria y de material.
static void denoise_atrous(std::vector<float> &c, const std::vector<float> &alb,
                           const std::vector<float> &nor, int w, int h, int iters,
                           const std::vector<float> *varianza = nullptr,
                           float peso_var = 1.0f) {
  static const float kern[5][5] = {{1, 4, 6, 4, 1}, {4, 16, 24, 16, 4}, {6, 24, 36, 24, 6},
                                   {4, 16, 24, 16, 4}, {1, 4, 6, 4, 1}};
  // Mismo piso que la version GPU (ver BTR_DENOISE_PISO).
  const char *piso_e = std::getenv("BTR_DENOISE_PISO");
  const float piso_lum = piso_e ? (float)std::atof(piso_e) : 0.005f;
  // Umbral de albedo: si dos pixeles tienen albedo distinto son material/textura
  // distinta y NO se promedian (con 0.35 se borraban las manchas del wallpaper).
  static const float umbral_alb = []() {
    const char *e = getenv("BTR_DENOISE_ALB");
    return e ? (float)atof(e) : 0.20f;
  }();
  std::vector<float> tmp(c.size());
  // Prepaso anti-firefly: mediana 3x3 para los pixeles que se disparan sobre su
  // vecindario. El a-trous solo no puede: normaliza por la luminancia del CENTRO
  // y un firefly rechaza a todos sus vecinos normales.
  const char *ff = getenv("BTR_FIREFLY");
  if (!(ff && atoi(ff) == 0)) {
    auto luma = [](const float *v) { return 0.2126f * v[0] + 0.7152f * v[1] + 0.0722f * v[2]; };
    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        size_t p = ((size_t)y * w + x) * 4;
        float lum_p = luma(&c[p]);
        float v[9];
        int m = 0;
        for (int dy = -1; dy <= 1; dy++) {
          int qy = y + dy;
          if (qy < 0 || qy >= h) continue;
          for (int dx = -1; dx <= 1; dx++) {
            int qx = x + dx;
            if (qx < 0 || qx >= w) continue;
            size_t q = ((size_t)qy * w + qx) * 4;
            float nd = nor[p] * nor[q] + nor[p + 1] * nor[q + 1] + nor[p + 2] * nor[q + 2];
            if (nd < 0.9f) continue;
            float da = fabsf(alb[p] - alb[q]) + fabsf(alb[p + 1] - alb[q + 1]) +
                       fabsf(alb[p + 2] - alb[q + 2]);
            if (da > umbral_alb) continue;
            v[m++] = luma(&c[q]);
          }
        }
        tmp[p] = c[p]; tmp[p + 1] = c[p + 1]; tmp[p + 2] = c[p + 2]; tmp[p + 3] = c[p + 3];
        if (m < 3) continue;
        std::sort(v, v + m);
        float med = v[m / 2];
        if (lum_p <= 3.0f * med + 1e-4f) continue;
        float s0 = 0, s1 = 0, s2 = 0, ws = 0;
        for (int dy = -1; dy <= 1; dy++) {
          int qy = y + dy;
          if (qy < 0 || qy >= h) continue;
          for (int dx = -1; dx <= 1; dx++) {
            int qx = x + dx;
            if (qx < 0 || qx >= w) continue;
            size_t q = ((size_t)qy * w + qx) * 4;
            float nd = nor[p] * nor[q] + nor[p + 1] * nor[q + 1] + nor[p + 2] * nor[q + 2];
            if (nd < 0.9f) continue;
            float da = fabsf(alb[p] - alb[q]) + fabsf(alb[p + 1] - alb[q + 1]) +
                       fabsf(alb[p + 2] - alb[q + 2]);
            if (da > umbral_alb) continue;
            if (luma(&c[q]) > med * 1.5f + 1e-4f) continue;
            s0 += c[q]; s1 += c[q + 1]; s2 += c[q + 2]; ws += 1.0f;
          }
        }
        if (ws > 0.5f) { tmp[p] = s0 / ws; tmp[p + 1] = s1 / ws; tmp[p + 2] = s2 / ws; }
      }
    }
    c.swap(tmp);
  }
  for (int it = 0; it < iters; it++) {
    int paso = 1 << it;
    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        size_t p = ((size_t)y * w + x) * 4;
        float lum_p = 0.2126f * c[p] + 0.7152f * c[p + 1] + 0.0722f * c[p + 2];
        float s0 = 0, s1 = 0, s2 = 0, ws = 0;
        for (int dy = -2; dy <= 2; dy++) {
          int qy = y + dy * paso;
          if (qy < 0 || qy >= h) continue;
          for (int dx = -2; dx <= 2; dx++) {
            int qx = x + dx * paso;
            if (qx < 0 || qx >= w) continue;
            size_t q = ((size_t)qy * w + qx) * 4;
            float nd = nor[p] * nor[q] + nor[p + 1] * nor[q + 1] + nor[p + 2] * nor[q + 2];
            if (nd < 0.9f) continue;
            float da = fabsf(alb[p] - alb[q]) + fabsf(alb[p + 1] - alb[q + 1]) +
                       fabsf(alb[p + 2] - alb[q + 2]);
            if (da > umbral_alb) continue;
            float lq = 0.2126f * c[q] + 0.7152f * c[q + 1] + 0.0722f * c[q + 2];
            float cv = 0.0f;
            if (varianza && p / 4 < varianza->size())
              cv = std::min(4.0f, std::max(0.0f, (*varianza)[p / 4] * peso_var));
            float dc = fabsf(lum_p - lq) / (0.12f * lum_p * (1.0f + cv) + std::max(1e-6f, piso_lum));
            float wgt = kern[dy + 2][dx + 2] * expf(-dc);
            s0 += wgt * c[q]; s1 += wgt * c[q + 1]; s2 += wgt * c[q + 2];
            ws += wgt;
          }
        }
        if (ws > 1e-6f) {
          tmp[p] = s0 / ws; tmp[p + 1] = s1 / ws; tmp[p + 2] = s2 / ws; tmp[p + 3] = c[p + 3];
        } else {
          tmp[p] = c[p]; tmp[p + 1] = c[p + 1]; tmp[p + 2] = c[p + 2]; tmp[p + 3] = c[p + 3];
        }
      }
    }
    c.swap(tmp);
  }
}


static std::string g_ruta_exr;   // seteada en main, usada al final del render
static uint32_t g_seed;

static uint32_t semilla_render(uint32_t frame) {
  // BTR_SEED fija la semilla: sin esto dos corridas nunca son comparables pixel
  // a pixel (la entropia es a proposito), y un A/B de dos builds se vuelve
  // ruido. Para las medias da igual, para el "que cambio" no.
  if (const char *fija = std::getenv("BTR_SEED"))
    return (uint32_t)std::strtoul(fija, nullptr, 10);
  // Entropia por invocacion + reloj + frame. Nunca una semilla fija de produccion.
  uint64_t t = (uint64_t)std::chrono::high_resolution_clock::now().time_since_epoch().count();
  std::random_device rd;
  std::seed_seq seq{rd(), rd(), (uint32_t)t, (uint32_t)(t >> 32), frame};
  uint32_t seed;
  seq.generate(&seed, &seed + 1);
  return seed;
}

// Invierte el orden de las filas de un buffer denso (w*h*canales elementos).
// Se usa solo para el EXR que consume el addon de Blender.
template <typename T>
static void voltear_filas(std::vector<T> &v, int w, int h, int canales) {
  const size_t fila = (size_t)w * canales;
  if (v.size() < fila * (size_t)h) return;
  for (int y = 0; y < h / 2; y++) {
    T *a = &v[(size_t)y * fila];
    T *b = &v[(size_t)(h - 1 - y) * fila];
    for (size_t i = 0; i < fila; i++) std::swap(a[i], b[i]);
  }
}

// EXR multilayer para composicion: beauty (crudo, sin denoise), beauty_denoised
// (antes de efectos artisticos), los 5 pases, albedo, normal, position, ao, depth,
// alpha y motion. Va en HDR lineal, antes de la exposicion y del tonemap.

// ------------------------------------------------------------- Cryptomatte
// MurmurHash3_32 (semilla 0) y su conversion a float, tal como los usa
// Cryptomatte 1.2.0. La conversion tiene que preservar los bits del hash: si
// el exponente cae en 0 o 255 el float seria denormal/NaN y el nodo de Blender
// no podria recuperar el id, asi que se fuerza un exponente valido.
static uint32_t murmur3_32(const void *key, size_t len, uint32_t seed) {
  const uint8_t *d = (const uint8_t *)key;
  const size_t nb = len / 4;
  uint32_t h = seed, k;
  for (size_t i = 0; i < nb; i++) {
    std::memcpy(&k, d + i * 4, 4);
    k *= 0xcc9e2d51u; k = (k << 15) | (k >> 17); k *= 0x1b873593u;
    h ^= k; h = (h << 13) | (h >> 19); h = h * 5u + 0xe6546b64u;
  }
  const uint8_t *t = d + nb * 4;
  k = 0;
  switch (len & 3) {
    case 3: k ^= (uint32_t)t[2] << 16; [[fallthrough]];
    case 2: k ^= (uint32_t)t[1] << 8;  [[fallthrough]];
    case 1: k ^= (uint32_t)t[0];
            k *= 0xcc9e2d51u; k = (k << 15) | (k >> 17); k *= 0x1b873593u; h ^= k;
  }
  h ^= (uint32_t)len;
  h ^= h >> 16; h *= 0x85ebca6bu; h ^= h >> 13; h *= 0xc2b2ae35u; h ^= h >> 16;
  return h;
}
// JSON no admite comillas ni barras sin escapar: un objeto llamado
// Mesa "grande" rompia el manifiesto y el nodo Cryptomatte lo descartaba.
static std::string escapar_json(const std::string &s) {
  std::string o;
  o.reserve(s.size() + 8);
  for (unsigned char c : s) {
    switch (c) {
      case '"':  o += "\\\""; break;
      case '\\': o += "\\\\"; break;
      case '\n': o += "\\n"; break;
      case '\r': o += "\\r"; break;
      case '\t': o += "\\t"; break;
      default:
        if (c < 0x20) {
          char b[8];
          std::snprintf(b, sizeof b, "\\u%04x", c);
          o += b;
        } else {
          o += (char)c;
        }
    }
  }
  return o;
}

static float hash_a_float(uint32_t m) {
  uint32_t exp = (m >> 23) & 255u;
  if (exp == 0u || exp == 255u) m ^= (1u << 23);
  float f;
  std::memcpy(&f, &m, 4);
  return f;
}

static bool escribir_exr(const char *ruta, int w, int h,
                         const std::vector<float> &beauty,
                         const std::vector<float> &beauty_dn,
                         const std::vector<float> &alb,
                         const std::vector<float> &nor,
                         const std::vector<float> &pos,
                         const std::vector<float> &pases,
                         const std::vector<float> &motion,
                         const float *crypto, int crypto_obj, int crypto_mat,
                         int muestras, const std::vector<std::string> &noms_obj,
                         const std::vector<std::string> &noms_mat) {
  using namespace Imf;
  using namespace Imath;
  try {
    const size_t n = (size_t)w * h;
    std::vector<half> ha(n * 3), hn(n * 3), hp(n * 3), hz(n), hao(n);
    std::vector<float> hal(n);
    // beauty y los 5 pases en FLOAT: half no alcanza para que la suma cuadre
    // beauty = crudo (sin denoise, la suma exacta de los 5 pases)
    // beauty_denoised = solo denoise, antes de causticas/bloom/exposicion/tonemap.
    std::vector<float> hb(n * 3), hbd(n * 3), hpd(n * 3), hpi(n * 3), hsd(n * 3), hsi(n * 3), hem(n * 3);
    for (size_t i = 0; i < n; i++) {
      hb[i * 3 + 0] = beauty[i * 4 + 0];
      hb[i * 3 + 1] = beauty[i * 4 + 1];
      hb[i * 3 + 2] = beauty[i * 4 + 2];
      hbd[i * 3 + 0] = beauty_dn[i * 4 + 0];
      hbd[i * 3 + 1] = beauty_dn[i * 4 + 1];
      hbd[i * 3 + 2] = beauty_dn[i * 4 + 2];
      ha[i * 3 + 0] = half(alb[i * 4 + 0]);
      ha[i * 3 + 1] = half(alb[i * 4 + 1]);
      ha[i * 3 + 2] = half(alb[i * 4 + 2]);
      hn[i * 3 + 0] = half(nor[i * 4 + 0]);
      hn[i * 3 + 1] = half(nor[i * 4 + 1]);
      hn[i * 3 + 2] = half(nor[i * 4 + 2]);
      hp[i * 3 + 0] = half(pos[i * 4 + 0]);
      hp[i * 3 + 1] = half(pos[i * 4 + 1]);
      hp[i * 3 + 2] = half(pos[i * 4 + 2]);
      hz[i] = half(nor[i * 4 + 3]);
      hal[i] = beauty[i * 4 + 3];
      hao[i] = half(alb[i * 4 + 3]);
      hpd[i * 3 + 0] = pases[(i * 5 + 0) * 4 + 0];
      hpd[i * 3 + 1] = pases[(i * 5 + 0) * 4 + 1];
      hpd[i * 3 + 2] = pases[(i * 5 + 0) * 4 + 2];
      hpi[i * 3 + 0] = pases[(i * 5 + 1) * 4 + 0];
      hpi[i * 3 + 1] = pases[(i * 5 + 1) * 4 + 1];
      hpi[i * 3 + 2] = pases[(i * 5 + 1) * 4 + 2];
      hsd[i * 3 + 0] = pases[(i * 5 + 2) * 4 + 0];
      hsd[i * 3 + 1] = pases[(i * 5 + 2) * 4 + 1];
      hsd[i * 3 + 2] = pases[(i * 5 + 2) * 4 + 2];
      hsi[i * 3 + 0] = pases[(i * 5 + 3) * 4 + 0];
      hsi[i * 3 + 1] = pases[(i * 5 + 3) * 4 + 1];
      hsi[i * 3 + 2] = pases[(i * 5 + 3) * 4 + 2];
      hem[i * 3 + 0] = pases[(i * 5 + 4) * 4 + 0];
      hem[i * 3 + 1] = pases[(i * 5 + 4) * 4 + 1];
      hem[i * 3 + 2] = pases[(i * 5 + 4) * 4 + 2];
    }

    // Blender guarda el RenderResult de abajo hacia arriba y load_from_file()
    // copia el archivo tal cual, sin convertir: con el EXR top-down (convencion
    // OpenEXR, la que leen ffmpeg/Nuke/AE) la imagen salia espejada en vertical
    // (la esfera del Cornell pegada al techo). Solo en modo addon se entrega
    // con las filas invertidas; el EXR de post sigue siendo top-down.
    if (std::getenv("BTR_BLENDER_LAYER")) {
      voltear_filas(hb, w, h, 3);  voltear_filas(hbd, w, h, 3);
      voltear_filas(ha, w, h, 3);  voltear_filas(hn, w, h, 3);
      voltear_filas(hp, w, h, 3);
      voltear_filas(hpd, w, h, 3); voltear_filas(hpi, w, h, 3);
      voltear_filas(hsd, w, h, 3); voltear_filas(hsi, w, h, 3);
      voltear_filas(hem, w, h, 3);
      voltear_filas(hz, w, h, 1);  voltear_filas(hao, w, h, 1);
      voltear_filas(hal, w, h, 1);
    }

    Header hd(w, h);
    hd.compression() = ZIP_COMPRESSION;
    hd.insert("blendtrace:seed", StringAttribute(std::to_string(g_seed)));
    hd.insert("blendtrace:color_space", StringAttribute("scene-linear Rec.709; premultiplied alpha"));
    const char *canales[] = {"beauty.R", "beauty.G", "beauty.B",
                             "beauty_denoised.R", "beauty_denoised.G", "beauty_denoised.B",
                             "albedo.R", "albedo.G", "albedo.B",
                             "normal.X", "normal.Y", "normal.Z",
                             "position.X", "position.Y", "position.Z",
                             "ao.R", "depth.Z", "alpha.A",
                             "motion.X", "motion.Y",
                             "diffuse_direct.R", "diffuse_direct.G", "diffuse_direct.B",
                             "diffuse_indirect.R", "diffuse_indirect.G", "diffuse_indirect.B",
                             "specular_direct.R", "specular_direct.G", "specular_direct.B",
                             "specular_indirect.R", "specular_indirect.G", "specular_indirect.B",
                             "emission.R", "emission.G", "emission.B"};
    for (const char *c : canales) hd.channels().insert(c, Channel(HALF));
    for (const char *c : {"beauty.R", "beauty.G", "beauty.B",
                          "beauty_denoised.R", "beauty_denoised.G", "beauty_denoised.B",
                          "diffuse_direct.R", "diffuse_direct.G", "diffuse_direct.B",
                          "diffuse_indirect.R", "diffuse_indirect.G", "diffuse_indirect.B",
                          "specular_direct.R", "specular_direct.G", "specular_direct.B",
                          "specular_indirect.R", "specular_indirect.G", "specular_indirect.B",
                          "emission.R", "emission.G", "emission.B"})
      hd.channels().insert(c, Channel(FLOAT));

    const size_t px = sizeof(half), fila3 = sizeof(half) * 3 * w;
    FrameBuffer fb;
    fb.insert("beauty.R", Slice(FLOAT, (char *)(hb.data() + 0), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("beauty.G", Slice(FLOAT, (char *)(hb.data() + 1), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("beauty.B", Slice(FLOAT, (char *)(hb.data() + 2), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("beauty_denoised.R", Slice(FLOAT, (char *)(hbd.data() + 0), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("beauty_denoised.G", Slice(FLOAT, (char *)(hbd.data() + 1), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("beauty_denoised.B", Slice(FLOAT, (char *)(hbd.data() + 2), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("albedo.R", Slice(HALF, (char *)(ha.data() + 0), px * 3, fila3));
    fb.insert("albedo.G", Slice(HALF, (char *)(ha.data() + 1), px * 3, fila3));
    fb.insert("albedo.B", Slice(HALF, (char *)(ha.data() + 2), px * 3, fila3));
    fb.insert("normal.X", Slice(HALF, (char *)(hn.data() + 0), px * 3, fila3));
    fb.insert("normal.Y", Slice(HALF, (char *)(hn.data() + 1), px * 3, fila3));
    fb.insert("normal.Z", Slice(HALF, (char *)(hn.data() + 2), px * 3, fila3));
    fb.insert("position.X", Slice(HALF, (char *)(hp.data() + 0), px * 3, fila3));
    fb.insert("position.Y", Slice(HALF, (char *)(hp.data() + 1), px * 3, fila3));
    fb.insert("position.Z", Slice(HALF, (char *)(hp.data() + 2), px * 3, fila3));
    fb.insert("ao.R", Slice(HALF, (char *)hao.data(), px, sizeof(half) * w));
    fb.insert("depth.Z", Slice(HALF, (char *)hz.data(), px, sizeof(half) * w));
    hd.channels().insert("alpha.A", Channel(FLOAT));
    fb.insert("alpha.A", Slice(FLOAT, (char *)hal.data(), sizeof(float), sizeof(float) * w));
    std::vector<half> hmx(n), hmy(n);
    for (size_t i = 0; i < n; i++) {
      hmx[i] = half(motion[i * 2 + 0]);
      hmy[i] = half(motion[i * 2 + 1]);
    }
    if (std::getenv("BTR_BLENDER_LAYER")) {
      voltear_filas(hmx, w, h, 1);
      voltear_filas(hmy, w, h, 1);
    }
    fb.insert("motion.X", Slice(HALF, (char *)hmx.data(), px, sizeof(half) * w));
    fb.insert("motion.Y", Slice(HALF, (char *)hmy.data(), px, sizeof(half) * w));
    fb.insert("diffuse_direct.R", Slice(FLOAT, (char *)(hpd.data() + 0), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("diffuse_direct.G", Slice(FLOAT, (char *)(hpd.data() + 1), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("diffuse_direct.B", Slice(FLOAT, (char *)(hpd.data() + 2), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("diffuse_indirect.R", Slice(FLOAT, (char *)(hpi.data() + 0), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("diffuse_indirect.G", Slice(FLOAT, (char *)(hpi.data() + 1), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("diffuse_indirect.B", Slice(FLOAT, (char *)(hpi.data() + 2), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("specular_direct.R", Slice(FLOAT, (char *)(hsd.data() + 0), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("specular_direct.G", Slice(FLOAT, (char *)(hsd.data() + 1), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("specular_direct.B", Slice(FLOAT, (char *)(hsd.data() + 2), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("specular_indirect.R", Slice(FLOAT, (char *)(hsi.data() + 0), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("specular_indirect.G", Slice(FLOAT, (char *)(hsi.data() + 1), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("specular_indirect.B", Slice(FLOAT, (char *)(hsi.data() + 2), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("emission.R", Slice(FLOAT, (char *)(hem.data() + 0), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("emission.G", Slice(FLOAT, (char *)(hem.data() + 1), sizeof(float) * 3, sizeof(float) * 3 * w));
    fb.insert("emission.B", Slice(FLOAT, (char *)(hem.data() + 2), sizeof(float) * 3, sizeof(float) * 3 * w));

    // ---- Cryptomatte (CryptoObject y CryptoMaterial, opcionales) ----
    std::vector<std::vector<float>> cb_obj, cb_mat;
    auto construir_crypto = [&](const float *src, int ranks,
                                const std::vector<std::string> &noms,
                                std::vector<std::vector<float>> &out) {
      if (!src || ranks <= 0) return;
      out.assign(ranks, std::vector<float>(n * 4, 0.0f));
      std::vector<std::pair<int, float>> pares;
      pares.reserve((size_t)ranks * 2);
      for (size_t i = 0; i < n; i++) {
        pares.clear();
        for (int v = 0; v < ranks; v++) {
          const float *q = src + i * (size_t)ranks * 4 + v * 4;
          if (q[1] > 0.0f) pares.push_back({(int)q[0], q[1]});
          if (q[3] > 0.0f) pares.push_back({(int)q[2], q[3]});
        }
        std::stable_sort(pares.begin(), pares.end(),
                         [](const std::pair<int, float> &a, const std::pair<int, float> &b) {
                           return a.second > b.second;
                         });
        for (int v = 0; v < ranks; v++) {
          float *o = out[v].data() + i * 4;
          for (int k = 0; k < 2; k++) {
            int idx = v * 2 + k;
            if (idx >= (int)pares.size()) continue;
            int id = pares[idx].first;
            std::string nom = (id >= 0 && id < (int)noms.size()) ? noms[id] : std::to_string(id);
            o[k * 2 + 0] = hash_a_float(murmur3_32(nom.data(), nom.size(), 0));
            o[k * 2 + 1] = pares[idx].second / (float)std::max(1, muestras);
          }
        }
      }
    };
    construir_crypto(crypto, crypto_obj, noms_obj, cb_obj);
    construir_crypto(crypto + (crypto ? (size_t)n * crypto_obj * 4 : 0), crypto_mat, noms_mat, cb_mat);
    // Mismo volteo que el resto de los pases: Blender carga el EXR tal cual y
    // espera las filas de abajo hacia arriba. Sin esto el beauty salia derecho
    // y las capas Crypto* espejadas: el cuentagotas seleccionaba el objeto
    // equivocado (la esfera del Cornell aparecia en la mitad opuesta).
    if (std::getenv("BTR_BLENDER_LAYER")) {
      for (auto &buf : cb_obj) voltear_filas(buf, w, h, 4);
      for (auto &buf : cb_mat) voltear_filas(buf, w, h, 4);
    }

    auto insertar_crypto = [&](std::vector<std::vector<float>> &bufs, const char *pase) {
      for (size_t v = 0; v < bufs.size(); v++) {
        char nb[32];
        std::snprintf(nb, sizeof nb, "%s%02d", pase, (int)v);
        const char *can[4] = {"R", "G", "B", "A"};
        for (int k = 0; k < 4; k++) {
          std::string from = std::string(nb) + "." + can[k];
          hd.channels().insert(from, Channel(FLOAT));
          fb.insert(from, Slice(FLOAT, (char *)(bufs[v].data() + k), sizeof(float) * 4,
                                sizeof(float) * 4 * w));
        }
        if (const char *layer = std::getenv("BTR_BLENDER_LAYER")) {
          for (int k = 0; k < 4; k++) {
            std::string from = std::string(nb) + "." + can[k];
            std::string to = std::string(layer) + "." + nb + "." + can[k];
            hd.channels().insert(to, *hd.channels().findChannel(from));
            fb.insert(to, fb[from]);
          }
        }
      }
    };
    insertar_crypto(cb_obj, "CryptoObject");
    insertar_crypto(cb_mat, "CryptoMaterial");

    // Metadatos: sin ellos el nodo Cryptomatte de Blender no reconoce la capa.
    if (const char *layer = std::getenv("BTR_BLENDER_LAYER")) {
      auto meta = [&](const std::string &prefijo, const std::vector<std::string> &noms) {
        char hex[16];
        std::snprintf(hex, sizeof hex, "%07x",
                      murmur3_32(prefijo.data(), prefijo.size(), 0) & 0x0fffffffu);
        std::string base = std::string("cryptomatte/") + hex + "/";
        hd.insert(base + "name", StringAttribute(prefijo));
        hd.insert(base + "hash", StringAttribute("MurmurHash3_32"));
        hd.insert(base + "conversion", StringAttribute("uint32_to_float32"));
        std::string js = "{";
        for (size_t i = 0; i < noms.size(); i++) {
          char h[16];
          std::snprintf(h, sizeof h, "%08x", murmur3_32(noms[i].data(), noms[i].size(), 0));
          if (i) js += ",";
          js += "\"" + escapar_json(noms[i]) + "\":\"" + h + "\"";
        }
        js += "}";
        hd.insert(base + "manifest", StringAttribute(js));
      };
      if (!cb_obj.empty()) meta(std::string(layer) + ".CryptoObject", noms_obj);
      if (!cb_mat.empty()) meta(std::string(layer) + ".CryptoMaterial", noms_mat);
    }

    // RGBA principal para lectores comunes y alpha en las dos imagenes HDR.
    for (int k = 0; k < 3; k++) {
      std::string ch(1, "RGB"[k]);
      hd.channels().insert(ch, Channel(FLOAT));
      fb.insert(ch, fb[std::string("beauty_denoised.") + ch]);
    }
    for (const char *ch : {"A", "beauty.A", "beauty_denoised.A"}) {
      hd.channels().insert(ch, Channel(FLOAT));
      fb.insert(ch, fb["alpha.A"]);
    }
    // Blender reconoce layer.pass.channel. Los aliases no alteran el HDR.
    if (const char *layer = std::getenv("BTR_BLENDER_LAYER")) {
      hd.insert("BlenderMultiChannel", StringAttribute("Blender V2.43"));
      const char *source[] = {"beauty_denoised", "beauty", "beauty_denoised", "diffuse_direct",
        "diffuse_indirect", "specular_direct", "specular_indirect", "emission", "albedo", "normal", "depth", "ao"};
      const char *dest[] = {"Combined", "Noisy Image", "Denoised Image", "DiffDir", "DiffInd",
        "GlossDir", "GlossInd", "Emit", "DiffCol", "Normal", "Depth", "AO"};
      const char *channels[] = {"RGBA", "RGBA", "RGBA", "RGB", "RGB", "RGB", "RGB", "RGB", "RGB", "XYZ", "Z", "R"};
      // BTR_PASSES=<lista separada por comas>: el addon manda solo los pases
      // que el usuario marco en View Layer > Passes. Sin la variable (uso CLI)
      // se escriben los 12 de siempre.
      const char *pe = std::getenv("BTR_PASSES");
      std::string pases_pedidos = pe ? std::string(",") + pe + "," : std::string();
      auto pedido = [&](const char *n) {
        if (pases_pedidos.empty()) return true;
        if (std::string(n) == "Combined") return true;
        return pases_pedidos.find(std::string(",") + n + ",") != std::string::npos;
      };
      for (int p = 0; p < 12; p++) {
        if (!pedido(dest[p])) continue;
        for (const char *c = channels[p]; *c; c++) {
          std::string from = std::string(source[p]) + "." + *c;
          std::string to = std::string(layer) + "." + dest[p] + "." + *c;
          hd.channels().insert(to, *hd.channels().findChannel(from));
          fb.insert(to, fb[from]);
        }
      }
    }
    OutputFile salida(ruta, hd);
    salida.setFrameBuffer(fb);
    salida.writePixels(h);
    return true;
  } catch (const std::exception &e) {
    std::fprintf(stderr, "EXR: %s\n", e.what());
    return false;
  }
}

// Glare/bloom multi-escala: extrae lo que supera el umbral, lo difumina a tres
// escalas y lo vuelve a sumar. Aproxima el halo de las lentes (estilo Corona).
static void aplicar_bloom(std::vector<float> &hdr, int w, int h, float fuerza,
                          float umbral, float radio_base) {
  if (fuerza <= 0.0f || w <= 1 || h <= 1) return;
  const size_t n = (size_t)w * h;
  std::vector<float> brillo(n * 3, 0.0f);

  for (size_t i = 0; i < n; i++) {
    float r = hdr[i * 4 + 0], g = hdr[i * 4 + 1], b = hdr[i * 4 + 2];
    float lum = 0.2126f * r + 0.7152f * g + 0.0722f * b;
    if (lum > umbral && lum > 1e-6f) {
      float k = (lum - umbral) / lum;
      brillo[i * 3 + 0] = r * k;
      brillo[i * 3 + 1] = g * k;
      brillo[i * 3 + 2] = b * k;
    }
  }

  const float pesos[3] = {0.55f, 0.30f, 0.15f};
  const float escalas[3] = {1.0f, 2.5f, 5.0f};
  std::vector<float> tmp(n * 3), acc(n * 3, 0.0f);

  for (int e = 0; e < 3; e++) {
    float sigma = radio_base * escalas[e];
    int r = std::max(1, (int)(sigma * 2.5f));
    std::vector<float> k(2 * r + 1);
    float suma = 0.0f;
    for (int i = -r; i <= r; i++) {
      float v = std::exp(-(float)(i * i) / (2.0f * sigma * sigma));
      k[i + r] = v;
      suma += v;
    }
    for (auto &v : k) v /= suma;

    // horizontal
    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        float a[3] = {0, 0, 0};
        for (int i = -r; i <= r; i++) {
          int xx = std::min(w - 1, std::max(0, x + i));
          for (int c = 0; c < 3; c++) a[c] += brillo[((size_t)y * w + xx) * 3 + c] * k[i + r];
        }
        for (int c = 0; c < 3; c++) tmp[((size_t)y * w + x) * 3 + c] = a[c];
      }
    }
    // vertical
    for (int y = 0; y < h; y++) {
      for (int x = 0; x < w; x++) {
        float a[3] = {0, 0, 0};
        for (int i = -r; i <= r; i++) {
          int yy = std::min(h - 1, std::max(0, y + i));
          for (int c = 0; c < 3; c++) a[c] += tmp[((size_t)yy * w + x) * 3 + c] * k[i + r];
        }
        for (int c = 0; c < 3; c++) acc[((size_t)y * w + x) * 3 + c] += a[c] * pesos[e];
      }
    }
  }

  for (size_t i = 0; i < n; i++)
    for (int c = 0; c < 3; c++)
      hdr[i * 4 + c] += acc[i * 3 + c] * fuerza;
}

#include "causticas.h"

static bool render_vulkan(Scene s, const char *salida, int spp, int aw, int ah) {
  int w = aw > 0 ? aw : s.w;
  int h = ah > 0 ? ah : s.h;
  int muestras = spp > 0 ? spp : s.spp;
  if (w <= 0 || h <= 0 || muestras <= 0) {
    std::fprintf(stderr, "Resolucion y muestras deben ser positivas.\n");
    return false;
  }
  if (s.mats.empty()) s.mats.emplace_back();

  std::printf("BlendTrace Vulkan | %dx%d | %d spp | %zu tris | %zu luces\n",
              w, h, muestras, s.tris.size(), s.lights.size());
  if (!s.nombres_obj.empty() || !s.nombres_mat.empty())
    std::printf("BlendTrace Vulkan | nombres: %zu materiales, %zu objetos\n",
                s.nombres_mat.size(), s.nombres_obj.size());

  // BVH del mundo (triangulos expandidos) + un BLAS por malla unica.
  std::vector<Tri> tris = s.tris;
  std::vector<NodoBVH> nodos;
  const int n_mundo = std::min<int>(s.n_mundo, (int)tris.size());
  // Un solo array de indices: cada arbol (mundo y cada BLAS) ocupa su tramo y
  // las hojas guardan posiciones dentro de el, que es lo que lee el shader.
  std::vector<int> idx(tris.size());
  for (size_t i = 0; i < idx.size(); i++) idx[i] = (int)i;
  if (n_mundo > 0) construir_bvh(tris, idx, nodos, 0, n_mundo);
  for (auto &r : s.blas_rangos) {
    if (r.fin <= r.ini) continue;
    r.raiz = construir_bvh(tris, idx, nodos, r.ini, r.fin);
  }
  std::vector<NodoBVH> tlas;
  if (!s.instancias.empty()) {
    std::vector<int> idx_inst(s.instancias.size());
    for (size_t i = 0; i < idx_inst.size(); i++) idx_inst[i] = (int)i;
    construir_tlas(s.instancias, tlas, idx_inst, 0, (int)idx_inst.size());
    std::printf("TLAS: %zu instancias, %zu nodos | BLAS: %zu mallas | tris mundo %d de %zu\n",
                s.instancias.size(), tlas.size(), s.blas_rangos.size(), n_mundo, tris.size());
  }

  VkCtx c;
  if (!iniciar_vulkan(c)) return false;
  if (!crear_pipeline(c)) return false;

  // blue noise 64x64 con 8 candidatos
  std::printf("Generando blue noise (Mitchell's best candidate)...\n");
  std::vector<uint8_t> blue = generar_blue_noise(64, 8, 12345);
  // La tabla LTC del sheen viaja detras del blue noise en el mismo SSBO: son
  // 32*32*3 floats que el shader lee con uintBitsToFloat. Evita un binding
  // mas (la iGPU solo expone 11 storage buffers por stage).
  const size_t blue_datos = blue.size();
  blue.resize(blue_datos + sizeof(ltc_sheen_tab), 0);
  std::memcpy(blue.data() + blue_datos, ltc_sheen_tab, sizeof(ltc_sheen_tab));

  // --- Mallas emisivas como luces triangulares (tipo 3) ---
  // Sin esto, un emisor solo se encuentra por rebote de BSDF: es la fuente de
  // ruido alrededor de la esfera emisiva. Se muestrea el area del triangulo y
  // la emision de los impactos difusos se descarta (NEE, sin doble conteo).
  std::vector<int> tri_de_luz(s.lights.size(), -1);   // luz -> triangulo (o -1)
  {
    int agregadas = 0;
    const int MAX_EMI = 8192;   // mas que esto y el Light BVH se hace caro
    for (size_t i = 0; i < s.tris.size() && agregadas < MAX_EMI; i++) {
      const Tri &tr = s.tris[i];
      if (tr.mat < 0 || tr.mat >= (int)s.mats.size()) continue;
      const Material &mm = s.mats[tr.mat];
      if (mm.emi_pow <= 1e-4f) continue;
      float e1x = tr.b.x - tr.a.x, e1y = tr.b.y - tr.a.y, e1z = tr.b.z - tr.a.z;
      float e2x = tr.c.x - tr.a.x, e2y = tr.c.y - tr.a.y, e2z = tr.c.z - tr.a.z;
      float nx = e1y * e2z - e1z * e2y, ny = e1z * e2x - e1x * e2z, nz = e1x * e2y - e1y * e2x;
      float area = 0.5f * std::sqrt(nx * nx + ny * ny + nz * nz);
      if (area < 1e-9f) continue;
      Light L;
      L.tipo = 3;
      L.pos = tr.a; L.dir = tr.b; L.color = tr.c;
      L.size = area;
      L.rad = Vec3(mm.emi.x * mm.emi_pow, mm.emi.y * mm.emi_pow, mm.emi.z * mm.emi_pow);
      float lum = 0.2126f * L.rad.x + 0.7152f * L.rad.y + 0.0722f * L.rad.z;
      if (lum <= 1e-6f) continue;
      L.power = area * 3.14159265f * lum;
      s.lights.push_back(L);
      tri_de_luz.push_back((int)i);
      agregadas++;
    }
    if (agregadas)
      std::printf("Luces de malla emisiva: %d (tris totales %zu)%s\n", agregadas, s.tris.size(),
                  agregadas >= MAX_EMI ? " [tope: el resto no entra en NEE]" : "");
  }

  // --- Entorno equirect (BTRA): luz de tipo 4 + CDF de importancia 64x32 ---
  // La CDF va por luminancia * sin(theta) (angulo solido), en el mismo orden en
  // que el shader indexa: celda = fila * 64 + columna, con la fila 0 abajo.
  std::vector<float> cdf_entorno;
  bool env_nee = true;
  if (s.tex_entorno >= 0 && s.tex_entorno < (int)s.tex_metas.size() &&
      s.tex_metas[s.tex_entorno].w > 0 && s.tex_metas[s.tex_entorno].h > 0) {
    const TexMeta &em = s.tex_metas[s.tex_entorno];
    preparar_tabla_srgb();
    auto lum_texel = [&](int x, int y) -> double {
      x = std::min(em.w - 1, std::max(0, x));
      y = std::min(em.h - 1, std::max(0, y));
      size_t k = (size_t)y * em.w + x;
      double r, g, b;
      if (em.tipo == 2) {
        const uint16_t *p = s.tex_data16.data() + em.offset + k * 4;
        r = medio_a_float(p[0]); g = medio_a_float(p[1]); b = medio_a_float(p[2]);
      } else {
        uint32_t p = ((const uint32_t *)(s.tex_data.data() + em.offset))[k];
        int R = (int)(p & 255u), G = (int)((p >> 8) & 255u), B = (int)((p >> 16) & 255u);
        if (em.tipo == 0) { r = srgb_lin[R]; g = srgb_lin[G]; b = srgb_lin[B]; }
        else { r = R / 255.0; g = G / 255.0; b = B / 255.0; }
      }
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const int GW = 256, GH = 128;
    // CDF en dos niveles: marginal de filas (GH) + condicional de columnas por
    // fila (GW*GH). Mismas probabilidades por celda que la CDF plana, pero el
    // muestreo son dos buscas de 7 y 8 pasos sobre 128 y 256 floats en vez de
    // una de 12 sobre 32.768 (menos saltos aleatorios sobre `extra`).
    std::vector<double> lum_celda((size_t)GW * GH, 0.0), fila((size_t)GH, 0.0);
    double total = 0.0, suma_sin = 0.0;
    for (int cy = 0; cy < GH; cy++) {
      double th = M_PI * (cy + 0.5) / GH;
      double st = std::sin(th);
      int y0 = (int)((double)cy * em.h / GH);
      int y1 = std::max(y0 + 1, (int)((double)(cy + 1) * em.h / GH));
      for (int cx = 0; cx < GW; cx++) {
        int a0 = (int)((double)cx * em.w / GW), a1 = std::max(a0 + 1, (int)((double)(cx + 1) * em.w / GW));
        double acc = 0.0;
        int n = 0;
        for (int y = y0; y < std::min(y1, em.h); y++)
          for (int x = a0; x < std::min(a1, em.w); x++, n++) acc += lum_texel(x, y);
        double lum = n ? acc / n : 0.0;
        double w = lum * st;
        lum_celda[(size_t)cy * GW + cx] = w;
        fila[cy] += w;
        total += w;
        suma_sin += st;
      }
    }
    cdf_entorno.assign((size_t)GW * GH + GH, 0.0f);
    if (total > 1e-9) {
      double acum = 0.0;
      for (int cy = 0; cy < GH; cy++) {
        double acf = 0.0, den = (fila[cy] > 1e-12) ? fila[cy] : 1.0;
        for (int cx = 0; cx < GW; cx++) {
          acf += lum_celda[(size_t)cy * GW + cx];
          cdf_entorno[(size_t)cy * GW + cx] = (float)(acf / den);
        }
        acum += fila[cy];
        cdf_entorno[(size_t)GW * GH + cy] = (float)(acum / total);
      }
    } else {
      for (int cy = 0; cy < GH; cy++) {
        for (int cx = 0; cx < GW; cx++)
          cdf_entorno[(size_t)cy * GW + cx] = float(cx + 1) / float(GW);
        cdf_entorno[(size_t)GW * GH + cy] = float(cy + 1) / float(GH);
      }
    }
    double lum_media = (suma_sin > 1e-12) ? (total / suma_sin) : 0.0;
    Light L;
    L.tipo = 4;
    L.pos = Vec3(0, 0, 0);
    L.dir = Vec3(0, 0, 1);
    L.color = Vec3(1, 1, 1);
    L.rad = Vec3((float)lum_media, (float)lum_media, (float)lum_media);
    L.size = 0.0f;
    L.power = (float)(4.0 * M_PI * lum_media * M_PI);
    // BTR_ENV_NEE=0 deja el entorno solo por muestreo de BSDF (A/B del MIS)
    bool nee_entorno = !std::getenv("BTR_ENV_NEE") || std::atoi(std::getenv("BTR_ENV_NEE")) != 0;
    env_nee = nee_entorno;
    if (nee_entorno) {
      // la luz NO entra en s.lights: el shader la muestrea como tecnica propia
      // (una direccion por rebote), asi el MIS no depende de la CDF de luces
      std::printf("Entorno: %dx%d (tipo %d), lum media %.4f, NEE por importancia %dx%d\n",
                  em.w, em.h, em.tipo, lum_media, GW, GH);
    } else {
      std::printf("Entorno: %dx%d (tipo %d), lum media %.4f, sin NEE (solo BSDF)\n",
                  em.w, em.h, em.tipo, lum_media);
    }
  }

  // buffers
  const int NT = (int)tris.size(), NN = (int)nodos.size(), NL = (int)s.lights.size();
  Buffer b_tris, b_nodos, b_idx, b_mats, b_luces, b_params, b_out, b_blue, b_alb, b_nor, b_extra, b_pos, b_pases, b_luznodos;
  if (!crear_buffer(c, std::max<size_t>(16, sizeof(float) * 36 * NT),
                    VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_tris)) return false;
  if (!crear_buffer(c, std::max<size_t>(16, sizeof(NodoBVH) * NN),
                    VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_nodos)) return false;
  if (!crear_buffer(c, std::max<size_t>(16, sizeof(int) * idx.size()),
                    VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_idx)) return false;
  if (!crear_buffer(c, std::max<size_t>(16, sizeof(float) * 56 * s.mats.size()),
                    VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_mats)) return false;
  if (!crear_buffer(c, std::max<size_t>(16, sizeof(float) * 20 * std::max(1, NL)),
                    VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_luces)) return false;
  if (!crear_buffer(c, 12000, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_params)) return false;
  if (!crear_buffer(c, (size_t)w * h * 16, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_out)) return false;
  if (!crear_buffer(c, blue.size(), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_blue)) return false;
  std::memcpy(b_blue.map, blue.data(), blue.size());
  if (!crear_buffer(c, (size_t)w * h * 16, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_alb)) return false;
  if (!crear_buffer(c, (size_t)w * h * 16, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_nor)) return false;
  if (!crear_buffer(c, (size_t)w * h * 16, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_pos)) return false;
  // Cryptomatte: dos bloques (objeto y material) de `ranks` vec4 por pixel,
  // colgados despues de los 5 pases. Apagado por defecto: 0 bytes extra.
  // CryptoObject y CryptoMaterial son opciones separadas en Blender, con su
  // propio numero de capas: cada una se pide por su variable.
  auto ranks_env = [](const char *n) {
    return std::getenv(n) ? std::max(0, std::min(8, std::atoi(std::getenv(n)))) : 0;
  };
  const int crypto_obj = ranks_env("BTR_CRYPTO_OBJ");
  const int crypto_mat = ranks_env("BTR_CRYPTO_MAT");
  const bool mis_camino = std::getenv("BTR_DEBUG_MIS_CAMINO") != nullptr;
  const size_t pases_vec4 = (size_t)w * h * 5 + (size_t)w * h * (crypto_obj + crypto_mat) +
                            (mis_camino ? (size_t)w * h : 0);
  if (!crear_buffer(c, pases_vec4 * 16, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_pases)) return false;
  if (!crear_buffer(c, std::max<size_t>(16 * 4, 16 * 4 * (s.lights.size() * 2 + 1)),
                    VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_luznodos)) return false;
  // Texturas a VkImage (una imagen array por tamaño/formato, con mips).
  std::vector<BucketTex> buckets;
  std::vector<int> bucket_de, capa_de;
  int base_entorno = -1;   // base de la CDF del entorno dentro de `extra`
  int base_objetos = -1;   // base de la tabla de objetos dentro de `extra`
  int base_inst = -1;      // tabla de instancias (32 floats por instancia)
  int base_tlas = -1;      // nodos del TLAS (12 floats por nodo)
  int base_vm_i = -1, base_vm_c = -1;   // bases del bytecode de la VM
  if (!crear_texturas_vk(c, s, buckets, bucket_de, capa_de)) return false;
  {
    size_t texeles = 0;
    for (auto &bk : buckets) texeles += (size_t)bk.w * bk.h * bk.capas;
    std::fprintf(stderr, "[tex] %zu texturas en %zu imagenes (%zu texeles nivel 0)\n",
                 s.tex_metas.size(), buckets.size(), texeles);
  }

  // Un solo SSBO (la iGPU solo expone 11 bindings por stage):
  //   [0, NL)            CDF de potencias
  //   [NL, NL+nt*4)      metadatos por textura (w, h, capa, bucket)
  // Los pixeles ya no viven aca: van en las VkImage de arriba.
  {
    std::vector<float> extra;
    extra.resize((size_t)NL, 0.0f);
    float suma = 0.0f;
    for (int i = 0; i < NL; i++) suma += std::max(1e-6f, s.lights[i].power);
    float acc = 0.0f;
    for (int i = 0; i < NL; i++) {
      acc += std::max(1e-6f, s.lights[i].power) / suma;
      extra[i] = acc;
    }
    for (size_t i = 0; i < s.tex_metas.size(); i++) {
      bool vale = bucket_de[i] >= 0;
      extra.push_back(vale ? (float)s.tex_metas[i].w : 0.0f);
      extra.push_back(vale ? (float)s.tex_metas[i].h : 0.0f);
      extra.push_back(vale ? (float)capa_de[i] : 0.0f);
      extra.push_back(vale ? (float)bucket_de[i] : 0.0f);
    }
    // la CDF del entorno va al final; su base viaja en params.entorno.z
    if (!cdf_entorno.empty()) {
      base_entorno = (int)extra.size();
      extra.insert(extra.end(), cdf_entorno.begin(), cdf_entorno.end());
    }
    // Tabla de objetos (world_to_object + caja local): la usan las coordenadas
    // Object/Generated por objeto. Su base viaja en params.film.w.
    // BTR_SIN_OBJETOS=1 apaga la tabla: las coordenadas vuelven a resolverse con
    // la caja por material (comportamiento anterior). Sirve para el A/B.
    if (!s.objetos.empty() && !std::getenv("BTR_SIN_OBJETOS")) {
      base_objetos = (int)extra.size();
      extra.resize(extra.size() + 24 * s.objetos.size(), 0.0f);
      for (size_t i = 0; i < s.objetos.size(); i++) {
        const ObjXform &ob = s.objetos[i];
        float *o = extra.data() + base_objetos + i * 24;
        for (int k = 0; k < 12; k++) o[k] = ob.w2o[k];
        for (int k = 0; k < 3; k++) { o[12 + k] = ob.bmin[k]; o[15 + k] = ob.bmax[k]; }
      }
    }
    // Tabla de instancias: w2o, o2w, caja local, raiz del BLAS e id de objeto.
    if (!s.instancias.empty()) {
      base_inst = (int)extra.size();
      extra.resize(extra.size() + 32 * s.instancias.size(), 0.0f);
      for (size_t i = 0; i < s.instancias.size(); i++) {
        const InstanciaBLAS &ib = s.instancias[i];
        float *o = extra.data() + base_inst + i * 32;
        for (int k = 0; k < 12; k++) o[k] = ib.w2o[k];
        for (int k = 0; k < 12; k++) o[12 + k] = ib.o2w[k];
        for (int k = 0; k < 3; k++) { o[24 + k] = ib.bmin[k]; o[27 + k] = ib.bmax[k]; }
        o[30] = (ib.rango >= 0 && ib.rango < (int)s.blas_rangos.size())
                    ? (float)s.blas_rangos[ib.rango].raiz : -1.0f;
        o[31] = (float)ib.obj_id;
      }
    }
    if (!tlas.empty()) {
      base_tlas = (int)extra.size();
      extra.resize(extra.size() + 12 * tlas.size(), 0.0f);
      for (size_t i = 0; i < tlas.size(); i++) {
        float *o = extra.data() + base_tlas + i * 12;
        for (int k = 0; k < 3; k++) { o[k] = tlas[i].bmin[k]; o[4 + k] = tlas[i].bmax[k]; }
        o[3] = 0.0f; o[7] = 0.0f;
        for (int k = 0; k < 4; k++) o[8 + k] = (float)tlas[i].hijos[k];
      }
    }
    // VM de nodos: instrucciones (8 floats) y pool de constantes, al final.
    if (!s.vm_instr.empty()) {
      base_vm_i = (int)extra.size();
      extra.insert(extra.end(), s.vm_instr.begin(), s.vm_instr.end());
      base_vm_c = (int)extra.size();
      extra.insert(extra.end(), s.vm_const.begin(), s.vm_const.end());
    }
    if (extra.empty()) extra.push_back(0.0f);
    if (std::getenv("BTR_DEBUG_VM")) {
      std::fprintf(stderr, "[vm] base_i=%d base_c=%d instr=%zu const=%zu extra=%zu\n",
                   base_vm_i, base_vm_c, s.vm_instr.size(), s.vm_const.size(), extra.size());
      for (size_t i = 0; base_vm_i >= 0 && i + 8 <= s.vm_instr.size(); i += 8)
        std::fprintf(stderr, "[vm] i%zu: op=%g dst=%g s1=%g s2=%g s3=%g coff=%g\n", i / 8,
                     s.vm_instr[i], s.vm_instr[i + 1], s.vm_instr[i + 2], s.vm_instr[i + 3],
                     s.vm_instr[i + 4], s.vm_instr[i + 5]);
      for (size_t i = 0; i < s.vm_const.size(); i++)
        std::fprintf(stderr, "[vm] c%zu = %g\n", i, s.vm_const[i]);
      for (size_t i = 0; i < s.mats.size(); i++)
        std::fprintf(stderr, "[vm] mat %zu: off=%d cnt=%d out=%d\n", i, s.mats[i].vm_off,
                     s.mats[i].vm_cnt, s.mats[i].vm_out);
    }
    if (std::getenv("BTR_DEBUG_OBJ")) {
      std::fprintf(stderr, "[obj] objetos=%zu base=%d extra=%zu\n", s.objetos.size(), base_objetos,
                   extra.size());
      for (size_t k = 0; base_objetos >= 0 && k < s.objetos.size(); k++) {
        const float *o = extra.data() + base_objetos + k * 24;
        std::fprintf(stderr, "[obj] #%zu w2o %g %g %g %g | caja %g %g %g .. %g %g %g\n", k,
                     o[0], o[1], o[2], o[3], o[12], o[13], o[14], o[15], o[16], o[17]);
      }
      for (size_t i = 0; i < s.tris.size(); i += 12)
        std::fprintf(stderr, "[obj] tri %zu mat=%d obj=%d a=(%g %g %g)\n", i, s.tris[i].mat,
                     s.tris[i].obj, s.tris[i].a.x, s.tris[i].a.y, s.tris[i].a.z);
    }
    if (!crear_buffer(c, sizeof(float) * extra.size(),
                      VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, b_extra)) return false;
    std::memcpy(b_extra.map, extra.data(), sizeof(float) * extra.size());
    std::fprintf(stderr, "[tex] extra: %zu floats (%d luces, %zu texturas)\n",
                 extra.size(), NL, s.tex_metas.size());
  }

  // llenar tris: a,b,c,na,nb,nc + md(mat,0,0,0) = 7 vec4
  {
    float *p = (float *)b_tris.map;
    for (int i = 0; i < NT; i++) {
      const Tri &t = tris[i];
      // orden en GPU: a,b,c,na,nb,nc (24) | md (4) | uv0 (4) | uv1 (4)
      float v[36] = {t.a.x, t.a.y, t.a.z, 0, t.b.x, t.b.y, t.b.z, 0,
                     t.c.x, t.c.y, t.c.z, 0, t.na.x, t.na.y, t.na.z, 0,
                     t.nb.x, t.nb.y, t.nb.z, 0, t.nc.x, t.nc.y, t.nc.z, 0,
                     0, 0, 0, 0,
                     t.ua.x, t.ua.y, t.ub.x, t.ub.y,
                     t.uc.x, t.uc.y, (float)t.obj, 0};
      for (int k = 0; k < 36; k++) p[i * 36 + k] = v[k];
      ((uint32_t *)p)[i * 36 + 24] = (uint32_t)t.mat;
      ((uint32_t *)p)[i * 36 + 25] = 0;
      ((uint32_t *)p)[i * 36 + 26] = 0;
      ((uint32_t *)p)[i * 36 + 27] = 0;
    }
  }
  std::memcpy(b_nodos.map, nodos.data(), sizeof(NodoBVH) * NN);
  std::memcpy(b_idx.map, idx.data(), sizeof(int) * idx.size());
  {
    float *p = (float *)b_mats.map;
    for (size_t i = 0; i < s.mats.size(); i++) {
      const Material &m = s.mats[i];
      float v[56] = {m.base.x, m.base.y, m.base.z, 0, m.emi.x, m.emi.y, m.emi.z, m.emi_pow,
                     m.metallic, m.rough, m.subsurface, m.sss_radio,
                     m.transmision, m.ior, m.spec_level, 0,
                     (float)m.textura, (float)m.vm_off, (float)m.vm_cnt, (float)m.vm_out,
                     (float)m.normal_tex, (float)m.alpha_tex, m.alpha_corte, m.normal_strength,
                     (float)m.rough_tex, (float)m.vm2_off, (float)m.vm2_cnt, (float)m.vm2_out,
                     (float)m.metal_tex, (float)m.vm2_socket, 0, 0,
                     // BTR7: coat y sheen (4 vec4 mas)
                     m.coat_w, m.coat_rough, m.coat_ior, 0,
                     m.coat_tint.x, m.coat_tint.y, m.coat_tint.z, 0,
                     m.sheen_w, m.sheen_rough, 0, 0,
                     m.sheen_tint.x, m.sheen_tint.y, m.sheen_tint.z, 0,
                     // BTRD: transformacion de UV
                     m.uv_escala_u, m.uv_escala_v, m.uv_offset_u, m.uv_offset_v,
                     // BTRH: tercer programa de la VM (bump)
                     (float)m.vm3_off, (float)m.vm3_cnt, (float)m.vm3_out, m.bump_strength};
      for (int k = 0; k < 56; k++) p[i * 56 + k] = v[k];
    }
  }
  // 5 vec4 por luz: pos.w = forma (o area del triangulo), dir.w = size_y (o
  // cos del cono exterior del spot), color.w = spread (o cos interior), y
  // eje_u.w = radio de sombra suave.
  for (int i = 0; i < NL; i++) {
    float *p = (float *)b_luces.map + i * 20;
    const Light &L = s.lights[i];
    const bool tri = L.tipo >= 2.5f && L.tipo < 3.5f;
    const bool area = L.tipo < 0.5f;
    const bool spot = L.tipo >= 3.5f && L.tipo < 4.5f;
    float cos_out = spot ? std::cos(0.5f * std::max(0.001f, L.spot_size)) : 0.0f;
    float cos_in = spot ? std::cos(0.5f * std::max(0.001f, L.spot_size) *
                                  (1.0f - std::min(1.0f, std::max(0.0f, L.spot_blend))))
                        : 0.0f;
    float v[20] = {L.pos.x, L.pos.y, L.pos.z, tri ? L.size : (area ? (float)L.forma : 0.0f),
                   L.dir.x, L.dir.y, L.dir.z, tri ? 0.0f : (area ? L.size_y : cos_out),
                   L.color.x, L.color.y, L.color.z, tri ? 0.0f : (area ? L.spread : cos_in),
                   tri ? L.rad.x : L.power, tri ? L.rad.y : L.size, tri ? L.rad.z : L.angle,
                   (float)L.tipo,
                   L.eje_u.x, L.eje_u.y, L.eje_u.z, L.soft};
    for (int k = 0; k < 20; k++) p[k] = v[k];
  }
  {
    uint32_t *p = (uint32_t *)b_params.map;
    p[0] = (uint32_t)w; p[1] = (uint32_t)h; p[2] = (uint32_t)muestras;
    p[3] = (uint32_t)std::max(1, std::getenv("BTR_BOUNCES") ? std::atoi(std::getenv("BTR_BOUNCES")) : s.bounces);
    p[4] = (uint32_t)NT; p[5] = (uint32_t)NN; p[6] = (uint32_t)NL; p[7] = 1;
    float *f = (float *)b_params.map;
    f[8] = s.world.x; f[9] = s.world.y; f[10] = s.world.z; f[11] = s.world_pow;
    f[12] = s.cam.pos.x; f[13] = s.cam.pos.y; f[14] = s.cam.pos.z; f[15] = 0;
    f[16] = s.cam.target.x; f[17] = s.cam.target.y; f[18] = s.cam.target.z; f[19] = 0;
    f[20] = s.cam.up.x; f[21] = s.cam.up.y; f[22] = s.cam.up.z; f[23] = s.cam.fov;
    // medio volumetrico: sigma_t, albedo, anisotropia, altura de caida
    f[24] = std::getenv("BTR_FOG") ? (float)std::atof(std::getenv("BTR_FOG")) : 0.0f;
    f[25] = std::getenv("BTR_FOG_ALB") ? (float)std::atof(std::getenv("BTR_FOG_ALB")) : 1.0f;
    f[26] = std::getenv("BTR_NOCOMP") ? -777.0f
            : (std::getenv("BTR_FOG_G") ? (float)std::atof(std::getenv("BTR_FOG_G")) : 0.0f);
    f[27] = std::getenv("BTR_FOG_H") ? (float)std::atof(std::getenv("BTR_FOG_H")) : 0.0f;
    // cam2: apertura y foco (BTR8); los env vars mandan para pruebas
    f[28] = std::getenv("BTR_APERTURA") ? (float)std::atof(std::getenv("BTR_APERTURA")) : s.cam_apertura;
    f[29] = std::getenv("BTR_FOCO") ? (float)std::atof(std::getenv("BTR_FOCO")) : s.cam_foco;
    // cam2.z: clamp de fireflies por muestra (BTR_CLAMP)
    f[30] = std::getenv("BTR_CLAMP") ? (float)std::atof(std::getenv("BTR_CLAMP")) : 64.0f;
    // cam2.w: sesgo de LOD de texturas en octavas (0 = sin sesgo; +1 = un mip
    // mas borroso). Sirve para calibrar el footprint y para pedir mas nitidez.
    f[31] = std::getenv("BTR_TEX_LOD") ? (float)std::atof(std::getenv("BTR_TEX_LOD")) : 0.0f;
    // entorno: indice de textura, fuerza, base de la CDF y bandera
    f[32] = (float)s.tex_entorno;
    f[33] = s.world_pow;
    f[34] = (float)(base_entorno >= 0 ? base_entorno : 0);
    f[35] = (base_entorno >= 0) ? (env_nee ? 2.0f : 1.0f) : 0.0f;
    // ajustes: x = umbral de rugosidad para la emision de malla (por debajo la
    // NEE del triangulo se salta y la emision la trae el rayo de BSDF; 0 = NEE
    // siempre). Medido en escenas/backroom a 128 spp contra una referencia de
    // 1024: con 0.35 el RMSE SUBE de 0.029 a 0.053 (1.8x mas ruido) sin sesgo,
    // asi que la NEE sigue siendo la buena y el umbral queda como perilla de
    // experimento, apagado por defecto.
    // y = rugosidad minima en rebotes secundarios (path simplification, 0 = off),
    // z = jitter gaussiano del pixel (FIS) encendido, w = libre.
    f[36] = std::getenv("BTR_EMI_GLOSSY") ? (float)std::atof(std::getenv("BTR_EMI_GLOSSY")) : 0.0f;
    f[37] = std::getenv("BTR_ROUGH_MIN") ? (float)std::atof(std::getenv("BTR_ROUGH_MIN")) : 0.0f;
    f[38] = std::getenv("BTR_JITTER_GAUSS") ? (float)std::atof(std::getenv("BTR_JITTER_GAUSS")) : 1.0f;
    // clamp aparte para la contribucion indirecta (BTR_CLAMP_IND). Un firefly
    // de rebotes secundarios rara vez pasa de 1-2; la directa legitima puede
    // valer miles, por eso no pueden compartir el mismo limite.
    f[39] = std::getenv("BTR_CLAMP_IND") ? (float)std::atof(std::getenv("BTR_CLAMP_IND")) : 8.0f;
    // BTR_DEBUG_MIS=1: el pase `emi` sale con las pdf del MIS en lugar de luz
    // (R = 0.5+log2(pdf_nee)/12, G = 0.5+log2(pdf_bsdf)/12, B = peso). Sirve
    // para ver de que lado del MIS esta el desbalance; no es una imagen.
    // BTR_ADAPT: error relativo por pixel a partir del cual se deja de trazar
    // (0 = apagado). calidad.w va al final del bloque de params.
    if (std::getenv("BTR_ADAPT")) f[2347] = (float)std::atof(std::getenv("BTR_ADAPT"));
    // Cryptomatte y muestreo adaptativo no se llevan: el pixel que corta antes
    // deja de acumular ids, y la cobertura (conteo / muestras) saldria por
    // debajo de 1 en zonas ya convergidas. Con Cryptomatte pedido se apaga el
    // adaptativo; el coste es tiempo, no correctitud.
    if ((crypto_obj > 0 || crypto_mat > 0) && f[2347] > 0.0f) {
      std::fprintf(stderr, "Cryptomatte: muestreo adaptativo desactivado (la cobertura lo necesita)\n");
      f[2347] = 0.0f;
    }
    // luces por muestra: van al final del bloque (despues de proc[18*32]) para
    // no mover los indices de la cadena procedural
    // proc empieza en f[40] (ajustes ocupa 36..39): su bloque son 18*32*4 floats
    // 8/2 = comportamiento de siempre. Bajarlas acelera ~18% pero con muchas
    // luces pierde ~3% de energia (medido, sin explicacion todavia): no va por
    // defecto, queda como perilla.
    f[2344] = std::getenv("BTR_K1") ? (float)std::atof(std::getenv("BTR_K1")) : 8.0f;
    f[2345] = std::getenv("BTR_K2") ? (float)std::atof(std::getenv("BTR_K2")) : 2.0f;
    // cada cuantas pasadas se muestrea el AOV/AO (1 = todas)
    f[2346] = std::getenv("BTR_AOV_INTERVALO") ? (float)std::atof(std::getenv("BTR_AOV_INTERVALO")) : 4.0f;
    p[2348] = g_seed;
    p[2349] = s.transparent ? 1u : 0u;
    p[2350] = 0;
    p[2351] = (uint32_t)base_objetos;   // film.w: base de la tabla de objetos
    p[2352] = (uint32_t)base_vm_i;      // vm.x: base de instrucciones
    p[2353] = (uint32_t)base_vm_c;      // vm.y: base del pool de constantes
    p[2354] = (uint32_t)((base_vm_i >= 0 && !std::getenv("BTR_VM_OFF")) ? 1 : 0);
    p[2355] = std::getenv("BTR_VM_DEBUG") ? (uint32_t)std::atoi(std::getenv("BTR_VM_DEBUG")) : 0u;
    p[2356] = (uint32_t)((size_t)w * h * 5);                                  // base CryptoObject
    p[2357] = (uint32_t)crypto_obj;                                           // ranks objeto
    p[2358] = (uint32_t)((size_t)w * h * 5 + (size_t)w * h * crypto_obj);     // base CryptoMaterial
    p[2359] = (uint32_t)crypto_mat;                                           // ranks material
    p[2360] = (uint32_t)(base_inst >= 0 ? base_inst : 0);                     // tlas.x
    p[2361] = (uint32_t)s.instancias.size();                                  // tlas.y
    p[2362] = (uint32_t)(base_tlas >= 0 ? base_tlas : 0);                     // tlas.z
    p[2363] = (uint32_t)tlas.size();                                          // tlas.w
    p[2364] = (uint32_t)((size_t)w * h * 5 + (size_t)w * h * (crypto_obj + crypto_mat));  // dbg.x
    p[2365] = mis_camino ? 1u : 0u;                                           // dbg.y
    for (size_t i = 0; i < s.mats.size() && i < 32; i++)
      for (int k = 0; k < 72; k++) f[40 + i * 72 + k] = s.mats[i].proc[k];
  }

  // ---- Light BVH: hojas = luces, agrupadas por mediana en el eje mayor ----
  {
    struct NodoLuz {
      float mn[3] = {1e30f, 1e30f, 1e30f}, mx[3] = {-1e30f, -1e30f, -1e30f};
      float pot = 0.0f;
      float eje[3] = {0.0f, 0.0f, 1.0f};   // eje de emision promedio del nodo
      float cos_t = -1.0f;                 // apertura del cono (-1 = sin cono)
      int izq = -1, der = -1, luz = -1;
    };
    std::vector<NodoLuz> arbol;
    std::vector<int> ord(s.lights.size());
    std::iota(ord.begin(), ord.end(), 0);
    arbol.reserve(s.lights.size() * 2 + 1);

    // Ruta (bitmask) y profundidad de cada hoja en el arbol: con eso el shader
    // puede recalcular la probabilidad con la que la NEE habria elegido un
    // triangulo emisivo desde un punto, y ponderar el MIS del impacto.
    std::vector<uint32_t> ruta_luz(s.lights.size(), 0u);
    std::vector<uint32_t> prof_luz(s.lights.size(), 0u);
    std::function<int(int, int, uint32_t, uint32_t)> construir =
        [&](int a, int b, uint32_t ruta, uint32_t prof) -> int {
      NodoLuz n;
      for (int i = a; i < b; i++) {
        const Light &L = s.lights[ord[i]];
        // Un triangulo emisivo ocupa area: su caja tiene que cubrir los tres
        // vertices (pos/dir/color los guardan, ver el alta de luces tipo 3).
        // Con solo v0 la distancia minima de la caja a un punto sale corta y la
        // importancia elige ese nodo de mas, ademas de poder descartarlo antes
        // de tiempo con el cono.
        float c[4][3] = {{L.pos.x, L.pos.y, L.pos.z},
                         {L.dir.x, L.dir.y, L.dir.z},
                         {L.color.x, L.color.y, L.color.z},
                         {L.pos.x, L.pos.y, L.pos.z}};
        int np = (L.tipo >= 2.5f && L.tipo < 3.5f) ? 3 : 1;
        // Area rectangular/elipse: la caja tiene que cubrir las cuatro
        // esquinas, si no la distancia minima a un punto sale corta y la
        // importancia elige esa luz de mas.
        if (L.tipo < 0.5f && np == 1) {
          float nl[3] = {L.dir.x, L.dir.y, L.dir.z};
          float ln = std::sqrt(nl[0] * nl[0] + nl[1] * nl[1] + nl[2] * nl[2]);
          if (ln < 1e-6f) { nl[0] = 0; nl[1] = 0; nl[2] = -1; ln = 1; }
          for (int k = 0; k < 3; k++) nl[k] /= ln;
          float eu[3] = {L.eje_u.x, L.eje_u.y, L.eje_u.z};
          float le = std::sqrt(eu[0] * eu[0] + eu[1] * eu[1] + eu[2] * eu[2]);
          if (le < 1e-6f) { eu[0] = 1; eu[1] = 0; eu[2] = 0; le = 1; }
          for (int k = 0; k < 3; k++) eu[k] /= le;
          float ev[3] = {nl[1] * eu[2] - nl[2] * eu[1], nl[2] * eu[0] - nl[0] * eu[2],
                         nl[0] * eu[1] - nl[1] * eu[0]};
          float lv = std::sqrt(ev[0] * ev[0] + ev[1] * ev[1] + ev[2] * ev[2]);
          if (lv < 1e-6f) { ev[0] = 0; ev[1] = 1; ev[2] = 0; lv = 1; }
          for (int k = 0; k < 3; k++) ev[k] /= lv;
          const float hx = 0.5f * L.size, hy = 0.5f * L.size_y;
          const float p0[3] = {L.pos.x, L.pos.y, L.pos.z};
          for (int j = 0; j < 4; j++) {
            float sx = (j & 1) ? hx : -hx, sy = (j & 2) ? hy : -hy;
            for (int k = 0; k < 3; k++) c[j][k] = p0[k] + eu[k] * sx + ev[k] * sy;
          }
          np = 4;
        }
        for (int j = 0; j < np; j++)
          for (int k = 0; k < 3; k++) {
            n.mn[k] = std::min(n.mn[k], c[j][k]);
            n.mx[k] = std::max(n.mx[k], c[j][k]);
          }
        n.pot += L.power;
      }
      // Eje de emision promedio y cono que cubre TODAS las hojas del nodo.
      // Una luz de area emite en un hemisferio (apertura 90 grados) y una de
      // punto en todas las direcciones (sin cono): sin esto la importancia
      // elegia luces que apuntan al otro lado y solo gastaba rayos de sombra.
      double ax = 0, ay = 0, az = 0;
      bool omni = false;
      for (int i = a; i < b; i++) {
        const Light &L = s.lights[ord[i]];
        if (L.tipo >= 0.5f && L.tipo < 1.5f) { omni = true; continue; }
        if (L.tipo >= 2.5f && L.tipo < 3.5f) {
          // triangulo emisivo: emite solo por la cara de su normal geometrica
          // (el shader descarta cos_l <= 0), asi que el cono es un hemisferio.
          // Antes iba como "omni" y se gastaban rayos de sombra contra paneles
          // que apuntaban al otro lado.
          float e1[3] = {L.dir.x - L.pos.x, L.dir.y - L.pos.y, L.dir.z - L.pos.z};
          float e2[3] = {L.color.x - L.pos.x, L.color.y - L.pos.y, L.color.z - L.pos.z};
          float nx = e1[1] * e2[2] - e1[2] * e2[1];
          float ny = e1[2] * e2[0] - e1[0] * e2[2];
          float nz = e1[0] * e2[1] - e1[1] * e2[0];
          float ln = std::sqrt(nx * nx + ny * ny + nz * nz);
          if (ln < 1e-12f) { omni = true; continue; }
          float w = std::max(1e-6f, L.power);
          ax += w * nx / ln; ay += w * ny / ln; az += w * nz / ln;
          continue;
        }
        float l = std::sqrt(L.dir.x * L.dir.x + L.dir.y * L.dir.y + L.dir.z * L.dir.z);
        if (l < 1e-6f) { omni = true; continue; }
        float w = std::max(1e-6f, L.power);
        ax += w * L.dir.x / l; ay += w * L.dir.y / l; az += w * L.dir.z / l;
      }
      float la = (float)std::sqrt(ax * ax + ay * ay + az * az);
      if (omni || la < 1e-9f) {
        n.cos_t = -1.0f;
      } else {
        n.eje[0] = (float)(ax / la); n.eje[1] = (float)(ay / la); n.eje[2] = (float)(az / la);
        // semiapertura = max(angulo al eje + semiapertura propia de cada hoja)
        float mitad = 0.0f;
        for (int i = a; i < b; i++) {
          const Light &L = s.lights[ord[i]];
          if (L.tipo >= 0.5f && L.tipo < 1.5f) continue;   // punto: sin direccion
          if (L.tipo >= 2.5f && L.tipo < 3.5f) {
            // normal del triangulo: semiapertura de hemisferio
            float e1[3] = {L.dir.x - L.pos.x, L.dir.y - L.pos.y, L.dir.z - L.pos.z};
            float e2[3] = {L.color.x - L.pos.x, L.color.y - L.pos.y, L.color.z - L.pos.z};
            float nx = e1[1] * e2[2] - e1[2] * e2[1];
            float ny = e1[2] * e2[0] - e1[0] * e2[2];
            float nz = e1[0] * e2[1] - e1[1] * e2[0];
            float ln = std::sqrt(nx * nx + ny * ny + nz * nz);
            if (ln > 1e-12f) {
              float c = (nx * n.eje[0] + ny * n.eje[1] + nz * n.eje[2]) / ln;
              mitad = std::max(mitad, std::acos(std::min(1.0f, std::max(-1.0f, c))) + 1.5707963f);
            }
            continue;
          }
          float l = std::sqrt(L.dir.x * L.dir.x + L.dir.y * L.dir.y + L.dir.z * L.dir.z);
          if (l < 1e-6f) continue;
          float c = (L.dir.x * n.eje[0] + L.dir.y * n.eje[1] + L.dir.z * n.eje[2]) / l;
          float propia = 1.5707963f;                             // area: hemisferio
          if (L.tipo < 0.5f)
            propia = 0.5f * std::min(3.14159265f, std::max(0.02f, L.spread));
          else if (L.tipo >= 3.5f && L.tipo < 4.5f)
            propia = 0.5f * std::max(0.001f, L.spot_size);         // spot: su cono
          mitad = std::max(mitad, std::acos(std::min(1.0f, std::max(-1.0f, c))) + propia);
        }
        n.cos_t = std::cos(std::min(mitad, 3.14159265f));
      }
      int id = (int)arbol.size();
      arbol.push_back(n);
      if (b - a <= 1) {
        arbol[id].luz = (a < b) ? ord[a] : 0;
        if (a < b) { ruta_luz[ord[a]] = ruta; prof_luz[ord[a]] = prof; }
        return id;
      }
      int eje = 0;
      float mejor = -1.0f;
      for (int k = 0; k < 3; k++) {
        float e = arbol[id].mx[k] - arbol[id].mn[k];
        if (e > mejor) { mejor = e; eje = k; }
      }
      int mid = (a + b) / 2;
      // clave de orden: el centro del triangulo si es emisivo (con v0 se ordena
      // por una esquina y los paneles grandes quedan mal repartidos)
      auto clave = [&](const Light &L) -> float {
        float c = eje == 0 ? L.pos.x : (eje == 1 ? L.pos.y : L.pos.z);
        if (L.tipo >= 2.5f && L.tipo < 3.5f) {
          float c1 = eje == 0 ? L.dir.x : (eje == 1 ? L.dir.y : L.dir.z);
          float c2 = eje == 0 ? L.color.x : (eje == 1 ? L.color.y : L.color.z);
          c = (c + c1 + c2) / 3.0f;
        }
        return c;
      };
      std::nth_element(ord.begin() + a, ord.begin() + mid, ord.begin() + b,
                       [&](int x, int y) {
                         return clave(s.lights[x]) < clave(s.lights[y]);
                       });
      int iz = construir(a, mid, ruta, prof + 1);
      // der = bit a 1 en la profundidad actual (mismo convenio que el shader)
      int de = construir(mid, b, ruta | (1u << prof), prof + 1);
      arbol[id].izq = iz;
      arbol[id].der = de;
      return id;
    };

    if (!s.lights.empty()) {
      construir(0, (int)s.lights.size(), 0u, 0u);
    } else {
      NodoLuz n;
      n.luz = 0;
      arbol.push_back(n);
    }

    std::vector<float> datos(arbol.size() * 16, 0.0f);
    for (size_t i = 0; i < arbol.size(); i++) {
      float *d = &datos[i * 16];
      d[0] = arbol[i].mn[0]; d[1] = arbol[i].mn[1]; d[2] = arbol[i].mn[2];
      d[3] = arbol[i].pot;
      d[4] = arbol[i].mx[0]; d[5] = arbol[i].mx[1]; d[6] = arbol[i].mx[2];
      d[7] = arbol[i].cos_t;
      d[8] = (float)arbol[i].izq; d[9] = (float)arbol[i].der; d[10] = (float)arbol[i].luz;
      d[12] = arbol[i].eje[0]; d[13] = arbol[i].eje[1]; d[14] = arbol[i].eje[2];
    }
    std::memcpy(b_luznodos.map, datos.data(),
                std::min((size_t)b_luznodos.size, datos.size() * sizeof(float)));
    // Ruta -> Tri.md (md.x es el material). md.z guarda prof+1 para que 0
    // signifique "no esta en el arbol" (p.ej. paso el tope MAX_EMI) y el shader
    // no lo trate como si la NEE siempre lo encontrara.
    // La ruta tambien va en la luz (color.w = ruta, dir.w = prof): asi la NEE
    // puede recalcular con pdf_luz_bvh() la MISMA pdf que usara el impacto, y
    // los dos pesos suman 1 exacto aunque la probabilidad del arbol y la
    // recalculada no coincidan al 100%.
    {
      float *lp = (float *)b_luces.map;
      for (size_t li = 0; li < s.lights.size() && li < tri_de_luz.size(); li++) {
        if (tri_de_luz[li] < 0) continue;
        lp[li * 20 + 7] = (float)prof_luz[li];    // dir.w
        lp[li * 20 + 11] = (float)ruta_luz[li];   // color.w
      }
    }
    {
      uint32_t *tp = (uint32_t *)b_tris.map;
      int n_emi = 0;
      for (size_t li = 0; li < s.lights.size() && li < tri_de_luz.size(); li++) {
        int t = tri_de_luz[li];
        if (t < 0 || t >= (int)s.tris.size()) continue;
        tp[t * 36 + 25] = ruta_luz[li];
        tp[t * 36 + 26] = prof_luz[li] + 1u;
        n_emi++;
      }
      if (n_emi) std::printf("MIS de emisivos: %d triangulos con ruta en el Light BVH\n", n_emi);
    }
    std::printf("Light BVH: %zu luces, %zu nodos\n", s.lights.size(), arbol.size());
  }

  // Geometria, BVH, materiales, luces y texturas a VRAM
  for (Buffer *bb : {&b_tris, &b_nodos, &b_idx, &b_mats, &b_luces, &b_extra, &b_blue, &b_luznodos})
    mover_a_vram(c, *bb);

  VkDescriptorBufferInfo infos[14] = {{b_tris.buf, 0, VK_WHOLE_SIZE}, {b_nodos.buf, 0, VK_WHOLE_SIZE},
                                     {b_idx.buf, 0, VK_WHOLE_SIZE}, {b_mats.buf, 0, VK_WHOLE_SIZE},
                                     {b_luces.buf, 0, VK_WHOLE_SIZE}, {b_params.buf, 0, VK_WHOLE_SIZE},
                                     {b_out.buf, 0, VK_WHOLE_SIZE}, {b_blue.buf, 0, VK_WHOLE_SIZE},
                                     {b_alb.buf, 0, VK_WHOLE_SIZE}, {b_nor.buf, 0, VK_WHOLE_SIZE},
                                     {b_extra.buf, 0, VK_WHOLE_SIZE}, {b_pos.buf, 0, VK_WHOLE_SIZE},
                                     {b_pases.buf, 0, VK_WHOLE_SIZE}, {b_luznodos.buf, 0, VK_WHOLE_SIZE}};
  VkWriteDescriptorSet escrituras[14 + 8]{};
  for (int i = 0; i < 14; i++) {
    escrituras[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
    escrituras[i].dstSet = c.dset;
    escrituras[i].dstBinding = (uint32_t)i;
    escrituras[i].descriptorCount = 1;
    escrituras[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
    escrituras[i].pBufferInfo = &infos[i];
  }
  // bindings 14..21: texturas. Los buckets que la escena no usa apuntan a una
  // 1x1 blanca para que todo binding declarado en el layout tenga descriptor.
  VkImageView vista_blanca = VK_NULL_HANDLE;
  crear_blanca(c, vista_blanca);
  VkDescriptorImageInfo imgs[8]{};
  for (int i = 0; i < 8; i++) {
    VkImageView v = vista_blanca;
    if (i < (int)buckets.size() && buckets[i].view != VK_NULL_HANDLE) v = buckets[i].view;
    imgs[i].sampler = c.sampler_tex;
    imgs[i].imageView = v;
    imgs[i].imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    escrituras[14 + i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
    escrituras[14 + i].dstSet = c.dset;
    escrituras[14 + i].dstBinding = (uint32_t)(14 + i);
    escrituras[14 + i].descriptorCount = 1;
    escrituras[14 + i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
    escrituras[14 + i].pImageInfo = &imgs[i];
  }
  vkUpdateDescriptorSets(c.dev, 14 + 8, escrituras, 0, nullptr);

  VkCommandBufferAllocateInfo cbai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
  cbai.commandPool = c.pool;
  cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
  cbai.commandBufferCount = 1;
  VkCommandBuffer cb;
  VK_CHECK(vkAllocateCommandBuffers(c.dev, &cbai, &cb));
  // Un dispatch gigante cuelga el driver de la iGPU (device lost). Se hacen
  // pasadas cortas de 1 muestra y se acumula en el buffer de salida.
  VkFenceCreateInfo fci{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
  VkFence fence;
  VK_CHECK(vkCreateFence(c.dev, &fci, nullptr, &fence));

  uint32_t *pp = (uint32_t *)b_params.map;
  int por_pasada = std::getenv("BTR_POR_PASADA") ? std::atoi(std::getenv("BTR_POR_PASADA")) : 4;
  if (por_pasada < 1) por_pasada = 1;
  if (por_pasada > 32) por_pasada = 32;
  uint32_t pasadas = (uint32_t)((muestras + por_pasada - 1) / por_pasada);
  pp[2] = (uint32_t)por_pasada;

  for (uint32_t k = 0; k < pasadas; k++) {
    pp[7] = k + 1;
    pp[2] = (uint32_t)std::min(por_pasada, muestras - (int)k * por_pasada);
    pp[2350] = k * (uint32_t)por_pasada;
    VkCommandBufferAllocateInfo cbai2{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
    cbai2.commandPool = c.pool;
    cbai2.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    cbai2.commandBufferCount = 1;
    VkCommandBuffer cb2;
    VK_CHECK(vkAllocateCommandBuffers(c.dev, &cbai2, &cb2));
    VkCommandBufferBeginInfo bi2{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    bi2.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
    vkBeginCommandBuffer(cb2, &bi2);
    vkCmdBindPipeline(cb2, VK_PIPELINE_BIND_POINT_COMPUTE, c.pipeline);
    vkCmdBindDescriptorSets(cb2, VK_PIPELINE_BIND_POINT_COMPUTE, c.playout, 0, 1, &c.dset, 0, nullptr);
    vkCmdDispatch(cb2, (uint32_t)((w + 7) / 8), (uint32_t)((h + 7) / 8), 1);
    vkEndCommandBuffer(cb2);

    VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
    si.commandBufferCount = 1;
    si.pCommandBuffers = &cb2;
    VK_CHECK(vkQueueSubmit(c.cola, 1, &si, fence));
    VK_CHECK(vkWaitForFences(c.dev, 1, &fence, VK_TRUE, UINT64_MAX));
    VK_CHECK(vkResetFences(c.dev, 1, &fence));
    vkFreeCommandBuffers(c.dev, c.pool, 1, &cb2);
    if (k % 8 == 0 || k + 1 == pasadas) {
      std::printf("  pasada %u/%u\r", k + 1, pasadas);
      std::fflush(stdout);
    }
  }
  std::printf("\n");
  vkDestroyFence(c.dev, fence, nullptr);
  vkFreeCommandBuffers(c.dev, c.pool, 1, &cb);

  // leer, promediar y tonemapear
  std::vector<float> hdr((size_t)w * h * 4);
  std::memcpy(hdr.data(), b_out.map, hdr.size() * sizeof(float));
  float inv = 1.0f / (float)muestras;
  for (auto &v : hdr) v *= inv;
  std::vector<float> hdr_crudo = hdr;   // sin denoise: es lo que va al EXR
  // Varianza real por pixel: el shader acumula L y L^2 en el mismo vec4, asi que
  // mean(L^2)-mean(L)^2 es la varianza de Monte Carlo sin gastar otro buffer por
  // pixel durante el render. coeff. de variacion = sigma/media, acotado a 4.
  std::vector<float> varianza((size_t)w * h, 0.0f);
  const char *dv = std::getenv("BTR_DENOISE_VAR");
  bool usar_var = !(dv && std::atoi(dv) == 0);
  for (size_t i = 0; i < (size_t)w * h && usar_var; i++) {
    float L = 0.2126f * hdr[i * 4] + 0.7152f * hdr[i * 4 + 1] + 0.0722f * hdr[i * 4 + 2];
    float v = hdr[i * 4 + 3] - L * L;
    varianza[i] = (L > 1e-5f && v > 0.0f) ? std::min(4.0f, std::sqrt(v) / L) : 0.0f;
  }
  // La varianza por pixel tambien es ruidosa (sale de restar dos promedios): un
  // pixel donde salio subestimada deja una mota sin filtrar. Un blur 3x3 la
  // estabiliza sin cambiar donde filtra (Disney Hyperion 5.1.6).
  auto suavizar_var = [&](std::vector<float> &vv) {
    std::vector<float> vtmp = vv;
    for (int y = 0; y < h; y++)
      for (int x = 0; x < w; x++) {
        float ac = 0.0f, wc = 0.0f;
        for (int dy = -1; dy <= 1; dy++)
          for (int dx = -1; dx <= 1; dx++) {
            int xx = x + dx, yy = y + dy;
            if (xx < 0 || yy < 0 || xx >= w || yy >= h) continue;
            float ww = (dx == 0 && dy == 0) ? 2.0f : 1.0f;
            ac += vtmp[(size_t)yy * w + xx] * ww;
            wc += ww;
          }
        vv[(size_t)y * w + x] = ac / wc;
      }
  };
  if (usar_var) suavizar_var(varianza);
  // AOVs del primer impacto (se usan para el denoiser y para el EXR)
  std::vector<float> aov_alb((size_t)w * h * 4), aov_nor((size_t)w * h * 4);
  std::memcpy(aov_alb.data(), b_alb.map, aov_alb.size() * sizeof(float));
  std::memcpy(aov_nor.data(), b_nor.map, aov_nor.size() * sizeof(float));
  // los AOV se acumularon en algunas pasadas: promedio y normal
  {
    int intervalo = std::getenv("BTR_AOV_INTERVALO") ? std::atoi(std::getenv("BTR_AOV_INTERVALO")) : 4;
    if (intervalo < 1) intervalo = 1;
    uint32_t veces = (pasadas + (uint32_t)intervalo - 1) / (uint32_t)intervalo;
    float inv = 1.0f / (float)std::max(1u, veces);
    for (size_t k = 0; k < (size_t)w * h; k++) {
      for (int c = 0; c < 4; c++) { aov_alb[k * 4 + c] *= inv; aov_nor[k * 4 + c] *= inv; }
      float nx = aov_nor[k * 4], ny = aov_nor[k * 4 + 1], nz = aov_nor[k * 4 + 2];
      float l = std::sqrt(nx * nx + ny * ny + nz * nz);
      if (l > 1e-6f) { aov_nor[k * 4] = nx / l; aov_nor[k * 4 + 1] = ny / l; aov_nor[k * 4 + 2] = nz / l; }
    }
    // El denoiser de GPU lee los mismos buffers, no las copias de CPU. Si no se
    // devuelven promediados: nor[] llega con longitud ~veces, asi que el filtro
    // de bordes por normal (dot < 0.9) nunca dispara, y alb[] llega multiplicado
    // por veces, asi que da > 0.20 rechaza casi todos los vecinos y queda grano
    // justo en las superficies con textura.
    std::memcpy(b_alb.map, aov_alb.data(), aov_alb.size() * sizeof(float));
    std::memcpy(b_nor.map, aov_nor.data(), aov_nor.size() * sizeof(float));
  }
  std::vector<float> aov_pos((size_t)w * h * 4);
  std::memcpy(aov_pos.data(), b_pos.map, aov_pos.size() * sizeof(float));
  {
    const char *dbg = std::getenv("BTR_EMI_GLOSSY");
    if (dbg && std::atof(dbg) > 0.0005 && std::atof(dbg) < 0.01) {
      // ratio p_sel/pdf_luz_bvh() del mismo muestreo, leido del buffer de
      // posiciones (crudo: ni pases, ni exposicion, ni clamp de fireflies)
      std::vector<float> v;
      for (size_t i = 0; i < (size_t)w * h; i++)
        if (aov_pos[i * 4 + 2] > 1e6f && aov_pos[i * 4 + 1] > 0.0f)
          v.push_back(aov_pos[i * 4] / aov_pos[i * 4 + 1]);
      double pbh = 0.0, pbn = 0.0;
      for (size_t i = 0; i < (size_t)w * h; i++)
        if (aov_pos[i * 4 + 2] > 1e6f) { pbh += aov_pos[i * 4]; pbn += aov_pos[i * 4 + 1]; }
      double s = 0.0;
      for (float x : v) s += x;
      float mediana = 0.0f;
      if (!v.empty()) {
        std::nth_element(v.begin(), v.begin() + v.size() / 2, v.end());
        mediana = v[v.size() / 2];
      }
      std::printf("DEBUG MIS: %zu px  ratio media %.3f  mediana %.3f  pb_impacto %.4f  pb_nee %.4f\n",
                  v.size(), v.empty() ? 0.0 : s / (double)v.size(), mediana,
                  v.empty() ? 0.0 : pbh / (double)v.size(),
                  v.empty() ? 0.0 : pbn / (double)v.size());
    }
  }
  std::vector<float> aov_pases((size_t)w * h * 5 * 4);
  std::memcpy(aov_pases.data(), b_pases.map, aov_pases.size() * sizeof(float));
  if (std::getenv("BTR_CRYPTO_DEBUG") && (crypto_obj > 0 || crypto_mat > 0)) {
    const float *cr = (const float *)b_pases.map + (size_t)w * h * 5 * 4;
    const float *cm = cr + (size_t)w * h * crypto_obj * 4;
    const float total = (float)muestras;
    for (int k = 0; k < 3; k++) {
      size_t ip = (size_t)(h / 2) * w + (size_t)w / 2 + (size_t)k * 17;
      std::printf("CRYPTO px %zu obj:", ip);
      for (int v = 0; v < crypto_obj; v++) {
        const float *q = cr + ip * (size_t)crypto_obj * 4 + v * 4;
        std::printf(" (%d %.2f)(%d %.2f)", (int)q[0], q[1] / total, (int)q[2], q[3] / total);
      }
      std::printf(" | mat:");
      for (int v = 0; v < crypto_mat; v++) {
        const float *q = cm + ip * (size_t)crypto_mat * 4 + v * 4;
        std::printf(" (%d %.2f)(%d %.2f)", (int)q[0], q[1] / total, (int)q[2], q[3] / total);
      }
      std::printf("\n");
    }
  }
  for (auto &v : aov_pases) v *= inv;   // mismo promedio que el beauty
  // Varianza POR LOBULO: el shader acumula sum(L^2) de la difusa en el .w del
  // pase dif_dir y la del especular en el .w de esp_dir. Filtrar los dos con la
  // misma varianza hacia que un reflejo ruidoso inflara la de la difusa y el
  // denoiser borrara la textura de la pared.
  std::vector<float> var_dif((size_t)w * h, 0.0f), var_esp((size_t)w * h, 0.0f);
  if (usar_var) {
    for (size_t i = 0; i < (size_t)w * h; i++) {
      // El .w de cada pase guarda sum((dir+ind)^2), no sum(dir^2): la media con
      // la que se normaliza tiene que ser la MISMA que se elevo al cuadrado, o
      // la resta no es una varianza de nada. Medido a 64 spp: cornell 93,45 ->
      // 93,39 de media y 3,85 -> 3,61 de detalle de alta frecuencia; vidrio
      // identico. El efecto visual es neutro (ligeramente mas suave), se deja
      // por coherencia dimensional, no porque se note.
      const float *pd = &aov_pases[i * 20 + 0];
      const float *pdi = &aov_pases[i * 20 + 4];
      const float *ps = &aov_pases[i * 20 + 8];
      const float *psi = &aov_pases[i * 20 + 12];
      float Ld = 0.2126f * (pd[0] + pdi[0]) + 0.7152f * (pd[1] + pdi[1]) + 0.0722f * (pd[2] + pdi[2]);
      float Ls = 0.2126f * (ps[0] + psi[0]) + 0.7152f * (ps[1] + psi[1]) + 0.0722f * (ps[2] + psi[2]);
      float vd = pd[3] - Ld * Ld;
      float ve = ps[3] - Ls * Ls;
      var_dif[i] = (Ld > 1e-5f && vd > 0.0f) ? std::min(4.0f, std::sqrt(vd) / Ld) : 0.0f;
      var_esp[i] = (Ls > 1e-5f && ve > 0.0f) ? std::min(4.0f, std::sqrt(ve) / Ls) : 0.0f;
    }
    suavizar_var(var_dif);
    suavizar_var(var_esp);
  } else {
    var_dif = varianza;
    var_esp = varianza;
  }
  // El cuarto canal de salida era L^2. Ya se calculo la varianza: reemplazar
  // por cobertura real, independiente del intervalo de los AOV y del denoiser.
  for (size_t i = 0; i < (size_t)w * h; i++)
    hdr_crudo[i * 4 + 3] = hdr[i * 4 + 3] = std::clamp(aov_pases[i * 20 + 19], 0.0f, 1.0f);
  {
    const char *dn = std::getenv("BTR_DENOISE");
    if (!dn || std::atoi(dn) != 0) {
      const char *cpu_e = std::getenv("BTR_DENOISE_CPU");
      bool cpu = cpu_e && std::atoi(cpu_e) != 0;
      const char *it_e = std::getenv("BTR_DENOISE_ITER");
      int iters_dn = it_e ? std::atoi(it_e) : 5;
      if (iters_dn < 1) iters_dn = 1;
      // Difusa y especular por separado: la difusa es suave y aguanta la cadena
      // completa; un reflejo nitido (el metal del backroom, un vidrio) se borronea
      // si se le aplican las mismas 5 iteraciones. La emision viaja con la
      // especular: un emisor visto por un rebote es un reflejo.
      bool separar = !(std::getenv("BTR_DENOISE_JUNTO") &&
                       std::atoi(std::getenv("BTR_DENOISE_JUNTO")) != 0);
      auto t0 = std::chrono::steady_clock::now();
      bool okd = true;
      if (separar) {
        std::vector<float> dif(hdr.size(), 0.0f), esp(hdr.size(), 0.0f);
        for (size_t i = 0; i < (size_t)w * h; i++) {
          for (int k = 0; k < 3; k++) {
            const float *p = &aov_pases[i * 20 + k];
            float d = p[0] + p[4];          // dif_dir + dif_ind
            float a = aov_alb[i * 4 + k];
            dif[i * 4 + k] = d / (a > 0.01f ? a : 0.01f);   // demodulada
            // la emision NO entra al filtro: los tubos vistos por la camara son
            // deterministas y filtrarlos les come el borde. Se suman al final.
            esp[i * 4 + k] = p[8] + p[12];                  // esp_dir + esp_ind
          }
          dif[i * 4 + 3] = esp[i * 4 + 3] = hdr[i * 4 + 3];
        }
        Buffer b_alb_uno;
        bool hay_blanco = false;
        if (!cpu && crear_buffer(c, dif.size() * sizeof(float), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT,
                                 b_alb_uno)) {
          std::vector<float> uno((size_t)w * h * 4, 1.0f);
          std::memcpy(b_alb_uno.map, uno.data(), uno.size() * sizeof(float));
          hay_blanco = true;
        }
        // difusa: cadena completa; especular: 60% de las iteraciones y sin guia
        // de albedo (el reflejo no se modula por el color base, ahi solo manda
        // la normal). Con 2 el grano especular sobrevivia; 3 con el prepaso
        // arreglado limpia sin borrar el reflejo.
        int it_esp = std::max(2, (int)(iters_dn * 1.0f));
        // La varianza pesa igual en los dos pases: se probo 0.35 en el
        // especular para "cuidar el reflejo" y solo dejaba motas sueltas.
        const float peso_var_esp = 1.0f;
        // Un espejo pulido no se filtra: se guarda el especular crudo antes de
        // tocar el buffer y luego se repone donde la rugosidad del primer
        // impacto es menor que BTR_DENOISE_ROUGH (0,05). En GPU el shader ya lo
        // hace; esto cubre el camino de CPU y deja el mismo resultado.
        const char *rg = std::getenv("BTR_DENOISE_ROUGH");
        float rough_espejo = rg ? (float)std::atof(rg) : 0.05f;
        std::vector<float> esp_orig = esp;
        okd = (!cpu && hay_blanco)
                  ? denoise_gpu(c, b_alb, b_nor, dif, w, h, iters_dn, &var_dif, 1.0f) : false;
        if (!okd) denoise_atrous(dif, aov_alb, aov_nor, w, h, iters_dn, &var_dif, 1.0f);
        bool okd2 = (!cpu && hay_blanco)
                        ? denoise_gpu(c, b_alb_uno, b_nor, esp, w, h, it_esp, &var_esp,
                                      peso_var_esp, &b_pos, rough_espejo, 0.08f) : false;
        if (!okd2) denoise_atrous(esp, aov_alb, aov_nor, w, h, it_esp, &var_esp, peso_var_esp);
        if (rough_espejo > 0.0f)
          for (size_t i = 0; i < (size_t)w * h; i++)
            if (aov_pos[i * 4 + 3] < rough_espejo)
              for (int k = 0; k < 3; k++) esp[i * 4 + k] = esp_orig[i * 4 + k];
        if (hay_blanco) {
          vkDestroyBuffer(c.dev, b_alb_uno.buf, nullptr);
          vkFreeMemory(c.dev, b_alb_uno.mem, nullptr);
        }
        for (size_t i = 0; i < (size_t)w * h; i++) {
          for (int k = 0; k < 3; k++) {
            float a = aov_alb[i * 4 + k];
            hdr[i * 4 + k] = dif[i * 4 + k] * (a > 0.01f ? a : 0.01f) + esp[i * 4 + k] +
                             aov_pases[i * 20 + 16 + k];   // + emision sin filtrar
          }
        }
        okd = okd && okd2;
      } else {
        // camino de antes: todo junto y demodulado por albedo
        std::vector<float> ilum(hdr.size());
        for (size_t i = 0; i < (size_t)w * h; i++) {
          for (int k = 0; k < 3; k++) {
            float a = aov_alb[i * 4 + k];
            ilum[i * 4 + k] = hdr[i * 4 + k] / (a > 0.01f ? a : 0.01f);
          }
          ilum[i * 4 + 3] = hdr[i * 4 + 3];
        }
        okd = (!cpu) ? denoise_gpu(c, b_alb, b_nor, ilum, w, h, iters_dn, &varianza) : false;
        if (!okd) denoise_atrous(ilum, aov_alb, aov_nor, w, h, iters_dn, &varianza);
        for (size_t i = 0; i < (size_t)w * h; i++) {
          for (int k = 0; k < 3; k++) {
            float a = aov_alb[i * 4 + k];
            hdr[i * 4 + k] = ilum[i * 4 + k] * (a > 0.01f ? a : 0.01f);
          }
          hdr[i * 4 + 3] = ilum[i * 4 + 3];
        }
      }
      double ms = std::chrono::duration<double, std::milli>(
                      std::chrono::steady_clock::now() - t0).count();
      const char *ff_e = std::getenv("BTR_FIREFLY");
      bool con_ff = !(ff_e && std::atoi(ff_e) == 0);
      std::printf("Denoise: %s, %d iteraciones%s%s, %.1f ms%s\n",
                  okd ? "GPU" : "CPU", iters_dn,
                  separar ? " (difusa) + especular aparte" : "",
                  con_ff ? " + prepaso anti-firefly" : "", ms,
                  cpu ? " (forzado por BTR_DENOISE_CPU)" : (okd ? "" : " (fallback)"));
    }
  }
  for (size_t i = 0; i < (size_t)w * h; i++) {
    hdr[i * 4 + 3] = hdr_crudo[i * 4 + 3];
    if (hdr[i * 4 + 3] == 0.0f)
      for (int k = 0; k < 3; k++) hdr[i * 4 + k] = 0.0f;
  }
  const std::vector<float> hdr_denoised = hdr; // antes de efectos artisticos
  // Motion vector de camara: se proyecta la posicion world con la camara actual
  // y con la del frame anterior. En un render estatico el delta es cero.
  std::vector<float> motion((size_t)w * h * 2, 0.0f);
  {
    auto proyectar = [](const Camera &c, const Vec3 &p, int w, int h, float &u, float &v) {
      Vec3 fw{c.target.x - c.pos.x, c.target.y - c.pos.y, c.target.z - c.pos.z};
      float lf = std::sqrt(fw.x * fw.x + fw.y * fw.y + fw.z * fw.z);
      if (lf < 1e-8f) return false;
      fw.x /= lf; fw.y /= lf; fw.z /= lf;
      Vec3 rt{fw.y * c.up.z - fw.z * c.up.y, fw.z * c.up.x - fw.x * c.up.z,
              fw.x * c.up.y - fw.y * c.up.x};
      float lr = std::sqrt(rt.x * rt.x + rt.y * rt.y + rt.z * rt.z);
      if (lr < 1e-8f) return false;
      rt.x /= lr; rt.y /= lr; rt.z /= lr;
      Vec3 up2{rt.y * fw.z - rt.z * fw.y, rt.z * fw.x - rt.x * fw.z,
               rt.x * fw.y - rt.y * fw.x};
      Vec3 d{p.x - c.pos.x, p.y - c.pos.y, p.z - c.pos.z};
      float z = d.x * fw.x + d.y * fw.y + d.z * fw.z;
      if (z <= 1e-6f) return false;
      float th = std::tan(c.fov * 0.5f);
      float asp = (float)w / (float)h;
      float x = (d.x * rt.x + d.y * rt.y + d.z * rt.z) / (z * th * asp);
      float y = (d.x * up2.x + d.y * up2.y + d.z * up2.z) / (z * th);
      u = x * 0.5f + 0.5f;
      v = 1.0f - (y * 0.5f + 0.5f);
      return true;
    };
    int movidos = 0;
    for (size_t i = 0; i < (size_t)w * h; i++) {
      float uc, vc, up_, vp;
      Vec3 p{aov_pos[i * 4], aov_pos[i * 4 + 1], aov_pos[i * 4 + 2]};
      if (aov_pos[i * 4 + 3] <= 0.0f) continue;
      if (!proyectar(s.cam, p, w, h, uc, vc)) continue;
      if (!proyectar(s.cam_prev, p, w, h, up_, vp)) continue;
      motion[i * 2 + 0] = (uc - up_) * (float)w;
      motion[i * 2 + 1] = (vc - vp) * (float)h;
      if (std::fabs(motion[i * 2 + 0]) + std::fabs(motion[i * 2 + 1]) > 0.01f) movidos++;
    }
    std::printf("Motion: %d pixeles con desplazamiento\n", movidos);
  }

  if (!g_ruta_exr.empty()) {
    // Las dos imagenes son scene-linear antes de cualquier efecto artistico.
    const float *crypto_raw = (const float *)b_pases.map + (size_t)w * h * 5 * 4;
    bool okx = escribir_exr(g_ruta_exr.c_str(), w, h, hdr_crudo, hdr_denoised,
                            aov_alb, aov_nor, aov_pos, aov_pases, motion,
                            crypto_raw, crypto_obj, crypto_mat, muestras,
                            s.nombres_obj, s.nombres_mat);
    std::printf(okx ? "EXR: %s\n" : "ERROR al escribir el EXR: %s\n", g_ruta_exr.c_str());
    if (!okx) return false;
  }
  if (mis_camino) {
    // Instrumento del MIS de emisivos: una linea por pixel que recibio algo de
    // alguna de las dos tecnicas. `peso_*` es lo que habria aplicado la
    // heuristica de potencia; los pixeles con las DOS tecnicas dicen si el
    // +25% viene de doble conteo o de un peso mal puesto.
    const size_t base_mc = (size_t)w * h * 5 + (size_t)w * h * (crypto_obj + crypto_mat);
    const float *mc = (const float *)b_pases.map + base_mc * 4;
    const char *ruta_csv = std::getenv("BTR_MIS_CSV");
    std::string destino = ruta_csv ? ruta_csv : "mis_camino.csv";
    FILE *fc = std::fopen(destino.c_str(), "w");
    if (fc) {
      std::fprintf(fc, "x,y,nee_eventos,peso_nee,bsdf_eventos,peso_bsdf\n");
      int con_nee = 0, con_bsdf = 0, con_dos = 0;
      double suma_nee = 0.0, suma_bsdf = 0.0;
      for (int y = 0; y < h; y++)
        for (int x = 0; x < w; x++) {
          const float *q = mc + ((size_t)y * w + x) * 4;
          if (q[0] <= 0.0f && q[2] <= 0.0f) continue;
          std::fprintf(fc, "%d,%d,%.0f,%.4f,%.0f,%.4f\n", x, y, q[0], q[1], q[2], q[3]);
          if (q[0] > 0.0f) { con_nee++; suma_nee += q[1]; }
          if (q[2] > 0.0f) { con_bsdf++; suma_bsdf += q[3]; }
          if (q[0] > 0.0f && q[2] > 0.0f) con_dos++;
        }
      std::fclose(fc);
      std::printf("MIS camino: %s | pixeles NEE %d, BSDF %d, los dos %d | peso medio NEE %.3f, BSDF %.3f\n",
                  destino.c_str(), con_nee, con_bsdf, con_dos,
                  con_nee ? suma_nee / con_nee : 0.0, con_bsdf ? suma_bsdf / con_bsdf : 0.0);
    }
  }
  if (fs::path(salida).extension() == ".exr") return true;
  {
    int nf = std::getenv("BTR_CAUSTICS") ? std::atoi(std::getenv("BTR_CAUSTICS")) : 0;
    if (nf > 0) {
      float esc = std::getenv("BTR_CAUSTICS_ESC") ? (float)std::atof(std::getenv("BTR_CAUSTICS_ESC")) : 1.0f;
      int dep = pase_causticas(hdr, w, h, s, tris, idx, nodos, nf, esc);
      std::printf("Causticas: %d fotones depositados (de %d)\n", dep, nf);
    }
  }
  if (std::getenv("BTR_ADAPT") && std::atof(std::getenv("BTR_ADAPT")) > 50.0) {
    // Depuracion del MIS de emisivos: el shader deja en el pase dif_ind el
    // cociente pdf(impacto)/pdf(NEE) del MISMO camino, con G = 1 de marca. Se
    // lee del HDR crudo, antes del bloom y la exposicion, para que nada lo
    // escale. Un cociente de 1 significa que los dos pesos suman 1.
    std::vector<float> rs;
    for (size_t i = 0; i < (size_t)w * h; i++)
      if (hdr[i * 4 + 1] > 2.0f) rs.push_back(hdr[i * 4]);
    double suma = 0.0;
    for (float v : rs) suma += v;
    std::printf("DEBUG MIS: %zu px  ratio medio %.3f\n",
                rs.size(), rs.empty() ? 0.0 : suma / (double)rs.size());
  }
  {
    const char *dbg = std::getenv("BTR_EMI_GLOSSY");
    if (dbg && std::atof(dbg) > 0.0005 && std::atof(dbg) < 0.01) {
      double s = 0.0;
      size_t n = 0;
      for (size_t i = 0; i < (size_t)w * h; i++)
        if (hdr[i * 4 + 1] > 20.0f) { s += hdr[i * 4]; n++; }
      std::printf("DEBUG MIS: %zu px  p_sel/pdf_bvh medio %.3f\n", n, n ? s / (double)n : 0.0);
    }
  }
  {
    // Bloom sutil por defecto: un halo apenas visible alrededor de las luces
    // quita el aspecto "digital" de un render limpio (es lo que hace Corona).
    // BTR_BLOOM=0 lo apaga.
    const char *be = std::getenv("BTR_BLOOM");
    float bloom = be ? (float)std::atof(be) : 0.05f;
    // Con EXR el bloom se hace en post (pase emission): si no se pidio
    // explicitamente, se apaga para que el beauty del EXR salga limpio.
    if (!be && !g_ruta_exr.empty()) {
      bloom = 0.0f;
      std::printf("Bloom: 0 (EXR para post; BTR_BLOOM=1 lo fuerza)\n");
    }
    float umb = std::getenv("BTR_BLOOM_UMBRAL") ? (float)std::atof(std::getenv("BTR_BLOOM_UMBRAL")) : 1.2f;
    float rad = std::getenv("BTR_BLOOM_RADIO") ? (float)std::atof(std::getenv("BTR_BLOOM_RADIO")) : 3.0f;
    if (bloom > 0.0f) {
      // El umbral viene en unidades de pantalla (1.2 = un poco por encima del
      // blanco). Se pasa a lineal con la MISMA exposicion que usa el tonemap;
      // con el umbral en lineal el brillo del halo dependia de la escena.
      float forzada = std::getenv("BTR_EXPOSURE") ? (float)std::atof(std::getenv("BTR_EXPOSURE")) : 0.0f;
      float ml = media_log_luminancia(hdr, (size_t)w * h, 4);
      const char *em = std::getenv("BTR_EXPO_MODO");
      float base = ml;
      if (em && std::string(em) == "media") {
        double s = 0.0;
        size_t n = (size_t)w * h;
        for (size_t i = 0; i < n; i++)
          s += 0.2126 * hdr[i * 4] + 0.7152 * hdr[i * 4 + 1] + 0.0722 * hdr[i * 4 + 2];
        base = (float)(s / (double)(n ? n : 1));
      }
      float expo = forzada > 0.0f ? forzada : (base > 1e-6f ? 0.18f / base : 1.0f);
      aplicar_bloom(hdr, w, h, bloom, umb / std::max(0.005f, expo), rad);
    }
  }
  std::vector<uint8_t> pix;
  float forzada = std::getenv("BTR_EXPOSURE") ? (float)std::atof(std::getenv("BTR_EXPOSURE")) : 0.0f;
  float expo_png = 0.0f;
  // PNG guarda alpha recto: desasociar ANTES de la curva no lineal.
  if (s.transparent) for (size_t i = 0; i < (size_t)w * h; i++) {
    float a = hdr_crudo[i * 4 + 3];
    for (int k = 0; k < 3; k++) hdr[i * 4 + k] = a > 0.0f ? hdr[i * 4 + k] / a : 0.0f;
  }
  tonemap_a_bytes(hdr, w, h, 4, forzada, pix, &expo_png);
  if (s.transparent) {
    std::vector<uint8_t> rgba((size_t)w * h * 4);
    for (size_t i = 0; i < (size_t)w * h; i++) {
      for (int k = 0; k < 3; k++) rgba[i * 4 + k] = pix[i * 3 + k];
      rgba[i * 4 + 3] = (uint8_t)std::lround(hdr_crudo[i * 4 + 3] * 255.0f);
    }
    pix.swap(rgba);
  }
  crc32_init();
  bool ok = escribir_png(salida, w, h, pix, s.transparent ? 4 : 3);
  std::printf(ok ? "Listo: %s\n" : "ERROR al escribir %s\n", salida);

  // Segundo PNG SIN denoise: BTR_PNG_CRUDO=<ruta> (o =1 -> <salida>_crudo.png).
  // Se revela con la MISMA exposicion que el PNG final, asi la unica diferencia
  // entre las dos imagenes es el denoiser (+ bloom y causticas, que solo lleva
  // la final). No cuesta un segundo render: hdr_crudo ya se guarda para el EXR.
  const char *crudo_env = std::getenv("BTR_PNG_CRUDO");
  if (crudo_env && *crudo_env) {
    std::string ruta_crudo = crudo_env;
    if (ruta_crudo == "1") {
      ruta_crudo = salida;
      size_t punto = ruta_crudo.rfind(".png");
      if (punto != std::string::npos) ruta_crudo = ruta_crudo.substr(0, punto);
      ruta_crudo += "_crudo.png";
    }
    std::vector<float> crudo = hdr_crudo;
    if (s.transparent) for (size_t i = 0; i < (size_t)w * h; i++) {
      float a = crudo[i * 4 + 3];
      for (int k = 0; k < 3; k++) crudo[i * 4 + k] = a > 0.0f ? crudo[i * 4 + k] / a : 0.0f;
    }
    std::vector<uint8_t> pix_crudo;
    tonemap_a_bytes(crudo, w, h, 4, expo_png, pix_crudo);
    // Con film transparent el PNG principal va en RGBA; el crudo tiene que
    // salir igual o el alfa se pierde (y el buffer quedaba en 4 canales con
    // escribir_png(...,3), que rechaza el tamaño).
    int canales_crudo = 3;
    if (s.transparent) {
      std::vector<uint8_t> rgba((size_t)w * h * 4);
      for (size_t i = 0; i < (size_t)w * h; i++) {
        for (int k = 0; k < 3; k++) rgba[i * 4 + k] = pix_crudo[i * 3 + k];
        rgba[i * 4 + 3] = (uint8_t)std::lround(hdr_crudo[i * 4 + 3] * 255.0f);
      }
      pix_crudo.swap(rgba);
      canales_crudo = 4;
    }
    bool okc = escribir_png(ruta_crudo.c_str(), w, h, pix_crudo, canales_crudo);
    std::printf(okc ? "Sin denoise: %s\n" : "ERROR al escribir %s\n", ruta_crudo.c_str());
  }

  // Pase de emision solo: BTR_PNG_EMISION=<ruta> (o =1 -> <salida>_emision.png).
  // El bloom definitivo se hace en post, asi que hace falta sacar SOLO lo que
  // emite (mallas emisivas) y difuminarlo aparte. El pase del EXR
  // (emission.R/G/B, FLOAT) es el bueno para post; este PNG es la vista previa.
  const char *emi_env = std::getenv("BTR_PNG_EMISION");
  if (emi_env && *emi_env) {
    std::string ruta_emi = emi_env;
    if (ruta_emi == "1") {
      ruta_emi = salida;
      size_t punto = ruta_emi.rfind(".png");
      if (punto != std::string::npos) ruta_emi = ruta_emi.substr(0, punto);
      ruta_emi += "_emision.png";
    }
    std::vector<float> solo_emision((size_t)w * h * 4, 0.0f);
    for (size_t i = 0; i < (size_t)w * h; i++) {
      for (int k = 0; k < 3; k++) solo_emision[i * 4 + k] = aov_pases[i * 20 + 16 + k];
      solo_emision[i * 4 + 3] = 1.0f;
    }
    std::vector<uint8_t> pix_emi;
    tonemap_a_bytes(solo_emision, w, h, 4, expo_png, pix_emi);
    bool oke = escribir_png(ruta_emi.c_str(), w, h, pix_emi, 3);
    std::printf(oke ? "Pase emision: %s\n" : "ERROR al escribir %s\n", ruta_emi.c_str());
  }
  return ok;
}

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
    fs::path d = fs::path(home) / "Descargas";
    if (fs::is_directory(d, ec))
      for (auto &e : fs::directory_iterator(d, ec)) {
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

int main(int argc, char **argv) {
  if (argc < 3) {
    std::printf("BlendTrace Vulkan - motor de render propio en GPU\n");
    std::printf("Uso: %s escena.btr salida.png [muestras] [ancho] [alto] [salida.exr]\n", argv[0]);
    std::printf("     BTR_EXR=1 escribe <salida>.exr con los pases\n");
    std::printf("     %s escena.blend salida.png [...]: exporta con Blender y renderiza\n", argv[0]);
    return 1;
  }
  std::string entrada = argv[1];
  const char *salida = argv[2];
  int spp = argc > 3 ? std::atoi(argv[3]) : 0;
  int aw = argc > 4 ? std::atoi(argv[4]) : 0;
  int ah = argc > 5 ? std::atoi(argv[5]) : 0;
  std::string ruta_exr = argc > 6 ? argv[6] : "";
  std::string output_ext = fs::path(salida).extension().string();
  if (output_ext == ".exr") ruta_exr = salida;
  else if (output_ext != ".png") {
    std::fprintf(stderr, "Salida nativa: .png o .exr. Para JPEG usa el complemento de Blender.\n");
    return 2;
  }
  if (ruta_exr.empty() && std::getenv("BTR_EXR")) {
    ruta_exr = salida;
    size_t punto = ruta_exr.find_last_of('.');
    if (punto != std::string::npos) ruta_exr = ruta_exr.substr(0, punto);
    ruta_exr += ".exr";
  }
  g_ruta_exr = ruta_exr;

  std::string btr = entrada;
  std::string ext = fs::path(entrada).extension().string();
  std::transform(ext.begin(), ext.end(), ext.begin(), [](unsigned char ch) { return (char)std::tolower(ch); });
  if (ext == ".blend") {
    btr = "blendtrace_tmp.btr";
    std::string base(argv[0]);
    size_t corte = base.find_last_of("/\\");
    if (corte != std::string::npos) base = base.substr(0, corte + 1); else base.clear();
    std::string py = base + "tools/exportar_btr.py";
    if (FILE *prueba = std::fopen(py.c_str(), "rb")) std::fclose(prueba);
    else py = "tools/exportar_btr.py";
    std::string blender = buscar_blender();
    std::string cmd = "\"" + blender + "\" -b \"" + entrada + "\" --python \"" + py + "\" -- \"" +
                      btr + "\" " + std::to_string(spp);
    std::printf("Exportando con Blender...\n");
    if (std::system(cmd.c_str()) != 0) {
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
  g_seed = semilla_render(s.frame);
  std::printf("Semilla: %u (frame %u)\n", g_seed, s.frame);
  return render_vulkan(s, salida, spp, aw, ah) ? 0 : 3;
}

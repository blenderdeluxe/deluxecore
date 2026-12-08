// Escritura PNG sin dependencias (zlib con bloques sin comprimir) y tonemap.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

static uint32_t crc32_tab[256];
static bool crc32_listo = false;

static void crc32_init() {
  if (crc32_listo) return;
  for (uint32_t i = 0; i < 256; i++) {
    uint32_t c = i;
    for (int k = 0; k < 8; k++) c = (c & 1) ? 0xEDB88320U ^ (c >> 1) : c >> 1;
    crc32_tab[i] = c;
  }
  crc32_listo = true;
}

static uint32_t crc32_buf(const uint8_t *p, size_t n, uint32_t c = 0xFFFFFFFFU) {
  for (size_t i = 0; i < n; i++) c = crc32_tab[(c ^ p[i]) & 0xFF] ^ (c >> 8);
  return c;
}

static void png_chunk(FILE *f, const char *tipo, const std::vector<uint8_t> &datos) {
  uint32_t n = (uint32_t)datos.size();
  uint8_t buf[4] = {(uint8_t)(n >> 24), (uint8_t)(n >> 16), (uint8_t)(n >> 8), (uint8_t)n};
  std::fwrite(buf, 1, 4, f);
  std::fwrite(tipo, 1, 4, f);
  if (n) std::fwrite(datos.data(), 1, n, f);
  uint32_t c = crc32_buf((const uint8_t *)tipo, 4);
  c = crc32_buf(datos.empty() ? (const uint8_t *)"" : datos.data(), n, c);
  c ^= 0xFFFFFFFFU;
  buf[0] = (uint8_t)(c >> 24); buf[1] = (uint8_t)(c >> 16);
  buf[2] = (uint8_t)(c >> 8);  buf[3] = (uint8_t)c;
  std::fwrite(buf, 1, 4, f);
}

static bool escribir_png(const char *ruta, int w, int h, const std::vector<uint8_t> &rgb,
                         int canales = 3) {
  if (w <= 0 || h <= 0 || (canales != 3 && canales != 4) ||
      rgb.size() != (size_t)w * h * canales) return false;
  crc32_init();
  FILE *f = std::fopen(ruta, "wb");
  if (!f) return false;
  static const uint8_t firma[8] = {137, 80, 78, 71, 13, 10, 26, 10};
  std::fwrite(firma, 1, 8, f);
  std::vector<uint8_t> ihdr(13);
  ihdr[0] = (uint8_t)(w >> 24); ihdr[1] = (uint8_t)(w >> 16); ihdr[2] = (uint8_t)(w >> 8); ihdr[3] = (uint8_t)w;
  ihdr[4] = (uint8_t)(h >> 24); ihdr[5] = (uint8_t)(h >> 16); ihdr[6] = (uint8_t)(h >> 8); ihdr[7] = (uint8_t)h;
  ihdr[8] = 8; ihdr[9] = canales == 4 ? 6 : 2;
  png_chunk(f, "IHDR", ihdr);

  std::vector<uint8_t> crudo;
  crudo.reserve((size_t)h * (1 + (size_t)w * canales));
  for (int y = 0; y < h; y++) {
    crudo.push_back(0);
    crudo.insert(crudo.end(), rgb.begin() + (size_t)y * w * canales, rgb.begin() + (size_t)(y + 1) * w * canales);
  }

  std::vector<uint8_t> z;
  z.push_back(0x78); z.push_back(0x01);
  size_t pos = 0;
  while (pos < crudo.size()) {
    size_t n = crudo.size() - pos > 65535 ? 65535 : crudo.size() - pos;
    bool final = pos + n >= crudo.size();
    z.push_back(final ? 1 : 0);
    z.push_back((uint8_t)(n & 0xFF)); z.push_back((uint8_t)(n >> 8));
    uint16_t inv = (uint16_t)~n;
    z.push_back((uint8_t)(inv & 0xFF)); z.push_back((uint8_t)(inv >> 8));
    z.insert(z.end(), crudo.begin() + pos, crudo.begin() + pos + n);
    pos += n;
  }
  uint32_t a = 1, b = 0;
  for (uint8_t c : crudo) { a = (a + c) % 65521; b = (b + a) % 65521; }
  uint32_t adler = (b << 16) | a;
  z.push_back((uint8_t)(adler >> 24)); z.push_back((uint8_t)(adler >> 16));
  z.push_back((uint8_t)(adler >> 8));  z.push_back((uint8_t)adler);
  png_chunk(f, "IDAT", z);
  png_chunk(f, "IEND", std::vector<uint8_t>());
  bool ok = !std::ferror(f);
  return std::fclose(f) == 0 && ok;
}

static inline uint8_t a_srgb(float x) {
  x = x < 0 ? 0 : (x > 1 ? 1 : x);
  float s = x <= 0.0031308f ? 12.92f * x : 1.055f * std::pow(x, 1.0f / 2.4f) - 0.055f;
  return (uint8_t)std::lround(std::min(1.0f, std::max(0.0f, s)) * 255.0f);
}

static inline float aces_val(float x) {
  return (x * (2.51f * x + 0.03f)) / (x * (2.43f * x + 0.59f) + 0.14f);
}

static inline float aces_curve(float x, float exposicion) {
  x *= 0.6f * exposicion;
  return (x * (2.51f * x + 0.03f)) / (x * (2.43f * x + 0.59f) + 0.14f);
}


static inline void mul3(const float m[9], float &r, float &g, float &b) {
  float R = m[0] * r + m[1] * g + m[2] * b;
  float G = m[3] * r + m[4] * g + m[5] * b;
  float B = m[6] * r + m[7] * g + m[8] * b;
  r = R; g = G; b = B;
}

static inline float agx_curva(float x) {
  x = x < 0.0f ? 0.0f : (x > 1.0f ? 1.0f : x);
  float x2 = x * x, x4 = x2 * x2;
  return 15.5f * x4 * x2 - 40.14f * x4 * x + 31.96f * x4 - 6.868f * x2 * x + 0.4298f * x2 +
         0.1191f * x - 0.00232f;
}

// AgX (Sobotka): primarios propios, codificacion log y curva sigmoide.
// Desatura los altos de forma gradual en vez de recortar a color plano.
static inline void agx_tonemap(float &r, float &g, float &b) {
  static const float IN[9] = {0.842479062253094f, 0.0784335999999992f, 0.0792237451477643f,
                              0.0423282422610123f, 0.878468636469772f, 0.0791661274605434f,
                              0.0423756549057051f, 0.0784336f, 0.879142973793104f};
  static const float OUT[9] = {1.19687900512017f, -0.0980208811401368f, -0.0990297440797205f,
                               -0.0528968517574562f, 1.15190312990417f, -0.0989611768448433f,
                               -0.0529716355144438f, -0.0980434501171241f, 1.15107367264116f};
  mul3(IN, r, g, b);
  const float lo = -12.47393f, hi = 4.026069f;
  float rr = std::log2(std::max(r, 1e-10f));
  float gg = std::log2(std::max(g, 1e-10f));
  float bb = std::log2(std::max(b, 1e-10f));
  r = agx_curva((rr - lo) / (hi - lo));
  g = agx_curva((gg - lo) / (hi - lo));
  b = agx_curva((bb - lo) / (hi - lo));
  mul3(OUT, r, g, b);
}

// Media geometrica de la luminancia (lo que usa una camara real y la
// exposicion 'Log' de Blender). Con media aritmetica, un solo emisor muy
// brillante infla el promedio y subexpone toda la habitacion.
static inline float media_log_luminancia(const std::vector<float> &hdr, size_t n, int canales) {
  double suma = 0.0, peso = 0.0;
  for (size_t i = 0; i < n; i++) {
    float a = canales == 4 ? std::clamp(hdr[i * canales + 3], 0.0f, 1.0f) : 1.0f;
    float L = 0.2126f * hdr[i * canales] + 0.7152f * hdr[i * canales + 1] +
              0.0722f * hdr[i * canales + 2];
    suma += a * std::log((double)std::max(1e-4f, L));
    peso += a;
  }
  return (float)std::exp(suma / (peso > 0.0 ? peso : 1.0));
}

// Convierte un buffer lineal RGB float a bytes sRGB con autoexposicion.
// expo_out (opcional) devuelve la exposicion usada: sirve para revelar un
// segundo buffer (p. ej. el crudo sin denoise) con EXACTAMENTE la misma
// exposicion y que la comparacion A/B no dependa del autoexposure.
static void tonemap_a_bytes(const std::vector<float> &hdr, int w, int h, int canales,
                            float exposicion_forzada, std::vector<uint8_t> &pix,
                            float *expo_out = nullptr) {
  size_t n = (size_t)w * h;
  double suma = 0.0, peso = 0.0;
  for (size_t i = 0; i < n; i++) {
    float a = canales == 4 ? std::clamp(hdr[i * canales + 3], 0.0f, 1.0f) : 1.0f;
    suma += a * (0.2126 * hdr[i * canales] + 0.7152 * hdr[i * canales + 1] + 0.0722 * hdr[i * canales + 2]);
    peso += a;
  }
  float media = (float)(suma / (peso > 0.0 ? peso : 1.0));
  // BTR_EXPO_MODO=media vuelve a la media aritmetica de antes.
  const char *modo_exp = std::getenv("BTR_EXPO_MODO");
  bool expo_log = !(modo_exp && std::string(modo_exp) == "media");
  float media_log = media_log_luminancia(hdr, n, canales);
  float base = expo_log ? media_log : media;
  float expo = exposicion_forzada > 0 ? exposicion_forzada
                                      : (base > 1e-6f ? 0.18f / base : 1.0f);
  if (expo < 0.005f) expo = 0.005f;
  if (expo > 8.0f) expo = 8.0f;
  if (expo_out) *expo_out = expo;
  std::printf("Exposicion aplicada: %.4f (media lineal %.4f, media log %.4f, %s)\n", expo,
              media, media_log, expo_log ? "log" : "aritmetica");

  // Compresion de altas luces tipo Corona: Reinhard extendido sobre la
  // luminancia. x' = x*(1 + x/w)/(1+x) tiende a w en vez de recortar a 1.
  const char *hc_env = std::getenv("BTR_HC");
  float hc = hc_env ? (float)std::atof(hc_env) : 0.0f;   // 0 = apagado

  // Saturacion (1.0 = neutra). Se aplica en lineal, antes del tonemap, para
  // que el ACES/AgX no la vuelva a lavar.
  const char *sat_env = std::getenv("BTR_SAT");
  float sat = sat_env ? (float)std::atof(sat_env) : 1.0f;

  // Tonemap por defecto: ACES, que es lo que venia usando. Se probo AgX como
  // default y con la media logaritmica la escena se lava: las paredes amarillas
  // y las encias rosadas pierden saturacion y el metal calido se vuelve gris
  // (medido en escenas/backroom, ver m_2x2). AgX sigue disponible con
  // BTR_TONEMAP=agx; lineal no lleva curva (para comparar contra Standard).
  const char *tm = std::getenv("BTR_TONEMAP");
  std::string tono = tm ? tm : "aces";
  bool usar_agx = (tono == "agx");
  bool usar_lineal = (tono == "lineal");
  std::printf("Tone mapping: %s\n", usar_agx ? "AgX" : (usar_lineal ? "lineal" : "ACES"));
  pix.resize(n * 3);
  for (size_t i = 0; i < n; i++) {
    float rr = hdr[i * canales] * expo;
    float gg = hdr[i * canales + 1] * expo;
    float bb = hdr[i * canales + 2] * expo;
    if (sat > 0.01f && sat != 1.0f) {
      float L = 0.2126f * rr + 0.7152f * gg + 0.0722f * bb;
      rr = L + (rr - L) * sat;
      gg = L + (gg - L) * sat;
      bb = L + (bb - L) * sat;
    }
    if (hc > 1e-3f) {
      float L = 0.2126f * rr + 0.7152f * gg + 0.0722f * bb;
      if (L > 1e-6f) {
        float k = (L * (1.0f + L / hc) / (1.0f + L)) / L;
        rr *= k; gg *= k; bb *= k;
      }
    }
    if (usar_agx) {
      agx_tonemap(rr, gg, bb);
      pix[i * 3] = a_srgb(rr);
      pix[i * 3 + 1] = a_srgb(gg);
      pix[i * 3 + 2] = a_srgb(bb);
    } else if (usar_lineal) {
      // sin curva: solo clamp. Sirve para comparar contra otro motor con
      // view_transform Standard (los valores lineales quedan 1:1).
      pix[i * 3] = a_srgb(std::min(1.0f, std::max(0.0f, rr)));
      pix[i * 3 + 1] = a_srgb(std::min(1.0f, std::max(0.0f, gg)));
      pix[i * 3 + 2] = a_srgb(std::min(1.0f, std::max(0.0f, bb)));
    } else {
      // aces_curve(x, expo) multiplica por 0.6*expo; aca el valor ya viene
      // expuesto, asi que se aplica solo la curva
      pix[i * 3] = a_srgb(aces_val(0.6f * rr));
      pix[i * 3 + 1] = a_srgb(aces_val(0.6f * gg));
      pix[i * 3 + 2] = a_srgb(aces_val(0.6f * bb));
    }
  }
}

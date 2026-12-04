// Escritura PNG sin dependencias (zlib con bloques sin comprimir) y tonemap.
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdio>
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

static bool escribir_png(const char *ruta, int w, int h, const std::vector<uint8_t> &rgb) {
  FILE *f = std::fopen(ruta, "wb");
  if (!f) return false;
  static const uint8_t firma[8] = {137, 80, 78, 71, 13, 10, 26, 10};
  std::fwrite(firma, 1, 8, f);
  std::vector<uint8_t> ihdr(13);
  ihdr[0] = (uint8_t)(w >> 24); ihdr[1] = (uint8_t)(w >> 16); ihdr[2] = (uint8_t)(w >> 8); ihdr[3] = (uint8_t)w;
  ihdr[4] = (uint8_t)(h >> 24); ihdr[5] = (uint8_t)(h >> 16); ihdr[6] = (uint8_t)(h >> 8); ihdr[7] = (uint8_t)h;
  ihdr[8] = 8; ihdr[9] = 2;
  png_chunk(f, "IHDR", ihdr);

  std::vector<uint8_t> crudo;
  crudo.reserve((size_t)h * (1 + (size_t)w * 3));
  for (int y = 0; y < h; y++) {
    crudo.push_back(0);
    crudo.insert(crudo.end(), rgb.begin() + (size_t)y * w * 3, rgb.begin() + (size_t)(y + 1) * w * 3);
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
  std::fclose(f);
  return true;
}

static inline uint8_t a_srgb(float x) {
  x = x < 0 ? 0 : (x > 1 ? 1 : x);
  float s = x <= 0.0031308f ? 12.92f * x : 1.055f * std::pow(x, 1.0f / 2.4f) - 0.055f;
  return (uint8_t)std::lround(std::min(1.0f, std::max(0.0f, s)) * 255.0f);
}

static inline float aces_curve(float x, float exposicion) {
  x *= 0.6f * exposicion;
  return (x * (2.51f * x + 0.03f)) / (x * (2.43f * x + 0.59f) + 0.14f);
}

// Convierte un buffer lineal RGB float a bytes sRGB con autoexposicion.
static void tonemap_a_bytes(const std::vector<float> &hdr, int w, int h, int canales,
                            float exposicion_forzada, std::vector<uint8_t> &pix) {
  double suma = 0.0;
  size_t n = (size_t)w * h;
  for (size_t i = 0; i < n; i++)
    suma += 0.2126 * hdr[i * canales] + 0.7152 * hdr[i * canales + 1] + 0.0722 * hdr[i * canales + 2];
  float media = (float)(suma / (double)(n ? n : 1));
  float expo = exposicion_forzada > 0 ? exposicion_forzada
                                      : (media > 1e-6f ? 0.18f / media : 1.0f);
  if (expo < 0.005f) expo = 0.005f;
  if (expo > 8.0f) expo = 8.0f;
  std::printf("Exposicion aplicada: %.4f (media lineal %.4f)\n", expo, media);

  pix.resize(n * 3);
  for (size_t i = 0; i < n; i++) {
    pix[i * 3] = a_srgb(aces_curve(hdr[i * canales], expo));
    pix[i * 3 + 1] = a_srgb(aces_curve(hdr[i * canales + 1], expo));
    pix[i * 3 + 2] = a_srgb(aces_curve(hdr[i * canales + 2], expo));
  }
}

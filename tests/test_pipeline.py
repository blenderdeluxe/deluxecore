"""Integracion Blender -> BTR -> Vulkan -> PNG/EXR y Blender -> JPEG.

Requiere Blender, binario compilado, numpy, Pillow y OpenEXR (Python >= 3.3).
Uso: python3 tests/test_pipeline.py. BLENDER/BTR_BIN permiten rutas alternativas.
"""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

import numpy as np
import OpenEXR
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='btr_test_')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.out = Path(cls.temp.name)
        cls.env = dict(os.environ, BTR_BLOOM='0', BTR_ENV_MAX='128', BTR_ENV_SAMPLES='4')
        blender = os.environ.get('BLENDER') or shutil.which('blender')
        cls.binary = os.environ.get('BTR_BIN', str(ROOT / 'blendtrace_vk'))
        cls.run_command([blender, '-b', '--factory-startup', '--python-exit-code', '1',
                         '--python', str(ROOT / 'tests/blender_fixtures.py'), '--', str(cls.out)])
        for scene in ('transparent', 'opaque', 'frame2', 'nishita'):
            cls.run_command([cls.binary, str(cls.out / (scene + '.btr')),
                             str(cls.out / (scene + '.png')), '9', '64', '48',
                             str(cls.out / (scene + '.exr'))])
        cls.run_command([cls.binary, str(cls.out / 'transparent.btr'),
                         str(cls.out / 'repeat.exr'), '9'], BTR_DENOISE='0', BTR_BLOOM='10')

    @classmethod
    def run_command(cls, args, **overrides):
        result = subprocess.run(args, env=dict(cls.env, **overrides), capture_output=True,
                                text=True, timeout=180)
        if result.returncode:
            raise AssertionError(result.stdout[-5000:] + result.stderr[-5000:])

    def channels(self, name):
        return OpenEXR.File(str(self.out / name), separate_channels=True).channels()

    def test_coverage_and_hdr_passes(self):
        for name in ('transparent', 'opaque', 'frame2', 'nishita'):
            c = self.channels(name + '.exr')
            for channel in c.values():
                self.assertTrue(np.isfinite(channel.pixels).all())
            a = c['A'].pixels
            self.assertTrue(((a >= 0) & (a <= 1)).all())
            np.testing.assert_allclose(a * 9, np.round(a * 9), atol=1e-6)
            if name == 'opaque':
                np.testing.assert_array_equal(a, 1)
            else:
                self.assertTrue(np.any((a > 0) & (a < 1)))
                self.assertTrue(np.any(a == 0))
                im = np.array(Image.open(self.out / (name + '.png')))
                np.testing.assert_allclose(im[:, :, 3] / 255, a, atol=0.5 / 255 + 1e-6)
                for color in 'RGB':
                    np.testing.assert_array_equal(c[color].pixels[a == 0], 0)
            for color in 'RGB':
                combined = sum(c[p + '.' + color].pixels for p in
                               ('diffuse_direct', 'diffuse_indirect', 'specular_direct',
                                'specular_indirect', 'emission'))
                np.testing.assert_allclose(combined, c['beauty.' + color].pixels,
                                           atol=1e-6, rtol=1e-6)
            np.testing.assert_array_equal(a, c['beauty.A'].pixels)
            np.testing.assert_array_equal(a, c['beauty_denoised.A'].pixels)

    def test_dynamic_seed_and_unfiltered_reference(self):
        seeds = [OpenEXR.File(str(self.out / f)).header()['blendtrace:seed']
                 for f in ('transparent.exr', 'frame2.exr', 'repeat.exr')]
        self.assertEqual(len(set(seeds)), 3)
        self.assertFalse(np.array_equal(self.channels('transparent.exr')['beauty.R'].pixels,
                                       self.channels('repeat.exr')['beauty.R'].pixels))
        c = self.channels('repeat.exr')
        for channel in 'RGBA':
            np.testing.assert_array_equal(c['beauty.' + channel].pixels,
                                          c['beauty_denoised.' + channel].pixels)

    def test_blender_outputs(self):
        for ext, fmt in [('png', 'PNG'), ('jpg', 'JPEG')]:
            with Image.open(self.out / ('addon.' + ext)) as image:
                self.assertEqual(image.format, fmt)
                self.assertEqual(image.size, (48, 32))
                self.assertGreater(np.array(image)[:, :, :3].max(), 0)
        c = self.channels('addon.exr')
        for channel in 'RGBA':
            np.testing.assert_array_equal(c['ViewLayer.Combined.' + channel].pixels,
                                          c['ViewLayer.Denoised Image.' + channel].pixels)
        self.assertIn('ViewLayer.Noisy Image.R', c)
        a = c['ViewLayer.Combined.A'].pixels
        self.assertTrue(np.any((a > 0) & (a < 1)))

    def test_format_version_and_write_errors(self):
        data = (self.out / 'frame2.btr').read_bytes()
        self.assertEqual(data[:4], b'BTRC')
        self.assertEqual(struct.unpack_from('<II', data, 20), (2, 1))
        # Un BTRB no tiene el bloque film; sigue siendo legible y opaco.
        legacy = self.out / 'legacy.btr'
        legacy.write_bytes(b'BTRB' + data[4:20] + data[28:])
        self.run_command([self.binary, str(legacy), str(self.out / 'legacy.exr'), '1'])
        np.testing.assert_array_equal(self.channels('legacy.exr')['A'].pixels, 1)
        bad = subprocess.run([self.binary, str(legacy), str(self.out / 'missing/out.exr'), '1'],
                             env=self.env, capture_output=True, timeout=60)
        self.assertNotEqual(bad.returncode, 0)
        bad_format = subprocess.run([self.binary, str(legacy), str(self.out / 'false.jpg')],
                                    env=self.env, capture_output=True, timeout=10)
        self.assertNotEqual(bad_format.returncode, 0)
        self.assertFalse((self.out / 'false.jpg').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)

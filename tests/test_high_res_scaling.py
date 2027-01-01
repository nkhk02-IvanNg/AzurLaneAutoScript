"""Offline unit tests for 1080p HighResScaling, coordinate rescaling, and Button scaled fallback."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import cv2
import numpy as np

from module.base.button import Button
from module.device.method.adb import Adb
from module.device.method.minitouch import CommandBuilder
from module.device.method.nemu_ipc import NemuIpcImpl
from module.device.method.uiautomator_2 import Uiautomator2
from module.device.screenshot import Screenshot


def _make_screenshot_device(high_res=True):
    dev = object.__new__(Screenshot)
    dev.config = SimpleNamespace(Emulator_HighResScaling=high_res)
    dev.image = None
    dev.image_raw = None
    dev.raw_screen_size = (1280, 720)
    dev.screen_scale = (1.0, 1.0)
    dev.orientation = 0
    return dev


def _make_textured_patch(w=60, h=20, bg=(30, 80, 160), fg=(235, 240, 250)):
    """Create a deterministic high-contrast synthetic button patch (like a compact text strip)."""
    patch = np.zeros((h, w, 3), dtype=np.uint8)
    patch[:, :] = bg
    # Draw crisp geometric "glyphs" so template correlation has strong structure
    cv2.rectangle(patch, (4, 3), (16, h - 4), fg, 2)
    cv2.line(patch, (22, 3), (22, h - 4), fg, 2)
    cv2.line(patch, (22, h // 2), (34, h // 2), fg, 2)
    cv2.line(patch, (34, 3), (34, h - 4), fg, 2)
    cv2.circle(patch, (48, h // 2), max(2, h // 3), fg, 2)
    return patch


class TestHighResScaling(unittest.TestCase):
    def setUp(self):
        self._prev_high_res = Button._high_res_active
        Button._high_res_active = False

    def tearDown(self):
        Button._high_res_active = self._prev_high_res

    def test_supported_high_res_detection(self):
        # Supported 16:9 landscape high-res displays
        for w, h in [(1600, 900), (1920, 1080), (2560, 1440), (3840, 2160)]:
            self.assertTrue(Screenshot.is_supported_high_res(w, h), f'{w}x{h} should be supported')
        # Rejected: native 720p, smaller, portrait, non-16:9
        for w, h in [(1280, 720), (960, 540), (1080, 1920), (1600, 1200), (2560, 1080)]:
            self.assertFalse(Screenshot.is_supported_high_res(w, h), f'{w}x{h} should be rejected')

        self.assertTrue(Screenshot.is_supported_portrait_high_res(1080, 1920))
        self.assertTrue(Screenshot.is_supported_portrait_high_res(1440, 2560))
        self.assertFalse(Screenshot.is_supported_portrait_high_res(1920, 1080))
        self.assertFalse(Screenshot.is_supported_portrait_high_res(720, 1280))

    def test_inter_area_downsampling_and_scale_state(self):
        dev = _make_screenshot_device(high_res=True)
        self.assertEqual(Screenshot.HIGH_RES_SHARPEN_STRENGTH, 0.0)

        rng = np.random.RandomState(42)
        raw_1080p = rng.randint(0, 256, size=(1080, 1920, 3), dtype=np.uint8)
        resized = dev._resize_high_res_image(raw_1080p)

        self.assertEqual(resized.shape, (720, 1280, 3))
        expected = cv2.resize(raw_1080p, (1280, 720), interpolation=cv2.INTER_AREA)
        np.testing.assert_array_equal(resized, expected)
        self.assertIs(dev.image_raw, raw_1080p)
        self.assertEqual(dev.raw_screen_size, (1920, 1080))
        self.assertEqual(dev.screen_scale, (1.5, 1.5))
        self.assertTrue(Button._high_res_active)

        # Returning to native 720p resets high-res flags cleanly
        native_720p = np.zeros((720, 1280, 3), dtype=np.uint8)
        out = dev._resize_high_res_image(native_720p)
        self.assertIs(out, native_720p)
        self.assertIsNone(dev.image_raw)
        self.assertEqual(dev.raw_screen_size, (1280, 720))
        self.assertEqual(dev.screen_scale, (1.0, 1.0))
        self.assertFalse(Button._high_res_active)

    def test_high_res_disabled_leaves_image_untouched(self):
        dev = _make_screenshot_device(high_res=False)
        raw_1080p = np.zeros((1080, 1920, 3), dtype=np.uint8)
        out = dev._resize_high_res_image(raw_1080p)
        self.assertIs(out, raw_1080p)
        self.assertEqual(dev.screen_scale, (1.0, 1.0))
        self.assertFalse(Button._high_res_active)

    def test_scale_point(self):
        dev = _make_screenshot_device(high_res=True)
        self.assertEqual(dev.scale_point(640, 360), (640, 360))

        dev._update_screen_scale(1920, 1080)
        self.assertEqual(dev.scale_point(640, 360), (960, 540))
        self.assertEqual(dev.scale_point(1280, 720), (1920, 1080))
        self.assertEqual(dev.scale_point(101, 203), (152, 304))

        dev._update_screen_scale(2560, 1440)
        self.assertEqual(dev.scale_point(300, 150), (600, 300))

    def test_adb_click_and_swipe_rescaling(self):
        class DummyAdb(Screenshot, Adb):
            pass

        dev = object.__new__(DummyAdb)
        dev.config = SimpleNamespace(Emulator_HighResScaling=True)
        dev._update_screen_scale(1920, 1080)
        calls = []
        dev.adb_shell = lambda cmd, **kw: calls.append(cmd)

        dev.click_adb(100, 200)
        dev.swipe_adb((100, 200), (400, 500), duration=0.25)

        self.assertEqual(calls[0], ['input', 'tap', 150, 300])
        self.assertEqual(calls[1], ['input', 'swipe', 150, 300, 600, 750, 250])

    def test_uiautomator2_click_and_swipe_rescaling(self):
        class DummyU2(Screenshot, Uiautomator2):
            pass

        dev = object.__new__(DummyU2)
        dev.config = SimpleNamespace(Emulator_HighResScaling=True)
        dev._update_screen_scale(1920, 1080)
        dev.u2 = MagicMock()
        dev.sleep = lambda s: None

        dev.click_uiautomator2(200, 100)
        dev.long_click_uiautomator2(300, 400, duration=1.0)
        dev.swipe_uiautomator2((100, 100), (500, 300), duration=0.2)
        dev._drag_along([(100, 200, 0.1), (300, 400, 0.0)])

        dev.u2.click.assert_called_once_with(300, 150)
        dev.u2.long_click.assert_called_once_with(450, 600, duration=1.0)
        dev.u2.swipe.assert_called_once_with(150, 150, 750, 450, duration=0.2)
        dev.u2.touch.down.assert_called_once_with(150, 300)
        dev.u2.touch.up.assert_called_once_with(450, 600)

    def test_minitouch_command_builder_convert_1080p(self):
        fake_device = SimpleNamespace(
            max_x=1920,
            max_y=1080,
            orientation=0,
            config=SimpleNamespace(DEVICE_OVER_HTTP=False),
        )
        builder = CommandBuilder(fake_device)
        self.assertEqual(builder.convert(640, 360), (960, 540))
        self.assertEqual(builder.convert(1280, 720), (1920, 1080))

        # Orientation 1 (HOME on right): swaps axes after (720-y, x)
        fake_device.orientation = 1
        fake_device.max_x = 1080
        fake_device.max_y = 1920
        x, y = builder.convert(640, 360)
        # (720-360, 640) = (360, 640); scaled by max_x/1280 and max_y/720
        self.assertEqual((x, y), (int(360 / 1280 * 1920), int(640 / 720 * 1080)))

    def test_nemu_ipc_convert_xy_1080p(self):
        impl = object.__new__(NemuIpcImpl)
        impl.width = 1920
        impl.height = 1080
        # Logical (640, 360) -> physical (960, 540) -> Nemu portrait (1080 - 540, 960) = (540, 960)
        self.assertEqual(impl.convert_xy(640, 360), (540, 960))
        # Logical (100, 200) -> physical (150, 300) -> (1080 - 300, 150) = (780, 150)
        self.assertEqual(impl.convert_xy(100, 200), (780, 150))

        # Native 720p remains unscaled
        impl.width = 1280
        impl.height = 720
        self.assertEqual(impl.convert_xy(100, 200), (520, 100))

    def test_button_scaled_fallback_matches_2pct_and_4pct_in_high_res(self):
        template = _make_textured_patch(w=60, h=20, bg=(40, 90, 180), fg=(240, 245, 255))
        avg_color = tuple(int(round(c)) for c in template.mean(axis=(0, 1)))
        area = (200, 200, 260, 220)

        for scale in (1.02, 0.98, 1.04, 0.96):
            btn = Button(area=area, color=avg_color, button=area, name=f'BTN_{scale}')
            btn.image = template.copy()
            btn._match_init = True

            # Build canvas containing the button rendered slightly scaled (+2/-2/+4/-4%)
            canvas = np.full((720, 1280, 3), 12, dtype=np.uint8)
            sw = int(round(60 * scale))
            sh = int(round(20 * scale))
            rendered = cv2.resize(template, (sw, sh), interpolation=cv2.INTER_LINEAR)
            x0, y0 = 204, 203
            canvas[y0:y0 + sh, x0:x0 + sw] = rendered

            # Guard: with high_res disabled, scaled fallback is never invoked (test direct fallback call)
            Button._high_res_active = False
            image_crop = canvas[180:240, 180:280]
            self.assertFalse(
                btn._match_scaled_fallback(
                    canvas, image_crop, np.array([-20, -20, 20, 20]), btn.image, similarity=0.85
                )
            )

            # Enabled in high-res: fallback matches cleanly and computes centered offset
            Button._high_res_active = True
            matched = btn.match(canvas, offset=(20, 20), similarity=0.85)
            self.assertTrue(matched, f'Expected scaled fallback to match at scale={scale}')
            self.assertIsNotNone(btn._button_offset)
            # Resulting click center should be near the rendered center
            cx = (btn.button[0] + btn.button[2]) / 2.0
            cy = (btn.button[1] + btn.button[3]) / 2.0
            self.assertAlmostEqual(cx, x0 + sw / 2.0, delta=3.0)
            self.assertAlmostEqual(cy, y0 + sh / 2.0, delta=3.0)

    def test_button_scaled_fallback_color_guard_rejects_wrong_color_and_allows_bright_backdrop(self):
        template = _make_textured_patch(w=60, h=20, bg=(20, 50, 120), fg=(240, 240, 245))
        avg_color = tuple(int(round(c)) for c in template.mean(axis=(0, 1)))
        area = (300, 300, 360, 320)

        btn = Button(area=area, color=avg_color, button=area, name='COLOR_GUARDED')
        btn.image = template.copy()
        btn._match_init = True
        Button._high_res_active = True

        # 1) Strongly wrong / color-swapped button (red instead of blue) must be REJECTED even at high correlation
        sw, sh = int(round(60 * 1.04)), int(round(20 * 1.04))
        wrong_color_patch = _make_textured_patch(w=60, h=20, bg=(200, 40, 30), fg=(240, 240, 245))
        wrong_scaled = cv2.resize(wrong_color_patch, (sw, sh), interpolation=cv2.INTER_LINEAR)
        canvas_wrong = np.full((720, 1280, 3), 10, dtype=np.uint8)
        canvas_wrong[300:300 + sh, 300:300 + sw] = wrong_scaled
        crop_wrong = canvas_wrong[280:340, 280:380]
        self.assertFalse(
            btn._match_scaled_fallback(
                canvas_wrong, crop_wrong, np.array([-20, -20, 20, 20]), btn.image, similarity=0.85
            )
        )

        # 2) Same pattern over slightly brighter backdrop (+35 RGB shift) where sim > 0.85 passes relaxed <=60 guard
        bright_patch = np.clip(template.astype(np.int16) + 35, 0, 255).astype(np.uint8)
        bright_scaled = cv2.resize(bright_patch, (sw, sh), interpolation=cv2.INTER_LINEAR)
        canvas_bright = np.full((720, 1280, 3), 10, dtype=np.uint8)
        canvas_bright[300:300 + sh, 300:300 + sw] = bright_scaled
        crop_bright = canvas_bright[280:340, 280:380]
        self.assertTrue(
            btn._match_scaled_fallback(
                canvas_bright, crop_bright, np.array([-20, -20, 20, 20]), btn.image, similarity=0.85
            )
        )

    def test_button_scaled_fallback_skips_oversized_and_supports_luma(self):
        Button._high_res_active = True

        # Oversized button (min dim > 36 for RGB) should be skipped by fallback
        big_tpl = np.zeros((50, 80, 3), dtype=np.uint8)
        big_btn = Button(area=(100, 100, 180, 150), color=(0, 0, 0), button=(100, 100, 180, 150), name='BIG')
        big_btn.image = big_tpl
        big_btn._match_init = True
        canvas = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.assertFalse(
            big_btn._match_scaled_fallback(
                canvas, canvas[80:170, 80:200], np.array([-20, -20, 20, 20]), big_tpl, similarity=0.85
            )
        )

        # Luma fallback succeeds for 1.04x scaled compact button when sim > full similarity
        tpl = _make_textured_patch(w=60, h=20, bg=(40, 60, 80), fg=(240, 240, 240))
        btn = Button(area=(200, 200, 260, 220), color=(), button=(200, 200, 260, 220), name='LUMA_BTN')
        btn.image = tpl.copy()
        btn._match_init = True
        canvas_luma = np.full((720, 1280, 3), 15, dtype=np.uint8)
        sw, sh = int(round(60 * 1.04)), int(round(20 * 1.04))
        canvas_luma[202:202 + sh, 202:202 + sw] = cv2.resize(tpl, (sw, sh), interpolation=cv2.INTER_LINEAR)
        self.assertTrue(btn.match_luma(canvas_luma, offset=(20, 20), similarity=0.85))

    def test_button_native_scale_near_miss_compensation_in_high_res(self):
        """Regression for 1798754553128: 1080p INTER_AREA softness drops 1.00x sim to ~0.8478 (<0.85)."""
        tpl = _make_textured_patch(w=140, h=25, bg=(86, 93, 161), fg=(235, 240, 250))
        area = (200, 200, 340, 225)
        btn = Button(area=area, color=(86, 93, 161), button=area, name='GUILD_UNFILLED_SIM')
        btn.image = tpl.copy()
        btn._match_init = True

        # Canvas with +20 blue-bright shift (matching real semi-transparent guild button (99, 107, 181))
        canvas = np.full((720, 1280, 3), 20, dtype=np.uint8)
        canvas[200:225, 200:340] = (99, 107, 181)
        crop = canvas[180:245, 180:360]
        off = np.array([-20, -20, 20, 20])

        # High-res active + native_sim=0.8478 (>0.825) + RGB diff 20 (<=22) -> matches cleanly
        Button._high_res_active = True
        self.assertTrue(
            btn._match_scaled_fallback(
                canvas, crop, off, tpl, similarity=0.85, native_sim=0.8478, native_point=(20, 20)
            )
        )

        # Native 720p -> disabled (strict 0.85 untouched)
        Button._high_res_active = False
        self.assertFalse(
            btn._match_scaled_fallback(
                canvas, crop, off, tpl, similarity=0.85, native_sim=0.8478, native_point=(20, 20)
            )
        )

        # High-res active but native_sim=0.8116 (<=0.825, like filled button on unfilled screen) -> rejected
        Button._high_res_active = True
        self.assertFalse(
            btn._match_scaled_fallback(
                canvas, crop, off, tpl, similarity=0.85, native_sim=0.8116, native_point=(20, 20)
            )
        )

        # High-res active + sim=0.8478 but wrong-state color shift (+28 > 22) -> rejected
        canvas_wrong = np.full((720, 1280, 3), 20, dtype=np.uint8)
        canvas_wrong[200:225, 200:340] = (118, 126, 209)
        self.assertFalse(
            btn._match_scaled_fallback(
                canvas_wrong, canvas_wrong[180:245, 180:360], off, tpl, similarity=0.85,
                native_sim=0.8478, native_point=(20, 20)
            )
        )


if __name__ == '__main__':
    unittest.main()

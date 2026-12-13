"""设备坐标还原、短连通性提示词与 ADB 编码测试。"""

from __future__ import annotations

import io
import unittest

from PIL import Image, ImageDraw

from auto_yuanbao.device import AdbDevice, encode_adb_text, generate_connectivity_prompt
from auto_yuanbao.models import ScreenFrame
from auto_yuanbao.tools import TOOL_DEFINITIONS
from auto_yuanbao.vision import is_spacebar_narrow_cjk, render_axis_grid, render_zoom_crop


class TestDeviceAndTools(unittest.TestCase):
    def test_coordinate_mapping_preserves_ratio(self) -> None:
        frame = ScreenFrame(
            jpeg_bytes=b"x",
            image_width=648,
            image_height=960,
            device_width=1080,
            device_height=1600,
            image_sha256="abc",
            foreground_package="com.tencent.hunyuan.app.chat",
            foreground_activity="",
            captured_at=0.0,
        )
        # 中心点应精确还原到 540, 800
        self.assertEqual(frame.to_device_xy(324, 480), (540, 800))
        # 越界坐标自动钳制到屏幕内
        self.assertEqual(frame.to_device_xy(-50, 9999), (0, 1598))

    def test_connectivity_prompt_is_short_unique_and_ascii(self) -> None:
        p1 = generate_connectivity_prompt()
        p2 = generate_connectivity_prompt()
        self.assertNotEqual(p1, p2)
        self.assertIn("ok", p1.lower())
        self.assertLess(len(p1), 80)
        self.assertTrue(all(ord(c) < 127 for c in p1))
        encoded = encode_adb_text(p1)
        self.assertIn("%s", encoded)
        self.assertNotIn(" ", encoded)

    def test_axis_grid_and_zoom_crop_preserve_global_geometry(self) -> None:
        base = Image.new("RGB", (518, 768), (245, 245, 245))
        gridded = render_axis_grid(base)
        self.assertEqual(gridded.size, (518, 768))

        raw_buf = io.BytesIO()
        Image.new("RGB", (1080, 1600), (240, 250, 240)).save(raw_buf, format="PNG")
        jpg_buf = io.BytesIO()
        gridded.save(jpg_buf, format="JPEG", quality=80)
        frame = ScreenFrame(
            jpeg_bytes=jpg_buf.getvalue(),
            image_width=518,
            image_height=768,
            device_width=1080,
            device_height=1600,
            image_sha256="g1",
            foreground_package="com.tencent.hunyuan.app.chat",
            foreground_activity=".Main",
            captured_at=1.0,
            raw_png=raw_buf.getvalue(),
        )
        zoom_bytes, (x0, y0, x1, y1) = render_zoom_crop(
            frame, 480, 405, missed_points=[(482, 450)]
        )
        self.assertGreaterEqual(x0, 0)
        self.assertGreaterEqual(y0, 0)
        self.assertLessEqual(x1, 518)
        self.assertLessEqual(y1, 768)
        self.assertGreater(len(zoom_bytes), 500)
        with Image.open(io.BytesIO(zoom_bytes)) as z_img:
            self.assertGreater(z_img.width, 400)
            self.assertGreater(z_img.height, 400)

    def test_zoom_in_tool_and_ascii_ime_switch_restore(self) -> None:
        tool_names = [t["function"]["name"] for t in TOOL_DEFINITIONS]
        self.assertIn("zoom_in", tool_names)

        cmds: list[tuple[str, ...]] = []

        class _FakeAdb(AdbDevice):
            def shell(self, *args: str, timeout: float = 15.0, check: bool = True) -> str:
                cmds.append(args)
                if args[:3] == ("settings", "get", "secure"):
                    return "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME\n"
                if args[:2] == ("ime", "list"):
                    return "com.android.inputmethod.latin/.LatinIME\ncom.google.android.inputmethod.latin/.Gboard\n"
                return ""

        dev = _FakeAdb("emulator-5558")
        # 若当前是谷歌拼音等非 AOSP 英文 IME，切换后再恢复
        dev.clear_and_type("ok test", hide_keyboard=False)
        self.assertTrue(any(c[:2] == ("ime", "set") and ".LatinIME" in c[2] for c in cmds))
        self.assertTrue(any(c[:2] == ("input", "text") for c in cmds))
        # 最后一次 ime set 应恢复原输入法
        ime_sets = [c[2] for c in cmds if c[:2] == ("ime", "set")]
        self.assertEqual(ime_sets[-1], "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME")

    def test_spacebar_narrow_cjk_detection_and_gboard_toggle(self) -> None:
        def _make_kbd_png(span_px: int) -> bytes:
            im = Image.new("RGB", (518, 768), (242, 242, 242))
            draw = ImageDraw.Draw(im)
            cx = round(518 * 0.545)
            draw.rectangle([cx - span_px // 2, 691, cx + span_px // 2, 696], fill=(50, 50, 50))
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            return buf.getvalue()

        narrow_png = _make_kbd_png(18)  # 3.5% -> 拼音
        wide_png = _make_kbd_png(46)    # 8.9% -> QWERTY
        self.assertTrue(is_spacebar_narrow_cjk(narrow_png))
        self.assertFalse(is_spacebar_narrow_cjk(wide_png))

        cmds: list[tuple[str, ...]] = []

        class _GboardAdb(AdbDevice):
            def shell(self, *args: str, timeout: float = 15.0, check: bool = True) -> str:
                cmds.append(args)
                if args[:3] == ("settings", "get", "secure"):
                    return "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME\n"
                if args[:2] == ("ime", "list"):
                    return "com.google.android.inputmethod.latin/.LatinIME\n"
                if args[:2] == ("dumpsys", "input_method"):
                    return "mInputShown=true\n"
                return ""

            def capture_raw_png(self) -> bytes:
                return narrow_png

        gdev = _GboardAdb("emulator-5558")
        gdev.clear_and_type("ok test", hide_keyboard=False)
        shift_spaces = [c for c in cmds if c[:4] == ("input", "keycombination", "59", "62")]
        self.assertEqual(len(shift_spaces), 2)  # 一次切入 QWERTY，一次恢复原状

    def test_clear_existing_false_preserves_attachment_without_ctrl_a(self) -> None:
        cmds: list[tuple[str, ...]] = []

        class _MockAdb(AdbDevice):
            def shell(self, *args: str, timeout: float = 15.0, check: bool = True) -> str:
                cmds.append(args)
                return ""

        dev = _MockAdb("emulator-5558")
        dev.clear_and_type("ok", clear_existing=False)
        self.assertIn(("input", "keyevent", "KEYCODE_MOVE_END"), cmds)
        self.assertNotIn(("input", "keyevent", "KEYCODE_DEL"), cmds)


if __name__ == "__main__":
    unittest.main()

"""设备坐标还原、短连通性提示词与 ADB 编码测试。"""

from __future__ import annotations

import unittest

from auto_yuanbao.device import encode_adb_text, generate_connectivity_prompt
from auto_yuanbao.models import ScreenFrame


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


if __name__ == "__main__":
    unittest.main()

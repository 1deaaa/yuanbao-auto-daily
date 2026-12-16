"""Agents 模式（唯一提示源 SKILL.md、无密钥加载与 agentctl CLI 闭环）单元测试。"""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from PIL import Image

from auto_yuanbao.agentctl import handle_agentctl
from auto_yuanbao.config import (
    DEFAULT_PROMPT_PATH,
    TARGET_PACKAGE,
    Config,
    load_system_prompt,
)
from auto_yuanbao.models import ScreenFrame


def _sample_jpeg(color: tuple[int, int, int]) -> bytes:
    img = Image.new("RGB", (518, 768), color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=78)
    return buf.getvalue()


class _FakeCtlDevice:
    def __init__(self, images: list[bytes]):
        self._images = list(images)
        self.calls: list[tuple] = []

    def grant_runtime_permissions(self, package: str = TARGET_PACKAGE) -> None:
        self.calls.append(("grant", package))

    def push_test_image(self, path: Path) -> str:
        self.calls.append(("push", path.name))
        return "/sdcard/Pictures/test.png"

    def launch_app(self, package: str = TARGET_PACKAGE) -> None:
        self.calls.append(("launch", package))

    def wait_app_launched(self, package: str = TARGET_PACKAGE, timeout: float = 22.0) -> float:
        return 0.5

    def wait_settled(self, timeout: float = 20.0) -> float:
        self.calls.append(("wait_settled", timeout))
        return 0.6

    def foreground_info(self) -> tuple[str, str]:
        return TARGET_PACKAGE, ".Main"

    def is_keyboard_visible(self) -> bool:
        return False

    def tap(self, x: int, y: int) -> None:
        self.calls.append(("tap", x, y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 420) -> None:
        self.calls.append(("swipe", x1, y1, x2, y2))

    def press_back(self) -> None:
        self.calls.append(("back",))

    def clear_and_type(self, text: str, **kwargs) -> None:
        self.calls.append(("type", text, kwargs))

    def capture_frame(self) -> ScreenFrame:
        img_bytes = self._images.pop(0) if len(self._images) > 1 else self._images[0]
        return ScreenFrame(
            jpeg_bytes=img_bytes,
            image_width=518,
            image_height=768,
            device_width=1080,
            device_height=1600,
            image_sha256=hashlib.sha256(img_bytes).hexdigest(),
            foreground_package=TARGET_PACKAGE,
            foreground_activity=".Main",
            captured_at=1.0,
        )


class _FakeCtlRuntime:
    def __init__(self, running_ref: dict[str, bool], avd_name: str):
        self.running_ref = running_ref
        self.avd_name = avd_name

    def is_running(self) -> bool:
        return self.running_ref.get(self.avd_name, False)

    def _qemu_pids(self) -> list[int]:
        return [12345] if self.is_running() else []

    def ensure_started(self, *, log_path: Path | None = None) -> None:
        self.running_ref[self.avd_name] = True

    def stop(self) -> None:
        self.running_ref[self.avd_name] = False


class TestAgentsMode(unittest.TestCase):
    def test_skill_prompt_is_single_source_for_both_modes(self) -> None:
        raw_skill = DEFAULT_PROMPT_PATH.read_text(encoding="utf-8")
        self.assertIn("name: yuanbao-daily", raw_skill)
        self.assertIn("agentctl", raw_skill)
        self.assertIn("timer disable", raw_skill)

        api_prompt = load_system_prompt(DEFAULT_PROMPT_PATH)
        self.assertTrue(api_prompt.startswith("# 腾讯元宝每日任务视觉代理"))
        self.assertNotIn("name: yuanbao-daily", api_prompt)
        self.assertNotIn("AGENT_ONLY_START", api_prompt)
        self.assertNotIn("agentctl", api_prompt)
        self.assertIn("confirm_redeem", api_prompt)
        self.assertIn("做同款模板", api_prompt)

    def test_optional_vlm_credentials_and_legacy_prompt_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env.inst1"
            env_file.write_text(
                "INSTANCE_NAME=inst1\nAVD_NAME=yuanbao_a\nPROMPT_PATH=prompts/system.md\n",
                encoding="utf-8",
            )
            cfg = Config.from_env(env_file, require_vlm=False)
            self.assertEqual(cfg.api_key, "")
            self.assertEqual(cfg.prompt_path, DEFAULT_PROMPT_PATH)

            with self.assertRaises(ValueError):
                Config.from_env(env_file, require_vlm=True)

    def test_agentctl_flow_zoom_guardrails_and_serial_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env1 = root / ".env.inst1"
            env2 = root / ".env.inst2"
            env1.write_text(
                f"INSTANCE_NAME=inst1\nAVD_NAME=yuanbao_a\nEMU_CONSOLE_PORT=5558\nSTATE_DIR={root / 'state'}\n",
                encoding="utf-8",
            )
            env2.write_text(
                f"INSTANCE_NAME=inst2\nAVD_NAME=yuanbao_b\nEMU_CONSOLE_PORT=5560\nSTATE_DIR={root / 'state'}\n",
                encoding="utf-8",
            )

            running_ref = {"yuanbao_a": False, "yuanbao_b": False}
            static_jpg = _sample_jpeg((140, 160, 180))
            dev = _FakeCtlDevice([static_jpg, static_jpg, static_jpg, static_jpg])

            def rt_factory(cfg: Config) -> _FakeCtlRuntime:
                return _FakeCtlRuntime(running_ref, cfg.avd_name)

            # 1) up 拉起 inst1
            rc, res_up = handle_agentctl(
                Namespace(agentctl_cmd="up", env_file=env1, fresh=True, reset_daily=True),
                project_root=root,
                runtime_factory=rt_factory,
                device_factory=lambda _c, _r: dev,
            )
            self.assertEqual(rc, 0)
            self.assertTrue(res_up["ok"])
            self.assertTrue(Path(res_up["screen_image"]).is_file())

            # 2) 若另一实例尝试同时 up 必须被串行安全拦住
            rc_c, res_c = handle_agentctl(
                Namespace(agentctl_cmd="up", env_file=env2, fresh=True, reset_daily=False),
                project_root=root,
                runtime_factory=rt_factory,
                device_factory=lambda _c, _r: dev,
            )
            self.assertEqual(rc_c, 1)
            self.assertFalse(res_c["ok"])
            self.assertIn("yuanbao_a", res_c["message"])

            # 3) 单点后画面几乎未变 -> 自动返回红圈 ZoomCrop
            rc_act, res_act = handle_agentctl(
                Namespace(
                    agentctl_cmd="act",
                    env_file=env1,
                    steps=json.dumps([{"op": "tap", "x": 120, "y": 600}]),
                    wait_settled=False,
                    note="tap",
                ),
                project_root=root,
                runtime_factory=rt_factory,
                device_factory=lambda _c, _r: dev,
            )
            self.assertEqual(rc_act, 0)
            self.assertTrue(res_act["auto_zoomed"])
            self.assertIn("可能点偏", res_act["warning"])
            self.assertTrue(Path(res_act["screen_image"]).is_file())
            self.assertTrue(Path(res_act["full_image"]).is_file())

            # 4) 未满次任务摘要禁止切 exchange
            rc_bad_phase, res_bad_phase = handle_agentctl(
                Namespace(
                    agentctl_cmd="mark-phase",
                    env_file=env1,
                    next_phase="exchange",
                    summary="写作3/3、做同款2/3",
                ),
                project_root=root,
                runtime_factory=rt_factory,
                device_factory=lambda _c, _r: dev,
            )
            self.assertEqual(rc_bad_phase, 1)
            self.assertFalse(res_bad_phase["ok"])

            # 5) 满次后允许切 exchange，拦截绿钻误兑，放行目标卡并收尾
            rc_ok_phase, _ = handle_agentctl(
                Namespace(
                    agentctl_cmd="mark-phase",
                    env_file=env1,
                    next_phase="exchange",
                    summary="全部每日任务3/3已完成",
                ),
                project_root=root,
                runtime_factory=rt_factory,
                device_factory=lambda _c, _r: dev,
            )
            self.assertEqual(rc_ok_phase, 0)

            rc_bad_card, res_bad_card = handle_agentctl(
                Namespace(
                    agentctl_cmd="confirm-redeem",
                    env_file=env1,
                    product_name="QQ音乐豪华绿钻3天卡",
                    points=35000,
                    cost=30000,
                    x=250,
                    y=680,
                ),
                project_root=root,
                runtime_factory=rt_factory,
                device_factory=lambda _c, _r: dev,
            )
            self.assertEqual(rc_bad_card, 1)
            self.assertIn("绿钻", res_bad_card["message"])

            rc_good_card, res_good_card = handle_agentctl(
                Namespace(
                    agentctl_cmd="confirm-redeem",
                    env_file=env1,
                    product_name="QQ超级会员3天卡",
                    points=35000,
                    cost=30000,
                    x=250,
                    y=680,
                ),
                project_root=root,
                runtime_factory=rt_factory,
                device_factory=lambda _c, _r: dev,
            )
            self.assertEqual(rc_good_card, 0)
            self.assertEqual(res_good_card["exchange_status"], "redeemed")

            handle_agentctl(
                Namespace(
                    agentctl_cmd="mark-phase",
                    env_file=env1,
                    next_phase="home",
                    summary="已使用QQ超级会员3天卡",
                ),
                project_root=root,
                runtime_factory=rt_factory,
                device_factory=lambda _c, _r: dev,
            )
            rc_fin, res_fin = handle_agentctl(
                Namespace(
                    agentctl_cmd="finish",
                    env_file=env1,
                    summary="全部完成",
                    down=True,
                ),
                project_root=root,
                runtime_factory=rt_factory,
                device_factory=lambda _c, _r: dev,
            )
            self.assertEqual(rc_fin, 0)
            self.assertTrue(res_fin["ok"])
            self.assertFalse(running_ref["yuanbao_a"])


if __name__ == "__main__":
    unittest.main()

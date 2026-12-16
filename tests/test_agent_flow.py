"""端到端主循环测试：正常闭环、兑换误点拦截恢复、包名围栏拉回与退出码 75。"""

from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from auto_yuanbao.agent import DailyAgent
from auto_yuanbao.config import (
    DEFAULT_PROMPT_PATH,
    EXIT_MANUAL_ACTION,
    EXIT_OK,
    TARGET_PACKAGE,
    Config,
)
from auto_yuanbao.guardrails import DailyState
from auto_yuanbao.models import ScreenFrame, ToolResult, UsageRecord, UsageSummary


def _jpeg_bytes(color: tuple[int, int, int]) -> bytes:
    img = Image.new("RGB", (648, 960), color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=75)
    return buf.getvalue()


class _FakeDevice:
    def __init__(self, packages: list[str] | None = None):
        self.calls: list[tuple] = []
        self._frame_idx = 0
        self._packages = list(packages or [])

    def launch_app(self, package: str = TARGET_PACKAGE) -> None:
        self.calls.append(("launch_app", package))

    def capture_frame(self) -> ScreenFrame:
        self._frame_idx += 1
        raw = _jpeg_bytes((self._frame_idx * 30 % 255, 60, 120))
        return ScreenFrame(
            jpeg_bytes=raw,
            image_width=648,
            image_height=960,
            device_width=1080,
            device_height=1600,
            image_sha256=hashlib.sha256(raw).hexdigest(),
            foreground_package=TARGET_PACKAGE,
            foreground_activity=".Main",
            captured_at=float(self._frame_idx),
        )

    def tap(self, x: int, y: int) -> None:
        self.calls.append(("tap", x, y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 400) -> None:
        self.calls.append(("swipe", x1, y1, x2, y2, duration_ms))

    def long_press(self, x: int, y: int, duration_ms: int = 2000) -> None:
        self.calls.append(("long_press", x, y, duration_ms))

    def press_back(self) -> None:
        self.calls.append(("back",))

    def clear_and_type(self, text: str) -> None:
        self.calls.append(("type", text))

    def wait_settled(self, timeout: float = 20.0) -> float:
        self.calls.append(("wait_settled", timeout))
        return 1.2

    def foreground_info(self) -> tuple[str, str]:
        if self._packages:
            return self._packages.pop(0), ".Act"
        return TARGET_PACKAGE, ".Main"

    def push_test_image(self, path: Path) -> str:
        self.calls.append(("push_image", str(path)))
        return "/sdcard/Pictures/auto_yuanbao_test.png"


class _FakeVlm:
    def __init__(self, script: list[tuple[str, dict]]):
        self.script = list(script)
        self.results: list[ToolResult] = []
        self.usage_summary = UsageSummary()
        self._n = 0

    def decide_next(self, frame: ScreenFrame, status_text: str):
        self._n += 1
        name, args = self.script.pop(0)
        usage = UsageRecord(prompt_tokens=2000, cached_tokens=1500, completion_tokens=100)
        self.usage_summary.add(usage)
        return name, args, f"c{self._n}", usage

    def record_tool_result(self, call_id: str, result: ToolResult) -> None:
        self.results.append(result)


class TestAgentFlow(unittest.TestCase):
    def _config(self, tmp: str) -> Config:
        return Config(
            model_id="test",
            base_url="http://localhost/v1",
            api_key="k",
            prompt_path=DEFAULT_PROMPT_PATH,
            state_dir=Path(tmp) / "state",
            report_dir=Path(tmp) / "reports",
        )

    def test_full_flow_with_external_fence_and_foreign_redeem_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            # 第 1 次动作跳到微信被包名围栏拉回，后续正常
            dev = _FakeDevice(packages=["com.tencent.mm", TARGET_PACKAGE])
            vlm = _FakeVlm(
                [
                    ("act", {"steps": [{"op": "tap", "x": 100, "y": 200}]}),
                    (
                        "act",
                        {
                            "steps": [
                                {"op": "tap", "x": 300, "y": 800},
                                {"op": "type_short_prompt"},
                                {"op": "tap", "x": 600, "y": 800},
                            ],
                            "wait_settled": True,
                        },
                    ),
                    ("mark_phase", {"next_phase": "exchange", "summary": "全部任务已完成"}),
                    # 先故意尝试误兑绿钻，必须被拦截
                    (
                        "confirm_redeem",
                        {
                            "product_name": "QQ音乐绿钻3天卡",
                            "points": 35000,
                            "cost": 20000,
                            "x": 320,
                            "y": 700,
                        },
                    ),
                    ("skip_redeem", {"reason": "目标卡积分不足", "points": 12000, "cost": 30000}),
                    ("finish", {"summary": "今日任务完成，积分不足已安全跳过兑换"}),
                ]
            )
            agent = DailyAgent(cfg, dev, vlm)
            outcome = agent.run()

            self.assertEqual(outcome.exit_code, EXIT_OK)
            self.assertEqual(outcome.status, "SUCCESS")
            self.assertIsNotNone(outcome.report_path)
            self.assertTrue(outcome.report_path.is_file())
            # 确认第 1 次外跳微信被拒绝且拉回
            self.assertFalse(vlm.results[0].ok)
            self.assertIn("包名围栏", vlm.results[0].message)
            # 确认绿钻兑换被安全拦截
            self.assertFalse(vlm.results[3].ok)
            self.assertIn("安全拦截", vlm.results[3].message)

    def test_need_human_exits_75(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            dev = _FakeDevice()
            vlm = _FakeVlm([("need_human", {"reason": "需要短信验证码登录"})])
            agent = DailyAgent(cfg, dev, vlm)
            outcome = agent.run()
            self.assertEqual(outcome.exit_code, EXIT_MANUAL_ACTION)
            self.assertEqual(outcome.status, "MANUAL_REQUIRED")

    def test_missed_tap_triggers_red_circle_self_correction(self) -> None:
        """单点 tap 后画面几乎无变化时，下一帧应自动带红圈标注与校准提示。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            same_jpeg = _jpeg_bytes((100, 120, 140))

            class _StaticDevice(_FakeDevice):
                def capture_frame(self) -> ScreenFrame:
                    return ScreenFrame(
                        jpeg_bytes=same_jpeg,
                        image_width=648,
                        image_height=960,
                        device_width=1080,
                        device_height=1600,
                        image_sha256=hashlib.sha256(same_jpeg).hexdigest(),
                        foreground_package=TARGET_PACKAGE,
                        foreground_activity=".Main",
                        captured_at=1.0,
                    )

            seen_statuses: list[str] = []
            seen_shas: list[str] = []

            class _SpyVlm(_FakeVlm):
                def decide_next(self, frame: ScreenFrame, status_text: str):
                    seen_statuses.append(status_text)
                    seen_shas.append(frame.image_sha256)
                    return super().decide_next(frame, status_text)

            dev = _StaticDevice()
            vlm = _SpyVlm(
                [
                    ("act", {"steps": [{"op": "tap", "x": 580, "y": 238}]}),
                    ("need_human", {"reason": "stop"}),
                ]
            )
            agent = DailyAgent(cfg, dev, vlm)
            agent.run()

            self.assertEqual(len(seen_statuses), 2)
            # 第 2 帧因画面未变，触发 ZoomClick + 红圈自纠：提示含校准文案且图片 SHA 发生变化
            self.assertIn("红色圆圈十字", seen_statuses[1])
            self.assertIn("局部无损放大", seen_statuses[1])
            self.assertIn("已使用", seen_statuses[1])
            self.assertNotEqual(seen_shas[0], seen_shas[1])

    def test_zoom_in_tool_and_swipe_boundary_warning(self) -> None:
        """主动调用 zoom_in 与滑动触底（MAD<1.5）应分别触发局部放大帧与边界停止告警。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            same_jpeg = _jpeg_bytes((80, 90, 100))

            class _StaticDevice(_FakeDevice):
                def capture_frame(self) -> ScreenFrame:
                    return ScreenFrame(
                        jpeg_bytes=same_jpeg,
                        image_width=518,
                        image_height=768,
                        device_width=1080,
                        device_height=1600,
                        image_sha256=hashlib.sha256(same_jpeg).hexdigest(),
                        foreground_package=TARGET_PACKAGE,
                        foreground_activity=".Main",
                        captured_at=1.0,
                    )

            seen_statuses: list[str] = []
            seen_shas: list[str] = []

            class _SpyVlm(_FakeVlm):
                def decide_next(self, frame: ScreenFrame, status_text: str):
                    seen_statuses.append(status_text)
                    seen_shas.append(frame.image_sha256)
                    return super().decide_next(frame, status_text)

            dev = _StaticDevice()
            vlm = _SpyVlm(
                [
                    ("zoom_in", {"x": 135, "y": 715, "note": "看清做同款小按钮"}),
                    ("act", {"steps": [{"op": "swipe", "direction": "up"}]}),
                    ("need_human", {"reason": "done"}),
                ]
            )
            agent = DailyAgent(cfg, dev, vlm)
            agent.run()

            self.assertEqual(len(seen_statuses), 3)
            self.assertIn("局部无损放大", seen_statuses[1])
            self.assertNotEqual(seen_shas[0], seen_shas[1])
            self.assertIn("到达页面边界", seen_statuses[2])
            self.assertIn("严禁继续同方向空滑", seen_statuses[2])

    def test_type_preserves_keyboard_when_already_shown_and_forwards_clear_flag(self) -> None:
        """截屏时软键盘已展开，执行输入+点击发送时应保持键盘不收起，防止发送按钮下移点空。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            recorded: list[tuple[str, bool, bool]] = []

            class _KbdUpDevice(_FakeDevice):
                def is_keyboard_visible(self) -> bool:
                    return True

                def clear_and_type(
                    self,
                    text: str,
                    *,
                    hide_keyboard: bool = False,
                    clear_existing: bool = True,
                ) -> None:
                    recorded.append((text, hide_keyboard, clear_existing))

            dev = _KbdUpDevice()
            vlm = _FakeVlm(
                [
                    (
                        "act",
                        {
                            "steps": [
                                {"op": "type_short_prompt", "clear": False},
                                {"op": "tap", "x": 485, "y": 440},
                            ]
                        },
                    ),
                    ("need_human", {"reason": "done"}),
                ]
            )
            DailyAgent(cfg, dev, vlm).run()
            self.assertEqual(len(recorded), 1)
            _, hide_kbd, clear_ex = recorded[0]
            self.assertFalse(hide_kbd)
            self.assertFalse(clear_ex)

    def test_typing_batch_does_not_trigger_missed_tap_zoom_false_alarm(self) -> None:
        """含文本录入的发送连招即便新旧回复同位覆盖导致 MAD<1.5，也不得误报点偏放大。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            same_jpeg = _jpeg_bytes((110, 130, 150))

            class _StaticChatDevice(_FakeDevice):
                def capture_frame(self) -> ScreenFrame:
                    return ScreenFrame(
                        jpeg_bytes=same_jpeg,
                        image_width=518,
                        image_height=768,
                        device_width=1080,
                        device_height=1600,
                        image_sha256=hashlib.sha256(same_jpeg).hexdigest(),
                        foreground_package=TARGET_PACKAGE,
                        foreground_activity=".Main",
                        captured_at=1.0,
                    )

            seen_statuses: list[str] = []
            seen_shas: list[str] = []

            class _SpyVlm(_FakeVlm):
                def decide_next(self, frame: ScreenFrame, status_text: str):
                    seen_statuses.append(status_text)
                    seen_shas.append(frame.image_sha256)
                    return super().decide_next(frame, status_text)

            dev = _StaticChatDevice()
            vlm = _SpyVlm(
                [
                    (
                        "act",
                        {
                            "steps": [
                                {"op": "tap", "x": 250, "y": 700},
                                {"op": "type_short_prompt"},
                                {"op": "tap", "x": 475, "y": 705},
                            ],
                            "wait_settled": True,
                        },
                    ),
                    ("need_human", {"reason": "done"}),
                ]
            )
            DailyAgent(cfg, dev, vlm).run()
            self.assertEqual(len(seen_statuses), 2)
            self.assertNotIn("可能点偏", seen_statuses[1])
            self.assertEqual(seen_shas[0], seen_shas[1])

    def test_hidden_keyboard_batch_hides_only_for_bottom_tap_target(self) -> None:
        """截屏时软键盘未展开：若后续 tap 在键盘上方(如y=420)应保持键盘展开，若在底部原位(y=700)则收起键盘。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            recorded: list[bool] = []

            class _HiddenKbdDevice(_FakeDevice):
                def is_keyboard_visible(self) -> bool:
                    return False

                def clear_and_type(
                    self,
                    text: str,
                    *,
                    hide_keyboard: bool = False,
                    clear_existing: bool = True,
                ) -> None:
                    recorded.append(hide_keyboard)

            dev = _HiddenKbdDevice()
            vlm = _FakeVlm(
                [
                    (
                        "act",
                        {
                            "steps": [
                                {"op": "tap", "x": 220, "y": 695},
                                {"op": "type_short_prompt"},
                                {"op": "tap", "x": 472, "y": 420},
                            ]
                        },
                    ),
                    (
                        "act",
                        {
                            "steps": [
                                {"op": "tap", "x": 220, "y": 695},
                                {"op": "type_short_prompt"},
                                {"op": "tap", "x": 472, "y": 700},
                            ]
                        },
                    ),
                    ("need_human", {"reason": "done"}),
                ]
            )
            DailyAgent(cfg, dev, vlm).run()
            self.assertEqual(recorded, [False, True])

    def test_mark_phase_exchange_blocks_incomplete_summary_in_agent(self) -> None:
        """代理在摘要中仍汇报未满次非邀请任务时，mark_phase(exchange) 必须被拒绝且状态不切换。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._config(tmp)
            dev = _FakeDevice()
            vlm = _FakeVlm(
                [
                    (
                        "mark_phase",
                        {
                            "next_phase": "exchange",
                            "summary": "趣问3/3、写作3/3、做同款2/3并已提交",
                        },
                    ),
                    ("need_human", {"reason": "stop"}),
                ]
            )
            DailyAgent(cfg, dev, vlm).run()
            st = DailyState.load(cfg.state_path, cfg.timezone_name)
            self.assertFalse(st.tasks_done)
            self.assertEqual(st.phase, "tasks")


if __name__ == "__main__":
    unittest.main()

"""前缀缓存纯追加不变量、宽跨度淘汰与成本核算测试。"""

from __future__ import annotations

import hashlib
import json
import unittest
from types import SimpleNamespace

from auto_yuanbao.config import PROJECT_ROOT, Config
from auto_yuanbao.models import ScreenFrame, ToolResult
from auto_yuanbao.vlm import VlmClient, _message_digest


def _make_config() -> Config:
    return Config(
        model_id="test-model",
        base_url="http://localhost:9999/v1",
        api_key="test-key",
        reasoning_effort="medium",
        prompt_path=PROJECT_ROOT / "prompts" / "system.md",
    )


def _make_frame(tag: str) -> ScreenFrame:
    raw = f"fake-jpeg-{tag}".encode()
    return ScreenFrame(
        jpeg_bytes=raw,
        image_width=648,
        image_height=960,
        device_width=1080,
        device_height=1600,
        image_sha256=hashlib.sha256(raw).hexdigest(),
        foreground_package="com.tencent.hunyuan.app.chat",
        foreground_activity=".MainActivity",
        captured_at=1.0,
    )


class _FakeCompletions:
    def __init__(self, responses: list[tuple[str, dict]]):
        self.responses = list(responses)
        self.captured_requests: list[dict] = []

    def create(self, **kwargs):
        # 深拷贝保存每次请求的 messages 与参数
        self.captured_requests.append(json.loads(json.dumps(kwargs, ensure_ascii=False)))
        name, args = self.responses.pop(0)
        tc = SimpleNamespace(
            id=f"call_{len(self.captured_requests)}",
            function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)),
        )
        msg = SimpleNamespace(content=None, tool_calls=[tc])
        usage = SimpleNamespace(
            prompt_tokens=2000 + len(self.captured_requests) * 300,
            completion_tokens=120,
            prompt_tokens_details=SimpleNamespace(cached_tokens=1500),
            completion_tokens_details=SimpleNamespace(reasoning_tokens=60),
        )
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage)


class TestPrefixCache(unittest.TestCase):
    def test_strict_append_only_and_same_screen_dedup(self) -> None:
        fake_comp = _FakeCompletions(
            [
                ("act", {"steps": [{"op": "tap", "x": 100, "y": 200}]}),
                ("zoom_in", {"x": 135, "y": 715, "note": "zoom"}),
                ("act", {"steps": [{"op": "tap", "x": 135, "y": 715}]}),
                ("act", {"steps": [{"op": "swipe", "x1": 300, "y1": 700, "x2": 300, "y2": 200}]}),
            ]
        )
        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=fake_comp))
        vlm = VlmClient(_make_config(), client=fake_client)

        f1 = _make_frame("page-1")
        f2 = _make_frame("page-2")

        _, _, cid1, _ = vlm.decide_next(f1, "状态1")
        vlm.record_tool_result(cid1, ToolResult(True, "ok1"))

        # 同屏第二帧不应重复带图
        _, _, cid2, _ = vlm.decide_next(f1, "状态2")
        vlm.record_tool_result(cid2, ToolResult(True, "ok2"))

        # 换页第三帧（或 ZoomCrop 新观测）应纯追加新截图，不改写前面的任何消息
        f_zoom = _make_frame("zoom-crop")
        _, _, cid3, _ = vlm.decide_next(f_zoom, "状态3-放大")
        vlm.record_tool_result(cid3, ToolResult(True, "ok3"))
        _, _, cid4, _ = vlm.decide_next(f2, "状态4")
        vlm.record_tool_result(cid4, ToolResult(True, "ok4"))

        reqs = fake_comp.captured_requests
        self.assertEqual(len(reqs), 4)

        # 验证每次请求都是上一轮消息列表的严格前缀扩展
        for prev, curr in zip(reqs, reqs[1:], strict=False):
            prev_digests = [_message_digest(m) for m in prev["messages"]]
            curr_digests = [_message_digest(m) for m in curr["messages"]]
            self.assertEqual(curr_digests[: len(prev_digests)], prev_digests)
            self.assertEqual(prev["tools"], curr["tools"])
            self.assertEqual(curr["extra_body"]["reasoning_effort"], "medium")

        # 验证第 2 轮同屏消息是纯文本（不含 image_url）
        self.assertIsInstance(reqs[1]["messages"][-1]["content"], str)
        # 验证第 3 轮 ZoomCrop / 第 4 轮换页消息含新图
        self.assertIsInstance(reqs[2]["messages"][-1]["content"], list)
        self.assertIsInstance(reqs[3]["messages"][-1]["content"], list)

    def test_trim_respects_page_boundary(self) -> None:
        fake_comp = _FakeCompletions(
            [("act", {"steps": [{"op": "back"}]}) for _ in range(6)]
        )
        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=fake_comp))
        # 设置较小触发/目标阈值以验证按页淘汰
        vlm = VlmClient(_make_config(), client=fake_client, trim_trigger=1800, trim_target=800)

        for i in range(6):
            _, _, cid, _ = vlm.decide_next(_make_frame(f"p{i}"), f"状态{i}")
            vlm.record_tool_result(cid, ToolResult(True, f"res{i}"))

        self.assertTrue(vlm._trimmed_archive)
        self.assertLess(len(vlm.transcript), 18)
        # 淘汰后第一条消息必须是页面起点 user 消息，不能残留孤立 tool 消息
        self.assertEqual(vlm.transcript[0]["role"], "user")


if __name__ == "__main__":
    unittest.main()

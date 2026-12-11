"""第二实例差异场景回归测试：浅色主题、语音输入栏与 0/1 及已领取口径。"""

from __future__ import annotations

import os
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import yuanbao_daily as task


class 第二实例兼容测试(unittest.TestCase):
    @staticmethod
    def _config():
        test_state_path = Path("/tmp/auto-daily-inst2-test-state.json")
        test_state_path.unlink(missing_ok=True)
        with patch.dict(
            os.environ,
            {
                "API_KEY": "test-only-key",
                "STATE_PATH": str(test_state_path),
                "SCAN_EXTRA_TASKS": "false",
            },
            clear=True,
        ):
            return task.Config.from_env(Path(__file__).with_name(".env.test"))

    def test_浅色主题正常福利页不会误触发奖励遮罩关闭点击(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        observation = task.Observation(b"png", "", "", (), "WelfareWebActivity", "welfare")

        with patch(
            "yuanbao_daily.executor_exchange.png_pixel",
            return_value=(248, 248, 248, 255),
        ):
            with patch("time.sleep"):
                self.assertFalse(executor._dismiss_reward_popup(observation))
        self.assertEqual(calls, [])

    def test_聊天语音模式下入口证据识别切换键盘并自动切换为文本输入(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        executor.config = self._config()
        executor.prompt_variant = None
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))

        voice_chat_nodes = (
            task.Node(
                "", "", "com.tencent.hunyuan.app.chat:id/conversation_list_layout",
                "android.view.ViewGroup", True, True, task.Bounds(0, 0, 1080, 1383),
            ),
            task.Node(
                "按住 说话", "", "", "android.widget.TextView", False, True,
                task.Bounds(481, 1393, 600, 1434),
            ),
            task.Node(
                "", "切换键盘", "", "android.widget.ImageView", False, True,
                task.Bounds(924, 1393, 965, 1434),
            ),
        )
        voice_obs = task.Observation(
            b"png", "", "", voice_chat_nodes, "YBHomeActivityV2", "chat"
        )
        evidence = executor._entry_evidence(voice_obs)
        self.assertTrue(evidence["input"])

        kb_obs_empty = task.Observation(
            b"png",
            "",
            "",
            (
                task.Node(
                    "", "", "edConversationInput", "android.widget.EditText",
                    True, True, task.Bounds(102, 925, 910, 1026),
                ),
            ),
            "YBHomeActivityV2",
            "chat",
        )
        kb_obs_filled = task.Observation(
            b"png",
            "",
            "",
            (
                task.Node(
                    executor._fixed_prompt(), "", "edConversationInput",
                    "android.widget.EditText", True, True, task.Bounds(102, 925, 910, 1026),
                ),
            ),
            "YBHomeActivityV2",
            "chat",
        )
        observations = [voice_obs, kb_obs_empty, kb_obs_filled]
        executor._initial_observation = lambda: observations[0]
        executor.observe = lambda: observations.pop(0) if observations else kb_obs_filled
        executor._chat_attachment_sheet_visible = lambda _obs: False

        result = executor._do_input_test_prompt({})
        self.assertTrue(result.ok, result.message)
        self.assertEqual(calls[0], ("tap", "944", "1413"))

    def test_新账号单次任务与已领取趣问同款本地解析与对账推进(self):
        nodes = (
            task.Node(
                "做同款模版得积分", "", "", "android.widget.TextView",
                False, True, task.Bounds(64, 520, 320, 560),
            ),
            task.Node(
                "试试大家都在玩的模版，已完成", "", "", "android.widget.TextView",
                False, True, task.Bounds(64, 570, 380, 600),
            ),
            task.Node(
                "趣问元宝得积分", "", "", "android.widget.TextView",
                False, True, task.Bounds(64, 1100, 320, 1140),
            ),
            task.Node(
                "已领取", "", "", "android.widget.TextView",
                False, True, task.Bounds(340, 1100, 420, 1140),
            ),
            task.Node(
                "当日凌晨0点更新任务", "", "", "android.widget.TextView",
                False, True, task.Bounds(64, 1200, 360, 1230),
            ),
            task.Node(
                "使用写作能力生成结果，已完成 (0/1)", "", "", "android.widget.TextView",
                False, True, task.Bounds(64, 1260, 500, 1300),
            ),
            task.Node(
                "拍摄题目生成结果，已完成 (0/1)", "", "", "android.widget.TextView",
                False, True, task.Bounds(64, 1340, 500, 1380),
            ),
            task.Node(
                "使用P图能力生成结果，已完成 (0/1)", "", "", "android.widget.TextView",
                False, True, task.Bounds(64, 1420, 500, 1460),
            ),
            task.Node(
                "使用拍题能力", "", "", "android.widget.TextView",
                False, True, task.Bounds(64, 1310, 300, 1340),
            ),
        )
        observation = task.Observation(b"", "", "", nodes, "WelfareWebActivity", "welfare")
        self.assertEqual(
            task.parse_local_welfare_progress(observation),
            {
                "available_tasks": [
                    "question",
                    "writing",
                    "image",
                    "photo_question",
                    "same_template",
                ],
                "question": 1,
                "writing": 0,
                "image": 0,
                "photo_question": 0,
                "same_template": 1,
            },
        )
        self.assertEqual(
            task.parse_local_welfare_targets(observation),
            {
                "question": 1,
                "writing": 1,
                "image": 1,
                "photo_question": 1,
                "same_template": 1,
            },
        )

        # 纯截图状态下通过 report_tasks 上报已领取与 0/1 目标也能立即从 question 推进到 writing
        executor = SimpleNamespace(width=1080, height=1600, set_prompt_variant=lambda _v: None)
        workflow = task.Workflow(self._config(), executor)
        workflow.daily_ability_done = True
        workflow.phase = "open_target"
        workflow.target = "question"
        workflow.expected_count = 1
        blind_obs = task.Observation(b"png", "", "", (), "WelfareWebActivity", "welfare")
        res = workflow.dispatch(
            "report_tasks",
            {
                "available_tasks": ["writing", "image", "photo_question"],
                "question": 1,
                "question_target": 1,
                "writing": 0,
                "writing_target": 1,
                "image": 0,
                "image_target": 1,
                "photo_question": 0,
                "photo_question_target": 1,
                "same_template": 1,
                "same_template_target": 1,
            },
            blind_obs,
        )
        self.assertTrue(res.ok, res.message)
        self.assertEqual(workflow.target, "writing")
        self.assertEqual(workflow._task_target("writing"), 1)
        self.assertEqual(workflow.expected_count, 1)

    def test_视觉观测注入真实截图像素分辨率并跳过WebView重复超时等待(self):
        # 构造最小合法 PNG IHDR（1080x1600），验证模型首帧会收到准确像素尺寸
        ihdr = struct.pack(">IIBBBBB", 1080, 1600, 8, 6, 0, 0, 0)
        fake_png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"
        obs = task.Observation(fake_png, "", "", (), "WelfareWebActivity", "welfare")
        msg = task.VisionModel._current_observation(obs, "阶段=open_target", None)
        text = msg["content"][0]["text"]
        self.assertIn("截图分辨率：1080x1600", text)
        self.assertIn("0<=x<1080", text)
        self.assertIn("0<=y<1600", text)

        # WebView 超时一次后立即降级截图观测，不再重复阻塞第二个 8 秒超时
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        executor._welfare_context = True
        executor._same_template_reveal_done = True
        executor.device = SimpleNamespace(
            screenshot=lambda: fake_png,
            input=Mock(),
            activity=lambda: "com.tencent.hunyuan.app.chat/.biz.welfare.ui.WelfareWebActivity",
            ui_dump=Mock(side_effect=task.AgentError("ADB 超时：shell")),
        )
        observed = executor.observe()
        self.assertEqual(observed.stage, "welfare")
        self.assertEqual(executor.device.ui_dump.call_count, 1)

    def test_深色主题模板卡片局部白区不会误触发奖励遮罩关闭点击(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        observation = task.Observation(b"png", "", "", (), "WelfareWebActivity", "welfare")

        def pixel(_image, x, y):
            if (x, y) == (540, 1136):
                return (248, 248, 248, 255)
            return (18, 18, 18, 255)

        with patch("yuanbao_daily.executor_exchange.png_pixel", side_effect=pixel):
            with patch("time.sleep"):
                self.assertFalse(executor._dismiss_reward_popup(observation))
        self.assertEqual(calls, [])

    def test_视觉重规划失败落点标注仅追加新帧不改写前缀(self):
        from PIL import Image
        import io
        from yuanbao_daily.vision import _annotate_failed_taps

        canvas = Image.new("RGB", (1080, 1600), (255, 255, 255))
        buf = io.BytesIO()
        canvas.save(buf, format="PNG")
        raw_png = buf.getvalue()

        marked = _annotate_failed_taps(raw_png, ((978, 984),))
        self.assertNotEqual(marked, raw_png)
        with Image.open(io.BytesIO(marked)) as img:
            center_right = img.getpixel((978 + 20, 984))
            self.assertGreater(center_right[0], 200)
            self.assertLess(center_right[1], 50)
        # 非 PNG 假字节在测试桩中安全透传
        self.assertEqual(_annotate_failed_taps(b"fake", ((10, 20),)), b"fake")

        # 确认 next_tool(failed_taps=...) 通过纯追加产生新截图 epoch，且不修改前序消息
        cfg = self._config()
        model = task.VisionModel(cfg)
        def fake_resp(name: str, args: str):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            tool_calls=[
                                SimpleNamespace(
                                    id="call-1",
                                    function=SimpleNamespace(
                                        name=name,
                                        arguments=args,
                                    ),
                                )
                            ],
                            content="",
                        )
                    )
                ],
                usage=None,
            )
        obs = task.Observation(raw_png, "", "", (), "WelfareWebActivity", "welfare")
        with patch.object(model, "_request", side_effect=[fake_resp("tap", '{"x":978,"y":984}'), fake_resp("tap", '{"x":964,"y":1127}')]):
            model.next_tool(obs, "phase=open_target")
            first_epoch_msg_snapshot = model._epoch_messages[0]
            model.record_tool_result("call-1", task.ToolResult(False, "未命中", {"stage": "welfare", "failed_tap": (978, 984)}))
            model.next_tool(obs, "phase=open_target", failed_taps=((978, 984),))
        self.assertIs(model._epoch_messages[0], first_epoch_msg_snapshot)
        self.assertEqual(len(model._epoch_messages), 4)

    def test_入口点击后空树停留在福利Activity时轮询activity不重复阻塞dump(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        executor._welfare_context = True
        welfare = task.Observation(
            b"old", "", "", (),
            "com.tencent.hunyuan.app.chat/.biz.welfare.ui.WelfareWebActivity",
            "welfare",
        )
        chat = task.Observation(
            b"chat", "", "", (),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "chat",
        )
        executor.observe = Mock(side_effect=[welfare, chat, chat])
        executor.device = SimpleNamespace(
            activity=Mock(
                side_effect=[
                    "com.tencent.hunyuan.app.chat/.biz.welfare.ui.WelfareWebActivity",
                    "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
                ]
            ),
            screenshot=Mock(return_value=b"latest"),
            input=Mock(),
        )
        with patch("time.sleep"):
            result = executor._observe_after_entry_tap()
        self.assertEqual(result.stage, "chat")
        self.assertEqual(executor.observe.call_count, 2)

    def test_TaskLoop记录并向视觉重规划透传同阶段失败点击坐标(self):
        from yuanbao_daily.runner_loop import Action, TaskLoop

        cfg = self._config()
        executor = SimpleNamespace(
            width=1080,
            height=1600,
            observe=Mock(),
            execute=Mock(
                return_value=task.ToolResult(
                    False,
                    "未命中",
                    {"stage": "welfare", "failed_tap": (978, 984), "visual_replan": True},
                )
            ),
        )
        workflow = task.Workflow(cfg, executor)
        workflow.phase = "open_target"
        workflow.target = "writing"
        workflow.progress["writing"] = 0
        workflow.task_targets["writing"] = 1
        model = SimpleNamespace(
            next_tool=Mock(return_value=("tap", {"x": 964, "y": 1127}, "c2")),
            record_tool_result=Mock(),
            record_local_tool_result=Mock(),
        )
        loop = TaskLoop(cfg, executor, workflow, model)
        obs = task.Observation(b"img", "", "", (), "WelfareWebActivity", "welfare")
        action = Action("tap", {"x": 978, "y": 984}, "c1", False, True, "ctx")
        loop._apply_result(1, obs, "state1", (), action)
        self.assertEqual(loop._active_failed_taps("welfare"), ((978, 984),))
        self.assertEqual(loop._active_failed_taps("chat"), ())
        loop._select_visual_action(obs, "ctx", True)
        self.assertEqual(model.next_tool.call_args.kwargs["failed_taps"], ((978, 984),))

    def test_中文拼音输入法拦截英文文本时自动用ShiftSpace切换英文态并重输(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        executor.config = self._config()
        executor.config = task.Config(
            **{**executor.config.__dict__, "test_prompt": "What is 2 plus 2?"}
        )
        executor.prompt_variant = None
        calls = []

        def fake_input(*args):
            calls.append(args)

        executor.device = SimpleNamespace(input=fake_input)
        empty_input = task.Observation(
            b"img", "", "",
            (
                task.Node(
                    "", "", "edConversationInput", "android.widget.EditText",
                    True, True, task.Bounds(38, 826, 944, 939),
                ),
            ),
            "YBHomeActivityV2", "writing",
        )
        mangled_input = task.Observation(
            b"img", "", "",
            (
                task.Node(
                    "What is p2US？2", "", "edConversationInput", "android.widget.EditText",
                    True, True, task.Bounds(38, 826, 944, 939),
                ),
            ),
            "YBHomeActivityV2", "writing",
        )
        exact_input = task.Observation(
            b"img", "", "",
            (
                task.Node(
                    "What is 2 plus 2?", "", "edConversationInput", "android.widget.EditText",
                    True, True, task.Bounds(38, 826, 944, 939),
                ),
            ),
            "YBHomeActivityV2", "writing",
        )
        executor.observe = Mock(
            side_effect=[
                mangled_input,  # 第1轮第1次检查被拼音改写
                mangled_input,  # 第2轮进入时刷新到的当前文本
                empty_input,  # 第2轮清空后确认
                exact_input,  # 第2轮 Shift+Space 后键入成功
            ]
        )
        timeline = iter([0.0, 1.0, 2.0, 3.0, 10.0, 11.0, 12.0])
        with patch("time.sleep"), patch("time.monotonic", side_effect=lambda: next(timeline, 99.0)):
            result = executor._input_fixed_prompt(empty_input)

        self.assertTrue(result.ok, result.message)
        self.assertIn(("keycombination", "59", "62"), calls)
        # 验证英文输入态下聚焦漏字不会误触发 Shift+Space 切到中文
        self.assertFalse(executor._looks_like_ime_interference("What is 2 plus 2?", "hat is 2 plus 2?"))
        self.assertTrue(executor._looks_like_ime_interference("What is 2 plus 2?", "What is p2US？2"))
        self.assertTrue(executor._looks_like_ime_interference("What is 2 plus 2?", "What is 2plus2"))

    def test_接管模式下extra_tasks调用report_extra_tasks正常推进到兑换阶段(self):
        executor = SimpleNamespace(width=1080, height=1600)
        workflow = task.Workflow(self._config(), executor)
        workflow.phase = "extra_tasks"
        workflow.target = None
        workflow.daily_ability_done = True
        workflow.progress = {key: 1 for key in task.TASK_ORDER}
        workflow.task_targets = {key: 1 for key in task.TASK_ORDER}
        workflow.enter_escalation("blind_observation", "纯截图巡查新增任务")

        obs = task.Observation(b"img", "", "", (), "WelfareWebActivity", "welfare")
        result = workflow.dispatch(
            "report_extra_tasks",
            {"done": True, "remaining_tasks": [], "excluded_tasks": ["邀请好友"]},
            obs,
        )
        self.assertTrue(result.ok, result.message)
        self.assertEqual(workflow.phase, "open_exchange")
        self.assertFalse(workflow.takeover)
        self.assertEqual(workflow.escalation_kind, "")

    def test_视口外未列出做同款的连续视觉报告不会回退已完成进度(self):
        executor = SimpleNamespace(
            width=1080,
            height=1600,
            _welfare_task_catalog_scrolled=True,
        )
        workflow = task.Workflow(self._config(), executor)
        workflow.phase = "report"
        workflow.daily_ability_done = True
        workflow.progress["question"] = 1
        workflow.progress["same_template"] = 1
        workflow.progress["writing"] = 1
        workflow.task_targets = {key: 1 for key in task.TASK_ORDER}
        obs = task.Observation(b"img", "", "", (), "WelfareWebActivity", "welfare")

        for round_idx in range(3):
            workflow.phase = "report"
            workflow.target = "photo_question" if round_idx else None
            workflow.expected_count = 1 if round_idx else None
            res = workflow.dispatch(
                "report_tasks",
                {
                    "available_tasks": ["question", "writing", "image", "photo_question"],
                    "question": 1,
                    "question_target": 1,
                    "writing": 1,
                    "writing_target": 1,
                    "image": 1,
                    "image_target": 1,
                    "photo_question": 1 if round_idx == 2 else 0,
                    "photo_question_target": 1,
                    "same_template": 0,
                    "same_template_target": 1,
                },
                obs,
            )
            if round_idx in (0, 2):
                self.assertTrue(res.ok, res.message)
            else:
                self.assertFalse(res.ok)

        self.assertEqual(workflow.progress["same_template"], 1)
        self.assertEqual(workflow.progress["photo_question"], 1)


if __name__ == "__main__":
    unittest.main()

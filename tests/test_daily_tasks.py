import ast
import copy
import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import yuanbao_daily as task
from yuanbao_daily.constants import (
    DAILY_ABILITY_BUTTON_CHECK_LIMIT,
    DAILY_ABILITY_UNAVAILABLE_EVIDENCE,
    WELFARE_TASK_CATALOG_SCROLL_MAX_ATTEMPTS,
    WEBVIEW_UI_DUMP_TIMEOUT,
)
from yuanbao_daily.reporting import (
    _set_copy_button_text_if_alive,
    copy_failure_report_to_clipboard,
)


class 假设备:
    def display_size(self):
        return 750, 1333


class 假执行器:
    def __init__(self):
        self.reward_use_confirmed = True
        self.reward_unavailable = False
        self.calls = []
        self.prompt_variants = []

    def set_prompt_variant(self, variant):
        self.prompt_variants.append(variant)

    def execute(self, name, args):
        self.calls.append((name, args))
        return task.ToolResult(True, "测试成功")

    def _find_send(self, observation):
        return None

    def _find_input(self, observation):
        return task.Node(
            "已自动填充模板内容",
            "",
            "edConversationInput",
            "android.widget.EditText",
            True,
            True,
            task.Bounds(20, 1000, 720, 1300),
        )


class 元宝任务测试(unittest.TestCase):
    @staticmethod
    def 配置():
        """返回不读取开发者 .env 的测试配置，确保干净克隆也能运行测试。"""
        test_state_path = Path("/tmp/auto-daily-test-state.json")
        test_state_path.unlink(missing_ok=True)
        with patch.dict(
            os.environ,
            {
                "API_KEY": "test-only-key",
                "STATE_PATH": str(test_state_path),
                # 旧流程测试保持固定任务后直接兑换；新增任务巡查由专门用例覆盖。
                "SCAN_EXTRA_TASKS": "false",
            },
            clear=True,
        ):
            return task.Config.from_env(Path(__file__).with_name(".env.test"))

    @staticmethod
    def 完整福利页观测(做同款计数: int | None = 3):
        """构造一份含完整每日任务目录与计数的福利页观测。"""
        rows = (
            task.Node(
                "当日凌晨0点更新任务", "", "", "android.widget.TextView", False, True,
                task.Bounds(40, 900, 800, 940),
            ),
            task.Node(
                "使用写作能力生成3次结果，已完成3/3", "", "", "android.widget.TextView", False, True,
                task.Bounds(40, 1000, 800, 1050),
            ),
            task.Node(
                "使用拍题能力生成3次结果，已完成3/3", "", "", "android.widget.TextView", False, True,
                task.Bounds(40, 1100, 800, 1150),
            ),
            task.Node(
                "使用P图能力生成3次结果，已完成3/3", "", "", "android.widget.TextView", False, True,
                task.Bounds(40, 1200, 800, 1250),
            ),
            *(
                [task.Node(
                    f"试试大家都在玩的模版，已完成{做同款计数}/3", "", "",
                    "android.widget.TextView", False, True,
                    task.Bounds(40, 1300, 800, 1350),
                )]
                if 做同款计数 is not None else []
            ),
        )
        return task.Observation(b"", "", "", rows, "WebBrowserActivity", "welfare")

    def test_页面阶段优先级(self):
        def xml(text):
            return f'<hierarchy><node text="{text}" enabled="true" bounds="[0,0][100,100]" /></hierarchy>'

        self.assertEqual(task.detect_stage(task.parse_nodes(xml("每日问元宝得积分 兑换商城")), ""), "welfare")
        self.assertEqual(task.detect_stage(task.parse_nodes(xml("兑换商城 QQ超级会员3天卡")), ""), "exchange")
        self.assertEqual(task.detect_stage(task.parse_nodes(xml("奖品记录")), ""), "prize_records")
        persistent_activity_label = task.parse_nodes(
            '<hierarchy>'
            '<node text="活动规则" enabled="true" bounds="[860,121][900,222]" />'
            '<node text="每日问元宝得积分" enabled="true" bounds="[38,1000][300,1050]" />'
            '<node text="使用写作能力" enabled="true" bounds="[38,1100][300,1150]" />'
            '</hierarchy>'
        )
        self.assertEqual(
            task.detect_stage(
                persistent_activity_label,
                "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            ),
            "welfare",
        )
        self.assertEqual(task.detect_stage([], "com.tencent.hunyuan.app.chat/com.tencent.hunyuan.deps.camera.ui.activity.CameraResultActivity"), "photo_preview")
        self.assertEqual(task.detect_stage(task.parse_nodes(xml("相机胶卷")), "com.tencent.hunyuan.app.chat/com.tencent.hunyuan.app.PictureSelectorSupporterActivity"), "picker")
        self.assertEqual(task.detect_stage(task.parse_nodes(xml("本地相册")), "com.tencent.hunyuan.app.chat.RolePlayPickerActivity"), "picker")

    def test_聊天首页残留福利树不误判福利页(self):
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node resource-id="hunyuan-bot" bounds="[0,0][1080,1519]" />'
            '<node resource-id="__next" bounds="[0,0][1080,1519]" />'
            '<node text="问元宝任意问题，已完成1/3" bounds="[178,965][857,1036]" />'
            '<node text="使用写作能力生成结果，已完成3/3" bounds="[178,1100][857,1172]" />'
            '</hierarchy>'
        )
        stage = task.detect_stage(
            nodes,
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
        )
        self.assertNotEqual(stage, "welfare")
    def test_零边界语义节点保留最近可见父级区域(self):
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node class="android.view.View" clickable="true" enabled="true" '
            'bounds="[640,240][880,390]">'
            '<node text="兑换商城" class="android.widget.TextView" clickable="false" '
            'enabled="true" bounds="[0,0][0,0]" />'
            '</node>'
            '</hierarchy>'
        )
        entry = task.find_semantic_node(nodes, "兑换商城", exact=True)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.bounds, task.Bounds(0, 0, 0, 0))
        self.assertEqual(entry.parent_bounds, task.Bounds(640, 240, 880, 390))
        self.assertEqual(task.node_interaction_bounds(entry), task.Bounds(640, 240, 880, 390))

    def test_兑换入口零边界只接受当前父级语义区域(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_exchange"
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node class="android.view.View" clickable="true" enabled="true" '
            'bounds="[640,240][880,390]">'
            '<node text="兑换商城" enabled="true" bounds="[0,0][0,0]" />'
            '</node>'
            '</hierarchy>'
        )
        observation = task.Observation(b"", "", "", tuple(nodes), "WebBrowserActivity", "welfare")
        self.assertTrue(workflow._correct_exchange_entry_tap({"x": 760, "y": 320}, observation))
        self.assertFalse(workflow._correct_exchange_entry_tap({"x": 450, "y": 1100}, observation))

    def test_福利兑换入口被误分类为商城时仍按当前入口点击(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "open_exchange"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "22000积分",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(64, 330, 248, 379),
                ),
                task.Node(
                    "兑换商城",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(793, 328, 900, 382),
                ),
            ),
            "WebBrowserActivity",
            "exchange",
        )
        self.assertFalse(task.has_visible_exchange_product(observation))
        self.assertEqual(
            workflow.semantic_visual_recovery_action(observation),
            ("tap", {"x": 846, "y": 355}),
        )
        self.assertTrue(workflow._correct_exchange_entry_tap({"x": 846, "y": 355}, observation))

    def test_真实商城出现目标商品后禁止再次点击商城标题(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "open_exchange"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "兑换商城",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(40, 70, 220, 120),
                ),
                task.Node(
                    "QQ超级会员3天卡",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(32, 500, 737, 850),
                ),
            ),
            "WebBrowserActivity",
            "exchange",
        )
        self.assertTrue(task.has_visible_exchange_product(observation))
        self.assertIsNone(workflow.semantic_visual_recovery_action(observation))
        self.assertFalse(workflow._correct_exchange_entry_tap({"x": 130, "y": 95}, observation))

    def test_聊天页福利横幅不会误判为我们页(self):
        """新版聊天首页横幅同时包含“福利中心”和“任务”，必须归为聊天页。"""
        chat_nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="元宝福利中心" enabled="true" bounds="[128,983][290,1022]" />'
            '<node text="做任务、得积分、兑福利" enabled="true" bounds="[128,1025][348,1054]" />'
            '<node text="[icon] 福利中心" enabled="true" bounds="[406,1004][512,1033]" />'
            '<node text="我们" enabled="true" bounds="[752,1566][784,1590]" />'
            '<node resource-id="com.tencent.hunyuan.app.chat:id/edConversationInput" '
            'enabled="true" bounds="[64,1360][704,1420]" />'
            '</hierarchy>'
        )
        self.assertEqual(
            task.detect_stage(
                chat_nodes, "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2"
            ),
            "chat",
        )
        ours_nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="福利中心" enabled="true" bounds="[724,569][808,598]" />'
            '<node text="任务" enabled="true" bounds="[136,695][190,734]" />'
            '</hierarchy>'
        )
        self.assertEqual(
            task.detect_stage(
                ours_nodes, "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2"
            ),
            "ours",
        )

    def test_聊天快捷栏的拍题和P图入口不改变聊天页阶段(self):
        chat_nodes = task.parse_nodes(
            '<hierarchy>'
            '<node resource-id="com.tencent.hunyuan.app.chat:id/conversation_list_layout" '
            'clickable="true" enabled="true" bounds="[0,100][900,1300]" />'
            '<node text="智能P图" enabled="true" bounds="[700,1200][840,1280]" />'
            '<node text="拍题答疑" enabled="true" bounds="[350,1200][510,1280]" />'
            '</hierarchy>'
        )
        home = "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2"
        self.assertEqual(task.detect_stage(chat_nodes, home), "chat")

        image_nodes = task.parse_nodes(
            '<hierarchy><node text="上传图片" enabled="true" bounds="[40,600][200,650]" /></hierarchy>'
        )
        self.assertEqual(task.detect_stage(image_nodes, ""), "image")

    def test_聊天详情有返回按钮时先退回首页再导航(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.device = SimpleNamespace(input=Mock())
        executor.width, executor.height = 900, 1600
        activity = "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2"
        detail = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "",
                    "Back",
                    "android:id/back",
                    "android.widget.Button",
                    True,
                    True,
                    task.Bounds(8, 36, 62, 90),
                ),
                task.Node(
                    "",
                    "",
                    "com.tencent.hunyuan.app.chat:id/conversation_list_layout",
                    "android.widget.LinearLayout",
                    True,
                    True,
                    task.Bounds(0, 28, 900, 1322),
                ),
            ),
            activity,
            "chat",
        )
        ours = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "我们",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(840, 1400, 890, 1460),
                ),
            ),
            activity,
            "ours",
        )
        executor.observe = Mock(side_effect=[detail, detail, ours])
        executor._collapse_expanded_input = Mock(return_value=False)

        with patch("time.sleep"):
            result = executor._navigate_to_ours_until(time.monotonic() + 10)

        self.assertEqual(result.stage, "ours")
        executor.device.input.assert_called_once_with("keyevent", "KEYCODE_BACK")

    def test_福利入口兼容新旧文案(self):
        home = "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2"

        def observation(nodes, activity=home, stage="chat"):
            return task.Observation(b"", "", "", nodes, activity, stage)

        exact = task.parse_nodes(
            '<hierarchy>'
            '<node text="福利中心" enabled="true" bounds="[724,569][808,598]" />'
            '</hierarchy>'
        )
        self.assertEqual(
            task.ToolExecutor._welfare_entry_node(observation(exact, stage="ours")).text,
            "福利中心",
        )
        banner_nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="元宝福利中心" enabled="true" bounds="[128,983][290,1022]" />'
            '<node text="[icon] 福利中心" enabled="true" bounds="[406,1004][512,1033]" />'
            '</hierarchy>'
        )
        # 两个节点都含“福利中心”，取面积更小的行动按钮节点。
        self.assertEqual(
            task.ToolExecutor._welfare_entry_node(observation(banner_nodes)).text,
            "[icon] 福利中心",
        )
        # 模糊匹配只在首页生效，嵌套页或聊天记录里的同名文本不得误点。
        self.assertIsNone(
            task.ToolExecutor._welfare_entry_node(
                observation(
                    banner_nodes,
                    "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
                    "app",
                )
            )
        )

    def test_写作页残留返回福利链接不误判为福利入口(self):
        observation = task.Observation(
            b"",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node text="返回福利中心" enabled="true" bounds="[99,128][249,164]" />'
                    '</hierarchy>'
                )
            ),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "writing",
        )
        self.assertIsNone(task.ToolExecutor._welfare_entry_node(observation))

    def test_返回福利中心入口优先取语义控件的可点击父节点(self):
        observation = task.Observation(
            b"",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node text="" class="android.view.View" clickable="true" '
                    'enabled="true" bounds="[27,78][300,148]" />'
                    '<node text="返回福利中心" class="android.widget.TextView" clickable="false" '
                    'enabled="true" bounds="[99,100][249,136]" />'
                    '</hierarchy>'
                )
            ),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "chat",
        )
        node = task.ToolExecutor._welfare_return_node(observation)
        self.assertIsNotNone(node)
        self.assertEqual(node.bounds, task.Bounds(27, 78, 300, 148))

    def test_视觉点击文字时提升到可点击父控件(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        observation = task.Observation(
            b"",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node text="" class="android.view.View" clickable="true" '
                    'enabled="true" bounds="[27,78][300,148]" />'
                    '<node text="返回福利中心" class="android.widget.TextView" clickable="false" '
                    'enabled="true" bounds="[99,100][249,136]" />'
                    '</hierarchy>'
                )
            ),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "chat",
        )
        self.assertEqual(
            executor._resolve_tap_point(observation, 174, 118),
            (163, 113),
        )
        self.assertEqual(
            executor._resolve_tap_point(observation, 450, 900),
            (450, 900),
        )

    def test_前景浮层覆盖文字目标时不盲点底层控件(self):
        observation = task.Observation(
            b"",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node text="" clickable="true" enabled="true" bounds="[27,78][300,148]" />'
                    '<node text="返回福利中心" clickable="false" enabled="true" bounds="[99,100][249,136]" />'
                    '<node text="" clickable="true" enabled="true" bounds="[121,82][218,163]" />'
                    '<node text="快速思考" clickable="false" enabled="true" bounds="[121,108][201,137]" />'
                    '</hierarchy>'
                )
            ),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "chat",
        )
        self.assertEqual(
            task.ToolExecutor._foreground_label_covering_tap(
                observation, 174, 118, 900, 1600
            ),
            "快速思考",
        )

    def test_福利中心文案优先提升到可点击父节点(self):
        observation = task.Observation(
            b"",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node text="" class="android.view.View" clickable="true" '
                    'enabled="true" bounds="[745,429][846,492]" />'
                    '<node text="福利中心" class="android.widget.TextView" clickable="false" '
                    'enabled="true" bounds="[764,450][827,471]" />'
                    '</hierarchy>'
                )
            ),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "ours",
        )
        node = task.ToolExecutor._welfare_entry_click_node(observation)
        self.assertIsNotNone(node)
        self.assertEqual(node.bounds, task.Bounds(745, 429, 846, 492))

    def test_福利任务目录中的能力名称不误判为具体能力页(self):
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="当日凌晨0点更新任务" class="android.widget.TextView" '
            'enabled="true" bounds="[38,907][860,938]" />'
            '<node text="使用拍题能力" class="android.widget.TextView" '
            'enabled="true" bounds="[119,1319][264,1358]" />'
            '<node text="使用拍题能力生成3次结果，已完成3/3" class="android.widget.TextView" '
            'enabled="true" bounds="[119,1363][735,1390]" />'
            '<node text="使用P图能力" class="android.widget.TextView" '
            'enabled="true" bounds="[119,1456][256,1496]" />'
            '</hierarchy>'
        )
        self.assertEqual(task.detect_stage(nodes, "WebBrowserActivity"), "welfare")

    def test_当前页已有福利入口时不再绕行我们页(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        executor._welfare_context = False
        executor._welfare_scroll_normalized = False
        entry = task.Node(
            "[icon] 福利中心",
            "",
            "",
            "android.widget.TextView",
            False,
            True,
            task.Bounds(406, 1004, 512, 1033),
        )
        chat = task.Observation(
            b"",
            "",
            "",
            (entry,),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "chat",
        )
        welfare = task.Observation(
            b"",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "welfare",
        )
        executor.observe = Mock(side_effect=[chat, welfare])
        executor._go_to_ours = Mock(side_effect=AssertionError("不应绕行“我们”页"))
        with patch("time.sleep"):
            result = executor._go_to_welfare()
        self.assertEqual(result.stage, "welfare")
        self.assertEqual(calls, [("tap", "459", "1018")])
        executor._go_to_ours.assert_not_called()

    def test_新版聊天页通过抽屉福利入口而不走我们页(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        executor._welfare_context = False
        executor._welfare_scroll_normalized = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        chat_nodes = task.parse_nodes(
            '<hierarchy>'
            '<node resource-id="ic_navigation_show" class="android.view.View" '
            'clickable="true" enabled="true" bounds="[0,93][101,174]">'
            '<node content-desc="抽屉页入口" enabled="true" bounds="[44,113][85,154]" />'
            '</node>'
            '<node class="android.view.View" clickable="true" enabled="true" '
            'bounds="[27,90][300,171]">'
            '<node text="返回福利中心" clickable="false" enabled="true" '
            'bounds="[99,112][249,148]" />'
            '</node>'
            '</hierarchy>'
        )
        drawer_nodes = task.parse_nodes(
            '<hierarchy>'
            '<node resource-id="com.tencent.hunyuan.app.chat:id/cv_drawer_container" '
            'clickable="true" enabled="true" bounds="[0,28][560,1490]">'
            '<node class="android.view.View" clickable="true" enabled="true" '
            'bounds="[20,275][540,349]">'
            '<node text="福利中心" clickable="false" enabled="true" '
            'bounds="[101,298][520,332]" />'
            '</node>'
            '</node>'
            '</hierarchy>'
        )
        activity = "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2"
        chat = task.Observation(b"", "", "", tuple(chat_nodes), activity, "chat")
        drawer = task.Observation(b"", "", "", tuple(drawer_nodes), activity, "ours")
        welfare = task.Observation(
            b"", "", "", (),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "welfare",
        )
        executor.observe = Mock(side_effect=[chat, drawer, welfare])
        executor._go_to_ours = Mock(side_effect=AssertionError("新版不得绕行“我们”页"))

        with patch("time.sleep"):
            result = executor._go_to_welfare()

        self.assertEqual(result.stage, "welfare")
        self.assertEqual(calls, [("tap", "50", "133"), ("tap", "280", "312")])
        executor._go_to_ours.assert_not_called()

    def test_福利导航前只收起明确打开的聊天附件面板(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.device = SimpleNamespace(input=Mock())
        executor.width, executor.height = 900, 1600
        sheet = task.Observation(
            b"",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node text="进入相册" enabled="true" bounds="[700,850][880,900]" />'
                    '<node text="联网搜索" enabled="true" bounds="[100,1100][300,1160]" />'
                    '<node text="添加文件" enabled="true" bounds="[100,1250][300,1320]" />'
                    '</hierarchy>'
                )
            ),
            "YBHomeActivityV2",
            "chat",
        )
        ordinary_chat = task.Observation(
            b"",
            "",
            "",
            (task.Node("福利中心", "", "", "", False, True, task.Bounds(10, 10, 100, 40)),),
            "YBHomeActivityV2",
            "chat",
        )
        executor.observe = Mock(return_value=ordinary_chat)

        self.assertTrue(executor._dismiss_chat_attachment_sheet(sheet))
        self.assertFalse(executor._dismiss_chat_attachment_sheet(ordinary_chat))
        executor.device.input.assert_called_once_with("keyevent", "KEYCODE_BACK")
        self.assertEqual(executor.observe.call_count, 2)

    def test_固定输入前先收起残留附件面板(self):
        config = replace(self.配置(), test_prompt="fixed test")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "question-unique"
        executor.width, executor.height = 1080, 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        sheet = task.Observation(
            b"",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node text="进入相册" enabled="true" bounds="[700,850][880,900]" />'
                    '<node text="联网搜索" enabled="true" bounds="[100,1100][300,1160]" />'
                    '<node text="添加文件" enabled="true" bounds="[100,1250][300,1320]" />'
                    '</hierarchy>'
                )
            ),
            "YBHomeActivityV2",
            "chat",
        )
        input_node = task.Node(
            "",
            "",
            "edConversationInput",
            "android.widget.EditText",
            True,
            True,
            task.Bounds(34, 826, 889, 942),
        )
        expected_prompt = executor._fixed_prompt()
        filled = task.Node(
            expected_prompt,
            "",
            "edConversationInput",
            "android.widget.EditText",
            True,
            True,
            task.Bounds(34, 826, 889, 942),
        )
        closed = task.Observation(b"", "", "", (), "YBHomeActivityV2", "chat")
        executor.observe = Mock(
            side_effect=[
                closed,
                task.Observation(b"", "", "", (input_node,), "YBHomeActivityV2", "chat"),
                task.Observation(b"", "", "", (input_node,), "YBHomeActivityV2", "chat"),
                task.Observation(b"", "", "", (filled,), "YBHomeActivityV2", "chat"),
            ]
        )

        with patch("time.sleep"):
            result = executor._input_fixed_prompt(sheet)

        self.assertTrue(result.ok)
        self.assertEqual(calls[0], ("keyevent", "KEYCODE_BACK"))
        self.assertIn(
            ("text", task.encode_adb_input_text(expected_prompt)),
            calls,
        )

    def test_返回福利链接无响应时经我们页重新打开(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        executor._welfare_context = False
        executor._welfare_scroll_normalized = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        return_nodes = task.parse_nodes(
            '<hierarchy>'
            '<node class="android.view.View" clickable="true" enabled="true" '
            'bounds="[27,106][300,176]" />'
            '<node text="返回福利中心" clickable="false" enabled="true" '
            'bounds="[99,128][249,164]" />'
            '</hierarchy>'
        )
        welfare_entry_nodes = task.parse_nodes(
            '<hierarchy>'
            '<node class="android.view.View" clickable="true" enabled="true" '
            'bounds="[812,571][900,652]" />'
            '<node text="福利中心" clickable="false" enabled="true" '
            'bounds="[836,597][900,626]" />'
            '</hierarchy>'
        )
        chat = task.Observation(
            b"", "", "", tuple(return_nodes),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "chat",
        )
        ours = task.Observation(
            b"", "", "", tuple(welfare_entry_nodes),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "ours",
        )
        welfare = task.Observation(
            b"", "", "",
            (),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "welfare",
        )
        executor.observe = Mock(side_effect=[chat, chat, ours, welfare])
        executor._go_to_ours = Mock(return_value=ours)
        with (
            patch("yuanbao_daily.executor_navigation.WELFARE_RETURN_LINK_FALLBACK_DELAY", 0),
            patch("time.sleep"),
        ):
            result = executor._go_to_welfare()
        self.assertEqual(result.stage, "welfare")
        # 当前聊天页有明确返回入口时先尝试它；无响应后只走一次“我们”兜底。
        self.assertEqual(executor._go_to_ours.call_count, 1)
        self.assertEqual(calls, [("tap", "163", "141"), ("tap", "856", "611")])

    def test_元宝嵌套Activity直接返回福利页(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        executor._welfare_context = False
        executor._welfare_scroll_normalized = False
        nested = task.Observation(
            b"",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/com.tencent.hunyuan.app.AITemplateDetailActivity",
            "app",
        )
        welfare = task.Observation(
            b"",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "welfare",
        )
        executor.observe = Mock(side_effect=[nested, welfare])
        executor._go_to_ours = Mock(side_effect=AssertionError("详情页应直接返回福利页"))
        with patch("time.sleep"):
            result = executor._go_to_welfare()
        self.assertEqual(result.stage, "welfare")
        executor._go_to_ours.assert_not_called()
        self.assertEqual(calls, [("keyevent", "KEYCODE_BACK")])

    def test_元宝多层嵌套Activity连续返回福利页(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        executor._welfare_context = False
        executor._welfare_scroll_normalized = False
        nested_activity = (
            "com.tencent.hunyuan.app.chat/"
            "com.tencent.yb.module.creation.template.AITemplateDetailActivity"
        )
        nested_one = task.Observation(b"", "", "", (), nested_activity, "app")
        nested_two = task.Observation(b"", "", "", (), nested_activity, "app")
        welfare = task.Observation(
            b"", "", "", (),
            "com.tencent.hunyuan.app.chat/.biz.welfare.ui.WelfareWebActivity",
            "app",
        )
        executor.observe = Mock(side_effect=[nested_one, nested_two, welfare])
        executor._go_to_ours = Mock(side_effect=AssertionError("不应绕行首页"))

        with patch("time.sleep"):
            result = executor._go_to_welfare()

        self.assertEqual(result.stage, "welfare")
        self.assertEqual(calls, [
            ("keyevent", "KEYCODE_BACK"),
            ("keyevent", "KEYCODE_BACK"),
        ])
        executor._go_to_ours.assert_not_called()


    def test_配置和北京时间调度(self):
        config = self.配置()
        self.assertEqual(config.model_id, "gemini-3.5-flash-lite")
        self.assertEqual(config.reasoning_effort, "xhigh")
        self.assertEqual(config.run_time, "00:05")
        self.assertEqual(config.timezone_name, "Asia/Shanghai")
        self.assertEqual(config.card_name, "QQ超级会员3天卡")
        self.assertTrue(config.auto_accept_protocol)
        self.assertEqual(config.model_request_timeout_seconds, 180)
        self.assertTrue(config.stop_waydroid_after_run)
        self.assertTrue(config.test_image_path.is_file())
        self.assertEqual(
            config.test_prompt,
            "What is 2 plus 2? Reply with just the number.",
        )
        self.assertTrue(config.test_prompt.isascii())
        before = datetime(2026, 8, 27, 0, 4, tzinfo=ZoneInfo("Asia/Shanghai"))
        after = datetime(2026, 8, 27, 0, 5, tzinfo=ZoneInfo("Asia/Shanghai"))
        self.assertEqual(task.next_run_at(config, before).hour, 0)
        self.assertEqual(task.next_run_at(config, before).minute, 5)
        self.assertEqual(task.next_run_at(config, after).day, 28)

    def test_ADB文本输入编码井号和空格(self):
        self.assertEqual(
            task.encode_adb_input_text(
                "###!!!### Connectivity test only. No writing needed. Reply only ok."
            ),
            r"\#\#\#!!!\#\#\#%sConnectivity%stest%sonly.%sNo%swriting%sneeded.%sReply%sonly%sok.",
        )
        self.assertEqual(
            task.encode_adb_input_text("What (x) is 2 plus 2?"),
            r"What%s\(x\)%sis%s2%splus%s2?",
        )

    def test_推理强度从环境变量读取并校验(self):
        with patch.dict(
            os.environ,
            {"API_KEY": "test-only-key", "REASONING_EFFORT": "LOW"},
            clear=True,
        ):
            config = task.Config.from_env(Path(__file__).with_name(".env.test"))
        self.assertEqual(config.reasoning_effort, "low")

        with patch.dict(
            os.environ,
            {"API_KEY": "test-only-key", "REASONING_EFFORT": "unsupported"},
            clear=True,
        ):
            with self.assertRaisesRegex(task.AgentError, "REASONING_EFFORT"):
                task.Config.from_env(Path(__file__).with_name(".env.test"))

    def test_已知Android系统提示自动消除(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        calls = []
        executor.width = 750
        executor.height = 1333
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="您的设备内部出现了问题。请联系您的设备制造商了解详情。" '
            'class="android.widget.TextView" enabled="true" bounds="[88,627][662,695]" />'
            '<node text="确定" resource-id="android:id/button1" '
            'class="android.widget.Button" clickable="true" enabled="true" bounds="[555,701][645,777]" />'
            '</hierarchy>'
        )
        self.assertTrue(executor._dismiss_android_warning(nodes))
        self.assertEqual(calls, [("tap", "600", "739")])

    def test_元宝更新提示自动消除(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 750
        executor.height = 1333
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="元宝新版本" resource-id="com.tencent.hunyuan.app.chat:id/title" '
            'class="android.widget.TextView" enabled="true" bounds="[305,295][445,337]" />'
            '<node resource-id="com.tencent.hunyuan.app.chat:id/upgrade_dialog" '
            'class="android.view.ViewGroup" enabled="true" bounds="[56,229][694,687]" />'
            '<node resource-id="com.tencent.hunyuan.app.chat:id/skip" '
            'class="android.widget.ImageView" clickable="true" enabled="true" '
            'bounds="[350,636][401,687]" />'
            '</hierarchy>'
        )
        self.assertTrue(executor._dismiss_upgrade_prompt(nodes))
        self.assertEqual(calls, [("tap", "375", "661")])

    def test_更新提示不会误判为拍题页面(self):
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="新版本 v2.83.10" resource-id="com.tencent.hunyuan.app.chat:id/version" '
            'enabled="true" bounds="[300,300][450,340]" />'
            '<node resource-id="com.tencent.hunyuan.app.chat:id/upgrade_dialog" '
            'enabled="true" bounds="[56,229][694,687]" />'
            '<node text="拍题输入文字都能讲" enabled="true" bounds="[100,400][600,520]" />'
            '</hierarchy>'
        )
        self.assertEqual(task.detect_stage(nodes, ""), "app")

    def test_无障碍空根节点不会复用旧层级(self):
        device = task.Device("192.168.240.112:5555")
        valid_xml = '<hierarchy><node text="当前页面" enabled="true" bounds="[0,0][10,10]" /></hierarchy>'.encode()
        with (
            patch.object(
                device,
                "adb",
                side_effect=[
                    b"",
                    b"ERROR: null root node returned by UiTestAutomationBridge.",
                    b"",
                    b"UI hierchary dumped to: /sdcard/auto_daily_ui.xml",
                    valid_xml,
                ],
            ) as adb,
            patch("time.sleep"),
        ):
            self.assertEqual(device.ui_dump(), valid_xml.decode())
        self.assertEqual(adb.call_args_list[0].args[:4], ("shell", "rm", "-f", "/sdcard/auto_daily_ui.xml"))
        self.assertEqual(
            adb.call_args_list[1].args[:5],
            ("shell", "uiautomator", "dump", "--compressed", "/sdcard/auto_daily_ui.xml"),
        )
        self.assertEqual(adb.call_count, 5)

    def test_无障碍文件短暂未落盘时重读(self):
        device = task.Device("192.168.240.112:5555")
        valid_xml = '<hierarchy><node text="当前页面" enabled="true" bounds="[0,0][10,10]" /></hierarchy>'.encode()
        with (
            patch.object(
                device,
                "adb",
                side_effect=[
                    b"",
                    b"UI hierchary dumped to: /sdcard/auto_daily_ui.xml",
                    task.AgentError("文件尚未落盘"),
                    valid_xml,
                ],
            ) as adb,
            patch("time.sleep"),
        ):
            self.assertEqual(device.ui_dump(), valid_xml.decode())
        self.assertEqual(adb.call_count, 4)

    def test_WebView无障碍树未空闲时退回截图观测(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        # 降级观测会把任务目录滚到末尾以露出"做同款"，需要屏幕尺寸与 input。
        executor.width = 1080
        executor.height = 1600
        executor.device = SimpleNamespace(
            screenshot=lambda: b"png",
            input=Mock(),
            activity=lambda: "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            ui_dump=Mock(side_effect=task.AgentError("Android 无障碍树不可用")),
        )
        with patch("yuanbao_daily.executor_observation.print") as output:
            observation = executor.observe()
        self.assertEqual(observation.stage, "welfare")
        self.assertEqual(observation.nodes, ())
        self.assertTrue(observation.activity.endswith("WebBrowserActivity"))
        # 福利页给足重试预算：退化成纯截图会改变图片 hash、触发换页并打断
        # 提示词前缀缓存，整轮请求按全价重算。外层 probe 负责重新观测，
        # 内层 ui_dump 只做单次 dump，避免两层同时重试造成 90s/观测。
        executor.device.ui_dump.assert_called_with(
            attempts=1, timeout=WEBVIEW_UI_DUMP_TIMEOUT
        )
        output.assert_called()

    def test_福利WebView首轮无文本时延迟重读任务目录(self):
        empty_tree = '<hierarchy><node text="" enabled="true" bounds="[0,0][900,1490]" /></hierarchy>'
        task_tree = (
            '<hierarchy>'
            '<node resource-id="hunyuan-bot" enabled="true" bounds="[0,0][900,1490]" />'
            '<node resource-id="__next" enabled="true" bounds="[0,0][900,1490]" />'
            '<node text="当日凌晨0点更新任务" enabled="true" bounds="[40,1000][800,1040]" />'
            '<node text="使用写作能力生成3次结果，已完成0/3" enabled="true" '
            'bounds="[40,1100][800,1150]" />'
            '</hierarchy>'
        )
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor._welfare_context = True
        executor.width, executor.height = 900, 1600
        executor.config = SimpleNamespace(auto_accept_protocol=False)
        executor.normalize_welfare_scroll = Mock()
        executor.device = SimpleNamespace(
            screenshot=lambda: b"png",
            activity=lambda: "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            ui_dump=Mock(side_effect=[empty_tree, task_tree]),
        )

        with patch("time.sleep"):
            observation = executor.observe()

        self.assertEqual(observation.stage, "welfare")
        self.assertEqual(task.parse_local_welfare_progress(observation)["available_tasks"], ["writing"])
        executor.device.ui_dump.assert_has_calls(
            [
                unittest.mock.call(attempts=1, timeout=WEBVIEW_UI_DUMP_TIMEOUT),
                unittest.mock.call(attempts=1, timeout=WEBVIEW_UI_DUMP_TIMEOUT),
            ]
        )
        executor.normalize_welfare_scroll.assert_called_once()

    def test_WebView空树读取进度前滚到每日任务目录(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        executor._welfare_context = True
        executor._welfare_scroll_normalized = True
        executor._welfare_task_catalog_scrolled = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        top = task.Observation(b"top", "", "", (), "WebBrowserActivity", "welfare")
        task_list = task.Observation(
            b"tasks", "", "", (), "WebBrowserActivity", "welfare"
        )
        executor.observe = Mock(return_value=task_list)

        with patch("time.sleep"):
            result = executor.prepare_welfare_task_report(top)
            again = executor.prepare_welfare_task_report(result)

        self.assertEqual(result.image, b"tasks")
        self.assertIs(again, result)
        self.assertEqual(calls, [("swipe", "450", "1328", "450", "496", "500")])
        executor.observe.assert_called_once_with()

    def test_福利目录滚动后找不到小任务不推断完成(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        executor._welfare_context = True
        executor._welfare_scroll_normalized = True
        executor._welfare_task_catalog_scrolled = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        partial = task.Observation(
            b"partial",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node resource-id="hunyuan-bot" bounds="[0,0][900,1490]" />'
                    '<node resource-id="__next" bounds="[0,0][900,1490]" />'
                    '<node text="元宝能力站" bounds="[40,300][800,400]" />'
                    '<node text="去体验" bounds="[600,500][800,560]" />'
                    '</hierarchy>'
                )
            ),
            "WebBrowserActivity",
            "welfare",
        )
        executor.observe = Mock(return_value=partial)

        with patch("time.sleep"):
            result = executor.prepare_welfare_task_report(partial)

        self.assertIs(result, partial)
        self.assertFalse(getattr(executor, "_welfare_assumed_completed_tasks", set()))
        self.assertTrue(executor._welfare_task_catalog_scrolled)
        self.assertEqual(len(calls), WELFARE_TASK_CATALOG_SCROLL_MAX_ATTEMPTS)

    def test_强制模式目录不完整时由视觉报告且不跳过任务(self):
        executor = 假执行器()
        executor._welfare_task_catalog_scrolled = True
        workflow = task.Workflow(
            replace(self.配置(), force_all_daily_tasks=True), executor
        )
        workflow.daily_ability_done = True
        workflow.task_targets["question"] = 3
        workflow.phase = "report"
        observation = task.Observation(
            b"partial", "", "", (), "WebBrowserActivity", "welfare"
        )

        self.assertIsNone(workflow.local_task_report(observation))
        result = workflow.dispatch(
            "report_tasks",
            {
                "available_tasks": list(task.TASK_ORDER),
                "question": 0,
                "writing": 0,
                "photo_question": 0,
                "image": 0,
                "same_template": 0,
            },
            observation,
        )

        self.assertTrue(result.ok)
        self.assertEqual(workflow.progress, {key: 0 for key in task.TASK_ORDER})
        self.assertFalse(workflow.skipped_tasks)
        self.assertEqual(workflow.target, "question")
        self.assertEqual(workflow.phase, "open_target")

    def test_做同款连续三次缺席才判定未提供(self):
        """连续多次读到其它固定任务、始终没读到做同款，才允许收敛。"""
        with tempfile.TemporaryDirectory() as directory:
            config = replace(
                self.配置(),
                force_all_daily_tasks=True,
                state_path=Path(directory) / "state.json",
            )
            workflow = task.Workflow(config, 假执行器())
            workflow.daily_ability_done = True
            workflow.task_targets["question"] = 3
            page = self.完整福利页观测(做同款计数=None)
            absent = {
                "available_tasks": ["question", *task.NEW_WELFARE_DAILY_TASKS],
                "question": 3,
                "writing": 3,
                "image": 3,
                "photo_question": 3,
                "same_template": 0,
            }
            present = dict(absent)
            present["available_tasks"] = ["question", *task.NEW_WELFARE_DAILY_TASKS, "same_template"]

            for _ in range(2):
                workflow.phase = "report"
                workflow._parse_report(dict(absent), page)
                self.assertNotIn("same_template", workflow.confirmed_unavailable_tasks)
            # 中途出现一次正确报告，计数清零：说明“看不到”只是抖动。
            workflow.phase = "report"
            workflow._parse_report(dict(present), page)
            self.assertEqual(workflow.same_template_absent_reports, 0)
            for _ in range(2):
                workflow.phase = "report"
                workflow._parse_report(dict(absent), page)
                self.assertNotIn("same_template", workflow.confirmed_unavailable_tasks)
            workflow.phase = "report"
            workflow._parse_report(dict(absent), page)
            self.assertIn("same_template", workflow.confirmed_unavailable_tasks)
            self.assertIn("same_template", workflow.skipped_tasks)

    def test_视觉目录缺少做同款时不能据此判定今日未提供(self):
        """模型单次报告没列出做同款，只是“这一屏没看到”，不能当成页面缺席。

        福利页任务行会随滚动进出视口。曾经把一次漏报写成当日缺席并持久化，
        导致整项 3 次任务一次都没跑（2026-12-06 实测）。
        """
        executor = 假执行器()
        executor._welfare_task_catalog_scrolled = True
        workflow = task.Workflow(
            replace(self.配置(), force_all_daily_tasks=True), executor
        )
        workflow.daily_ability_done = True
        workflow.task_targets["question"] = 3
        workflow.phase = "report"
        observation = task.Observation(
            b"partial", "", "", (), "WebBrowserActivity", "welfare"
        )
        result = workflow.dispatch(
            "report_tasks",
            {
                "available_tasks": [
                    "question",
                    *task.NEW_WELFARE_DAILY_TASKS,
                ],
                "question": 3,
                "writing": 3,
                "photo_question": 3,
                "image": 3,
                "same_template": 0,
            },
            observation,
        )

        self.assertTrue(result.ok)
        self.assertNotIn("same_template", workflow.confirmed_unavailable_tasks)
        self.assertNotIn("same_template", workflow.skipped_tasks)
        self.assertEqual(workflow.target, "same_template")

    def test_滚动到每日任务时保留首屏做同款进度(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        executor._welfare_context = True
        executor._welfare_scroll_normalized = True
        executor._welfare_task_catalog_scrolled = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        top = task.Observation(
            b"top",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node resource-id="hunyuan-bot" bounds="[0,0][900,1490]" />'
                    '<node resource-id="__next" bounds="[0,0][900,1490]" />'
                    '<node text="元宝能力站" bounds="[40,300][800,400]" />'
                    '<node text="去体验" bounds="[600,500][800,560]" />'
                    '<node text="试试大家都在玩的模版，已完成0/3" '
                    'bounds="[40,900][800,960]" />'
                    '</hierarchy>'
                )
            ),
            "WebBrowserActivity",
            "welfare",
        )
        task_rows = (
            task.Node(
                "当日凌晨0点更新任务", "", "", "android.widget.TextView", False, True,
                task.Bounds(40, 900, 800, 940),
            ),
            task.Node(
                "使用写作能力生成3次结果，已完成3/3", "", "", "android.widget.TextView", False, True,
                task.Bounds(40, 1000, 800, 1050),
            ),
            task.Node(
                "使用拍题能力生成3次结果，已完成0/3", "", "", "android.widget.TextView", False, True,
                task.Bounds(40, 1100, 800, 1150),
            ),
            task.Node(
                "使用P图能力生成3次结果，已完成0/3", "", "", "android.widget.TextView", False, True,
                task.Bounds(40, 1200, 800, 1250),
            ),
        )
        task_list = task.Observation(
            b"tasks", "", "", task_rows, "WebBrowserActivity", "welfare"
        )
        executor.observe = Mock(return_value=task_list)

        with patch("time.sleep"):
            result = executor.prepare_welfare_task_report(top)

        self.assertEqual(result.image, task_list.image)
        self.assertEqual(result.supplemental_task_progress, (("same_template", 0),))
        self.assertEqual(
            task.Workflow._merge_local_report(
                {
                    "available_tasks": list(task.NEW_WELFARE_DAILY_TASKS),
                    "question": 0,
                    "writing": 3,
                    "image": 0,
                    "photo_question": 0,
                    "same_template": 0,
                },
                result,
            )["available_tasks"],
            [*task.NEW_WELFARE_DAILY_TASKS, "same_template"],
        )
        self.assertTrue(executor._welfare_task_catalog_scrolled)
        self.assertEqual(calls, [("swipe", "450", "1328", "450", "496", "500")])
        executor.observe.assert_called_once_with()

    def test_新版福利目录不完整时拒绝接受视觉计数(self):
        observation = task.Observation(
            b"top",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node resource-id="hunyuan-bot" bounds="[0,0][900,1490]" />'
                    '<node resource-id="__next" bounds="[0,0][900,1490]" />'
                    '<node text="元宝能力站" bounds="[40,300][800,400]" />'
                    '<node text="去体验" bounds="[600,500][800,560]" />'
                    '<node text="试试大家都在玩的模版，已完成0/3" '
                    'bounds="[40,900][800,960]" />'
                    '</hierarchy>'
                )
            ),
            "WebBrowserActivity",
            "welfare",
        )
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.daily_ability_done = True
        workflow.phase = "report"
        workflow.progress.update({"writing": 3, "image": 3, "photo_question": 3})
        result = workflow.dispatch(
            "report_tasks",
            {
                "available_tasks": list(task.NEW_WELFARE_DAILY_TASKS),
                "question": 0,
                "writing": 3,
                "image": 3,
                "photo_question": 3,
                "same_template": 0,
            },
            observation,
        )

        self.assertFalse(result.ok)
        self.assertIn("目录尚未完整显示", result.message)
        self.assertEqual(workflow.progress["writing"], 3)
        self.assertEqual(workflow.phase, "report")

    def test_WebView空树目录不会因模型漏报而跳过写作和P图(self):
        observation = task.Observation(
            b"png", "", "", (), "WebBrowserActivity", "welfare"
        )
        visual_report = {
            "available_tasks": ["photo_question"],
            "question": 0,
            "writing": 1,
            "image": 0,
            "photo_question": 0,
            "same_template": 3,
        }
        merged = task.Workflow._merge_local_report(visual_report, observation)
        self.assertEqual(
            merged["available_tasks"],
            list(task.NEW_WELFARE_DAILY_TASKS),
        )

        executor = 假执行器()
        executor._welfare_task_catalog_scrolled = True
        workflow = task.Workflow(self.配置(), executor)
        workflow.daily_ability_done = True
        workflow.phase = "report"
        workflow.progress.update({"writing": 1, "image": 1, "photo_question": 1})
        result = workflow.dispatch("report_tasks", visual_report, observation)
        self.assertTrue(result.ok)
        self.assertEqual(workflow.skipped_tasks, {"question", "same_template"})
        self.assertEqual(workflow.target, "writing")
        self.assertEqual(workflow.expected_count, 2)
        self.assertEqual(workflow.progress["image"], 0)
        self.assertEqual(workflow.progress["photo_question"], 0)

    def test_报告阶段不把恢复进度提供给视觉模型锚定(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "report"
        workflow.progress.update({"writing": 3, "image": 3, "photo_question": 3})

        context = workflow.context(task.Observation(b"", "", "", (), "", "welfare"))

        self.assertIn("忽略恢复状态中的旧计数", context)
        self.assertNotIn("使用写作能力=3 / 3", context)

    def test_主轮播卡固定去体验按钮忽略标题颜色且不自动返回(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        executor._welfare_context = True
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        welfare = task.Observation(
            b"\x89PNG\r\n\x1a\n", "", "",
            (
                task.Node(
                    "去体验", "", "", "android.widget.TextView", False, True,
                    task.Bounds(136, 181, 210, 213),
                ),
                task.Node(
                    "去体验", "", "", "android.widget.TextView", False, True,
                    task.Bounds(501, 799, 615, 853),
                ),
            ),
            "WebBrowserActivity", "welfare"
        )
        executor.observe = Mock(return_value=welfare)

        with (
            patch("time.sleep"),
        ):
            result = executor._open_daily_ability({"button_visible": True}, welfare)

        self.assertTrue(result.ok)
        self.assertTrue(result.data["ability_station_clicked"])
        self.assertEqual(result.data["ability_station_evidence"], "main_carousel_experience_clicked")
        self.assertEqual(calls, [("tap", "558", "826")])
        executor.observe.assert_called_once_with()

    def test_能力站从聊天页启动时先返回福利中心再重新识别(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 1080
        executor.height = 1600
        executor._welfare_context = False
        welfare = task.Observation(
            b"welfare", "", "", (), "WelfareWebActivity", "welfare"
        )
        executor._go_to_welfare = Mock(return_value=welfare)
        executor.device = SimpleNamespace(input=Mock())
        chat = task.Observation(
            b"chat", "", "", (), "YBHomeActivityV2", "chat"
        )

        result = executor._open_daily_ability(
            {"button_visible": False}, chat
        )

        self.assertTrue(result.ok)
        self.assertTrue(result.data["welfare_navigation_only"])
        self.assertEqual(result.data["stage"], "welfare")
        executor._go_to_welfare.assert_called_once_with()
        executor.device.input.assert_not_called()

    def test_能力站纯导航不计为主卡缺席检查(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "daily_ability"
        result = workflow._advance_daily_ability_opening(
            "open_daily_ability",
            task.ToolResult(
                True,
                "已返回福利中心",
                {"stage": "welfare", "welfare_navigation_only": True},
            ),
        )

        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "daily_ability")
        self.assertEqual(workflow.daily_ability_button_checks, 0)
        self.assertFalse(workflow.daily_ability_unavailable)

    def test_顶部横幅同名去体验不触发主卡点击(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        executor.device = SimpleNamespace(input=Mock())
        observation = task.Observation(
            b"", "", "",
            (task.Node(
                "去体验", "", "", "android.widget.TextView", False, True,
                task.Bounds(136, 181, 210, 213),
            ),),
            "WebBrowserActivity", "welfare"
        )

        result = executor._open_daily_ability(
            {"button_visible": True},
            observation,
        )

        self.assertFalse(result.ok)
        self.assertIn("不在主轮播卡固定位置", result.message)
        executor.device.input.assert_not_called()

    def test_能力站体验交给模型且只有主卡显示完成才写入状态(self):
        class 能力站执行器(假执行器):
            def _open_daily_ability(self, args, observation):
                self.calls.append(("open_daily_ability", args))
                return task.ToolResult(
                    True,
                    "已点击主轮播卡去体验",
                    {
                        "stage": "chat",
                        "ability_station_clicked": True,
                        "ability_station_evidence": "main_carousel_experience_clicked",
                    },
                )

            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(True, "已返回福利中心", {"stage": "welfare"})

        with tempfile.TemporaryDirectory() as directory:
            config = replace(self.配置(), state_path=Path(directory) / "state.json")
            workflow = task.Workflow(config, 能力站执行器())
            workflow.phase = "daily_ability"
            welfare = task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare")
            opened = workflow.dispatch(
                "open_daily_ability",
                {"button_visible": True},
                welfare,
            )

            self.assertTrue(opened.ok)
            self.assertEqual(workflow.phase, "daily_ability_experience")
            self.assertFalse(workflow.daily_ability_done)
            self.assertIsNone(workflow._valid_phase("tap"))
            self.assertIsNotNone(workflow._valid_phase("claim_reward"))

            workflow.daily_ability_experience_opened = False
            background_button = task.Observation(
                b"", "", "",
                (task.Node(
                    "去体验", "", "", "android.widget.TextView", False, True,
                    task.Bounds(501, 799, 615, 853),
                ),),
                "WebBrowserActivity", "welfare",
            )
            calls_before_blocked_tap = list(workflow.executor.calls)
            blocked_background_tap = workflow.dispatch(
                "tap", {"x": 558, "y": 826}, background_button
            )
            self.assertFalse(blocked_background_tap.ok)
            self.assertEqual(workflow.executor.calls, calls_before_blocked_tap)

            overlay_action = workflow.dispatch(
                "tap",
                {"x": 500, "y": 1350},
                task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare"),
            )
            self.assertTrue(overlay_action.ok)
            self.assertEqual(workflow.phase, "daily_ability_experience")

            returned = workflow.dispatch(
                "press_back", {}, task.Observation(b"", "", "", (), "", "chat")
            )
            self.assertTrue(returned.ok)
            self.assertEqual(workflow.phase, "verify_daily_ability")

            still_unfinished = workflow.dispatch(
                "verify_daily_ability",
                {"card_status": "去体验"},
                welfare,
            )
            self.assertFalse(still_unfinished.ok)
            self.assertEqual(workflow.phase, "verify_daily_ability")
            self.assertFalse(workflow.daily_ability_done)

            completed = workflow.dispatch(
                "verify_daily_ability",
                {"card_status": "已完成"},
                welfare,
            )

            self.assertTrue(completed.ok)
            self.assertTrue(workflow.daily_ability_done)
            self.assertEqual(workflow.daily_ability_evidence, task.DAILY_ABILITY_RULE_NAME)
            self.assertEqual(workflow.phase, "report")
            saved = task.read_daily_state(config.state_path)
            self.assertEqual(saved["daily_ability_rule_version"], task.DAILY_ABILITY_RULE_VERSION)

    def test_能力站连续去体验后停止尝试并继续固定任务(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "verify_daily_ability"
        welfare = task.Observation(
            b"", "", "", (), "WebBrowserActivity", "welfare"
        )

        for _ in range(task.DAILY_ABILITY_UNCONFIRMED_LIMIT - 1):
            result = workflow.dispatch(
                "verify_daily_ability", {"card_status": "去体验"}, welfare
            )
            self.assertFalse(result.ok)
            self.assertEqual(workflow.phase, "verify_daily_ability")

        result = workflow.dispatch(
            "verify_daily_ability", {"card_status": "去体验"}, welfare
        )

        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "report")
        self.assertTrue(workflow.daily_ability_unavailable)
        self.assertEqual(
            workflow.daily_ability_unavailable_evidence,
            task.DAILY_ABILITY_UNCONFIRMED_EVIDENCE,
        )
        self.assertFalse(workflow.daily_ability_done)

    def test_报告阶段不向模型开放盲点工具(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "report"

        tools = workflow.preferred_model_tools()

        self.assertIn("report_tasks", tools)
        self.assertIn("swipe", tools)
        self.assertNotIn("tap", tools)

    def test_滚动后目录不完整时按当前页面任务继续(self):
        executor = 假执行器()
        executor._welfare_task_catalog_scrolled = True
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "report"
        workflow.daily_ability_done = True
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "当日凌晨0点更新任务", "", "", "android.widget.TextView",
                    False, True, task.Bounds(40, 900, 800, 940),
                ),
                task.Node(
                    "问元宝任意问题，已完成 0/3", "", "", "android.widget.TextView",
                    False, True, task.Bounds(40, 1000, 800, 1050),
                ),
                task.Node(
                    "做同款模板，已完成 2/3", "", "", "android.widget.TextView",
                    False, True, task.Bounds(40, 1100, 800, 1150),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )

        result = workflow.dispatch(
            "report_tasks",
            {
                "available_tasks": ["question", "same_template"],
                "question": 0,
                "same_template": 2,
            },
            observation,
        )

        self.assertTrue(result.ok, result.message)
        self.assertEqual(workflow.phase, "open_target")
        self.assertEqual(workflow.target, "question")
        self.assertEqual(workflow.progress["same_template"], 2)
        self.assertIn("writing", workflow.skipped_tasks)
        self.assertIn("image", workflow.skipped_tasks)
        self.assertIn("photo_question", workflow.skipped_tasks)

    def test_主卡点击后即记录体验已启动但不视为完成(self):
        class 福利执行器(假执行器):
            def _open_daily_ability(self, args, observation):
                return task.ToolResult(
                    True,
                    "已点击主轮播卡去体验",
                    {
                        "stage": "welfare",
                        "ability_station_clicked": True,
                        "ability_station_evidence": "main_carousel_experience_clicked",
                    },
                )

        workflow = task.Workflow(self.配置(), 福利执行器())
        workflow.phase = "daily_ability"
        result = workflow.dispatch(
            "open_daily_ability",
            {"button_visible": True},
            task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare"),
        )

        self.assertTrue(result.ok)
        self.assertTrue(workflow.daily_ability_experience_opened)
        self.assertFalse(workflow.daily_ability_done)

    def test_能力站入口多次核验缺席后继续固定每日任务但不记完成(self):
        with tempfile.TemporaryDirectory() as directory:
            config = replace(
                self.配置(),
                state_path=Path(directory) / "state.json",
                force_all_daily_tasks=True,
            )
            workflow = task.Workflow(config, 假执行器())
            workflow.phase = "daily_ability"
            workflow.daily_ability_button_checks = DAILY_ABILITY_BUTTON_CHECK_LIMIT
            result = workflow._advance_daily_ability_opening(
                "open_daily_ability",
                task.ToolResult(
                    True,
                    "未看到固定槽位按钮",
                    {
                        "stage": "welfare",
                        "activity": "com.tencent.hunyuan.app.chat/.biz.welfare.ui.WelfareWebActivity",
                        "ability_card_visible": False,
                        "ability_card_checked": True,
                    },
                ),
            )

            self.assertTrue(result.ok)
            self.assertTrue(workflow.daily_ability_unavailable)
            self.assertEqual(
                workflow.daily_ability_unavailable_evidence,
                DAILY_ABILITY_UNAVAILABLE_EVIDENCE,
            )
            self.assertFalse(workflow.daily_ability_done)
            self.assertEqual(workflow.phase, "report")
            state = task.read_daily_state(config.state_path)
            self.assertTrue(state["daily_ability_unavailable"])
            self.assertFalse(state["daily_ability_done"])

            workflow._select_next()
            self.assertEqual(workflow.target, "question")
            self.assertEqual(workflow.phase, "open_target")

    def test_未在福利页确认检查时不能记录能力站缺席(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "daily_ability"
        workflow.daily_ability_button_checks = DAILY_ABILITY_BUTTON_CHECK_LIMIT
        result = workflow._advance_daily_ability_opening(
            "open_daily_ability",
            task.ToolResult(
                True,
                "无按钮证据",
                {"stage": "chat", "ability_card_visible": False},
            ),
        )

        self.assertFalse(result.ok)
        self.assertFalse(workflow.daily_ability_unavailable)
        self.assertFalse(workflow.daily_ability_done)

    def test_恢复同日能力站缺席证据后继续固定任务(self):
        with tempfile.TemporaryDirectory() as directory:
            config = replace(
                self.配置(),
                state_path=Path(directory) / "state.json",
                force_all_daily_tasks=True,
            )
            today = datetime.now(ZoneInfo(config.timezone_name)).date().isoformat()
            task.write_daily_state(
                config.state_path,
                {
                    "date": today,
                    "task_schema": task.TASK_STATE_SCHEMA,
                    "daily_task_mode": task.DAILY_TASK_MODE_ABILITY_STATION,
                    "daily_ability_done": False,
                    "daily_ability_unavailable": True,
                    "daily_ability_unavailable_evidence": DAILY_ABILITY_UNAVAILABLE_EVIDENCE,
                    "task_progress": {key: 0 for key in task.TASK_ORDER},
                },
            )

            workflow = task.Workflow(config, 假执行器())
            workflow.restore_state()
            workflow._select_next()

            self.assertTrue(workflow.daily_ability_unavailable)
            self.assertFalse(workflow.daily_ability_done)
            self.assertEqual(workflow.phase, "open_target")
            self.assertEqual(workflow.target, "question")

    def test_能力站缺席时完成固定任务收尾会明确保留缺席事实(self):
        executor = 假执行器()
        executor.reward_use_confirmed = True
        workflow = task.Workflow(self.配置(), executor)
        workflow.daily_ability_unavailable = True
        workflow.daily_ability_unavailable_evidence = DAILY_ABILITY_UNAVAILABLE_EVIDENCE
        workflow.progress.update({key: task.TASK_TARGET_COUNTS[key] for key in task.TASK_ORDER})
        workflow.phase = "complete"

        result = workflow._complete_task_assertions()

        self.assertTrue(result.ok)
        self.assertIn("能力站入口未由今日福利页提供，未记为完成", result.message)
        self.assertFalse(workflow.daily_ability_done)

    def test_关闭后失败报告复制回调安全忽略已销毁控件(self):
        class 已销毁窗口:
            def winfo_exists(self):
                return False

        class 已销毁按钮:
            def winfo_exists(self):
                raise RuntimeError("widget destroyed")

            def config(self, **kwargs):
                raise AssertionError("不应触碰已销毁控件")

        _set_copy_button_text_if_alive(
            已销毁窗口(), 已销毁按钮(), "复制报错"
        )

    def test_旧版能力站完成状态未核验目标卡时必须重做大任务(self):
        with tempfile.TemporaryDirectory() as directory:
            config = replace(self.配置(), state_path=Path(directory) / "state.json")
            task.write_daily_state(
                config.state_path,
                {
                    "date": datetime.now(ZoneInfo(config.timezone_name)).date().isoformat(),
                    "card": config.card_name,
                    "task_schema": task.TASK_STATE_SCHEMA,
                    "daily_task_mode": task.DAILY_TASK_MODE_ABILITY_STATION,
                    "daily_ability_done": True,
                    "daily_ability_rule_version": 2,
                    "daily_ability_evidence": "purple_high_value_card",
                    "task_progress": {
                        key: task.TASK_TARGET_COUNTS[key] for key in task.TASK_ORDER
                    },
                    "skipped_tasks": ["question", "same_template"],
                    "exchange_status": "unavailable",
                },
            )
            workflow = task.Workflow(config, 假执行器())
            workflow.restore_state()

            self.assertFalse(workflow.daily_ability_done)
            self.assertFalse(workflow.terminal_restore)
            self.assertTrue(
                all(
                    workflow.progress[key] == task.TASK_TARGET_COUNTS[key]
                    for key in task.TASK_ORDER
                    if key != "same_template"
                )
            )
            self.assertEqual(workflow.progress["same_template"], 0)

    def test_无障碍失败时按窗口边界自动关闭系统提示(self):
        device = task.Device("192.168.240.112:5555")
        windows = (
            "Window #2 Window{49a310a u0 Android 系统}:\n"
            "  mAttrs={(0,0)(wrapxwrap) ty=SYSTEM_ERROR}\n"
            "  isVisible=true\n"
            "  Frames: parent=[0,0][1050,1867] display=[0,0][1050,1867] "
            "frame=[147,802][903,1065] last=[147,802][903,1065]\n"
        ).encode()
        with (
            patch.object(device, "ui_dump", side_effect=task.AgentError("空根节点")),
            patch.object(device, "adb", side_effect=[windows, b""]) as adb,
            patch("time.sleep"),
        ):
            self.assertTrue(device.dismiss_android_warning())
        self.assertEqual(adb.call_args_list[0].args[:4], ("shell", "dumpsys", "window", "windows"))
        self.assertEqual(
            adb.call_args_list[1].args[:5], ("shell", "input", "tap", "824", "1003")
        )

    def test_应用启动窗口未消失时不会交给模型(self):
        device = task.Device("192.168.240.112:5555")
        with (
            patch.object(
                device,
                "adb",
                side_effect=[
                    b"topResumedActivity=ActivityRecord{u0 com.tencent.hunyuan.app.chat/.Main}",
                    b"Window{1 u0 com.tencent.hunyuan.app.chat/SplashScreen}",
                    b"",
                    b"topResumedActivity=ActivityRecord{u0 com.tencent.hunyuan.app.chat/.Main}",
                    b"Window{2 u0 com.tencent.hunyuan.app.chat/.Main}",
                    b"",
                ],
            ) as adb,
            patch.object(device, "dismiss_android_warning", return_value=False),
            patch("time.sleep"),
        ):
            device.wait_app_ready("com.tencent.hunyuan.app.chat", timeout=1)
        self.assertEqual(adb.call_count, 6)

    def test_等待Android默认网络验证(self):
        device = task.Device("192.168.240.112:5555")
        with (
            patch.object(
                device,
                "adb",
                side_effect=[
                    b"Active default network: 100\nCapabilities: INTERNET\n",
                    b"Active default network: 100\nCapabilities: INTERNET&VALIDATED\n",
                ],
            ) as adb,
            patch("time.sleep"),
        ):
            device.wait_network_ready(timeout=2, poll_interval=0)
        self.assertEqual(adb.call_count, 2)
        adb.assert_called_with("shell", "dumpsys", "connectivity", timeout=10)

    def test_等待Android默认网络按活动编号匹配能力(self):
        device = task.Device("192.168.240.112:5555")
        connectivity = (
            "Active default network: 100\n"
            "Current network preferences:\n"
            "Current Networks:\n"
            "  NetworkAgentInfo{network{100} handle{1} ni{Ethernet CONNECTED} "
            "nc{[ Transports: ETHERNET Capabilities: INTERNET&VALIDATED ]}}\n"
            "  NetworkAgentInfo{network{101} handle{2} ni{Ethernet CONNECTED} "
            "nc{[ Transports: ETHERNET Capabilities: INTERNET ]}}\n"
            "Inactivity Timers:\n"
        ).encode()
        with patch.object(device, "adb", return_value=connectivity) as adb:
            device.wait_network_ready(timeout=1, poll_interval=0)
        adb.assert_called_once_with("shell", "dumpsys", "connectivity", timeout=10)

    def test_ADB传输故障触发会话清理分类(self):
        self.assertTrue(task.is_adb_transport_failure(task.AgentError("ADB 超时：shell")))
        self.assertTrue(task.is_adb_transport_failure(task.AgentError("adb: device offline")))
        self.assertFalse(task.is_adb_transport_failure(task.AgentError("模型动作解析失败")))

    def test_视觉工具参数兼容数组编码(self):
        self.assertEqual(
            task.normalize_tool_arguments(
                "swipe",
                {
                    "duration_ms": [600],
                    "x1": [450, 1200],
                    "y1": [450, 1200],
                    "x2": [640],
                    "y2": [640],
                },
            ),
            {"duration_ms": 600, "x1": 450, "y1": 1200, "x2": 640, "y2": 640},
        )
        self.assertEqual(
            task.normalize_tool_arguments("tap", {"x": [383], "y": [701]}),
            {"x": 383, "y": 701},
        )
        self.assertEqual(
            task.normalize_tool_arguments(
                "swipe",
                {
                    "duration_ms": [450],
                    "x1": [450, 1240],
                    "x2": [450, 640],
                },
            ),
            {"duration_ms": 450, "x1": 450, "y1": 1240, "x2": 450, "y2": 640},
        )
        self.assertEqual(
            task.normalize_tool_arguments("tap", {"x": [485, 1200]}),
            {"x": 485, "y": 1200},
        )

    def test_默认网络未验证时有界失败(self):
        device = task.Device("192.168.240.112:5555")
        with (
            patch.object(
                device,
                "adb",
                return_value=b"Active default network: 100\nCapabilities: INTERNET\n",
            ),
            patch("time.sleep"),
            self.assertRaisesRegex(task.AgentError, "默认网络未就绪"),
        ):
            device.wait_network_ready(timeout=0, poll_interval=0)

    def test_启动阶段ANR立即报告为可恢复错误(self):
        device = task.Device("192.168.240.112:5555")
        with patch.object(
            device,
            "adb",
            side_effect=[
                b"topResumedActivity=ActivityRecord{u0 com.tencent.hunyuan.app.chat/.Main}",
                "Window{1 u0 com.tencent.hunyuan.app.chat/.Main} title=元宝没有响应".encode(),
            ],
        ) as adb:
            with self.assertRaises(task.AppUnresponsiveError):
                device.wait_app_ready("com.tencent.hunyuan.app.chat", timeout=30)
        self.assertEqual(adb.call_count, 2)

    def test_ActivityManager明确标记元宝ANR(self):
        device = task.Device("192.168.240.112:5555")
        processes = (
            "  *APP* UID 10127 ProcessRecord{abc 1234:com.tencent.hunyuan.app.chat/u0a127}\n"
            "    packageList={com.tencent.hunyuan.app.chat}\n"
            "    mCrashing=false null mNotResponding=true [dialog]\n"
            "  *APP* UID 1000 ProcessRecord{def 5678:android.system/u0}\n"
            "    mCrashing=false null mNotResponding=false\n"
        ).encode()
        with patch.object(device, "adb", return_value=processes) as adb:
            self.assertTrue(device.app_not_responding())
        adb.assert_called_once_with("shell", "dumpsys", "activity", "processes", timeout=15)

    @staticmethod
    def _星号导入的名字(module_path: Path, module: str | None) -> set:
        """返回通配导入目标模块导出的公开名字。"""
        package_dir = module_path.parent
        target = (package_dir / f"{module}.py").resolve()
        if not target.exists():
            # 通配导入的是包：读取包的 __init__.py 里的 __all__。
            package_init = (package_dir / module / "__init__.py").resolve()
            if package_init.exists():
                target = package_init
            else:
                return set()
        tree = ast.parse(target.read_text(encoding="utf-8"))
        exported = set()
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for item in node.targets:
                    if isinstance(item, ast.Name) and item.id == "__all__":
                        exported |= {
                            element.value
                            for element in node.value.elts
                            if isinstance(element, ast.Constant)
                        }
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                exported.add(node.name)
        return exported

    def test_包内不得出现未定义的名称引用(self):
        """静态检查：拆分后的模块不得引用未导入/未定义的名称。

        分层重构中最容易漏掉的就是跨模块的名字（例如漏掉的导入、拆分后
        留在旧作用域的局部变量），这类问题只在真机运行时才暴露。
        """
        import builtins

        builtin_names = set(dir(builtins))
        import yuanbao_daily

        package_dir = Path(yuanbao_daily.__file__).parent
        problems = []
        for module_path in sorted(package_dir.glob("*.py")):
            source = module_path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            defined = set(builtin_names) | {"__name__", "__file__", "__doc__", "annotations"}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        defined.add((alias.asname or alias.name).split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if alias.name == "*":
                            # 通配导入：把被导入模块的公开名字都算作已定义。
                            defined |= self._星号导入的名字(module_path, node.module)
                        else:
                            defined.add((alias.asname or alias.name).split(".")[0])
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    defined.add(node.name)
                elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    defined.add(node.id)
                elif isinstance(node, ast.arg):
                    defined.add(node.arg)
                elif isinstance(node, ast.ExceptHandler) and node.name:
                    defined.add(node.name)
                elif isinstance(node, (ast.Global, ast.Nonlocal)):
                    defined.update(node.names)
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Name)
                    and isinstance(node.ctx, ast.Load)
                    and node.id not in defined
                ):
                    problems.append(f"{module_path.name}:{node.lineno} 未定义名称 {node.id}")

        self.assertEqual(problems, [], "\n".join(problems))

    def test_启动装配成功后进入福利页报告阶段(self):
        """启动装配：设备就绪 → 拉起应用 → 读取当天状态 → 停在报告阶段。"""
        config = self.配置()
        runtime = Mock()
        runtime.managed = False
        device = Mock()
        device.serial = "emulator-5554"
        device.display_size.return_value = (900, 1600)
        runtime.discover_device.return_value = device
        executor = Mock()
        executor.observe_startup.return_value = task.Observation(
            b"", "", "", (), "WebBrowserActivity", "welfare"
        )
        workflow = Mock()
        workflow.daily_ability_done = True
        workflow.terminal_restore = False
        model = Mock()
        with (
            patch("yuanbao_daily.runner_startup.ToolExecutor", return_value=executor),
            patch("yuanbao_daily.runner_startup.Workflow", return_value=workflow),
            patch("yuanbao_daily.runner_startup.VisionModel", return_value=model),
        ):
            session = task.start_session(config, runtime)

        self.assertIs(session.executor, executor)
        self.assertIs(session.workflow, workflow)
        self.assertEqual(workflow.phase, "report")
        workflow.restore_state.assert_called_once()
        device.wait_app_ready.assert_called_once()
        device.wait_network_ready.assert_called_once()

    def test_启动装配失败时按上限抛出重试异常(self):
        config = self.配置()
        runtime = Mock()
        runtime.managed = False
        device = Mock()
        device.serial = "emulator-5554"
        device.display_size.return_value = (900, 1600)
        runtime.discover_device.return_value = device
        device.wait_app_ready.side_effect = task.AgentError("首屏加载失败")
        with (
            patch("yuanbao_daily.runner_startup.ToolExecutor"),
            patch("yuanbao_daily.runner_startup.Workflow"),
            patch("yuanbao_daily.runner_startup.VisionModel"),
        ):
            with self.assertRaises(task.RetryLimitExceeded):
                task.start_session(config, runtime)

    def test_主循环页面观测瞬态失败会重试而非直接崩溃(self):
        """WebView XML 短暂缺失时，主循环应回到下一步观测。"""
        workflow = Mock()
        workflow.phase = "open_target"
        workflow.target = "writing"
        workflow.finished = False
        workflow.recovering = False
        workflow.expected_tool.return_value = "tap"
        workflow.requires_visual_navigation.return_value = False
        workflow.local_entry_action.return_value = ("tap", {"x": 1, "y": 1})
        workflow.context.return_value = "上下文"
        workflow.can_conclude_target_unavailable.return_value = False
        workflow.reconcile_return_to_welfare.return_value = False
        workflow.reconcile_visible_progress.return_value = False
        workflow.task_catalog_signature.return_value = ()
        workflow.dispatch.side_effect = lambda *args, **kwargs: (
            setattr(workflow, "finished", True) or task.ToolResult(True, "完成")
        )
        executor = Mock()
        obs = task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare")
        executor.observe.side_effect = [task.AgentError("XML 暂缺"), obs]
        model = Mock()
        config = replace(self.配置(), max_retries=3, retry_cooldown_seconds=0)

        self.assertTrue(task.run_task_loop(config, executor, workflow, model))
        self.assertEqual(executor.observe.call_count, 2)

    def test_主循环优先执行本地语义入口且不请求模型(self):
        """任务入口能本地定位时，模型不应再被调用一次。"""
        workflow = Mock()
        workflow.phase = "open_target"
        workflow.target = "writing"
        workflow.finished = False
        workflow.recovering = False
        workflow.expected_tool.return_value = "tap"
        workflow.requires_visual_navigation.return_value = True
        workflow.local_entry_action.return_value = ("tap", {"x": 640, "y": 940})
        workflow.context.return_value = "上下文"
        workflow.can_conclude_target_unavailable.return_value = False
        workflow.reconcile_return_to_welfare.return_value = False
        workflow.reconcile_visible_progress.return_value = False
        workflow.task_catalog_signature.return_value = ()
        workflow.dispatch.return_value = task.ToolResult(True, "已点击")
        executor = Mock()
        observation = task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare")
        executor.observe.return_value = observation
        model = Mock()

        # 让本轮执行一次动作后即完成，验证动作来源与模型调用次数。
        workflow.dispatch.side_effect = lambda name, args, obs, **kwargs: (
            setattr(workflow, "finished", True) or task.ToolResult(True, "已点击")
        )
        self.assertTrue(task.run_task_loop(self.配置(), executor, workflow, model))
        workflow.dispatch.assert_called_once()
        self.assertEqual(workflow.dispatch.call_args[0][0], "tap")
        self.assertEqual(workflow.dispatch.call_args[0][1], {"x": 640, "y": 940})
        model.next_tool.assert_not_called()

    def test_主循环连续失败达到上限时抛出重试异常(self):
        workflow = Mock()
        workflow.phase = "open_target"
        workflow.target = "writing"
        workflow.finished = False
        workflow.recovering = False
        workflow.expected_tool.return_value = "tap"
        workflow.requires_visual_navigation.return_value = False
        workflow.local_entry_action.return_value = None
        workflow.context.return_value = "上下文"
        workflow.can_conclude_target_unavailable.return_value = False
        workflow.reconcile_return_to_welfare.return_value = False
        workflow.reconcile_visible_progress.return_value = False
        workflow.task_catalog_signature.return_value = ()
        workflow.dispatch.return_value = task.ToolResult(False, "入口未生效")
        workflow.should_enter_recovery.return_value = False
        executor = Mock()
        executor.observe.return_value = task.Observation(
            b"", "", "", (), "WebBrowserActivity", "welfare"
        )
        model = Mock()
        model.next_tool.return_value = ("tap", {"x": 1, "y": 1}, "call-1")

        config = replace(self.配置(), max_steps=5, retry_cooldown_seconds=0)
        with self.assertRaises(task.RetryLimitExceeded):
            task.run_task_loop(config, executor, workflow, model)

    def test_运行入口可以完成启动装配(self):
        """run_once 的启动装配必须真的能跑通。

        分层重构后编排器构造曾漏掉导入，单元测试都在启动早期失败而没能覆盖，
        真实运行时直接 NameError；这里固定住这条装配路径。
        """
        config = self.配置()
        runtime = Mock()
        runtime.managed = False
        device = Mock()
        device.display_size.return_value = (900, 1600)
        runtime.discover_device.return_value = device
        executor = Mock()
        executor.observe_startup.side_effect = task.AgentError("启动探测失败")
        with patch("yuanbao_daily.runner.WaydroidRuntime", return_value=runtime):
            with patch("yuanbao_daily.runner_startup.ToolExecutor", return_value=executor):
                with patch("yuanbao_daily.runner_startup.VisionModel"):
                    with self.assertRaises(task.RetryLimitExceeded):
                        task.run_once(config)

    def test_人工阻塞时保留Waydroid现场(self):
        config = self.配置()
        runtime = Mock()
        runtime.managed = True
        device = Mock()
        device.keep_awake.return_value = "0"
        device.wait_app_ready.side_effect = task.ManualActionRequired("需要人工处理")
        runtime.discover_device.return_value = device
        with patch("yuanbao_daily.runner.WaydroidRuntime", return_value=runtime):
            with self.assertRaises(task.ManualActionRequired):
                task.run_once(config)
        device.restore_keep_awake.assert_not_called()
        runtime.stop.assert_not_called()

    def test_首页空层级只在已确认Activity按一次比例后备(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 750
        executor.height = 1333
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        empty_home = task.Observation(
            b"",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "app",
        )
        ours = task.Observation(
            b"",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "ours",
        )
        executor.observe = Mock(side_effect=[empty_home, ours])
        clock = iter([0, 9, 10])
        with patch("time.monotonic", side_effect=lambda: next(clock)), patch(
            "time.sleep"
        ):
            result = executor._navigate_to_ours_until(30)
        self.assertIs(result, ours)
        self.assertEqual(calls, [("tap", "639", "1284")])

    def test_新版聊天首页是旧版我们页导航的有效落点(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        drawer = task.Node(
            "",
            "抽屉页入口",
            "ic_navigation_show",
            "android.view.View",
            True,
            True,
            task.Bounds(0, 80, 100, 160),
        )
        for stage in ("chat", "app"):
            with self.subTest(stage=stage):
                home = task.Observation(
                    b"",
                    "",
                    "",
                    (drawer,),
                    "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
                    stage,
                )
                executor.observe = Mock(return_value=home)
                executor._manual_blocker = Mock(return_value=None)

                result = executor._navigate_to_ours_until(time.monotonic() + 5)

                self.assertIs(result, home)
                executor._manual_blocker.assert_called_once_with(home)
                executor._manual_blocker.reset_mock()

    def test_协议自动处理且登录页标记为人工阻塞(self):
        protocol = task.Observation(
            b"", "", "", tuple(task.parse_nodes(
                '<hierarchy><node text="欢迎使用 元宝" enabled="true" bounds="[0,0][10,10]" />'
                '<node text="同意并继续" enabled="true" bounds="[0,0][10,10]" /></hierarchy>'
            )), "com.tencent.hunyuan.app.chat/.Login", "app"
        )
        login = task.Observation(
            b"", "", "", tuple(task.parse_nodes(
                '<hierarchy><node text="手机号登录" enabled="true" bounds="[0,0][10,10]" /></hierarchy>'
            )), "com.tencent.hunyuan.app.chat/.Login", "app"
        )
        # 协议页由观测阶段的精确按钮处理；这里不再降级为人工阻塞。
        self.assertIsNone(task.ToolExecutor._manual_blocker(protocol))
        self.assertIn("未登录", task.ToolExecutor._manual_blocker(login))

    def test_协议页精确自动同意(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = SimpleNamespace(auto_accept_protocol=True)
        executor.width = 750
        executor.height = 1333
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="欢迎使用 元宝" enabled="true" bounds="[145,470][605,560]" />'
            '<node text="同意并继续" class="android.widget.Button" clickable="true" '
            'enabled="true" bounds="[381,744][570,820]" />'
            '</hierarchy>'
        )
        activity = "com.tencent.hunyuan.app.chat/.biz.login.v2.HYLoginMainActivity"
        self.assertTrue(executor._dismiss_protocol_prompt(nodes, activity))
        self.assertEqual(calls, [("tap", "475", "782")])

    def test_Compose协议文字节点不可点击时仍自动同意(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = SimpleNamespace(auto_accept_protocol=True)
        executor.width = 900
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="欢迎使用 元宝" enabled="true" bounds="[378,658][522,692]" />'
            '<node text="同意并继续" class="android.widget.TextView" clickable="false" '
            'enabled="true" bounds="[503,914][593,940]" />'
            '</hierarchy>'
        )
        activity = "com.tencent.hunyuan.app.chat/.biz.login.v2.HYLoginMainActivity"
        self.assertTrue(executor._dismiss_protocol_prompt(nodes, activity))
        self.assertEqual(calls, [("tap", "548", "927")])

    def test_协议页按钮不可点击时仍保留人工阻塞(self):
        observation = task.Observation(
            b"", "", "", tuple(task.parse_nodes(
                '<hierarchy><node text="欢迎使用 元宝" enabled="true" bounds="[0,0][10,10]" />'
                '<node text="同意并继续" enabled="true" bounds="[0,0][10,10]" /></hierarchy>'
            )),
            "com.tencent.hunyuan.app.chat/.biz.login.v2.HYLoginMainActivity",
            "app",
        )
        self.assertIn("协议", task.ToolExecutor._manual_blocker(observation))

    def test_导航超时后第二轮仍执行完整导航(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        ours = task.Observation(b"", "", "", (), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "ours")
        executor._navigate_to_ours_until = Mock(side_effect=[task.AgentError("首次导航超时"), ours])
        executor._restart_app = Mock()
        result = executor._go_to_ours()
        self.assertIs(result, ours)
        self.assertEqual(executor._navigate_to_ours_until.call_count, 2)
        executor._restart_app.assert_called_once_with()

    def test_人工阻塞不会被工具层吞掉(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.pending_generation = False
        executor._go_to_welfare = Mock(side_effect=task.ManualActionRequired("需要登录"))
        with self.assertRaises(task.ManualActionRequired):
            executor.execute("open_welfare", {})

    def test_已有Waydroid会话启动失败不被关闭(self):
        config = self.配置()
        runtime = Mock()
        runtime.managed = True
        runtime.session_started = False
        device = Mock()
        device.keep_awake.return_value = "0"
        runtime.launch_app.side_effect = task.AgentError("首屏加载失败")
        runtime.discover_device.return_value = device
        with patch("yuanbao_daily.runner.WaydroidRuntime", return_value=runtime):
            with self.assertRaises(task.AgentError):
                task.run_once(config)
        self.assertEqual(runtime.launch_app.call_count, 2)
        runtime.launch_app.assert_any_call(device, task.PACKAGE_NAME)
        device.launch_app.assert_not_called()
        runtime.stop.assert_not_called()

    def test_Waydroid停止时自动启动并等待ADB(self):
        runtime = task.WaydroidRuntime(start_timeout=1, poll_interval=0)
        statuses = iter(
            [
                "Session:\tSTOPPED\nContainer:\tSTOPPED\n",
                "Session:\tRUNNING\nIP address:\t192.168.240.112\n",
            ]
        )
        with (
            patch.object(runtime, "_status", side_effect=lambda: next(statuses)),
            patch.object(runtime, "_start_session") as start_session,
            patch.object(task.Device, "connect") as connect,
            patch.object(task.Device, "wait_ready") as wait_ready,
        ):
            device = runtime.discover_device("auto")
        start_session.assert_called_once_with()
        connect.assert_called_once_with()
        wait_ready.assert_called_once()
        self.assertEqual(device.serial, "192.168.240.112:5555")
        self.assertTrue(runtime.managed)

    def test_Waydroid冷启动失败清理半启动会话(self):
        runtime = task.WaydroidRuntime(start_timeout=0, poll_interval=0)
        with (
            patch.object(
                runtime,
                "_status",
                return_value="Session:\tSTOPPED\nContainer:\tSTOPPED\n",
            ),
            patch.object(runtime, "_start_session") as start_session,
            patch.object(runtime, "stop") as stop,
        ):
            with self.assertRaises(task.AgentError):
                runtime.discover_device("auto")
        start_session.assert_called_once_with()
        stop.assert_called_once_with()

    def test_Waydroid停止等待会话退出(self):
        runtime = task.WaydroidRuntime(stop_timeout=1, poll_interval=0)
        statuses = iter(
            [
                "Session:\tRUNNING\nContainer:\tRUNNING\n",
                "Session:\tSTOPPED\nContainer:\tSTOPPED\n",
            ]
        )
        completed = SimpleNamespace(returncode=0)
        with (
            patch("yuanbao_daily.device.subprocess.run", return_value=completed) as run,
            patch.object(runtime, "_status", side_effect=lambda: next(statuses)),
        ):
            self.assertTrue(runtime.stop())
        run.assert_called_once_with(
            ["waydroid", "session", "stop"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_Waydroid标准停止状态可省略容器行(self):
        self.assertTrue(
            task.WaydroidRuntime._fully_stopped(
                "Session:\tSTOPPED\nVendor type:\tMAINLINE\n"
            )
        )
        self.assertFalse(
            task.WaydroidRuntime._fully_stopped(
                "Session:\tSTOPPED\nContainer:\tRUNNING\n"
            )
        )

    def test_Waydroid冻结容器先解冻再发现设备(self):
        runtime = task.WaydroidRuntime(start_timeout=1, poll_interval=0)
        statuses = iter(
            [
                "Session:\tRUNNING\nContainer:\tFROZEN\nIP address:\t192.168.240.112\n",
                "Session:\tRUNNING\nContainer:\tRUNNING\nIP address:\t192.168.240.112\n",
                "Session:\tRUNNING\nContainer:\tRUNNING\nIP address:\t192.168.240.112\n",
            ]
        )
        with (
            patch.object(runtime, "_status", side_effect=lambda: next(statuses)),
            patch.object(runtime, "_unfreeze_container") as unfreeze,
            patch.object(task.Device, "connect"),
            patch.object(task.Device, "wait_ready"),
        ):
            device = runtime.discover_device("auto")
        unfreeze.assert_called_once_with()
        self.assertEqual(device.serial, "192.168.240.112:5555")

    def test_普通用户无权解冻时重启Waydroid会话(self):
        runtime = task.WaydroidRuntime(start_timeout=1, poll_interval=0)
        statuses = iter(
            [
                "Session:\tRUNNING\nContainer:\tFROZEN\nIP address:\t192.168.240.112\n",
                "Session:\tSTOPPED\nContainer:\tSTOPPED\n",
                "Session:\tRUNNING\nIP address:\t192.168.240.112\n",
                "Session:\tRUNNING\nIP address:\t192.168.240.112\n",
            ]
        )
        with (
            patch.object(runtime, "_status", side_effect=lambda: next(statuses)),
            patch.object(runtime, "_unfreeze_container", side_effect=task.AgentError("需要 root")) as unfreeze,
            patch.object(runtime, "stop", return_value=True) as stop,
            patch.object(runtime, "_start_session") as start_session,
            patch.object(task.Device, "connect"),
            patch.object(task.Device, "wait_ready"),
        ):
            device = runtime.discover_device("auto")
        unfreeze.assert_called_once_with()
        stop.assert_called_once_with()
        start_session.assert_called_once_with()
        self.assertEqual(device.serial, "192.168.240.112:5555")

    def test_显式ADB设备启动应用不调用Waydroid(self):
        device = task.Device("emulator-5554")
        with (
            patch.object(
                device,
                "adb",
                side_effect=[
                    b"priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false\n"
                    b"com.example.test/.MainActivity\n",
                    b"Starting: Intent { cmp=com.example.test/.MainActivity }",
                ],
            ) as adb,
            patch("time.sleep"),
        ):
            device.launch_app("com.example.test")
        self.assertEqual(adb.call_count, 2)
        adb.assert_any_call(
            "shell",
            "cmd",
            "package",
            "resolve-activity",
            "--brief",
            "-a",
            "android.intent.action.MAIN",
            "-c",
            "android.intent.category.LAUNCHER",
            "com.example.test",
            timeout=20,
        )
        adb.assert_any_call(
            "shell",
            "am",
            "start",
            "-W",
            "-n",
            "com.example.test/.MainActivity",
            timeout=30,
        )

    def test_Waydroid刚启动时等待应用入口就绪(self):
        device = task.Device("192.168.240.112:5555")
        with (
            patch.object(
                device,
                "adb",
                side_effect=[
                    b"priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false\n",
                    b"priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false\n"
                    b"com.example.test/.MainActivity\n",
                    b"Starting: Intent { cmp=com.example.test/.MainActivity }",
                ],
            ) as adb,
            patch("time.sleep"),
        ):
            device.launch_app("com.example.test")
        self.assertEqual(adb.call_count, 3)
        self.assertEqual(adb.call_args_list[0], adb.call_args_list[1])
        self.assertEqual(adb.call_args_list[2].args[-1], "com.example.test/.MainActivity")

    def test_后台Waydroid任务临时保持唤醒并恢复设置(self):
        device = task.Device("192.168.240.112:5555")
        with patch.object(device, "adb", side_effect=[b"0\n", b"", b"", b"7\n"]) as adb:
            previous = device.keep_awake()
            device.restore_keep_awake(previous)
        self.assertEqual(previous, "0")
        self.assertEqual(adb.call_args_list[0].args[-2:], ("global", "stay_on_while_plugged_in"))
        self.assertEqual(adb.call_args_list[1].args[-3:], ("power", "stayon", "true"))
        self.assertEqual(adb.call_args_list[2].args[-3:], ("power", "stayon", "false"))
        self.assertEqual(adb.call_args_list[3].args[-3:], ("global", "stay_on_while_plugged_in", "0"))

    def test_冷启动首页导航等待层级就绪并点击实际节点(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 750
        executor.height = 1333
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        ours = task.Node("我们", "", "", "android.widget.TextView", False, True, task.Bounds(620, 1265, 659, 1304))
        observations = iter(
            [
                task.Observation(b"", "", "", (), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "unknown"),
                task.Observation(b"", "", "", (ours,), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "chat"),
                task.Observation(b"", "", "", (ours,), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "ours"),
            ]
        )
        executor.observe = Mock(side_effect=lambda: next(observations))
        with patch("time.sleep"):
            result = executor._go_to_ours()
        self.assertEqual(result.stage, "ours")
        self.assertEqual(calls, [("tap", "639", "1284")])

    def test_展开输入浮层先收起再导航(self):
        """新版聊天页发送后的全屏输入浮层会吞掉底部导航，必须先收起。"""
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        collapse = task.Node(
            "",
            "收起输入框",
            "com.tencent.hunyuan.app.chat:id/session_input_arrow_down",
            "android.widget.ImageView",
            True,
            True,
            task.Bounds(818, 173, 859, 220),
        )
        ours = task.Node(
            "",
            "我们",
            "",
            "android.widget.ImageView",
            False,
            True,
            task.Bounds(744, 1517, 791, 1564),
        )
        observations = iter(
            [
                task.Observation(
                    b"", "", "", (collapse,), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "chat"
                ),
                task.Observation(
                    b"", "", "", (ours,), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "chat"
                ),
                task.Observation(
                    b"", "", "", (ours,), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "ours"
                ),
            ]
        )
        executor.observe = Mock(side_effect=lambda: next(observations))
        with patch("time.sleep"):
            result = executor._go_to_ours()
        self.assertEqual(result.stage, "ours")
        self.assertEqual(calls, [("tap", "838", "196"), ("tap", "767", "1540")])

    def test_顶部模型选择器的同名资源不当作收起输入框(self):
        """顶部模型选择器不能触发输入浮层收起，否则返回福利页会陷入循环。"""
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(
            input=lambda *args: calls.append(args),
            keyboard_shown=Mock(side_effect=[True, False]),
        )
        model_selector_arrow = task.Node(
            "",
            "",
            "com.tencent.hunyuan.app.chat:id/session_input_arrow_down",
            "android.view.View",
            True,
            True,
            task.Bounds(121, 110, 218, 191),
        )
        ours = task.Node(
            "",
            "我们",
            "",
            "android.widget.ImageView",
            False,
            True,
            task.Bounds(842, 1407, 889, 1454),
        )
        observations = iter(
            [
                task.Observation(
                    b"",
                    "",
                    "",
                    (model_selector_arrow, ours),
                    "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
                    "writing",
                ),
                task.Observation(
                    b"",
                    "",
                    "",
                    (ours,),
                    "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
                    "writing",
                ),
                task.Observation(
                    b"",
                    "",
                    "",
                    (ours,),
                    "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
                    "ours",
                ),
            ]
        )
        executor.observe = Mock(side_effect=lambda: next(observations))
        with patch("time.sleep"):
            result = executor._go_to_ours()
        self.assertEqual(result.stage, "ours")
        self.assertEqual(calls, [("keyevent", "KEYCODE_BACK"), ("tap", "865", "1430")])

    def test_没有展开输入浮层时不额外点击(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        ours = task.Node(
            "",
            "我们",
            "",
            "android.widget.ImageView",
            False,
            True,
            task.Bounds(744, 1517, 791, 1564),
        )
        observations = iter(
            [
                task.Observation(
                    b"", "", "", (ours,), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "chat"
                ),
                task.Observation(
                    b"", "", "", (ours,), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "ours"
                ),
            ]
        )
        executor.observe = Mock(side_effect=lambda: next(observations))
        with patch("time.sleep"):
            result = executor._go_to_ours()
        self.assertEqual(result.stage, "ours")
        self.assertEqual(calls, [("tap", "767", "1540")])

    def test_模板详情Activity被归类为app时仍会返回(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 750
        executor.height = 1333
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        nested = task.Observation(
            b"",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/com.tencent.hunyuan.app.AITemplateDetailActivity",
            "app",
        )
        ours = task.Observation(b"", "", "", (), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "ours")
        # 导航等待每轮读取两次时钟；连续观察到详情页超过 12 秒后应返回首页。
        observations = iter([nested] * 7 + [ours])
        executor.observe = Mock(side_effect=lambda: next(observations))
        clock = iter(range(0, 40))
        with patch("time.monotonic", side_effect=lambda: next(clock)), patch(
            "time.sleep"
        ):
            result = executor._go_to_ours()
        self.assertEqual(result.stage, "ours")
        self.assertIn(("keyevent", "KEYCODE_BACK"), calls)

    def test_嵌套页面返回超时会周期性重试返回键(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 750
        executor.height = 1333
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        nested = task.Observation(
            b"",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/com.tencent.hunyuan.app.AITemplateDetailActivity",
            "app",
        )
        ours = task.Observation(
            b"", "", "", (), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "ours"
        )
        executor.observe = Mock(side_effect=[nested] * 16 + [ours])
        clock = iter(range(0, 80))
        with patch("time.monotonic", side_effect=lambda: next(clock)), patch(
            "time.sleep"
        ):
            result = executor._navigate_to_ours_until(40)
        self.assertEqual(result.stage, "ours")
        self.assertGreaterEqual(calls.count(("keyevent", "KEYCODE_BACK")), 2)

    def test_福利WebView无障碍树为空仍交给模型确认(self):
        observation = task.Observation(
            b"png",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "app",
        )
        with patch("time.monotonic", return_value=4):
            result = task.ToolExecutor._welfare_webview_observation(observation, 0)
        self.assertIsNotNone(result)
        self.assertEqual(result.stage, "welfare")

    def test_福利WebView只剩窗口装饰节点按空层处理(self):
        """Waydroid 多窗口装饰层会让 WebView 层级只剩标题栏，不能误判为 app。"""
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.device = SimpleNamespace(
            activity=lambda: "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            ui_dump=lambda **kwargs: (
                '<hierarchy><node class="android.view.ViewGroup" content-desc="元宝的标题栏。" '
                'enabled="true" bounds="[0,0][900,1600]" />'
                '<node resource-id="android:id/back_window" enabled="true" bounds="[8,8][62,62]" />'
                "</hierarchy>"
            ),
            screenshot=lambda: b"png",
        )
        executor.width = 900
        executor.height = 1600
        executor.config = SimpleNamespace(auto_accept_protocol=False)
        executor._welfare_context = True
        executor._welfare_scroll_normalized = True
        observation = executor.observe()
        self.assertEqual(observation.stage, "welfare")
        self.assertEqual(observation.nodes, ())

    def test_软键盘显示时先收起再点击我们(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(
            input=lambda *args: calls.append(args),
            keyboard_shown=Mock(side_effect=[True, False]),
        )
        ours = task.Node(
            "",
            "我们",
            "",
            "android.widget.ImageView",
            False,
            True,
            task.Bounds(744, 1517, 791, 1564),
        )
        observations = iter(
            [
                task.Observation(
                    b"", "", "", (ours,), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "chat"
                ),
                task.Observation(
                    b"", "", "", (ours,), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "chat"
                ),
                task.Observation(
                    b"", "", "", (ours,), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "ours"
                ),
            ]
        )
        executor.observe = Mock(side_effect=lambda: next(observations))
        with patch("time.sleep"):
            result = executor._go_to_ours()
        self.assertEqual(result.stage, "ours")
        self.assertEqual(
            calls,
            [
                ("keyevent", "KEYCODE_BACK"),
                ("tap", "767", "1540"),
            ],
        )

    def test_底部导航图标未响应时点击当前可点击区域(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        ours = task.Node(
            "",
            "我们",
            "",
            "android.widget.ImageView",
            False,
            True,
            task.Bounds(744, 1517, 791, 1564),
        )
        bottom_target = task.Node(
            "",
            "",
            "",
            "android.view.View",
            True,
            True,
            task.Bounds(0, 1560, 900, 1600),
        )
        chat = task.Observation(
            b"", "", "", (ours, bottom_target),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "chat",
        )
        ours_page = task.Observation(
            b"", "", "", (ours,),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "ours",
        )
        executor.observe = Mock(side_effect=[chat, chat, ours_page])
        with patch("time.sleep"):
            result = executor._navigate_to_ours_until(time.monotonic() + 10)
        self.assertEqual(result.stage, "ours")
        self.assertEqual(
            calls,
            [("tap", "767", "1540"), ("tap", "767", "1580")],
        )

    def test_桌面窗口模式按当前我们文字区域补点(self):
        ours = task.Node(
            "",
            "我们",
            "",
            "android.widget.ImageView",
            False,
            True,
            task.Bounds(851, 1425, 888, 1462),
        )
        label = task.Node(
            "我们",
            "",
            "",
            "android.widget.TextView",
            False,
            True,
            task.Bounds(857, 1463, 883, 1482),
        )
        bottom_bar = task.Node(
            "",
            "",
            "navigation_bar",
            "android.view.View",
            False,
            True,
            task.Bounds(0, 1458, 900, 1490),
        )
        point = task.ToolExecutor._bottom_navigation_tap_point(
            task.Observation(b"", "", "", (ours, label, bottom_bar), "HomeActivity", "chat"),
            ours,
            900,
            1600,
        )
        self.assertEqual(point, (869, 1472))

    def test_显式设备发现不读取Waydroid状态(self):
        runtime = task.WaydroidRuntime()
        with (
            patch.object(task.Device, "connect") as connect,
            patch.object(runtime, "_status") as status,
        ):
            device = runtime.discover_device("emulator-5554")
        self.assertEqual(device.serial, "emulator-5554")
        connect.assert_called_once_with()
        status.assert_not_called()

    def test_报告进度和兑换前置断言(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.daily_ability_done = True
        observation = task.Observation(b"", "", "", (), "", "welfare")
        report = {
            "question": 4,
            "writing": 3,
            "image": 3,
            "photo_question": 3,
            "same_template": 3,
        }
        self.assertTrue(workflow.dispatch("open_welfare", {}, observation).ok)
        result = workflow.dispatch("report_tasks", report, observation)
        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "open_exchange")
        result = workflow.dispatch("open_exchange", {}, observation)
        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "redeem")

    def test_启动视觉导航点击福利中心后先做能力站每日任务(self):
        class 导航执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(True, "已进入福利中心", {"stage": "welfare"})

        workflow = task.Workflow(self.配置(), 导航执行器())
        workflow.phase = "navigate_welfare"
        result = workflow.dispatch(
            "tap",
            {"x": 500, "y": 1000},
            task.Observation(b"", "", "", (), "HomeActivity", "chat"),
        )
        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "daily_ability")

    def test_返回福利中心由视觉点击后进入进度报告(self):
        class 导航执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(True, "已返回福利中心", {"stage": "welfare"})

        workflow = task.Workflow(self.配置(), 导航执行器())
        workflow.daily_ability_done = True
        workflow.target = "question"
        workflow.progress["question"] = 0
        workflow.expected_count = 1
        workflow.phase = "return"
        result = workflow.dispatch(
            "tap",
            {"x": 180, "y": 120},
            task.Observation(b"", "", "", (), "HomeActivity", "chat"),
        )
        self.assertTrue(result.ok)
        self.assertEqual(workflow.progress["question"], 0)
        self.assertEqual(workflow.phase, "report")
        self.assertEqual(workflow.target, "question")

    def test_报告进度单调合并且状态采用新版结构(self):
        with tempfile.TemporaryDirectory() as directory:
            config = replace(self.配置(), state_path=Path(directory) / "state.json")
            workflow = task.Workflow(config, 假执行器())
            result = workflow._parse_report(
                {
                    "question": 3,
                    "writing": 0,
                    "image": 0,
                    "photo_question": 0,
                    "same_template": 0,
                }
            )
            self.assertTrue(result.ok)
            self.assertEqual(workflow.progress["question"], 3)
            result = workflow._parse_report(
                {
                    "question": 1,
                    "writing": 0,
                    "image": 0,
                    "photo_question": 0,
                    "same_template": 0,
                }
            )
            self.assertTrue(result.ok)
            self.assertEqual(workflow.progress["question"], 3)
            saved = task.read_daily_state(config.state_path)
            self.assertEqual(saved["task_schema"], task.TASK_STATE_SCHEMA)
            self.assertEqual(saved["daily_task_mode"], task.DAILY_TASK_MODE_ABILITY_STATION)
            self.assertFalse(saved["daily_ability_done"])
            self.assertEqual(saved["task_progress"]["question"], 3)

    def test_模型报告不能伪造能力站任务已完成(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        result = workflow._parse_report(
            {
                "daily_done": True,
                "question": 3,
                "writing": 0,
                "image": 0,
                "photo_question": 0,
                "same_template": 0,
            }
        )
        self.assertTrue(result.ok)
        self.assertFalse(workflow.daily_ability_done)

    def test_强制任务模式不会接受模型报告的跳过任务(self):
        config = replace(self.配置(), force_all_daily_tasks=True)
        workflow = task.Workflow(config, 假执行器())
        workflow.daily_ability_done = True
        workflow.phase = "report"
        result = workflow._parse_report(
            {
                "available_tasks": ["writing"],
                "question": 0,
                "writing": 0,
                "image": 0,
                "photo_question": 0,
                "same_template": 0,
            }
        )

        self.assertTrue(result.ok)
        self.assertEqual(workflow.skipped_tasks, set())
        self.assertEqual(workflow.progress, {key: 0 for key in task.TASK_ORDER})
        self.assertEqual(workflow.phase, "open_target")
        self.assertEqual(workflow.target, "question")

    def test_强制任务模式不会被福利页旧的做同款进度降级(self):
        config = replace(self.配置(), force_all_daily_tasks=True)
        workflow = task.Workflow(config, 假执行器())
        workflow.daily_ability_done = True
        workflow.progress.update({key: 3 for key in task.TASK_ORDER})
        workflow.progress["question"] = 4
        workflow.progress["same_template"] = 3
        workflow.phase = "report"
        result = workflow._parse_report(
            {
                "available_tasks": ["writing", "photo_question", "image", "same_template"],
                "question": 0,
                "writing": 0,
                "image": 0,
                "photo_question": 3,
                "same_template": 0,
            }
        )

        self.assertTrue(result.ok)
        self.assertEqual(workflow.progress["same_template"], 3)
        self.assertEqual(workflow.phase, "open_exchange")

    def test_福利页签到完成文案不会改变新版能力站阶段(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "report"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "问元宝问题已完成3/3",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(40, 600, 800, 650),
                ),
                task.Node(
                    "今日已完成",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(700, 400, 860, 450),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        result = workflow.dispatch(
            "report_tasks",
            {
                "question": 3,
                "writing": 3,
                "image": 3,
                "photo_question": 3,
                "same_template": 0,
            },
            observation,
        )
        self.assertTrue(result.ok)
        self.assertFalse(workflow.daily_ability_done)
        self.assertEqual(workflow.phase, "daily_ability")

    def test_页面任务目录移除旧任务时不再盲点入口(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "report"
        workflow.daily_ability_done = True
        report = {
            "available_tasks": ["question", "writing", "image", "photo_question"],
            "question": 4,
            "writing": 3,
            "image": 3,
            "photo_question": 3,
            "same_template": 0,
        }
        # 纯视觉报告一次性把四项都报成达标时，编排层先要求再观测一次，
        # 避免把看不到的任务行用目标值补成已完成（12-11 账号2 的做同款）。
        first = workflow._parse_report(report)
        self.assertFalse(first.ok)
        self.assertEqual(workflow.phase, "report")
        result = workflow._parse_report(report)
        self.assertTrue(result.ok)
        self.assertEqual(workflow.skipped_tasks, {"same_template"})
        self.assertEqual(workflow.phase, "open_exchange")

    def test_完整目录缺少做同款进度时也不得跳过(self):
        """进度文案读不出来 ≠ 页面没有这项任务；强制模式必须继续尝试。

        2026-12-06 线上事故：视觉模型某一次报告没列做同款，就被写成当日缺席并
        持久化，整项 3 次任务一次都没跑。这里锁住两点：目录里缺进度不作证据，
        强制模式下也不允许凭目录缺行跳过。
        """
        with tempfile.TemporaryDirectory() as directory:
            config = replace(
                self.配置(),
                force_all_daily_tasks=True,
                state_path=Path(directory) / "state.json",
            )
            workflow = task.Workflow(config, 假执行器())
            workflow.daily_ability_done = True
            workflow.task_targets["question"] = 3
            workflow.phase = "report"
            page_without_same_template = self.完整福利页观测(做同款计数=None)
            result = workflow._parse_report(
                {
                    "available_tasks": list(task.TASK_ORDER),
                    "question": 3,
                    "writing": 3,
                    "image": 3,
                    "photo_question": 3,
                    "same_template": 0,
                },
                page_without_same_template,
            )
            self.assertTrue(result.ok)
            self.assertNotIn("same_template", workflow.confirmed_unavailable_tasks)
            self.assertNotIn("same_template", workflow.skipped_tasks)
            workflow.phase = "open_target"
            workflow.target = "same_template"
            self.assertFalse(workflow.skip_unavailable_target(page_without_same_template))
            self.assertNotIn("same_template", workflow.skipped_tasks)

    def test_强制模式在双倍稳定滚动后允许收敛(self):
        """强制模式只是“多试几次”，页面确实没有时必须能收敛，不能无限滑动。"""
        from yuanbao_daily.constants import STABLE_MISSING_TASK_SCROLLS

        workflow = task.Workflow(
            replace(self.配置(), force_all_daily_tasks=True), 假执行器()
        )
        workflow.phase = "open_target"
        workflow.target = "same_template"
        page = self.完整福利页观测(做同款计数=None)
        self.assertFalse(
            workflow.can_conclude_target_unavailable(
                page, stable_scrolls=STABLE_MISSING_TASK_SCROLLS
            )
        )
        self.assertTrue(
            workflow.can_conclude_target_unavailable(
                page, stable_scrolls=STABLE_MISSING_TASK_SCROLLS * 2
            )
        )

    def test_强制模式不能仅因页面入口失败就跳过任务(self):
        workflow = task.Workflow(
            replace(self.配置(), force_all_daily_tasks=True), 假执行器()
        )
        workflow.phase = "open_target"
        workflow.target = "same_template"
        self.assertFalse(workflow.skip_unavailable_target())
        self.assertNotIn("same_template", workflow.skipped_tasks)

    def test_福利目录稳定缺失目标时允许收敛(self):
        rows = []
        for index, title in enumerate(("使用写作能力", "使用拍题能力", "使用P图能力")):
            bounds = task.Bounds(38, 900 + index * 150, 860, 1040 + index * 150)
            rows.append(task.Node(title, "", "", "android.widget.TextView", False, True, bounds))
            rows.append(
                task.Node(
                    f"{title}生成3次结果，已完成3/3",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    bounds,
                )
            )
        rows.append(
            task.Node(
                "当日凌晨0点更新任务",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(38, 760, 500, 800),
            )
        )
        observation = task.Observation(
            b"",
            "",
            "",
            tuple(rows),
            "WebBrowserActivity",
            "welfare",
        )
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "open_target"
        workflow.target = "same_template"
        self.assertTrue(workflow.can_conclude_target_unavailable(observation))

    def test_任务入口误报兑换页不会推进能力子步骤(self):
        class 兑换页执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(True, "点击完成", {"stage": "exchange"})

        executor = 兑换页执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "image"
        result = workflow.dispatch(
            "tap",
            {"x": 500, "y": 900},
            task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare"),
        )
        self.assertFalse(result.ok)
        self.assertEqual(workflow.phase, "open_target")
        self.assertTrue(result.data["visual_replan"])

    def test_P图入口打开系统图片选择器后推进到图片阶段(self):
        class 图片选择器执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(
                    True,
                    "已打开系统图片选择器",
                    {
                        "stage": "picker",
                        "entry_evidence": {"stage": "picker"},
                    },
                )

        workflow = task.Workflow(self.配置(), 图片选择器执行器())
        workflow.phase = "open_target"
        workflow.target = "image"
        workflow.expected_count = 1
        result = workflow.dispatch(
            "tap",
            {"x": 500, "y": 900},
            task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare"),
        )
        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "perform")
        self.assertEqual(workflow.substate, {})

    def test_同日状态恢复到下一个任务(self):
        with tempfile.TemporaryDirectory() as directory:
            config = replace(self.配置(), state_path=Path(directory) / "state.json")
            task.write_daily_state(
                config.state_path,
                {
                    "date": datetime.now(ZoneInfo(config.timezone_name)).date().isoformat(),
                    "task_schema": task.TASK_STATE_SCHEMA,
                    "daily_task_mode": task.DAILY_TASK_MODE_ABILITY_STATION,
                    "daily_ability_done": True,
                    "daily_ability_rule_version": task.DAILY_ABILITY_RULE_VERSION,
                    "daily_ability_evidence": task.DAILY_ABILITY_RULE_NAME,
                    "task_progress": {
                        "question": 3,
                        "writing": 1,
                        "image": 0,
                        "photo_question": 0,
                        "same_template": 0,
                    },
                    "exchange_status": None,
                },
            )
            workflow = task.Workflow(config, 假执行器())
            workflow.restore_state()
            self.assertTrue(workflow.state_restored)
            workflow.dispatch(
                "open_welfare",
                {},
                task.Observation(b"", "", "", (), "", "welfare"),
            )
            self.assertEqual(workflow.phase, "report")
            workflow.dispatch(
                "report_tasks",
                {
                    "available_tasks": list(task.TASK_ORDER),
                    "question": 4,
                    "writing": 1,
                    "image": 0,
                    "photo_question": 0,
                    "same_template": 0,
                },
                task.Observation(b"", "", "", (), "", "welfare"),
            )
            self.assertEqual(workflow.target, "writing")
            self.assertEqual(workflow.expected_count, 2)
            self.assertEqual(workflow.phase, "open_target")

    def test_强制任务模式恢复时清除历史跳过标记(self):
        with tempfile.TemporaryDirectory() as directory:
            config = replace(
                self.配置(),
                force_all_daily_tasks=True,
                state_path=Path(directory) / "state.json",
            )
            task.write_daily_state(
                config.state_path,
                {
                    "date": datetime.now(ZoneInfo(config.timezone_name)).date().isoformat(),
                    "task_schema": task.TASK_STATE_SCHEMA,
                    "daily_task_mode": task.DAILY_TASK_MODE_ABILITY_STATION,
                    "daily_ability_done": True,
                    "daily_ability_rule_version": task.DAILY_ABILITY_RULE_VERSION,
                    "daily_ability_evidence": task.DAILY_ABILITY_RULE_NAME,
                    "task_progress": {key: 0 for key in task.TASK_ORDER},
                    "skipped_tasks": ["same_template"],
                    "confirmed_unavailable_tasks": ["same_template"],
                },
            )

            workflow = task.Workflow(config, 假执行器())
            workflow.restore_state()

            self.assertFalse(workflow.skipped_tasks)
            self.assertFalse(workflow.confirmed_unavailable_tasks)
            self.assertEqual(workflow.progress["same_template"], 0)

    def test_旧版同日状态只归档不恢复进度并保留兑换结果(self):
        with tempfile.TemporaryDirectory() as directory:
            config = replace(self.配置(), state_path=Path(directory) / "state.json")
            legacy_progress = {key: 3 for key in task.TASK_ORDER}
            task.write_daily_state(
                config.state_path,
                {
                    "date": datetime.now(ZoneInfo(config.timezone_name)).date().isoformat(),
                    "daily_done": True,
                    "task_progress": legacy_progress,
                    "skipped_tasks": ["same_template"],
                    "card": config.card_name,
                    "exchange_status": "unavailable",
                },
            )

            workflow = task.Workflow(config, 假执行器())
            workflow.restore_state()

            self.assertFalse(workflow.state_restored)
            self.assertFalse(workflow.daily_ability_done)
            self.assertTrue(all(value is None for value in workflow.progress.values()))
            saved = task.read_daily_state(config.state_path)
            self.assertEqual(saved["legacy_task_state"]["task_progress"], legacy_progress)
            self.assertEqual(saved["task_progress"], {})
            self.assertEqual(saved["skipped_tasks"], [])
            self.assertEqual(saved["exchange_status"], "unavailable")
            self.assertEqual(saved["card"], config.card_name)

    def test_状态版本不匹配时不会用旧三拍题进度跳过写作和P图(self):
        with tempfile.TemporaryDirectory() as directory:
            config = replace(self.配置(), state_path=Path(directory) / "state.json")
            task.write_daily_state(
                config.state_path,
                {
                    "date": datetime.now(ZoneInfo(config.timezone_name)).date().isoformat(),
                    "daily_done": True,
                    "task_progress": {
                        "question": 0,
                        "writing": 3,
                        "image": 3,
                        "photo_question": 3,
                        "same_template": 0,
                    },
                },
            )
            workflow = task.Workflow(config, 假执行器())
            workflow.restore_state()
            workflow.daily_ability_done = True
            result = workflow.dispatch(
                "report_tasks",
                {
                    "available_tasks": ["writing", "image", "photo_question", "same_template"],
                    "question": 0,
                    "writing": 0,
                    "image": 0,
                    "photo_question": 3,
                    "same_template": 0,
                },
                task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare"),
            )
            self.assertTrue(result.ok)
            self.assertEqual(workflow.target, "writing")
            self.assertEqual(workflow.progress["writing"], 0)
            self.assertEqual(workflow.progress["image"], 0)

    def test_同日已完成状态先核对福利页再跳过兑换(self):
        with tempfile.TemporaryDirectory() as directory:
            config = replace(self.配置(), state_path=Path(directory) / "state.json")
            task.write_daily_state(
                config.state_path,
                {
                    "date": datetime.now(ZoneInfo(config.timezone_name)).date().isoformat(),
                    "card": config.card_name,
                    "task_schema": task.TASK_STATE_SCHEMA,
                    "daily_task_mode": task.DAILY_TASK_MODE_ABILITY_STATION,
                    "daily_ability_done": True,
                    "daily_ability_rule_version": task.DAILY_ABILITY_RULE_VERSION,
                    "daily_ability_evidence": task.DAILY_ABILITY_RULE_NAME,
                    "task_progress": {
                        key: task.TASK_TARGET_COUNTS[key] for key in task.TASK_ORDER
                    },
                    "exchange_status": "used",
                },
            )
            executor = 假执行器()
            workflow = task.Workflow(config, executor)
            workflow.restore_state()
            self.assertTrue(workflow.terminal_restore)
            self.assertTrue(executor.reward_use_confirmed)
            workflow.dispatch(
                "open_welfare",
                {},
                task.Observation(b"", "", "", (), "", "welfare"),
            )
            # 本地状态声称全部完成时也要先读一次福利页任务目录，
            # 确认没有把实际没做的任务误记成已完成。
            self.assertEqual(workflow.phase, "report")
            self.assertEqual(
                workflow.expected_tool(task.Observation(b"", "", "", (), "", "")),
                "report_tasks",
            )
            result = workflow.dispatch(
                "report_tasks",
                {
                    "available_tasks": [
                        "writing",
                        "photo_question",
                        "image",
                        "same_template",
                    ],
                    "question": 3,
                    "writing": 3,
                    "image": 3,
                    "photo_question": 3,
                    "same_template": 3,
                },
                self.完整福利页观测(),
            )
            self.assertTrue(result.ok)
            self.assertEqual(workflow.phase, "return_home")
            self.assertEqual(
                workflow.expected_tool(task.Observation(b"", "", "", (), "", "")),
                "return_to_home",
            )

    def test_福利页显示任务未完成时不会直接收尾(self):
        """本地状态把做同款记成 3/3、页面仍是 0/3 时必须补做任务。"""
        with tempfile.TemporaryDirectory() as directory:
            config = replace(self.配置(), state_path=Path(directory) / "state.json")
            task.write_daily_state(
                config.state_path,
                {
                    "date": datetime.now(ZoneInfo(config.timezone_name)).date().isoformat(),
                    "card": config.card_name,
                    "task_schema": task.TASK_STATE_SCHEMA,
                    "daily_task_mode": task.DAILY_TASK_MODE_ABILITY_STATION,
                    "daily_ability_done": True,
                    "daily_ability_rule_version": task.DAILY_ABILITY_RULE_VERSION,
                    "daily_ability_evidence": task.DAILY_ABILITY_RULE_NAME,
                    "task_progress": {
                        key: task.TASK_TARGET_COUNTS[key] for key in task.TASK_ORDER
                    },
                    "exchange_status": "used",
                },
            )
            executor = 假执行器()
            workflow = task.Workflow(config, executor)
            workflow.restore_state()
            workflow.phase = "report"

            result = workflow.dispatch(
                "report_tasks",
                {
                    "available_tasks": [
                        "writing",
                        "photo_question",
                        "image",
                        "same_template",
                    ],
                    "question": 0,
                    "writing": 3,
                    "image": 3,
                    "photo_question": 3,
                    "same_template": 0,
                },
                self.完整福利页观测(做同款计数=0),
            )

            self.assertTrue(result.ok)
            self.assertFalse(workflow.terminal_restore)
            self.assertFalse(executor.reward_use_confirmed)
            self.assertEqual(workflow.progress["same_template"], 0)
            self.assertEqual(workflow.target, "same_template")
            self.assertEqual(workflow.phase, "open_target")

    def test_完整无障碍层级直接定位任务入口(self):
        executor = 假执行器()
        executor.width, executor.height = 750, 1333
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "writing"
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "去写作",
                    "",
                    "",
                    "android.widget.Button",
                    True,
                    True,
                    task.Bounds(560, 900, 720, 980),
                ),
            ),
            "",
            "welfare",
        )
        self.assertEqual(
            workflow.local_entry_action(observation),
            ("tap", {"x": 640, "y": 940}),
        )

    def test_任务标题整行节点定位到右侧行动列(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "writing"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "使用写作能力",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(38, 1174, 860, 1228),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        self.assertEqual(
            workflow.local_entry_action(observation),
            ("tap", {"x": 868, "y": 1201}),
        )

    def test_目标行在视口外时有界滚动并在显现后语义定位(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "image"
        offscreen = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "使用p图能力",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(0, 0, 0, 0),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        expected_scroll = (
            "swipe",
            {
                "x1": 450,
                "y1": 1344,
                "x2": 450,
                "y2": 608,
                "duration_ms": 500,
            },
        )
        for _ in range(task.TASK_ENTRY_SCROLL_MAX_ATTEMPTS):
            self.assertEqual(workflow.local_entry_action(offscreen), expected_scroll)
        self.assertIsNone(workflow.local_entry_action(offscreen))

        visible = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "使用p图能力",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(119, 810, 300, 850),
                ),
                task.Node(
                    "去p图",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(747, 810, 860, 864),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        self.assertEqual(
            workflow.local_entry_action(visible),
            ("tap", {"x": 803, "y": 837}),
        )
        self.assertNotIn("image", workflow.entry_scroll_attempts)

    def test_整页父边界不用于定位任务入口(self):
        executor = 假执行器()
        executor.width, executor.height = 1080, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        whole_page = task.Bounds(0, 0, 1080, 1519)
        observation = task.Observation(
            b"screenshot",
            "",
            "",
            (
                task.Node(
                    "问元宝问题", "", "", "android.widget.TextView", False, True,
                    task.Bounds(0, 0, 0, 0), whole_page,
                ),
                task.Node(
                    "去提问", "", "", "android.widget.TextView", False, True,
                    task.Bounds(0, 0, 0, 0), whole_page,
                ),
            ),
            "WelfareWebActivity",
            "welfare",
        )
        args = {"x": 924, "y": 1000}

        self.assertIsNone(workflow._task_entry_point(observation))
        self.assertTrue(workflow._correct_task_entry_tap(args, observation))
        self.assertEqual(args, {"x": 924, "y": 1000})

    def test_做同款任务行在视口外时滚动并语义定位入口(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "same_template"
        offscreen = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "使用推荐模板做同款",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(0, 0, 0, 0),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        self.assertEqual(
            workflow.local_entry_action(offscreen),
            (
                "swipe",
                {
                    "x1": 450,
                    "y1": 608,
                    "x2": 450,
                    "y2": 1344,
                    "duration_ms": 500,
                },
            ),
        )
        visible = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "使用推荐模板做同款",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(119, 810, 400, 850),
                ),
                task.Node(
                    "做同款",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(747, 810, 860, 864),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        # 任务行右侧已经有明确的“做同款”按钮，直接使用该稳定语义入口。
        self.assertEqual(
            workflow.local_entry_action(visible),
            ("tap", {"x": 803, "y": 837}),
        )
        # 模型点击落空时，语义校验仍会把入口定位到任务行上的“做同款”按钮。
        args = {"x": 100, "y": 100}
        self.assertIsNone(workflow._resolve_same_template_tap(args, visible))
        self.assertEqual(args, {"x": 803, "y": 837})

    def test_做同款进入推荐页后本地选择首张可点击模板卡(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "perform"
        workflow.target = "same_template"
        workflow.substate = {"entry_clicked": True}
        first_card = task.Node(
            "", "", "", "android.view.View", True, True, task.Bounds(24, 950, 443, 1548)
        )
        second_card = task.Node(
            "", "", "", "android.view.View", True, True, task.Bounds(457, 950, 876, 1548)
        )
        observation = task.Observation(
            b"",
            "",
            "",
            (second_card, first_card),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "app",
        )

        action = workflow.local_entry_action(observation)
        self.assertEqual(action, ("tap", {"x": 233, "y": 1249}))
        self.assertTrue(workflow.dispatch(*action, observation).ok)
        self.assertTrue(workflow.substate["template_clicked"])

    def test_新版做同款推荐卡片就是任务入口(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "same_template"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "试试大家都在玩的模版，已完成",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(64, 1011, 351, 1038),
                ),
                task.Node(
                    "0/3",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(347, 1011, 381, 1038),
                ),
                task.Node(
                    "板绘二次元头像",
                    "",
                    "",
                    "android.widget.Button",
                    True,
                    True,
                    task.Bounds(64, 1065, 332, 1432),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )

        # 模板卡片由视觉模型挑选，本地不固定首选卡片。
        self.assertIsNone(workflow.local_entry_action(observation))
        # 点击落空时回落到当前可见的模板卡片。
        args = {"x": 868, "y": 1024}
        self.assertIsNone(workflow._resolve_same_template_tap(args, observation))
        self.assertEqual(args, {"x": 198, "y": 1248})

    def test_做同款无障碍树缺少模板卡时交给视觉模型(self):
        executor = 假执行器()
        executor.width, executor.height = 1080, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "same_template"
        observation = task.Observation(
            b"screenshot",
            "",
            "",
            (
                task.Node(
                    "试试大家都在玩的模版，已完成0/3",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(97, 150, 384, 177),
                ),
            ),
            "WelfareWebActivity",
            "welfare",
        )
        args = {"x": 230, "y": 380}

        self.assertIsNone(workflow._task_entry_point(observation))
        self.assertIsNone(workflow._resolve_same_template_tap(args, observation))
        self.assertTrue(workflow._correct_task_entry_tap(args, observation))
        self.assertEqual(args, {"x": 230, "y": 380})

    def test_做同款导航上下文指向顶部推荐模板而非每日任务列表(self):
        executor = 假执行器()
        executor.width, executor.height = 1080, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "same_template"

        context = workflow.context(
            task.Observation(b"", "", "", (), "WelfareWebActivity", "welfare")
        )

        self.assertIn("福利页上方“做同款”推荐模板区域", context)
        self.assertIn("点击该区域进度文案下方的一张模板卡片", context)
        self.assertNotIn("当前目标按钮位于福利中心任务列表", context)

    def test_做同款任务行旁残留零边界文案时仍以模板卡片为入口(self):
        """页面残留零边界“做同款”文案时，入口必须落在模板卡片上。

        真实故障：文案匹配到残留节点后，点击被推到任务行右侧空白处
        （x=868），页面毫无反应，模型只能反复点同一个无效坐标。
        """
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "same_template"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "试试大家都在玩的模版，已完成",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(64, 1011, 351, 1038),
                ),
                task.Node(
                    "做同款",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(0, 0, 0, 0),
                    task.Bounds(23, 929, 900, 1474),
                ),
                task.Node(
                    "萌萌大头照",
                    "",
                    "",
                    "android.widget.Button",
                    True,
                    True,
                    task.Bounds(64, 1065, 332, 1432),
                ),
                task.Node(
                    "粉花朵头纱公主",
                    "",
                    "",
                    "android.widget.Button",
                    True,
                    True,
                    task.Bounds(342, 1065, 609, 1432),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )

        self.assertEqual(
            workflow._task_entry_point(observation),
            (198, 1248, 122),
        )
        # 模型点在任务行右侧空白处时，应被校正到模板卡片而不是空白处。
        args = {"x": 868, "y": 1024}
        workflow._correct_task_entry_tap(args, observation)
        self.assertEqual(args, {"x": 198, "y": 1248})

    def test_做同款入口接受模型自选的模板卡片(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "same_template"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "试试大家都在玩的模版，已完成",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(64, 1011, 351, 1038),
                ),
                task.Node(
                    "萌萌大头照",
                    "",
                    "",
                    "android.widget.Button",
                    True,
                    True,
                    task.Bounds(64, 1065, 332, 1432),
                ),
                task.Node(
                    "粉花朵头纱公主",
                    "",
                    "",
                    "android.widget.Button",
                    True,
                    True,
                    task.Bounds(342, 1065, 609, 1432),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        args = {"x": 475, "y": 1248}

        self.assertIsNone(workflow._resolve_same_template_tap(args, observation))
        # 模型选中的卡片必须被保留，不能被强制改写为首张。
        self.assertEqual(args, {"x": 475, "y": 1248})

    def test_做同款点击落空时给出可点击卡片清单(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "same_template"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "试试大家都在玩的模版，已完成",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(64, 1011, 351, 1038),
                ),
                task.Node(
                    "萌萌大头照",
                    "",
                    "",
                    "android.widget.Button",
                    True,
                    True,
                    task.Bounds(64, 1065, 332, 1432),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        args = {"x": 868, "y": 1024}

        self.assertIsNone(workflow._resolve_same_template_tap(args, observation))
        self.assertEqual(args, {"x": 198, "y": 1248})

    def test_趣问元宝按四次目标推进(self):
        """趣问元宝卡片的进度是 (x/4)，目标次数不能沿用 3 次上限。"""
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.daily_ability_done = True
        workflow.progress.update({key: 3 for key in task.TASK_ORDER})
        workflow.progress["question"] = 3

        workflow._select_next()
        self.assertEqual(workflow.target, "question")
        self.assertEqual(workflow.expected_count, 4)

        workflow.progress["question"] = 4
        workflow._select_next()
        self.assertNotEqual(workflow.target, "question")

    def test_任务进度超过提问任务上限会被拒绝(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "report"
        result = workflow._parse_report(
            {
                "available_tasks": list(task.TASK_ORDER),
                "question": 5,
                "writing": 0,
                "image": 0,
                "photo_question": 0,
                "same_template": 0,
            }
        )
        self.assertFalse(result.ok)

    def test_有目标任务行时不使用顶部签到的同名入口(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "去提问",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(747, 406, 860, 459),
                ),
                task.Node(
                    "问元宝问题",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(38, 1174, 860, 1228),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        self.assertEqual(
            workflow.local_entry_action(observation),
            ("tap", {"x": 868, "y": 1201}),
        )

    def test_模型点到任务行中部时校正到右侧行动列(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "writing"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "使用写作能力",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(38, 1174, 860, 1228),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        result = workflow.dispatch("tap", {"x": 485, "y": 1200}, observation)
        self.assertTrue(result.ok)
        self.assertEqual(executor.calls, [("tap", {"x": 868, "y": 1201})])

    def test_福利层级完整时本地读取进度不请求模型(self):
        nodes = []
        rows = (
            ("问元宝问题", "问元宝任意问题累计3次，已完成3/3"),
            ("使用写作能力", "使用写作能力生成3次结果，已完成1/3"),
            ("使用P图能力", "使用P图能力生成3次结果，已完成0/3"),
            ("使用拍题能力", "使用拍题能力生成3次结果，已完成2/3"),
            ("使用推荐模板做同款", "使用推荐模板做同款3次，已完成1/3"),
        )
        for index, (title, detail) in enumerate(rows):
            bounds = task.Bounds(40, 400 + index * 150, 800, 480 + index * 150)
            nodes.extend(
                [
                    task.Node(title, "", "", "android.widget.TextView", False, True, bounds),
                    task.Node(detail, "", "", "android.widget.TextView", False, True, bounds),
                ]
            )
        observation = task.Observation(
            b"", "", "", tuple(nodes), "WebBrowserActivity", "welfare"
        )
        self.assertEqual(
            task.parse_local_welfare_progress(observation),
            {
                "available_tasks": list(task.TASK_ORDER),
                "question": 3,
                "writing": 1,
                "image": 0,
                "photo_question": 2,
                "same_template": 1,
            },
        )

    def test_旧每日问元宝行不再作为新版每日任务完成标志(self):
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "每日问元宝得积分",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(40, 400, 400, 450),
                ),
                task.Node(
                    "今日已完成",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(40, 460, 400, 500),
                ),
                task.Node(
                    "问元宝问题已完成3/3",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(40, 600, 800, 650),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        self.assertEqual(
            task.parse_local_welfare_progress(observation),
            {"available_tasks": ["question"], "question": 3},
        )

    def test_福利层级仅暴露部分进度时只返回可见计数(self):
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "问元宝问题已完成3/3",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(40, 500, 400, 550),
                ),
                task.Node(
                    "使用写作能力",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(40, 700, 800, 750),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        self.assertEqual(
            task.parse_local_welfare_progress(observation),
            {"available_tasks": ["question", "writing"], "question": 3},
        )

    def test_新版福利页零边界计数覆盖视觉误报并防止跳过写作和P图(self):
        nodes = (
            task.Node(
                "当日凌晨0点更新任务",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(40, 1000, 800, 1040),
            ),
            task.Node(
                "试试大家都在玩的模版，已完成",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(64, 48, 351, 75),
            ),
            task.Node(
                "0/3", "", "", "android.widget.TextView", False, True,
                task.Bounds(347, 48, 381, 75),
            ),
            task.Node(
                "使用写作能力生成3次结果，已完成0/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(145, 1231, 823, 1259),
            ),
            task.Node(
                "使用拍题能力生成3次结果，已完成3/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                task.Bounds(64, 1290, 900, 1428),
            ),
            task.Node(
                "使用P图能力生成3次结果，已完成0/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                task.Bounds(64, 1426, 900, 1490),
            ),
        )
        observation = task.Observation(
            b"", "", "", nodes, "WebBrowserActivity", "welfare"
        )
        self.assertEqual(
            task.parse_local_welfare_progress(observation),
            {
                "available_tasks": ["writing", "image", "photo_question", "same_template"],
                "writing": 0,
                "image": 0,
                "photo_question": 3,
                "same_template": 0,
            },
        )

        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.daily_ability_done = True
        workflow.phase = "report"
        workflow.progress.update({"writing": 3, "image": 3, "photo_question": 3})
        result = workflow.dispatch(
            "report_tasks",
            {
                "available_tasks": ["photo_question"],
                "question": 0,
                "writing": 3,
                "image": 3,
                "photo_question": 3,
                "same_template": 3,
            },
            observation,
        )
        self.assertTrue(result.ok)
        self.assertEqual(workflow.target, "writing")
        self.assertEqual(workflow.expected_count, 1)
        self.assertEqual(workflow.progress["writing"], 0)
        self.assertEqual(workflow.progress["image"], 0)
        self.assertEqual(workflow.progress["photo_question"], 3)
        self.assertEqual(workflow.progress["same_template"], 0)

    def test_趣问活动卡排除但明确计数的做同款任务纳入目录(self):
        nodes = (
            task.Node(
                "趣问元宝得积分",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(40, 700, 400, 750),
            ),
            task.Node(
                "当日凌晨0点更新任务",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(40, 1000, 800, 1040),
            ),
            task.Node(
                "使用写作能力生成3次结果，已完成0/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(40, 1100, 800, 1150),
            ),
            task.Node(
                "使用P图能力生成3次结果，已完成0/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                task.Bounds(40, 1200, 800, 1250),
            ),
            task.Node(
                "使用拍题能力生成3次结果，已完成0/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                task.Bounds(40, 1300, 800, 1350),
            ),
            task.Node(
                "试试大家都在玩的模版，已完成0/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                task.Bounds(40, 1400, 800, 1450),
            ),
        )
        observation = task.Observation(
            b"", "", "", nodes, "WebBrowserActivity", "welfare"
        )
        visual_report = {
            "available_tasks": list(task.TASK_ORDER),
            "question": 3,
            "writing": 3,
            "image": 3,
            "photo_question": 3,
            "same_template": 3,
        }

        merged = task.Workflow._merge_local_report(visual_report, observation)
        self.assertEqual(
            merged["available_tasks"],
            [*task.NEW_WELFARE_DAILY_TASKS, "same_template"],
        )
        for key in ("writing", "image", "photo_question", "same_template"):
            self.assertEqual(merged[key], 0)

        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.daily_ability_done = True
        workflow.phase = "report"
        result = workflow.dispatch("report_tasks", visual_report, observation)
        self.assertTrue(result.ok)
        self.assertEqual(workflow.skipped_tasks, {"question"})
        self.assertEqual(workflow.target, "writing")
        self.assertEqual(workflow.expected_count, 1)
        self.assertEqual(workflow.progress["writing"], 0)
        self.assertEqual(workflow.progress["image"], 0)

    def test_福利页读到做同款进度后不会再将它标记为跳过(self):
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="当日凌晨0点更新任务" enabled="true" bounds="[40,900][800,940]" />'
            '<node text="使用写作能力生成3次结果，已完成3/3" enabled="true" '
            'bounds="[40,1000][800,1050]" />'
            '<node text="使用拍题能力生成3次结果，已完成1/3" enabled="true" '
            'bounds="[40,1100][800,1150]" />'
            '<node text="使用P图能力生成3次结果，已完成3/3" enabled="true" '
            'bounds="[40,1200][800,1250]" />'
            '<node text="试试大家都在玩的模版，已完成0/3" enabled="true" '
            'bounds="[40,800][800,850]" />'
            '</hierarchy>'
        )
        observation = task.Observation(
            b"", "", "", tuple(nodes), "WebBrowserActivity", "welfare"
        )
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.daily_ability_done = True
        workflow.phase = "open_target"
        workflow.target = "image"
        workflow.expected_count = 3
        workflow.progress.update({"writing": 3, "image": 2, "photo_question": 1})
        workflow.skipped_tasks = {"question", "same_template"}

        self.assertTrue(workflow.reconcile_visible_progress(observation))
        self.assertEqual(workflow.skipped_tasks, {"question"})
        self.assertEqual(workflow.target, "photo_question")
        self.assertEqual(workflow.expected_count, 2)

    def test_P图入口边界缺失时使用任务行父区域定位右侧去P图(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "image"
        row = task.Bounds(64, 1312, 900, 1450)
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "使用P图能力", "", "", "android.widget.TextView", False, True,
                    task.Bounds(0, 0, 0, 0), row, True,
                ),
                task.Node(
                    "去P图", "", "", "android.widget.TextView", False, True,
                    task.Bounds(0, 0, 0, 0), row, True,
                ),
            ),
            "WebBrowserActivity", "welfare",
        )

        point = workflow._task_entry_point(observation)
        args = {"x": 500, "y": 1000}
        self.assertIsNotNone(point)
        self.assertEqual(point[:2], (868, 1381))
        self.assertTrue(workflow._correct_task_entry_tap(args, observation))
        self.assertEqual(args, {"x": 868, "y": 1381})

    def test_聊天页拍照按钮和相册入口依次打开图片选择器(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        executor.image_pushed = True
        inputs = []
        executor.device = SimpleNamespace(input=lambda *args: inputs.append(args))
        chat_nodes = task.parse_nodes(
            '<hierarchy>'
            '<node class="android.view.View" clickable="true" enabled="true" '
            'bounds="[34,1337][102,1438]">'
            '<node content-desc="拍照" class="android.view.View" clickable="false" '
            'enabled="true" bounds="[48,1367][89,1408]" />'
            '</node>'
            '</hierarchy>'
        )
        chat = task.Observation(
            b"", "", "", tuple(chat_nodes),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "chat",
        )
        camera_nodes = task.parse_nodes(
            '<hierarchy><node content-desc="相册入口" class="android.widget.ImageView" '
            'clickable="true" enabled="true" bounds="[184,1259][258,1333]" /></hierarchy>'
        )
        camera = task.Observation(
            b"", "", "", tuple(camera_nodes),
            "com.tencent.hunyuan.app.chat/com.tencent.hunyuan.deps.camera.ui.activity.CameraCaptureActivity",
            "photo_question",
        )
        picker_nodes = task.parse_nodes(
            '<hierarchy><node class="android.view.View" clickable="true" enabled="true" '
            'bounds="[256,538][505,787]">'
            '<node content-desc="auto-daily-test.png" class="android.view.View" '
            'clickable="false" enabled="true" bounds="[256,538][505,787]" />'
            '</node></hierarchy>'
        )
        picker = task.Observation(
            b"", "", "", tuple(picker_nodes),
            "com.tencent.hunyuan.app.chat/com.tencent.hunyuan.app.PictureSelectorSupporterActivity",
            "picker",
        )
        executor.observe = Mock(side_effect=[chat, camera, picker, chat])

        with patch("time.sleep"):
            result = executor._ensure_picker_image()

        self.assertTrue(result.ok)
        self.assertEqual(
            inputs,
            [("tap", "68", "1387"), ("tap", "221", "1296"), ("tap", "380", "662")],
        )

    def test_聊天页没有图片入口时不再盲点底部坐标(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        executor.image_pushed = True
        executor.device = SimpleNamespace(input=Mock())
        observation = task.Observation(
            b"", "", "", (),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "chat",
        )
        executor.observe = Mock(return_value=observation)

        with patch("time.sleep"):
            result = executor._ensure_picker_image()

        self.assertFalse(result.ok)
        executor.device.input.assert_not_called()

    def test_主卡按钮点击位置不依赖轮播标题和颜色(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        observation = task.Observation(
            b"\x89PNG\r\n\x1a\n",
            "",
            "",
            (
                task.Node(
                    "去体验", "", "", "android.widget.TextView", False, True,
                    task.Bounds(136, 181, 210, 213),
                ),
                task.Node(
                    "去体验", "", "", "android.widget.TextView", False, True,
                    task.Bounds(501, 799, 615, 853),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        self.assertEqual(
            executor._daily_ability_click_point({"button_visible": True}, observation),
            (558, 826),
        )

    def test_顶部AI录音笔主卡按去提问入口定位并识别可执行(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 1080
        executor.height = 1600
        voice_card = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "AI录音笔", "", "", "android.widget.TextView", False, True,
                    task.Bounds(210, 86, 330, 130),
                ),
                task.Node(
                    "去提问", "", "", "android.widget.TextView", False, True,
                    task.Bounds(870, 380, 995, 440),
                ),
            ),
            "WelfareWebActivity", "welfare",
        )

        self.assertEqual(task.daily_ability_card_status(voice_card), "去体验")
        self.assertEqual(
            executor._daily_ability_click_point(
                {"button_visible": True, "voice_card_visible": True}, voice_card
            ),
            (932, 410),
        )

    def test_顶部普通主卡按去提问入口也属于能力站(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 1080
        executor.height = 1600
        card = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "AI精讲", "", "", "android.widget.TextView", False, True,
                    task.Bounds(210, 86, 330, 130),
                ),
                task.Node(
                    "去提问", "", "", "android.widget.TextView", False, True,
                    task.Bounds(870, 380, 995, 440),
                ),
            ),
            "WelfareWebActivity", "welfare",
        )

        self.assertEqual(task.daily_ability_card_status(card), "去体验")
        self.assertEqual(
            executor._daily_ability_click_point(
                {"button_visible": True, "top_card_visible": True}, card
            ),
            (932, 410),
        )

    def test_本地主卡识别保留顶部和语音点击语义(self):
        executor = 假执行器()
        executor.width, executor.height = 1080, 1600
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "AI录音笔", "", "", "android.widget.TextView", False, True,
                    task.Bounds(237, 82, 320, 108),
                ),
                task.Node(
                    "边录边拍，图文并茂更全面", "", "",
                    "android.widget.TextView", False, True,
                    task.Bounds(207, 116, 528, 153),
                ),
                task.Node(
                    "去提问", "", "", "android.widget.TextView", False, True,
                    task.Bounds(867, 384, 982, 437),
                ),
            ),
            "WelfareWebActivity", "welfare",
        )
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "daily_ability"
        loop = task.TaskLoop(self.配置(), executor, workflow, Mock())

        action = loop._select_ability_action(observation, "")

        self.assertEqual(action.name, "open_daily_ability")
        self.assertTrue(action.args["top_card_visible"])
        self.assertTrue(action.args["voice_card_visible"])

    def test_零边界能力标题和规则不会把趣问去提问误判为能力卡(self):
        observation = task.Observation(
            b"png", "", "",
            (
                task.Node(
                    "AI精讲", "", "", "android.widget.TextView", False, True,
                    task.Bounds(0, 0, 0, 0), task.Bounds(0, 0, 1080, 236),
                ),
                task.Node(
                    "AI录音笔", "", "", "android.widget.TextView", False, True,
                    task.Bounds(0, 0, 0, 0), task.Bounds(0, 0, 1080, 236),
                ),
                task.Node(
                    "规\n则", "", "", "android.widget.TextView", False, True,
                    task.Bounds(1041, 67, 1080, 128),
                ),
                task.Node(
                    "21200", "", "", "android.widget.TextView", False, True,
                    task.Bounds(138, 217, 216, 253),
                ),
                task.Node(
                    "去提问", "", "", "android.widget.TextView", False, True,
                    task.Bounds(867, 384, 982, 437),
                ),
            ),
            "WelfareWebActivity", "welfare",
        )

        self.assertIsNone(task.daily_ability_card_status(observation))
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        with patch(
            "yuanbao_daily.executor_content.png_pixel",
            return_value=(43, 53, 57, 255),
        ):
            self.assertFalse(executor._top_daily_ability_action_visible(observation))

        scrolled_task_button = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "去体验", "", "", "android.widget.TextView", False, True,
                    task.Bounds(501, 799, 615, 853),
                ),
            ),
            "WelfareWebActivity", "welfare",
        )
        self.assertIsNone(task.daily_ability_card_status(scrolled_task_button))

    def test_今日已完成按钮可确认能力站完成(self):
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "今日已完成", "", "", "android.widget.TextView", False, True,
                    task.Bounds(830, 380, 995, 440),
                ),
            ),
            "WelfareWebActivity", "welfare",
        )
        self.assertEqual(task.daily_ability_card_status(observation), "已完成")

    def test_无障碍树空时按顶部主卡截图兜底点击(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 1080
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(
            input=lambda *args: calls.append(args),
        )
        observation = task.Observation(
            b"png", "", "", (), "WelfareWebActivity", "welfare"
        )
        executor.observe = Mock(return_value=observation)

        with patch(
            "yuanbao_daily.executor_content.png_pixel",
            return_value=(43, 53, 57, 255),
        ), patch("time.sleep"):
            result = executor._open_daily_ability(
                {"button_visible": False}, observation
            )

        self.assertTrue(result.ok)
        self.assertTrue(result.data["ability_station_clicked"])
        self.assertIn(("tap", "924", "410"), calls)

    def test_截图灰色胶囊可确认今日已完成(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 1080
        executor.height = 1600
        observation = task.Observation(
            b"png", "", "", (), "WelfareWebActivity", "welfare"
        )
        with patch(
            "yuanbao_daily.executor_content.png_pixel",
            return_value=(57, 64, 66, 255),
        ):
            self.assertTrue(
                executor._top_daily_ability_completed_from_screenshot(observation)
            )

    def test_P图后续轮次使用图片变体而拍题保持题目图(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = replace(
            self.配置(), test_image_path=Path("/tmp/测试题目.png")
        )
        executor.current_task_kind = "image"
        executor.current_task_expected_count = 2
        executor.image_pushed = False
        variant = Path("/tmp/测试题目-变体1.png")
        variant.write_bytes(b"variant")
        try:
            self.assertEqual(executor._current_test_image_path(), variant)
            executor.set_task_context("photo_question", 1)
            self.assertEqual(executor._current_test_image_path(), Path("/tmp/测试题目.png"))
        finally:
            variant.unlink(missing_ok=True)

    def test_P图同一目标重试时继续轮换图片变体(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = replace(self.配置(), test_image_path=Path("/tmp/测试题目.png"))
        executor.current_task_kind = None
        executor.current_task_expected_count = None
        executor.image_pushed = False
        executor.image_attempt_serial = 0
        variant1 = Path("/tmp/测试题目-变体1.png")
        variant2 = Path("/tmp/测试题目-变体2.png")
        variant1.write_bytes(b"variant1")
        variant2.write_bytes(b"variant2")
        try:
            executor.set_task_context("image", 2)
            self.assertEqual(executor._current_test_image_path(), variant1)
            executor.set_task_context("image", 2)
            self.assertEqual(executor._current_test_image_path(), variant2)
        finally:
            variant1.unlink(missing_ok=True)
            variant2.unlink(missing_ok=True)

    def test_只接受主轮播卡固定区域的已完成状态(self):
        main_card = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "已完成", "", "", "android.widget.TextView", False, True,
                    task.Bounds(501, 799, 615, 853),
                ),
                task.Node(
                    "已完成", "", "", "android.widget.TextView", False, True,
                    task.Bounds(0, 0, 0, 0),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )

        self.assertEqual(task.daily_ability_card_status(main_card), "已完成")

    def test_福利WebView中的能力体验浮层不会被当成已返回(self):
        overlay = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "",
                    "vip_learning_close_button.5232f815",
                    "",
                    "android.widget.Image",
                    False,
                    True,
                    task.Bounds(0, 0, 0, 0),
                    task.Bounds(23, 419, 900, 932),
                ),
                task.Node(
                    "去对话",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(0, 0, 0, 0),
                    task.Bounds(23, 419, 900, 932),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        welfare = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "去体验",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(501, 799, 615, 853),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )

        self.assertTrue(task.is_daily_ability_experience_visible(overlay))
        self.assertFalse(task.is_daily_ability_experience_visible(welfare))

        hidden_overlay = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "",
                    "vip_learning_close_button.5232f815",
                    "",
                    "android.widget.Image",
                    False,
                    True,
                    task.Bounds(0, 0, 0, 0),
                    task.Bounds(0, 28, 482, 28),
                ),
            ),
            "WebBrowserActivity",
            "welfare",
        )
        self.assertFalse(task.is_daily_ability_experience_visible(hidden_overlay))

    def test_元宝模板详情页可识别为能力体验Activity但聊天首页不能(self):
        template = task.Observation(
            b"", "", "", (),
            "com.tencent.hunyuan.app.chat/com.tencent.yb.module.creation.template.AITemplateDetailActivity",
            "app",
        )
        home = task.Observation(
            b"", "", "", (),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "app",
        )

        self.assertTrue(task.is_daily_ability_experience_activity(template))
        self.assertFalse(task.is_daily_ability_experience_activity(home))

    def test_能力阶段已落到模板详情Activity时切换到体验阶段(self):
        executor = 假执行器()
        template = task.Observation(
            b"", "", "", (),
            "com.tencent.hunyuan.app.chat/com.tencent.yb.module.creation.template.AITemplateDetailActivity",
            "app",
        )
        executor.observe = Mock(return_value=template)
        executor.prepare_daily_ability_card = Mock(side_effect=lambda value: value)
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "daily_ability"
        loop = task.TaskLoop(self.配置(), executor, workflow, Mock())

        reconciled = loop._reconcile_phase(1)

        self.assertIsNotNone(reconciled)
        self.assertEqual(workflow.phase, "daily_ability_experience")
        self.assertTrue(workflow.daily_ability_experience_opened)

    def test_体验浮层仍在时不会推进到能力完成核验(self):
        class 浮层执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(
                    True,
                    "浮层仍在当前福利 WebView",
                    {
                        "stage": "welfare",
                        "entry_evidence": {"daily_ability_experience": True},
                    },
                )

        executor = 浮层执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "daily_ability_experience"
        workflow.daily_ability_experience_opened = True
        observation = task.Observation(
            b"", "", "", (), "WebBrowserActivity", "welfare"
        )

        result = workflow.dispatch("tap", {"x": 506, "y": 1375}, observation)

        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "daily_ability_experience")

    def test_语音工具按语义定位并注入测试音频(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        executor._welfare_context = True
        executor.pending_generation = False
        executor.device = SimpleNamespace(input=Mock())
        executor._guard_generation = Mock(return_value=None)
        executor._foreground_label_covering_tap = Mock(return_value=None)
        executor.observe = Mock(
            return_value=task.Observation(
                b"",
                "",
                "",
                (
                    task.Node(
                        "按住 说话",
                        "",
                        "",
                        "android.widget.TextView",
                        False,
                        True,
                        task.Bounds(447, 1367, 566, 1408),
                    ),
                ),
                "YBHomeActivityV2",
                "chat",
            )
        )
        executor._start_test_audio = Mock(return_value=None)
        executor._finish_test_audio = Mock()

        result = executor.execute("hold_to_speak", {"duration_ms": 2000})

        self.assertTrue(result.ok)
        executor.device.input.assert_called_once_with("swipe", "506", "1387", "506", "1387", "2000")

    def test_返回首页时先关闭展开的侧边抽屉(self):
        """从福利页返回会重新打开抽屉；抽屉不关掉，首页判定永远不成立。"""
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        drawer = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "", "", "com.tencent.hunyuan.app.chat:id/cv_drawer_container",
                    "android.view.View", True, True, task.Bounds(0, 0, 560, 1600),
                ),
            ),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "app",
        )
        self.assertTrue(executor._drawer_is_open(drawer))
        executor._close_open_drawer(drawer)
        self.assertEqual(calls, [("tap", "620", "800")])

        closed = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "", "", "com.tencent.hunyuan.app.chat:id/ic_navigation_show",
                    "android.view.View", True, True, task.Bounds(0, 65, 101, 146),
                ),
            ),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "chat",
        )
        self.assertFalse(executor._drawer_is_open(closed))
        self.assertTrue(executor._is_new_chat_home(closed))

    def test_切换任务时清空上一轮的测试短语标记(self):
        """拍题等任务不填测试文本，不能继承上一轮标记导致发送被拒。"""
        executor = 假执行器()
        executor.set_prompt_variant = Mock()
        workflow = task.Workflow(self.配置(), executor)
        workflow.daily_ability_done = True
        workflow.progress.update({key: 3 for key in task.TASK_ORDER})
        workflow.progress["photo_question"] = 0
        workflow.target = "writing"
        workflow._select_next()
        executor.set_prompt_variant.assert_called_with(None)

    def test_问元宝唯一标记保留问号结尾(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = replace(self.配置(), test_prompt="What is 2 plus 2?")
        executor.prompt_variant = "question-1-runabc"
        prompt1 = executor._fixed_prompt()
        self.assertRegex(prompt1, r"^.+\?$")
        self.assertNotIn("question-", prompt1)
        self.assertIn("Answer", prompt1)
        executor.prompt_variant = "question-2-runabc"
        prompt2 = executor._fixed_prompt()
        self.assertRegex(prompt2, r"^.+\?$")
        self.assertNotEqual(prompt1, prompt2)
        executor.prompt_variant = "question-1-runabc-retry1"
        prompt_retry = executor._fixed_prompt()
        self.assertRegex(prompt_retry, r"^.+\?$")
        self.assertNotIn("question-", prompt_retry)
        self.assertRegex(prompt_retry, r"[A-Za-z ]+\?")

    def test_趣问元宝目标次数按页面口径读取(self):
        """卡片进度是 (0/3) 或 (0/4)，目标次数必须以页面为准。"""
        def 卡片观测(分母: int):
            return task.Observation(
                b"", "", "",
                (
                    task.Node(
                        "点击查看趣味内容或自主提问", "", "",
                        "android.widget.TextView", False, True,
                        task.Bounds(97, 379, 364, 406),
                    ),
                    task.Node("(", "", "", "android.widget.TextView", False, True,
                              task.Bounds(361, 379, 376, 406)),
                    task.Node("0", "", "", "android.widget.TextView", False, True,
                              task.Bounds(372, 379, 388, 406)),
                    task.Node("/", "", "", "android.widget.TextView", False, True,
                              task.Bounds(384, 379, 396, 406)),
                    task.Node(str(分母), "", "", "android.widget.TextView", False, True,
                              task.Bounds(393, 379, 406, 406)),
                    task.Node(")", "", "", "android.widget.TextView", False, True,
                              task.Bounds(405, 379, 413, 406)),
                ),
                "WebBrowserActivity", "welfare",
            )

        self.assertEqual(task.parse_question_card_target(卡片观测(3)), 3)
        self.assertEqual(task.parse_question_card_progress(卡片观测(3)), 0)
        self.assertEqual(task.parse_question_card_target(卡片观测(4)), 4)
        self.assertEqual(task.parse_question_card_progress(卡片观测(4)), 0)

        旧式任务行 = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "问元宝任意问题，已完成1/3", "", "",
                    "android.widget.TextView", False, True,
                    task.Bounds(178, 1009, 857, 1036),
                ),
            ),
            "WelfareWebActivity", "welfare",
        )
        self.assertEqual(task.parse_question_card_target(旧式任务行), 3)
        self.assertEqual(task.parse_question_card_progress(旧式任务行), 1)
        self.assertEqual(
            task.parse_local_welfare_progress(旧式任务行),
            {"available_tasks": ["question"], "question": 1},
        )

        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "report"
        workflow.daily_ability_done = True
        workflow._parse_report(
            {
                "available_tasks": ["question", "writing", "image", "photo_question"],
                "question": 0,
                "writing": 0,
                "image": 0,
                "photo_question": 0,
                "same_template": 0,
            },
            卡片观测(3),
        )
        self.assertEqual(workflow.task_targets.get("question"), 3)
        self.assertEqual(workflow._task_target("question"), 3)

    def test_趣问元宝用推荐问题卡片作为入口(self):
        """新版趣问元宝卡片：标题是零高度节点，入口是卡片里的推荐问题。"""
        executor = 假执行器()
        executor.width, executor.height = 1080, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "点击查看趣味内容或自主提问", "", "",
                    "android.widget.TextView", False, True,
                    task.Bounds(97, 379, 364, 406),
                ),
                task.Node(
                    "冬天呼气为什么会看到白雾", "", "",
                    "android.widget.Button", True, True,
                    task.Bounds(97, 433, 310, 659),
                ),
                task.Node(
                    "换一波", "", "",
                    "android.widget.Button", True, True,
                    task.Bounds(494, 676, 585, 708),
                ),
            ),
            "WebBrowserActivity", "welfare",
        )

        action = workflow.local_entry_action(observation)
        self.assertEqual(action, ("tap", {"x": 203, "y": 546}))
        # 点击推荐问题卡片即完成一次提问，不再等待聊天输入框。
        args = {"x": 203, "y": 546}
        self.assertTrue(workflow._tap_hits_question_card(args, observation))
        self.assertFalse(
            workflow._tap_hits_question_card({"x": 540, "y": 692}, observation)
        )

    def test_趣问卡片离屏时先向上滚动(self):
        executor = 假执行器()
        executor.width, executor.height = 1080, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        observation = task.Observation(
            b"", "", "",
            (task.Node(
                "问元宝任意问题，已完成 (0/3)", "", "",
                "android.widget.TextView", False, True,
                task.Bounds(165, 1320, 870, 1360),
            ),),
            "WebBrowserActivity", "welfare",
        )

        action = workflow.local_entry_action(observation)

        self.assertEqual(action[0], "swipe")
        self.assertEqual(action[1]["y1"], 576)
        self.assertEqual(action[1]["y2"], 1344)

    def test_点击趣问推荐卡后直接等待生成(self):
        executor = 假执行器()
        executor.width, executor.height = 1080, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "点击查看趣味内容或自主提问", "", "",
                    "android.widget.TextView", False, True,
                    task.Bounds(97, 379, 364, 406),
                ),
                task.Node(
                    "冬天呼气为什么会看到白雾", "", "",
                    "android.widget.Button", True, True,
                    task.Bounds(97, 433, 310, 659),
                ),
            ),
            "WebBrowserActivity", "welfare",
        )

        result = workflow.dispatch("tap", {"x": 203, "y": 546}, observation)

        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "perform")
        self.assertTrue(workflow.substate["question_card_clicked"])
        self.assertEqual(workflow.expected_tool(observation), "wait_5s")
        waited = workflow.dispatch("wait_5s", {}, observation)
        self.assertTrue(waited.ok)
        self.assertEqual(workflow.phase, "claim")

    def test_语音提交成功后不再重复按住说话(self):
        """hold_to_speak 成功后必须置位语音标志，否则体验阶段会无限循环。"""
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "daily_ability_experience"
        workflow.daily_ability_experience_opened = True
        result = task.ToolResult(True, "已长按并释放页面控件")
        result.data["stage"] = "chat"

        workflow._advance_daily_ability_experience(
            "hold_to_speak", {"duration_ms": 2500}, result
        )
        self.assertTrue(workflow.daily_ability_voice_submitted)
        # 语音提交且回到聊天页后，下一步应返回福利中心。
        self.assertEqual(
            workflow.expected_tool(task.Observation(b"", "", "", (), "", "chat")),
            "return_to_welfare",
        )
        # 语音已提交后不再强制按住说话。
        self.assertIsNone(
            workflow.daily_ability_voice_action(
                task.Observation(
                    b"", "", "",
                    (task.Node(
                        "按住 说话", "", "", "android.widget.TextView", False, True,
                        task.Bounds(447, 1367, 566, 1408),
                    ),),
                    "YBHomeActivityV2", "chat",
                )
            )
        )

    def test_能力体验阶段步数超上限时强制收尾(self):
        """体验页卡住时必须有界退出，不能把整轮步数耗在同一个页面。"""
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "daily_ability_experience"
        workflow.daily_ability_experience_steps = (
            task.DAILY_ABILITY_EXPERIENCE_STEP_LIMIT + 1
        )
        self.assertEqual(
            workflow.expected_tool(task.Observation(b"", "", "", (), "", "chat")),
            "return_to_welfare",
        )

    def test_能力体验聊天页检测到按住说话时强制长按(self):
        executor = 假执行器()
        executor.pending_generation = False
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "daily_ability_experience"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "按住 说话",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(447, 1367, 566, 1408),
                ),
                task.Node(
                    "返回福利中心",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(99, 1056, 249, 1092),
                ),
            ),
            "YBHomeActivityV2",
            "chat",
        )

        # 编排层只表达“按住说话”的意图；坐标由执行层按当前无障碍语义定位，
        # 并在长按期间注入短测试语音。
        self.assertEqual(
            workflow.daily_ability_voice_action(observation),
            ("hold_to_speak", {"duration_ms": 2500}),
        )
        workflow.daily_ability_voice_submitted = True
        self.assertIsNone(workflow.daily_ability_voice_action(observation))

    def test_能力站入口允许导航工具处理页面(self):
        """能力站阶段不能盲点其它卡，但页面变化时应允许先滑动/返回。"""
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "daily_ability"
        welfare = task.Observation(
            b"", "", "", (), "WebBrowserActivity", "welfare"
        )
        swipe = {"x1": 700, "y1": 750, "x2": 150, "y2": 750, "duration_ms": 400}
        result = workflow.dispatch("swipe", swipe, welfare)
        self.assertTrue(result.ok)
        self.assertEqual(executor.calls, [("swipe", swipe)])
        self.assertEqual(
            task.DAILY_ABILITY_TOOLS,
            frozenset({"open_daily_ability", "continue_daily_ability"}),
        )

    def test_福利页已有体验浮层时允许模型接管且不重复点击主卡(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "daily_ability"
        welfare = task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare")

        result = workflow.dispatch(
            "continue_daily_ability",
            {"experience_visible": True},
            welfare,
        )

        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "daily_ability_experience")
        self.assertEqual(workflow.daily_ability_click_attempts, 1)
        self.assertFalse(workflow.daily_ability_experience_opened)
        self.assertEqual(executor.calls, [])

    def test_体验浮层行动按钮按当前无障碍边界校正坐标(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "daily_ability_experience"
        overlay = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "去对话", "", "", "android.widget.TextView", False, True,
                    task.Bounds(270, 1327, 742, 1423),
                    task.Bounds(200, 800, 800, 1490),
                ),
                task.Node(
                    "", "", "", "android.view.View", True, True,
                    task.Bounds(200, 800, 800, 1490),
                ),
            ),
            "WebBrowserActivity", "welfare",
        )

        result = workflow.dispatch("tap", {"x": 475, "y": 1248}, overlay)

        self.assertTrue(result.ok)
        self.assertEqual(
            executor.calls,
            [("tap", {"x": 506, "y": 1375})],
        )
        self.assertEqual(workflow.phase, "daily_ability_experience")

    def test_能力站核验卡住时恢复动作不被阶段白名单拦截(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "verify_daily_ability"
        workflow.recovering = True
        workflow.recover_phase = "verify_daily_ability"
        observation = task.Observation(
            b"", "", "", (), "WebBrowserActivity", "welfare"
        )

        result = workflow.dispatch("tap", {"x": 626, "y": 769}, observation)

        self.assertTrue(result.ok)
        self.assertEqual(executor.calls, [("tap", {"x": 626, "y": 769})])
        self.assertFalse(workflow.recovering)
        self.assertEqual(workflow.phase, "verify_daily_ability")

    def test_体验浮层点击不提升到大父容器中心(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        executor._welfare_context = True
        executor.pending_generation = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        executor._guard_generation = Mock(return_value=None)
        executor._foreground_label_covering_tap = Mock(return_value=None)
        executor._resolve_tap_point = Mock(return_value=(500, 1100))
        executor._entry_evidence = Mock(return_value={})
        executor._observe_after_entry_tap = Mock(
            side_effect=AssertionError("不应走福利任务入口路由")
        )
        overlay = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "去对话", "", "", "android.widget.TextView", False, True,
                    task.Bounds(270, 1327, 742, 1423),
                    task.Bounds(200, 800, 800, 1490),
                ),
                task.Node(
                    "", "", "", "android.view.View", True, True,
                    task.Bounds(200, 800, 800, 1490),
                ),
            ),
            "WebBrowserActivity", "welfare",
        )
        template = task.Observation(
            b"", "", "", (), "AITemplateDetailActivity", "app"
        )
        executor.observe = Mock(side_effect=[overlay, template])
        executor.prepare_daily_ability_experience_navigation()

        with patch("time.sleep"):
            result = executor.execute("tap", {"x": 506, "y": 1375})

        self.assertTrue(result.ok)
        self.assertEqual(calls, [("tap", "506", "1375")])
        executor._resolve_tap_point.assert_not_called()

    def test_福利WebView内体验浮层点击不等待任务入口离页(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        executor._welfare_context = True
        executor.device = SimpleNamespace(input=Mock())
        executor._guard_generation = Mock(return_value=None)
        executor._resolve_tap_point = Mock(return_value=(500, 1400))
        executor._entry_evidence = Mock(return_value={})
        executor._observe_after_entry_tap = Mock(
            side_effect=AssertionError("体验浮层点击不应等待任务入口路由")
        )
        welfare = task.Observation(
            b"", "", "", (), "WebBrowserActivity", "welfare"
        )
        executor.observe = Mock(side_effect=[welfare, welfare])
        executor.prepare_daily_ability_experience_navigation()

        with patch("time.sleep"):
            result = executor.execute("tap", {"x": 500, "y": 1400})

        self.assertTrue(result.ok)
        self.assertEqual(result.data["stage"], "welfare")
        executor._observe_after_entry_tap.assert_not_called()

    def test_体验页面长按会释放并强制等待结果(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        executor.pending_generation = False
        executor.device = SimpleNamespace(input=Mock())
        executor._guard_generation = Mock(return_value=None)
        executor.observe = Mock(
            side_effect=[
                task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare"),
                task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare"),
            ]
        )
        executor._foreground_label_covering_tap = Mock(return_value=None)

        with patch("time.sleep"):
            result = executor.execute(
                "long_press", {"x": 506, "y": 1375, "duration_ms": 2500}
            )

        self.assertTrue(result.ok)
        self.assertEqual(
            executor.device.input.call_args.args,
            ("swipe", "506", "1375", "506", "1375", "2500"),
        )
        self.assertTrue(executor.pending_generation)

        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "daily_ability_experience"
        self.assertEqual(
            workflow.expected_tool(task.Observation(b"", "", "", (), "", "welfare")),
            "wait_5s",
        )

    def test_能力语音完成后本地返回福利中心(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "daily_ability_experience"
        workflow.daily_ability_voice_submitted = True

        self.assertEqual(
            workflow.expected_tool(
                task.Observation(b"", "", "", (), "YBHomeActivityV2", "chat")
            ),
            "return_to_welfare",
        )

    def test_离屏零边界计数不会串到其它任务(self):
        nodes = [
            task.Node(
                "问元宝问题",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(40, 500, 400, 545),
            ),
            task.Node(
                "问元宝任意问题累计3次，已完成3/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(40, 550, 800, 580),
            ),
            task.Node(
                "使用写作能力",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(40, 700, 400, 745),
            ),
            task.Node(
                "使用写作能力生成3次结果，已完成3/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(40, 750, 800, 780),
            ),
        ]
        for title, detail in (
            ("使用P图能力", "使用P图能力生成3次结果，已完成3/3"),
            ("使用拍题能力", "使用拍题能力生成3次结果，已完成0/3"),
            ("使用推荐模板做同款", "使用推荐模板做同款累计3次，已完成0/3"),
        ):
            nodes.extend(
                [
                    task.Node(
                        title,
                        "",
                        "",
                        "android.widget.TextView",
                        False,
                        True,
                        task.Bounds(0, 0, 0, 0),
                    ),
                    task.Node(
                        detail,
                        "",
                        "",
                        "android.widget.TextView",
                        False,
                        True,
                        task.Bounds(0, 0, 0, 0),
                    ),
                ]
            )
        observation = task.Observation(
            b"", "", "", tuple(nodes), "WebBrowserActivity", "welfare"
        )
        self.assertEqual(
            task.parse_local_welfare_progress(observation),
            {
                "available_tasks": list(task.TASK_ORDER),
                "question": 3,
                "writing": 3,
                "image": 3,
                "photo_question": 0,
                "same_template": 0,
            },
        )

    def test_新版整页父容器不会把写作计数串给拍题和P图(self):
        page_bounds = task.Bounds(23, 419, 900, 1490)
        nodes = (
            task.Node(
                "使用写作能力",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                page_bounds,
            ),
            task.Node(
                "使用写作能力生成3次结果，已完成3/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                page_bounds,
            ),
            task.Node(
                "使用拍题能力",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                page_bounds,
            ),
            task.Node(
                "使用拍题能力生成3次结果，已完成0/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                page_bounds,
            ),
            task.Node(
                "使用P图能力",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                page_bounds,
            ),
            task.Node(
                "使用P图能力生成3次结果，已完成0/3",
                "",
                "",
                "android.widget.TextView",
                False,
                True,
                task.Bounds(0, 0, 0, 0),
                page_bounds,
            ),
        )
        observation = task.Observation(
            b"", "", "", nodes, "WebBrowserActivity", "welfare"
        )

        self.assertEqual(
            task.parse_local_welfare_progress(observation),
            {
                "available_tasks": ["writing", "image", "photo_question"],
                "writing": 3,
                "image": 0,
                "photo_question": 0,
            },
        )

    def test_福利页可见进度超过已保存进度时同步并跳过已完成任务(self):
        with tempfile.TemporaryDirectory() as directory:
            config = replace(self.配置(), state_path=Path(directory) / "state.json")
            executor = 假执行器()
            executor.width, executor.height = 900, 1600
            workflow = task.Workflow(config, executor)
            workflow.daily_ability_done = True
            workflow.progress.update(
                {
                    "question": 4,
                    "writing": 0,
                    "image": 0,
                    "photo_question": 0,
                    "same_template": 0,
                }
            )
            workflow.phase = "open_target"
            workflow.target = "writing"
            workflow.expected_count = 1
            observation = task.Observation(
                b"",
                "",
                "",
                (
                    task.Node(
                        "使用写作能力生成3次结果，已完成3/3",
                        "",
                        "",
                        "android.widget.TextView",
                        False,
                        True,
                        task.Bounds(40, 500, 400, 550),
                    ),
                    task.Node(
                        "使用拍题能力生成3次结果，已完成0/3",
                        "",
                        "",
                        "android.widget.TextView",
                        False,
                        True,
                        task.Bounds(40, 600, 400, 650),
                    ),
                    task.Node(
                        "使用P图能力生成3次结果，已完成0/3",
                        "",
                        "",
                        "android.widget.TextView",
                        False,
                        True,
                        task.Bounds(40, 700, 400, 750),
                    ),
                    task.Node(
                        "试试大家都在玩的模版，已完成0/3",
                        "",
                        "",
                        "android.widget.TextView",
                        False,
                        True,
                        task.Bounds(40, 800, 400, 850),
                    ),
                    task.Node(
                        "使用写作能力",
                        "",
                        "",
                        "android.widget.TextView",
                        False,
                        True,
                        task.Bounds(119, 1505, 735, 1544),
                    ),
                    task.Node(
                        "去写作",
                        "",
                        "",
                        "android.widget.TextView",
                        False,
                        True,
                        task.Bounds(747, 1513, 860, 1567),
                    ),
                ),
                "WebBrowserActivity",
                "welfare",
            )

            self.assertTrue(workflow.reconcile_visible_progress(observation))
            self.assertEqual(workflow.progress["writing"], 3)
            self.assertEqual(workflow.target, "image")
            self.assertEqual(workflow.expected_count, 1)
            saved = task.read_daily_state(config.state_path)
            self.assertEqual(saved["task_progress"]["writing"], 3)

    def test_新版每日目录报告后福利空树沿用写作入口坐标(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.daily_ability_done = True
        workflow.phase = "report"
        nodes = [
            # 顶部活动卡的“去提问”不是新版每日任务，目录首项应为写作。
            task.Node(
                "去提问", "", "", "android.widget.TextView", False, True,
                task.Bounds(747, 406, 860, 459),
            ),
            task.Node(
                "当日凌晨0点更新任务", "", "", "android.widget.TextView", False, True,
                task.Bounds(40, 900, 800, 940),
            ),
            task.Node(
                "使用写作能力生成3次结果，已完成0/3", "", "", "android.widget.TextView", False, True,
                task.Bounds(119, 1029, 241, 1068),
            ),
            task.Node(
                "去写作", "", "", "android.widget.TextView", False, True,
                task.Bounds(747, 1037, 860, 1091),
            ),
            task.Node(
                "使用拍题能力生成3次结果，已完成0/3", "", "", "android.widget.TextView", False, True,
                task.Bounds(119, 1174, 735, 1228),
            ),
            task.Node(
                "使用P图能力生成3次结果，已完成0/3", "", "", "android.widget.TextView", False, True,
                task.Bounds(119, 1320, 735, 1374),
            ),
        ]
        stable = task.Observation(b"stable", "", "", tuple(nodes), "WebBrowserActivity", "welfare")
        result = workflow.dispatch(
            "report_tasks",
            {
                "question": 0,
                "writing": 0,
                "image": 0,
                "photo_question": 0,
                "same_template": 0,
            },
            stable,
        )
        self.assertTrue(result.ok)
        self.assertEqual(workflow.target, "writing")
        # 福利页层级暂空时没有可靠语义，入口改由视觉模型按截图定位，
        # 不再复用上一轮缓存的坐标。
        self.assertIsNone(
            workflow.local_entry_action(
                task.Observation(b"same", "", "", (), "WebBrowserActivity", "welfare")
            ),
        )

    def test_任务返回福利中心后先报告页面计数再推进(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.daily_ability_done = True
        workflow.progress["question"] = 4
        workflow.progress["writing"] = 0
        workflow.progress["image"] = 0
        workflow.progress["photo_question"] = 0
        workflow.progress["same_template"] = 0
        workflow.target = "writing"
        workflow.expected_count = 1
        workflow.phase = "return"
        result = workflow.dispatch(
            "return_to_welfare",
            {},
            task.Observation(b"", "", "", (), "", "app"),
        )
        self.assertTrue(result.ok)
        self.assertEqual(workflow.progress["writing"], 0)
        self.assertEqual(workflow.phase, "report")
        self.assertEqual(workflow.target, "writing")
        self.assertEqual(workflow.expected_count, 1)

    def test_做同款必须先点福利入口再点推荐模板(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "same_template"
        welfare_button = task.Node(
            "做同款", "", "", "android.widget.Button", True, True, task.Bounds(620, 700, 718, 750)
        )
        recommendation_button = task.Node(
            "+ 做同款", "", "", "android.widget.Button", True, True, task.Bounds(268, 1110, 350, 1160)
        )
        welfare = task.Observation(b"", "", "", (welfare_button,), "", "welfare")
        recommendation = task.Observation(
            b"", "", "", (recommendation_button,), "", "app"
        )
        result = workflow.dispatch("tap", {"x": 670, "y": 725}, welfare)
        self.assertTrue(result.ok)
        self.assertEqual(workflow.substate, {"entry_clicked": True})
        result = workflow.dispatch("send_message", {}, recommendation)
        self.assertFalse(result.ok)
        result = workflow.dispatch("tap", {"x": 310, "y": 1135}, recommendation)
        self.assertTrue(result.ok)
        self.assertEqual(workflow.substate["template_clicked"], True)
        # 模板详情页已经填好模板提示词和参考图，必须原样提交；
        # 改写输入框会丢掉模板信息，福利页的“做同款 x/3”不会计数。
        result = workflow.dispatch("send_message", {}, recommendation)
        self.assertTrue(result.ok)
        result = workflow.dispatch("wait_5s", {}, recommendation)
        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "claim")

    def test_重复任务入口在同一运行中复用且保留语义校验(self):
        executor = 假执行器()
        executor.width, executor.height = 750, 1333
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        workflow.expected_count = 1
        entry = task.Node(
            "去提问", "", "", "android.widget.Button", True, True, task.Bounds(560, 700, 720, 780)
        )
        observation = task.Observation(b"", "", "", (entry,), "", "welfare")

        self.assertTrue(workflow.dispatch("tap", {"x": 640, "y": 740}, observation).ok)
        workflow.phase = "open_target"
        cached = workflow.local_entry_action(observation)
        self.assertEqual(cached, ("tap", {"x": 640, "y": 740}))

        unrelated = task.Node(
            "去写作", "", "", "android.widget.Button", True, True, task.Bounds(560, 700, 720, 780)
        )
        self.assertIsNone(
            workflow.local_entry_action(task.Observation(b"", "", "", (unrelated,), "", "welfare"))
        )

    def test_任务行右侧行动按钮比例按当前布局校正(self):
        """行动列比例必须落在实测按钮区间内，否则点击会落到卡片留白。"""
        executor = 假执行器()
        executor.width, executor.height = 1080, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "writing"
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "使用写作能力", "", "", "android.widget.TextView", False, True,
                    task.Bounds(178, 600, 324, 639),
                ),
                task.Node(
                    "已完成", "", "", "android.widget.TextView", False, True,
                    task.Bounds(867, 609, 982, 663),
                ),
            ),
            "WebBrowserActivity", "welfare",
        )

        point = workflow._task_entry_point(observation)
        self.assertIsNotNone(point)
        x, y, _ = point
        # 没有暴露行动文案时，回退坐标必须落在实测行动按钮区间 [867,982] 内。
        self.assertTrue(867 <= x <= 982, f"行动列回退坐标越界：{x}")
        self.assertTrue(600 <= y <= 663, f"行动列回退纵坐标越界：{y}")

    def test_福利入口优先选择右侧行动按钮而不是任务标题(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        title = task.Node(
            "问元宝问题", "", "", "android.widget.TextView", False, True,
            task.Bounds(119, 1029, 241, 1068),
        )
        action = task.Node(
            "去提问", "", "", "android.widget.TextView", False, True,
            task.Bounds(747, 1037, 860, 1091),
        )
        observation = task.Observation(b"", "", "", (title, action), "WebBrowserActivity", "welfare")
        self.assertEqual(workflow.local_entry_action(observation), ("tap", {"x": 803, "y": 1064}))

    def test_做同款模板按钮按当前层级定位(self):
        executor = 假执行器()
        executor.width, executor.height = 750, 1333
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "same_template"
        workflow.substate = {"entry_clicked": True}
        card = task.Node(
            "做同款", "", "", "android.widget.Button", True, True, task.Bounds(24, 950, 443, 1250)
        )
        observation = task.Observation(b"", "", "", (card,), "", "app")
        self.assertTrue(workflow.dispatch("tap", {"x": 200, "y": 1100}, observation).ok)
        workflow.phase = "perform"
        workflow.substate = {"entry_clicked": True}
        self.assertEqual(
            workflow.local_entry_action(observation), ("tap", {"x": 233, "y": 1100})
        )
        workflow.substate = {"entry_clicked": True}
        welfare = task.Observation(b"", "", "", (), "", "welfare")
        self.assertIsNone(workflow.local_entry_action(welfare))

    def test_做同款模板误点图片时回退到可见按钮文字(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "same_template"
        workflow.substate = {"entry_clicked": True}
        recommendation_button = task.Node(
            "做同款", "", "", "android.widget.TextView", False, True, task.Bounds(509, 1282, 554, 1303)
        )
        recommendation = task.Observation(b"", "", "", (recommendation_button,), "", "app")
        result = workflow.dispatch("tap", {"x": 100, "y": 500}, recommendation)
        self.assertTrue(result.ok)
        self.assertEqual(executor.calls, [("tap", {"x": 531, "y": 1292})])
        self.assertTrue(workflow.substate["template_clicked"])

    def test_做同款模板首次无文字时允许推荐卡片点击(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "same_template"
        workflow.substate = {"entry_clicked": True}
        card = task.Node(
            "", "", "", "android.view.View", True, True, task.Bounds(24, 950, 443, 1548)
        )
        recommendation = task.Observation(b"", "", "", (card,), "", "app")
        result = workflow.dispatch("tap", {"x": 200, "y": 1200}, recommendation)
        self.assertTrue(result.ok)
        self.assertEqual(executor.calls, [("tap", {"x": 200, "y": 1200})])
        self.assertTrue(workflow.substate["template_clicked"])

    def test_做同款模板坐标无效时回退首张大卡片(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "same_template"
        workflow.substate = {"entry_clicked": True}
        first_card = task.Node(
            "", "", "", "android.view.View", True, True, task.Bounds(24, 950, 443, 1548)
        )
        second_card = task.Node(
            "", "", "", "android.view.View", True, True, task.Bounds(457, 950, 876, 1548)
        )
        recommendation = task.Observation(
            b"", "", "", (second_card, first_card), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "app"
        )
        result = workflow.dispatch("tap", {"x": 10, "y": 200}, recommendation)
        self.assertTrue(result.ok)
        self.assertEqual(executor.calls, [("tap", {"x": 233, "y": 1249})])
        self.assertTrue(workflow.substate["template_clicked"])

    def test_做同款创建首页层级为空时按屏幕比例回退(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.width = 900
        workflow.height = 1600
        observation = task.Observation(
            b"",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "welfare",
        )
        self.assertEqual(workflow._template_card_fallback(observation), (234, 1248))

    def test_福利WebView空层级允许视觉点击做同款入口(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "same_template"
        observation = task.Observation(
            b"png",
            "",
            "",
            (),
            "com.tencent.yuanbao.WebBrowserActivity",
            "welfare",
        )
        result = workflow.dispatch("tap", {"x": 620, "y": 980}, observation)
        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "perform")
        self.assertTrue(workflow.substate["entry_clicked"])

    def test_任务入口点击后仍在福利中心不会推进本地子步骤(self):
        class 停留执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(True, "点击已发送", {"stage": "welfare"})

        executor = 停留执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        observation = task.Observation(b"png", "", "", (), "WebBrowserActivity", "welfare")
        result = workflow.dispatch("tap", {"x": 805, "y": 1065}, observation)
        self.assertFalse(result.ok)
        self.assertEqual(workflow.phase, "open_target")
        self.assertEqual(workflow.substate, {})

    def test_任务入口残留聊天阶段但无输入证据不会推进(self):
        class 残留执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(
                    True,
                    "点击完成",
                    {
                        "stage": "chat",
                        "activity": "WebBrowserActivity",
                        "entry_evidence": {
                            "stage": "chat",
                            "activity": "WebBrowserActivity",
                            "input": False,
                        },
                    },
                )

        workflow = task.Workflow(self.配置(), 残留执行器())
        workflow.phase = "open_target"
        workflow.target = "question"
        result = workflow.dispatch(
            "tap",
            {"x": 450, "y": 1100},
            task.Observation(b"png", "", "", (), "WebBrowserActivity", "welfare"),
        )
        self.assertFalse(result.ok)
        self.assertEqual(workflow.phase, "open_target")

    def test_任务入口进入聊天页时不自动点击返回福利中心(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        executor.pending_generation = False
        executor._welfare_context = True
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        welfare = task.Observation(
            b"welfare",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "welfare",
        )
        chat_nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="返回福利中心" enabled="true" bounds="[99,100][249,136]" />'
            '<node resource-id="edConversationInput" text="" enabled="true" '
            'bounds="[100,1293][835,1380]" />'
            '</hierarchy>'
        )
        chat = task.Observation(
            b"chat",
            "",
            "",
            tuple(chat_nodes),
            "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
            "chat",
        )
        executor.observe = Mock(side_effect=[welfare, chat])
        executor._observe_after_entry_tap = Mock(return_value=chat)
        with patch("time.sleep"):
            result = executor.execute("tap", {"x": 450, "y": 1100})
        self.assertTrue(result.ok)
        self.assertEqual(result.data["stage"], "chat")
        self.assertEqual(calls, [("tap", "450", "1100")])
        self.assertFalse(executor._welfare_context)

    def test_任务入口有当前输入证据才推进(self):
        class 真实目标执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(
                    True,
                    "点击完成",
                    {
                        "stage": "chat",
                        "activity": "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
                        "entry_evidence": {
                            "stage": "chat",
                            "activity": "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
                            "input": True,
                        },
                    },
                )

        workflow = task.Workflow(self.配置(), 真实目标执行器())
        workflow.phase = "open_target"
        workflow.target = "question"
        result = workflow.dispatch(
            "tap",
            {"x": 450, "y": 1100},
            task.Observation(b"png", "", "", (), "WebBrowserActivity", "welfare"),
        )
        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "perform")

    def test_空树福利页不再使用固定行坐标盲点(self):
        # 福利页改版后任务行整体下移：旧 (806,1064) 已变成“已完成”非入口行。
        # 空树福利页必须回退到视觉模型按截图定位，不得盲点。
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        observation = task.Observation(
            b"png", "", "", (),
            "com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "welfare",
        )
        self.assertIsNone(workflow.local_entry_action(observation))

    def test_失败报告包含时间状态和堆栈且隐藏密钥(self):
        config = self.配置()
        config = replace(config, api_key="secret-test-key")
        error = task.RetryLimitExceeded(
            "连续 3 次工具/状态失败",
            phase="open_target",
            target="question",
            step=9,
            failures=3,
            recent_action={"tool": "tap", "arguments": {"x": 803, "y": 1064}},
            observation=task.Observation(b"", "", "当前页面", (), "WebBrowserActivity", "welfare"),
        )
        report = task.build_failure_report(config, error)
        self.assertIn("报错时间", report)
        self.assertIn("错误类型：RetryLimitExceeded", report)
        self.assertIn("失败阶段：open_target", report)
        self.assertIn("当前任务：question", report)
        self.assertIn("完整 Python 堆栈", report)
        self.assertNotIn("secret-test-key", report)

    def test_失败报告可以复制到剪贴板(self):
        class 假窗口:
            def __init__(self):
                self.contents = None
                self.updated = False

            def clipboard_clear(self):
                self.contents = ""

            def clipboard_append(self, value):
                self.contents += value

            def update(self):
                self.updated = True

        window = 假窗口()
        copy_failure_report_to_clipboard(window, "脱敏失败报告")
        self.assertEqual(window.contents, "脱敏失败报告")
        self.assertTrue(window.updated)

    def test_同款入口滚动后继续交给视觉模型定位(self):
        executor = 假执行器()
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "same_template"
        observation = task.Observation(
            b"png",
            "",
            "",
            (),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "welfare",
        )
        self.assertEqual(
            workflow.local_entry_action(observation),
            (
                "swipe",
                {
                    "x1": 450,
                    "y1": 608,
                    "x2": 450,
                    "y2": 1344,
                    "duration_ms": 500,
                },
            ),
        )
        self.assertIsNone(workflow.local_entry_action(observation))

    def test_奖励遮罩无障碍为空时用绿色像素探针收下(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        observation = task.Observation(b"png", "", "", (), "WebBrowserActivity", "welfare")
        with patch("yuanbao_daily.executor_exchange.png_pixel", return_value=(30, 220, 126, 255)):
            with patch("time.sleep"):
                self.assertTrue(executor._dismiss_reward_popup(observation))
        self.assertEqual(calls, [("tap", "450", "1136")])

    def test_福利奖励像素探针允许底层任务节点仍在树中(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        observation = task.Observation(
            b"png",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy><node text="使用拍题能力" enabled="true" '
                    'bounds="[40,1200][300,1250]" /></hierarchy>'
                )
            ),
            "WebBrowserActivity",
            "welfare",
        )
        with patch("yuanbao_daily.executor_exchange.png_pixel", return_value=(0, 253, 131, 255)) as pixel:
            with patch("time.sleep"):
                self.assertTrue(executor._dismiss_reward_popup(observation))

        self.assertEqual(
            [args for args, _ in pixel.call_args_list],
            [(b"png", 450, 1136), (b"png", 450, 976)],
        )
        self.assertEqual(calls, [("tap", "450", "1136")])

    def test_生成页奖励遮罩无障碍为空时也用绿色像素探针收下(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        observation = task.Observation(
            b"png", "", "", (),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "app",
        )
        with patch("yuanbao_daily.executor_exchange.png_pixel", return_value=(30, 220, 126, 255)):
            with patch("time.sleep"):
                self.assertTrue(executor._dismiss_reward_popup(observation))
        self.assertEqual(calls, [("tap", "450", "1136")])

    def test_恭喜获得积分遮罩优先点击底部关闭按钮(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        observation = task.Observation(b"png", "", "", (), "WelfareWebActivity", "welfare")

        def pixel(_image, x, y):
            if (x, y) == (540, 976):
                return (0, 253, 131, 255)
            if (x, y) == (540, 1136):
                return (255, 255, 255, 255)
            return (9, 10, 10, 255)

        with patch("yuanbao_daily.executor_exchange.png_pixel", side_effect=pixel):
            with patch("time.sleep"):
                self.assertTrue(executor._dismiss_reward_popup(observation))
        self.assertEqual(calls, [("tap", "540", "1136")])

    def test_奖励像素探针不点击大尺寸模板卡片(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        observation = task.Observation(
            b"png", "", "",
            (
                task.Node(
                    "", "", "", "android.view.View", True, True,
                    task.Bounds(360, 760, 730, 1160),
                ),
            ),
            "WelfareWebActivity",
            "welfare",
        )
        with patch("yuanbao_daily.executor_exchange.png_pixel", return_value=(255, 255, 255, 255)):
            with patch("time.sleep"):
                self.assertFalse(executor._dismiss_reward_popup(observation))
        self.assertEqual(calls, [])

    def test_奖励遮罩同阶段最多抢占两次(self):
        executor = 假执行器()
        executor._dismiss_reward_popup = Mock(return_value=True)
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "verify_daily_ability"
        workflow.substate["reward_dismissals"] = task.REWARD_DISMISS_LIMIT_PER_PHASE
        observation = task.Observation(
            b"png", "", "", (), "WebBrowserActivity", "welfare"
        )

        result = workflow._dismiss_reward_if_needed(
            "verify_daily_ability", observation
        )

        self.assertIsNone(result)
        executor._dismiss_reward_popup.assert_not_called()

    def test_任务入口前先收下延迟奖励且不误执行原点击(self):
        executor = 假执行器()
        executor._dismiss_reward_popup = Mock(return_value=True)
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "photo_question"
        workflow.expected_count = 1
        observation = task.Observation(
            b"png", "", "", (), "WebBrowserActivity", "welfare"
        )

        result = workflow.dispatch("tap", {"x": 866, "y": 1387}, observation)

        self.assertTrue(result.ok)
        self.assertTrue(result.data["reward_dismissed"])
        self.assertIn("业务动作未执行", result.message)
        self.assertEqual(workflow.phase, "open_target")
        self.assertEqual(executor.calls, [])

    def test_积分不足时安全跳过兑换仍可完成(self):
        executor = 假执行器()
        executor.reward_use_confirmed = False
        executor.reward_unavailable = True
        workflow = task.Workflow(self.配置(), executor)
        workflow.daily_ability_done = True
        workflow.daily_ability_evidence = task.DAILY_ABILITY_RULE_NAME
        workflow.progress = {
            key: task.TASK_TARGET_COUNTS[key] for key in task.TASK_ORDER
        }
        workflow.phase = "complete"
        result = workflow.dispatch("complete_task", {}, task.Observation(b"", "", "", (), "", "ours"))
        self.assertTrue(result.ok)
        self.assertTrue(workflow.finished)

    def test_旧版能力站点击证据不能满足完成断言(self):
        executor = 假执行器()
        executor.reward_unavailable = True
        workflow = task.Workflow(self.配置(), executor)
        workflow.daily_ability_done = True
        workflow.daily_ability_evidence = "purple_high_value_card"
        workflow.progress = {
            key: task.TASK_TARGET_COUNTS[key] for key in task.TASK_ORDER
        }
        workflow.phase = "complete"

        result = workflow.dispatch(
            "complete_task", {}, task.Observation(b"", "", "", (), "", "ours")
        )

        self.assertFalse(result.ok)
        self.assertIn("页面状态确认‘已完成’", result.message)
        self.assertFalse(workflow.finished)

    def test_视觉操作员提示词包含固定主卡及做同款规则(self):
        prompt_path = task.ROOT / "prompts" / "每日任务提示词.md"
        prompt = task.load_prompt(prompt_path)

        self.assertIn("只点击主卡固定位置显示的“去体验”", prompt)
        self.assertIn("如果福利页还显示“做同款”任务", prompt)
        self.assertIn("新版聊天首页和旧版“我们”页都是有效落点", prompt)
        self.assertNotIn("五项任务", prompt)
        self.assertIn("`same_template`：", prompt)

    def test_兑换积分和三天卡价格读取(self):
        config = self.配置()
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        product = task.Node(
            "QQ超级会员3天卡", "", "", "android.widget.TextView", False, True, task.Bounds(380, 300, 720, 700)
        )
        points = task.Node("15000", "", "", "android.widget.TextView", False, True, task.Bounds(610, 70, 700, 110))
        cost = task.Node("30000积分", "", "", "android.widget.TextView", False, True, task.Bounds(500, 720, 620, 760))
        observation = task.Observation(b"", "", "", (points, product, cost), "", "exchange")
        self.assertEqual(executor._read_exchange_points(observation), 15000)
        self.assertEqual(executor._read_product_cost(observation, product), 30000)

    def test_新版兑换页顶部积分位于标题栏下方仍可读取(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        points = task.Node(
            "35500", "", "", "android.widget.TextView", False, True, task.Bounds(190, 128, 251, 153)
        )
        label = task.Node(
            "我的积分：", "", "", "android.widget.TextView", False, True, task.Bounds(89, 126, 192, 153)
        )
        product_price = task.Node(
            "12000", "", "", "android.widget.TextView", False, True, task.Bounds(216, 183, 275, 210)
        )
        another_product_price = task.Node(
            "5500", "", "", "android.widget.TextView", False, True, task.Bounds(100, 183, 159, 210)
        )
        observation = task.Observation(
            b"", "", "", (label, points, product_price, another_product_price), "", "exchange"
        )
        self.assertEqual(executor._read_exchange_points(observation), 35500)

    def test_兑换页积分标题和余额都为零边界时按节点顺序读取(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        full_page = task.Bounds(0, 0, 1080, 1519)
        label = task.Node(
            "我的积分：", "", "", "android.widget.TextView", False, True,
            task.Bounds(0, 0, 0, 0), full_page,
        )
        points = task.Node(
            "23700", "", "", "android.widget.TextView", False, True,
            task.Bounds(0, 0, 0, 0), full_page,
        )
        mall = task.Node(
            "兑换商城", "", "", "android.widget.TextView", False, True,
            task.Bounds(0, 0, 0, 0), full_page,
        )
        product = task.Node(
            "喜马拉雅会员1天卡", "", "", "android.widget.TextView", False, True,
            task.Bounds(0, 0, 0, 0), full_page,
        )
        observation = task.Observation(
            b"", "", "", (label, points, mall, product),
            "WelfareWebActivity", "app",
        )
        self.assertEqual(executor._read_exchange_points(observation), 23700)

    def test_卡住恢复跳过阶段白名单(self):
        # open_exchange 入口本身由 VLMM 依据截图点击，不能再被本地白名单锁死。
        class 商城执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(True, "已进入兑换商城", {"stage": "exchange"})

        executor = 商城执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_exchange"
        workflow.target = None
        observation = task.Observation(b"", "", "", (), "", "welfare")
        result = workflow.dispatch("tap", {"x": 50, "y": 30}, observation)
        self.assertTrue(result.ok)
        self.assertTrue(workflow.substate["entry_clicked"])
        self.assertEqual(executor.calls, [("tap", {"x": 50, "y": 30})])

    def test_兑换阶段本地误读低积分时回退到已验证读数(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = self.配置()
        executor.width, executor.height = 1080, 1600
        executor.reward_card_name = "QQ超级会员3天卡"
        executor.visual_exchange_points = 40700
        executor.visual_exchange_cost = 30000
        executor.visual_exchange_points_verified = True
        executor.reward_unavailable = False
        executor.exchange_confirmed = False
        executor._recover_exchange_state = Mock(return_value=None)
        executor._has_exchange_success = Mock(return_value=False)
        executor._write_state = Mock()
        executor._tap_node = Mock()
        executor._has_evidence = Mock(return_value=True)
        executor.exchange_product_evidence = Mock(return_value=(True, False))
        observation = task.Observation(
            b"", "", "", (), "WelfareWebActivity", "exchange"
        )
        executor.observe = Mock(return_value=observation)
        product = task.Node(
            "QQ超级会员3天卡", "", "", "android.widget.TextView", False, True,
            task.Bounds(40, 700, 500, 760),
        )
        button = task.Node(
            "兑换", "", "", "android.widget.Button", True, True,
            task.Bounds(700, 800, 900, 860),
        )
        executor._find_card_and_button = Mock(return_value=(product, button))
        executor._read_exchange_points = Mock(return_value=10000)
        executor._read_product_cost = Mock(return_value=30000)

        result = executor._redeem_card()

        self.assertTrue(result.ok, result.message)
        self.assertFalse(executor.reward_unavailable)
        executor._tap_node.assert_called_once_with(button)
        executor._write_state.assert_not_called()

    def test_兑换成功仅刷新积分时用扣款证据确认(self):
        """新版商城不显示成功文案时，积分从 39700 变 9700 仍是有效成功证据。"""
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.exchange_target_clicked = True
        executor.exchange_confirmed = False
        executor.reward_card_name = "QQ超级会员3天卡"
        executor.visual_exchange_points = 39700
        executor.visual_exchange_cost = 30000
        executor.visual_exchange_points_verified = True
        executor.config = self.配置()
        executor.today = "2026-10-25"
        executor._tap_text_button = Mock(return_value=False)
        executor._has_exchange_success = Mock(return_value=False)
        executor._read_exchange_points = Mock(return_value=9700)
        executor._write_state = Mock()
        executor.observe = Mock(
            return_value=task.Observation(b"", "", "", (), "WelfareWebActivity", "exchange")
        )

        result = executor._do_confirm_exchange(
            {"product_name": "QQ超级会员3天卡", "target_visible": True}
        )

        self.assertTrue(result.ok)
        self.assertTrue(executor.exchange_confirmed)
        executor._write_state.assert_called_once_with("pending")
        self.assertIn("39700", result.message)
        self.assertIn("9700", result.message)

    def test_兑换商品卡只与同一列兑换按钮配对(self):
        """顶部横幅也含目标文案时，不能把相邻 QQ音乐 的兑换按钮配给目标卡。"""
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = self.配置()
        executor.width, executor.height = 1080, 1600
        executor.reward_card_name = "QQ超级会员3天卡"
        banner = task.Node(
            "QQ超级会员3天卡", "", "", "android.widget.TextView", False, True,
            task.Bounds(0, 200, 1080, 260),
        )
        target = task.Node(
            "QQ超级会员3天卡", "", "", "android.widget.TextView", False, True,
            task.Bounds(60, 400, 540, 460),
        )
        music = task.Node(
            "QQ音乐豪华绿钻3天卡", "", "", "android.widget.TextView", False, True,
            task.Bounds(560, 400, 1000, 460),
        )
        left_button = task.Node(
            "兑换", "", "", "android.widget.Button", True, True,
            task.Bounds(230, 480, 370, 530),
        )
        right_button = task.Node(
            "兑换", "", "", "android.widget.Button", True, True,
            task.Bounds(650, 480, 790, 530),
        )
        observation = task.Observation(
            b"", "", "",
            (banner, target, music, left_button, right_button),
            "WelfareWebActivity", "exchange",
        )

        found = executor._find_card_and_button(observation, "QQ超级会员3天卡")

        self.assertIsNotNone(found)
        self.assertIs(found[0], target)
        self.assertIs(found[1], left_button)

    def test_兑换确认拒绝模型报告的非目标商品(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = self.配置()
        executor.exchange_target_clicked = True
        executor.exchange_target_confirmed = False
        executor.reward_card_name = "QQ超级会员3天卡"
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "QQ音乐豪华绿钻3天卡", "", "", "android.widget.TextView", False, True,
                    task.Bounds(200, 300, 800, 350),
                ),
                task.Node(
                    "立即兑换", "", "", "android.widget.Button", True, True,
                    task.Bounds(380, 900, 700, 960),
                ),
            ),
            "WelfareWebActivity", "exchange",
        )
        executor._initial_observation = Mock(return_value=observation)
        executor._leave_exchange_detail = Mock(return_value=observation)
        executor._tap_text_button = Mock(return_value=True)

        result = executor._do_confirm_exchange(
            {"product_name": "QQ音乐豪华绿钻3天卡", "target_visible": True}
        )

        self.assertFalse(result.ok)
        executor._tap_text_button.assert_not_called()
        executor._leave_exchange_detail.assert_called_once()

    def test_兑换确认拒绝页面上的异商品(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = self.配置()
        executor.exchange_target_clicked = True
        executor.exchange_target_confirmed = False
        executor.reward_card_name = "QQ超级会员3天卡"
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "QQ音乐豪华绿钻3天卡", "", "", "android.widget.TextView", False, True,
                    task.Bounds(200, 300, 800, 350),
                ),
                task.Node(
                    "立即兑换", "", "", "android.widget.Button", True, True,
                    task.Bounds(380, 900, 700, 960),
                ),
            ),
            "WelfareWebActivity", "exchange",
        )
        executor._initial_observation = Mock(return_value=observation)
        executor._leave_exchange_detail = Mock(return_value=observation)
        executor._tap_text_button = Mock(return_value=True)

        result = executor._do_confirm_exchange(
            {"product_name": "QQ超级会员3天卡", "target_visible": True}
        )

        self.assertFalse(result.ok)
        executor._tap_text_button.assert_not_called()
        executor._leave_exchange_detail.assert_called_once()

    def test_兑换商品名匹配排除音乐绿钻(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = self.配置()
        self.assertTrue(executor.product_name_matches("QQ超级会员3天卡"))
        self.assertFalse(executor.product_name_matches("QQ音乐豪华绿钻3天卡"))
        self.assertFalse(executor.product_name_matches("QQ超级会员3天卡 + 绿钻组合包"))

    def test_兑换确认守卫拒绝异商品并退回商城(self):
        class 守卫执行器(假执行器):
            def product_name_matches(self, value):
                return "超级会员" in value and "3天卡" in value

            def exchange_product_evidence(self, observation):
                return False, True

        executor = 守卫执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "exchange_confirm"
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "QQ音乐豪华绿钻3天卡", "", "", "android.widget.TextView", False, True,
                    task.Bounds(200, 300, 800, 350),
                ),
            ),
            "WelfareWebActivity", "exchange",
        )

        result = workflow.dispatch(
            "confirm_exchange",
            {"product_name": "QQ音乐豪华绿钻3天卡", "target_visible": True},
            observation,
        )

        self.assertFalse(result.ok)
        self.assertEqual(workflow.phase, "exchange_back")
        self.assertEqual(executor.calls, [])
        self.assertFalse(executor.exchange_target_clicked)

    def test_兑换确认守卫通过后进入奖品记录(self):
        class 守卫执行器(假执行器):
            def product_name_matches(self, value):
                return "超级会员" in value and "3天卡" in value

            def exchange_product_evidence(self, observation):
                return True, False

        executor = 守卫执行器()
        executor.exchange_target_clicked = True
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "exchange_confirm"
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "QQ超级会员3天卡", "", "", "android.widget.TextView", False, True,
                    task.Bounds(200, 300, 800, 350),
                ),
            ),
            "WelfareWebActivity", "exchange",
        )

        result = workflow.dispatch(
            "confirm_exchange",
            {"product_name": "QQ超级会员3天卡", "target_visible": True},
            observation,
        )

        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "prize_records")
        self.assertEqual(executor.calls, [("confirm_exchange", {
            "product_name": "QQ超级会员3天卡",
            "target_visible": True,
            "_verified_target_name": "QQ超级会员3天卡",
        })])

    def test_视觉兑换页报告积分不足时跳过兑换(self):
        class 商城执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(True, "已进入兑换商城", {"stage": "exchange"})

            def _read_exchange_points(self, observation):
                return 29000

        executor = 商城执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_exchange"
        observation = task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare")
        self.assertTrue(
            workflow.dispatch("tap", {"x": 780, "y": 320}, observation).ok
        )
        result = workflow.dispatch(
            "report_exchange",
            {"page": "exchange", "points": 29000, "cost": 30000, "target_visible": True},
            observation,
        )
        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "return_home")
        self.assertTrue(executor.reward_unavailable)
        self.assertEqual(executor.visual_exchange_points, 29000)
        self.assertEqual(executor.visual_exchange_cost, 30000)
        self.assertTrue(executor.visual_exchange_points_verified)

    def test_兑换页无积分证据时不按视觉低读数跳过(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_exchange"
        observation = task.Observation(b"", "", "", (), "WebBrowserActivity", "exchange")
        result = workflow.dispatch(
            "report_exchange",
            {"page": "exchange", "points": 5500, "cost": 30000, "target_visible": True},
            observation,
        )
        self.assertFalse(result.ok)
        self.assertEqual(workflow.phase, "open_exchange")
        self.assertFalse(executor.reward_unavailable)
        self.assertTrue(result.data["visual_replan"])

    def test_兑换报告优先使用当前无障碍积分覆盖视觉误读(self):
        class 页面积分执行器(假执行器):
            def _read_exchange_points(self, observation):
                return 35500

        executor = 页面积分执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_exchange"
        observation = task.Observation(b"", "", "", (), "WebBrowserActivity", "exchange")
        result = workflow.dispatch(
            "report_exchange",
            {"page": "exchange", "points": 5500, "cost": 30000, "target_visible": True},
            observation,
        )
        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "redeem")
        self.assertEqual(result.data["points"], 35500)

    def test_兑换入口误回我们页不会标记已进入商城(self):
        class 误触执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(True, "已回到我们页面", {"stage": "ours"})

        executor = 误触执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_exchange"
        mall = task.Node(
            "兑换商城", "", "", "android.widget.TextView", False, True, task.Bounds(65, 249, 204, 310)
        )
        observation = task.Observation(b"", "", "", (mall,), "WebBrowserActivity", "welfare")
        result = workflow.dispatch("tap", {"x": 130, "y": 280}, observation)
        self.assertFalse(result.ok)
        self.assertEqual(workflow.phase, "open_exchange")
        self.assertNotIn("entry_clicked", workflow.substate)
        self.assertTrue(result.data["visual_replan"])

    def test_福利页可见目标商品时仍允许点击兑换商城入口(self):
        """福利首页下方的卡券促销卡不应被误判为已进入兑换商城。"""
        executor = 假执行器()
        executor.width, executor.height = 1080, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_exchange"
        mall = task.Node(
            "兑换商城", "", "", "android.widget.TextView", False, True,
            task.Bounds(826, 347, 982, 401),
        )
        promo_card = task.Node(
            "QQ超级会员3天卡", "", "", "android.widget.TextView", False, True,
            task.Bounds(100, 1180, 500, 1230),
        )
        welfare = task.Observation(
            b"", "", "", (mall, promo_card), "WelfareWebActivity", "welfare"
        )
        exchange = task.Observation(
            b"", "", "", (promo_card,), "WelfareWebActivity", "exchange"
        )

        self.assertIs(workflow._welfare_exchange_entry_node(welfare), mall)
        self.assertTrue(workflow._correct_exchange_entry_tap({"x": 905, "y": 375}, welfare))
        self.assertIsNone(workflow._welfare_exchange_entry_node(exchange))

    def test_兑换商城入口按文本节点点击(self):
        # 福利页顶部“兑换商城”是不可点击 TextView；必须能定位，不能只靠固定坐标。
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = self.配置()
        executor.width = 900
        executor.height = 1600
        taps = []
        executor.device = SimpleNamespace(input=lambda *args: taps.append(args))
        mall = task.Node(
            "兑换商城", "", "", "android.widget.TextView", False, True, task.Bounds(65, 249, 204, 310)
        )
        welfare = task.Observation(
            b"", "", "",
            (mall,),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "welfare",
        )
        exchange = task.Observation(
            b"", "", "",
            (task.Node("QQ超级会员3天卡", "", "", "android.widget.TextView", False, True, task.Bounds(32, 1215, 737, 1250)),),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "exchange",
        )
        executor._go_to_welfare = Mock(return_value=welfare)
        executor._dismiss_reward_popup = Mock(return_value=False)
        executor.observe = Mock(side_effect=[welfare, exchange])
        with patch("time.sleep"):
            result = executor._open_exchange()
        self.assertTrue(result.ok)
        self.assertEqual(result.data.get("stage"), "exchange")
        # 点击的是“兑换商城”文本中心 (134, 279)，而不是旧固定坐标 (110, 233)。
        self.assertIn(("tap", "134", "279"), taps)

    def test_兑换商城离屏时回顶后按语义入口点击(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = self.配置()
        executor.width = 900
        executor.height = 1600
        taps = []
        executor.device = SimpleNamespace(input=lambda *args: taps.append(args))
        hidden = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "每日任务", "", "", "android.widget.TextView", False, True,
                    task.Bounds(100, 1200, 240, 1250),
                ),
            ),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "welfare",
        )
        mall = task.Node(
            "兑换商城", "", "", "android.widget.TextView", False, True,
            task.Bounds(65, 249, 204, 310),
        )
        visible = task.Observation(b"", "", "", (mall,), hidden.activity, "welfare")
        exchange = task.Observation(b"", "", "", (), hidden.activity, "exchange")
        executor._go_to_welfare = Mock(return_value=hidden)
        executor._dismiss_reward_popup = Mock(return_value=False)
        executor.observe = Mock(side_effect=[hidden, visible, exchange])
        with patch("time.sleep"):
            result = executor._open_exchange()
        self.assertTrue(result.ok)
        self.assertEqual(result.data.get("stage"), "exchange")
        self.assertIn(("swipe", "450", "448", "450", "1376", "500"), taps)
        self.assertIn(("tap", "134", "279"), taps)

    def test_兑换商城空层级时等待而不盲目滑动(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = self.配置()
        executor.width = 900
        executor.height = 1600
        taps = []
        executor.device = SimpleNamespace(input=lambda *args: taps.append(args))
        empty = task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare")
        mall = task.Node(
            "兑换商城", "", "", "android.widget.TextView", False, True,
            task.Bounds(65, 249, 204, 310),
        )
        visible = task.Observation(b"", "", "", (mall,), "WebBrowserActivity", "welfare")
        exchange = task.Observation(b"", "", "", (), "WebBrowserActivity", "exchange")
        executor._go_to_welfare = Mock(return_value=empty)
        executor._dismiss_reward_popup = Mock(return_value=False)
        executor.observe = Mock(side_effect=[empty, visible, exchange])
        with patch("time.sleep"):
            result = executor._open_exchange()
        self.assertTrue(result.ok)
        self.assertNotIn(("swipe", "450", "448", "450", "1376", "500"), taps)
        self.assertIn(("tap", "134", "279"), taps)

    def test_奖品记录页可直接判定积分不足跳过兑换(self):
        # 2026-09-16 补跑现场：落在 prize_records 但余额 9000、卡价 30000，
        # 应直接判积分不足成功返回，而不是“兑换商城没有加载”连败熔断。
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = self.配置()
        executor.width = 900
        executor.height = 1600
        executor.device = SimpleNamespace(input=lambda *args: None)
        balance = task.Node("9000", "", "", "android.widget.TextView", False, True, task.Bounds(65, 141, 232, 226))
        card = task.Node(
            "兑换QQ超级会员3天卡", "", "", "android.widget.TextView", False, True, task.Bounds(32, 1215, 737, 1250)
        )
        cost = task.Node("-30000", "", "", "android.widget.TextView", False, True, task.Bounds(749, 1245, 816, 1272))
        records = task.Observation(
            b"", "", "",
            (balance, card, cost),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "prize_records",
        )
        points, price = executor._read_points_and_cost(records)
        self.assertEqual(points, 9000)
        self.assertEqual(price, 30000)
        # 余额顶部有多余数字时取最小值（余额通常是最靠左的顶部数字）。
        many = task.Observation(
            b"", "", "",
            (
                task.Node("1500", "", "", "android.widget.TextView", False, True, task.Bounds(762, 243, 816, 270)),
                balance,
                card,
                cost,
            ),
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "prize_records",
        )
        self.assertEqual(executor._read_points_and_cost(many), (9000, 30000))

    def test_无文字发送箭头优先于上传图标(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 750
        executor.height = 1333
        upload = task.Node(
            "",
            "",
            "ic_upload",
            "android.widget.ImageView",
            True,
            True,
            task.Bounds(550, 1190, 610, 1250),
        )
        arrow = task.Node(
            "",
            "",
            "",
            "android.widget.ImageView",
            True,
            True,
            task.Bounds(647, 1239, 715, 1307),
        )
        observation = task.Observation(b"", "", "", (upload, arrow), "", "app")
        self.assertIs(task.ToolExecutor._find_send(executor, observation), arrow)

    def test_键盘弹起后按输入框相对位置定位裁切提交控件(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        input_node = task.Node(
            "",
            "",
            "",
            "android.widget.EditText",
            True,
            True,
            task.Bounds(34, 826, 889, 942),
        )
        submit = task.Node(
            "",
            "",
            "",
            "android.widget.Button",
            True,
            True,
            task.Bounds(893, 851, 900, 932),
        )
        observation = task.Observation(b"", "", "", (input_node, submit), "", "writing")
        self.assertIs(task.ToolExecutor._find_send(executor, observation), submit)

    def test_输入框右侧存在加号容器时仍选择最右侧发送按钮(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 1080
        executor.height = 1600
        input_node = task.Node(
            "fixed test",
            "",
            "",
            "android.widget.EditText",
            True,
            True,
            task.Bounds(34, 800, 883, 901),
        )
        plus_container = task.Node(
            "",
            "",
            "",
            "android.view.View",
            True,
            True,
            task.Bounds(883, 800, 964, 901),
        )
        send = task.Node(
            "",
            "",
            "",
            "android.widget.Button",
            True,
            True,
            task.Bounds(961, 810, 1042, 891),
        )
        observation = task.Observation(
            b"", "", "", (input_node, plus_container, send), "", "chat"
        )
        self.assertIs(task.ToolExecutor._find_send(executor, observation), send)

    def test_旧写作草稿先清空并精确替换(self):
        config = replace(self.配置(), test_prompt="fixed test")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "writing-2"
        executor.width = 900
        executor.height = 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        bounds = task.Bounds(34, 826, 889, 942)
        stale = task.Node(
            "fixed test writing-1",
            "",
            "",
            "android.widget.EditText",
            True,
            True,
            bounds,
        )
        empty = task.Node("", "", "", "android.widget.EditText", True, True, bounds)
        exact = task.Node(
            "fixed test writing-2",
            "",
            "",
            "android.widget.EditText",
            True,
            True,
            bounds,
        )
        executor.observe = Mock(
            side_effect=[
                task.Observation(b"", "", "", (empty,), "", "writing"),
                task.Observation(b"", "", "", (exact,), "", "writing"),
            ]
        )
        with patch("time.sleep"):
            result = executor._input_fixed_prompt(
                task.Observation(b"", "", "", (stale,), "", "writing")
            )
        self.assertTrue(result.ok)
        self.assertIn(("keycombination", "113", "29"), calls)
        self.assertIn(("keyevent", "KEYCODE_DEL"), calls)
        self.assertEqual(executor.observe.call_count, 2)

    def test_写作内容不匹配时拒绝提交且不触屏(self):
        config = replace(self.配置(), test_prompt="fixed test")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "writing-2"
        executor.width = 900
        executor.height = 1600
        executor.pending_generation = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        stale = task.Node(
            "fixed test writing-1",
            "",
            "",
            "android.widget.EditText",
            True,
            True,
            task.Bounds(34, 826, 889, 942),
        )
        executor.observe = Mock(
            return_value=task.Observation(b"", "", "", (stale,), "", "writing")
        )
        result = executor.execute("send_message", {})
        self.assertFalse(result.ok)
        self.assertFalse(executor.pending_generation)
        self.assertEqual(calls, [])

    def test_趣问消息已出现时不因输入框重绘为空而重复发送(self):
        config = replace(self.配置(), test_prompt="What is 2 plus 2?")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "question-1-runabc"
        executor.width = 1080
        executor.height = 1600
        executor.pending_generation = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        prompt = executor._fixed_prompt()
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "", "", "", "android.widget.EditText", True, True,
                    task.Bounds(34, 1383, 883, 1484),
                ),
                task.Node(
                    prompt, "", "", "android.widget.TextView", False, True,
                    task.Bounds(410, 238, 1017, 272),
                ),
            ),
            "YBHomeActivityV2",
            "chat",
        )
        executor.observe = Mock(return_value=observation)

        result = executor.execute("send_message", {})

        self.assertTrue(result.ok)
        self.assertTrue(executor.pending_generation)
        self.assertEqual(calls, [])

    def test_写作提交必须观察到本轮消息进入会话(self):
        config = replace(self.配置(), test_prompt="fixed test")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "writing-2"
        executor.width = 900
        executor.height = 1600
        executor.pending_generation = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        bounds = task.Bounds(34, 826, 889, 942)
        input_node = task.Node(
            "fixed test writing-2",
            "",
            "",
            "android.widget.EditText",
            True,
            True,
            bounds,
        )
        submit = task.Node(
            "",
            "",
            "",
            "android.widget.Button",
            True,
            True,
            task.Bounds(893, 851, 900, 932),
        )
        writing = task.Observation(b"", "", "", (input_node, submit), "", "writing")
        sent_message = task.Node(
            "写一篇关于 fixed test writing-2 的文章",
            "",
            "",
            "android.widget.TextView",
            False,
            True,
            task.Bounds(100, 300, 700, 400),
        )
        chat = task.Observation(b"", "", "", (sent_message,), "", "chat")
        executor.observe = Mock(side_effect=[writing, chat])
        result = executor.execute("send_message", {})
        self.assertTrue(result.ok)
        self.assertTrue(executor.pending_generation)
        self.assertEqual(result.data["stage"], "chat")
        self.assertIn(("tap", "896", "891"), calls)

    def test_写作表单未退出时不报告发送成功(self):
        config = replace(self.配置(), test_prompt="fixed test")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "writing-2"
        executor.width = 900
        executor.height = 1600
        executor.pending_generation = False
        executor.device = SimpleNamespace(input=lambda *args: None)
        bounds = task.Bounds(34, 826, 889, 942)
        input_node = task.Node(
            "fixed test writing-2",
            "",
            "",
            "android.widget.EditText",
            True,
            True,
            bounds,
        )
        submit = task.Node(
            "",
            "",
            "",
            "android.widget.Button",
            True,
            True,
            task.Bounds(893, 851, 900, 932),
        )
        writing = task.Observation(b"", "", "", (input_node, submit), "", "writing")
        executor.observe = Mock(return_value=writing)
        with patch("time.sleep"):
            result = executor.execute("send_message", {})
        self.assertFalse(result.ok)
        self.assertFalse(executor.pending_generation)
        self.assertIn("未观察到本轮消息", result.message)

    def test_趣问发送箭头首次空操作时重新点击并确认提交(self):
        config = replace(self.配置(), test_prompt="What is 2 plus 2?")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "question-1-runabc"
        executor.width = 1080
        executor.height = 1600
        executor.pending_generation = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        bounds = task.Bounds(34, 1383, 883, 1484)
        prompt = executor._fixed_prompt()
        input_node = task.Node(
            prompt, "", "", "android.widget.EditText", True, True, bounds
        )
        submit = task.Node(
            "", "", "", "android.widget.Button", True, True,
            task.Bounds(961, 1393, 1042, 1474),
        )
        input_observation = task.Observation(
            b"", "", "", (input_node, submit), "", "chat"
        )
        sent = task.Node(
            prompt, "", "", "android.widget.TextView", False, True,
            task.Bounds(410, 238, 1017, 272),
        )
        sent_observation = task.Observation(b"", "", "", (sent,), "", "chat")
        executor.observe = Mock(
            side_effect=[input_observation, input_observation, sent_observation]
        )

        with patch("time.sleep"):
            result = executor.execute("send_message", {})

        self.assertTrue(result.ok)
        self.assertTrue(executor.pending_generation)
        self.assertEqual(
            calls,
            [("tap", "1001", "1433"), ("tap", "1001", "1433")],
        )

    def test_附件面板必须确认收起后才能点击发送(self):
        config = replace(self.配置(), test_prompt="What is 2 plus 2?")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "question-1-runabc"
        executor.width = 1080
        executor.height = 1600
        executor.pending_generation = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        prompt = executor._fixed_prompt()
        input_bounds = task.Bounds(34, 1383, 883, 1484)
        input_node = task.Node(
            prompt, "", "", "android.widget.EditText", True, True, input_bounds
        )
        send = task.Node(
            "", "", "", "android.widget.Button", True, True,
            task.Bounds(961, 1393, 1042, 1474),
        )
        panel_markers = (
            task.Node("进入相册", "", "", "android.widget.TextView", False, True,
                      task.Bounds(837, 905, 945, 944)),
            task.Node("联网搜索", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1202, 276, 1238)),
            task.Node("添加文件", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1308, 276, 1344)),
        )
        sheet = task.Observation(
            b"", "", "", (input_node, send, *panel_markers), "YBHomeActivityV2", "chat"
        )
        sent = task.Node(
            prompt, "", "", "android.widget.TextView", False, True,
            task.Bounds(400, 180, 1040, 260),
        )
        clean = task.Observation(b"", "", "", (input_node, send), "YBHomeActivityV2", "chat")
        sent_observation = task.Observation(b"", "", "", (sent,), "YBHomeActivityV2", "chat")
        executor.observe = Mock(
            side_effect=[sheet, sheet, clean, clean, clean, sent_observation]
        )

        with patch("time.sleep"):
            result = executor.execute("send_message", {})

        self.assertTrue(result.ok)
        self.assertEqual(
            calls,
            [
                ("keyevent", "KEYCODE_BACK"),
                ("tap", "1001", "1433"),
            ],
        )

    def test_附件面板仍可见时禁止发送(self):
        config = replace(self.配置(), test_prompt="What is 2 plus 2?")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "question-1-runabc"
        executor.width = 1080
        executor.height = 1600
        executor.pending_generation = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        prompt = executor._fixed_prompt()
        input_node = task.Node(
            prompt,
            "",
            "",
            "android.widget.EditText",
            True,
            True,
            task.Bounds(34, 1383, 883, 1484),
        )
        send = task.Node(
            "",
            "",
            "",
            "android.widget.Button",
            True,
            True,
            task.Bounds(961, 1393, 1042, 1474),
        )
        panel_markers = (
            task.Node("进入相册", "", "", "android.widget.TextView", False, True,
                      task.Bounds(837, 905, 945, 944)),
            task.Node("联网搜索", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1202, 276, 1238)),
            task.Node("添加文件", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1308, 276, 1344)),
        )
        sheet = task.Observation(
            b"", "", "", (input_node, send, *panel_markers), "YBHomeActivityV2", "chat"
        )
        executor.observe = Mock(return_value=sheet)

        with patch("time.sleep"):
            result = executor.execute("send_message", {})

        self.assertFalse(result.ok)
        self.assertFalse(executor.pending_generation)
        self.assertEqual(calls.count(("keyevent", "KEYCODE_BACK")), 3)
        self.assertEqual(sum(call[0] == "tap" for call in calls), 3)
        self.assertEqual(sum(call[0] == "swipe" for call in calls), 4)

    def test_附件面板延迟重绘后继续轮询直到收起(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        panel_markers = (
            task.Node("进入相册", "", "", "android.widget.TextView", False, True,
                      task.Bounds(837, 905, 945, 944)),
            task.Node("联网搜索", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1202, 276, 1238)),
            task.Node("添加文件", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1308, 276, 1344)),
        )
        sheet = task.Observation(
            b"", "", "", panel_markers, "YBHomeActivityV2", "app"
        )
        closed = task.Observation(b"", "", "", (), "YBHomeActivityV2", "chat")
        executor.observe = Mock(side_effect=[sheet, sheet, closed, closed])

        with patch("time.sleep"):
            result = executor._dismiss_chat_attachment_sheet(sheet)

        self.assertTrue(result)
        self.assertEqual(calls, [("keyevent", "KEYCODE_BACK")])
        self.assertEqual(executor.observe.call_count, 4)

    def test_附件节点滞后但截图已恢复时不再误判面板(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 1080, 1600
        markers = (
            task.Node("进入相册", "", "", "android.widget.TextView", False, True,
                      task.Bounds(837, 905, 945, 944)),
            task.Node("联网搜索", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1202, 276, 1238)),
            task.Node("添加文件", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1308, 276, 1344)),
            # 关闭面板后的滞后树仍可能保留缩略图右上角删除按钮。
            task.Node("", "", "", "android.view.View", True, True,
                      task.Bounds(937, 961, 1018, 1042)),
        )
        observation = task.Observation(b"png", "", "", markers, "YBHomeActivityV2", "app")

        with patch(
            "yuanbao_daily.executor_observation.png_pixel",
            side_effect=[(51, 51, 51, 255), (51, 51, 51, 255)],
        ):
            self.assertFalse(executor._chat_attachment_sheet_visible(observation))

    def test_附件树滞后时按截图发送箭头提交(self):
        config = replace(self.配置(), test_prompt="What is 2 plus 2?")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "question-1-runabc"
        executor.width, executor.height = 1080, 1600
        executor.pending_generation = False
        calls = []
        executor.device = SimpleNamespace(input=lambda *args: calls.append(args))
        markers = (
            task.Node("进入相册", "", "", "android.widget.TextView", False, True,
                      task.Bounds(837, 905, 945, 944)),
            task.Node("联网搜索", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1202, 276, 1238)),
            task.Node("添加文件", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1308, 276, 1344)),
        )
        observation = task.Observation(
            b"png", "", "", markers, "YBHomeActivityV2", "app"
        )
        executor.observe = Mock(return_value=observation)

        with patch(
            "yuanbao_daily.executor_observation.png_pixel",
            side_effect=[(51, 51, 51, 255)] * 20,
        ):
            result = executor.execute("send_message", {})

        self.assertTrue(result.ok)
        self.assertTrue(executor.pending_generation)
        self.assertEqual(calls, [("tap", "1000", "1434")])

    def test_附件面板展开时不把露出的底层箭头当成已发送(self):
        config = replace(self.配置(), test_prompt="What is 2 plus 2?")
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        executor.prompt_variant = "question-1-runabc"
        executor.width, executor.height = 1080, 1600
        executor.pending_generation = False
        calls = []
        executor.device = SimpleNamespace(
            input=lambda *args: calls.append(args), keyboard_shown=lambda: False
        )
        markers = (
            task.Node("进入相册", "", "", "android.widget.TextView", False, True,
                      task.Bounds(837, 905, 945, 944)),
            task.Node("联网搜索", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1202, 276, 1238)),
            task.Node("添加文件", "", "", "android.widget.TextView", False, True,
                      task.Bounds(176, 1308, 276, 1344)),
        )
        observation = task.Observation(
            b"", "", "", markers, "YBHomeActivityV2", "app"
        )
        executor.observe = Mock(return_value=observation)

        result = executor.execute("send_message", {})

        self.assertFalse(result.ok)
        self.assertFalse(executor.pending_generation)
        self.assertNotIn(("tap", "1000", "850"), calls)

    def test_未确认固定输入时禁止发送(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "writing"
        observation = task.Observation(b"", "", "", (), "", "writing")
        result = workflow.dispatch("send_message", {}, observation)
        self.assertFalse(result.ok)
        self.assertEqual(executor.calls, [])

    def test_本地状态明确时强制下一步工具(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        observation = task.Observation(b"", "", "", (), "", "writing")
        workflow.phase = "open_target"
        workflow.target = "same_template"
        self.assertEqual(workflow.expected_tool(observation), "tap")
        workflow.phase = "perform"
        workflow.target = "writing"
        self.assertEqual(workflow.expected_tool(observation), "input_test_prompt")
        workflow.substate["input"] = True
        self.assertEqual(workflow.expected_tool(observation), "send_message")
        workflow.substate["sent"] = True
        self.assertEqual(workflow.expected_tool(observation), "wait_5s")
        workflow.phase = "report"
        self.assertEqual(workflow.expected_tool(observation), "report_tasks")

    def test_生成中优先本地等待再领取(self):
        executor = 假执行器()
        executor.pending_generation = True
        workflow = task.Workflow(self.配置(), executor)
        observation = task.Observation(b"", "", "", (), "", "chat")

        workflow.phase = "claim"
        workflow.target = "same_template"
        self.assertEqual(workflow.expected_tool(observation), "wait_5s")
        self.assertTrue(workflow.dispatch("wait_5s", {}, observation).ok)

        workflow.phase = "perform"
        workflow.substate = {"template_clicked": True, "sent": True}
        self.assertEqual(workflow.expected_tool(observation), "wait_5s")

    def test_图片和模板页允许本地发送与拍题选图(self):
        class 有发送控件执行器(假执行器):
            def _find_send(self, observation):
                return task.Node(
                    "发送", "", "", "android.widget.Button", True, True,
                    task.Bounds(900, 1400, 1000, 1500),
                )

        executor = 有发送控件执行器()
        workflow = task.Workflow(self.配置(), executor)

        workflow.phase = "perform"
        workflow.target = "image"
        workflow.substate = {"image": True}
        self.assertTrue(
            workflow.deterministic_step_applicable(
                "send_message",
                task.Observation(b"", "", "", (), "", "image"),
            )
        )
        self.assertFalse(
            workflow.deterministic_step_applicable(
                "send_message",
                task.Observation(b"", "", "", (), "", "picker"),
            )
        )

        workflow.target = "same_template"
        workflow.substate = {"template_clicked": True}
        self.assertTrue(
            workflow.deterministic_step_applicable(
                "send_message",
                task.Observation(b"", "", "", (), "", "app"),
            )
        )

        workflow.target = "photo_question"
        workflow.substate = {}
        self.assertTrue(
            workflow.deterministic_step_applicable(
                "select_local_image",
                task.Observation(b"", "", "", (), "", "photo_question"),
            )
        )

        # 没有语义发送控件时不能盲点屏幕右下角，仍交给视觉模型判断。
        no_send_workflow = task.Workflow(self.配置(), 假执行器())
        no_send_workflow.phase = "perform"
        no_send_workflow.target = "same_template"
        no_send_workflow.substate = {"template_clicked": True}
        self.assertFalse(
            no_send_workflow.deterministic_step_applicable(
                "send_message",
                task.Observation(b"", "", "", (), "", "app"),
            )
        )

    def test_图片发送前先本地确认(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "image"
        workflow.substate = {"image": True}
        model = Mock()
        loop = task.TaskLoop(self.配置(), executor, workflow, model)
        observation = task.Observation(b"", "", "", (), "", "picker")

        action = loop._select_action(observation, 1)

        self.assertEqual(action.name, "confirm_image")
        self.assertIsNone(action.call_id)
        self.assertEqual(
            workflow.local_precondition_action("send_message", observation),
            ("confirm_image", {}),
        )
        model.next_tool.assert_not_called()

    def test_空输入发送失败后本地补填再发送(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "image"
        workflow.substate = {"image": True}
        model = Mock()
        loop = task.TaskLoop(self.配置(), executor, workflow, model)
        observation = task.Observation(b"", "", "", (), "", "chat")
        workflow.dispatch = Mock(
            return_value=task.ToolResult(
                False, "输入框为空，必须先调用 input_test_prompt"
            )
        )

        with patch("time.sleep"):
            loop._apply_result(
                1,
                observation,
                "state-1",
                (),
                task.Action("send_message", {}, None, False, False, ""),
            )
            action = loop._select_action(observation, 2)

        self.assertTrue(workflow.substate["input_prerequisite"])
        self.assertEqual(action.name, "input_test_prompt")
        self.assertIsNone(action.call_id)
        model.next_tool.assert_not_called()

        workflow.dispatch = Mock(
            return_value=task.ToolResult(True, "已在当前输入框中准确填入固定测试文本")
        )
        with patch("time.sleep"):
            loop._apply_result(
                2,
                observation,
                "state-2",
                (),
                task.Action("input_test_prompt", {}, None, False, False, ""),
            )
        self.assertNotIn("input_prerequisite", workflow.substate)

    def test_能力核验不在福利页时先返回福利中心(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "verify_daily_ability"
        chat = task.Observation(
            b"", "", "", (), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "app"
        )
        self.assertEqual(workflow.expected_tool(chat), "return_to_welfare")
        self.assertIsNone(workflow._valid_phase("return_to_welfare"))

    def test_福利活动页识别与恢复(self):
        web = "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity"

        def activity_nodes():
            return task.parse_nodes(
                '<hierarchy>'
                '<node text="元宝Ai视觉现场" enabled="true" bounds="[0,0][900,1600]" />'
                '<node content-desc="活动规则" class="android.widget.Button" clickable="true" '
                'enabled="true" bounds="[796,108][874,183]" />'
                '<node content-desc="参与方式" class="android.widget.Image" enabled="true" '
                'bounds="[156,656][744,1166]" />'
                '<node content-desc="活动小窗" enabled="true" bounds="[849,148][851,150]" />'
                '</hierarchy>'
            )

        # 活动页必须单独识别，不能当成福利页。Activity 缺失时退回 unknown，
        # 避免非元宝页面被误标为应用内嵌套页。
        self.assertEqual(task.detect_stage(activity_nodes(), web), "activity")
        welfare_nodes = task.parse_nodes(
            '<hierarchy><node text="每日问元宝得积分" enabled="true" bounds="[0,0][100,100]" /></hierarchy>'
        )
        self.assertEqual(task.detect_stage(welfare_nodes, web), "welfare")
        welfare_action_nodes = task.parse_nodes(
            '<hierarchy><node text="去提问" enabled="true" bounds="[0,0][100,100]" /></hierarchy>'
        )
        self.assertEqual(task.detect_stage(welfare_action_nodes, web), "welfare")
        self.assertEqual(task.detect_stage(activity_nodes(), ""), "unknown")
        # “活动小窗”是常驻悬浮图标：福利中心本身也带它，不能单独作为活动页证据。
        floating_icon = task.parse_nodes(
            '<hierarchy>'
            '<node text="每日问元宝得积分" enabled="true" bounds="[0,0][100,100]" />'
            '<node content-desc="活动小窗" enabled="true" bounds="[849,148][851,150]" />'
            '</hierarchy>'
        )
        self.assertEqual(task.detect_stage(floating_icon, web), "welfare")

        # 含活动语义的节点不能作为文字任务入口。
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "open_target"
        workflow.target = "question"
        observation = task.Observation(b"", "", "", activity_nodes(), web, "activity")
        self.assertIsNone(workflow._semantic_entry_action(observation))

        # 宽泛旧文案已移除：纯“问元宝”标题不再被当作提问入口。
        self.assertNotIn("daily_question", task.TASK_ORDER)
        self.assertIn("问元宝任意问题", task.TASK_ENTRY_MARKERS["question"])

        topic_activity = task.parse_nodes(
            '<hierarchy>'
            '<node text="规则" enabled="true" bounds="[872,224][894,268]" />'
            '<node text="记录" enabled="true" bounds="[872,286][894,330]" />'
            '<node text="完成1次「美食推荐」的话题提问（0/1）" enabled="true" '
            'bounds="[185,1407][555,1431]" />'
            '</hierarchy>'
        )
        self.assertEqual(task.detect_stage(topic_activity, web), "activity")

    def test_活动页输入先关回福利中心(self):
        web = "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity"
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        taps = []
        executor.device = SimpleNamespace(input=lambda *args: taps.append(args))
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node text="元宝Ai视觉现场" enabled="true" bounds="[0,0][900,1600]" />'
            '<node content-desc="返回" class="android.widget.Button" clickable="true" '
            'enabled="true" bounds="[27,5][102,81]" />'
            '<node content-desc="活动规则" class="android.widget.Button" clickable="true" '
            'enabled="true" bounds="[796,108][874,183]" />'
            '</hierarchy>'
        )
        welfare = task.Observation(b"", "", "", (), web, "welfare")
        executor.observe = Mock(return_value=welfare)
        executor._welfare_context = False
        with patch("time.sleep"):
            result = executor._input_fixed_prompt(
                task.Observation(b"", "", "", nodes, web, "activity")
            )
        self.assertFalse(result.ok)
        self.assertIn("已返回任务列表", result.message)
        self.assertIn(("tap", "64", "43"), taps)

    def test_活动页返回键关闭时保留福利上下文(self):
        web = "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity"
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        inputs = []
        executor.device = SimpleNamespace(input=lambda *args: inputs.append(args))
        nodes = task.parse_nodes(
            '<hierarchy><node text="元宝Ai视觉现场" enabled="true" bounds="[0,0][900,1600]" /></hierarchy>'
        )
        welfare = task.Observation(b"", "", "", (), web, "welfare")
        executor.observe = Mock(return_value=welfare)
        executor._welfare_context = False
        with patch("time.sleep"):
            after = executor._close_activity_page(
                task.Observation(b"", "", "", nodes, web, "activity")
            )
        self.assertEqual(after.stage, "welfare")
        self.assertTrue(executor._welfare_context)
        self.assertIn(("keyevent", "KEYCODE_BACK"), inputs)

    def test_误触活动页的入口自动作废并回福利中心(self):
        web = "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity"
        executor = 假执行器()
        executor._close_activity_page = Mock()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        nodes = task.parse_nodes(
            '<hierarchy><node text="元宝Ai视觉现场" enabled="true" bounds="[0,0][900,1600]" /></hierarchy>'
        )
        tapped = task.Observation(b"", "", "", nodes, web, "activity")
        welfare = task.Observation(b"", "", "", (), web, "welfare")
        executor._close_activity_page.return_value = welfare
        result = workflow.dispatch("tap", {"x": 450, "y": 800}, tapped)
        self.assertFalse(result.ok)
        self.assertIn("已返回任务列表", result.message)
        executor._close_activity_page.assert_called_once()
        self.assertEqual(workflow.phase, "open_target")
        self.assertEqual(executor.calls, [])

    def test_卡住恢复只在同一卡点触发一次(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "open_target"
        workflow.target = "question"
        # 初始可进入恢复。
        self.assertTrue(workflow.should_enter_recovery())
        workflow.note_recovery_attempt()
        self.assertTrue(workflow.recovering)
        self.assertEqual(workflow.recover_attempts, 1)
        # 同一卡点恢复中不再重复进入。
        self.assertFalse(workflow.should_enter_recovery())
        # 恢复动作执行后回到正常流程，但同一卡点不再恢复。
        workflow.finish_recovery("tap 执行成功")
        self.assertFalse(workflow.recovering)
        self.assertFalse(workflow.should_enter_recovery())
        # 切到新阶段/目标后允许再次恢复。
        workflow.phase = "perform"
        self.assertTrue(workflow.should_enter_recovery())
        self.assertEqual(workflow.recover_attempts, 0)

    def test_卡住恢复期间不强制工具并附加恢复提示(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        observation = task.Observation(b"", "", "", (), "", "welfare")
        self.assertEqual(workflow.expected_tool(observation), "tap")
        workflow.note_recovery_attempt()
        # 恢复期间 VLM 自由决策：不强制 tap，context 带恢复提示。
        self.assertIsNone(workflow.expected_tool(observation))
        self.assertIn("智能恢复", workflow.recovery_hint())
        self.assertIn("open_target", workflow.recovery_hint())

    def test_页面漂移时进入持续VLM接管(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "redeem"
        workflow.target = None
        model = Mock()
        model.next_tool.return_value = ("press_back", {}, "call-1")
        loop = task.TaskLoop(self.配置(), executor, workflow, model)
        observation = task.Observation(
            b"", "", "", (), "WelfareWebActivity", "welfare"
        )

        action = loop._select_action(observation, 1)

        self.assertTrue(workflow.takeover)
        self.assertEqual(workflow.phase, "redeem")
        self.assertEqual(action.name, "press_back")
        self.assertEqual(workflow.takeover_steps, 1)
        model.next_tool.assert_called_once()
        self.assertIsNone(model.next_tool.call_args.kwargs["allowed_tools"])

    def test_接管刚进入时至少保持两步VLM决策(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "daily_ability_experience"
        workflow.enter_takeover("能力体验页返回失败")
        model = Mock()
        model.next_tool.return_value = ("tap", {"x": 60, "y": 60}, "call-1")
        loop = task.TaskLoop(self.配置(), executor, workflow, model)
        observation = task.Observation(
            b"", "", "",
            (),
            "com.tencent.hunyuan.app.chat/com.tencent.yb.module.creation.template.AITemplateDetailActivity",
            "app",
        )

        loop._select_action(observation, 1)
        self.assertTrue(workflow.takeover)
        self.assertEqual(workflow.takeover_steps, 1)
        loop._select_action(observation, 2)
        self.assertTrue(workflow.takeover)
        self.assertEqual(workflow.takeover_steps, 2)
        self.assertEqual(model.next_tool.call_count, 2)

    def test_本地失败进入接管后保留连续失败计数(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.local_failure_streak = 1

        workflow.enter_takeover("本地步骤连续失败", preserve_failure_streak=True)

        self.assertTrue(workflow.takeover)
        self.assertEqual(workflow.local_failure_streak, 1)

    def test_接管成功动作且本地可用后才交回快路径(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "daily_ability_experience"
        workflow.enter_takeover("能力体验页返回失败")
        workflow.takeover_steps = task.VLM_TAKEOVER_MIN_STEPS
        model = Mock()
        model.next_tool.return_value = ("tap", {"x": 60, "y": 60}, "call-1")
        loop = task.TaskLoop(self.配置(), executor, workflow, model)
        loop.recent_attempts = [
            {"tool": "tap", "ok": True, "message": "已点击", "stage": "app"}
        ]
        observation = task.Observation(
            b"", "", "", (), "AITemplateDetailActivity", "app"
        )

        loop._select_action(observation, 3)

        self.assertFalse(workflow.takeover)

    def test_接管中从任务页返回福利页重新对账(self):
        class 返回执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(
                    True, "已返回福利中心", {"stage": "welfare"}
                )

        executor = 返回执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "writing"
        workflow.expected_count = 1
        observation = task.Observation(
            b"", "", "", (), "YBHomeActivityV2", "chat"
        )

        result = workflow.dispatch("return_to_welfare", {}, observation)

        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "report")
        self.assertTrue(workflow.progress_refresh_pending)

    def test_使用奖励接管不开放兑换确认工具(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "use_reward"
        workflow.enter_takeover("奖品记录页漂移")

        tools = workflow.takeover_allowed_tools()

        self.assertIn("use_bound_reward", tools)
        self.assertIn("swipe", tools)
        self.assertNotIn("confirm_exchange", tools)

    def test_模型调用未开放工具时直接拒绝不执行(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "use_reward"
        observation = task.Observation(
            b"", "", "", (), "PrizeActivity", "prize_records"
        )

        result = workflow.dispatch(
            "confirm_exchange",
            {"product_name": "QQ超级会员3天卡", "target_visible": True},
            observation,
            model_allowed_tools=frozenset({"use_bound_reward", "swipe"}),
        )

        self.assertFalse(result.ok)
        self.assertIn("未开放工具", result.message)
        self.assertTrue(result.data.get("disallowed_tool"))
        self.assertEqual(executor.calls, [])

    def test_接管预算耗尽后明确失败(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "redeem"
        workflow.target = None
        workflow.enter_takeover("测试页面变化")
        workflow.takeover_steps = 18
        model = Mock()
        model.next_tool.return_value = ("swipe", {"x1": 1, "y1": 1, "x2": 1, "y2": 2}, "call-1")
        loop = task.TaskLoop(self.配置(), executor, workflow, model)
        observation = task.Observation(
            b"", "", "", (), "WelfareWebActivity", "welfare"
        )

        with self.assertRaises(task.RetryLimitExceeded):
            loop._select_action(observation, 1)

    def test_固定任务完成后进入新增任务巡查(self):
        executor = 假执行器()
        workflow = task.Workflow(
            replace(self.配置(), scan_extra_tasks=True), executor
        )
        workflow.daily_ability_done = True
        workflow.task_targets["question"] = 3
        workflow.progress.update({key: 3 for key in task.TASK_ORDER})
        workflow.target = None

        workflow._select_next()

        self.assertEqual(workflow.phase, "extra_tasks")
        self.assertEqual(workflow.extra_task_steps, 0)

    def test_新增任务巡查报告完成后进入兑换(self):
        executor = 假执行器()
        workflow = task.Workflow(
            replace(self.配置(), scan_extra_tasks=True), executor
        )
        workflow.phase = "extra_tasks"
        workflow.daily_ability_done = True
        observation = task.Observation(
            b"", "", "", (), "WelfareWebActivity", "welfare"
        )

        result = workflow.dispatch(
            "report_extra_tasks",
            {
                "remaining_tasks": [],
                "excluded_tasks": ["邀请好友得积分", "分享到微信"],
                "done": True,
                "summary": "只剩邀请和分享任务",
            },
            observation,
        )

        self.assertTrue(result.ok)
        self.assertEqual(workflow.phase, "open_exchange")
        self.assertTrue(workflow.extra_tasks_done)
        self.assertIn("邀请好友得积分", " ".join(workflow.extra_task_notes))

    def test_新增任务巡查报告必须在福利页(self):
        executor = 假执行器()
        workflow = task.Workflow(
            replace(self.配置(), scan_extra_tasks=True), executor
        )
        workflow.phase = "extra_tasks"
        observation = task.Observation(
            b"", "", "", (), "YBHomeActivityV2", "chat"
        )

        result = workflow.dispatch(
            "report_extra_tasks",
            {"remaining_tasks": [], "excluded_tasks": [], "done": True},
            observation,
        )

        self.assertFalse(result.ok)
        self.assertEqual(workflow.phase, "extra_tasks")
        self.assertFalse(workflow.extra_tasks_done)

    def test_新增任务巡查拒绝外部应用操作(self):
        executor = 假执行器()
        workflow = task.Workflow(
            replace(self.配置(), scan_extra_tasks=True), executor
        )
        workflow.phase = "extra_tasks"
        external = task.Observation(
            b"", "", "", (), "com.tencent.mm.ui.LauncherUI", "unknown"
        )

        result = workflow.dispatch("tap", {"x": 100, "y": 200}, external)

        self.assertFalse(result.ok)
        self.assertEqual(executor.calls, [])
        self.assertIn("外部应用", result.message)

    def test_新增任务巡查拒绝邀请分享类点击(self):
        executor = 假执行器()
        workflow = task.Workflow(
            replace(self.配置(), scan_extra_tasks=True), executor
        )
        workflow.phase = "extra_tasks"
        observation = task.Observation(
            b"", "", "",
            (
                task.Node(
                    "邀请好友得积分", "", "", "android.widget.TextView", False, True,
                    task.Bounds(40, 800, 500, 860),
                ),
            ),
            "WelfareWebActivity", "welfare",
        )

        result = workflow.dispatch("tap", {"x": 300, "y": 830}, observation)

        self.assertFalse(result.ok)
        self.assertEqual(executor.calls, [])

    def test_新增任务巡查预算耗尽后进入兑换(self):
        from yuanbao_daily.runner_loop import _PhaseAdvanced

        executor = 假执行器()
        workflow = task.Workflow(
            replace(self.配置(), scan_extra_tasks=True), executor
        )
        workflow.phase = "extra_tasks"
        workflow.extra_task_steps = task.EXTRA_TASK_STEP_LIMIT
        model = Mock()
        loop = task.TaskLoop(self.配置(), executor, workflow, model)
        observation = task.Observation(
            b"", "", "", (), "WelfareWebActivity", "welfare"
        )

        with self.assertRaises(_PhaseAdvanced):
            loop._select_action(observation, 1)

        self.assertEqual(workflow.phase, "open_exchange")
        self.assertTrue(workflow.extra_tasks_done)
        model.next_tool.assert_not_called()

    def test_本地入口失败后下一轮改用视觉模型(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "writing"
        model = Mock()
        model.next_tool.return_value = (
            "swipe",
            {"x1": 450, "y1": 900, "x2": 450, "y2": 400},
            "call-1",
        )
        loop = task.TaskLoop(self.配置(), executor, workflow, model)
        observation = task.Observation(
            b"", "", "", (), "WelfareWebActivity", "welfare"
        )
        workflow.dispatch = Mock(
            return_value=task.ToolResult(False, "任务入口点击后仍停留在福利中心")
        )

        loop._apply_result(
            1,
            observation,
            "state-1",
            (),
            task.Action("tap", {"x": 900, "y": 900}, None, True, True, ""),
        )
        action = loop._select_action(observation, 2)

        self.assertEqual(loop.visual_replan_attempts, 1)
        self.assertEqual(action.name, "swipe")
        self.assertFalse(action.use_local_action)
        model.next_tool.assert_called_once()

    def test_返回阶段视觉恢复失败后使用当前语义导航并推进状态(self):
        executor = 假执行器()
        executor._go_to_welfare = Mock(
            return_value=task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare")
        )
        workflow = task.Workflow(self.配置(), executor)
        workflow.daily_ability_done = True
        workflow.phase = "return"
        workflow.target = "question"
        workflow.recovering = True
        workflow.recover_phase = "return"
        workflow.recover_target = "question"
        result = workflow.dispatch(
            "tap",
            {"x": 100, "y": 100},
            task.Observation(b"", "", "", (), "HomeActivity", "chat"),
        )
        self.assertTrue(result.ok)
        self.assertIsNone(workflow.progress["question"])
        self.assertEqual(workflow.phase, "report")
        executor._go_to_welfare.assert_called_once_with()

    def test_返回阶段顶部入口未响应时按语义导航并推进状态(self):
        executor = 假执行器()
        executor._go_to_welfare = Mock(
            return_value=task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare")
        )
        workflow = task.Workflow(self.配置(), executor)
        workflow.daily_ability_done = True
        workflow.phase = "return"
        workflow.target = "question"
        workflow.expected_count = 1
        result = workflow.dispatch(
            "tap",
            {"x": 285, "y": 113},
            task.Observation(b"", "", "", (), "HomeActivity", "chat"),
        )
        self.assertTrue(result.ok)
        self.assertIsNone(workflow.progress["question"])
        self.assertEqual(workflow.phase, "report")
        executor._go_to_welfare.assert_called_once_with()

    def test_返回阶段已观测福利页时先进入报告阶段(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.daily_ability_done = True
        workflow.phase = "return"
        workflow.target = "question"
        workflow.expected_count = 1
        observation = task.Observation(b"", "", "", (), "WebBrowserActivity", "welfare")
        self.assertTrue(workflow.reconcile_return_to_welfare(observation))
        self.assertIsNone(workflow.progress["question"])
        self.assertEqual(workflow.phase, "report")

    def test_返回阶段仍在聊天首页时不推进报告(self):
        class 聊天首页执行器(假执行器):
            def execute(self, name, args):
                self.calls.append((name, args))
                return task.ToolResult(
                    True,
                    "仍在聊天首页",
                    {"stage": "app", "activity": "YBHomeActivityV2"},
                )

        workflow = task.Workflow(self.配置(), 聊天首页执行器())
        workflow.daily_ability_done = True
        workflow.phase = "return"
        workflow.target = "question"
        result = workflow.dispatch(
            "return_to_welfare",
            {},
            task.Observation(b"", "", "", (), "YBHomeActivityV2", "app"),
        )

        self.assertFalse(result.ok)
        self.assertEqual(workflow.phase, "return")
        self.assertIsNone(workflow.progress["question"])

    def test_执行器返回动作未确认福利Activity时失败(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor._go_to_welfare = Mock(
            return_value=task.Observation(
                b"", "", "", (), "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2", "app"
            )
        )
        executor._dismiss_reward_popup = Mock(return_value=False)
        executor.observe = Mock(return_value=executor._go_to_welfare.return_value)

        result = executor._do_return_to_welfare({})

        self.assertFalse(result.ok)
        self.assertIn("未确认已回到福利中心", result.message)

    def test_执行器返回福利Activity但无障碍树暂空时接受福利页(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor._go_to_welfare = Mock(
            return_value=task.Observation(
                b"screenshot", "", "", (),
                "com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
                "unknown",
            )
        )
        executor._dismiss_reward_popup = Mock(return_value=False)
        executor.observe = Mock(return_value=executor._go_to_welfare.return_value)

        result = executor._do_return_to_welfare({})

        self.assertTrue(result.ok)
        self.assertEqual(result.data["stage"], "welfare")

    def test_返回阶段默认使用本地语义导航(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "return"
        workflow.target = "question"
        self.assertFalse(workflow.requires_visual_navigation())

    def test_返回阶段存在底部我们入口时使用本地导航(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "return"
        observation = task.Observation(
            b"",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node content-desc="我们" class="android.widget.ImageView" '
                    'enabled="true" bounds="[744,1517][791,1564]" />'
                    '<node text="返回福利中心" enabled="true" bounds="[99,100][249,136]" />'
                    '</hierarchy>'
                )
            ),
            "HomeActivity",
            "chat",
        )
        self.assertEqual(
            workflow.semantic_visual_recovery_action(observation),
            ("return_to_welfare", {}),
        )

    def test_视觉重规划失败后使用当前返回福利语义控件(self):
        executor = 假执行器()
        executor._welfare_return_node = Mock(
            return_value=task.Node(
                "返回福利中心", "", "", "android.widget.TextView", False, True,
                task.Bounds(99, 100, 249, 136),
            )
        )
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "return"
        action = workflow.semantic_visual_recovery_action(
            task.Observation(
                b"", "", "", (),
                "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
                "chat",
            )
        )
        self.assertEqual(action, ("tap", {"x": 174, "y": 118}))

    def test_兑换入口离屏时重规划后交给本地语义导航(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "open_exchange"
        observation = task.Observation(
            b"",
            "",
            "",
            (
                task.Node(
                    "兑换商城",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(0, 0, 0, 0),
                    task.Bounds(0, 0, 1080, 1519),
                ),
                task.Node(
                    "邀请新用户",
                    "",
                    "",
                    "android.widget.TextView",
                    False,
                    True,
                    task.Bounds(480, 740, 600, 780),
                ),
            ),
            "com.tencent.hunyuan.app.chat/.biz.welfare.ui.WelfareWebActivity",
            "welfare",
        )

        action = workflow.semantic_visual_recovery_action(observation)

        self.assertEqual(action, ("open_exchange", {}))

    def test_返回福利语义控件与顶部控件重叠时选择安全区域(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width, executor.height = 900, 1600
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "return"
        observation = task.Observation(
            b"",
            "",
            "",
            tuple(
                task.parse_nodes(
                    '<hierarchy>'
                    '<node text="" clickable="true" enabled="true" bounds="[0,0][900,169]">'
                    '<node text="" clickable="true" enabled="true" bounds="[27,78][300,148]">'
                    '<node text="返回福利中心" clickable="false" enabled="true" bounds="[99,100][249,136]" />'
                    '</node>'
                    '</node>'
                    '<node text="" clickable="true" enabled="true" bounds="[0,65][101,146]" />'
                    '<node text="" clickable="true" enabled="true" bounds="[121,64][256,145]" />'
                    '<node text="快速思考" clickable="false" enabled="true" bounds="[121,108][201,137]" />'
                    '</hierarchy>'
                )
            ),
            "HomeActivity",
            "chat",
        )
        action = workflow.semantic_visual_recovery_action(observation)
        self.assertEqual(action, ("tap", {"x": 285, "y": 113}))

    def test_启动视觉导航误入外部窗口时先返回(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "navigate_welfare"
        action = workflow.semantic_visual_recovery_action(
            task.Observation(b"", "", "", (), "org.lineageos.jelly/.MainActivity", "app")
        )
        self.assertEqual(action, ("press_back", {}))

    def test_启动阶段发现返回福利入口时使用本地语义导航(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor._welfare_return_node = Mock(
            return_value=task.Node(
                "返回福利中心", "", "", "android.widget.TextView", False, True,
                task.Bounds(99, 100, 249, 136),
            )
        )
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "navigate_welfare"
        action = workflow.semantic_visual_recovery_action(
            task.Observation(
                b"", "", "", (),
                "com.tencent.hunyuan.app.chat/.home.v2.YBHomeActivityV2",
                "chat",
            )
        )
        self.assertEqual(action, ("return_to_welfare", {}))
        self.assertIsNone(workflow._valid_phase("return_to_welfare"))

    def test_卡住恢复动作只执行不推进业务状态(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "question"
        observation = task.Observation(b"", "", "", (), "", "welfare")
        workflow.note_recovery_attempt()
        result = workflow.dispatch("swipe", {"x1": 450, "x2": 450, "y1": 1200, "y2": 600, "duration_ms": 500}, observation)
        self.assertTrue(result.ok)
        # 恢复动作成功后退出恢复态，但阶段/目标/子状态保持不动，等下一步观察效果。
        self.assertFalse(workflow.recovering)
        self.assertEqual(workflow.phase, "open_target")
        self.assertEqual(workflow.target, "question")
        self.assertEqual(workflow.substate, {})
        self.assertEqual(
            executor.calls,
            [("swipe", {"x1": 450, "x2": 450, "y1": 1200, "y2": 600, "duration_ms": 500})],
        )

    def test_任务推进后清理恢复状态(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "open_target"
        workflow.target = "question"
        workflow.note_recovery_attempt()
        workflow._select_next()
        self.assertFalse(workflow.recovering)
        self.assertEqual(workflow.recover_attempts, 0)
        self.assertIsNone(workflow.recover_phase)

    def test_卡住恢复后本地入口按最新层级重新定位(self):
        """入口不再缓存坐标：恢复后仍按当前无障碍层级重新定位。"""
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.phase = "open_target"
        workflow.target = "writing"
        nodes = task.parse_nodes(
            '<hierarchy><node text="去写作" enabled="true" bounds="[747,1174][860,1228]" /></hierarchy>'
        )
        welfare = task.Observation(
            b"", "", "",
            nodes,
            "com.tencent.hunyuan.app.chat/com.tencent.yuanbao.mp.components.websdk.ext.ui.WebBrowserActivity",
            "welfare",
        )
        action = workflow._semantic_entry_action(welfare)
        self.assertIsNotNone(action)
        self.assertEqual(action[0], "tap")

        workflow.note_recovery_attempt()
        # 恢复期间由视觉模型按最新截图决策，运行器不再取本地入口。
        self.assertTrue(workflow.recovering)
        self.assertTrue(workflow.should_enter_recovery() is False)

    def test_本地幂等动作允许同画面有界重试(self):
        signature = task.action_signature("input_test_prompt", {})
        self.assertFalse(
            task.repeated_action_is_stuck(
                "input_test_prompt", signature, "same", signature, "same"
            )
        )
        tap_signature = task.action_signature("tap", {"x": 1, "y": 2})
        self.assertTrue(
            task.repeated_action_is_stuck(
                "tap", tap_signature, "same", tap_signature, "same"
            )
        )

    def test_文字任务轮次自动使用唯一测试短语标记(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "question"
        workflow.expected_count = 2
        observation = task.Observation(b"", "", "", (), "", "chat")
        result = workflow.dispatch("input_test_prompt", {}, observation)
        self.assertTrue(result.ok)
        self.assertEqual(len(executor.prompt_variants), 1)
        self.assertRegex(
            executor.prompt_variants[0],
            r"^question-2-run[0-9a-f]{8}$",
        )

    def test_已有固定文本时输入动作幂等推进到发送(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = self.配置()
        executor.prompt_variant = None
        executor.pending_generation = False
        executor.set_prompt_variant = Mock()
        executor._fixed_prompt = Mock(return_value="What is 23 plus 38?")
        executor._find_input = Mock(
            return_value=task.Node(
                "What is 23 plus 38?",
                "",
                "edConversationInput",
                "android.widget.EditText",
                True,
                True,
                task.Bounds(34, 1383, 883, 1484),
            )
        )
        workflow = task.Workflow(executor.config, executor)
        workflow.phase = "perform"
        workflow.target = "question"
        workflow.expected_count = 1
        observation = task.Observation(b"", "", "", (), "", "chat")

        result = workflow.dispatch("input_test_prompt", {}, observation)

        self.assertTrue(result.ok)
        self.assertTrue(workflow.substate["input"])

    def test_文字任务页面未增长时下一次改用新的测试短语(self):
        workflow = task.Workflow(self.配置(), 假执行器())
        workflow.daily_ability_done = True
        workflow.phase = "report"
        workflow.target = "question"
        workflow.expected_count = 1
        result = workflow.dispatch(
            "report_tasks",
            {
                "available_tasks": list(task.TASK_ORDER),
                "question": 0,
                "writing": 0,
                "image": 0,
                "photo_question": 0,
                "same_template": 0,
            },
            task.Observation(b"", "", "", (), "", "welfare"),
        )
        self.assertFalse(result.ok)
        self.assertEqual(workflow.prompt_retry_serial, 1)
        workflow.phase = "perform"
        workflow.substate = {}
        result = workflow.dispatch(
            "input_test_prompt", {}, task.Observation(b"", "", "", (), "", "chat")
        )
        self.assertTrue(result.ok)
        self.assertRegex(
            workflow.executor.prompt_variants[-1],
            rf"^question-1-run{workflow.prompt_session_nonce}-retry1$",
        )

    def test_图片选择器中禁止模型随意点击(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "photo_question"
        observation = task.Observation(b"", "", "", (), "", "picker")
        result = workflow.dispatch("tap", {"x": 100, "y": 200}, observation)
        self.assertFalse(result.ok)
        self.assertEqual(executor.calls, [])

    def test_相册优先点击可点击图片卡片容器(self):
        nodes = task.parse_nodes(
            '<hierarchy>'
            '<node class="android.view.View" clickable="true" enabled="true" '
            'bounds="[431,93][581,137]" />'
            '<node class="android.widget.RelativeLayout" clickable="true" enabled="true" '
            'bounds="[0,158][251,410]">'
            '<node class="android.widget.ImageView" clickable="false" enabled="true" '
            'bounds="[8,166][243,402]" />'
            '</node>'
            '</hierarchy>'
        )
        selected = task.ToolExecutor._picker_image_node(nodes)
        self.assertIsNotNone(selected)
        self.assertEqual(selected.bounds, task.Bounds(0, 158, 251, 410))

    def test_未选图时禁止提交图片任务(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "image"
        observation = task.Observation(b"", "", "", (), "", "image")
        result = workflow.dispatch("send_message", {}, observation)
        self.assertFalse(result.ok)
        self.assertEqual(executor.calls, [])

    def test_完整节点中的兑换成功证据不受压缩截断影响(self):
        nodes = (
            task.Node("", "恭喜兑换成功", "", "android.view.View", False, True, task.Bounds(0, 0, 1, 1)),
        )
        observation = task.Observation(b"", "", "", nodes, "", "exchange")
        self.assertTrue(task.ToolExecutor._has_exchange_success(observation))

    def test_拍题确认后有空输入框时先填测试文本(self):
        """新版拍题页确认图片后仍有输入框，必须先填文字再发送。"""
        executor = 假执行器()
        executor._find_send = Mock(return_value=task.Node(
            "", "", "send", "android.widget.Button", True, True,
            task.Bounds(900, 1300, 980, 1380),
        ))
        executor._find_input = Mock(return_value=task.Node(
            "", "", "edConversationInput", "android.widget.EditText", True, True,
            task.Bounds(50, 1250, 850, 1400),
        ))
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "photo_question"
        workflow.substate = {"image": True, "confirmed": True}
        observation = task.Observation(b"", "", "", (), "", "photo_question")
        self.assertEqual(workflow.expected_tool(observation), "input_test_prompt")

    def test_拍题确认图片后允许自动提交版本等待(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "perform"
        workflow.target = "photo_question"
        workflow.substate = {"image": True, "confirmed": True}
        observation = task.Observation(b"", "", "", (), "", "photo_question")
        result = workflow.dispatch("wait_5s", {}, observation)
        self.assertTrue(result.ok)
        self.assertEqual(executor.calls, [("wait_5s", {})])

    def test_拍题选图仍停留相机页时重新选图再确认(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.width = 900
        executor.height = 1600
        executor.pending_generation = False
        executor.device = SimpleNamespace(input=lambda *args: None)
        camera = task.Observation(
            b"", "", "", (),
            "com.tencent.hunyuan.app.chat/com.tencent.hunyuan.deps.camera.ui.activity.CameraCaptureActivity",
            "photo_question",
        )
        result_page = task.Observation(
            b"", "", "",
            (task.Node("确认", "", "", "android.widget.TextView", True, True, task.Bounds(863, 1258, 900, 1318)),),
            "com.tencent.hunyuan.app.chat/com.tencent.hunyuan.deps.camera.ui.activity.CameraResultActivity",
            "photo_preview",
        )
        executor.observe = Mock(side_effect=[camera, camera, result_page, result_page])
        executor._ensure_picker_image = Mock(
            return_value=task.ToolResult(True, "已重新选择图片", {"stage": "photo_preview"})
        )
        with patch("time.sleep"):
            result = executor.execute("confirm_image", {})
        self.assertTrue(result.ok)
        executor._ensure_picker_image.assert_called_once()

    def test_奖品记录顶部筛选标签不是使用成功证据(self):
        config = self.配置()
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.config = config
        card = task.Node("QQ超级会员3天卡", "", "", "android.widget.TextView", False, True, task.Bounds(139, 116, 750, 161))
        tab = task.Node("已使用", "", "", "android.widget.TextView", True, True, task.Bounds(390, 85, 489, 133))
        pending = task.Node("去使用", "", "", "android.widget.Button", True, True, task.Bounds(642, 205, 722, 250))
        observation = task.Observation(b"", "", "", (tab, card, pending), "", "prize_records")
        self.assertFalse(executor._has_reward_use_success(observation))
        used = task.Node("已使用", "", "", "android.widget.TextView", False, True, task.Bounds(139, 172, 210, 194))
        observation = task.Observation(b"", "", "", (tab, card, used), "", "prize_records")
        self.assertTrue(executor._has_reward_use_success(observation))

    def test_兑换成功弹窗按无障碍描述识别去使用(self):
        executor = task.ToolExecutor.__new__(task.ToolExecutor)
        executor.reward_card_name = "QQ超级会员3天卡"
        card = task.Node(
            "QQ超级会员3天卡", "", "", "android.widget.TextView", False, True, task.Bounds(330, 650, 650, 880)
        )
        use_button = task.Node(
            "", "去使用", "", "android.view.View", False, True, task.Bounds(251, 941, 615, 1035)
        )
        observation = task.Observation(b"", "", "", (card, use_button), "", "exchange")
        self.assertIs(executor._find_reward_use_button(observation), use_button)

    def test_福利中心硬性拦截永久忽略任务(self):
        executor = 假执行器()
        workflow = task.Workflow(self.配置(), executor)
        workflow.phase = "open_target"
        workflow.target = "writing"
        ignored = task.Node("去邀请", "", "", "android.widget.TextView", False, True, task.Bounds(622, 698, 717, 742))
        observation = task.Observation(b"", "", "", (ignored,), "", "welfare")
        result = workflow.dispatch("tap", {"x": 670, "y": 720}, observation)
        self.assertFalse(result.ok)
        self.assertEqual(executor.calls, [])

    def test_模型降级_json解析(self):
        self.assertEqual(
            task.VisionModel._parse_json_tool('{"action":"wait"}'),
            ("wait_5s", {}),
        )
        self.assertEqual(
            task.VisionModel._parse_json_tool('```json\n{"tool":"open_welfare","arguments":{}}\n```'),
            ("open_welfare", {}),
        )

    def test_工具参数非法时按同一截图有界重试(self):
        config = replace(self.配置(), max_retries=2, retry_cooldown_seconds=0)

        def response(arguments, call_id):
            call = SimpleNamespace(
                id=call_id,
                function=SimpleNamespace(name="tap", arguments=arguments),
            )
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(tool_calls=[call], content=None)
                    )
                ]
            )

        with patch("yuanbao_daily.vision.OpenAI", return_value=SimpleNamespace()):
            model = task.VisionModel(config)
        model._request = Mock(
            side_effect=[response("{broken", "bad-call"), response('{"x": 10, "y": 20}', "good-call")]
        )
        observation = task.Observation(b"image", "", "", (), "Activity", "app")
        name, args, call_id = model.next_tool(
            observation,
            "阶段=navigate_welfare",
            allowed_tools=task.VISUAL_NAVIGATION_TOOLS,
        )
        self.assertEqual((name, args, call_id), ("tap", {"x": 10, "y": 20}, "good-call"))
        self.assertEqual(model._request.call_count, 2)
        retry_messages = model._request.call_args_list[1].args[0]
        self.assertEqual(retry_messages[-1]["role"], "user")
        self.assertIn("JSON Schema", retry_messages[-1]["content"])

    def test_视觉模型设置有限请求超时(self):
        fake_client = SimpleNamespace()
        with patch("yuanbao_daily.vision.OpenAI", return_value=fake_client) as openai:
            task.VisionModel(self.配置())
        self.assertEqual(openai.call_args.kwargs["timeout"], 180)

    def test_视觉模型收到403时不重复重试(self):
        class 拒绝访问(Exception):
            status_code = 403

        config = replace(self.配置(), max_retries=3, retry_cooldown_seconds=0)
        with patch("yuanbao_daily.vision.OpenAI", return_value=SimpleNamespace()):
            model = task.VisionModel(config)
        calls = []

        def rejected_request():
            calls.append(1)
            raise 拒绝访问("Region not supported")

        with self.assertRaises(task.ModelAccessError):
            model._with_retries(rejected_request, "视觉模型调用")
        self.assertEqual(len(calls), 1)

    def test_同一页面复用截图并保留动作历史(self):
        class 请求记录器:
            def __init__(self):
                self.calls = []

            def __call__(self, **kwargs):
                self.calls.append(kwargs)
                call_id = f"call-{len(self.calls)}"
                call = SimpleNamespace(
                    id=call_id,
                    function=SimpleNamespace(name="wait_5s", arguments="{}"),
                )
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(tool_calls=[call], content=None)
                        )
                    ]
                )

        recorder = 请求记录器()
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=recorder))
        )
        with patch("yuanbao_daily.vision.OpenAI", return_value=fake_client):
            model = task.VisionModel(self.配置())
        observations = [
            task.Observation(
                b"png-same",
                f"xml-{index}",
                f"ui-{index}",
                (),
                f"Activity/{index}",
                "welfare",
            )
            for index in range(3)
        ]
        for index, observation in enumerate(observations):
            name, args, call_id = model.next_tool(observation, f"phase={index}")
            self.assertEqual((name, args), ("wait_5s", {}))
            model.record_tool_result(call_id, task.ToolResult(index != 1, f"result-{index}"))

        first, second, third = [item["messages"] for item in recorder.calls]
        self.assertEqual([item["role"] for item in first], ["system", "user"])
        self.assertEqual(
            [item["role"] for item in second],
            ["system", "user", "assistant", "user", "user"],
        )
        self.assertEqual(
            [item["role"] for item in third],
            ["system", "user", "assistant", "user", "user", "assistant", "user", "user"],
        )
        self.assertEqual(first[0]["content"], second[0]["content"])
        self.assertEqual(recorder.calls[0]["tools"], recorder.calls[1]["tools"])
        self.assertEqual(recorder.calls[1]["tools"], recorder.calls[2]["tools"])
        self.assertEqual(recorder.calls[0]["tool_choice"], "auto")
        self.assertEqual(recorder.calls[1]["tool_choice"], "auto")
        self.assertEqual(
            recorder.calls[0]["extra_body"], {"reasoning_effort": "xhigh"}
        )
        self.assertEqual(recorder.calls[1]["extra_body"], {"reasoning_effort": "xhigh"})
        self.assertIn("协议兼容说明", first[0]["content"])
        self.assertNotIn("phase=0", first[0]["content"])

        def image_blocks(messages):
            return [
                block
                for message in messages
                if isinstance(message.get("content"), list)
                for block in message["content"]
                if block.get("type") == "image_url"
            ]

        self.assertEqual(len(image_blocks(first)), 1)
        self.assertEqual(len(image_blocks(second)), 1)
        self.assertEqual(len(image_blocks(third)), 1)
        self.assertIn("ui-0", second[1]["content"][0]["text"])
        self.assertIn("ui-1", second[-1]["content"])
        self.assertIn("截图与上一轮相同", second[-1]["content"])
        self.assertIn("编排器已执行该动作；结果", second[-2]["content"])
        self.assertEqual(
            json.dumps(second[:4], ensure_ascii=False, sort_keys=True),
            json.dumps(third[:4], ensure_ascii=False, sort_keys=True),
        )

    def test_同页状态未变化时不重复发送上下文和UI(self):
        class 请求记录器:
            def __init__(self):
                self.calls = []

            def __call__(self, **kwargs):
                self.calls.append(kwargs)
                call = SimpleNamespace(
                    id=f"call-{len(self.calls)}",
                    function=SimpleNamespace(name="wait_5s", arguments="{}"),
                )
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(tool_calls=[call], content=None)
                        )
                    ]
                )

        recorder = 请求记录器()
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=recorder))
        )
        with patch("yuanbao_daily.vision.OpenAI", return_value=fake_client):
            model = task.VisionModel(self.配置())
        observation = task.Observation(
            b"png-same", "", "ui-very-large-shared", (), "Activity", "welfare"
        )
        for index in range(2):
            _, _, call_id = model.next_tool(
                observation, "phase=same"
            )
            model.record_tool_result(
                call_id, task.ToolResult(True, f"result-{index}")
            )

        status = recorder.calls[1]["messages"][-1]["content"]
        self.assertIn("编排状态与上一轮相同", status)
        self.assertIn("无障碍层级与上一轮相同", status)
        self.assertNotIn("phase=same", status)
        self.assertNotIn("ui-very-large-shared", status)
        self.assertIn("ui-very-large-shared", json.dumps(
            recorder.calls[0]["messages"], ensure_ascii=False
        ))

    def test_页面变化时归档旧页并只保留当前截图(self):
        class 请求记录器:
            def __init__(self):
                self.calls = []

            def __call__(self, **kwargs):
                # 深拷贝：请求列表与内部 transcript 共享消息字典，后续淘汰会
                # 就地改写旧截图；不拷贝就测不到“当时实际发出去的内容”。
                self.calls.append(copy.deepcopy(kwargs))
                call = SimpleNamespace(
                    id=f"call-{len(self.calls)}",
                    function=SimpleNamespace(name="wait_5s", arguments="{}"),
                )
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(tool_calls=[call], content=None)
                        )
                    ]
                )

        recorder = 请求记录器()
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=recorder))
        )
        with patch("yuanbao_daily.vision.OpenAI", return_value=fake_client):
            model = task.VisionModel(self.配置())
        for index, suffix in enumerate(("a", "b", "c")):
            observation = task.Observation(
                f"png-{suffix}".encode(),
                f"xml-{suffix}",
                f"ui-{suffix}",
                (),
                f"Activity/{suffix}",
                "welfare",
            )
            name, _, call_id = model.next_tool(observation, f"phase={suffix}")
            self.assertEqual(name, "wait_5s")
            model.record_tool_result(
                call_id, task.ToolResult(True, f"result-{suffix}")
            )

        first, second, third = [item["messages"] for item in recorder.calls]
        self.assertEqual([item["role"] for item in first], ["system", "user"])
        self.assertEqual(
            [item["role"] for item in second],
            ["system", "user", "assistant", "user", "user"],
        )
        self.assertEqual(
            [item["role"] for item in third],
            ["system", "user", "assistant", "user", "user", "assistant", "user", "user"],
        )
        # 旧页文字与截图都原样保留，只做追加，不改写任何已有消息。
        self.assertIn("result-a", json.dumps(second, ensure_ascii=False))
        self.assertIn("ui-a", json.dumps(second, ensure_ascii=False))
        self.assertIn("ui-b", second[-1]["content"][0]["text"])

        def image_count(messages):
            return sum(
                1
                for message in messages
                if isinstance(message.get("content"), list)
                for block in message["content"]
                if block.get("type") == "image_url"
            )

        # 历史截图必须留在前缀里：命中缓存后每多一张只多 1105×0.1 token，
        # 而删掉它要在中间改写消息，等于把整段前缀按全价重算。
        self.assertEqual(image_count(first), 1)
        self.assertEqual(image_count(second), 2)
        self.assertEqual(image_count(third), 3)

        def common_prefix(left, right):
            count = 0
            while (
                count < min(len(left), len(right))
                and left[count] == right[count]
            ):
                count += 1
            return count

        # 纯追加：上一轮请求的每一条都完整出现在下一轮的前缀里。
        self.assertEqual(common_prefix(first, second), len(first))
        self.assertEqual(common_prefix(second, third), len(second))

    def test_无动作页面不进入历史归档(self):
        class 请求记录器:
            def __init__(self):
                self.calls = []

            def __call__(self, **kwargs):
                self.calls.append(kwargs)
                call = SimpleNamespace(
                    id=f"call-{len(self.calls)}",
                    function=SimpleNamespace(name="wait_5s", arguments="{}"),
                )
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(tool_calls=[call], content=None)
                        )
                    ]
                )

        recorder = 请求记录器()
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=recorder))
        )
        with patch("yuanbao_daily.vision.OpenAI", return_value=fake_client):
            model = task.VisionModel(self.配置())
        first = task.Observation(
            b"png-loading", "", "ui-loading", (), "Activity/loading", "welfare"
        )
        second = task.Observation(
            b"png-welfare", "", "ui-welfare", (), "Activity/welfare", "welfare"
        )
        model.next_tool(first, "phase=loading")
        model.next_tool(second, "phase=welfare")

        # 追加式 transcript 不再产生 history 摘要；旧页内容留在序列里当前缀。
        self.assertEqual(model.history, [])
        self.assertEqual(
            [item["role"] for item in recorder.calls[1]["messages"]],
            ["system", "user", "user"],
        )
        self.assertEqual(
            recorder.calls[1]["messages"][: len(recorder.calls[0]["messages"])],
            recorder.calls[0]["messages"],
        )

    def test_跨阶段请求保持完整工具表和稳定历史前缀(self):
        class 请求记录器:
            def __init__(self):
                self.calls = []

            def __call__(self, **kwargs):
                self.calls.append(kwargs)
                call = SimpleNamespace(
                    id=f"call-{len(self.calls)}",
                    function=SimpleNamespace(name="wait_5s", arguments="{}"),
                )
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(tool_calls=[call], content=None)
                        )
                    ]
                )

        recorder = 请求记录器()
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=recorder))
        )
        with patch("yuanbao_daily.vision.OpenAI", return_value=fake_client):
            model = task.VisionModel(self.配置())
        tool_sets = [
            task.DAILY_ABILITY_TOOLS,
            task.VISUAL_NAVIGATION_TOOLS,
            frozenset({"report_tasks"}),
            None,
        ]
        for index, allowed_tools in enumerate(tool_sets):
            observation = task.Observation(
                f"png-{index}".encode(),
                f"xml-{index}",
                f"ui-{index}",
                (),
                f"Activity/{index}",
                "welfare",
            )
            name, args, call_id = model.next_tool(
                observation,
                f"phase={index}",
                allowed_tools=allowed_tools,
            )
            self.assertEqual((name, args), ("wait_5s", {}))
            model.record_tool_result(
                call_id, task.ToolResult(True, f"result-{index}")
            )

        for call in recorder.calls:
            self.assertEqual(call["tools"], task.TOOL_DEFINITIONS)
            self.assertEqual(call["tool_choice"], "auto")
            self.assertEqual(
                call["messages"][0]["content"],
                recorder.calls[0]["messages"][0]["content"],
            )
        for index, allowed_tools in enumerate(tool_sets):
            last_text = recorder.calls[index]["messages"][-1]["content"][0]["text"]
            if allowed_tools is None:
                self.assertNotIn("当前阶段只允许使用这些工具：", last_text)
            else:
                self.assertIn("当前阶段只允许使用这些工具：", last_text)
                for name in allowed_tools:
                    self.assertIn(name, last_text)
        for index in range(1, len(recorder.calls)):
            previous = recorder.calls[index - 1]["messages"]
            current = recorder.calls[index]["messages"]
            common = 0
            while (
                common < min(len(previous), len(current))
                and previous[common] == current[common]
            ):
                common += 1
            # 追加式 transcript：上一轮请求的全部消息（含截图）都应完整出现在
            # 下一轮请求的前缀里，没有任何内容被改写或插到中间。
            self.assertEqual(common, len(previous))

    def test_阶段错误后可强制唯一工具(self):
        class 请求记录器:
            def __init__(self):
                self.calls = []

            def __call__(self, **kwargs):
                self.calls.append(kwargs)
                call = SimpleNamespace(
                    id="forced-call",
                    function=SimpleNamespace(
                        name="report_tasks",
                        arguments=json.dumps(
                            {
                                "available_tasks": [
                                    "question",
                                    "writing",
                                    "image",
                                    "photo_question",
                                    "same_template",
                                ],
                                "question": 3,
                                "writing": 3,
                                "image": 3,
                                "photo_question": 3,
                                "same_template": 3,
                            }
                        ),
                    ),
                )
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(tool_calls=[call], content=None)
                        )
                    ]
                )

        recorder = 请求记录器()
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=recorder))
        )
        with patch("yuanbao_daily.vision.OpenAI", return_value=fake_client):
            model = task.VisionModel(self.配置())
        observation = task.Observation(b"png", "", "", (), "Activity", "welfare")
        expected = {
            "available_tasks": [
                "question",
                "writing",
                "image",
                "photo_question",
                "same_template",
            ],
            "question": 3,
            "writing": 3,
            "image": 3,
            "photo_question": 3,
            "same_template": 3,
        }
        self.assertEqual(
            model.next_tool(
                observation,
                "阶段=report",
                forced_tool="report_tasks",
                allowed_tools=frozenset({"report_tasks"}),
            )[:2],
            ("report_tasks", expected),
        )
        self.assertEqual(
            recorder.calls[0]["tool_choice"],
            {"type": "function", "function": {"name": "report_tasks"}},
        )
        self.assertEqual(
            [item["function"]["name"] for item in recorder.calls[0]["tools"]],
            [
                item["function"]["name"]
                for item in task.TOOL_DEFINITIONS
            ],
        )
        self.assertIn(
            "当前阶段只允许使用这些工具：report_tasks",
            recorder.calls[0]["messages"][-1]["content"][0]["text"],
        )

    def test_能力站阶段向模型提供固定主卡点击和体验接管工具(self):
        class 请求记录器:
            def __init__(self):
                self.calls = []

            def __call__(self, **kwargs):
                self.calls.append(kwargs)
                call = SimpleNamespace(
                    id="ability-open",
                    function=SimpleNamespace(
                        name="open_daily_ability",
                        arguments=json.dumps({"button_visible": True}),
                    ),
                )
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(tool_calls=[call], content=None)
                        )
                    ]
                )

        recorder = 请求记录器()
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=recorder))
        )
        with patch("yuanbao_daily.vision.OpenAI", return_value=fake_client):
            model = task.VisionModel(self.配置())
        observation = task.Observation(b"png", "", "", (), "Activity", "welfare")

        name, args, _ = model.next_tool(
            observation,
            "阶段=daily_ability",
            allowed_tools=task.DAILY_ABILITY_TOOLS,
        )

        self.assertEqual(name, "open_daily_ability")
        self.assertTrue(args["button_visible"])
        self.assertEqual(
            {entry["function"]["name"] for entry in recorder.calls[0]["tools"]},
            {
                entry["function"]["name"]
                for entry in task.TOOL_DEFINITIONS
            },
        )
        last_text = recorder.calls[0]["messages"][-1]["content"][0]["text"]
        self.assertIn("当前阶段只允许使用这些工具", last_text)
        for name in task.DAILY_ABILITY_TOOLS:
            self.assertIn(name, last_text)

if __name__ == "__main__":
    unittest.main()

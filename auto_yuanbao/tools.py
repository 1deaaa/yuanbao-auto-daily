"""精简工具契约：运行期间工具顺序与 schema 逐字节固定以最大化提示词前缀缓存命中率。"""

from __future__ import annotations

from typing import Any

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "act",
            "description": (
                "在设备上执行 1~5 个原子交互步骤。页面确定时可批量合并（如 [tap(输入框), type_short_prompt, tap(发送)]，"
                "输入后若后续点击底部原位（y>=0.68h）程序会自动收起软键盘，若点键盘上方（y<0.68h）则保持展开；或 [tap(菜单), sleep(1.0), tap(福利中心)] 一步回福利页）。"
                "滑动推荐直接用 {\"op\":\"swipe\",\"direction\":\"up\"}（up=看下方，down=回顶部）。坐标均为当前截图原始像素。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 5,
                        "items": {
                            "type": "object",
                            "properties": {
                                "op": {
                                    "type": "string",
                                    "enum": [
                                        "tap",
                                        "long_press",
                                        "swipe",
                                        "back",
                                        "sleep",
                                        "type_short_prompt",
                                        "type_text",
                                    ],
                                },
                                "x": {"type": "integer"},
                                "y": {"type": "integer"},
                                "x1": {"type": "integer"},
                                "y1": {"type": "integer"},
                                "x2": {"type": "integer"},
                                "y2": {"type": "integer"},
                                "direction": {
                                    "type": "string",
                                    "enum": ["up", "down", "left", "right"],
                                    "description": "swipe 快捷方向：up 表示手指向滑(浏览下方内容)，down 表示手指向下滑(回顶部)。",
                                },
                                "duration_ms": {"type": "integer", "minimum": 80, "maximum": 8000},
                                "seconds": {"type": "number", "minimum": 0.2, "maximum": 15},
                                "text": {
                                    "type": "string",
                                    "maxLength": 200,
                                    "description": "仅支持 ASCII 英文或数字；测试问答/写作严禁传中文，请直接改用 op='type_short_prompt'。",
                                },
                                "clear": {
                                    "type": "boolean",
                                    "description": "输入前是否整框清空；若框内已有'图片1'等附件芯片需追加文字应设为 false。",
                                },
                            },
                            "required": ["op"],
                            "additionalProperties": False,
                        },
                    },
                    "wait_settled": {
                        "type": "boolean",
                        "description": "执行完后自动等待页面动画或 AI 回复静止后再截下一帧；提交提问/写作/P图/拍题/模板时应设为 true。",
                    },
                    "note": {
                        "type": "string",
                        "maxLength": 80,
                        "description": "极简意图说明（15字以内），便于轨迹回放。",
                    },
                },
                "required": ["steps"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "push_test_image",
            "description": "向设备相册推送脱敏测试图片并刷新媒体库，供拍题/P图任务在相册首位直接选择。",
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inject_voice",
            "description": "按住当前截图中语音输入按钮的像素坐标 (x, y)，同时向麦克风注入短测试语音。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "duration_ms": {"type": "integer", "minimum": 800, "maximum": 8000},
                },
                "required": ["x", "y"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_phase",
            "description": "当前阶段目标已明确达成时推进到下一阶段：tasks 完成后推进到 exchange，兑换与使用完成后推进到 home。",
            "parameters": {
                "type": "object",
                "properties": {
                    "next_phase": {
                        "type": "string",
                        "enum": ["exchange", "home"],
                    },
                    "summary": {"type": "string", "maxLength": 160},
                },
                "required": ["next_phase", "summary"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "confirm_redeem",
            "description": (
                "不可逆兑换专用工具：仅当页面清晰显示目标商品（如 QQ超级会员3天卡）且积分足够时调用。"
                "程序会硬校验商品名称与积分后再点击确认坐标 (x, y)。严禁对绿钻/黄钻/其他商品调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "product_name": {"type": "string", "maxLength": 80},
                    "points": {"type": "integer", "minimum": 0},
                    "cost": {"type": "integer", "minimum": 1},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                },
                "required": ["product_name", "points", "cost", "x", "y"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "skip_redeem",
            "description": "确认积分不足、目标卡已售罄或今日已兑换时调用，安全跳过兑换并推进到 home 阶段。",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "maxLength": 120},
                    "points": {"type": "integer", "minimum": 0},
                    "cost": {"type": "integer", "minimum": 0},
                },
                "required": ["reason"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "need_human",
            "description": "遇到登录、短信验证码、扫码、图形验证码/滑块、协议/风控弹窗或应用崩溃无法继续时立即调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "maxLength": 160},
                },
                "required": ["reason"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "zoom_in",
            "description": "当目标按钮过小、文字密集或边界难以看清时调用：仅无损放大整屏全局坐标 (x, y) 周边区域并叠加更细全局标尺，不操作设备。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "note": {"type": "string", "maxLength": 60},
                },
                "required": ["x", "y"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "所有任务已完成、兑换已使用或安全跳过，且页面已返回元宝主界面后调用以结束本轮。",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "maxLength": 200},
                },
                "required": ["summary"],
                "additionalProperties": False,
            },
        },
    },
]

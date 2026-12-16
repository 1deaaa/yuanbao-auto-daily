"""双模式共享视觉交互与安全动作核心：同时供 API 代理循环与通用 Agent CLI 调用。"""

from __future__ import annotations

import hashlib
import time
from dataclasses import replace
from typing import Any

from .config import TARGET_PACKAGE, Config
from .device import AdbDevice, generate_connectivity_prompt
from .guardrails import (
    DailyState,
    Guardrails,
    is_package_allowed,
    validate_exchange_transition,
    validate_redeem_request,
)
from .models import ScreenFrame, ToolResult
from .vision import render_zoom_crop


def should_hide_keyboard_after_typing(
    raw_steps: list[Any],
    current_idx: int,
    was_keyboard_shown: bool,
    image_height: int,
) -> bool:
    """根据后续首个 tap 的纵坐标决定输入后是否收起软键盘，避免底部或键盘上方发送按钮落空。"""
    if was_keyboard_shown:
        return False
    next_tap = next(
        (nxt for nxt in raw_steps[current_idx:5] if isinstance(nxt, dict) and nxt.get("op") == "tap"),
        None,
    )
    if next_tap is None:
        return False
    try:
        next_y = int(next_tap["y"])
    except (KeyError, TypeError, ValueError):
        return False
    # 后续点击落在底部区域（>= 0.68*h）说明按收起键盘后坐标点击；落在键盘上方则保留键盘展开
    return next_y >= round(image_height * 0.68)


class ActionToolkit:
    """封装交互原子连招、包名围栏、兑换硬锁、阶段校验与帧差自纠放大。"""

    def __init__(
        self,
        config: Config,
        device: AdbDevice,
        state: DailyState,
        guardrails: Guardrails,
    ):
        self.config = config
        self.device = device
        self.state = state
        self.guardrails = guardrails
        self.last_tap_points: list[tuple[int, int]] = []
        self.last_swipe_dir: str | None = None
        self.pending_zoom_center: tuple[int, int] | None = None
        self.last_raw_jpeg: bytes | None = None

    def phase_instruction(self, step: int | None = None) -> str:
        """构建极简动态状态提示，供 API 前缀末尾追加或 CLI 状态摘要使用。"""
        phase = self.state.phase
        if phase == "tasks":
            extra = "包含安全新增任务" if self.config.scan_extra_tasks else "仅固定每日任务"
            goal = (
                f"当前阶段=tasks（目标：进入福利中心完成全部应用内可做任务，{extra}，"
                "严禁邀请/分享/外跳/支付；全部完成后调 mark_phase(next_phase='exchange')）。"
            )
        elif phase == "exchange":
            goal = (
                f"当前阶段=exchange（目标：进入兑换商城，仅核验并兑换“{self.config.card_name}”。"
                "积分不足/售罄/今日已兑立即调 skip_redeem；确认兑换前必须调 confirm_redeem；"
                "兑换并在奖品记录使用成功后调 mark_phase(next_phase='home')）。"
            )
        else:
            goal = "当前阶段=home（目标：退回元宝聊天首页或主界面后立即调用 finish）。"

        parts = []
        if step is not None:
            parts.append(f"步数={step}/{self.config.max_steps}")
        if self.state.last_summary:
            parts.append(f"上次进度={self.state.last_summary[:80]}")
        return f"{goal}\n{' | '.join(parts)}" if parts else goal

    def type_with_options(
        self, text: str, *, clear_existing: bool, hide_keyboard: bool
    ) -> None:
        """向聚焦输入框录入文本，兼容仅实现基础签名的测试桩设备。"""
        try:
            self.device.clear_and_type(
                text,
                hide_keyboard=hide_keyboard,
                clear_existing=clear_existing,
            )
        except TypeError:
            try:
                self.device.clear_and_type(text, hide_keyboard=hide_keyboard)
            except TypeError:
                self.device.clear_and_type(text)

    def execute_act(
        self, args: dict[str, Any], frame: ScreenFrame
    ) -> tuple[ToolResult, list[tuple[int, int, str]]]:
        """执行 1~5 个原子动作并套用包名围栏与静止等待。"""
        raw_steps = args.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            return ToolResult(False, "act 缺少有效 steps 列表"), []

        markers: list[tuple[int, int, str]] = []
        executed_notes: list[str] = []
        kb_fn = getattr(self.device, "is_keyboard_visible", None)
        was_keyboard_shown = bool(kb_fn()) if callable(kb_fn) else False

        for idx, item in enumerate(raw_steps[:5], start=1):
            if not isinstance(item, dict):
                return ToolResult(False, f"第 {idx} 个动作格式非法"), markers
            op = str(item.get("op", "")).strip()
            if op == "tap":
                if "x" not in item or "y" not in item:
                    return ToolResult(False, f"第 {idx} 步 tap 缺少坐标 x/y"), markers
                ix, iy = int(item["x"]), int(item["y"])
                dx, dy = frame.to_device_xy(ix, iy)
                markers.append((ix, iy, "tap"))
                self.device.tap(dx, dy)
                executed_notes.append(f"tap({ix},{iy})")
                time.sleep(0.35)
            elif op == "long_press":
                if "x" not in item or "y" not in item:
                    return ToolResult(False, f"第 {idx} 步 long_press 缺少坐标 x/y"), markers
                ix, iy = int(item["x"]), int(item["y"])
                dur = int(item.get("duration_ms", 1800))
                dx, dy = frame.to_device_xy(ix, iy)
                markers.append((ix, iy, "hold"))
                self.device.long_press(dx, dy, duration_ms=dur)
                executed_notes.append(f"long_press({ix},{iy},{dur}ms)")
                time.sleep(0.35)
            elif op == "swipe":
                dur = int(item.get("duration_ms", 420))
                direction = str(item.get("direction", "")).strip().lower()
                w, h = frame.image_width, frame.image_height
                if direction in {"up", "down", "left", "right"}:
                    swipe_dir = direction
                    if direction == "up":
                        x1, y1, x2, y2 = w // 2, round(h * 0.78), w // 2, round(h * 0.24)
                    elif direction == "down":
                        x1, y1, x2, y2 = w // 2, round(h * 0.24), w // 2, round(h * 0.78)
                    elif direction == "left":
                        x1, y1, x2, y2 = round(w * 0.8), h // 2, round(w * 0.2), h // 2
                    else:
                        x1, y1, x2, y2 = round(w * 0.2), h // 2, round(w * 0.8), h // 2
                elif "y1" in item and "y2" in item:
                    x1 = int(item.get("x1", item.get("x", w // 2)))
                    x2 = int(item.get("x2", x1))
                    y1, y2 = int(item["y1"]), int(item["y2"])
                    swipe_dir = "up" if y2 < y1 else ("down" if y2 > y1 else "horizontal")
                elif "x1" in item and "x2" in item:
                    y1 = int(item.get("y1", item.get("y", h // 2)))
                    y2 = int(item.get("y2", y1))
                    x1, x2 = int(item["x1"]), int(item["x2"])
                    swipe_dir = "left" if x2 < x1 else ("right" if x2 > x1 else "horizontal")
                else:
                    swipe_dir = "up"
                    x1, y1, x2, y2 = w // 2, round(h * 0.78), w // 2, round(h * 0.24)
                dx1, dy1 = frame.to_device_xy(x1, y1)
                dx2, dy2 = frame.to_device_xy(x2, y2)
                markers.append((x1, y1, f"swipe:{swipe_dir}"))
                self.device.swipe(dx1, dy1, dx2, dy2, duration_ms=dur)
                executed_notes.append(f"swipe({x1},{y1}->{x2},{y2})")
                time.sleep(0.45)
            elif op == "back":
                self.device.press_back()
                executed_notes.append("back")
                time.sleep(0.45)
            elif op == "sleep":
                sec = max(0.2, min(15.0, float(item.get("seconds", 1.5))))
                time.sleep(sec)
                executed_notes.append(f"sleep({sec:.1f}s)")
            elif op in {"type_short_prompt", "type_text"}:
                if op == "type_short_prompt":
                    text = generate_connectivity_prompt()
                    note = "type_short_prompt"
                else:
                    text = str(item.get("text", "")).strip()
                    if not text:
                        return ToolResult(False, f"第 {idx} 步 type_text 内容为空"), markers
                    if not any(32 < ord(ch) < 127 for ch in text):
                        return (
                            ToolResult(
                                False,
                                "type_text 仅支持英文/数字；发送测试文本请直接改用 op='type_short_prompt'",
                            ),
                            markers,
                        )
                    note = f"type_text(len={len(text)})"
                clear_existing = bool(item.get("clear", True))
                hide_keyboard = should_hide_keyboard_after_typing(
                    raw_steps, idx, was_keyboard_shown, frame.image_height
                )
                self.type_with_options(
                    text,
                    clear_existing=clear_existing,
                    hide_keyboard=hide_keyboard,
                )
                executed_notes.append(note)
                time.sleep(0.3)
            else:
                return ToolResult(False, f"不支持的动作 op={op}"), markers

        if args.get("wait_settled") is True:
            waited = self.device.wait_settled(timeout=self.config.generation_wait_timeout)
            executed_notes.append(f"settled({waited:.1f}s)")
        else:
            # 留足 1.0s 让侧边抽屉/弹窗/路由动画完全展开，避免半动画截屏导致重复点击
            time.sleep(1.0)

        # 包名围栏硬校验：误跳外部 App（微信/QQ/浏览器/应用商店等）或误退桌面立即拉回元宝
        pkg, _ = self.device.foreground_info()
        if not is_package_allowed(pkg):
            is_launcher = "launcher" in pkg.lower()
            if not is_launcher:
                self.device.press_back()
                time.sleep(0.5)
            self.device.launch_app(TARGET_PACKAGE)
            time.sleep(1.5)
            hint = (
                f"误触系统返回手势退回桌面（{pkg}），已重新拉回元宝；禁止从屏幕左边缘右滑，打开菜单请直接点击左上角图标"
                if is_launcher
                else f"包名围栏拦截：操作跳出到了外部应用 {pkg}，已强制拉回元宝；禁止再点该外部入口"
            )
            return (
                ToolResult(
                    False,
                    hint,
                    {"blocked_external_package": pkg},
                ),
                markers,
            )

        return (
            ToolResult(
                True,
                f"已执行：{' -> '.join(executed_notes)}",
                {"foreground_package": pkg},
            ),
            markers,
        )

    def dispatch_tool(
        self, name: str, args: dict[str, Any], frame: ScreenFrame
    ) -> tuple[ToolResult, list[tuple[int, int, str]], str | None]:
        """执行单个工具；第三个返回值为终态信号（'finish' | 'need_human' | None）。"""
        if name == "act":
            res, markers = self.execute_act(args, frame)
            return res, markers, None

        if name == "push_test_image":
            remote = self.device.push_test_image(self.config.test_image_path)
            return ToolResult(True, f"测试图片已推送至相册首位：{remote}"), [], None

        if name == "inject_voice":
            if "x" not in args or "y" not in args:
                return ToolResult(False, "inject_voice 缺少坐标 x/y"), [], None
            ix, iy = int(args["x"]), int(args["y"])
            dur = int(args.get("duration_ms", 2500))
            dx, dy = frame.to_device_xy(ix, iy)
            injected = self.device.inject_voice(dx, dy, dur, self.config.test_audio_path)
            waited = self.device.wait_settled(timeout=self.config.generation_wait_timeout)
            msg = (
                f"已按住语音按钮({ix},{iy})并注入测试音频，等待静止 {waited:.1f}s"
                if injected
                else f"已按住语音按钮({ix},{iy})（无音频回环，仅长按），等待静止 {waited:.1f}s"
            )
            return ToolResult(True, msg), [(ix, iy, "voice")], None

        if name == "mark_phase":
            next_phase = str(args.get("next_phase", "")).strip()
            summary = str(args.get("summary", "")).strip()
            if next_phase == "exchange":
                guard = validate_exchange_transition(summary)
                if guard is not None:
                    return guard, [], None
                self.state.tasks_done = True
                self.state.phase = "exchange"
                self.state.last_summary = summary
                self.state.save(self.config.state_path)
                return ToolResult(True, f"已确认任务完成并进入 exchange 阶段：{summary}"), [], None
            if next_phase == "home":
                if self.state.exchange_status == "pending":
                    return (
                        ToolResult(
                            False,
                            "尚未通过 confirm_redeem 完成兑换或通过 skip_redeem 跳过，不能进入 home 阶段",
                        ),
                        [],
                        None,
                    )
                self.state.phase = "home"
                self.state.last_summary = summary
                self.state.save(self.config.state_path)
                return ToolResult(True, f"已进入 home 收尾阶段：{summary}"), [], None
            return ToolResult(False, f"不支持的目标阶段：{next_phase}"), [], None

        if name == "confirm_redeem":
            product_name = str(args.get("product_name", ""))
            points = int(args.get("points", 0))
            cost = int(args.get("cost", 0))
            ix, iy = int(args.get("x", -1)), int(args.get("y", -1))
            if ix < 0 or iy < 0:
                return ToolResult(False, "confirm_redeem 缺少有效点击坐标 x/y"), [], None
            err = validate_redeem_request(
                target_card_name=self.config.card_name,
                product_name=product_name,
                points=points,
                cost=cost,
            )
            if err is not None:
                return err, [], None
            dx, dy = frame.to_device_xy(ix, iy)
            self.device.tap(dx, dy)
            time.sleep(1.5)
            self.state.exchange_status = "redeemed"
            self.state.last_summary = f"已确认兑换 {product_name}（{points}/{cost}）"
            self.state.save(self.config.state_path)
            return (
                ToolResult(
                    True,
                    f"已通过安全核验并点击确认兑换：{product_name}（余额 {points} / 价格 {cost}）；"
                    "请继续进入奖品记录完成绑定账号使用后再调 mark_phase(next_phase='home')",
                ),
                [(ix, iy, "redeem")],
                None,
            )

        if name == "skip_redeem":
            reason = str(args.get("reason", "不满足兑换条件")).strip()
            self.state.exchange_status = "skipped"
            self.state.phase = "home"
            self.state.last_summary = f"已安全跳过兑换：{reason}"
            self.state.save(self.config.state_path)
            return ToolResult(True, f"已安全跳过兑换并转入 home 阶段：{reason}"), [], None

        if name == "need_human":
            reason = str(args.get("reason", "需要人工介入")).strip()
            return ToolResult(False, f"需要人工处理：{reason}"), [], "need_human"

        if name == "zoom_in":
            if "x" not in args or "y" not in args:
                return ToolResult(False, "zoom_in 缺少坐标 x/y"), [], None
            ix = max(0, min(frame.image_width - 1, int(args["x"])))
            iy = max(0, min(frame.image_height - 1, int(args["y"])))
            note = str(args.get("note", "")).strip()
            self.pending_zoom_center = (ix, iy)
            desc = f"（{note}）" if note else ""
            return (
                ToolResult(
                    True,
                    f"已安排局部无损放大 ({ix},{iy}){desc}；请直接读取下张放大图上的全局刻度完成操作",
                ),
                [(ix, iy, "zoom")],
                None,
            )

        if name == "finish":
            check = self.guardrails.check_finish_allowed()
            if check is not None:
                return check, [], None
            summary = str(args.get("summary", "每日任务已完成")).strip()
            self.state.last_summary = summary
            self.state.save(self.config.state_path)
            return ToolResult(True, summary), [], "finish"

        return ToolResult(False, f"未知工具：{name}"), [], None

    def prepare_observation_frame(
        self, frame: ScreenFrame, raw_jpeg: bytes, status_text: str
    ) -> tuple[ScreenFrame, str, bool]:
        """按优先级构造观测帧：主动 ZoomCrop / 未命中自动放大标注 / 滑动边界告警。"""
        if self.pending_zoom_center is not None:
            zx, zy = self.pending_zoom_center
            self.pending_zoom_center = None
            zoom_jpeg, (gx0, gy0, gx1, gy1) = render_zoom_crop(frame, zx, zy)
            return (
                replace(
                    frame,
                    jpeg_bytes=zoom_jpeg,
                    image_sha256=hashlib.sha256(zoom_jpeg).hexdigest(),
                ),
                status_text
                + (
                    f"\n🔍 【局部无损放大】当前展示整屏 x=[{gx0}..{gx1}]、y=[{gy0}..{gy1}] 区域；"
                    "图中刻度与四边数字均为整屏全局坐标，请直接读标尺点击，勿按局部图像素换算！"
                ),
                True,
            )

        if (
            self.last_tap_points
            and self.last_raw_jpeg is not None
            and AdbDevice.frame_diff_mad(self.last_raw_jpeg, raw_jpeg) < 1.5
        ):
            focus_x, focus_y = self.last_tap_points[-1]
            zoom_jpeg, (gx0, gy0, gx1, gy1) = render_zoom_crop(
                frame, focus_x, focus_y, missed_points=self.last_tap_points[:3]
            )
            pts_desc = "、".join(f"({mx},{my})" for mx, my in self.last_tap_points[:3])
            return (
                replace(
                    frame,
                    jpeg_bytes=zoom_jpeg,
                    image_sha256=hashlib.sha256(zoom_jpeg).hexdigest(),
                ),
                status_text
                + (
                    f"\n⚠️ 上次点击 {pts_desc} 后画面几乎无变化（可能点偏），"
                    f"已自动局部无损放大落点周边 x=[{gx0}..{gx1}]、y=[{gy0}..{gy1}] 并用红色圆圈十字标出刚才的实际落点；"
                    "请先核对目标是否已变为灰色“已使用”/“已完成”（若是则说明上次点击已生效，直接推进下一步勿重按），否则对照图中全局刻度修正坐标后再点！"
                ),
                True,
            )

        if (
            self.last_swipe_dir
            and self.last_raw_jpeg is not None
            and AdbDevice.frame_diff_mad(self.last_raw_jpeg, raw_jpeg) < 1.5
        ):
            return (
                frame,
                status_text
                + (
                    f"\n⚠️ 上次滑动（{self.last_swipe_dir}）后画面几乎无变化，说明已到达页面边界，"
                    "严禁继续同方向空滑！请停留在当前区域检查可做任务或反向滑动。"
                ),
                False,
            )

        return frame, status_text, False

    def record_post_action_intent(
        self,
        name: str,
        args: dict[str, Any],
        result: ToolResult,
        markers: list[tuple[int, int, str]],
        raw_jpeg: bytes,
    ) -> None:
        """记录本轮 tap / swipe 意图，供下一帧判断是否触发 ZoomClick 自纠或边界提醒。"""
        self.last_raw_jpeg = raw_jpeg
        tap_pts = [(x, y) for x, y, kind in markers if kind == "tap"]
        has_typing = name == "act" and any(
            isinstance(s, dict) and s.get("op") in {"type_short_prompt", "type_text"}
            for s in (args.get("steps") or [])
        )
        swipe_dirs = [
            kind.split(":", 1)[1] for _, _, kind in markers if kind.startswith("swipe")
        ]
        if name == "act" and result.ok and tap_pts and not has_typing:
            self.last_tap_points = tap_pts
            self.last_swipe_dir = None
        elif name == "act" and result.ok and swipe_dirs and not has_typing:
            self.last_tap_points = []
            self.last_swipe_dir = swipe_dirs[-1]
        else:
            self.last_tap_points = []
            self.last_swipe_dir = None

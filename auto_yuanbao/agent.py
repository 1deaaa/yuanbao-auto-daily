"""核心纯视觉代理主循环（API 自编排模式）：3 阶段编排、预算与异常保护。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import EXIT_MANUAL_ACTION, EXIT_OK, EXIT_RETRY_EXCEEDED, TARGET_PACKAGE, Config
from .device import AdbDevice, AdbError
from .guardrails import DailyState, Guardrails
from .models import StepRecord, ToolResult, UsageSummary
from .report import write_html_report
from .toolkit import ActionToolkit
from .vlm import TransientVlmError, VlmClient, VlmError

TRANSIENT_MAX_RETRIES = 6


@dataclass
class RunOutcome:
    """一轮运行的最终结果与退出码。"""

    exit_code: int
    status: str
    summary: str
    usage: UsageSummary
    report_path: Path | None = None


class DailyAgent:
    """纯视觉元宝每日任务 API 代理。"""

    def __init__(
        self,
        config: Config,
        device: AdbDevice,
        vlm: VlmClient,
    ):
        self.config = config
        self.device = device
        self.vlm = vlm
        self.state = DailyState.load(config.state_path, config.timezone_name)
        self.guardrails = Guardrails(config, self.state)
        self.toolkit = ActionToolkit(config, device, self.state, self.guardrails)
        self.steps: list[StepRecord] = []
        self._transient_streak = 0
        self._gateway_down_since: float | None = None
        self._format_error_streak = 0

    def _phase_instruction(self, step: int) -> str:
        """构建极简动态状态提示，放在最新观测末尾，不污染固定前缀。"""
        base = self.toolkit.phase_instruction(step=None)
        hint = f"步数={step}/{self.config.max_steps} | 成本={self.vlm.usage_summary.cost_units:.0f}/{self.config.max_cost_units:.0f}"
        if self.state.last_summary:
            hint += f" | 上次进度={self.state.last_summary[:80]}"
        return f"{base}\n{hint}"

    def run(self) -> RunOutcome:
        """驱动完整每日任务主循环。"""
        started_dt = datetime.now(ZoneInfo(self.config.timezone_name))
        started_mono = time.monotonic()

        # 启动前确定性机械准备：预授相机/相册/麦克风权限 + 预推测试图片到相册首位
        grant_fn = getattr(self.device, "grant_runtime_permissions", None)
        if callable(grant_fn):
            grant_fn(TARGET_PACKAGE)
        if self.config.test_image_path.is_file():
            try:
                self.device.push_test_image(self.config.test_image_path)
            except AdbError:
                pass

        self.device.launch_app(TARGET_PACKAGE)
        # 等待冷启开屏页越过纯白 Logo 进入主界面，避免首轮浪费 VLM 请求在等待开屏上
        wait_launched = getattr(self.device, "wait_app_launched", None)
        if callable(wait_launched):
            wait_launched(TARGET_PACKAGE, timeout=22.0)
        else:
            self.device.wait_settled(timeout=18.0)

        final_code = EXIT_RETRY_EXCEEDED
        final_status = "ABORTED"
        final_summary = "未完成"

        try:
            for step in range(1, self.config.max_steps + 1):
                budget_err = self.guardrails.check_budget(step, self.vlm.usage_summary)
                if budget_err:
                    final_code = EXIT_RETRY_EXCEEDED
                    final_status = "BUDGET_STOP"
                    final_summary = budget_err
                    break

                step_t0 = time.monotonic()
                try:
                    frame = self.device.capture_frame()
                except AdbError as exc:
                    final_code = EXIT_RETRY_EXCEEDED
                    final_status = "ADB_ERROR"
                    final_summary = f"第 {step} 步截屏失败：{exc}"
                    break

                stale_err = self.guardrails.track_screen_progress(frame.image_sha256)
                if stale_err:
                    final_code = EXIT_RETRY_EXCEEDED
                    final_status = "STALLED"
                    final_summary = stale_err
                    break

                raw_jpeg = frame.jpeg_bytes
                status_text = self._phase_instruction(step)
                frame_for_vlm, status_text, _ = self.toolkit.prepare_observation_frame(
                    frame, raw_jpeg, status_text
                )

                try:
                    name, args, call_id, usage = self.vlm.decide_next(frame_for_vlm, status_text)
                    self._transient_streak = 0
                    self._gateway_down_since = None
                    self._format_error_streak = 0
                except TransientVlmError as exc:
                    self._transient_streak += 1
                    if self._gateway_down_since is None:
                        self._gateway_down_since = time.monotonic()
                    down_s = time.monotonic() - self._gateway_down_since
                    print(
                        f"步骤 {step}：网关瞬态故障（{self._transient_streak}/{TRANSIENT_MAX_RETRIES}，已持续 {down_s:.0f}s）：{exc}"
                    )
                    if (
                        self._transient_streak > TRANSIENT_MAX_RETRIES
                        or down_s > self.config.gateway_down_budget_seconds
                    ):
                        final_code = EXIT_RETRY_EXCEEDED
                        final_status = "GATEWAY_DOWN"
                        final_summary = f"网关持续不可用：{exc}"
                        break
                    wait = min(60, 8 * (2 ** (self._transient_streak - 1)))
                    time.sleep(wait)
                    continue
                except VlmError as exc:
                    self._format_error_streak += 1
                    print(f"步骤 {step}：模型决策异常（第 {self._format_error_streak}/3 次）：{exc}")
                    if self._format_error_streak >= 3:
                        final_code = EXIT_RETRY_EXCEEDED
                        final_status = "VLM_ERROR"
                        final_summary = str(exc)
                        break
                    continue

                try:
                    result, markers, terminal = self.toolkit.dispatch_tool(name, args, frame)
                except AdbError as exc:
                    result = ToolResult(False, f"设备操作异常：{exc}")
                    markers = []
                    terminal = None

                self.toolkit.record_post_action_intent(name, args, result, markers, raw_jpeg)
                self.vlm.record_tool_result(call_id, result)
                elapsed = time.monotonic() - step_t0

                self.steps.append(
                    StepRecord(
                        step=step,
                        phase=self.state.phase,
                        tool_name=name,
                        tool_args=args,
                        ok=result.ok,
                        message=result.message,
                        usage=usage,
                        jpeg_bytes=frame.jpeg_bytes,
                        image_width=frame.image_width,
                        image_height=frame.image_height,
                        foreground_package=frame.foreground_package,
                        markers=markers,
                        elapsed_s=elapsed,
                    )
                )

                hit_pct = (
                    usage.cached_tokens * 100 / usage.prompt_tokens
                    if usage.prompt_tokens > 0
                    else 0.0
                )
                print(
                    f"步骤 {step:02d} [{self.state.phase}] {name} "
                    f"{'OK' if result.ok else 'FAIL'} ({elapsed:.1f}s) | "
                    f"in={usage.prompt_tokens}(hit {hit_pct:.0f}%) out={usage.completion_tokens} "
                    f"cost={usage.cost_units:.0f} | {result.message[:100]}"
                )

                if terminal == "finish":
                    final_code = EXIT_OK
                    final_status = "SUCCESS"
                    final_summary = result.message
                    break
                if terminal == "need_human":
                    final_code = EXIT_MANUAL_ACTION
                    final_status = "MANUAL_REQUIRED"
                    final_summary = result.message
                    break
            else:
                final_code = EXIT_RETRY_EXCEEDED
                final_status = "MAX_STEPS"
                final_summary = f"达到最大步数 {self.config.max_steps} 仍未完成"
        finally:
            total_elapsed = time.monotonic() - started_mono
            report_path = write_html_report(
                self.config.report_dir,
                instance_name=self.config.instance_name,
                status=final_status,
                summary_text=final_summary,
                usage=self.vlm.usage_summary,
                steps=self.steps,
                started_at=started_dt,
                elapsed_s=total_elapsed,
            )
            print(
                f"本轮结束 [{final_status}] 退出码={final_code} | "
                f"请求={self.vlm.usage_summary.requests} "
                f"命中率={self.vlm.usage_summary.cache_hit_rate * 100:.1f}% "
                f"总成本={self.vlm.usage_summary.cost_units:.0f} "
                f"耗时={total_elapsed:.1f}s | 回放={report_path}"
            )

        return RunOutcome(
            exit_code=final_code,
            status=final_status,
            summary=final_summary,
            usage=self.vlm.usage_summary,
            report_path=report_path,
        )

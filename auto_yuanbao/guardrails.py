"""不变核硬守卫：包名围栏、兑换二次硬锁、成本/停滞熔断与轻量当日状态。

页面结构和任务形式可以任意变化，但以下安全与成本底线由代码硬保障，绝不依赖提示词自觉。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import TARGET_PACKAGE, Config
from .models import ToolResult, UsageSummary

# 允许短暂停留的系统级包名（选图器、权限框、输入法等）
ALLOWED_SYSTEM_PACKAGE_PREFIXES = (
    "com.android.documentsui",
    "com.google.android.documentsui",
    "com.google.android.providers.media",
    "com.android.providers.media",
    "com.android.permissioncontroller",
    "com.google.android.permissioncontroller",
    "com.android.gallery",
    "com.google.android.apps.photos",
    "com.android.camera",
)

# 兑换硬黑名单：出现任一词条立即拒绝确认
FORBIDDEN_EXCHANGE_KEYWORDS = (
    "绿钻",
    "qq音乐",
    "豪华绿钻",
    "黄钻",
    "音乐会员",
    "酷狗",
    "网易云",
    "爱奇艺",
    "腾讯视频",
    "芒果tv",
    "优酷",
    "喜马拉雅",
    "黑胶",
    "听书",
    "大会员",
)

MIN_CREDIBLE_POINTS = 1000


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def is_package_allowed(package_name: str) -> bool:
    """判断前台包名是否在安全围栏内（元宝本体或系统选图/权限组件）。"""
    pkg = (package_name or "").strip()
    if not pkg:
        # 过渡动画瞬间可能读不到包名，不误伤
        return True
    if pkg == TARGET_PACKAGE:
        return True
    return any(pkg.startswith(prefix) for prefix in ALLOWED_SYSTEM_PACKAGE_PREFIXES)


def validate_redeem_request(
    *,
    target_card_name: str,
    product_name: str,
    points: int,
    cost: int,
) -> ToolResult | None:
    """校验不可逆兑换参数；返回 None 表示通过，否则返回拒绝结果。"""
    norm_product = _normalize(product_name)
    norm_target = _normalize(target_card_name)
    if not norm_product:
        return ToolResult(False, "拒绝兑换：缺少当前页面商品名称")

    for bad in FORBIDDEN_EXCHANGE_KEYWORDS:
        if _normalize(bad) in norm_product:
            return ToolResult(
                False,
                f"安全拦截：检测到非目标商品关键词“{bad}”（报告商品名：{product_name}），严禁兑换！请立即返回重新定位 {target_card_name}",
                {"blocked_foreign_product": True},
            )

    # 目标商品要求严格匹配（完整包含目标名，或同时含“超级会员”与“3天卡”）
    is_target = norm_target in norm_product or (
        "超级会员" in norm_product and "3天卡" in norm_product
    )
    if not is_target:
        return ToolResult(
            False,
            f"安全拦截：报告商品名“{product_name}”与目标“{target_card_name}”不符，已拒绝点击",
            {"blocked_product_mismatch": True},
        )

    if cost < MIN_CREDIBLE_POINTS:
        return ToolResult(
            False,
            f"安全拦截：商品价格 {cost} 低于可信阈值 {MIN_CREDIBLE_POINTS}，请核对截图实际积分价格",
        )
    if points < MIN_CREDIBLE_POINTS:
        return ToolResult(
            False,
            f"安全拦截：当前积分 {points} 低于可信阈值 {MIN_CREDIBLE_POINTS}，疑似误读角标，请重新核对余额",
        )
    if points < cost:
        return ToolResult(
            False,
            f"安全拦截：当前积分 {points} 小于商品价格 {cost}，不得兑换；请调用 skip_redeem 跳过",
        )
    return None


def validate_exchange_transition(summary: str) -> ToolResult | None:
    """校验进入兑换阶段前的任务摘要；若自身仍汇报未满次每日任务（邀请除外），拒绝切换阶段。"""
    text = (summary or "").strip()
    if not text:
        return None
    for match in re.finditer(r"(?<![\d/])(\d+)\s*/\s*(\d+)(?![\d/])", text):
        done, total = int(match.group(1)), int(match.group(2))
        if not (0 <= done < total <= 10):
            continue
        prefix = text[max(0, match.start() - 16) : match.start()]
        clause = re.split(r"[，,、；;：:\n]", prefix)[-1]
        if "邀" in clause:
            continue
        return ToolResult(
            False,
            f"禁止切入兑换阶段：摘要中仍存在未满次任务进度（{match.group(0)}）。请先返回福利页补齐全部非邀请类任务至满次后，再调用 mark_phase(next_phase='exchange')",
        )
    return None


@dataclass
class DailyState:
    """极简当日进度文件，仅用于跨重启续跑，不存旧版复杂字段。"""

    date: str
    phase: str = "tasks"
    tasks_done: bool = False
    exchange_status: str = "pending"  # pending | redeemed | skipped
    last_summary: str = ""

    @classmethod
    def load(cls, path: Path, timezone_name: str) -> DailyState:
        today = datetime.now(ZoneInfo(timezone_name)).date().isoformat()
        if not path.is_file():
            return cls(date=today)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls(date=today)
        if not isinstance(raw, dict) or raw.get("date") != today:
            return cls(date=today)
        phase = str(raw.get("phase", "tasks"))
        if phase not in {"tasks", "exchange", "home"}:
            phase = "tasks"
        ex = str(raw.get("exchange_status", "pending"))
        if ex not in {"pending", "redeemed", "skipped"}:
            ex = "pending"
        return cls(
            date=today,
            phase=phase,
            tasks_done=bool(raw.get("tasks_done", False)),
            exchange_status=ex,
            last_summary=str(raw.get("last_summary", "")),
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "date": self.date,
            "phase": self.phase,
            "tasks_done": self.tasks_done,
            "exchange_status": self.exchange_status,
            "last_summary": self.last_summary,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


class Guardrails:
    """运行期硬护栏：跟踪成本上限、停滞熔断与完成前置校验。"""

    def __init__(self, config: Config, state: DailyState):
        self.config = config
        self.state = state
        self.stale_streak = 0
        self._last_image_sha: str | None = None

    def check_budget(self, step: int, usage: UsageSummary) -> str | None:
        if step > self.config.max_steps:
            return f"已达到最大步数上限 {self.config.max_steps}"
        if usage.cost_units > self.config.max_cost_units:
            return (
                f"本轮成本 {usage.cost_units:.0f} 超过预算上限 "
                f"{self.config.max_cost_units:.0f}，触发成本熔断"
            )
        return None

    def track_screen_progress(self, image_sha: str) -> str | None:
        """检测连续多步画面完全静止无推进。"""
        if image_sha == self._last_image_sha:
            self.stale_streak += 1
        else:
            self._last_image_sha = image_sha
            self.stale_streak = 0
        if self.stale_streak >= self.config.max_stale_steps:
            return f"画面连续 {self.stale_streak} 步无变化，判定停滞熔断"
        return None

    def check_finish_allowed(self) -> ToolResult | None:
        """校验是否满足最终结束条件。"""
        if not self.state.tasks_done:
            return ToolResult(
                False,
                "尚不能结束：请先确认福利中心可做任务已完成并调用 mark_phase(next_phase='exchange')",
            )
        if self.state.exchange_status == "pending":
            return ToolResult(
                False,
                "尚不能结束：尚未完成兑换流程（请确认兑换使用成功并推进到 home，或调用 skip_redeem 跳过）",
            )
        return None

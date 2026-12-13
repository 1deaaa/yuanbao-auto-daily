"""核心数据模型：截屏帧、动作结果、用量统计与轨迹记录。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ScreenFrame:
    """一次设备屏幕观测（不含无障碍树，仅包含带坐标标尺缩放图与轻量前台信息）。"""

    jpeg_bytes: bytes
    image_width: int
    image_height: int
    device_width: int
    device_height: int
    image_sha256: str
    foreground_package: str
    foreground_activity: str
    captured_at: float
    raw_png: bytes = field(default=b"", repr=False, compare=False)

    def to_device_xy(self, x: int, y: int) -> tuple[int, int]:
        """把发给 VLM 的缩放图像素坐标还原为设备物理像素坐标。"""
        clamped_x = max(0, min(self.image_width - 1, int(x)))
        clamped_y = max(0, min(self.image_height - 1, int(y)))
        real_x = round(clamped_x * self.device_width / max(1, self.image_width))
        real_y = round(clamped_y * self.device_height / max(1, self.image_height))
        return (
            max(0, min(self.device_width - 1, real_x)),
            max(0, min(self.device_height - 1, real_y)),
        )


@dataclass
class ToolResult:
    """工具执行返回给 VLM 与编排层的统一结果。"""

    ok: bool
    message: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class UsageRecord:
    """单次 VLM 请求的 token 用量与成本核算。"""

    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0

    @property
    def uncached_tokens(self) -> int:
        return max(0, self.prompt_tokens - self.cached_tokens)

    @property
    def cost_units(self) -> float:
        """实测定价模型：未命中×1.0 + 命中×0.1 + 输出×5.0。"""
        return (
            self.uncached_tokens * 1.0
            + self.cached_tokens * 0.1
            + self.completion_tokens * 5.0
        )


@dataclass
class UsageSummary:
    """整轮运行的累计用量统计。"""

    requests: int = 0
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0

    def add(self, rec: UsageRecord) -> None:
        self.requests += 1
        self.prompt_tokens += rec.prompt_tokens
        self.cached_tokens += rec.cached_tokens
        self.completion_tokens += rec.completion_tokens
        self.reasoning_tokens += rec.reasoning_tokens

    @property
    def uncached_tokens(self) -> int:
        return max(0, self.prompt_tokens - self.cached_tokens)

    @property
    def cache_hit_rate(self) -> float:
        if self.prompt_tokens <= 0:
            return 0.0
        return self.cached_tokens / self.prompt_tokens

    @property
    def cost_units(self) -> float:
        return (
            self.uncached_tokens * 1.0
            + self.cached_tokens * 0.1
            + self.completion_tokens * 5.0
        )


@dataclass
class StepRecord:
    """供 HTML 可视化轨迹报告使用的单步快照。"""

    step: int
    phase: str
    tool_name: str
    tool_args: dict[str, Any]
    ok: bool
    message: str
    usage: UsageRecord
    jpeg_bytes: bytes
    image_width: int
    image_height: int
    foreground_package: str
    markers: list[tuple[int, int, str]] = field(default_factory=list)
    elapsed_s: float = 0.0

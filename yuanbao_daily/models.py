"""不可变数据结构：屏幕节点、观测快照与工具结果。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

@dataclass(frozen=True)
class Bounds:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def center(self) -> tuple[int, int]:
        return (self.left + self.right) // 2, (self.top + self.bottom) // 2


@dataclass(frozen=True)
class Node:
    text: str
    content_desc: str
    resource_id: str
    class_name: str
    clickable: bool
    enabled: bool
    bounds: Bounds
    # WebView/Compose 重绘期间，文字节点偶尔暂时变成 [0,0][0,0]。
    # 保留最近的可见父级区域，让语义校验仍能约束视觉点击范围。
    parent_bounds: Bounds | None = None
    parent_clickable: bool = False

    @property
    def searchable(self) -> str:
        return f"{self.text} {self.content_desc} {self.resource_id}".lower()

    @property
    def interaction_bounds(self) -> Bounds:
        """返回节点本身或最近可见父级的交互区域。"""
        return self.bounds if self.bounds.area > 0 else (self.parent_bounds or self.bounds)


@dataclass(frozen=True)
class Observation:
    image: bytes
    ui_xml: str
    ui: str
    nodes: tuple[Node, ...]
    activity: str
    stage: str
    supplemental_task_progress: tuple[tuple[str, int], ...] = ()


@dataclass
class ToolResult:
    ok: bool
    message: str
    data: dict[str, Any] = field(default_factory=dict)

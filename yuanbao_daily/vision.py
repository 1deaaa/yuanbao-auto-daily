"""视觉模型封装：单工具调用、协议降级与同轮历史维护。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import base64
import hashlib
import io
import json
import os
import struct
import time
from typing import Any, Callable
from openai import (
    APIError,
    BadRequestError,
    OpenAI,
)

from .config import Config
from .constants import (
    MAX_HISTORY_RESULT_CHARS,
    MAX_HISTORY_SUMMARY_CHARS,
    MAX_TRANSCRIPT_TOKENS,
    MODEL_UI_MAX_CHARS,
    TRANSCRIPT_TRIM_TRIGGER,
    TRANSIENT_RETRY_MAX_WAIT_SECONDS,
    TOOL_ARGUMENT_REPAIR_ATTEMPTS,
)
from .errors import (
    AgentError,
    ModelAccessError,
    TransientModelError,
)
from .models import (
    Observation,
    ToolResult,
)
from .tools import TOOL_DEFINITIONS
from .ui import (
    normalize_tool_arguments,
)

def is_transient_model_failure(exc: Exception | None) -> bool:
    """判断失败是否属于上游瞬态故障（可退避恢复）。

    只看状态码与异常类型，不解析文案：网关把上游 500 包成
    `do_request_failed` 这类自定义 message，靠字符串匹配容易漏。
    """
    if exc is None:
        return False
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code == 429 or status_code >= 500
    name = type(exc).__name__
    return "Timeout" in name or "Connection" in name


def _png_dimensions(image: bytes) -> tuple[int, int] | None:
    """从 PNG IHDR 头读取原始像素宽高，供视觉模型准确给出 tap 像素坐标。"""
    if (
        len(image) >= 24
        and image[:8] == b"\x89PNG\r\n\x1a\n"
        and image[12:16] == b"IHDR"
    ):
        width, height = struct.unpack(">II", image[16:24])
        if width > 0 and height > 0:
            return width, height
    return None


def _annotate_failed_taps(
    image: bytes, points: tuple[tuple[int, int], ...]
) -> bytes:
    """在重规划截图副本上用高对比度红圈十字标出未命中的点击坐标。"""
    if not points or _png_dimensions(image) is None:
        return image
    try:
        from PIL import Image, ImageDraw

        with Image.open(io.BytesIO(image)) as opened:
            canvas = opened.convert("RGB")
        draw = ImageDraw.Draw(canvas)
        width, height = canvas.size
        radius = 16
        cross = 28
        for raw_x, raw_y in points[-3:]:
            x = max(0, min(width - 1, int(raw_x)))
            y = max(0, min(height - 1, int(raw_y)))
            draw.ellipse(
                (x - radius, y - radius, x + radius, y + radius),
                outline=(255, 255, 255),
                width=7,
            )
            draw.ellipse(
                (x - radius, y - radius, x + radius, y + radius),
                outline=(255, 0, 0),
                width=4,
            )
            draw.line((x - cross, y, x + cross, y), fill=(255, 0, 0), width=4)
            draw.line((x, y - cross, x, y + cross), fill=(255, 0, 0), width=4)
        buf = io.BytesIO()
        canvas.save(buf, format="PNG")
        return buf.getvalue()
    except (ImportError, OSError, ValueError):
        return image


def load_prompt(path: Path) -> str:
    if not path.is_file():
        raise AgentError(f"提示词文件不存在：{path}")
    return path.read_text(encoding="utf-8")


class VisionModel:
    """调用 OpenAI Chat Completions，兼容支持或不支持 tools 的 v1 端点。"""

    def __init__(self, config: Config):
        self.config = config
        # 视觉网关无响应时必须回到统一重试边界，不能无限占用 Waydroid 会话。
        self.client = OpenAI(
            api_key=config.api_key,
            base_url=config.base_url,
            timeout=config.model_request_timeout_seconds,
        )
        self.tools_supported = True
        # 系统提示必须在同一轮请求中完全一致；动态状态放到最新 user 消息末尾。
        # 端点不支持 tools 时也沿用同一份静态协议，避免降级请求改变前缀。
        self.system_prompt = (
            load_prompt(config.prompt_path).rstrip()
            + '\n\n协议兼容说明：若当前端点不支持 tools，请只输出'
            + ' {"tool":"工具名","arguments":{}}；支持 tools 时仍只调用一个工具。'
        )
        # 提示词缓存按“前缀逐字节相同”命中，因此整个消息序列必须只追加、
        # 不在中间插入或改写。旧实现换页时把旧页压成摘要 append 到 history，
        # 而 history 排在当前页消息之前：摘要一插入，旧页截图和整轮对话就都落在
        # 缓存断点之后按全价重算，实测命中率长期停在系统提示词长度（约 25%）。
        #
        # 现在改成单一追加式 transcript：换页只是往末尾追加新截图，旧页内容原样
        # 留在序列里充当稳定前缀。图片 token 只在首次进入该页时付一次全价，之后
        # 作为缓存前缀被反复复用，比每页重新写一条摘要更便宜（实测约省 15%）。
        # 为避免上下文无限增长，按整页边界淘汰最旧的页面（见 _trim_transcript）。
        self.history: list[dict[str, Any]] = []
        self._epoch_messages: list[dict[str, Any]] = []
        # 记录每个页面在 transcript 中的起始下标，用于按整页边界淘汰。
        self._page_starts: list[int] = []
        # 被淘汰页面的压缩摘要，固定放在 system 之后、当前页之前。
        # 只在淘汰时更新，因此两次淘汰之间前缀完全稳定；不会像旧实现那样
        # 每换一次页就改一次前缀、把缓存彻底打断。
        self._archive_summary = ""
        self._epoch_key: str | None = None
        self._epoch_number = 0
        self._epoch_context = ""
        self._epoch_activity = ""
        self._epoch_stage = ""
        self._epoch_ui = ""
        self._epoch_logs: list[str] = []
        self._pending_turn: dict[str, Any] | None = None
        self._turn_number = 0
        # 前缀诊断（YUANBAO_DEBUG_PREFIX=1 打开）：记录每次请求的消息指纹，
        # 与上一次请求逐条比对，直接指出“第几条消息开始不同”。缓存断裂时
        # 只看命中率无法判断是代码改写了前缀还是网关侧问题，这个日志能一句话定案。
        self._prefix_debug = os.environ.get("YUANBAO_DEBUG_PREFIX", "") == "1"
        self._last_digests: list[str] | None = None
        self._request_index = 0

    def _request(
        self,
        messages: list[dict[str, Any]],
        forced_tool: str | None = None,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": self.config.model_id,
            "messages": messages,
            # Chat Completions 规范中的 reasoning_effort 是请求体顶层字段。
            # 使用 extra_body 让 openai>=1.40 的旧客户端也能把它原样透传给兼容网关。
            "extra_body": {"reasoning_effort": self.config.reasoning_effort},
        }
        if self.tools_supported:
            # 工具表必须逐字节稳定：阶段限制写进最新 user 消息末尾，并由
            # Workflow.dispatch 做硬校验；按阶段裁剪工具表会让每一阶段都
            # 打断前缀缓存，固定前缀越用越短。
            kwargs["tools"] = TOOL_DEFINITIONS
            # 仅在编排器发现阶段错误后强制该阶段唯一工具；正常请求保持 auto，避免改变缓存前缀。
            kwargs["tool_choice"] = (
                {
                    "type": "function",
                    "function": {"name": forced_tool},
                }
                if forced_tool
                else "auto"
            )
        try:
            return self.client.chat.completions.create(**kwargs)
        except (BadRequestError, APIError) as exc:
            detail = str(exc).lower()
            tools_unsupported = any(
                marker in detail
                for marker in (
                    "does not support tools",
                    "unsupported tools",
                    "unknown field: tools",
                    "unrecognized field: tools",
                    "tools is not supported",
                    "function calling is not supported",
                )
            )
            if self.tools_supported and isinstance(exc, BadRequestError) and tools_unsupported:
                # 一些 OpenAI 兼容端点实现了视觉输入却没有 function tools，降级为严格 JSON。
                self.tools_supported = False
                return self.client.chat.completions.create(
                    model=self.config.model_id,
                    messages=messages,
                    extra_body={"reasoning_effort": self.config.reasoning_effort},
                )
            raise exc

    def _with_retries(self, operation: Callable[[], Any], label: str) -> Any:
        last: Exception | None = None
        for attempt in range(1, self.config.max_retries + 1):
            try:
                return operation()
            except Exception as exc:  # 上游兼容端点的异常类型不统一，统一进入重试边界。
                status_code = getattr(exc, "status_code", None)
                if status_code in {401, 403}:
                    raise ModelAccessError(
                        f"{label}被拒绝（HTTP {status_code}）：{str(exc)[:240]}"
                    ) from exc
                last = exc
                if attempt >= self.config.max_retries:
                    break
                # 上游 5xx 与限流往往持续几十秒，退避必须逐次放大，否则重试预算
                # 会在抖动结束前耗尽，把可恢复的瞬时故障变成整轮中止。
                wait = min(
                    TRANSIENT_RETRY_MAX_WAIT_SECONDS,
                    self.config.retry_cooldown_seconds * (2 ** (attempt - 1)),
                )
                print(
                    f"{label}失败（第 {attempt}/{self.config.max_retries} 次），"
                    f"{wait} 秒后重试"
                )
                time.sleep(wait)
        message = f"{label}连续失败：{type(last).__name__ if last else '未知错误'}"
        if is_transient_model_failure(last):
            raise TransientModelError(message) from last
        raise AgentError(message) from last

    @staticmethod
    def _log_usage(response: Any) -> None:
        usage = getattr(response, "usage", None)
        if usage is None:
            return
        prompt = getattr(usage, "prompt_tokens", None)
        completion = getattr(usage, "completion_tokens", None)
        details = getattr(usage, "prompt_tokens_details", None)
        cached = (
            details.get("cached_tokens")
            if isinstance(details, dict)
            else getattr(details, "cached_tokens", None)
        )
        if not isinstance(prompt, int) or prompt <= 0:
            return
        hit = (
            f"{cached / prompt:.0%}"
            if isinstance(cached, int) and cached >= 0
            else "未知"
        )
        print(
            f"视觉请求 token：prompt={prompt} "
            f"cached={cached if isinstance(cached, int) else '未知'} "
            f"命中={hit} completion={completion if isinstance(completion, int) else '未知'}"
        )

    @staticmethod
    def _result_json(result: ToolResult) -> str:
        payload = {"ok": result.ok, "message": result.message, **result.data}
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))[
            :MAX_HISTORY_RESULT_CHARS
        ]

    @staticmethod
    def _action_json(name: str, args: dict[str, Any]) -> str:
        return json.dumps(
            {"tool": name, "arguments": args},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    @staticmethod
    def _allowed_tools_line(allowed_tools: frozenset[str] | None) -> str:
        if allowed_tools is None:
            return ""
        names = [
            definition["function"]["name"]
            for definition in TOOL_DEFINITIONS
            if definition["function"]["name"] in allowed_tools
        ]
        return (
            "当前阶段只允许使用这些工具："
            f"{'、'.join(names) or '（无）'}；调用其它工具会被拒绝，不会执行。\n"
        )

    _UI_KEEP_FIELDS = ("text", "content-desc", "bounds", "clickable")

    @classmethod
    def _slim_ui(cls, text: str, limit: int = MODEL_UI_MAX_CHARS) -> str:
        """把无障碍层级压成模型真正会用到的字段。

        compact_ui 每行是七字段 JSON，实测单页因此 6600 token（图片只占 1105）。
        模型需要的是可见文本、content-desc、边界和是否可点；resource-id、class、
        enabled 对点击决策没有信息量。纯结构性节点（既无文本也无描述）直接丢弃。

        只在**写入时**压缩，不会改写已写进 transcript 的消息，因此不影响前缀缓存。
        """
        if not text:
            return "(无可用层级信息)"
        lines: list[str] = []
        size = 0
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            try:
                node = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                node = None
            if not isinstance(node, dict):
                lines.append(line)
                size += len(line) + 1
            else:
                slim = {
                    key: node[key]
                    for key in cls._UI_KEEP_FIELDS
                    if node.get(key) not in (None, "", False)
                }
                if not (
                    slim.get("text")
                    or slim.get("content-desc")
                    # 纯图标的可点控件没有文本，但边界本身就是“可以点这里”的
                    # 信息，丢掉它模型就只能靠猜；这类节点保留。
                    or slim.get("clickable")
                ):
                    continue
                encoded = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
                lines.append(encoded)
                size += len(encoded) + 1
            if size >= limit:
                break
        body = "\n".join(lines)
        if len(body) > limit:
            body = body[:limit]
        if size >= limit:
            body += "\n（层级文本已截断，完整信息以截图为准）"
        return body or "(无可用层级信息)"

    @classmethod
    def _current_observation(
        cls,
        observation: Observation,
        context: str,
        allowed_tools: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        dimensions = _png_dimensions(observation.image)
        resolution_line = (
            f"截图分辨率：{dimensions[0]}x{dimensions[1]}"
            f"（tap 坐标范围为 0<=x<{dimensions[0]}、0<=y<{dimensions[1]} 原始像素，请勿归一化）\n"
            if dimensions is not None
            else ""
        )
        user_text = (
            "当前页面首次观测（这是本页最新一张截图；同一页面期间不会重复发送截图）：\n"
            f"编排状态：{context}\n"
            f"当前 Activity：{observation.activity or '(未知)'}\n"
            f"当前页面阶段：{observation.stage or '(未知)'}\n"
            f"{resolution_line}"
            f"{cls._allowed_tools_line(allowed_tools)}"
            "以下无障碍层级只作辅助，截图是最终依据：\n"
            f"{cls._slim_ui(observation.ui)}"
        )
        return {
            "role": "user",
            "content": [
                {"type": "text", "text": user_text},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": "data:image/png;base64," + base64.b64encode(observation.image).decode("ascii"),
                        "detail": "high",
                    },
                },
            ],
        }

    @classmethod
    def _current_status(
        cls,
        observation: Observation,
        context: str,
        allowed_tools: frozenset[str] | None = None,
        include_ui: bool = True,
        include_context: bool = True,
    ) -> dict[str, Any]:
        user_text = "当前页面状态更新（截图与上一轮相同，沿用最近一张截图）：\n"
        if include_context:
            user_text += f"编排状态：{context}\n"
        else:
            user_text += "编排状态与上一轮相同。\n"
        user_text += (
            f"当前 Activity：{observation.activity or '(未知)'}\n"
            f"当前页面阶段：{observation.stage or '(未知)'}\n"
            f"{cls._allowed_tools_line(allowed_tools)}"
        )
        if include_ui:
            user_text += (
                "以下无障碍层级只作辅助，截图是最终依据：\n"
                f"{cls._slim_ui(observation.ui)}"
            )
        else:
            user_text += "无障碍层级与上一轮相同，不再重复；仍以最近一张截图和上述状态为准。"
        return {"role": "user", "content": user_text}

    def _begin_epoch(
        self,
        observation: Observation,
        context: str,
        allowed_tools: frozenset[str] | None,
        image_key: str,
    ) -> None:
        """新页面：把观测消息追加到 transcript 末尾，不改写任何已有内容。"""
        self._epoch_number += 1
        self._epoch_key = image_key
        self._epoch_context = context
        self._epoch_activity = observation.activity or "(未知)"
        self._epoch_stage = observation.stage or "(未知)"
        # 记录瘦身后的层级指纹：去重比较的是“模型实际会看到的内容”，否则
        # 任何一个无关节点抖动都会让整份层级被重复发送一次。
        self._epoch_ui = self._slim_ui(observation.ui)
        self._epoch_logs = []
        self._page_starts.append(len(self._epoch_messages))
        self._epoch_messages.append(
            self._current_observation(observation, context, allowed_tools)
        )
        self._trim_transcript()

    def _message_digest(self, message: dict[str, Any]) -> str:
        """给一条消息做指纹；图片只按“长度+内容摘要”参与，避免日志爆量。"""
        content = message.get("content")
        if isinstance(content, str):
            payload = content
        elif isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "image_url":
                    url = str(block.get("image_url", {}).get("url", ""))
                    parts.append(f"img:{len(url)}:{hashlib.sha256(url.encode()).hexdigest()[:10]}")
                else:
                    parts.append(f"txt:{block.get('text', '')}")
            payload = "|".join(parts)
        else:
            payload = repr(content)
        role = message.get("role", "")
        return hashlib.sha256(f"{role}\x00{payload}".encode()).hexdigest()[:10]

    def _log_prefix(self, messages: list[dict[str, Any]]) -> None:
        """前缀诊断：指出本次请求从第几条消息开始与上次不同。

        缓存按前缀逐字节命中，一次断裂就是 0.9×上下文的全价账单。命中率本身
        无法区分“代码改写了前缀”和“网关侧没命中”，这里把差异位置直接打出来：
        首差位置为 0 说明 system 就变了；为 1 说明静态前缀之后立刻分叉；等于
        上轮消息数说明纯追加（理想情况）。
        """
        if not self._prefix_debug:
            return
        self._request_index += 1
        digests = [self._message_digest(m) for m in messages]
        tokens = sum(self._estimate_message_tokens(m) for m in messages)
        first_diff = "-"
        if self._last_digests is not None:
            common = 0
            limit = min(len(self._last_digests), len(digests))
            while common < limit and self._last_digests[common] == digests[common]:
                common += 1
            first_diff = str(common)
            prev_len = len(self._last_digests)
            tag = "纯追加" if common == prev_len else (
                "首条观测分叉" if common <= 1 else f"改写第{common}条"
            )
            print(
                f"前缀诊断：请求#{self._request_index} 消息={len(digests)} "
                f"估算token={tokens} 上轮消息={prev_len} 首差位置={first_diff} "
                f"判定={tag}"
            )
        else:
            print(f"前缀诊断：请求#{self._request_index} 消息={len(digests)} 估算token={tokens} 首次请求")
        self._last_digests = digests

    @staticmethod
    def _estimate_text_tokens(text: str) -> int:
        """按字符构成估 token：中文约 1.6 字符/token，ASCII 约 3.6 字符/token。

        旧实现统一按 1.6 估算，而层级文本几乎全是 ASCII 的 JSON，导致估算值比
        实际高出一倍多，淘汰阈值形同虚设（估算先撞线、实际还远没到）。
        """
        cjk = 0
        for char in text:
            if "\u4e00" <= char <= "\u9fff":
                cjk += 1
        return int(cjk / 1.6 + (len(text) - cjk) / 3.6) + 4

    @classmethod
    def _estimate_message_tokens(cls, message: dict[str, Any]) -> int:
        """粗估一条消息的 token 数，用于控制上下文体积。

        图片按 detail=high 的 1080x1600 截图估算约 1300 token（实测 1080x1600
        在 detail=high 下会切 6 块，约 1105~1300）。只用于淘汰决策，不需要精确。
        """
        content = message.get("content")
        if isinstance(content, str):
            return cls._estimate_text_tokens(content)
        total = 4
        if isinstance(content, list):
            for block in content:
                kind = block.get("type")
                if kind == "image_url":
                    total += 1300
                elif kind == "text":
                    total += cls._estimate_text_tokens(str(block.get("text") or ""))
        return total

    def _transcript_tokens(self) -> int:
        return sum(self._estimate_message_tokens(m) for m in self._epoch_messages)

    def _trim_transcript(self) -> None:
        """按 token 预算淘汰最旧页面，并把淘汰内容压成一条固定摘要。

        两个约束同时要满足：
        1) 上下文必须小。缓存读也要钱（0.1/token），80k 上下文即使 86% 命中，
           单次请求仍要 8k，比 12k 上下文的全价还贵。
        2) 前缀必须稳定。旧实现每换一页就往 history 插一条摘要，前缀每次都变，
           命中率常年停在系统提示词长度。

        这里折中：淘汰按“攒到预算 1.5 倍才裁回预算”批量进行；被淘汰的页面
        压成一条摘要放在 system 之后，只在淘汰时更新。两次淘汰之间前缀完全
        稳定，命中率可以接近 100%。
        """
        budget = MAX_TRANSCRIPT_TOKENS
        if self._transcript_tokens() <= TRANSCRIPT_TRIM_TRIGGER:
            return
        # 从最旧页面开始裁，直到回到预算内；至少保留 2 页供模型理解当前动作。
        drop = 0
        while (
            len(self._page_starts) - drop > 2
            and self._transcript_tokens() > budget
        ):
            drop += 1
            start = self._page_starts[drop]
            keep = self._epoch_messages[start:]
            if sum(self._estimate_message_tokens(m) for m in keep) <= budget:
                break
        if drop <= 0 or drop >= len(self._page_starts):
            return
        cut = self._page_starts[drop]
        dropped = self._epoch_messages[:cut]
        # 把被淘汰页面压成动作摘要，供模型回忆做过什么；截图不保留。
        lines: list[str] = []
        for message in dropped:
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                lines.append(content.strip()[:400])
            elif isinstance(content, list):
                for block in content:
                    if block.get("type") != "text":
                        continue
                    text = str(block.get("text") or "").strip()
                    # 首条观测含大段无障碍层级，摘要里只保留状态行。
                    for line in text.splitlines():
                        if line.startswith(("编排状态：", "当前页面阶段：", "当前 Activity：")):
                            lines.append(line[:200])
        if lines:
            merged = "\n".join(lines)[-MAX_HISTORY_SUMMARY_CHARS:]
            self._archive_summary = (
                "【已翻过的页面摘要（截图已省略，仅供回忆做过什么）】\n" + merged
            )
        self._epoch_messages = self._epoch_messages[cut:]
        self._page_starts = [
            start - cut for start in self._page_starts[drop:]
        ]

    def _append_status(
        self,
        observation: Observation,
        context: str,
        allowed_tools: frozenset[str] | None,
    ) -> None:
        include_context = context != self._epoch_context
        self._epoch_context = context
        self._epoch_activity = observation.activity or "(未知)"
        self._epoch_stage = observation.stage or "(未知)"
        slim_ui = self._slim_ui(observation.ui)
        include_ui = slim_ui != self._epoch_ui
        if include_ui:
            self._epoch_ui = slim_ui
        self._epoch_messages.append(
            self._current_status(
                observation,
                context,
                allowed_tools,
                include_ui=include_ui,
                include_context=include_context,
            )
        )

    def _archive_epoch(self) -> None:
        """换页不再归档：旧页内容原样留在 transcript 里充当缓存前缀。

        旧实现把旧页压成摘要 append 到 history，而 history 排在当前页消息之前。
        摘要一旦插入，旧页截图和整轮对话记录就都落在缓存断点之后，按全价重算；
        实测命中率因此长期停在系统提示词长度（约 25%）。

        现在换页什么都不用做：下一次 _begin_epoch 会把新截图追加到末尾，
        旧页内容继续作为稳定前缀被复用。图片 token 只在首次进入该页时付一次
        全价，比每页重新写一条摘要更便宜（实测约省 15%）。
        """
        return

    def next_tool(
        self,
        observation: Observation,
        context: str,
        forced_tool: str | None = None,
        allowed_tools: frozenset[str] | None = None,
        failed_taps: tuple[tuple[int, int], ...] = (),
    ) -> tuple[str, dict[str, Any], str]:
        model_observation = (
            replace(
                observation,
                image=_annotate_failed_taps(observation.image, failed_taps),
            )
            if failed_taps
            else observation
        )
        image_key = hashlib.sha256(model_observation.image).hexdigest()
        if self._epoch_key is None:
            self._begin_epoch(model_observation, context, allowed_tools, image_key)
        elif image_key != self._epoch_key:
            # 页面变化时才归档旧页并追加新截图；同一页面期间沿用旧截图，
            # 让上一轮完整请求（含截图）继续成为下一轮的缓存前缀。
            self._archive_epoch()
            self._begin_epoch(model_observation, context, allowed_tools, image_key)
        else:
            self._append_status(model_observation, context, allowed_tools)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt},
            *self.history,
        ]
        if self._archive_summary:
            # 摘要固定紧跟 system，只在淘汰时更新，两次淘汰之间前缀稳定。
            messages.append({"role": "user", "content": self._archive_summary})
        messages.extend(self._epoch_messages)
        self._log_prefix(messages)
        for repair_attempt in range(TOOL_ARGUMENT_REPAIR_ATTEMPTS + 1):
            response = self._with_retries(
                lambda: self._request(
                    messages,
                    forced_tool=forced_tool,
                ),
                "视觉模型调用",
            )
            self._log_usage(response)
            message = response.choices[0].message
            tool_calls = getattr(message, "tool_calls", None) or []
            if len(tool_calls) > 1:
                raise AgentError("模型一次返回了多个工具调用，已拒绝以保持单步状态可验证")
            try:
                if tool_calls:
                    call = tool_calls[0]
                    name = call.function.name
                    args = json.loads(call.function.arguments or "{}")
                    if not isinstance(args, dict):
                        raise AgentError("模型工具参数必须是 JSON 对象")
                    call_id = call.id
                else:
                    name, args = self._parse_json_tool(message.content or "")
                    call_id = "fallback-current"
                args = normalize_tool_arguments(name, args)
            except (AgentError, json.JSONDecodeError, TypeError, ValueError) as exc:
                if repair_attempt >= TOOL_ARGUMENT_REPAIR_ATTEMPTS:
                    raise AgentError("模型连续返回无效工具参数，未执行本轮动作") from exc
                print("模型工具参数无效，已要求按当前工具 JSON Schema 重试一次")
                messages = [
                    *messages,
                    {
                        "role": "user",
                        "content": (
                            "上一次返回的工具参数无效，尚未执行任何操作。请根据当前可用工具的 JSON Schema，"
                            "重新观察当前页面，只返回一个工具调用及合法的 JSON 对象参数。"
                        ),
                    },
                ]
                continue
            self._pending_turn = {
                "context": context,
                "observation": model_observation,
                "name": name,
                "args": args,
            }
            return name, args, call_id
        raise AgentError("模型没有返回可执行的工具调用")

    @staticmethod
    def _parse_json_tool(content: str) -> tuple[str, dict[str, Any]]:
        candidate = content.strip()
        start, end = candidate.find("{"), candidate.rfind("}")
        if start >= 0 and end > start:
            candidate = candidate[start : end + 1]
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError as exc:
            raise AgentError(f"模型没有返回工具调用 JSON：{content[:160]!r}") from exc
        if "tool" in value:
            name = value["tool"]
            args = value.get("arguments", {})
        elif value.get("action") == "tap":
            name, args = "tap", {"x": value.get("x"), "y": value.get("y")}
        elif value.get("action") == "swipe":
            name, args = "swipe", value
        elif value.get("action") == "wait":
            name, args = "wait_5s", {}
        elif value.get("action") == "done":
            name, args = "complete_task", {}
        elif value.get("action") == "type":
            name, args = "input_test_prompt", {}
        else:
            raise AgentError("模型 JSON 没有可识别的工具")
        if not isinstance(name, str) or not isinstance(args, dict):
            raise AgentError("模型工具名或参数类型错误")
        return name, args

    def record_tool_result(self, call_id: str, result: ToolResult) -> None:
        pending = self._pending_turn
        if pending is None:
            return
        self._append_history(
            pending["context"],
            pending["observation"],
            pending["name"],
            pending["args"],
            result,
        )
        self._pending_turn = None

    def record_local_tool_result(
        self,
        name: str,
        args: dict[str, Any],
        observation: Observation,
        context: str,
        result: ToolResult,
    ) -> None:
        """本地工具只更新 Workflow，不把可推导的流水账塞回模型上下文。"""
        # 参数保留在接口中，便于调试调用方；页面和子状态会在下一次视觉请求中
        # 通过最新截图及 Workflow.context 提供，不重复消耗输入 token。
        del name, args, observation, context, result

    def _append_history(
        self,
        context: str,
        observation: Observation,
        name: str,
        args: dict[str, Any],
        result: ToolResult,
    ) -> None:
        del context, observation
        self._turn_number += 1
        action = self._action_json(name, args)
        result_json = self._result_json(result)
        self._epoch_logs.append(
            f"回合 {self._turn_number}：动作={action}；结果={result_json}"
        )
        # 当前页面截图已经在本页第一条消息里；这里只追加动作与结果，
        # 不再为每一轮重复一段观测摘要。
        self._epoch_messages.extend(
            [
                {"role": "assistant", "content": action},
                {
                    "role": "user",
                    "content": "编排器已执行该动作；结果：" + result_json,
                },
            ]
        )

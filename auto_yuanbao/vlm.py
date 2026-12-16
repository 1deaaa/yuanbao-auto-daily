"""VLM 客户端：严格单一追加前缀缓存、宽跨度淘汰、成本核算与网关退避。

核心不变量（来自真实网关实测）：
1. system 提示词与工具定义在单轮运行期间逐字节固定，永不按阶段裁剪；
2. transcript 严格只追加不改写，换页只往末尾 append 新截图；
3. 像素完全相同的连续帧不重发图片，仅追加短状态；
4. 仅在上下文触及 TRIM_TRIGGER 时按整页边界一次性淘汰至 TRIM_TARGET（H/T=3.6）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from typing import Any

from openai import APIError, BadRequestError, OpenAI

from .config import Config, load_system_prompt
from .models import ScreenFrame, ToolResult, UsageRecord, UsageSummary
from .tools import TOOL_DEFINITIONS

TRIM_TARGET_TOKENS = 6500
TRIM_TRIGGER_TOKENS = 22000
MAX_TOOL_RESULT_CHARS = 500


class VlmError(RuntimeError):
    """模型调用不可恢复异常。"""


class TransientVlmError(VlmError):
    """网关 429/5xx/超时等可退避重试的瞬态故障。"""


def is_transient_error(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status == 429 or status >= 500
    name = type(exc).__name__
    return "Timeout" in name or "Connection" in name or "RateLimit" in name


def _estimate_text_tokens(text: str) -> int:
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return int(cjk / 1.6 + (len(text) - cjk) / 3.6) + 4


def _estimate_message_tokens(msg: dict[str, Any]) -> int:
    content = msg.get("content")
    tokens = 6
    if isinstance(content, str):
        tokens += _estimate_text_tokens(content)
    elif isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "image_url":
                # 长边 768 JPEG 约 600~750 token，按 700 估算
                tokens += 700
            elif "text" in part:
                tokens += _estimate_text_tokens(str(part["text"]))
    tool_calls = msg.get("tool_calls")
    if isinstance(tool_calls, list):
        tokens += _estimate_text_tokens(json.dumps(tool_calls, ensure_ascii=False))
    return tokens


def _message_digest(msg: dict[str, Any]) -> str:
    """生成单条消息指纹，用于前缀缓存诊断。"""
    content = msg.get("content")
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "image_url":
                url = str(block.get("image_url", {}).get("url", ""))
                parts.append(f"img:{len(url)}:{hashlib.sha256(url.encode()).hexdigest()[:10]}")
            else:
                parts.append(json.dumps(block, ensure_ascii=False, sort_keys=True))
        body = "|".join(parts)
    else:
        body = json.dumps(content, ensure_ascii=False, sort_keys=True)
    tc = json.dumps(msg.get("tool_calls"), ensure_ascii=False, sort_keys=True)
    raw = f"{msg.get('role')}|{msg.get('tool_call_id')}|{body}|{tc}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]


class VlmClient:
    """单一追加式前缀缓存视觉模型客户端。"""

    def __init__(
        self,
        config: Config,
        *,
        client: Any | None = None,
        trim_trigger: int = TRIM_TRIGGER_TOKENS,
        trim_target: int = TRIM_TARGET_TOKENS,
    ):
        self.config = config
        self.client = client or OpenAI(
            api_key=config.api_key,
            base_url=config.base_url,
            timeout=config.model_request_timeout,
        )
        self.system_prompt = load_system_prompt(config.prompt_path)
        self.trim_trigger = trim_trigger
        self.trim_target = trim_target

        # 单一追加式对话历史（不含 system）
        self.transcript: list[dict[str, Any]] = []
        self._page_starts: list[int] = []
        self._trimmed_archive: str = ""
        self._last_image_sha: str | None = None
        self.usage_summary = UsageSummary()

        # 前缀诊断
        self._prefix_debug = os.environ.get("YUANBAO_DEBUG_PREFIX", "") == "1"
        self._last_digests: list[str] | None = None
        self._request_index = 0

    def _build_messages(self) -> list[dict[str, Any]]:
        msgs: list[dict[str, Any]] = [{"role": "system", "content": self.system_prompt}]
        if self._trimmed_archive:
            msgs.append({"role": "user", "content": self._trimmed_archive})
        msgs.extend(self.transcript)
        return msgs

    def _trim_if_needed(self) -> None:
        """超阈值时按整页边界一次性淘汰最旧页面，保持 H/T 宽跨度以压低断裂摊薄。"""
        total = sum(_estimate_message_tokens(m) for m in self.transcript)
        if total <= self.trim_trigger or len(self._page_starts) <= 2:
            return

        # 保留最近的页面，使剩余 token <= trim_target（至少保留最新 1 页）
        keep_idx = self._page_starts[-1]
        for start in self._page_starts[1:]:
            rem = sum(_estimate_message_tokens(m) for m in self.transcript[start:])
            if rem <= self.trim_target:
                keep_idx = start
                break

        if keep_idx <= 0:
            return

        dropped = self.transcript[:keep_idx]
        dropped_pages = sum(1 for s in self._page_starts if s < keep_idx)
        self.transcript = self.transcript[keep_idx:]
        self._page_starts = [s - keep_idx for s in self._page_starts if s >= keep_idx]

        # 仅保留极简淘汰注记（只在淘汰发生时更新一次）
        prev_tools = [
            m["tool_calls"][0]["function"]["name"]
            for m in dropped
            if m.get("role") == "assistant" and m.get("tool_calls")
        ]
        summary_line = f"[历史已归档：淘汰 {dropped_pages} 页，最近工具序列：{' -> '.join(prev_tools[-8:])}]"
        self._trimmed_archive = (
            f"{self._trimmed_archive}\n{summary_line}".strip()[-600:]
            if self._trimmed_archive
            else summary_line
        )

    def append_observation(self, frame: ScreenFrame, status_text: str) -> None:
        """向 transcript 末尾追加观测：同画面不重发截图，新画面附缩放 JPEG。"""
        same_screen = frame.image_sha256 == self._last_image_sha
        if same_screen:
            self.transcript.append(
                {
                    "role": "user",
                    "content": f"[同屏状态更新，沿用上一张截图]\n{status_text}",
                }
            )
            return

        self._last_image_sha = frame.image_sha256
        self._page_starts.append(len(self.transcript))
        header = (
            f"整屏全局分辨率：{frame.image_width}x{frame.image_height}"
            f"（直接对照图中刻度标尺输出全局像素坐标；前台={frame.foreground_package or '未知'}）\n"
            f"{status_text}"
        )
        b64 = base64.b64encode(frame.jpeg_bytes).decode("ascii")
        self.transcript.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": header},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    },
                ],
            }
        )
        self._trim_if_needed()

    def _log_prefix(self, messages: list[dict[str, Any]]) -> None:
        if not self._prefix_debug:
            return
        self._request_index += 1
        digests = [_message_digest(m) for m in messages]
        est_tokens = sum(_estimate_message_tokens(m) for m in messages)
        if self._last_digests is None:
            print(
                f"前缀诊断：请求#{self._request_index} 消息={len(digests)} "
                f"估算token={est_tokens} 首次请求"
            )
        else:
            common = 0
            limit = min(len(self._last_digests), len(digests))
            while common < limit and self._last_digests[common] == digests[common]:
                common += 1
            prev_len = len(self._last_digests)
            verdict = (
                "纯追加"
                if common == prev_len
                else ("首条观测分叉" if common <= 1 else f"改写第{common}条")
            )
            print(
                f"前缀诊断：请求#{self._request_index} 消息={len(digests)} "
                f"估算token={est_tokens} 上轮消息={prev_len} 首差位置={common} 判定={verdict}"
            )
        self._last_digests = digests

    @staticmethod
    def _extract_usage(response: Any) -> UsageRecord:
        usage = getattr(response, "usage", None)
        if usage is None:
            return UsageRecord()
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        comp = int(getattr(usage, "completion_tokens", 0) or 0)
        prompt_details = getattr(usage, "prompt_tokens_details", None)
        cached = int(getattr(prompt_details, "cached_tokens", 0) or 0) if prompt_details else 0
        comp_details = getattr(usage, "completion_tokens_details", None)
        reasoning = (
            int(getattr(comp_details, "reasoning_tokens", 0) or 0) if comp_details else 0
        )
        return UsageRecord(
            prompt_tokens=prompt,
            cached_tokens=cached,
            completion_tokens=comp,
            reasoning_tokens=reasoning,
        )

    def decide_next(
        self,
        frame: ScreenFrame,
        status_text: str,
        *,
        reasoning_effort: str | None = None,
    ) -> tuple[str, dict[str, Any], str, UsageRecord]:
        """发送当前观测并获取单个工具调用；失败时区分瞬态故障与格式异常。"""
        self.append_observation(frame, status_text)
        messages = self._build_messages()
        self._log_prefix(messages)

        effort = reasoning_effort or self.config.reasoning_effort
        kwargs: dict[str, Any] = {
            "model": self.config.model_id,
            "messages": messages,
            "tools": TOOL_DEFINITIONS,
            "tool_choice": "auto",
            "extra_body": {"reasoning_effort": effort},
        }
        try:
            response = self.client.chat.completions.create(**kwargs)
        except (BadRequestError, APIError, Exception) as exc:
            # 请求未发出成功时，弹出刚才追加的 user 消息，避免重试时重复堆积
            if self.transcript and self.transcript[-1].get("role") == "user":
                removed_idx = len(self.transcript) - 1
                self.transcript.pop()
                if self._page_starts and self._page_starts[-1] == removed_idx:
                    self._page_starts.pop()
                    self._last_image_sha = None
            if is_transient_error(exc):
                raise TransientVlmError(f"网关瞬态故障：{type(exc).__name__}: {str(exc)[:180]}") from exc
            raise VlmError(f"VLM 请求失败：{type(exc).__name__}: {str(exc)[:200]}") from exc

        usage = self._extract_usage(response)
        self.usage_summary.add(usage)

        choices = getattr(response, "choices", None) or []
        if not choices:
            raise VlmError("模型响应缺少 choices")
        msg = choices[0].message
        tool_calls = getattr(msg, "tool_calls", None) or []
        if not tool_calls:
            # 模型只回了纯文本：写入 transcript 并在下轮要求其调用工具
            text_reply = (getattr(msg, "content", None) or "").strip()[:200]
            self.transcript.append({"role": "assistant", "content": text_reply or "(空回复)"})
            raise VlmError(f"模型未调用工具，仅返回文本：{text_reply}")

        first = tool_calls[0]
        call_id = str(getattr(first, "id", "") or f"call_{int(time.time() * 1000)}")
        fn = first.function
        tool_name = str(fn.name)
        raw_args = fn.arguments or "{}"
        try:
            parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            if not isinstance(parsed_args, dict):
                raise ValueError("工具参数必须是 JSON 对象")
        except (ValueError, TypeError) as exc:
            raise VlmError(f"工具 {tool_name} 参数 JSON 解析失败：{str(raw_args)[:160]}") from exc

        # 严格保持与发回给网关的 tool_call 结构一致（单一追加）
        self.transcript.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": tool_name,
                            "arguments": json.dumps(parsed_args, ensure_ascii=False),
                        },
                    }
                ],
            }
        )
        return tool_name, parsed_args, call_id, usage

    def record_tool_result(self, call_id: str, result: ToolResult) -> None:
        """把工具执行结果追加到 transcript 末尾。"""
        payload = {
            "ok": result.ok,
            "message": result.message[:MAX_TOOL_RESULT_CHARS],
        }
        if result.data:
            payload["data"] = result.data
        self.transcript.append(
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": json.dumps(payload, ensure_ascii=False),
            }
        )

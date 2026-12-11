"""通用模型配置读取、原子保存与 OpenAI 兼容端点模型列表探测。"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit

from dotenv import dotenv_values
import httpx

from .constants import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    DEFAULT_REASONING_EFFORT,
    REASONING_EFFORTS,
    ROOT,
)

DEFAULT_SHARED_ENV_PATH = ROOT / ".env.shared"
DEFAULT_INSTANCE_ENV_PATHS = (ROOT / ".env", ROOT / ".env.b")

# 按推理深度由低到高排列，保持与 constants.REASONING_EFFORTS 集合一致。
REASONING_EFFORT_CHOICES: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)

_KEY_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=.*$")
_COMMENTED_KEY_RE = re.compile(r"^\s*#\s*([A-Za-z_][A-Za-z0-9_]*)\s*=.*$")


@dataclass(frozen=True)
class InstanceBinding:
    """单个实例配置文件的设备与状态绑定摘要。"""

    label: str
    env_path: Path
    exists: bool
    shared_env_file: str
    android_device: str
    state_path: str
    stop_waydroid_after_run: str


@dataclass(frozen=True)
class SharedModelSettings:
    """GUI 编辑的通用模型配置及其关联实例信息。"""

    shared_path: Path
    base_url: str
    model_id: str
    reasoning_effort: str
    api_key: str
    proxy: str
    instances: tuple[InstanceBinding, ...]


@dataclass(frozen=True)
class ModelProbeResult:
    """自动探测模型列表的结果。"""

    models: tuple[str, ...]
    effective_base_url: str
    probe_url: str


def normalize_base_url(raw: str) -> str:
    """规范化用户输入的 OpenAI 兼容 BASE_URL，剔除误粘贴的后缀。"""
    value = raw.strip().rstrip("/")
    if not value:
        raise ValueError("BASE_URL 不能为空")
    for suffix in ("/chat/completions", "/models"):
        if value.endswith(suffix):
            value = value[: -len(suffix)].rstrip("/")
            break
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("BASE_URL 必须以 http:// 或 https:// 开头且包含主机地址")
    return value


def build_models_probe_urls(base_url: str) -> list[tuple[str, str]]:
    """构造 (effective_base_url, models_url) 探测候选列表。"""
    normalized = normalize_base_url(base_url)
    parsed = urlsplit(normalized)
    path = parsed.path.rstrip("/")
    candidates: list[tuple[str, str]] = [(normalized, f"{normalized}/models")]
    if not path.endswith("/v1") and not re.search(r"/v\d+$", path):
        with_v1 = f"{normalized}/v1"
        candidates.append((with_v1, f"{with_v1}/models"))
    return candidates


def extract_model_ids(payload: Any) -> list[str]:
    """从 /models 响应体中提取去重并排序后的模型 ID 列表。"""
    raw_items: Any = None
    if isinstance(payload, dict):
        if isinstance(payload.get("data"), list):
            raw_items = payload["data"]
        elif isinstance(payload.get("models"), list):
            raw_items = payload["models"]
    elif isinstance(payload, list):
        raw_items = payload

    if not isinstance(raw_items, list):
        raise ValueError("模型列表响应格式不受支持（缺少 data 或 models 数组）")

    seen: set[str] = set()
    models: list[str] = []
    for item in raw_items:
        model_id = ""
        if isinstance(item, str):
            model_id = item.strip()
        elif isinstance(item, dict):
            raw_id = item.get("id") or item.get("name") or item.get("model") or ""
            if isinstance(raw_id, str):
                model_id = raw_id.strip()
        if model_id and model_id not in seen:
            seen.add(model_id)
            models.append(model_id)

    models.sort(key=str.lower)
    return models


def fetch_models(
    base_url: str,
    *,
    api_key: str = "",
    proxy: str | None = None,
    timeout: float = 15.0,
) -> ModelProbeResult:
    """向 OpenAI 兼容端点发送 GET /models 探测可用模型列表。"""
    candidates = build_models_probe_urls(base_url)
    headers = {"Accept": "application/json"}
    clean_key = api_key.strip()
    if clean_key:
        headers["Authorization"] = f"Bearer {clean_key}"

    clean_proxy = proxy.strip() if proxy is not None else None
    client_kwargs: dict[str, Any] = {
        "timeout": max(3.0, float(timeout)),
        "follow_redirects": True,
    }
    if clean_proxy is None:
        client_kwargs["trust_env"] = True
    elif clean_proxy:
        client_kwargs["proxy"] = clean_proxy
        client_kwargs["trust_env"] = False
    else:
        client_kwargs["trust_env"] = False

    last_error = "未获取到模型列表"
    try:
        with httpx.Client(**client_kwargs) as client:
            for index, (effective_base, probe_url) in enumerate(candidates):
                has_next = index + 1 < len(candidates)
                try:
                    response = client.get(probe_url, headers=headers)
                except httpx.TimeoutException as exc:
                    raise RuntimeError(f"连接超时：{probe_url}") from exc
                except httpx.HTTPError as exc:
                    raise RuntimeError(f"请求失败（{type(exc).__name__}）：{exc}") from exc

                if response.status_code in {401, 403}:
                    raise RuntimeError(
                        f"鉴权失败（HTTP {response.status_code}），请检查 API Key"
                    )
                if response.status_code in {404, 405} and has_next:
                    last_error = f"{probe_url} 返回 HTTP {response.status_code}"
                    continue
                if response.status_code >= 400:
                    detail = response.text.strip().replace("\n", " ")[:160]
                    raise RuntimeError(
                        f"HTTP {response.status_code}（{probe_url}）：{detail or '服务端返回错误'}"
                    )

                try:
                    payload = response.json()
                except ValueError as exc:
                    if has_next:
                        last_error = f"{probe_url} 返回非 JSON 响应"
                        continue
                    raise RuntimeError(f"响应不是有效 JSON（{probe_url}）") from exc

                try:
                    models = extract_model_ids(payload)
                except ValueError as exc:
                    if has_next:
                        last_error = str(exc)
                        continue
                    raise RuntimeError(str(exc)) from exc

                if not models:
                    if has_next:
                        last_error = f"{probe_url} 返回空模型列表"
                        continue
                    raise RuntimeError(f"端点 {probe_url} 返回的模型列表为空")

                return ModelProbeResult(
                    models=tuple(models),
                    effective_base_url=effective_base,
                    probe_url=probe_url,
                )
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc

    raise RuntimeError(last_error)


def _read_dotenv_dict(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    return {
        key: value
        for key, value in dotenv_values(path).items()
        if value is not None
    }


def _describe_instances(instance_paths: tuple[Path, ...]) -> tuple[InstanceBinding, ...]:
    bindings: list[InstanceBinding] = []
    for idx, path in enumerate(instance_paths, start=1):
        values = _read_dotenv_dict(path)
        bindings.append(
            InstanceBinding(
                label=f"实例{idx}",
                env_path=path,
                exists=path.is_file(),
                shared_env_file=values.get("SHARED_ENV_FILE", ""),
                android_device=values.get("ANDROID_DEVICE", "(未设)"),
                state_path=values.get("STATE_PATH", ".yuanbao_daily_state.json"),
                stop_waydroid_after_run=values.get("STOP_WAYDROID_AFTER_RUN", "(默认)"),
            )
        )
    return tuple(bindings)


def load_shared_model_settings(
    shared_path: Path = DEFAULT_SHARED_ENV_PATH,
    *,
    fallback_env_path: Path = ROOT / ".env",
    instance_paths: tuple[Path, ...] = DEFAULT_INSTANCE_ENV_PATHS,
) -> SharedModelSettings:
    """加载通用模型配置；当共享文件尚未创建时回退读取单实例 .env。"""
    source_path = shared_path if shared_path.is_file() else fallback_env_path
    values = _read_dotenv_dict(source_path)

    base_url = (
        values.get("BASE_URL") or values.get("LOCAL_LLM_BASE_URL") or DEFAULT_BASE_URL
    ).strip()
    model_id = (
        values.get("MODEL_ID") or values.get("LOCAL_LLM_MODEL") or DEFAULT_MODEL
    ).strip()
    raw_effort = (values.get("REASONING_EFFORT") or DEFAULT_REASONING_EFFORT).strip().lower()
    reasoning_effort = (
        raw_effort if raw_effort in REASONING_EFFORTS else DEFAULT_REASONING_EFFORT
    )
    api_key = (values.get("LOCAL_LLM_API_KEY") or values.get("API_KEY") or "").strip()
    proxy = (values.get("HTTPS_PROXY") or "").strip()

    return SharedModelSettings(
        shared_path=shared_path,
        base_url=base_url,
        model_id=model_id,
        reasoning_effort=reasoning_effort,
        api_key=api_key,
        proxy=proxy,
        instances=_describe_instances(instance_paths),
    )


def _format_env_value(value: str) -> str:
    """格式化 .env 单个键值，拒绝换行注入并在包含特殊字符时加引号。"""
    if "\n" in value or "\r" in value:
        raise ValueError("配置值不能包含换行符")
    if value == "" or any(ch in value for ch in (" ", "\t", "#", '"', "'", "$")):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def save_shared_model_settings(
    shared_path: Path = DEFAULT_SHARED_ENV_PATH,
    *,
    base_url: str,
    model_id: str,
    reasoning_effort: str,
    api_key: str | None = None,
    proxy: str | None = None,
) -> Path:
    """原子更新共享配置文件中的模型字段，保留其它通用参数与注释。"""
    clean_base_url = normalize_base_url(base_url)
    clean_model_id = model_id.strip()
    if not clean_model_id:
        raise ValueError("MODEL_ID 不能为空")
    clean_effort = reasoning_effort.strip().lower()
    if clean_effort not in REASONING_EFFORTS:
        allowed = ", ".join(REASONING_EFFORT_CHOICES)
        raise ValueError(f"REASONING_EFFORT 必须是以下值之一：{allowed}")

    existing_lines = (
        shared_path.read_text(encoding="utf-8").splitlines()
        if shared_path.is_file()
        else []
    )
    existing_values = _read_dotenv_dict(shared_path)

    model_key = "LOCAL_LLM_MODEL" if "MODEL_ID" not in existing_values and "LOCAL_LLM_MODEL" in existing_values else "MODEL_ID"
    base_key = "LOCAL_LLM_BASE_URL" if "BASE_URL" not in existing_values and "LOCAL_LLM_BASE_URL" in existing_values else "BASE_URL"
    api_key_name = "API_KEY" if "LOCAL_LLM_API_KEY" not in existing_values and "API_KEY" in existing_values else "LOCAL_LLM_API_KEY"

    updates: dict[str, str | None] = {
        model_key: clean_model_id,
        base_key: clean_base_url,
        "REASONING_EFFORT": clean_effort,
    }
    if api_key is not None:
        clean_key = api_key.strip()
        if clean_key:
            updates[api_key_name] = clean_key
        elif api_key_name in existing_values:
            updates[api_key_name] = None
    if proxy is not None:
        clean_proxy = proxy.strip()
        updates["HTTPS_PROXY"] = clean_proxy if clean_proxy else None

    updated_keys: set[str] = set()
    new_lines: list[str] = []

    for line in existing_lines:
        active_match = _KEY_LINE_RE.match(line)
        if active_match:
            key = active_match.group(1)
            if key in updates:
                value = updates[key]
                if key not in updated_keys:
                    updated_keys.add(key)
                    if value is None:
                        new_lines.append(f"# {key}=")
                    else:
                        new_lines.append(f"{key}={_format_env_value(value)}")
                continue
            new_lines.append(line)
            continue

        commented_match = _COMMENTED_KEY_RE.match(line)
        if commented_match:
            key = commented_match.group(1)
            if key in updates and key not in updated_keys:
                value = updates[key]
                if value is not None:
                    updated_keys.add(key)
                    new_lines.append(f"{key}={_format_env_value(value)}")
                    continue
        new_lines.append(line)

    for key, value in updates.items():
        if key not in updated_keys and value is not None:
            new_lines.append(f"{key}={_format_env_value(value)}")

    shared_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = shared_path.with_name(shared_path.name + ".tmp")
    content = "\n".join(new_lines) + "\n"
    temp_path.write_text(content, encoding="utf-8")
    temp_path.replace(shared_path)
    try:
        os.chmod(shared_path, 0o600)
    except OSError:
        pass
    return shared_path

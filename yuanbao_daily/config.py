"""运行配置：环境变量解析与默认值。"""

from __future__ import annotations

from collections.abc import Mapping
import re
from pathlib import Path
import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from dotenv import dotenv_values

from .constants import (
    DEFAULT_AUTO_ACCEPT_PROTOCOL,
    DEFAULT_BASE_URL,
    DEFAULT_CARD_NAME,
    DEFAULT_DEVICE,
    DEFAULT_GENERATION_TIMEOUT,
    DEFAULT_MAX_RETRIES,
    DEFAULT_MAX_STEPS,
    DEFAULT_MODEL,
    DEFAULT_MODEL_REQUEST_TIMEOUT,
    DEFAULT_REASONING_EFFORT,
    DEFAULT_RETRY_COOLDOWN,
    DEFAULT_RUN_TIME,
    DEFAULT_STOP_WAYDROID_AFTER_RUN,
    DEFAULT_TEST_AUDIO,
    DEFAULT_TEST_IMAGE,
    DEFAULT_TEST_PROMPT,
    DEFAULT_TIMEZONE,
    REASONING_EFFORTS,
    ROOT,
)
from .errors import AgentError

_PASSTHROUGH_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE",
    "YUANBAO_DEBUG_PREFIX",
    "YUANBAO_FAILURE_ALERT_SECONDS",
)


def _read_env_file(path: Path) -> dict[str, str]:
    """读取单个 .env 文件中的有效键值对。"""
    return {
        key: value
        for key, value in dotenv_values(path).items()
        if value is not None
    }


def _resolve_shared_env_path(shared_spec: str, env_path: Path) -> Path:
    """解析共享配置路径；相对路径优先按实例配置同目录查找。"""
    candidate = Path(shared_spec).expanduser()
    if candidate.is_absolute():
        return candidate
    beside_instance = env_path.parent / candidate
    if beside_instance.exists():
        return beside_instance
    in_root = ROOT / candidate
    if in_root.exists():
        return in_root
    return beside_instance


def _first_env(
    *names: str,
    default: str = "",
    env: Mapping[str, str] | None = None,
) -> str:
    source = os.environ if env is None else env
    for name in names:
        value = source.get(name)
        if value is not None and value.strip() != "":
            return value.strip()
    return default


def _env_optional_int(
    name: str,
    env: Mapping[str, str] | None = None,
) -> int | None:
    """读取可选整数；空值表示使用 adb 默认端口（5037）。"""
    source = os.environ if env is None else env
    raw = source.get(name, "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError as exc:
        raise AgentError(f"配置 {name} 必须是整数") from exc
    if not 1024 <= value <= 65535:
        raise AgentError(f"配置 {name} 必须是 1024~65535 的端口号")
    return value


def _env_int(
    name: str,
    default: int,
    minimum: int = 0,
    env: Mapping[str, str] | None = None,
) -> int:
    source = os.environ if env is None else env
    raw = source.get(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise AgentError(f"配置 {name} 必须是整数") from exc
    if value < minimum:
        raise AgentError(f"配置 {name} 不能小于 {minimum}")
    return value


def _env_bool(
    name: str,
    default: bool,
    env: Mapping[str, str] | None = None,
) -> bool:
    source = os.environ if env is None else env
    raw = source.get(name)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise AgentError(f"配置 {name} 必须是布尔值")


def _env_choice(
    name: str,
    default: str,
    choices: set[str] | frozenset[str],
    env: Mapping[str, str] | None = None,
) -> str:
    value = _first_env(name, default=default, env=env).lower()
    if value not in choices:
        allowed = ", ".join(sorted(choices))
        raise AgentError(f"配置 {name} 必须是以下值之一：{allowed}")
    return value


def _project_path(value: str) -> Path:
    """解析配置路径；相对路径统一相对于项目目录，便于跨主机运行。"""
    path = Path(value).expanduser()
    return path if path.is_absolute() else ROOT / path


def parse_run_time(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", value.strip())
    if not match:
        raise AgentError(f"每日运行时间格式错误，应为 HH:MM：{value!r}")
    return int(match.group(1)), int(match.group(2))


@dataclass(frozen=True)
class Config:
    model_id: str
    reasoning_effort: str
    base_url: str
    api_key: str
    device: str
    # 独立 ADB server 端口：多实例并行时每个实例各用一个 server，
    # 避免共用 5037 时的串行锁竞争（并发 dump 会互相拖死）。
    adb_server_port: int | None
    stop_waydroid_after_run: bool
    auto_accept_protocol: bool
    run_time: str
    timezone_name: str
    max_retries: int
    retry_cooldown_seconds: int
    max_steps: int
    generation_timeout_seconds: int
    model_request_timeout_seconds: int
    test_prompt: str
    test_image_path: Path
    test_audio_path: Path
    card_name: str
    prompt_path: Path
    state_path: Path
    force_all_daily_tasks: bool
    scan_extra_tasks: bool

    @classmethod
    def from_env(cls, env_path: Path = ROOT / ".env") -> "Config":
        # 优先级：进程环境变量 > 实例配置文件(.env/.env.b) > 共享基础配置文件(.env.shared)。
        # 使用局部字典合并，避免同进程连续加载多份实例配置时互相污染设备与状态路径。
        instance_values = _read_env_file(env_path) if env_path.is_file() else {}
        shared_spec = (
            os.environ.get("SHARED_ENV_FILE")
            or instance_values.get("SHARED_ENV_FILE", "")
        ).strip()
        shared_values: dict[str, str] = {}
        if shared_spec:
            shared_path = _resolve_shared_env_path(shared_spec, env_path)
            try:
                same_file = shared_path.resolve() == env_path.resolve()
            except OSError:
                same_file = shared_path == env_path
            if not same_file:
                if not shared_path.is_file():
                    raise AgentError(f"共享配置文件不存在：{shared_path}")
                shared_values = _read_env_file(shared_path)

        merged: dict[str, str] = {
            **shared_values,
            **instance_values,
            **os.environ,
        }
        # 仅把代理和运行时诊断开关补入当前进程环境，供 httpx / reporting 读取。
        for key in _PASSTHROUGH_ENV_KEYS:
            value = merged.get(key)
            if value is not None and key not in os.environ:
                os.environ[key] = value

        model_id = _first_env("MODEL_ID", "LOCAL_LLM_MODEL", default=DEFAULT_MODEL, env=merged)
        reasoning_effort = _env_choice(
            "REASONING_EFFORT", DEFAULT_REASONING_EFFORT, REASONING_EFFORTS, env=merged
        )
        base_url = _first_env(
            "BASE_URL", "LOCAL_LLM_BASE_URL", default=DEFAULT_BASE_URL, env=merged
        ).rstrip("/")
        api_key = _first_env("API_KEY", "LOCAL_LLM_API_KEY", env=merged)
        if not api_key:
            raise AgentError("缺少 API_KEY，请在 .env 或环境变量中配置")
        run_time = _first_env("DAILY_RUN_TIME", default=DEFAULT_RUN_TIME, env=merged)
        parse_run_time(run_time)
        timezone_name = _first_env("TIMEZONE", "DAILY_TIMEZONE", default=DEFAULT_TIMEZONE, env=merged)
        try:
            ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError as exc:
            raise AgentError(f"找不到时区：{timezone_name}") from exc
        test_image = _project_path(
            _first_env("TEST_IMAGE_PATH", default=DEFAULT_TEST_IMAGE, env=merged)
        )
        test_audio = _project_path(
            _first_env("TEST_AUDIO_PATH", default=DEFAULT_TEST_AUDIO, env=merged)
        )
        prompt_path = _project_path(
            _first_env("PROMPT_PATH", default="prompts/每日任务提示词.md", env=merged)
        )
        state_path = _project_path(
            _first_env("STATE_PATH", default=".yuanbao_daily_state.json", env=merged)
        )
        config = cls(
            model_id=model_id,
            reasoning_effort=reasoning_effort,
            base_url=base_url,
            api_key=api_key,
            device=_first_env("ANDROID_DEVICE", default=DEFAULT_DEVICE, env=merged),
            adb_server_port=_env_optional_int("ADB_SERVER_PORT", env=merged),
            stop_waydroid_after_run=_env_bool(
                "STOP_WAYDROID_AFTER_RUN", DEFAULT_STOP_WAYDROID_AFTER_RUN, env=merged
            ),
            # 只自动确认元宝首次协议页；登录、验证码和扫码仍需人工完成。
            auto_accept_protocol=_env_bool(
                "AUTO_ACCEPT_PROTOCOL", DEFAULT_AUTO_ACCEPT_PROTOCOL, env=merged
            ),
            run_time=run_time,
            timezone_name=timezone_name,
            max_retries=_env_int("MAX_RETRIES", DEFAULT_MAX_RETRIES, minimum=1, env=merged),
            retry_cooldown_seconds=_env_int(
                "RETRY_COOLDOWN_SECONDS", DEFAULT_RETRY_COOLDOWN, minimum=0, env=merged
            ),
            max_steps=_env_int("MAX_STEPS", DEFAULT_MAX_STEPS, minimum=1, env=merged),
            generation_timeout_seconds=_env_int(
                "GENERATION_TIMEOUT_SECONDS", DEFAULT_GENERATION_TIMEOUT, minimum=5, env=merged
            ),
            model_request_timeout_seconds=_env_int(
                "MODEL_REQUEST_TIMEOUT_SECONDS", DEFAULT_MODEL_REQUEST_TIMEOUT, minimum=5, env=merged
            ),
            test_prompt=_first_env("TEST_PROMPT", default=DEFAULT_TEST_PROMPT, env=merged),
            test_image_path=test_image,
            test_audio_path=test_audio,
            # 兑换目标固定为三天卡，避免配置或模型误选其它商品。
            card_name=DEFAULT_CARD_NAME,
            prompt_path=prompt_path,
            state_path=state_path,
            force_all_daily_tasks=_env_bool("FORCE_ALL_DAILY_TASKS", False, env=merged),
            # 固定任务完成后由视觉模型巡查新增任务；默认开启。只做应用内、
            # 无外部影响的任务，邀请/外部 App/分享类会被明确排除。
            scan_extra_tasks=_env_bool("SCAN_EXTRA_TASKS", True, env=merged),
        )
        if not config.test_prompt or len(config.test_prompt) > 200:
            raise AgentError("TEST_PROMPT 为空或过长")
        if not config.test_image_path.is_file():
            raise AgentError(f"测试图片不存在：{config.test_image_path}")
        return config

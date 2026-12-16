"""强类型配置加载：支持单实例 .env 与共享 .env.shared 分层覆盖。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SKILL_PROMPT_REL = ".agents/skills/yuanbao-daily/SKILL.md"
DEFAULT_PROMPT_PATH = PROJECT_ROOT / DEFAULT_SKILL_PROMPT_REL

_FRONTMATTER_RE = re.compile(r"\A---\s*\n.*?\n---\s*(?:\n|$)", re.DOTALL)
_AGENT_ONLY_RE = re.compile(
    r"<!--\s*AGENT_ONLY_START\s*-->.*?<!--\s*AGENT_ONLY_END\s*-->",
    re.DOTALL,
)

VALID_REASONING_EFFORTS = frozenset(
    {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
)

TARGET_PACKAGE = "com.tencent.hunyuan.app.chat"
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_MANUAL_ACTION = 75
EXIT_RETRY_EXCEEDED = 76


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(raw: str | None, default: int, *, minimum: int | None = None) -> int:
    if raw is None or not raw.strip():
        return default
    value = int(raw.strip())
    if minimum is not None and value < minimum:
        raise ValueError(f"整数配置不能小于 {minimum}，实际值：{value}")
    return value


def _parse_float(raw: str | None, default: float, *, minimum: float | None = None) -> float:
    if raw is None or not raw.strip():
        return default
    value = float(raw.strip())
    if minimum is not None and value < minimum:
        raise ValueError(f"浮点配置不能小于 {minimum}，实际值：{value}")
    return value


def _resolve_path(raw: str, base_dir: Path) -> Path:
    path = Path(raw).expanduser()
    return path if path.is_absolute() else (base_dir / path).resolve()


def _resolve_prompt_path(raw: str, base_dir: Path) -> Path:
    """解析提示词路径；若仅配置了旧版 prompts/system.md 且文件已迁移，则自动指向 SKILL.md。"""
    cleaned = (raw or "").strip()
    if not cleaned:
        return DEFAULT_PROMPT_PATH
    resolved = _resolve_path(cleaned, base_dir)
    if not resolved.is_file() and cleaned.replace("\\", "/") in {"prompts/system.md", "system.md"}:
        if DEFAULT_PROMPT_PATH.is_file():
            return DEFAULT_PROMPT_PATH
    return resolved


def load_system_prompt(path: Path) -> str:
    """读取唯一权威提示源（支持标准 SKILL.md），剥离 YAML 头与外部 Agent 专用段落。"""
    text = path.read_text(encoding="utf-8")
    text = _FRONTMATTER_RE.sub("", text, count=1)
    text = _AGENT_ONLY_RE.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


@dataclass(frozen=True)
class Config:
    """单实例运行所需的全部配置。"""

    # VLM 模型与端点（仅 API 自编排模式必需；Agents CLI 模式可不填密钥）
    model_id: str = ""
    base_url: str = ""
    api_key: str = ""
    reasoning_effort: str = "medium"
    model_request_timeout: int = 180

    # KVM 模拟器实例
    instance_name: str = "inst1"
    avd_name: str = "yuanbao_a"
    emu_console_port: int = 5558
    adb_server_port: int = 5037
    emu_memory_mb: int = 2560
    emu_cores: int = 2
    emu_gpu: str = "host"
    stop_emulator_after_run: bool = True
    android_sdk: Path = Path.home() / "Android" / "Sdk"

    # 业务目标与运行边界
    card_name: str = "QQ超级会员3天卡"
    scan_extra_tasks: bool = True
    timezone_name: str = "Asia/Shanghai"
    max_steps: int = 120
    max_cost_units: float = 1200000.0
    max_stale_steps: int = 8
    image_max_side: int = 768
    image_jpeg_quality: int = 78
    generation_wait_timeout: float = 20.0
    gateway_down_budget_seconds: float = 600.0

    # 资源与输出目录
    test_image_path: Path = PROJECT_ROOT / "assets" / "测试题目.png"
    test_audio_path: Path = PROJECT_ROOT / "assets" / "语音测试.wav"
    prompt_path: Path = DEFAULT_PROMPT_PATH
    state_dir: Path = PROJECT_ROOT / "state"
    report_dir: Path = PROJECT_ROOT / "reports"

    @property
    def serial(self) -> str:
        return f"emulator-{self.emu_console_port}"

    @property
    def state_path(self) -> Path:
        return self.state_dir / f"{self.instance_name}.json"

    @classmethod
    def from_env(cls, env_file: Path | None = None, *, require_vlm: bool = True) -> Config:
        """从 .env（及可选 SHARED_ENV_FILE）和进程环境变量加载配置。"""
        base_dir = env_file.resolve().parent if env_file is not None else PROJECT_ROOT
        file_values: dict[str, str] = {}
        if env_file is not None and env_file.is_file():
            raw_primary = {
                k: v for k, v in dotenv_values(env_file).items() if v is not None
            }
            shared_ref = raw_primary.get("SHARED_ENV_FILE")
            if shared_ref:
                shared_path = _resolve_path(shared_ref, base_dir)
                if shared_path.is_file():
                    file_values.update(
                        {
                            k: v
                            for k, v in dotenv_values(shared_path).items()
                            if v is not None
                        }
                    )
            file_values.update(raw_primary)

        # 进程环境变量优先级高于文件
        merged: dict[str, str] = dict(file_values)
        for key, value in os.environ.items():
            if value:
                merged[key] = value

        def get(key: str, default: str = "") -> str:
            return merged.get(key, default).strip()

        api_key = get("API_KEY") or get("LOCAL_LLM_API_KEY") or get("OPENAI_API_KEY")
        model_id = get("MODEL_ID")
        base_url = get("BASE_URL")
        if require_vlm:
            if not api_key:
                raise ValueError("缺少 API_KEY（或 LOCAL_LLM_API_KEY / OPENAI_API_KEY）配置")
            if not model_id or not base_url:
                raise ValueError("缺少 MODEL_ID 或 BASE_URL 配置")

        effort = get("REASONING_EFFORT", "medium").lower()
        if effort not in VALID_REASONING_EFFORTS:
            raise ValueError(
                f"无效的 REASONING_EFFORT={effort}，允许值：{sorted(VALID_REASONING_EFFORTS)}"
            )

        sdk_raw = (
            get("ANDROID_SDK")
            or get("ANDROID_HOME")
            or get("ANDROID_SDK_ROOT")
            or str(Path.home() / "Android" / "Sdk")
        )

        return cls(
            model_id=model_id,
            base_url=base_url,
            api_key=api_key,
            reasoning_effort=effort,
            model_request_timeout=_parse_int(get("MODEL_REQUEST_TIMEOUT") or None, 180, minimum=15),
            instance_name=get("INSTANCE_NAME", "inst1"),
            avd_name=get("AVD_NAME", "yuanbao_a"),
            emu_console_port=_parse_int(get("EMU_CONSOLE_PORT") or None, 5558, minimum=5554),
            adb_server_port=_parse_int(get("ADB_SERVER_PORT") or None, 5037, minimum=1024),
            emu_memory_mb=_parse_int(get("EMU_MEMORY_MB") or None, 2560, minimum=1024),
            emu_cores=_parse_int(get("EMU_CORES") or None, 2, minimum=1),
            emu_gpu=get("EMU_GPU", "host"),
            stop_emulator_after_run=_parse_bool(get("STOP_EMULATOR_AFTER_RUN") or None, True),
            android_sdk=Path(sdk_raw).expanduser().resolve(),
            card_name=get("CARD_NAME", "QQ超级会员3天卡"),
            scan_extra_tasks=_parse_bool(get("SCAN_EXTRA_TASKS") or None, True),
            timezone_name=get("TIMEZONE", "Asia/Shanghai"),
            max_steps=_parse_int(get("MAX_STEPS") or None, 120, minimum=5),
            max_cost_units=_parse_float(get("MAX_COST_UNITS") or None, 1200000.0, minimum=1000.0),
            max_stale_steps=_parse_int(get("MAX_STALE_STEPS") or None, 8, minimum=2),
            image_max_side=_parse_int(get("IMAGE_MAX_SIDE") or None, 768, minimum=360),
            image_jpeg_quality=_parse_int(get("IMAGE_JPEG_QUALITY") or None, 78, minimum=40),
            generation_wait_timeout=_parse_float(
                get("GENERATION_WAIT_TIMEOUT") or None, 20.0, minimum=3.0
            ),
            gateway_down_budget_seconds=_parse_float(
                get("GATEWAY_DOWN_BUDGET_SECONDS") or None, 600.0, minimum=30.0
            ),
            test_image_path=_resolve_path(get("TEST_IMAGE_PATH", "assets/测试题目.png"), PROJECT_ROOT),
            test_audio_path=_resolve_path(get("TEST_AUDIO_PATH", "assets/语音测试.wav"), PROJECT_ROOT),
            prompt_path=_resolve_prompt_path(
                get("PROMPT_PATH", DEFAULT_SKILL_PROMPT_REL), PROJECT_ROOT
            ),
            state_dir=_resolve_path(get("STATE_DIR", "state"), PROJECT_ROOT),
            report_dir=_resolve_path(get("REPORT_DIR", "reports"), PROJECT_ROOT),
        )

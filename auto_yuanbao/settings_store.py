"""参数配置后端：.env.shared 与多实例资源读写、模型端点探测与 systemd 同步。

采用纯 Python 标准库实现（无第三方网络/解析依赖），确保在 miniconda3 GUI 环境
与项目 .venv 环境下均可零依赖运行。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .config import PROJECT_ROOT

REASONING_EFFORT_CHOICES: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)

MIN_EMU_MEMORY_MB = 2048
MAX_EMU_MEMORY_MB = 6144
MIN_EMU_CORES = 2
MAX_EMU_CORES = 6

DEFAULT_SHARED_ENV = PROJECT_ROOT / ".env.shared"
DEFAULT_INSTANCE_ENVS = (
    PROJECT_ROOT / ".env.inst1",
    PROJECT_ROOT / ".env.inst2",
)
DEFAULT_DEPLOY_SYSTEMD_DIR = PROJECT_ROOT / "deploy" / "systemd"
DEFAULT_SYSTEMD_USER_DIR = Path.home() / ".config" / "systemd" / "user"
TIMER_UNIT_NAME = "yuanbao-daily.timer"
SERVICE_UNIT_NAME = "yuanbao-daily.service"

_KEY_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_ONCALENDAR_TIME_RE = re.compile(r"^OnCalendar=.*?(\d{2}:\d{2}):\d{2}", re.MULTILINE)


@dataclass(frozen=True)
class AppSettings:
    """GUI 可编辑的全局模型、推理强度、单实例 KVM 资源与定时配置。"""

    base_url: str
    api_key: str
    proxy: str
    model_id: str
    reasoning_effort: str
    custom_models: tuple[str, ...]
    emu_memory_mb: int
    emu_cores: int
    daily_run_time: str


@dataclass(frozen=True)
class ModelProbeResult:
    """探测 OpenAI 兼容 /models 端点的结果。"""

    models: tuple[str, ...]
    effective_base_url: str
    probe_url: str


@dataclass(frozen=True)
class TimerStatus:
    """API 自动定时模式（systemd timer/service）的实时运行状态。"""

    installed: bool
    timer_enabled: bool
    timer_active: bool
    service_active: bool
    service_result: str
    daily_run_time: str
    next_trigger: str = ""

    @property
    def summary_text(self) -> str:
        if self.service_active:
            return f"API 定时模式：后台任务运行中（每日 {self.daily_run_time}）"
        if self.timer_enabled and self.timer_active:
            return f"API 定时模式：已开启（每日 {self.daily_run_time} 自动执行，开机自启）"
        if self.timer_enabled:
            return f"API 定时模式：已设开机自启但定时器未激活（每日 {self.daily_run_time}）"
        return "API 定时模式：已关闭（可由 Codex/Antigravity/OpenCode Agents 模式接管）"

    def to_dict(self) -> dict[str, Any]:
        return {
            "installed": self.installed,
            "timer_enabled": self.timer_enabled,
            "timer_active": self.timer_active,
            "service_active": self.service_active,
            "service_result": self.service_result,
            "daily_run_time": self.daily_run_time,
            "next_trigger": self.next_trigger,
            "summary": self.summary_text,
        }


SystemctlRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def _default_systemctl_runner(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["systemctl", "--user", *args],
        capture_output=True,
        text=True,
        timeout=12,
        check=False,
    )


def _parse_show_props(stdout: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for line in stdout.splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            props[key.strip()] = val.strip()
    return props


def normalize_base_url(raw: str) -> str:
    """规范化 BASE_URL，剔除误粘贴的 /chat/completions 或 /models 后缀。"""
    value = raw.strip().rstrip("/")
    if not value:
        raise ValueError("BASE_URL 不能为空")
    for suffix in ("/chat/completions", "/models"):
        if value.endswith(suffix):
            value = value[: -len(suffix)].rstrip("/")
            break
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("BASE_URL 必须以 http:// 或 https:// 开头且包含有效主机地址")
    return value


def build_probe_candidates(base_url: str) -> list[tuple[str, str]]:
    """构造 (effective_base_url, models_url) 探测候选列表。"""
    norm = normalize_base_url(base_url)
    path = urlsplit(norm).path.rstrip("/")
    out = [(norm, f"{norm}/models")]
    if not path.endswith("/v1") and not re.search(r"/v\d+$", path):
        with_v1 = f"{norm}/v1"
        out.append((with_v1, f"{with_v1}/models"))
    return out


def probe_models(
    base_url: str,
    api_key: str = "",
    *,
    proxy: str = "",
    timeout: float = 12.0,
) -> ModelProbeResult:
    """向 OpenAI 兼容端点发起 GET /models 探测可用模型列表。"""
    candidates = build_probe_candidates(base_url)
    headers = {"Accept": "application/json", "User-Agent": "auto-yuanbao/2.0"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    handlers: list[Any] = []
    if proxy.strip():
        handlers.append(ProxyHandler({"http": proxy.strip(), "https": proxy.strip()}))
    opener = build_opener(*handlers)

    last_err = "未收到有效模型列表"
    for eff_base, models_url in candidates:
        req = Request(models_url, headers=headers, method="GET")
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw)
        except HTTPError as exc:
            last_err = f"HTTP {exc.code} ({models_url})"
            continue
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            continue

        data = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(data, list):
            last_err = f"响应中缺少模型列表字段 data（{models_url}）"
            continue
        ids: list[str] = []
        seen: set[str] = set()
        for item in data:
            mid = item.get("id") if isinstance(item, dict) else (item if isinstance(item, str) else None)
            if isinstance(mid, str) and mid.strip() and mid.strip() not in seen:
                seen.add(mid.strip())
                ids.append(mid.strip())
        ids.sort()
        return ModelProbeResult(
            models=tuple(ids),
            effective_base_url=eff_base,
            probe_url=models_url,
        )

    raise RuntimeError(f"探测模型列表失败：{last_err}")


def _read_env_dict(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _KEY_LINE_RE.match(line)
        if not match:
            continue
        key = match.group(1)
        val = match.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        values[key] = val
    return values


def _format_env_value(value: str) -> str:
    if not value:
        return ""
    if any(ch in value for ch in (" ", "\t", "#", '"', "'")):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _upsert_env_file(path: Path, updates: dict[str, str]) -> None:
    """保留原有注释与未改动键，原地原子更新指定环境变量。"""
    lines = (
        path.read_text(encoding="utf-8", errors="ignore").splitlines()
        if path.is_file()
        else []
    )
    remaining = dict(updates)
    out: list[str] = []
    for line in lines:
        match = _KEY_LINE_RE.match(line)
        if match and match.group(1) in remaining:
            key = match.group(1)
            val = remaining.pop(key)
            out.append(f"{key}={_format_env_value(val)}")
        else:
            out.append(line)
    for key, val in remaining.items():
        out.append(f"{key}={_format_env_value(val)}")

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def validate_settings(settings: AppSettings) -> AppSettings:
    """严格校验用户输入的参数范围，防止错误配置导致 Android OOM 或定时器失效。"""
    base_url = normalize_base_url(settings.base_url)
    model_id = settings.model_id.strip()
    if not model_id:
        raise ValueError("MODEL_ID 不能为空")
    effort = settings.reasoning_effort.strip().lower()
    if effort not in REASONING_EFFORT_CHOICES:
        raise ValueError(f"推理强度必须为：{', '.join(REASONING_EFFORT_CHOICES)}")
    if not (MIN_EMU_MEMORY_MB <= int(settings.emu_memory_mb) <= MAX_EMU_MEMORY_MB):
        raise ValueError(
            f"单实例内存必须在 {MIN_EMU_MEMORY_MB}~{MAX_EMU_MEMORY_MB} MB 之间（推荐 3072 MB 防 OOM）"
        )
    if not (MIN_EMU_CORES <= int(settings.emu_cores) <= MAX_EMU_CORES):
        raise ValueError(
            f"单实例 CPU 核数必须在 {MIN_EMU_CORES}~{MAX_EMU_CORES} 核之间（推荐 3 核）"
        )
    run_time = settings.daily_run_time.strip()
    if not _TIME_RE.match(run_time):
        raise ValueError("每日定时格式必须为 24 小时制 HH:MM，例如 00:05")

    cleaned_custom = tuple(
        dict.fromkeys(m.strip() for m in settings.custom_models if m and m.strip())
    )
    return AppSettings(
        base_url=base_url,
        api_key=settings.api_key.strip(),
        proxy=settings.proxy.strip(),
        model_id=model_id,
        reasoning_effort=effort,
        custom_models=cleaned_custom,
        emu_memory_mb=int(settings.emu_memory_mb),
        emu_cores=int(settings.emu_cores),
        daily_run_time=run_time,
    )


def load_settings(
    shared_path: Path = DEFAULT_SHARED_ENV,
    instance_paths: tuple[Path, ...] = DEFAULT_INSTANCE_ENVS,
) -> AppSettings:
    """从 .env.shared（并回退读取首实例配置）加载当前参数。"""
    shared = _read_env_dict(shared_path)
    first_inst = _read_env_dict(instance_paths[0]) if instance_paths else {}

    def pick(key: str, default: str) -> str:
        return shared.get(key) or first_inst.get(key) or default

    raw_custom = shared.get("CUSTOM_MODELS", "")
    custom_models = tuple(
        dict.fromkeys(item.strip() for item in raw_custom.split(",") if item.strip())
    )
    effort = pick("REASONING_EFFORT", "medium").lower()
    if effort not in REASONING_EFFORT_CHOICES:
        effort = "medium"

    try:
        mem_mb = int(pick("EMU_MEMORY_MB", "3072"))
    except ValueError:
        mem_mb = 3072
    try:
        cores = int(pick("EMU_CORES", "3"))
    except ValueError:
        cores = 3

    return AppSettings(
        base_url=pick("BASE_URL", "http://localhost:3050/v1"),
        api_key=shared.get("API_KEY") or shared.get("LOCAL_LLM_API_KEY") or "",
        proxy=shared.get("HTTPS_PROXY", ""),
        model_id=pick("MODEL_ID", "meta/muse-spark-1.3-contributor"),
        reasoning_effort=effort,
        custom_models=custom_models,
        emu_memory_mb=max(MIN_EMU_MEMORY_MB, min(MAX_EMU_MEMORY_MB, mem_mb)),
        emu_cores=max(MIN_EMU_CORES, min(MAX_EMU_CORES, cores)),
        daily_run_time=pick("DAILY_RUN_TIME", "00:05"),
    )


def sync_systemd_units(
    settings: AppSettings,
    *,
    systemd_user_dir: Path = DEFAULT_SYSTEMD_USER_DIR,
    deploy_systemd_dir: Path | None = None,
    reload_daemon: bool = True,
    ctl_runner: SystemctlRunner = _default_systemctl_runner,
) -> list[str]:
    """将定时时间与宿主机安全资源上限同步到用户级 systemd 单元（缺失时可从模板安装）。"""
    notes: list[str] = []
    systemd_user_dir.mkdir(parents=True, exist_ok=True)
    timer_path = systemd_user_dir / TIMER_UNIT_NAME
    service_path = systemd_user_dir / SERVICE_UNIT_NAME

    if deploy_systemd_dir is not None and deploy_systemd_dir.is_dir():
        for unit_name in (SERVICE_UNIT_NAME, TIMER_UNIT_NAME):
            src = deploy_systemd_dir / unit_name
            dst = systemd_user_dir / unit_name
            if not dst.is_file() and src.is_file():
                shutil.copy2(src, dst)
                notes.append(f"已安装 systemd 单元：{unit_name}")

    if timer_path.is_file():
        timer_text = timer_path.read_text(encoding="utf-8")
        new_timer = re.sub(
            r"^OnCalendar=.*$",
            f"OnCalendar=*-*-* {settings.daily_run_time}:00 Asia/Shanghai",
            timer_text,
            flags=re.MULTILINE,
        )
        if new_timer != timer_text:
            timer_path.write_text(new_timer, encoding="utf-8")
            notes.append(f"已更新定时器为每日 {settings.daily_run_time}")

    if service_path.is_file():
        svc_text = service_path.read_text(encoding="utf-8")
        # 宿主机内存软硬上限：在客户机内存基础上加 2.0G / 3.0G 给 QEMU+KVM+Python 留足余量
        mem_high_mb = max(4608, settings.emu_memory_mb + 2048)
        mem_max_mb = max(5632, settings.emu_memory_mb + 3072)
        cpu_quota = (settings.emu_cores + 1) * 100
        new_svc = re.sub(r"^MemoryHigh=.*$", f"MemoryHigh={mem_high_mb}M", svc_text, flags=re.MULTILINE)
        new_svc = re.sub(r"^MemoryMax=.*$", f"MemoryMax={mem_max_mb}M", new_svc, flags=re.MULTILINE)
        new_svc = re.sub(r"^CPUQuota=.*$", f"CPUQuota={cpu_quota}%", new_svc, flags=re.MULTILINE)
        if new_svc != svc_text:
            service_path.write_text(new_svc, encoding="utf-8")
            notes.append(f"已同步 systemd 资源上限（MemoryMax={mem_max_mb}M, CPUQuota={cpu_quota}%）")

    if reload_daemon and notes:
        ctl_runner(["daemon-reload"])
    return notes


def get_api_timer_status(
    *,
    shared_path: Path = DEFAULT_SHARED_ENV,
    instance_paths: tuple[Path, ...] = DEFAULT_INSTANCE_ENVS,
    systemd_user_dir: Path = DEFAULT_SYSTEMD_USER_DIR,
    ctl_runner: SystemctlRunner = _default_systemctl_runner,
) -> TimerStatus:
    """查询 API 自动定时模式（systemd timer/service）的启用与激活状态。"""
    timer_path = systemd_user_dir / TIMER_UNIT_NAME
    service_path = systemd_user_dir / SERVICE_UNIT_NAME
    installed = timer_path.is_file() and service_path.is_file()

    run_time = load_settings(shared_path, instance_paths).daily_run_time
    if timer_path.is_file():
        match = _ONCALENDAR_TIME_RE.search(timer_path.read_text(encoding="utf-8", errors="ignore"))
        if match:
            run_time = match.group(1)

    t_proc = ctl_runner(
        [
            "show",
            TIMER_UNIT_NAME,
            "-p",
            "UnitFileState",
            "-p",
            "ActiveState",
            "-p",
            "NextElapseUSecRealtime",
        ]
    )
    t_props = _parse_show_props(t_proc.stdout) if t_proc.returncode == 0 else {}
    s_proc = ctl_runner(
        ["show", SERVICE_UNIT_NAME, "-p", "ActiveState", "-p", "Result"]
    )
    s_props = _parse_show_props(s_proc.stdout) if s_proc.returncode == 0 else {}

    unit_state = t_props.get("UnitFileState", "")
    timer_enabled = unit_state in {"enabled", "enabled-runtime", "static"}
    timer_active = t_props.get("ActiveState", "") in {"active", "activating", "waiting", "elapsed"}
    service_active = s_props.get("ActiveState", "") in {"active", "activating"}
    next_trigger = t_props.get("NextElapseUSecRealtime", "")
    if next_trigger in {"n/a", "0", ""}:
        next_trigger = ""

    return TimerStatus(
        installed=installed,
        timer_enabled=timer_enabled,
        timer_active=timer_active,
        service_active=service_active,
        service_result=s_props.get("Result", ""),
        daily_run_time=run_time,
        next_trigger=next_trigger,
    )


def set_api_timer_enabled(
    enabled: bool,
    *,
    stop_running_service: bool = False,
    shared_path: Path = DEFAULT_SHARED_ENV,
    instance_paths: tuple[Path, ...] = DEFAULT_INSTANCE_ENVS,
    systemd_user_dir: Path = DEFAULT_SYSTEMD_USER_DIR,
    deploy_systemd_dir: Path = DEFAULT_DEPLOY_SYSTEMD_DIR,
    ctl_runner: SystemctlRunner = _default_systemctl_runner,
) -> tuple[TimerStatus, list[str]]:
    """一键开启或关闭 API 自动定时模式（systemd timer 及可选正在运行的后台服务）。"""
    notes: list[str] = []
    settings = load_settings(shared_path, instance_paths)

    if enabled:
        notes.extend(
            sync_systemd_units(
                settings,
                systemd_user_dir=systemd_user_dir,
                deploy_systemd_dir=deploy_systemd_dir,
                reload_daemon=False,
                ctl_runner=ctl_runner,
            )
        )
        ctl_runner(["daemon-reload"])
        ctl_runner(["reset-failed", SERVICE_UNIT_NAME, TIMER_UNIT_NAME])
        proc = ctl_runner(["enable", "--now", TIMER_UNIT_NAME])
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip() or f"rc={proc.returncode}"
            raise RuntimeError(f"启用 API 定时模式失败：{err}")
        notes.append(f"已开启每日 {settings.daily_run_time} 自动定时模式并设开机自启")
    else:
        proc = ctl_runner(["disable", "--now", TIMER_UNIT_NAME])
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()
            # 若单元尚未安装或本来未启用，不应阻断停用操作
            if "No such file" not in err and "not loaded" not in err:
                raise RuntimeError(f"关闭 API 定时模式失败：{err or f'rc={proc.returncode}'}")
        notes.append("已关闭 API 自动定时模式（取消每日触发与开机自启）")
        if stop_running_service:
            s_proc = ctl_runner(["stop", SERVICE_UNIT_NAME])
            if s_proc.returncode == 0:
                notes.append("已停止后台运行中的 yuanbao-daily.service")
        ctl_runner(["reset-failed", SERVICE_UNIT_NAME, TIMER_UNIT_NAME])

    status = get_api_timer_status(
        shared_path=shared_path,
        instance_paths=instance_paths,
        systemd_user_dir=systemd_user_dir,
        ctl_runner=ctl_runner,
    )
    return status, notes


def save_settings(
    settings: AppSettings,
    *,
    shared_path: Path = DEFAULT_SHARED_ENV,
    instance_paths: tuple[Path, ...] = DEFAULT_INSTANCE_ENVS,
    systemd_user_dir: Path | None = DEFAULT_SYSTEMD_USER_DIR,
    reload_systemd: bool = True,
) -> tuple[AppSettings, list[str]]:
    """校验并原子写入 .env.shared、各实例 .env 及可选 systemd 单元。"""
    clean = validate_settings(settings)

    shared_updates = {
        "BASE_URL": clean.base_url,
        "MODEL_ID": clean.model_id,
        "REASONING_EFFORT": clean.reasoning_effort,
        "LOCAL_LLM_API_KEY": clean.api_key,
        "HTTPS_PROXY": clean.proxy,
        "CUSTOM_MODELS": ",".join(clean.custom_models),
        "EMU_MEMORY_MB": str(clean.emu_memory_mb),
        "EMU_CORES": str(clean.emu_cores),
        "DAILY_RUN_TIME": clean.daily_run_time,
    }
    _upsert_env_file(shared_path, shared_updates)

    inst_updates = {
        "EMU_MEMORY_MB": str(clean.emu_memory_mb),
        "EMU_CORES": str(clean.emu_cores),
        "REASONING_EFFORT": clean.reasoning_effort,
    }
    for inst_path in instance_paths:
        if inst_path.is_file():
            _upsert_env_file(inst_path, inst_updates)

    notes: list[str] = []
    if systemd_user_dir is not None:
        notes = sync_systemd_units(
            clean, systemd_user_dir=systemd_user_dir, reload_daemon=reload_systemd
        )
    return clean, notes

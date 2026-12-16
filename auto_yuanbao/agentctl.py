"""通用 AI Agent 复用入口（agentctl）：复用 KVM 启停、Axis-Grid、ZoomClick、包名围栏与兑换硬锁。"""

from __future__ import annotations

import fcntl
import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import (
    DEFAULT_SKILL_PROMPT_REL,
    PROJECT_ROOT,
    TARGET_PACKAGE,
    Config,
)
from .device import AdbDevice, AdbError
from .emulator import EmulatorError, EmulatorRuntime
from .guardrails import DailyState, Guardrails
from .models import ScreenFrame
from .settings_store import get_api_timer_status
from .toolkit import ActionToolkit
from .vision import render_zoom_crop

DEFAULT_FRAME_GEOM = {
    "image_width": 518,
    "image_height": 768,
    "device_width": 1080,
    "device_height": 1600,
}


@dataclass
class AgentCtlSession:
    """持久化单实例在多次 CLI 调用间的视觉对比缓存与截图几何信息。"""

    session_dir: Path
    step: int = 0
    frame_geom: dict[str, int] | None = None
    last_raw_file: str | None = None
    last_obs_file: str | None = None
    last_tap_points: list[tuple[int, int]] | None = None
    last_swipe_dir: str | None = None

    @property
    def meta_path(self) -> Path:
        return self.session_dir / "session.json"

    @classmethod
    def load(cls, config: Config) -> AgentCtlSession:
        session_dir = config.state_dir / "agentctl" / config.instance_name
        sess = cls(
            session_dir=session_dir,
            frame_geom=dict(DEFAULT_FRAME_GEOM),
            last_tap_points=[],
        )
        if not sess.meta_path.is_file():
            return sess
        try:
            raw = json.loads(sess.meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return sess
        if not isinstance(raw, dict):
            return sess
        geom = raw.get("frame_geom")
        if isinstance(geom, dict) and all(
            k in geom for k in ("image_width", "image_height", "device_width", "device_height")
        ):
            sess.frame_geom = {k: int(geom[k]) for k in DEFAULT_FRAME_GEOM}
        sess.step = int(raw.get("step", 0))
        sess.last_raw_file = raw.get("last_raw_file")
        sess.last_obs_file = raw.get("last_obs_file")
        pts = raw.get("last_tap_points") or []
        sess.last_tap_points = [
            (int(p[0]), int(p[1])) for p in pts if isinstance(p, list | tuple) and len(p) == 2
        ]
        sess.last_swipe_dir = raw.get("last_swipe_dir")
        return sess

    def save(self) -> None:
        self.session_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "step": self.step,
            "frame_geom": self.frame_geom or dict(DEFAULT_FRAME_GEOM),
            "last_raw_file": self.last_raw_file,
            "last_obs_file": self.last_obs_file,
            "last_tap_points": [list(p) for p in (self.last_tap_points or [])],
            "last_swipe_dir": self.last_swipe_dir,
        }
        tmp = self.meta_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.meta_path)

    def reset_visual_cache(self) -> None:
        self.step = 0
        self.last_raw_file = None
        self.last_obs_file = None
        self.last_tap_points = []
        self.last_swipe_dir = None
        if self.session_dir.is_dir():
            for p in self.session_dir.glob("obs_*.jpg"):
                p.unlink(missing_ok=True)
            for p in self.session_dir.glob("raw_*.jpg"):
                p.unlink(missing_ok=True)

    def read_last_raw_bytes(self) -> bytes | None:
        if not self.last_raw_file:
            return None
        path = self.session_dir / self.last_raw_file
        if path.is_file():
            return path.read_bytes()
        return None

    def save_raw_frame(self, jpeg_bytes: bytes, frame: ScreenFrame) -> None:
        self.session_dir.mkdir(parents=True, exist_ok=True)
        name = "raw_latest.jpg"
        (self.session_dir / name).write_bytes(jpeg_bytes)
        self.last_raw_file = name
        self.frame_geom = {
            "image_width": frame.image_width,
            "image_height": frame.image_height,
            "device_width": frame.device_width,
            "device_height": frame.device_height,
        }

    def save_obs_image(self, jpeg_bytes: bytes, *, suffix: str = "") -> Path:
        self.session_dir.mkdir(parents=True, exist_ok=True)
        filename = f"obs_{self.step:04d}{suffix}.jpg"
        path = self.session_dir / filename
        path.write_bytes(jpeg_bytes)
        self.last_obs_file = filename
        # 仅保留最近 30 张观察帧，防止磁盘无界增长
        existing = sorted(self.session_dir.glob("obs_*.jpg"))
        for old in existing[:-30]:
            old.unlink(missing_ok=True)
        return path

    def ref_frame(self) -> ScreenFrame:
        geom = self.frame_geom or DEFAULT_FRAME_GEOM
        return ScreenFrame(
            jpeg_bytes=b"",
            image_width=int(geom["image_width"]),
            image_height=int(geom["image_height"]),
            device_width=int(geom["device_width"]),
            device_height=int(geom["device_height"]),
            image_sha256="ref",
            foreground_package=TARGET_PACKAGE,
            foreground_activity="",
            captured_at=0.0,
        )


def _discover_instance_envs(project_root: Path = PROJECT_ROOT) -> list[Path]:
    return sorted(p for p in project_root.glob(".env.inst*") if p.is_file())


def check_serial_safety(
    config: Config,
    *,
    project_root: Path = PROJECT_ROOT,
    runtime_factory: Callable[[Config], Any] = EmulatorRuntime,
) -> str | None:
    """检查串行互斥：禁止在 API 定时批跑或另一台 KVM 运行期间并行启动第二个模拟器。"""
    lock_path = project_root / ".serial.lock"
    if lock_path.is_file():
        try:
            with lock_path.open("r+") as lock_fp:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)
        except BlockingIOError:
            return (
                "检测到 API 串行调度正在持有 .serial.lock 运行，请先等待完成"
                "或执行 timer disable --stop-service 后重试"
            )

    for sibling_env in _discover_instance_envs(project_root):
        try:
            other_cfg = Config.from_env(sibling_env, require_vlm=False)
        except ValueError:
            continue
        if other_cfg.avd_name == config.avd_name and other_cfg.serial == config.serial:
            continue
        other_rt = runtime_factory(other_cfg)
        pids = other_rt._qemu_pids() if hasattr(other_rt, "_qemu_pids") else []
        if pids or other_rt.is_running():
            return (
                f"检测到另一台 KVM 模拟器 {other_cfg.avd_name}（{sibling_env.name}）仍在运行！"
                f"为确保宿主机内存安全，请先执行：agentctl down --env-file {sibling_env.name}"
            )
    return None


def _make_device(config: Config, runtime: Any) -> AdbDevice:
    adb_bin = getattr(runtime, "adb_bin", config.android_sdk / "platform-tools" / "adb")
    return AdbDevice(
        config.serial,
        adb_bin,
        server_port=config.adb_server_port,
        image_max_side=config.image_max_side,
        image_jpeg_quality=config.image_jpeg_quality,
    )


def _load_steps_arg(raw: str) -> list[Any]:
    text = raw.strip()
    if text.startswith("@"):
        text = Path(text[1:]).expanduser().read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, list) or not data:
        raise ValueError("--steps 必须是非空 JSON 数组")
    return data


def _build_response(
    *,
    ok: bool,
    config: Config,
    state: DailyState,
    session: AgentCtlSession,
    toolkit: ActionToolkit,
    message: str,
    frame: ScreenFrame | None = None,
    screen_image: Path | None = None,
    full_image: Path | None = None,
    warning: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": ok,
        "instance": config.instance_name,
        "avd": config.avd_name,
        "phase": state.phase,
        "tasks_done": state.tasks_done,
        "exchange_status": state.exchange_status,
        "card_name": config.card_name,
        "scan_extra_tasks": config.scan_extra_tasks,
        "step": session.step,
        "message": message,
        "instruction": toolkit.phase_instruction(step=session.step),
    }
    if warning:
        payload["warning"] = warning
    if screen_image is not None:
        payload["screen_image"] = str(screen_image)
    if full_image is not None:
        payload["full_image"] = str(full_image)
    if frame is not None:
        payload["image_width"] = frame.image_width
        payload["image_height"] = frame.image_height
        payload["foreground_package"] = frame.foreground_package
    if extra:
        payload.update(extra)
    return payload


def _extract_warning(status_text: str) -> str:
    lines = [ln.strip() for ln in status_text.splitlines() if ln.strip().startswith("⚠️")]
    return "\n".join(lines)


def _create_toolkit(
    config: Config,
    device: AdbDevice,
    state: DailyState,
    session: AgentCtlSession,
) -> ActionToolkit:
    guardrails = Guardrails(config, state)
    toolkit = ActionToolkit(config, device, state, guardrails)
    toolkit.last_raw_jpeg = session.read_last_raw_bytes()
    toolkit.last_tap_points = list(session.last_tap_points or [])
    toolkit.last_swipe_dir = session.last_swipe_dir
    return toolkit


def handle_agentctl(
    args: Any,
    *,
    project_root: Path = PROJECT_ROOT,
    runtime_factory: Callable[[Config], Any] = EmulatorRuntime,
    device_factory: Callable[[Config, Any], Any] = _make_device,
) -> tuple[int, dict[str, Any]]:
    """分发并执行 agentctl 子命令，返回 (exit_code, json_payload)。"""
    subcmd = args.agentctl_cmd

    if subcmd == "status":
        env_paths = (
            [Path(args.env_file)]
            if getattr(args, "env_file", None) is not None
            else _discover_instance_envs(project_root)
        )
        instances: list[dict[str, Any]] = []
        for env_p in env_paths:
            try:
                cfg = Config.from_env(env_p, require_vlm=False)
            except ValueError as exc:
                instances.append({"env_file": str(env_p), "error": str(exc)})
                continue
            rt = runtime_factory(cfg)
            st = DailyState.load(cfg.state_path, cfg.timezone_name)
            instances.append(
                {
                    "env_file": str(env_p),
                    "instance": cfg.instance_name,
                    "avd": cfg.avd_name,
                    "serial": cfg.serial,
                    "running": bool(rt.is_running()),
                    "phase": st.phase,
                    "tasks_done": st.tasks_done,
                    "exchange_status": st.exchange_status,
                    "last_summary": st.last_summary,
                }
            )
        timer = get_api_timer_status().to_dict()
        return 0, {
            "ok": True,
            "skill_path": str(project_root / DEFAULT_SKILL_PROMPT_REL),
            "api_timer": timer,
            "instances": instances,
        }

    config = Config.from_env(Path(args.env_file), require_vlm=False)
    runtime = runtime_factory(config)
    device = device_factory(config, runtime)
    session = AgentCtlSession.load(config)
    state = DailyState.load(config.state_path, config.timezone_name)

    if subcmd == "up":
        conflict = check_serial_safety(
            config, project_root=project_root, runtime_factory=runtime_factory
        )
        if conflict:
            toolkit = _create_toolkit(config, device, state, session)
            return 1, _build_response(
                ok=False, config=config, state=state, session=session, toolkit=toolkit, message=conflict
            )
        try:
            started_dev = runtime.ensure_started(
                log_path=config.state_dir.parent / "logs" / f"emu_{config.instance_name}.log"
            )
            if started_dev is not None and device_factory is _make_device:
                device = started_dev
        except EmulatorError as exc:
            toolkit = _create_toolkit(config, device, state, session)
            return 1, _build_response(
                ok=False, config=config, state=state, session=session, toolkit=toolkit, message=str(exc)
            )
        if getattr(args, "reset_daily", False):
            state = DailyState(date=state.date)
            state.save(config.state_path)
        if getattr(args, "fresh", False) or getattr(args, "reset_daily", False):
            session.reset_visual_cache()
        toolkit = _create_toolkit(config, device, state, session)

        grant_fn = getattr(device, "grant_runtime_permissions", None)
        if callable(grant_fn):
            grant_fn(TARGET_PACKAGE)
        if config.test_image_path.is_file():
            try:
                device.push_test_image(config.test_image_path)
            except AdbError:
                pass
        device.launch_app(TARGET_PACKAGE)
        wait_launched = getattr(device, "wait_app_launched", None)
        if callable(wait_launched):
            wait_launched(TARGET_PACKAGE, timeout=22.0)
        else:
            device.wait_settled(timeout=18.0)

        frame = device.capture_frame()
        session.step += 1
        session.last_tap_points = []
        session.last_swipe_dir = None
        session.save_raw_frame(frame.jpeg_bytes, frame)
        obs_path = session.save_obs_image(frame.jpeg_bytes)
        session.save()

        kb_fn = getattr(device, "is_keyboard_visible", None)
        return 0, _build_response(
            ok=True,
            config=config,
            state=state,
            session=session,
            toolkit=toolkit,
            frame=frame,
            screen_image=obs_path,
            message=f"模拟器 {config.avd_name} 已就绪并打开元宝，请查看 screen_image 截图",
            extra={"keyboard_visible": bool(kb_fn()) if callable(kb_fn) else False},
        )

    toolkit = _create_toolkit(config, device, state, session)

    if subcmd == "down":
        runtime.stop()
        session.reset_visual_cache()
        session.save()
        return 0, _build_response(
            ok=True,
            config=config,
            state=state,
            session=session,
            toolkit=toolkit,
            message=f"已优雅关闭模拟器 {config.avd_name} 并清理临时观察帧",
        )

    if subcmd in {"mark-phase", "skip-redeem", "finish"}:
        if subcmd == "mark-phase":
            result, _, _ = toolkit.dispatch_tool(
                "mark_phase",
                {"next_phase": args.next_phase, "summary": args.summary},
                session.ref_frame(),
            )
        elif subcmd == "skip-redeem":
            result, _, _ = toolkit.dispatch_tool(
                "skip_redeem", {"reason": args.reason}, session.ref_frame()
            )
        else:
            result, _, _ = toolkit.dispatch_tool(
                "finish", {"summary": args.summary}, session.ref_frame()
            )
            if result.ok and getattr(args, "down", False):
                runtime.stop()
                session.reset_visual_cache()
                session.save()
        return (0 if result.ok else 1), _build_response(
            ok=result.ok,
            config=config,
            state=state,
            session=session,
            toolkit=toolkit,
            message=result.message,
        )

    # 其余交互与截图命令均要求目标实例正在运行
    if not runtime.is_running():
        return 1, _build_response(
            ok=False,
            config=config,
            state=state,
            session=session,
            toolkit=toolkit,
            message=f"模拟器 {config.avd_name} 未运行，请先执行 agentctl up --env-file {args.env_file}",
        )

    if subcmd == "observe":
        frame = device.capture_frame()
        session.step += 1
        session.last_tap_points = []
        session.last_swipe_dir = None
        session.save_raw_frame(frame.jpeg_bytes, frame)
        obs_path = session.save_obs_image(frame.jpeg_bytes)
        session.save()
        kb_fn = getattr(device, "is_keyboard_visible", None)
        return 0, _build_response(
            ok=True,
            config=config,
            state=state,
            session=session,
            toolkit=toolkit,
            frame=frame,
            screen_image=obs_path,
            message="已刷新最新截屏",
            extra={"keyboard_visible": bool(kb_fn()) if callable(kb_fn) else False},
        )

    if subcmd == "zoom":
        frame = device.capture_frame()
        session.step += 1
        session.last_tap_points = []
        session.last_swipe_dir = None
        session.save_raw_frame(frame.jpeg_bytes, frame)
        zoom_jpeg, (gx0, gy0, gx1, gy1) = render_zoom_crop(frame, args.x, args.y)
        zoom_path = session.save_obs_image(zoom_jpeg, suffix="_zoom")
        session.save()
        return 0, _build_response(
            ok=True,
            config=config,
            state=state,
            session=session,
            toolkit=toolkit,
            frame=frame,
            screen_image=zoom_path,
            message=(
                f"已生成 ({args.x},{args.y}) 局部无损放大图（整屏全局范围 x=[{gx0}..{gx1}], y=[{gy0}..{gy1}]）；"
                "图中数字仍为整屏全局坐标，切勿按局部尺寸换算"
            ),
            extra={"zoom_bounds": [gx0, gy0, gx1, gy1], "auto_zoomed": False},
        )

    if subcmd == "push-image":
        result, _, _ = toolkit.dispatch_tool("push_test_image", {}, session.ref_frame())
        return (0 if result.ok else 1), _build_response(
            ok=result.ok,
            config=config,
            state=state,
            session=session,
            toolkit=toolkit,
            message=result.message,
        )

    if subcmd == "inject-voice":
        ref_frame = session.ref_frame()
        if session.frame_geom is None:
            ref_frame = device.capture_frame()
        result, _, _ = toolkit.dispatch_tool(
            "inject_voice",
            {"x": args.x, "y": args.y, "duration_ms": args.duration_ms},
            ref_frame,
        )
        curr_frame = device.capture_frame()
        session.step += 1
        session.last_tap_points = []
        session.last_swipe_dir = None
        session.save_raw_frame(curr_frame.jpeg_bytes, curr_frame)
        obs_path = session.save_obs_image(curr_frame.jpeg_bytes)
        session.save()
        return (0 if result.ok else 1), _build_response(
            ok=result.ok,
            config=config,
            state=state,
            session=session,
            toolkit=toolkit,
            frame=curr_frame,
            screen_image=obs_path,
            message=result.message,
        )

    if subcmd == "confirm-redeem":
        pre_frame = device.capture_frame()
        result, _, _ = toolkit.dispatch_tool(
            "confirm_redeem",
            {
                "product_name": args.product_name,
                "points": args.points,
                "cost": args.cost,
                "x": args.x,
                "y": args.y,
            },
            pre_frame,
        )
        post_frame = device.capture_frame()
        session.step += 1
        session.last_tap_points = []
        session.last_swipe_dir = None
        session.save_raw_frame(post_frame.jpeg_bytes, post_frame)
        obs_path = session.save_obs_image(post_frame.jpeg_bytes)
        session.save()
        return (0 if result.ok else 1), _build_response(
            ok=result.ok,
            config=config,
            state=state,
            session=session,
            toolkit=toolkit,
            frame=post_frame,
            screen_image=obs_path,
            message=result.message,
        )

    if subcmd == "act":
        try:
            steps = _load_steps_arg(args.steps)
        except (OSError, ValueError) as exc:
            return 1, _build_response(
                ok=False,
                config=config,
                state=state,
                session=session,
                toolkit=toolkit,
                message=f"解析 --steps 失败：{exc}",
            )

        prev_raw = session.read_last_raw_bytes()
        if prev_raw is None or session.frame_geom is None:
            pre_frame = device.capture_frame()
            prev_raw = pre_frame.jpeg_bytes
            session.save_raw_frame(prev_raw, pre_frame)
        else:
            pre_frame = session.ref_frame()

        act_args = {
            "steps": steps,
            "wait_settled": bool(args.wait_settled),
            "note": getattr(args, "note", "") or "",
        }
        try:
            result, markers, _ = toolkit.dispatch_tool("act", act_args, pre_frame)
        except AdbError as exc:
            return 1, _build_response(
                ok=False,
                config=config,
                state=state,
                session=session,
                toolkit=toolkit,
                message=f"设备操作异常：{exc}",
            )

        toolkit.record_post_action_intent("act", act_args, result, markers, prev_raw)
        curr_frame = device.capture_frame()
        obs_frame, status_text, was_zoomed = toolkit.prepare_observation_frame(
            curr_frame,
            curr_frame.jpeg_bytes,
            toolkit.phase_instruction(step=session.step + 1),
        )

        session.step += 1
        session.last_tap_points = list(toolkit.last_tap_points)
        session.last_swipe_dir = toolkit.last_swipe_dir
        session.save_raw_frame(curr_frame.jpeg_bytes, curr_frame)
        if was_zoomed:
            full_path = session.save_obs_image(curr_frame.jpeg_bytes)
            screen_path = session.save_obs_image(obs_frame.jpeg_bytes, suffix="_zoom")
        else:
            full_path = None
            screen_path = session.save_obs_image(curr_frame.jpeg_bytes)
        session.save()

        kb_fn = getattr(device, "is_keyboard_visible", None)
        warning = _extract_warning(status_text)
        return (0 if result.ok else 1), _build_response(
            ok=result.ok,
            config=config,
            state=state,
            session=session,
            toolkit=toolkit,
            frame=obs_frame if was_zoomed else curr_frame,
            screen_image=screen_path,
            full_image=full_path,
            warning=warning,
            message=result.message,
            extra={
                "auto_zoomed": was_zoomed,
                "keyboard_visible": bool(kb_fn()) if callable(kb_fn) else False,
                "raw_sha256_prefix": hashlib.sha256(curr_frame.jpeg_bytes).hexdigest()[:12],
            },
        )

    return 1, {"ok": False, "message": f"未知 agentctl 子命令：{subcmd}"}


def print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)


def run_agentctl_cli(args: Any) -> int:
    try:
        rc, payload = handle_agentctl(args)
    except Exception as exc:
        print(json.dumps({"ok": False, "message": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    print_json(payload)
    return rc

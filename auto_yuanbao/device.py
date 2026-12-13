"""纯 ADB 设备层：截屏压缩、坐标映射、输入控制、包名检测与画面静止等待。

彻底移除易超时的 uiautomator dump，只使用稳定且毫秒级响应的 ADB 原语。
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image

from .config import TARGET_PACKAGE
from .models import ScreenFrame
from .vision import annotate_missed_tap as _vision_annotate_missed_tap
from .vision import is_spacebar_narrow_cjk, render_axis_grid

_ESCAPE_ADB_CHARS = set("()<>|;&*\\~\"'`$!?")
_WINDOW_FOCUS_RE = re.compile(
    r"(?:mCurrentFocus|mFocusedApp|topResumedActivity)=.*?([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+)/([a-zA-Z0-9_.$]+)"
)


class AdbError(RuntimeError):
    """ADB 命令执行异常。"""


def encode_adb_text(text: str) -> str:
    """将纯 ASCII 文本编码为 `adb shell input text` 安全参数。"""
    out: list[str] = []
    for ch in text:
        if ch == " ":
            out.append("%s")
        elif ch in _ESCAPE_ADB_CHARS:
            out.append(f"\\{ch}")
        elif 32 < ord(ch) < 127:
            out.append(ch)
    return "".join(out)


def generate_connectivity_prompt() -> str:
    """生成极短、唯一且要求仅输出 ok 的连通性测试文本。

    设计目标：
    1. 强约束元宝仅输出 "ok"，禁止多余解释，将 AI 回复时间压到 1~3 秒；
    2. 附带 4 位随机标识，避免元宝因重复文本忽略计数；
    3. 纯 ASCII 文本，避免中文输入法兼容问题。
    """
    nonce = secrets.token_hex(2)
    return f"Connectivity test #{nonce}: reply ONLY ok, no other text."


class AdbDevice:
    """面向单个模拟器实例的纯 ADB 控制器。"""

    def __init__(
        self,
        serial: str,
        adb_bin: Path | str = "adb",
        *,
        server_port: int = 5037,
        image_max_side: int = 960,
        image_jpeg_quality: int = 80,
    ):
        self.serial = serial
        self.adb_bin = str(adb_bin)
        self.server_port = server_port
        self.image_max_side = image_max_side
        self.image_jpeg_quality = image_jpeg_quality
        self._last_device_size: tuple[int, int] = (1080, 1600)

    def _base_cmd(self) -> list[str]:
        return [self.adb_bin, "-P", str(self.server_port), "-s", self.serial]

    def run(
        self,
        *args: str,
        timeout: float = 20.0,
        check: bool = True,
        binary: bool = False,
    ) -> subprocess.CompletedProcess:
        cmd = [*self._base_cmd(), *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=not binary,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"ADB 超时（{timeout:.0f}s）：{' '.join(args[:3])}") from exc
        except OSError as exc:
            raise AdbError(f"无法执行 ADB：{exc}") from exc

        if check and proc.returncode != 0:
            err = (
                proc.stderr.decode("utf-8", errors="ignore")
                if binary and isinstance(proc.stderr, bytes)
                else str(proc.stderr)
            ).strip()
            raise AdbError(f"ADB 失败（rc={proc.returncode}）：{err[:200]}")
        return proc

    def shell(self, *args: str, timeout: float = 15.0, check: bool = True) -> str:
        proc = self.run("shell", *args, timeout=timeout, check=check, binary=False)
        return str(proc.stdout)

    def keep_awake(self) -> None:
        """开启常亮并唤醒屏幕，防止后台模拟器锁屏黑屏。"""
        with contextlib.suppress(AdbError):
            self.shell("svc", "power", "stayon", "true", timeout=10, check=False)
            self.shell("input", "keyevent", "KEYCODE_WAKEUP", timeout=10, check=False)
            self.shell("wm", "dismiss-keyguard", timeout=10, check=False)

    def grant_runtime_permissions(self, package: str = TARGET_PACKAGE) -> None:
        """预授元宝相机、麦克风与相册读取权限，彻底消除拍题/P图时的系统授权弹窗。"""
        perms = (
            "android.permission.CAMERA",
            "android.permission.RECORD_AUDIO",
            "android.permission.READ_MEDIA_IMAGES",
            "android.permission.READ_EXTERNAL_STORAGE",
            "android.permission.WRITE_EXTERNAL_STORAGE",
        )
        for perm in perms:
            with contextlib.suppress(AdbError):
                self.shell("pm", "grant", package, perm, timeout=8, check=False)

    def is_keyboard_visible(self) -> bool:
        """通过 dumpsys input_method 毫秒级检测软键盘当前是否弹出。"""
        with contextlib.suppress(AdbError):
            out = self.shell("dumpsys", "input_method", timeout=8, check=False)
            return "mInputShown=true" in out
        return False

    def hide_keyboard_if_shown(self) -> bool:
        """仅当软键盘确实弹出时发 BACK 收起，使发送按钮还原至截屏原始位置。"""
        if self.is_keyboard_visible():
            self.press_back()
            time.sleep(0.4)
            return True
        return False

    def launch_app(self, package: str = TARGET_PACKAGE) -> None:
        """拉起指定应用到前台。"""
        self.shell(
            "monkey",
            "-p",
            package,
            "-c",
            "android.intent.category.LAUNCHER",
            "1",
            timeout=15,
            check=False,
        )

    def force_stop(self, package: str = TARGET_PACKAGE) -> None:
        with contextlib.suppress(AdbError):
            self.shell("am", "force-stop", package, timeout=15, check=False)

    def wait_network_ready(self, timeout: float = 30.0) -> bool:
        """等待模拟器网络连通，避免启动初期瞬态断网误报登录失效。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            out = self.shell("dumpsys", "connectivity", timeout=10, check=False)
            if "VALIDATED" in out or "CONNECTED/CONNECTED" in out:
                return True
            time.sleep(1.5)
        return False

    def foreground_info(self) -> tuple[str, str]:
        """快速获取当前前台包名与 Activity（毫秒级，不触发 uiautomator）。"""
        for cmd in (
            ("dumpsys", "window", "displays"),
            ("dumpsys", "activity", "activities"),
        ):
            try:
                out = self.shell(*cmd, timeout=8, check=False)
            except AdbError:
                continue
            for line in out.splitlines():
                if (
                    "mCurrentFocus" in line
                    or "mFocusedApp" in line
                    or "topResumedActivity" in line
                ):
                    match = _WINDOW_FOCUS_RE.search(line)
                    if match:
                        return match.group(1), match.group(2)
        return "", ""

    def capture_raw_png(self, timeout: float = 15.0) -> bytes:
        proc = self.run("exec-out", "screencap", "-p", timeout=timeout, check=True, binary=True)
        raw = bytes(proc.stdout)
        if len(raw) < 64 or not raw.startswith(b"\x89PNG"):
            raise AdbError("截屏返回数据不是有效 PNG")
        return raw

    def capture_frame(self) -> ScreenFrame:
        """截取设备画面并缩放为低 token 占用的 JPEG，同时采集前台包名。"""
        raw_png = self.capture_raw_png()
        with Image.open(io.BytesIO(raw_png)) as opened:
            rgb = opened.convert("RGB")
            dev_w, dev_h = rgb.size
            self._last_device_size = (dev_w, dev_h)
            max_side = max(dev_w, dev_h)
            if max_side > self.image_max_side:
                scale = self.image_max_side / max_side
                img_w = max(1, round(dev_w * scale))
                img_h = max(1, round(dev_h * scale))
                resized = rgb.resize((img_w, img_h), Image.Resampling.LANCZOS)
            else:
                img_w, img_h = dev_w, dev_h
                resized = rgb
            gridded = render_axis_grid(resized)
            buf = io.BytesIO()
            gridded.save(buf, format="JPEG", quality=self.image_jpeg_quality, optimize=True)
            jpeg_bytes = buf.getvalue()

        pkg, act = self.foreground_info()
        digest = hashlib.sha256(jpeg_bytes).hexdigest()
        return ScreenFrame(
            jpeg_bytes=jpeg_bytes,
            image_width=img_w,
            image_height=img_h,
            device_width=dev_w,
            device_height=dev_h,
            image_sha256=digest,
            foreground_package=pkg,
            foreground_activity=act,
            captured_at=time.time(),
            raw_png=raw_png,
        )

    def _capture_tiny_gray(self) -> bytes:
        """采集极小灰度缩略图用于帧差静止检测（低开销）。"""
        raw = self.capture_raw_png(timeout=12.0)
        with Image.open(io.BytesIO(raw)) as opened:
            tiny = opened.convert("L").resize((90, 134), Image.Resampling.BILINEAR)
            return tiny.tobytes()

    @staticmethod
    def frame_diff_mad(jpeg_a: bytes, jpeg_b: bytes) -> float:
        """计算两张缩放 JPEG 的灰度平均绝对差，用于判断点击后画面是否真的变化。"""
        try:
            with Image.open(io.BytesIO(jpeg_a)) as ia, Image.open(io.BytesIO(jpeg_b)) as ib:
                ga = ia.convert("L").resize((90, 134), Image.Resampling.BILINEAR).tobytes()
                gb = ib.convert("L").resize((90, 134), Image.Resampling.BILINEAR).tobytes()
            return AdbDevice._frame_mad(ga, gb)
        except OSError:
            return 255.0

    @staticmethod
    def annotate_missed_tap(jpeg_bytes: bytes, x: int, y: int) -> bytes:
        """在截屏副本上用高对比度红圈十字标出未命中的点击坐标，供 VLM 下一帧肉眼校准。"""
        return _vision_annotate_missed_tap(jpeg_bytes, x, y)

    @staticmethod
    def _frame_mad(a: bytes, b: bytes) -> float:
        if len(a) != len(b) or not a:
            return 255.0
        total = sum(abs(x - y) for x, y in zip(a, b, strict=False))
        return total / len(a)

    def wait_app_launched(
        self,
        package: str = TARGET_PACKAGE,
        *,
        timeout: float = 22.0,
        poll_interval: float = 1.2,
    ) -> float:
        """等待应用越过纯白开屏 Logo 进入实际可交互界面后再交由 VLM。"""
        start = time.monotonic()
        deadline = start + timeout
        time.sleep(2.5)
        while time.monotonic() < deadline:
            pkg, act = self.foreground_info()
            act_lower = act.lower()
            is_splash = any(k in act_lower for k in ("splash", "welcome", "boot", "launcher"))
            if pkg == package and not is_splash:
                try:
                    tiny = self._capture_tiny_gray()
                    # 计算非纯白像素比例（亮度 < 245），排除纯白开屏 Logo
                    non_white = sum(1 for px in tiny if px < 245) / max(1, len(tiny))
                    if non_white >= 0.08:
                        time.sleep(1.0)
                        return time.monotonic() - start
                except AdbError:
                    pass
            time.sleep(poll_interval)
        return time.monotonic() - start

    def wait_settled(
        self,
        *,
        initial_delay: float = 1.2,
        timeout: float = 20.0,
        poll_interval: float = 1.0,
        mad_threshold: float = 1.2,
        stable_rounds: int = 2,
    ) -> float:
        """基于帧差等待页面动画或 AI 回复生成完毕，返回实际等待秒数。"""
        start = time.monotonic()
        time.sleep(max(0.2, initial_delay))
        deadline = start + timeout
        try:
            prev = self._capture_tiny_gray()
        except AdbError:
            return time.monotonic() - start

        calm = 0
        while time.monotonic() < deadline:
            time.sleep(poll_interval)
            try:
                curr = self._capture_tiny_gray()
            except AdbError:
                continue
            mad = self._frame_mad(prev, curr)
            prev = curr
            if mad <= mad_threshold:
                calm += 1
                if calm >= stable_rounds:
                    break
            else:
                calm = 0
        return time.monotonic() - start

    # ---- 基础手势与输入原语 ----

    def tap(self, x: int, y: int) -> None:
        self.shell("input", "tap", str(int(x)), str(int(y)), timeout=10)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 400) -> None:
        self.shell(
            "input",
            "swipe",
            str(int(x1)),
            str(int(y1)),
            str(int(x2)),
            str(int(y2)),
            str(max(80, min(5000, int(duration_ms)))),
            timeout=15,
        )

    def long_press(self, x: int, y: int, duration_ms: int = 2000) -> None:
        self.swipe(x, y, x, y, duration_ms=duration_ms)

    def press_back(self) -> None:
        self.shell("input", "keyevent", "KEYCODE_BACK", timeout=10)

    def _switch_to_ascii_ime(self) -> tuple[str | None, bool]:
        """临时切到纯英文输入状态避免中文拼音吞掉 ASCII；返回 (原IME_ID, 是否Shift+Space切换了Gboard)。"""
        with contextlib.suppress(AdbError):
            current = self.shell(
                "settings", "get", "secure", "default_input_method", timeout=6, check=False
            ).strip()
            if current.startswith("com.android.inputmethod.latin"):
                return None, False
            imes = [
                line.strip()
                for line in self.shell("ime", "list", "-a", "-s", timeout=6, check=False).splitlines()
                if line.strip()
            ]
            ascii_ime = next(
                (ime for ime in imes if ime.startswith("com.android.inputmethod.latin")),
                None,
            )
            if ascii_ime:
                self.shell("ime", "enable", ascii_ime, timeout=6, check=False)
                self.shell("ime", "set", ascii_ime, timeout=6, check=False)
                time.sleep(0.2)
                return current, False

            # 若仅装了 Gboard，则在软键盘弹出且空格为窄“拼音”标签时发 Shift+Space 切英文 QWERTY
            if "com.google.android.inputmethod.latin" in current and self.is_keyboard_visible():
                raw_png = self.capture_raw_png()
                if is_spacebar_narrow_cjk(raw_png):
                    self.shell("input", "keycombination", "59", "62", timeout=6, check=False)
                    time.sleep(0.25)
                    return None, True
        return None, False

    def _restore_ime(self, state: tuple[str | None, bool]) -> None:
        prev_ime, toggled_gboard = state
        if prev_ime:
            with contextlib.suppress(AdbError):
                self.shell("ime", "set", prev_ime, timeout=6, check=False)
        elif toggled_gboard:
            with contextlib.suppress(AdbError):
                self.shell("input", "keycombination", "59", "62", timeout=6, check=False)
                time.sleep(0.15)

    def clear_and_type(
        self, text: str, *, hide_keyboard: bool = False, clear_existing: bool = True
    ) -> None:
        """向当前聚焦输入框录入纯 ASCII 文本；默认先清空草稿，clear_existing=False 时移至末尾追加以保留图片芯片。"""
        with contextlib.suppress(AdbError):
            if clear_existing:
                self.shell("input", "keycombination", "113", "29", timeout=8, check=False)
                self.shell("input", "keyevent", "KEYCODE_DEL", timeout=8, check=False)
            else:
                # 仅移至末尾而不选中删除，避免误删“图片1”等内联附件芯片
                self.shell("input", "keyevent", "KEYCODE_MOVE_END", timeout=8, check=False)
        encoded = encode_adb_text(text)
        if not encoded:
            raise AdbError("待输入文本为空或不含可用 ASCII 字符")
        ime_state = self._switch_to_ascii_ime()
        try:
            self.shell("input", "text", encoded, timeout=15)
        finally:
            self._restore_ime(ime_state)
        if hide_keyboard:
            time.sleep(0.25)
            self.hide_keyboard_if_shown()

    def push_test_image(self, local_path: Path) -> str:
        """推送测试图片到相册并触发媒体扫描，确保拍题/P图可选中最新图片。"""
        if not local_path.is_file():
            raise AdbError(f"测试图片不存在：{local_path}")
        remote_dir = "/sdcard/Pictures"
        remote_path = f"{remote_dir}/auto_yuanbao_test.png"
        self.shell("mkdir", "-p", remote_dir, timeout=10, check=False)
        self.run("push", str(local_path), remote_path, timeout=20)
        # 更新 mtime 并广播媒体扫描，使其排在相册最前面
        self.shell("touch", remote_path, timeout=10, check=False)
        self.shell(
            "am",
            "broadcast",
            "-a",
            "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
            "-d",
            f"file://{remote_path}",
            timeout=10,
            check=False,
        )
        return remote_path

    def inject_voice(self, x: int, y: int, duration_ms: int, audio_path: Path) -> bool:
        """按住指定语音控件并尝试通过 PulseAudio 临时回环注入短音频。"""
        session = self._start_audio_loopback(audio_path)
        try:
            self.long_press(x, y, duration_ms=max(800, min(8000, int(duration_ms))))
            return session is not None
        finally:
            self._stop_audio_loopback(session)

    @staticmethod
    def _start_audio_loopback(
        audio_path: Path,
    ) -> tuple[str, str, subprocess.Popen[bytes]] | None:
        pactl = shutil.which("pactl")
        paplay = shutil.which("paplay")
        if not audio_path.is_file() or not pactl or not paplay:
            return None
        try:
            default_src = subprocess.run(
                [pactl, "get-default-source"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout.strip()
            sink_name = f"auto_yuanbao_voice_{os.getpid()}"
            loaded = subprocess.run(
                [
                    pactl,
                    "load-module",
                    "module-null-sink",
                    f"sink_name={sink_name}",
                    "sink_properties=device.description=AutoYuanbaoVoice",
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            mod_id = loaded.stdout.strip()
            if loaded.returncode != 0 or not mod_id:
                return None
            changed = subprocess.run(
                [pactl, "set-default-source", f"{sink_name}.monitor"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if changed.returncode != 0:
                subprocess.run([pactl, "unload-module", mod_id], check=False)
                return None
            proc = subprocess.Popen(
                [paplay, "--device", sink_name, str(audio_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return default_src, mod_id, proc
        except (OSError, subprocess.SubprocessError):
            return None

    @staticmethod
    def _stop_audio_loopback(
        session: tuple[str, str, subprocess.Popen[bytes]] | None,
    ) -> None:
        if session is None:
            return
        default_src, mod_id, proc = session
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            proc.wait(timeout=5)
        pactl = shutil.which("pactl")
        if not pactl:
            return
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            if default_src:
                subprocess.run(
                    [pactl, "set-default-source", default_src],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
            subprocess.run(
                [pactl, "unload-module", mod_id],
                capture_output=True,
                timeout=5,
                check=False,
            )

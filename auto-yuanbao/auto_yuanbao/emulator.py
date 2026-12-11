"""KVM Android Emulator 生命周期管理（彻底废弃 Waydroid）。

核心约束（来自本机实测）：
1. 必须保留 -writable-system 以加载 libndk_translation / libndk_forkfix 与隔离设备指纹覆盖层；
2. 必须固定端口避开 5555（宿主服务占用），双机串行运行；
3. 使用 -gpu host（AMD RADV/Mesa），避免软件渲染在 WebView 下段错误；
4. 优雅关机确保 userdata-qemu.img 正常落盘，保持账号登录态不丢失。
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import time
from pathlib import Path

from .config import Config
from .device import AdbDevice, AdbError


class EmulatorError(RuntimeError):
    """模拟器启动或停止异常。"""


class EmulatorRuntime:
    """单个 KVM AVD 实例的启停与就绪检测。"""

    def __init__(self, config: Config):
        self.config = config
        self.emulator_bin = config.android_sdk / "emulator" / "emulator"
        self.adb_bin = config.android_sdk / "platform-tools" / "adb"
        self._proc: subprocess.Popen[bytes] | None = None
        self.started_by_us = False

    def _adb_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["ANDROID_ADB_SERVER_PORT"] = str(self.config.adb_server_port)
        env.setdefault("DISPLAY", ":0")
        env.setdefault("WAYLAND_DISPLAY", "wayland-0")
        env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        return env

    def is_running(self) -> bool:
        """检查目标 AVD 是否已在线并响应 ADB。"""
        try:
            proc = subprocess.run(
                [
                    str(self.adb_bin),
                    "-P",
                    str(self.config.adb_server_port),
                    "-s",
                    self.config.serial,
                    "shell",
                    "getprop",
                    "sys.boot_completed",
                ],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            return proc.returncode == 0 and proc.stdout.strip() == "1"
        except (OSError, subprocess.SubprocessError):
            return False

    def ensure_started(self, *, boot_timeout: float = 240.0, log_path: Path | None = None) -> AdbDevice:
        """确保目标 AVD 已启动完成并返回就绪的 AdbDevice。"""
        if not self.adb_bin.is_file():
            raise EmulatorError(f"找不到 adb：{self.adb_bin}")

        subprocess.run(
            [str(self.adb_bin), "-P", str(self.config.adb_server_port), "start-server"],
            capture_output=True,
            timeout=15,
            check=False,
        )

        if not self.is_running():
            if not self.emulator_bin.is_file():
                raise EmulatorError(f"找不到 emulator：{self.emulator_bin}")
            port = self.config.emu_console_port
            cmd = [
                str(self.emulator_bin),
                "-avd",
                self.config.avd_name,
                "-ports",
                f"{port},{port + 1}",
                "-no-window",
                "-no-audio",
                "-no-boot-anim",
                "-no-snapshot",
                "-writable-system",
                "-gpu",
                self.config.emu_gpu,
                "-memory",
                str(self.config.emu_memory_mb),
                "-cores",
                str(self.config.emu_cores),
            ]
            log_file = None
            if log_path is not None:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_file = log_path.open("ab")
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    env=self._adb_env(),
                    stdout=log_file or subprocess.DEVNULL,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                self.started_by_us = True
            finally:
                if log_file is not None:
                    log_file.close()

            print(
                f"正在启动 KVM 模拟器：avd={self.config.avd_name} "
                f"serial={self.config.serial} 内存={self.config.emu_memory_mb}MB "
                f"核数={self.config.emu_cores} adb端口={self.config.adb_server_port}"
            )
            self._wait_boot(boot_timeout)
        else:
            print(f"复用已运行的 KVM 模拟器：{self.config.avd_name} ({self.config.serial})")

        device = AdbDevice(
            self.config.serial,
            self.adb_bin,
            server_port=self.config.adb_server_port,
            image_max_side=self.config.image_max_side,
            image_jpeg_quality=self.config.image_jpeg_quality,
        )
        device.keep_awake()
        device.wait_network_ready(timeout=30.0)
        return device

    def _wait_boot(self, timeout: float) -> None:
        start = time.monotonic()
        deadline = start + timeout
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                raise EmulatorError(
                    f"模拟器进程意外退出（rc={self._proc.returncode}），请检查 AVD 配置与日志"
                )
            if self.is_running():
                elapsed = time.monotonic() - start
                print(f"模拟器 {self.config.avd_name} 启动就绪（耗时 {elapsed:.1f}s）")
                # 稍微缓冲让 SystemUI 和 PackageManager 完成初始化
                time.sleep(3.0)
                return
            time.sleep(3.0)
        raise EmulatorError(f"等待模拟器 {self.config.avd_name} 启动超时（{timeout:.0f}s）")

    def stop(self, *, grace_seconds: float = 25.0) -> None:
        """优雅关闭模拟器，保证 userdata 落盘后释放宿主机内存。"""
        print(f"正在优雅关闭模拟器 {self.config.avd_name} ({self.config.serial})...")
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                [
                    str(self.adb_bin),
                    "-P",
                    str(self.config.adb_server_port),
                    "-s",
                    self.config.serial,
                    "emu",
                    "kill",
                ],
                capture_output=True,
                timeout=15,
                check=False,
            )

        deadline = time.monotonic() + grace_seconds
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                break
            if not self._qemu_pids():
                break
            time.sleep(1.5)

        remaining = self._qemu_pids()
        if remaining:
            for pid in remaining:
                with contextlib.suppress(OSError):
                    os.kill(pid, 9)
            time.sleep(1.0)

    def _qemu_pids(self) -> list[int]:
        try:
            proc = subprocess.run(
                ["pgrep", "-f", f"qemu-system.*-avd {self.config.avd_name}"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode != 0:
                return []
            return [int(line.strip()) for line in proc.stdout.splitlines() if line.strip().isdigit()]
        except (OSError, subprocess.SubprocessError):
            return []

    def device_fingerprint_report(self, device: AdbDevice) -> dict[str, str]:
        """读取模拟器关键设备特征，用于验证两机同分辨率且硬件特征已隔离。"""
        props = (
            "ro.product.manufacturer",
            "ro.product.brand",
            "ro.product.model",
            "ro.product.device",
            "ro.build.fingerprint",
            "ro.serialno",
            "ro.product.cpu.abilist",
        )
        info: dict[str, str] = {}
        for key in props:
            with contextlib.suppress(AdbError):
                info[key] = device.shell("getprop", key, timeout=8, check=False).strip()
        with contextlib.suppress(AdbError):
            info["wm_size"] = device.shell("wm", "size", timeout=8, check=False).strip()
            info["wm_density"] = device.shell("wm", "density", timeout=8, check=False).strip()
            info["android_id"] = device.shell(
                "settings", "get", "secure", "android_id", timeout=8, check=False
            ).strip()
        return info

"""命令行入口：单实例运行、环境体检与设备指纹检查。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import DailyAgent
from .config import (
    EXIT_ERROR,
    EXIT_MANUAL_ACTION,
    EXIT_OK,
    PROJECT_ROOT,
    Config,
)
from .emulator import EmulatorError, EmulatorRuntime
from .vlm import VlmClient


def cmd_run(env_file: Path, *, keep_open: bool = False) -> int:
    config = Config.from_env(env_file)
    runtime = EmulatorRuntime(config)
    manual_required = False
    try:
        device = runtime.ensure_started(
            log_path=PROJECT_ROOT / "logs" / f"emu_{config.instance_name}.log"
        )
        vlm = VlmClient(config)
        agent = DailyAgent(config, device, vlm)
        outcome = agent.run()
        manual_required = outcome.exit_code == EXIT_MANUAL_ACTION
        return outcome.exit_code
    except KeyboardInterrupt:
        print("收到中止信号。", file=sys.stderr)
        return 130
    except EmulatorError as exc:
        print(f"模拟器异常：{exc}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        if (
            config.stop_emulator_after_run
            and not keep_open
            and not manual_required
        ):
            runtime.stop()
        elif manual_required:
            print("检测到需要人工处理（退出码 75），已保留模拟器现场。")


def cmd_doctor(env_file: Path, *, keep_open: bool = False) -> int:
    """启动指定实例并打印硬件分辨率、ABI 转译与设备隔离指纹。"""
    config = Config.from_env(env_file)
    runtime = EmulatorRuntime(config)
    try:
        device = runtime.ensure_started(
            log_path=PROJECT_ROOT / "logs" / f"doctor_{config.instance_name}.log"
        )
        fp = runtime.device_fingerprint_report(device)
        print(json.dumps({"instance": config.instance_name, "avd": config.avd_name, **fp}, ensure_ascii=False, indent=2))
        return EXIT_OK
    finally:
        if not keep_open:
            runtime.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="auto-yuanbao",
        description="基于纯视觉 VLM 与串行隔离 KVM 模拟器的元宝每日任务自动化",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="运行单个实例的一轮每日任务")
    p_run.add_argument("--env-file", type=Path, required=True, help="实例 .env 配置文件")
    p_run.add_argument("--keep-open", action="store_true", help="运行结束后不关闭模拟器")

    p_doc = sub.add_parser("doctor", help="体检 AVD 设备指纹、分辨率与 ARMv8 转译支持")
    p_doc.add_argument("--env-file", type=Path, required=True, help="实例 .env 配置文件")
    p_doc.add_argument("--keep-open", action="store_true", help="检查后不关闭模拟器")

    args = parser.parse_args(argv)
    if args.command == "run":
        return cmd_run(args.env_file, keep_open=args.keep_open)
    if args.command == "doctor":
        return cmd_doctor(args.env_file, keep_open=args.keep_open)
    return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())

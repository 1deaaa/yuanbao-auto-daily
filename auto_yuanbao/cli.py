"""命令行入口：API 单实例运行、设备指纹体检、通用 Agent CLI 控制器与定时模式开关。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import DailyAgent
from .agentctl import print_json, run_agentctl_cli
from .config import (
    EXIT_ERROR,
    EXIT_MANUAL_ACTION,
    EXIT_OK,
    PROJECT_ROOT,
    Config,
)
from .emulator import EmulatorError, EmulatorRuntime
from .settings_store import get_api_timer_status, set_api_timer_enabled
from .vlm import VlmClient


def cmd_run(env_file: Path, *, keep_open: bool = False) -> int:
    config = Config.from_env(env_file, require_vlm=True)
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
    config = Config.from_env(env_file, require_vlm=False)
    runtime = EmulatorRuntime(config)
    try:
        device = runtime.ensure_started(
            log_path=PROJECT_ROOT / "logs" / f"doctor_{config.instance_name}.log"
        )
        fp = runtime.device_fingerprint_report(device)
        print(
            json.dumps(
                {"instance": config.instance_name, "avd": config.avd_name, **fp},
                ensure_ascii=False,
                indent=2,
            )
        )
        return EXIT_OK
    finally:
        if not keep_open:
            runtime.stop()


def cmd_timer(args: argparse.Namespace) -> int:
    subcmd = args.timer_cmd
    try:
        if subcmd == "status":
            st = get_api_timer_status()
            print_json({"ok": True, **st.to_dict()})
            return EXIT_OK
        if subcmd == "enable":
            st, notes = set_api_timer_enabled(True)
            print_json({"ok": True, "notes": notes, **st.to_dict()})
            return EXIT_OK
        if subcmd == "disable":
            st, notes = set_api_timer_enabled(
                False,
                stop_running_service=bool(getattr(args, "stop_service", False)),
            )
            print_json({"ok": True, "notes": notes, **st.to_dict()})
            return EXIT_OK
    except Exception as exc:
        print_json({"ok": False, "message": str(exc)})
        return EXIT_ERROR
    return EXIT_ERROR


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="auto-yuanbao",
        description="基于纯视觉与串行隔离 KVM 模拟器的元宝每日任务自动化（API / Agents 双模式）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="运行单个实例的一轮每日任务（API 自编排模式）")
    p_run.add_argument("--env-file", type=Path, required=True, help="实例 .env 配置文件")
    p_run.add_argument("--keep-open", action="store_true", help="运行结束后不关闭模拟器")

    p_doc = sub.add_parser("doctor", help="体检 AVD 设备指纹、分辨率与 ARMv8 转译支持")
    p_doc.add_argument("--env-file", type=Path, required=True, help="实例 .env 配置文件")
    p_doc.add_argument("--keep-open", action="store_true", help="检查后不关闭模拟器")

    # API 定时模式开关
    p_timer = sub.add_parser("timer", help="查看、开启或关闭 API 自动定时模式（systemd timer）")
    t_sub = p_timer.add_subparsers(dest="timer_cmd", required=True)
    t_sub.add_parser("status", help="查看当前 API 定时任务与后台服务状态")
    t_sub.add_parser("enable", help="开启每日自动定时模式并设开机自启")
    p_tdis = t_sub.add_parser("disable", help="关闭每日自动定时模式并取消开机自启")
    p_tdis.add_argument(
        "--stop-service",
        action="store_true",
        help="若后台 API 任务正在运行，一并停止该服务",
    )

    # 通用 Agent CLI 控制入口
    p_ctl = sub.add_parser(
        "agentctl",
        help="面向 Codex / Antigravity / OpenCode 的通用 Agent 纯视觉交互入口",
    )
    c_sub = p_ctl.add_subparsers(dest="agentctl_cmd", required=True)

    p_status = c_sub.add_parser("status", help="查看双实例状态、模拟器运行状态与 API 定时状态")
    p_status.add_argument("--env-file", type=Path, required=False, help="可选只看单个实例")

    p_up = c_sub.add_parser("up", help="串行安全拉起 KVM、打开元宝并返回首张带网格截图")
    p_up.add_argument("--env-file", type=Path, required=True)
    p_up.add_argument("--fresh", action="store_true", help="清空本实例历史局部观察帧缓存")
    p_up.add_argument("--reset-daily", action="store_true", help="重置今日阶段进度重新从 tasks 开始")

    p_obs = c_sub.add_parser("observe", help="截取当前带 Axis-Grid 刻度网格的新屏幕图片")
    p_obs.add_argument("--env-file", type=Path, required=True)

    p_zoom = c_sub.add_parser("zoom", help="无损局部放大指定全局坐标周围区域（全局刻度不变）")
    p_zoom.add_argument("--env-file", type=Path, required=True)
    p_zoom.add_argument("--x", type=int, required=True)
    p_zoom.add_argument("--y", type=int, required=True)

    p_act = c_sub.add_parser("act", help="执行 1~5 步原子连招（含键盘适配、包名围栏与点偏自纠）")
    p_act.add_argument("--env-file", type=Path, required=True)
    p_act.add_argument("--steps", type=str, required=True, help="JSON 动作数组或 @steps.json")
    p_act.add_argument("--wait-settled", action="store_true", help="等待动画或 AI 生成静止后再截屏")
    p_act.add_argument("--note", type=str, default="", help="简短步骤备注")

    p_push = c_sub.add_parser("push-image", help="推送脱敏测试图至系统相册首位")
    p_push.add_argument("--env-file", type=Path, required=True)

    p_voice = c_sub.add_parser("inject-voice", help="长按语音按钮并注入测试语音后等待静止截屏")
    p_voice.add_argument("--env-file", type=Path, required=True)
    p_voice.add_argument("--x", type=int, required=True)
    p_voice.add_argument("--y", type=int, required=True)
    p_voice.add_argument("--duration-ms", type=int, default=2500)

    p_phase = c_sub.add_parser("mark-phase", help="推进任务阶段（含未满次每日任务防漏拦截）")
    p_phase.add_argument("--env-file", type=Path, required=True)
    p_phase.add_argument("--next-phase", choices=["exchange", "home"], required=True)
    p_phase.add_argument("--summary", type=str, required=True)

    p_redeem = c_sub.add_parser("confirm-redeem", help="经黑名单与余额硬校验后点击确认兑换按钮")
    p_redeem.add_argument("--env-file", type=Path, required=True)
    p_redeem.add_argument("--product-name", type=str, required=True)
    p_redeem.add_argument("--points", type=int, required=True)
    p_redeem.add_argument("--cost", type=int, required=True)
    p_redeem.add_argument("--x", type=int, required=True)
    p_redeem.add_argument("--y", type=int, required=True)

    p_skip = c_sub.add_parser("skip-redeem", help="积分不足/售罄/已兑时安全跳过兑换进入 home")
    p_skip.add_argument("--env-file", type=Path, required=True)
    p_skip.add_argument("--reason", type=str, required=True)

    p_fin = c_sub.add_parser("finish", help="核验所有阶段结束后完成本实例收尾")
    p_fin.add_argument("--env-file", type=Path, required=True)
    p_fin.add_argument("--summary", type=str, default="每日任务已完成")
    p_fin.add_argument("--down", action="store_true", help="收尾成功后立即优雅关闭模拟器")

    p_down = c_sub.add_parser("down", help="优雅关闭 KVM 模拟器保证登录态落盘并释放内存")
    p_down.add_argument("--env-file", type=Path, required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return cmd_run(args.env_file, keep_open=args.keep_open)
    if args.command == "doctor":
        return cmd_doctor(args.env_file, keep_open=args.keep_open)
    if args.command == "timer":
        return cmd_timer(args)
    if args.command == "agentctl":
        return run_agentctl_cli(args)
    return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())

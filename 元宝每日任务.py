#!/usr/bin/env python3
"""元宝每日任务命令行入口；实际实现位于 ``yuanbao_daily`` 包。"""

from yuanbao_daily.runner import main


if __name__ == "__main__":  # pragma: no cover - 脚本入口
    raise SystemExit(main())

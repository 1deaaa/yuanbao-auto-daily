"""支持 ``python -m yuanbao_daily``。"""

from .runner import main


if __name__ == "__main__":  # pragma: no cover - 模块入口
    raise SystemExit(main())

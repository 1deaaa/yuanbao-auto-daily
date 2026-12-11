"""运行期错误类型；区分可重试、需人工处理与模型访问失败。"""

from __future__ import annotations

from typing import Any

class AgentError(RuntimeError):
    """代理可以报告给模型、并由外层重试的错误。"""


class ManualActionRequired(AgentError):
    """需要用户先完成登录、验证码或扫码，不能靠自动重试解决。"""


class AppUnresponsiveError(AgentError):
    """应用启动阶段无响应，可以通过重启应用或 Waydroid 会话恢复。"""


class RetryLimitExceeded(AgentError):
    """本轮已耗尽有界重试次数，交给用户界面报告并等待人工关闭。"""

    def __init__(
        self,
        message: str,
        *,
        phase: str = "",
        target: str = "",
        step: int | None = None,
        failures: int | None = None,
        recent_action: dict[str, Any] | None = None,
        observation: Any | None = None,
    ) -> None:
        super().__init__(message)
        self.phase = phase
        self.target = target
        self.step = step
        self.failures = failures
        self.recent_action = recent_action
        self.observation = observation


class ZeroGrowthStalled(RetryLimitExceeded):
    """动作持续成功但任务计数零增长，说明当前路径无法落账。

    与普通重试耗尽的区别在于：这不是瞬态失败，继续重复同一路径不会改变
    结果，因此必须立即中止并保留诊断信息，而不是继续消耗剩余步数。
    """


class BlindObservationStalled(RetryLimitExceeded):
    """无障碍树持续不可用，页面语义定位已全面失效。

    此时视觉模型只能按截图猜坐标，而计数、入口和卡片识别都读不到；
    继续执行只会反复点击同一处无效位置。
    """


class ModelAccessError(AgentError):
    """视觉模型凭据或地区权限被拒绝，重试不能改变结果。"""


class TransientModelError(AgentError):
    """上游网关 5xx/限流/网络抖动。

    这类故障与编排失败有本质区别：后端通常在几十秒内自愈，重试本身是有效的。
    因此它必须与真正的动作失败分开计数，否则一次短暂的网关抖动就会让整轮
    已经跑完的进度被整体判死（12-06 的 same_template 断在这里）。
    """

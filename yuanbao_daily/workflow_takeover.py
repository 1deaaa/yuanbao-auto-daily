"""VLM 接管层：页面变化后把连续多步决策交还给视觉模型。

与旧的“卡住一次恢复”不同，接管是有预算的持续状态：模型可以根据最新
截图连续执行点击、滑动、返回和业务工具，直到工作流阶段重新推进。本地
确定性步骤只在页面仍符合预期时执行。
"""

from __future__ import annotations

from typing import Any

from .constants import (
    IMAGE_TASKS,
    LOCAL_FAILURE_TAKEOVER_THRESHOLD,
    TASK_LABELS,
    VLM_ESCALATION_STEP_LIMIT,
    VLM_TAKEOVER_STEP_LIMIT,
)
from .models import Observation
from .workflow_policy import (
    local_step_applicable,
    model_tools,
    takeover_tools,
)


class WorkflowTakeoverMixin:
    """接管状态与本地快路径适用性判断。"""

    def sync_takeover(self) -> None:
        """阶段/目标已经推进时结束接管，回到正常快路径。"""
        if not self.takeover:
            return
        if self.escalation_kind:
            # 深度介入期间阶段会自然循环（open_target→report→open_target），
            # 这是同一条失效路径在重试，不能因此交回本地。只有换任务才算推进。
            if self.takeover_target != self.target:
                self.exit_takeover("目标已切换")
            return
        if (
            self.takeover_phase != self.phase
            or self.takeover_target != self.target
        ):
            self.exit_takeover("阶段或目标已推进")

    def enter_takeover(
        self, reason: str, *, preserve_failure_streak: bool = False
    ) -> None:
        if self.takeover:
            return
        self.takeover = True
        self.takeover_phase = self.phase
        self.takeover_target = self.target
        self.takeover_reason = reason[:400]
        self.takeover_steps = 0
        if not preserve_failure_streak:
            self.local_failure_streak = 0
        print(
            f"进入 VLM 接管（阶段={self.phase}，目标={self.target or '无'}）：{reason[:160]}"
        )

    def enter_escalation(self, kind: str, reason: str) -> None:
        """进入深度介入：本地已知失效，交给 VLM 按最新截图重新决策。

        与普通接管不同，深度介入带着明确的本地诊断结论（零增长 / 观测失明），
        步数预算更宽，并且不会因为“本地步骤看起来适用”就立刻交回控制权。
        """
        self.escalation_kind = kind
        self.escalation_reason = reason[:600]
        self.escalation_steps = 0
        if not self.takeover:
            self.takeover = True
            self.takeover_phase = self.phase
            self.takeover_target = self.target
            self.takeover_reason = reason[:400]
            self.takeover_steps = 0
        self.local_failure_streak = 0
        print(
            f"进入 VLM 深度介入（类型={kind}，阶段={self.phase}，"
            f"目标={self.target or '无'}）：{reason[:200]}"
        )

    def exit_takeover(self, reason: str = "") -> None:
        if not self.takeover:
            return
        detail = f"（{reason}）" if reason else ""
        print(f"VLM 接管结束{detail}，恢复本地快路径")
        self.takeover = False
        self.takeover_phase = None
        self.takeover_target = None
        self.takeover_reason = ""
        self.takeover_steps = 0
        self.escalation_kind = ""
        self.escalation_reason = ""
        self.escalation_steps = 0

    def reserve_takeover_step(self) -> bool:
        """占用一步接管预算；耗尽时返回 False。"""
        self.takeover_steps += 1
        if self.escalation_kind:
            self.escalation_steps += 1
            return self.escalation_steps <= VLM_ESCALATION_STEP_LIMIT
        return self.takeover_steps <= VLM_TAKEOVER_STEP_LIMIT

    def note_local_failure(self, message: str) -> bool:
        """记录本地步骤失败；达到阈值时立即进入接管。返回是否已触发。"""
        self.local_failure_streak += 1
        self.last_local_failure = message[:400]
        if self.phase == "extra_tasks":
            # 新增任务巡查本身已经由视觉模型连续决策，不需要再套一层接管。
            return False
        if (
            not self.takeover
            and self.local_failure_streak >= LOCAL_FAILURE_TAKEOVER_THRESHOLD
        ):
            self.enter_takeover(
                f"本地步骤连续失败 {self.local_failure_streak} 次：{message}",
                preserve_failure_streak=True,
            )
            return True
        return False

    def reset_local_failure(self) -> None:
        self.local_failure_streak = 0
        self.last_local_failure = ""

    def takeover_allowed_tools(self) -> frozenset[str] | None:
        return takeover_tools(self.phase)

    def takeover_hint(self) -> str:
        label = TASK_LABELS.get(self.target or "", self.target or "无")
        history = ""
        if self.last_local_failure:
            history = f"最近本地失败：{self.last_local_failure}\n"
        if self.escalation_kind:
            return self._escalation_hint(label, history)
        return (
            "你现在接管页面操作。之前的本地流程假设可能已经过期，"
            "不要再依赖历史坐标或旧页面结构。\n"
            f"当前阶段={self.phase}，当前目标={label}。\n"
            "先依据最新截图判断页面，再只调用一个工具。可以使用导航工具"
            "（tap/swipe/press_back/open_welfare/return_to_welfare）或当前阶段允许的业务工具；"
            "如果页面已经回到福利中心，可以调用 report_tasks 重新对账；"
            "如果截图显示当前目标已经标注“已领取”或“已完成”（即使没有 x/3 分母），或目标分母是 (x/1)，"
            "也应立即调用 report_tasks 填报实际目标与完成值，不要继续点击已灰置入口；"
            "如果任务页已经变化，按截图完成当前任务所需步骤，不要停留在旧子步骤上。"
            "如果最近一次 return_to_welfare 或 press_back 没有离开当前页面，不要原样重复："
            "先看截图里是否有左上角返回/关闭控件、未关闭的浮层或生成结果页，再换一种方式逐层退出。\n"
            "兑换安全：目标只有 QQ 超级会员 3 天卡。任何 QQ 音乐/绿钻/黄钻或其它会员卡都必须"
            "立即放弃并返回商城；确认页必须明确显示目标卡，否则调用 press_back，绝不能点确认。\n"
            f"{history}"
            f"接管原因：{self.takeover_reason}"
        )

    def _escalation_hint(self, label: str, history: str) -> str:
        """深度介入提示：把本地诊断结论明确告诉模型，要求它换策略。"""
        if self.escalation_kind == "zero_growth":
            return (
                "【深度介入：动作成功但计数不涨】\n"
                f"本地流程已经连续多轮完整执行「{label}」任务（点入口→填内容→发送→"
                "领奖→返回福利页），每一步工具都返回成功，但福利页的任务计数一次都没涨。\n"
                "这说明当前走的入口/操作方式不被元宝记账，重复同一路径必然继续零增长。\n"
                "你的任务是在最新截图上重新判断，找出真正会被记账的完成方式，例如：\n"
                "- 任务行上的按钮可能不止一个（『去提问』vs『去完成』vs 推荐问题卡片），"
                "之前点的是不记账的那个；\n"
                "- 福利页里可能有一个『趣问』/推荐问题卡片，点卡片本身就算一次提问，"
                "而进入普通聊天再打字发送不算；\n"
                "- 页面可能需要先滚动到特定区域才能看到正确入口；\n"
                "- 页面布局可能已经改版，旧坐标已经失效。\n"
                "请先仔细看截图，确认当前在哪个页面、目标任务的正确入口长什么样、在什么位置，"
                "然后只调用一个工具。不要原样重复之前的坐标和操作序列。\n"
                f"{history}"
                f"本地诊断：{self.escalation_reason}"
            )
        # 报告阶段的目标很明确：读出任务计数，不需要探索页面。
        # 不明确说出来，模型会一直 swipe 找“能做的事”，把介入预算耗在滑动上。
        if self.phase == "report":
            return (
                "【深度介入：无障碍树不可用（当前在报告阶段）】\n"
                "本地语义观测已失效，但当前阶段的目标只有一个："
                "读出福利页五项任务的进度计数，然后调用 report_tasks 提交。\n"
                "请按这个顺序做：\n"
                "1) 看最新截图。如果截图里就是福利中心的任务列表，"
                "立即调用 report_tasks，按截图里看到的 x/3 数字填写，不要先滑动；\n"
                "2) 如果任务列表被截断、只看得到一部分，先 swipe 让剩余任务进入画面，"
                "再调用 report_tasks；\n"
                "3) 只有截图明显不是福利中心（聊天页、白屏、其它站内页）时，"
                "才用 open_welfare / return_to_welfare / press_back 把福利页拉回来。\n"
                "注意：report_tasks 是当前唯一能推进流程的动作。反复 swipe 而不报告，"
                "流程会一直停在报告阶段。读不到的项填当前截图上能看到的数字，"
                "不要猜测、不要因为不确定就放弃报告。\n"
                f"{history}"
                f"本地诊断：{self.escalation_reason}"
            )
        return (
            "【深度介入：无障碍树不可用】\n"
            "本地语义观测已经失效——无障碍树连续多次读不到内容，因此入口语义定位、"
            "推荐问题卡片识别和任务计数读取全部不可用。\n"
            "这意味着：任何基于语义节点的本地定位都不会生效，你必须完全依靠截图判断。\n"
            "同时注意：观测可能只是暂时不可用（WebView 正在重绘）。你可以：\n"
            "- 先用 swipe 滚动或 wait_5s 等待页面稳定，再尝试操作；\n"
            "- 如果页面明显异常（白屏、卡死、停在非预期页面），用 open_welfare / "
            "return_to_welfare / press_back 重新拉起福利页；\n"
            "- 如果截图里能看清入口，就按截图点击，但要意识到坐标可能不准，"
            "点击后要观察下一步截图确认是否生效。\n"
            "请只调用一个工具，并在下一步根据新截图确认效果。\n"
            f"{history}"
            f"本地诊断：{self.escalation_reason}"
        )

    def deterministic_step_applicable(
        self, name: str, observation: Observation
    ) -> bool:
        return local_step_applicable(
            name, observation, self.executor, self.substate, self.target
        )

    def local_precondition_action(
        self, name: str, observation: Observation
    ) -> tuple[str, dict[str, Any]] | None:
        """本地发送暂不适用时，先尝试当前页面能验证的确定性前置动作。"""
        if (
            name == "send_message"
            and self.target in IMAGE_TASKS
            and not self.substate.get("confirmed")
            and observation.stage in {"picker", "photo_preview"}
        ):
            # 图片已选中但页面还停在选择器/预览页：先点明确的确认按钮；
            # 没有确认按钮时执行层会失败，仍按原路径交给视觉模型。
            return "confirm_image", {}
        return None

    def preferred_model_tools(self) -> frozenset[str] | None:
        return model_tools(self.phase, self.target)
"""兑换层：积分与价格读取、兑换确认、奖品记录与绑定账号使用。"""

from __future__ import annotations

from typing import Any
import re
import time

from .constants import (
    DEFAULT_CARD_NAME,
    EXCHANGE_FOREIGN_PRODUCT_MARKERS,
    EXCHANGE_TARGET_MARKERS,
    MIN_CREDIBLE_POINTS,
    WELFARE_ACTIVITY_MARKERS,
    WELFARE_REWARD_BUTTON_Y_RATIO,
)
from .models import (
    Node,
    Observation,
    ToolResult,
)
from .state import (
    read_daily_state,
    write_daily_state,
)
from .ui import (
    find_node,
    png_pixel,
)
from .welfare import (
    has_visible_exchange_product,
)


class ExecutorExchangeMixin:
    """按职责拆分的混入类；方法实现与原主类完全一致。"""

    @staticmethod
    def _normalized_product_text(value: str) -> str:
        return re.sub(r"\s+", "", value or "").lower()

    def product_name_matches(self, value: str) -> bool:
        """页面/模型报告的商品名是否就是目标 QQ 超级会员 3 天卡。"""
        normalized = self._normalized_product_text(value)
        if not normalized:
            return False
        if any(
            self._normalized_product_text(marker) in normalized
            for marker in EXCHANGE_FOREIGN_PRODUCT_MARKERS
        ):
            return False
        target = self._normalized_product_text(
            getattr(self.config, "card_name", DEFAULT_CARD_NAME)
        )
        return target in normalized or all(
            self._normalized_product_text(marker) in normalized
            for marker in EXCHANGE_TARGET_MARKERS
        )

    def exchange_product_evidence(
        self, observation: Observation
    ) -> tuple[bool, bool]:
        """返回（当前视口是否看到目标卡, 是否看到其它会员/音乐商品）。

        只看有可见边界的节点；WebView 重绘时的零边界/离屏残留文本不能
        作为商品身份证据。
        """
        content = " ".join(
            f"{node.text} {node.content_desc}"
            for node in observation.nodes
            if node.enabled and node.bounds.area > 0
        )
        normalized = self._normalized_product_text(content)
        target_visible = all(
            self._normalized_product_text(marker) in normalized
            for marker in EXCHANGE_TARGET_MARKERS
        )
        foreign_visible = any(
            self._normalized_product_text(marker) in normalized
            for marker in EXCHANGE_FOREIGN_PRODUCT_MARKERS
        )
        return target_visible, foreign_visible

    def _leave_exchange_detail(self) -> Observation:
        """退出错误商品详情/确认弹窗，回到兑换商城。"""
        observation = self.observe()
        for label in ("取消", "关闭"):
            node = find_node(observation.nodes, label, exact=True)
            if node is not None:
                self._tap_node(node)
                time.sleep(1)
                return self.observe()
        self.device.input("keyevent", "KEYCODE_BACK")
        time.sleep(1)
        return self.observe()

    def _open_exchange(self) -> ToolResult:
        observation = self._go_to_welfare()
        # 奖励弹窗的绿色“开心收下”在部分版本只有图片语义，没有可点击文本。
        # 兑换前先收下残留奖励，避免弹窗拦截兑换商城入口。
        self._dismiss_reward_popup(observation)
        for attempt in range(5):
            observation = self.observe()
            # 点进的可能是奖品记录/积分明细等相邻 WebView：只要积分余额可读，
            # 直接核对积分与价格，积分不足就安全跳过，不必强求 exchange 阶段。
            points, cost = self._read_points_and_cost(observation)
            if points is not None and cost is not None and points < cost:
                self.reward_card_name = self.config.card_name
                self.reward_unavailable = True
                self._write_state("unavailable")
                return self._result(
                    True,
                    f"目标商品“{self.config.card_name}”需要 {cost} 积分，当前仅 {points}，已安全跳过兑换",
                    stage=observation.stage,
                    reward_unavailable=True,
                    points=points,
                    cost=cost,
                )
            if observation.stage == "exchange" and (
                has_visible_exchange_product(observation, self.config.card_name)
                or not observation.nodes
            ):
                self._last_exchange_observation = observation
                return self._result(True, "已进入兑换商城", stage=observation.stage)
            # 福利页顶部“兑换商城”是 TextView 文案节点（不可点击），不要用
            # clickable_only 查找；节点离屏或零边界时先把页面滚回顶部，
            # 不再使用与布局绑定的固定坐标。
            mall = find_node(observation.nodes, "兑换商城", exact=True)
            if mall is None:
                mall = find_node(observation.nodes, "兑换商城")
            if mall is not None and mall.bounds.area > 0:
                self._tap_node(mall)
                time.sleep(3)
                after = self.observe()
                if after.stage == "exchange" and (
                    has_visible_exchange_product(after, self.config.card_name)
                    or not after.nodes
                ):
                    self._last_exchange_observation = after
                    return self._result(True, "已进入兑换商城", stage=after.stage)
                points, cost = self._read_points_and_cost(after)
                if points is not None and cost is not None and points < cost:
                    self.reward_card_name = self.config.card_name
                    self.reward_unavailable = True
                    self._write_state("unavailable")
                    return self._result(
                        True,
                        f"目标商品“{self.config.card_name}”需要 {cost} 积分，当前仅 {points}，已安全跳过兑换",
                        stage=after.stage,
                        reward_unavailable=True,
                        points=points,
                        cost=cost,
                    )
            elif observation.stage == "welfare":
                if not any(node.bounds.area > 0 for node in observation.nodes):
                    # WebView dump 超时时截图仍可能是福利页；空层级没有足够
                    # 证据证明入口离屏，先等待下一次观测，禁止用空数据滑动页面。
                    time.sleep(1)
                    continue
                # 手指向下滑动，让页面回到顶部；下一轮仍按最新无障碍树找入口。
                self.device.input(
                    "swipe",
                    str(self.width // 2),
                    str(round(self.height * 0.28)),
                    str(self.width // 2),
                    str(round(self.height * 0.86)),
                    "500",
                )
                time.sleep(1)
        return self._result(False, "兑换商城没有加载")


    def _read_points_and_cost(
        self, observation: Observation
    ) -> tuple[int | None, int | None]:
        """在积分明细/奖品记录等相邻页直接读取余额与 3 天卡价格。

        失败报告证明：积分不足时页面可能落在 prize_records 而不是 exchange，
        但余额（顶部纯数字）与卡价（“兑换QQ超级会员3天卡”附近的 -30000）
        依然可读。读不到任一值时返回 None，调用方继续走正常兑换流程。
        """
        points: int | None = None
        # 福利页顶部除了积分余额，还有任务计数、角标、活动编号等小整数。
        # 旧实现把 y<160 内所有纯数字取 min 当余额：一个"3"就能让程序判定
        # "3 < 30000 积分不足"，并把 unavailable 固化进当天状态。这里要求
        # 要么文本自带"积分"字样，要么页面存在"积分"语境，要么数值达到
        # 真实余额量级；三者都不满足的纯数字一律不作数。
        has_points_label = any(
            "积分" in f"{node.text}{node.content_desc}" for node in observation.nodes
        )
        for node in observation.nodes:
            if node.bounds.area <= 0 or node.bounds.top > 160:
                continue
            value = node.text.strip().replace(",", "")
            match = re.fullmatch(r"(\d+)(?:\s*积分)?", value)
            if match is None:
                continue
            number = int(match.group(1))
            if (
                "积分" not in value
                and not has_points_label
                and number < MIN_CREDIBLE_POINTS
            ):
                continue
            # 取最大而不是最小：福利页顶部同时有余额和"每日问元宝得积分"的
            # 5000/6000/8000/10000 奖励档位，取最小会把档位当余额。
            points = max(points, number) if points is not None else number
        if points is None:
            return None, None
        cost: int | None = None
        card_index: int | None = None
        ordered = list(observation.nodes)
        for index, node in enumerate(ordered):
            label = f"{node.text} {node.content_desc}".replace("\n", "")
            if "超级会员" in label and "天卡" in label:
                card_index = index
                break
        if card_index is None:
            return points, None
        for node in ordered[card_index : card_index + 12]:
            for token in re.findall(r"-?\d[\d,]*", f"{node.text} {node.content_desc}"):
                try:
                    number = int(token.replace(",", ""))
                except ValueError:
                    continue
                magnitude = abs(number)
                if 1000 <= magnitude <= 1000000:
                    cost = magnitude if cost is None else min(cost, magnitude)
        if cost is None:
            return points, None
        return points, cost


    def _pixel_inside_large_card(
        self, observation: Observation, x: int, y: int
    ) -> bool:
        """像素落在大尺寸可点击内容卡内时，不能当作奖励遮罩关闭按钮。

        新版福利页的推荐模板卡也是大幅图片，亮色像素会触发旧的奖励探针，
        点击后会误开模板详情。排除整屏容器，只拦截商品/模板这类内容卡。
        """
        screen_area = max(1, self.width * self.height)
        for node in observation.nodes:
            bounds = node.bounds
            if not node.enabled or not node.clickable or bounds.area <= 0:
                continue
            if bounds.area < screen_area * 0.02 or bounds.area > screen_area * 0.45:
                continue
            if bounds.width < 250 or bounds.height < 250:
                continue
            if (
                bounds.left <= x <= bounds.right
                and bounds.top <= y <= bounds.bottom
            ):
                return True
        return False


    def _dismiss_reward_popup(self, observation: Observation | None = None) -> bool:
        observation = observation or self.observe()
        reward_amount = any(
            re.fullmatch(r"\d+\s*积分", node.text.strip())
            and node.bounds.top > self.height // 2
            for node in observation.nodes
        )
        text_button = find_node(observation.nodes, "开心收下", "收下")
        if text_button is not None:
            self._tap_node(text_button)
            time.sleep(2)
            return True
        if reward_amount and not self._pixel_inside_large_card(
            observation, self.width // 2, round(self.height * 0.71)
        ):
            # 当前新版奖励遮罩会把绿色“开启签到提醒”暴露成通用 button；
            # 已读到奖励金额时优先关闭遮罩，避免误打开通知设置页。
            self._tap_point(self.width // 2, round(self.height * 0.71))
            time.sleep(1)
            return True
        in_welfare_surface = (
            observation.stage == "welfare"
            or any(
                marker in observation.activity.lower()
                for marker in WELFARE_ACTIVITY_MARKERS
            )
        )
        if in_welfare_surface:
            # 新版“恭喜获得”遮罩的关闭 X 必须先于无障碍树里的通用 button
            # 处理，否则会误点“开启签到提醒”并跳到通知设置页。
            x = self.width // 2
            close_y = round(self.height * 0.71)
            if self._pixel_inside_large_card(observation, x, close_y):
                return False
            close_pixel = png_pixel(observation.image, x, close_y)
            if close_pixel is not None and all(channel >= 240 for channel in close_pixel[:3]):
                # 浅色主题背景本来是亮白，深色主题模板卡片图里也可能局部出现亮白横幅；
                # 必须同时满足左右两侧被遮罩压暗，且中心弹窗区域存在亮绿色奖励按钮或
                # 大面积纯白弹窗主体，避免把正常任务页/模板卡片误判为奖励弹窗。
                left_edge = png_pixel(observation.image, min(16, max(0, x - 1)), close_y)
                right_edge = png_pixel(
                    observation.image,
                    max(self.width - 17, min(self.width - 1, x + 1)),
                    close_y,
                )
                backdrop_dimmed = (
                    left_edge is not None and any(channel < 180 for channel in left_edge[:3])
                ) and (
                    right_edge is not None and any(channel < 180 for channel in right_edge[:3])
                )
                if backdrop_dimmed:
                    reward_button_pixel = png_pixel(
                        observation.image,
                        x,
                        round(self.height * WELFARE_REWARD_BUTTON_Y_RATIO),
                    )
                    modal_y = round(self.height * 0.50)
                    modal_white_band = all(
                        pixel is not None and all(channel >= 240 for channel in pixel[:3])
                        for pixel in (
                            png_pixel(observation.image, max(0, x - 160), modal_y),
                            png_pixel(observation.image, x, modal_y),
                            png_pixel(observation.image, min(self.width - 1, x + 160), modal_y),
                        )
                    )
                    if (
                        self._is_bright_green_reward_pixel(reward_button_pixel)
                        or modal_white_band
                    ):
                        self._tap_point(x, close_y)
                        time.sleep(1)
                        return True
        button = find_node(observation.nodes, "button", exact=True)
        if reward_amount and button is not None:
            self._tap_node(button)
            time.sleep(2)
            return True
        # WebView 奖励遮罩常完全不进入无障碍树。当前手机布局中，
        # 绿色“开心收下”按钮中心是可验证的亮绿色像素，普通任务行该位置为深色。
        if in_welfare_surface:
            x = self.width // 2
            y = round(self.height * WELFARE_REWARD_BUTTON_Y_RATIO)
            if self._pixel_inside_large_card(observation, x, y):
                return False
            pixel = png_pixel(observation.image, x, y)
            if self._is_bright_green_reward_pixel(pixel):
                # 福利页“恭喜获得”遮罩的绿色按钮会打开通知设置；奖励已经
                # 发放，统一点击底部 X 收起遮罩，避免跳出业务页。
                self._tap_point(x, round(self.height * 0.71))
                time.sleep(1)
                return True
        return False

    @staticmethod
    def _is_bright_green_reward_pixel(
        pixel: tuple[int, ...] | None,
    ) -> bool:
        """判断像素是否匹配奖励弹窗中心亮绿色按钮特征。"""
        return (
            pixel is not None
            and pixel[1] >= 160
            and pixel[1] >= pixel[0] * 2
            and pixel[1] >= pixel[2] * 1.25
        )


    def _find_card_and_button(
        self, observation: Observation, card_name: str | None = None
    ) -> tuple[Node, Node] | None:
        """只把目标商品标题与其同一列下方的“兑换”按钮配对。

        旧实现会先找任意目标文案，再取纵向最近的“兑换”按钮；当目标文案
        出现在顶部横幅/活动介绍里时，最近的按钮可能是相邻的其它商品
        （例如 QQ 音乐绿钻）。这里要求按钮与标题横向重叠或中心对齐，
        并排除宽横幅和同时含其它会员商品的标题。
        """
        wanted_card = card_name or self.reward_card_name
        target_norm = self._normalized_product_text(wanted_card)
        screen_area = max(1, self.width * self.height)
        visible = [
            node
            for node in observation.nodes
            if node.enabled and node.bounds.area > 0
        ]
        titles: list[tuple[int, Node]] = []
        for node in visible:
            fields = (node.text, node.content_desc)
            labels = [self._normalized_product_text(field) for field in fields]
            exact = any(label == target_norm for label in labels)
            label = self._normalized_product_text(f"{node.text} {node.content_desc}")
            if not exact and target_norm not in label:
                continue
            bounds = node.bounds
            if bounds.height > self.height * 0.30 or bounds.area > screen_area * 0.45:
                # 整块容器/横幅里的商品文案不能作为商品卡锚点。
                continue
            if any(
                self._normalized_product_text(marker) in label
                for marker in EXCHANGE_FOREIGN_PRODUCT_MARKERS
            ):
                # “目标卡 + QQ音乐绿钻”组合包不是单纯的目标商品。
                continue
            titles.append((0 if exact else 1, node))
        buttons = [
            node
            for node in visible
            if node.text.strip() == "兑换" or node.content_desc.strip() == "兑换"
        ]
        if not titles or not buttons:
            return None
        candidates: list[tuple[tuple[int, int, int], Node, Node]] = []
        for rank, title in titles:
            title_bounds = title.bounds
            for button in buttons:
                button_bounds = button.bounds
                if button_bounds.top < title_bounds.bottom - 20:
                    continue
                if button_bounds.top > title_bounds.bottom + 420:
                    continue
                overlap = min(title_bounds.right, button_bounds.right) - max(
                    title_bounds.left, button_bounds.left
                )
                if overlap <= 0:
                    tolerance = max(100, min(220, title_bounds.width // 2 + 80))
                    if abs(button_bounds.center[0] - title_bounds.center[0]) > tolerance:
                        continue
                if (
                    title_bounds.width > self.width * 0.60
                    and abs(
                        button_bounds.center[0] - title_bounds.center[0]
                    )
                    > max(90, button_bounds.width * 0.35)
                ):
                    # 跨两列的横幅/活动说明即使含商品名，也不能与某一列
                    # 的按钮配对；真正单列商品卡的按钮会与标题居中对齐。
                    continue
                score = (
                    rank,
                    abs(button_bounds.center[1] - title_bounds.bottom),
                    abs(button_bounds.center[0] - title_bounds.center[0]),
                )
                candidates.append((score, title, button))
        if not candidates:
            return None
        _, title, button = min(candidates, key=lambda item: item[0])
        return title, button


    def _read_exchange_points(self, observation: Observation) -> int | None:
        """读取兑换页顶部的当前积分，无法确认时返回 None。"""
        labelled: list[tuple[int, int]] = []
        plain: list[tuple[int, int]] = []
        ordered = list(observation.nodes)
        point_labels = [
            node
            for node in ordered
            if "我的积分" in node.searchable
        ]
        numeric_nodes: list[tuple[Node, int]] = []
        for node in ordered:
            # 新版兑换页把“我的积分”固定在 y=128 左右；保留标题栏下方
            # 的固定积分栏，不能用旧版 y=120 的边界误删真实积分。
            if node.bounds.area <= 0 or node.bounds.top > 220:
                continue
            value = node.text.strip().replace(",", "")
            match = re.fullmatch(r"(\d+)(?:\s*积分)?", value)
            if match is None:
                continue
            numeric_nodes.append((node, int(match.group(1))))
            item = (node.bounds.left, int(match.group(1)))
            if "积分" in value:
                labelled.append(item)
            else:
                plain.append(item)
        if point_labels:
            nearby = [
                (abs(node.bounds.left - label.bounds.right), value)
                for label in point_labels
                for node, value in numeric_nodes
                if label.bounds.top - 20 <= node.bounds.top <= label.bounds.bottom + 20
                and node.bounds.left >= label.bounds.left
            ]
            if nearby:
                return min(nearby, key=lambda item: item[0])[1]

            # WebView 重绘期间标题和余额可能全部变成零边界，但节点顺序仍
            # 保留 DOM 顺序。只有在当前树明确出现“我的积分”标题时，才从
            # 标题后的短窗口读取第一个纯数字，避免把商品价格当成余额。
            for label in point_labels:
                try:
                    label_index = ordered.index(label)
                except ValueError:
                    continue
                inline = re.search(r"我的积分\s*[:：]?\s*(\d[\d,]*)", label.text)
                if inline is not None:
                    return int(inline.group(1).replace(",", ""))
                for candidate in ordered[label_index + 1 : label_index + 6]:
                    value = candidate.text.strip().replace(",", "")
                    match = re.fullmatch(r"(\d+)(?:\s*积分)?", value)
                    if match is not None:
                        return int(match.group(1))
        candidates = labelled or plain
        if not candidates:
            return None
        # 顶部最大的可信数字才是余额：兑换页顶部同时有商品价格、限时倒计时、
        # 以及"每日问元宝得积分"的 5000/6000/8000/10000 奖励档位。旧实现取
        # "最靠左"的数字，2026-12-11 账号1 实际余额 44200 被读成 12000，
        # 于是整天判定"积分不足"、一次都没去兑换。
        credible = [
            value for _, value in candidates if value >= MIN_CREDIBLE_POINTS
        ]
        if credible:
            return max(credible)
        return min(candidates, key=lambda item: item[0])[1]


    def _read_product_cost(self, observation: Observation, product: Node) -> int | None:
        """读取目标商品卡片下方的积分价格。"""
        px, py = product.bounds.center
        candidates = []
        for node in observation.nodes:
            if node.bounds.area <= 0:
                continue
            value = node.text.strip().replace(",", "")
            match = re.fullmatch(r"(\d+)(?:\s*积分)?", value)
            if match is None:
                continue
            nx, ny = node.bounds.center
            if ny < product.bounds.bottom or ny > product.bounds.bottom + 130:
                continue
            if abs(nx - px) > 180:
                continue
            candidates.append((abs(ny - product.bounds.bottom), int(match.group(1))))
        return min(candidates, default=(0, None), key=lambda item: item[0])[1]


    def _recover_exchange_state(self, observation: Observation) -> str | None:
        """从同日状态文件恢复兑换流程，避免服务重启后重复扣积分。"""
        status = self._today_exchange_status(self.config.card_name)
        if status is None:
            return None
        self.reward_card_name = self.config.card_name
        self.exchange_confirmed = True
        if status == "used":
            self.prize_records_opened = True
            self.reward_use_clicked = True
            self.reward_use_confirmed = True
            return status
        if status == "unavailable":
            self.reward_unavailable = True
            return status
        return "pending"


    def _redeem_card(self) -> ToolResult:
        observation = self._initial_observation()
        if observation.stage != "exchange":
            result = self._open_exchange()
            if not result.ok:
                return result
            if result.data.get("reward_unavailable"):
                return result
            # WebView 路由完成后紧接着的一次 dump 可能短暂复用旧福利层级；
            # 沿用刚由 _open_exchange 确认过的商城观测，避免在错误页面滚动。
            observation = getattr(self, "_last_exchange_observation", None)
            if observation is None or observation.stage != "exchange":
                observation = self.observe()
        self.reward_card_name = self.config.card_name
        self.reward_unavailable = False
        self.exchange_target_clicked = False
        self.exchange_target_confirmed = False
        recovered = self._recover_exchange_state(observation)
        if recovered == "used":
            return self._result(
                True,
                "已从同日状态恢复：QQ超级会员卡已对绑定账号使用成功",
                stage=observation.stage,
                reward_use_confirmed=True,
            )
        if recovered == "pending":
            return self._result(
                True,
                "已从同日状态恢复：QQ超级会员卡已兑换，下一步打开奖品记录",
                stage=observation.stage,
                prize_records_opened=False,
            )
        if recovered == "unavailable":
            # 同日状态记着"积分不足"不代表现在依然不足：做任务会持续加分。
            # 2026-12-11 账号1 早上判不足、下午积分已 4 万多，却因为这条记录
            # 整天不再核对、也没去兑换。这里复核当前读数，只有仍然明确不足
            # 才继续跳过；读不到或已经够，就撤销标记走正常兑换。
            points, cost = self._read_points_and_cost(observation)
            if points is not None and cost is not None and points < cost:
                return self._result(
                    True,
                    "已从同日状态恢复：QQ超级会员3天卡积分不足，已安全跳过兑换",
                    stage=observation.stage,
                    reward_unavailable=True,
                )
            self.reward_unavailable = False
            self.exchange_confirmed = False
            self._clear_exchange_state()
            print(
                "同日状态曾判定积分不足，但当前读数 "
                f"{points if points is not None else '未知'}/"
                f"{cost if cost is not None else '未知'} 不再成立，撤销跳过标记继续兑换"
            )
            recovered = None
        if self._has_exchange_success(observation):
            self.exchange_confirmed = True
            self._write_state("pending")
            return self._result(
                True,
                "当前页面已有明确兑换成功弹窗，跳过重复兑换",
                stage=observation.stage,
                prize_records_opened=False,
            )
        found = self._find_card_and_button(observation, self.reward_card_name)
        for _ in range(6):
            if found:
                break
            self.device.input("swipe", str(self.width // 2), "1150", str(self.width // 2), "450", "500")
            time.sleep(1)
            observation = self.observe()
            found = self._find_card_and_button(observation, self.reward_card_name)
        if not found:
            return self._result(False, f"没有找到目标商品：{self.config.card_name}")
        product, button = found
        points = self._read_exchange_points(observation)
        cost = self._read_product_cost(observation, product)
        if getattr(self, "visual_exchange_points_verified", False):
            verified_points = getattr(self, "visual_exchange_points", None)
            if isinstance(verified_points, int) and (
                not isinstance(points, int) or points < verified_points
            ):
                # 商城滚动后顶部积分栏可能移出视口，本地会把其它数字误读成
                # 积分。同轮已验证过的积分只会增加不会减少，取较大值避免
                # 把足够的余额误判成不足而跳过兑换。
                points = verified_points
            verified_cost = getattr(self, "visual_exchange_cost", None)
            if isinstance(verified_cost, int) and (
                not isinstance(cost, int) or cost < verified_cost
            ):
                cost = verified_cost
        if points is None or cost is None:
            return self._result(
                False,
                f"已找到目标商品“{self.config.card_name}”，但无法确认积分或价格，拒绝盲目兑换",
                stage=observation.stage,
            )
        if points < cost:
            self.reward_unavailable = True
            self._write_state("unavailable")
            return self._result(
                True,
                f"目标商品“{self.config.card_name}”需要 {cost} 积分，当前仅 {points}，已安全跳过兑换",
                stage=observation.stage,
                reward_unavailable=True,
                points=points,
                cost=cost,
            )
        self._tap_node(button)
        time.sleep(2)
        after = self.observe()
        target_visible, foreign_visible = self.exchange_product_evidence(after)
        if foreign_visible and not target_visible:
            after = self._leave_exchange_detail()
            return self._result(
                False,
                "点击兑换后打开的页面不是目标卡（检测到其它会员/音乐商品），"
                "已退出详情页，未执行任何确认",
                stage=after.stage,
                visual_replan=True,
            )
        detail_evidence = self._has_evidence(after, "立即兑换", "确认兑换", "确定兑换")
        self.exchange_target_clicked = True
        self.exchange_target_confirmed = target_visible and detail_evidence
        return self._result(
            True,
            f"已点击目标商品“{self.reward_card_name}”的兑换按钮"
            + ("，详情页已确认目标商品" if self.exchange_target_confirmed else ""),
            stage=after.stage,
            target_confirmed=self.exchange_target_confirmed,
        )


    def _find_reward_use_button(self, observation: Observation) -> Node | None:
        product = find_node(observation.nodes, self.reward_card_name)
        if product is None:
            return None
        buttons = [
            node
            for node in observation.nodes
            if node.enabled
            and node.bounds.area > 0
            and any(
                label in {"立即使用", "去使用", "使用"}
                for label in (node.text.strip(), node.content_desc.strip())
            )
        ]
        if not buttons:
            return None
        px, py = product.bounds.center
        same_card = [
            node
            for node in buttons
            if abs(node.bounds.center[0] - px) < 260
            and node.bounds.center[1] >= product.bounds.top - 30
        ]
        if not same_card and len(buttons) != 1:
            # 奖品记录可能同时展示多张卡；无法把按钮与目标卡配对时
            # 不能退化成“点第一个使用按钮”。
            return None
        return min(same_card or buttons, key=lambda node: abs(node.bounds.center[1] - py))


    @staticmethod
    def _has_evidence(observation: Observation, *markers: str) -> bool:
        content = " ".join(
            [observation.ui]
            + [f"{node.text} {node.content_desc}" for node in observation.nodes]
        ).lower()
        return any(marker.lower() in content for marker in markers)


    @staticmethod
    def _has_exchange_success(observation: Observation) -> bool:
        """兑换详情页也会显示“奖品记录”说明，成功必须有更强的页面证据。"""
        content = " ".join(
            [observation.ui]
            + [f"{node.text} {node.content_desc}" for node in observation.nodes]
        ).lower()
        if "兑换成功" in content or "恭喜兑换成功" in content:
            return True
        return "已兑换" in content and ("奖品记录" in content or "前往" in content)


    def _has_reward_use_success(self, observation: Observation) -> bool:
        """只接受目标卡片附近的使用状态，避免把顶部“已使用”筛选标签当成结果。"""
        reward_card_name = getattr(self, "reward_card_name", self.config.card_name)
        card_nodes = [
            node
            for node in observation.nodes
            if reward_card_name.lower() in node.searchable and node.bounds.area > 0
        ]
        for card in card_nodes:
            nearby_status = [
                node
                for node in observation.nodes
                if node.text in {"已使用", "已生效"}
                and node.bounds.top >= card.bounds.bottom - 5
                and node.bounds.top <= card.bounds.bottom + 180
                and node.bounds.right >= card.bounds.left
                and node.bounds.left <= card.bounds.right
            ]
            if nearby_status:
                return True
        content = " ".join(f"{node.text} {node.content_desc}" for node in observation.nodes)
        return "奖励已绑定" in content and "QQ账号" in content


    def _tap_text_button(self, *labels: str) -> bool:
        observation = self.observe()
        node = find_node(observation.nodes, *labels, clickable_only=True)
        if node is None:
            node = find_node(observation.nodes, *labels)
        if node is None:
            return False
        self._tap_node(node)
        time.sleep(2)
        return True


    def _read_state(self) -> dict[str, Any]:
        return read_daily_state(self.config.state_path)


    def _write_state(self, exchange_status: str, card_name: str | None = None) -> None:
        """保存仅用于同日恢复的非敏感状态，不写入账号、令牌或截图。"""
        path = self.config.state_path
        state = self._read_state()
        if state.get("date") != self.today:
            state = {}
        state.update(
            {
                "date": self.today,
                "card": card_name or self.reward_card_name,
                "exchange_status": exchange_status,
            }
        )
        write_daily_state(path, state)


    def _clear_exchange_state(self) -> None:
        """撤销当日的"积分不足"结论，让本轮重新核对兑换资格。

        只在确认旧结论已不成立时调用；"已兑换"（used/pending）不在此列，
        重复兑换会真的扣积分。
        """
        path = self.config.state_path
        state = self._read_state()
        if state.get("date") != self.today:
            return
        if state.get("exchange_status") != "unavailable":
            return
        state.pop("exchange_status", None)
        write_daily_state(path, state)


    def _today_exchange_status(self, card_name: str | None = None) -> str | None:
        state = self._read_state()
        expected_card = card_name or self.reward_card_name
        if state.get("date") != self.today or state.get("card") != expected_card:
            return None
        status = state.get("exchange_status")
        return status if status in {"pending", "used", "unavailable"} else None


    def set_visual_exchange_report(
        self, points: int, cost: int, verified: bool = False
    ) -> None:
        """保存本轮兑换截图已确认的积分和目标卡价格。"""
        self.visual_exchange_points = points
        self.visual_exchange_cost = cost
        self.visual_exchange_points_verified = verified

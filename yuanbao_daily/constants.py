"""集中存放全部可调参数与任务目录常量，避免散落在各执行层。"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


DEFAULT_DEVICE = "auto"


DEFAULT_BASE_URL = "http://localhost:7860/v1"


DEFAULT_MODEL = "gemini-3.5-flash-lite"


DEFAULT_REASONING_EFFORT = "xhigh"


REASONING_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh", "max"})


DEFAULT_TIMEZONE = "Asia/Shanghai"


DEFAULT_RUN_TIME = "00:05"


DEFAULT_TEST_PROMPT = "What is 2 plus 2? Reply with just the number."


DEFAULT_TEST_IMAGE = str(ROOT / "assets" / "测试题目.png")


DEFAULT_TEST_AUDIO = str(ROOT / "assets" / "语音测试.wav")


PACKAGE_NAME = "com.tencent.hunyuan.app.chat"


DEFAULT_MAX_RETRIES = 3


DEFAULT_RETRY_COOLDOWN = 10

# 网关 5xx/限流属于上游瞬态故障：退避按 1x/2x/4x 递增，单次等待封顶 60 秒。
# 固定 10 秒冷却会在抖动结束前就烧光重试预算（12-06 实测连续 12 次请求全 500）。
TRANSIENT_RETRY_MAX_WAIT_SECONDS = 60

# 瞬态故障单独计数，容忍上限高于普通动作失败：6 次退避累计约 4 分钟，
# 足以覆盖网关冷启动/后端切换，又不至于无限挂住。
TRANSIENT_MAX_RETRIES = 6

# 失败报告窗口的自动关闭时间（秒）。窗口是模态阻塞的，若无人关闭会让
# systemd 认为 oneshot 服务仍在运行，timer 不再排下一次（2026-12-09 事故）。
FAILURE_ALERT_AUTO_CLOSE_SECONDS = 300

# 网关持续故障的总预算（秒）。超过就先放弃本轮，把机会留给晚些时候的重试，
# 不要把整轮时间耗在必然失败的退避上：2026-12-10 实测 73 分钟零进展，
# 单次请求超时 180s × 内层 3 次就已经把预算烧光。
GATEWAY_DOWN_BUDGET_SECONDS = 900

# ADB 目标失效（设备换 IP / 容器重启）后的重连上限。
# 每次重连都会重新读 waydroid status 拿当前地址，正常一天最多用一两次。
DEVICE_REFRESH_MAX_ATTEMPTS = 5


DEFAULT_MAX_STEPS = 260


DEFAULT_GENERATION_TIMEOUT = 180


DEFAULT_MODEL_REQUEST_TIMEOUT = 180


DEFAULT_CARD_NAME = "QQ超级会员3天卡"


DEFAULT_STATE_PATH = ROOT / ".yuanbao_daily_state.json"


DEFAULT_STOP_WAYDROID_AFTER_RUN = True


DEFAULT_AUTO_ACCEPT_PROTOCOL = True


TASK_STATE_SCHEMA = 2


DAILY_TASK_MODE_ABILITY_STATION = "ability_station"


# 这些工具的动作和成功条件完全由本地执行器掌握，不需要为每一步再请求视觉模型。


LOCAL_DETERMINISTIC_TOOLS = frozenset(
    {
        "input_test_prompt",
        "send_message",
        "wait_5s",
        "select_local_image",
        "confirm_image",
        "claim_reward",
        "return_to_welfare",
        "open_exchange",
        "redeem_qq_card",
        "open_prize_records",
        "use_bound_reward",
        "confirm_reward_use",
        "return_to_home",
        "complete_task",
    }
)


# 页面重绘、输入法和奖励遮罩都可能让一次本地动作暂时失败；这些动作自身
# 有前置/后置校验，允许在同一画面上按 MAX_RETRIES 有界重试。视觉坐标点击
# 仍然严格拒绝同画面重复，避免模型坐标漂移造成连续误点。


RETRYABLE_SAME_STATE_TOOLS = LOCAL_DETERMINISTIC_TOOLS | {"wait_5s"}


# 视觉导航阶段由模型选择点击、滑动或返回；启动、报告和业务动作由编排器掌握。


VISUAL_NAVIGATION_TOOLS = frozenset({"tap", "swipe", "press_back"})


DAILY_ABILITY_TOOLS = frozenset(
    {"open_daily_ability", "continue_daily_ability"}
)


DAILY_ABILITY_EXPERIENCE_TOOLS = frozenset(
    {
        "tap",
        "hold_to_speak",
        "long_press",
        "swipe",
        "press_back",
        "return_to_welfare",
        "input_test_prompt",
        "send_message",
        "wait_5s",
        "select_local_image",
        "confirm_image",
    }
)


DAILY_ABILITY_EXPERIENCE_ACTION_MARKERS = (
    "去对话",
    "去精讲",
    "去批改",
    "去识图",
    "开始体验",
    "立即体验",
    "马上体验",
    "开始使用",
    "继续体验",
)


# 能力体验有时仍停留在福利 WebView 内，页面阶段会继续被识别为 welfare。
# 该浮层的关闭控件是比页面阶段更可靠的“仍在体验”证据。


DAILY_ABILITY_EXPERIENCE_OVERLAY_MARKERS = ("vip_learning_close_button",)


DAILY_ABILITY_EXPERIENCE_NAVIGATION_MARKERS = (
    "去对话",
    "去识图",
    "开始体验",
    "立即体验",
    "马上体验",
    "开始使用",
    "继续体验",
)


# 能力体验阶段允许的最大步数。体验页交互复杂（语音、问答、返回），但仍必须
# 有界：超过该步数就强制返回福利中心，避免整轮步数被一个页面耗尽。
DAILY_ABILITY_EXPERIENCE_STEP_LIMIT = 12


# 核验主轮播卡前等待福利页渲染的最长时间：返回福利页后 WebView 常有几秒
# 空层级或停在任务列表，直接核验会读不到主卡状态而空转。
DAILY_ABILITY_VERIFY_PREPARE_TIMEOUT = 15.0


DAILY_ABILITY_EXPERIENCE_NAVIGATION_TIMEOUT = 8.0


DAILY_ABILITY_EXPERIENCE_NAVIGATION_POLL_INTERVAL = 0.8


VISUAL_NAVIGATION_MAX_STEPS = 12


# 视觉动作失败通常只是目标离屏、浮层拦截或 WebView 尚未完成路由；这类失败
# 应回传给 VLMM 重新规划，而不是和 ADB/业务错误共用很小的重试额度。


VISUAL_REPLAN_MAX_ATTEMPTS = 8


# 页面已经偏离阶段预期时，不再让本地配方反复重试；立即交给 VLM 接管。
# 接管不是“一次自由动作”，而是在预算内连续多步按最新截图决策。
VLM_TAKEOVER_STEP_LIMIT = 18


# 接管刚进入时至少让 VLM 连续决策两步，并且最近一步确实成功，才允许交回
# 本地快路径。否则会出现“刚进入接管就退出、下一轮又执行同一个失败动作”的
# 死循环，最终在本地重试上限处误报失败。
VLM_TAKEOVER_MIN_STEPS = 2


# 固定任务完成后，再给新增任务一个有界巡查窗口。新增任务由视觉模型
# 按当前福利页识别和执行；只做应用内、无外部影响的任务。
EXTRA_TASK_STEP_LIMIT = 24


# 巡查阶段连续这么多步没有“新增收获”（既没发现新任务入口、也没推进任何
# 计数）就收尾。实测模型会反复重做已完成的固定任务（tap→发送→等待→领奖
# →返回），把 24 步预算全部空转掉；这个守卫让白耗从 24 步降到 6 步。
EXTRA_TASK_IDLE_LIMIT = 6


EXTRA_TASK_REPORT_LIMIT = 4


EXTRA_TASK_FORBIDDEN_MARKERS = (
    "邀请",
    "好友",
    "助力",
    "分享",
    "拉新",
    "组队",
    "外部",
    "下载",
    "微信",
    "qq群",
    "绑定",
    "授权",
    "支付",
    "充值",
    "实名",
)


LOCAL_FAILURE_TAKEOVER_THRESHOLD = 2


# 同一任务连续多轮“动作全部成功但福利页计数零增长”说明当前路径落不了账。
# 这不是终止信号，而是要求 VLM 换策略的信号：阈值到达时把诊断结论写进
# 接管上下文，交给模型按最新截图重新判断入口，而不是由本地直接抛错。
ZERO_GROWTH_ESCALATE_ROUNDS = 2


# 零增长连续触发 VLM 深度介入仍无改善的次数上限。只有模型也用尽机会后
# 才真正终止本轮，避免把“本地看不懂”误当成“无解”。
ZERO_GROWTH_MAX_ESCALATIONS = 3


# 福利 WebView 无障碍树连续不可用时，入口定位、卡片识别和计数读取全部失效。
# 同样交给 VLM：告诉它“本地语义失效、坐标不可信”，让它决定是重开页面、
# 滚动等待恢复，还是直接凭截图完成操作。
BLIND_OBSERVATION_ESCALATE_STREAK = 6


# 无障碍树持续失明且 VLM 介入后仍未恢复的次数上限。
BLIND_OBSERVATION_MAX_ESCALATIONS = 3


# 深度介入（escalation）期间给 VLM 的步数预算比普通接管更宽：这类场景
# 需要模型连续观察、尝试多种手段恢复页面，而不是两三步就交回本地。
VLM_ESCALATION_STEP_LIMIT = 24


# 任务完成回写福利页需要短暂等待；轮询页面计数通常比固定 sleep 更快。
PROGRESS_REFRESH_TIMEOUT = 10.0


PROGRESS_REFRESH_POLL_INTERVAL = 0.8


# 兑换时出现这些文案说明当前商品不是 QQ 超级会员卡。确认前必须拒绝，
# 已经打开的详情页要退出，不能把“确认”当成通用按钮盲点。
EXCHANGE_FOREIGN_PRODUCT_MARKERS = (
    "绿钻",
    "qq音乐",
    "豪华绿钻",
    "黄钻",
    "音乐会员",
    "酷狗",
    "网易云",
    "爱奇艺",
    "腾讯视频",
    "芒果tv",
    "优酷",
    "喜马拉雅",
)


EXCHANGE_TARGET_MARKERS = ("超级会员", "3天卡")


# 判定"积分不足"时能接受的最小余额读数。
#
# 福利页顶部除了积分余额，还有任务计数、角标、活动编号等小整数；旧实现把
# y<160 内所有纯数字取 min 当余额，于是"3"这种任务计数会被当成余额，
# 直接判出"积分不足"并把 unavailable 固化到当天状态（2026-12-11 账号1：
# 早上判跳过，下午积分已 4 万多仍整天不兑换）。低于该量级的纯数字不当作余额。
MIN_CREDIBLE_POINTS = 1000


# 只在福利任务目录连续多次没有任何语义/布局变化时收敛“目标不存在”；
# 单次看不到入口仍然必须交给 VLMM 滑动和重新观察。


STABLE_MISSING_TASK_SCROLLS = 6


WAYDROID_START_TIMEOUT = 90


WAYDROID_READY_TIMEOUT = 45


WAYDROID_STOP_TIMEOUT = 45


WAYDROID_POLL_INTERVAL = 1.0


APP_RESOLVE_TIMEOUT = 45


APP_RESOLVE_POLL_INTERVAL = 1.0


APP_READY_TIMEOUT = 90


APP_READY_POLL_INTERVAL = 1.0


STARTUP_OBSERVE_TIMEOUT = 45


STARTUP_OBSERVE_POLL_INTERVAL = 1.0


UI_DUMP_ATTEMPTS = 3


UI_DUMP_TIMEOUT = 8


UI_DUMP_RETRY_DELAY = 0.5


UI_DUMP_READ_ATTEMPTS = 4


UI_DUMP_READ_DELAY = 0.25


# 福利中心是 Chromium WebView，未压缩层级在重绘期间容易拖住 uiautomator。
# Android 的 uiautomator dump 从 API 18 起支持该选项，统一使用压缩树即可保留
# 文本、资源 ID 和边界等本项目所需字段，同时显著减少 ADB 传输量。


UI_DUMP_OPTIONS = ("--compressed",)


# 福利中心是 Chromium WebView，页面持续重绘（动画、异步加载）时 uiautomator
# 会一直等不到 idle state 直到超时。这里给足重试预算：多等几秒换取一次可用
# 的语义树，远比退化成纯截图划算——截图回退会改变图片 hash、触发换页，
# 从而打断提示词前缀缓存，让整轮请求按全价重算（实测命中率掉到 25%）。
#
# 注意：这个值是“重新观测”的轮数，内层 ui_dump 只做单次 dump。两层都按
# attempts 重试会造成 3×3×10s = 90s/观测，把整轮任务拖死（实测 4 步耗 20 分钟）。
WEBVIEW_UI_DUMP_ATTEMPTS = 2


# uiautomator dump 在 Chromium WebView 上的真实耗时（2026-12-11 在 emulator-5556
# 实测 3 次）：8.22s 成功、11.02s（could not get idle state）、0.15s 命中空闲。
# 也就是说页面持续重绘时 uiautomator 会一直等到自己内部超时才返回，普遍落在
# 8~11 秒，而旧值 8 秒正好卡在分布中间：实测单实例下 5 步里仍有 5~11 次
# 「ADB 超时：shell」，每次都退化成纯截图观测（多一次视觉请求、多一次图片 hash
# 变化）。给到 15 秒覆盖实测上界，把"必然超时"改成"通常成功"，比多等 7 秒划算。
WEBVIEW_UI_DUMP_TIMEOUT = 15


WEBVIEW_UI_DUMP_RETRY_DELAY = 1.0


# 福利中心 WebView 的 Activity 标记。元宝 2.88 之后把福利页搬到了
# .biz.welfare.ui.WelfareWebActivity，旧的 com.tencent.yuanbao.mp.components
# .websdk.ext.ui.WebBrowserActivity 仍会出现在其它站内页，两者都要认。
WELFARE_ACTIVITY_MARKERS = ("webbrowseractivity", "welfarewebactivity")


ANDROID_WARNING_CHECK_INTERVAL = 3.0


ANDROID_WARNING_WINDOW_TITLE = "Android 系统"


ANDROID_WARNING_WINDOW_TYPE = "ty=SYSTEM_ERROR"


ANDROID_WARNING_WINDOW_FRAME = re.compile(
    r"^\s*Frames:.*?frame=\[(\d+),(\d+)\]\[(\d+),(\d+)\]",
    re.MULTILINE,
)


APPSTORE_PACKAGE_NAME = "com.tencent.android.qqdownloader"


APP_ANR_WINDOW_MARKERS = ("Application Not Responding", "没有响应", "无响应")


ADB_TRANSPORT_FAILURE_MARKERS = (
    "adb 超时",
    "adb: device offline",
    "device offline",
    # 容器重启换 IP 后旧 serial 直接消失，这是传输层故障而不是页面观测失败。
    "not found",
    "no devices",
    "cannot connect to",
    "connection refused",
    "transport endpoint is not connected",
    "broken pipe",
)


OURS_NAV_TIMEOUT = 30


OURS_NAV_POLL_INTERVAL = 1.0


OURS_FALLBACK_DELAY = 8.0


# 750x1333 实测首页底部“我们”入口的归一化位置；只用于已确认的首页空层级。


OURS_FALLBACK_X_RATIO = 0.852


OURS_FALLBACK_Y_RATIO = 0.963


# 900x1600 实测“我们”页福利入口的归一化位置；仅用于入口节点缺失时的后备点击。


WELFARE_ENTRY_FALLBACK_X_RATIO = 0.851


WELFARE_ENTRY_FALLBACK_Y_RATIO = 0.364


# 福利页主卡轮播内容和颜色会变化，只按固定主卡槽位的“去体验”按钮定位。


DAILY_ABILITY_RULE_VERSION = 5


DAILY_ABILITY_RULE_NAME = "main_carousel_experience_completed"


DAILY_ABILITY_UNAVAILABLE_EVIDENCE = "main_carousel_slot_absent_after_bounded_checks_v2"


DAILY_ABILITY_BUTTON_X_RATIO = 0.62


DAILY_ABILITY_BUTTON_Y_RATIO = 0.516


# 新版主轮播卡可能显示“AI录音笔”，行动文案为“去提问”，按钮位于顶部卡片
# 右侧；仅在视觉模型明确报告这是语音能力卡时使用此固定槽位后备坐标。
DAILY_ABILITY_VOICE_BUTTON_X_RATIO = 0.856


DAILY_ABILITY_VOICE_BUTTON_Y_RATIO = 0.256


DAILY_ABILITY_TOP_BUTTON_X_RATIO = 0.856


DAILY_ABILITY_TOP_BUTTON_Y_RATIO = 0.256


DAILY_ABILITY_CARD_MIN_Y_RATIO = 0.40


DAILY_ABILITY_CARD_MAX_Y_RATIO = 0.62


DAILY_ABILITY_BUTTON_CHECK_LIMIT = 12


DAILY_ABILITY_VERIFY_CHECK_LIMIT = 8


# 体验页已经返回、但主卡连续多次仍显示“去体验”时，不再无限重复。
# 这通常意味着页面没有真正完成体验或主卡状态未回写；记下未确认证据后
# 继续执行其余固定每日任务，避免把整轮步数耗在能力站。
DAILY_ABILITY_UNCONFIRMED_LIMIT = 3


DAILY_ABILITY_UNCONFIRMED_EVIDENCE = "experience_returned_but_card_still_available"


# 奖励遮罩探测是像素级的，可能在普通福利页误判。同一阶段最多抢占两次，
# 之后必须让真正的业务动作继续，避免“收奖励→退回→再收奖励”死循环。
REWARD_DISMISS_LIMIT_PER_PHASE = 2


WELFARE_TASK_LIST_SCROLL_START_RATIO = 0.83


WELFARE_TASK_LIST_SCROLL_END_RATIO = 0.31


WELFARE_TASK_CATALOG_SCROLL_MAX_ATTEMPTS = 3


WELFARE_REWARD_BUTTON_Y_RATIO = 0.61


WELFARE_LOAD_TIMEOUT = 30


WELFARE_LOAD_POLL_INTERVAL = 1.5


WELFARE_WEBVIEW_READY_DELAY = 3.0


# 新版聊天页应通过抽屉中的“福利中心”导航；旧版返回链接仍保留为无抽屉时的后备。


WELFARE_RETURN_LINK_FALLBACK_DELAY = 2.0


ENTRY_NAVIGATION_TIMEOUT = 12.0


ENTRY_NAVIGATION_POLL_INTERVAL = 1.0


TOOL_ARGUMENT_REPAIR_ATTEMPTS = 1


WRITING_SUBMIT_VERIFY_ATTEMPTS = 8


WRITING_SUBMIT_VERIFY_INTERVAL = 0.5


# 元宝聊天附件面板在收起键盘或返回新建会话时可能延迟重绘；关闭动作必须
# 有界重复并重新读取页面，不能把一次返回键视为已经收起。
ATTACHMENT_SHEET_DISMISS_ATTEMPTS = 3


ATTACHMENT_SHEET_SETTLE_ATTEMPTS = 4


ATTACHMENT_SHEET_SETTLE_INTERVAL = 0.35


MAX_HISTORY_SUMMARY_CHARS = 1200


MAX_HISTORY_RESULT_CHARS = 1200


# transcript 的 token 预算（仅统计当前 transcript，不含 system 与工具表）。
#
# 缓冲必须给得足够大：淘汰会改写序列头部，那一刻起整段前缀全部按全价重算。
# 实测一次断裂的代价约等于 0.9×上下文，而多留一张历史截图在后续每次都只多
# 花 1105×0.1=110 token——留 40 轮也才 4.4k，远小于一次断裂。所以真正要
# 优化的是“永不改写”，不是“上下文别太大”。
#
# 40k 让正常一天（约 12 页 / 20k 上下文）完全不会触发淘汰；只有异常长跑
# （几十页以上）才会淘汰一次，把断裂摊到整轮里。
MAX_TRANSCRIPT_TOKENS = 11000


# 触发淘汰的上下文上限（估算值，比实际 token 低约 1.5 倍）。
#
# 淘汰跨度必须拉宽：每淘汰一次就要重写序列头部，整段前缀按全价重算（0.9×当前
# 上下文）。设目标 T、触发 H，则单步成本 ≈ 0.125×(H/2) + g + 0.9·T·g/(H−T)：
#   H/T=1.5 时断裂项恒为 1.8g，几乎与 T 无关，淘汰就成了固定税；
#   H/T≈3.6 时断裂项降到 0.45g，同样的上下文体积能省掉 3/4 的断裂成本。
# 2026-12-06 实测：目标 48k/触发 72k 时上下文涨到 108k，68 次请求成本 986,710，
# 其中 3 次淘汰各浪费约 66k。这里把目标压到 11k、触发拉到 40k。
TRANSCRIPT_TRIM_TRIGGER = 40000


# 写进模型上下文的无障碍层级最大字符数。
#
# compact_ui 原上限 14000 字符，每行还是 text/content-desc/resource-id/class/
# clickable/enabled/bounds 七个字段的 JSON——实测单页观测因此达到 6600 token，
# 而其中图片只占 1105。层级里真正被用到的只有文本、content-desc、边界和是否
# 可点，其余字段对决策没有信息量。
#
# 关键：这里是**写入时**就栽小，不是事后删除。事后再删会改写已有消息、让整段
# 前缀缓存作废；写入时少写几百 token，后续每次请求的缓存读也小一点。
MODEL_UI_MAX_CHARS = 3000


# 兼容旧配置：按页数粗算的等价上限，仅用于日志与测试断言。
MAX_TRANSCRIPT_PAGES = 8


# 福利任务入口可能打开站内活动 WebView；这是已知误触，需要自动关回福利中心。
# 注意：“活动小窗”是常驻右上角的悬浮图标（3x3 像素级装饰节点），福利中心本身
# 也带它，不能作为活动页证据。只有真正的活动内容语义才能判定为活动页。


ACTIVITY_PAGE_MARKERS = (
    "活动规则",
    "参与方式",
    "评奖规则",
    "元宝ai视觉现场",
    "ai视觉现场",
)


FAILURE_EXIT_STATUS = 76


TASK_LABELS = {
    "question": "问元宝问题",
    "writing": "使用写作能力",
    "image": "使用P图能力",
    "photo_question": "使用拍题能力",
    "same_template": "使用推荐模板做同款",
}


TASK_ORDER = tuple(TASK_LABELS)


# 每项每日任务需要完成的次数。写作、拍题、P图和做同款都是 3 次；
# 趣问元宝卡片的进度显示为 (x/4)，问满 4 次才能领到积分奖励，
# 因此提问任务的目标次数是 4，不能沿用 3 次上限。
TASK_TARGET_COUNTS: dict[str, int] = {
    "question": 4,
    "writing": 3,
    "image": 3,
    "photo_question": 3,
    "same_template": 3,
}


TASK_MAX_PROGRESS = max(TASK_TARGET_COUNTS.values())


# 新版福利每日任务固定包含写作、拍题、P图；有明确累计进度的做同款任务也纳入。


NEW_WELFARE_DAILY_TASKS = ("writing", "photo_question", "image")


# 用户可通过 FORCE_ALL_DAILY_TASKS=true 要求本轮始终尝试全部五类业务：
# 趣问元宝、写作、P图、拍题和做同款。失败、空树、暂时缺少入口文案均不能跳过；
# 只有完整任务目录及有界滚动共同证明页面没有提供某项任务时才允许收敛。


FORCED_DAILY_TASKS = TASK_ORDER


# 视觉报告里“看不到做同款”连续多少次才允许判定今日未提供。
#
# 做同款的任务行会随福利页滚动进出视口，单次漏报不能当缺席证据（曾因此让整项
# 3 次任务一次都没跑）；但页面确实不提供时又必须能收敛，否则会一直空转重试。
# 取 3 次：单次抖动、换一屏都能被过滤，真缺席在三次完整读取后仍成立。
SAME_TEMPLATE_ABSENT_CONFIRMATIONS = 3


# 视觉报告把已完成计数读回较小值时，需要连续多少次才允许采信。
#
# 同一天内福利页任务计数只增不减，因此"从 3 掉到 0"几乎总是读图失败：
# 无障碍树不可用时模型靠截图读，漏掉一个已完成任务行就会报 0。直接采信会把
# 整项已完成的任务重做一遍（12-06 22:35 实测：question 3/3 被读成 0/1 后
# 重新进入 open_target 准备重做）。取 2 次即可区分"读错"与"确实没做"。
PROGRESS_REGRESSION_CONFIRMATIONS = 2


        # 状态文件只是恢复优化，不能阻断当前已经完成的页面操作。
# 任务的固定子步骤集中维护。入口坐标和任务进度仍交给视觉模型，
# 进入具体能力页后的动作由本地执行器按这里的配方稳定完成。


TASK_STEPS: dict[str, tuple[str, ...]] = {
    "question": ("input", "sent", "waited"),
    "writing": ("input", "sent", "waited"),
    "image": ("image", "sent", "waited"),
    "photo_question": ("image", "confirmed", "waited"),
    "same_template": ("entry_clicked", "template_clicked", "sent", "waited"),
}


TEXT_TASKS = frozenset({"question", "writing"})


IMAGE_TASKS = frozenset({"image", "photo_question"})


# 入口缓存只在当前运行期间有效，不写入磁盘。布局变化或语义校验失败时，
# cached_action 会返回 None，下一步仍由视觉模型重新定位。
# “做同款”模板列表也在 WebView 活动里渲染，包含活动规则/参与方式等活动页
# 语义；用它定位任务行会误触活动横幅，因此语义入口不使用该标题。


TASK_ENTRY_MARKERS: dict[str, tuple[str, ...]] = {
    # 先列右侧行动按钮，再列任务标题。新版 WebView 只把这些文本节点
    # 暴露出来且 clickable=false；点击行动按钮的中心比点击标题稳定。
    "question": ("去提问", "问元宝任意问题", "提问"),
    "writing": ("去写作", "使用写作能力", "写作"),
    "image": ("去p图", "使用p图能力", "p图", "智能p图"),
    "photo_question": ("去拍题", "使用拍题能力", "拍题", "拍照答题"),
    "same_template": ("做同款模板", "试试大家都在玩的模版", "做同款"),
}


# 福利 WebView 有时只暴露任务标题，不暴露右侧行动按钮；有时又把整行
# 暴露成一个覆盖整行的 TextView。两种情况下都应以任务行的纵坐标为锚点，
# 点击右侧行动列，而不是点击标题节点中心。


TASK_ENTRY_ACTION_MARKERS: dict[str, tuple[str, ...]] = {
    "question": ("去提问",),
    "writing": ("去写作",),
    "image": ("去p图",),
    "photo_question": ("去拍题",),
    "same_template": ("做同款",),
}


# 趣问元宝卡片在 2.88 之后的标题文案；卡片标题是零高度节点，
# 用它可以把福利页滚回卡片位置，真正的入口是卡片里的推荐问题。
QUESTION_CARD_TITLE = "点击查看趣味内容或自主提问"


TASK_ENTRY_ROW_MARKERS: dict[str, tuple[str, ...]] = {
    "question": ("问元宝任意问题", "问元宝问题", QUESTION_CARD_TITLE),
    "writing": ("使用写作能力",),
    "image": ("使用p图能力",),
    "photo_question": ("使用拍题能力",),
    "same_template": (
        "使用推荐模板做同款",
        "做同款模板得积分",
        "试试大家都在玩的模版",
        "试试大家都在玩的模板",
    ),
}


LEGACY_DAILY_QUESTION_MARKERS = ("每日问元宝得积分", "每日问元宝")


# 每日任务行右侧行动按钮（“去写作/去拍题/去P图”）的中心横坐标比例。
# 2026-10-20 在 2.88.0 / 1080x1600 实测：按钮区间 [867,982]，中心 924，
# 占比 0.8556；旧值 0.965 会点到卡片右侧留白，点不到按钮。
TASK_ENTRY_ACTION_X_RATIO = 0.856


# 旧版“整行任务行”布局里，行动按钮贴在整行最右侧（实测 900 宽时中心 868）。
# 只有任务标题节点本身就铺满整行时才使用该比例。
LEGACY_TASK_ENTRY_ACTION_X_RATIO = 0.965


TASK_ENTRY_SCROLL_MAX_ATTEMPTS = 3


# 福利页改版后每日任务区顶部插入了签到卡与邀请/创作横幅，旧固定行坐标
# 已整体下移，继续盲点会误触“已完成”等非入口行。入口一律走无障碍语义
# 定位或视觉模型定位，不再保留任何固定行坐标。

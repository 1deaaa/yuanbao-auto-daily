"""不变核硬守卫测试：包名围栏、兑换黑名单、积分门槛、状态持久化与熔断。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from auto_yuanbao.config import PROJECT_ROOT, TARGET_PACKAGE, Config
from auto_yuanbao.guardrails import (
    DailyState,
    Guardrails,
    is_package_allowed,
    validate_redeem_request,
)
from auto_yuanbao.models import UsageRecord, UsageSummary


class TestGuardrails(unittest.TestCase):
    def test_package_fence(self) -> None:
        self.assertTrue(is_package_allowed(TARGET_PACKAGE))
        self.assertTrue(is_package_allowed("com.google.android.documentsui"))
        self.assertTrue(is_package_allowed("com.google.android.providers.media.module"))
        self.assertFalse(is_package_allowed("com.tencent.mm"))
        self.assertFalse(is_package_allowed("com.tencent.mobileqq"))
        self.assertFalse(is_package_allowed("com.android.chrome"))

    def test_redeem_hard_lock(self) -> None:
        # 正常目标卡且积分足够
        ok = validate_redeem_request(
            target_card_name="QQ超级会员3天卡",
            product_name="QQ超级会员3天卡",
            points=35000,
            cost=30000,
        )
        self.assertIsNone(ok)

        # 误点绿钻/QQ音乐必须拦截
        bad_music = validate_redeem_request(
            target_card_name="QQ超级会员3天卡",
            product_name="QQ音乐豪华绿钻3天卡",
            points=35000,
            cost=20000,
        )
        self.assertIsNotNone(bad_music)
        self.assertFalse(bad_music.ok)

        # 积分不足必须拦截
        low_pts = validate_redeem_request(
            target_card_name="QQ超级会员3天卡",
            product_name="QQ超级会员3天卡",
            points=12000,
            cost=30000,
        )
        self.assertIsNotNone(low_pts)
        self.assertFalse(low_pts.ok)

        # 误把小数字角标当积分必须拦截
        badge_pts = validate_redeem_request(
            target_card_name="QQ超级会员3天卡",
            product_name="QQ超级会员3天卡",
            points=3,
            cost=3,
        )
        self.assertIsNotNone(badge_pts)
        self.assertFalse(badge_pts.ok)

    def test_budget_and_stale_and_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(
                model_id="m",
                base_url="http://localhost/v1",
                api_key="k",
                prompt_path=PROJECT_ROOT / "prompts" / "system.md",
                state_dir=Path(tmp),
                max_steps=10,
                max_cost_units=1000.0,
                max_stale_steps=3,
            )
            st = DailyState.load(cfg.state_path, cfg.timezone_name)
            g = Guardrails(cfg, st)

            # 未完成前置不得 finish
            self.assertIsNotNone(g.check_finish_allowed())

            st.tasks_done = True
            st.exchange_status = "skipped"
            st.phase = "home"
            st.save(cfg.state_path)

            reloaded = DailyState.load(cfg.state_path, cfg.timezone_name)
            self.assertTrue(reloaded.tasks_done)
            self.assertEqual(reloaded.exchange_status, "skipped")

            # 停滞检测
            self.assertIsNone(g.track_screen_progress("sha_a"))
            self.assertIsNone(g.track_screen_progress("sha_a"))
            self.assertIsNone(g.track_screen_progress("sha_a"))
            self.assertIsNotNone(g.track_screen_progress("sha_a"))

            # 成本熔断检测
            usage = UsageSummary()
            usage.add(UsageRecord(prompt_tokens=500, cached_tokens=0, completion_tokens=200))
            self.assertIsNotNone(g.check_budget(1, usage))


if __name__ == "__main__":
    unittest.main()

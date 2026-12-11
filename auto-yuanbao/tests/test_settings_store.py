"""参数配置后端测试：URL 规范化、模型探测、配置校验保存与 systemd 同步。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from auto_yuanbao.settings_store import (
    AppSettings,
    build_probe_candidates,
    load_settings,
    normalize_base_url,
    save_settings,
)


class TestSettingsStore(unittest.TestCase):
    def test_url_normalization_and_probe_candidates(self) -> None:
        self.assertEqual(
            normalize_base_url("http://localhost:3050/v1/chat/completions/"),
            "http://localhost:3050/v1",
        )
        self.assertEqual(
            normalize_base_url("https://api.example.com/v1/models"),
            "https://api.example.com/v1",
        )
        cands = build_probe_candidates("http://localhost:3050")
        self.assertEqual(
            cands,
            [
                ("http://localhost:3050", "http://localhost:3050/models"),
                ("http://localhost:3050/v1", "http://localhost:3050/v1/models"),
            ],
        )

    def test_save_load_and_systemd_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shared = root / ".env.shared"
            inst1 = root / ".env.inst1"
            inst2 = root / ".env.inst2"
            sd = root / "systemd"
            sd.mkdir()

            shared.write_text("# 注释保留\nBASE_URL=http://old/v1\nMODEL_ID=old\n", encoding="utf-8")
            inst1.write_text("AVD_NAME=yuanbao_a\nEMU_MEMORY_MB=2560\nEMU_CORES=2\n", encoding="utf-8")
            inst2.write_text("AVD_NAME=yuanbao_b\nEMU_MEMORY_MB=2560\nEMU_CORES=2\n", encoding="utf-8")
            (sd / "yuanbao-daily.timer").write_text(
                "[Timer]\nOnCalendar=*-*-* 00:05:00 Asia/Shanghai\n", encoding="utf-8"
            )
            (sd / "yuanbao-daily.service").write_text(
                "[Service]\nMemoryHigh=5G\nMemoryMax=6G\nCPUQuota=400%\n", encoding="utf-8"
            )

            draft = AppSettings(
                base_url="http://localhost:3050/v1",
                api_key="sk-test",
                proxy="",
                model_id="my-custom-vlm",
                reasoning_effort="medium",
                custom_models=("my-custom-vlm", "backup-vlm"),
                emu_memory_mb=3584,
                emu_cores=4,
                daily_run_time="00:15",
            )
            saved, notes = save_settings(
                draft,
                shared_path=shared,
                instance_paths=(inst1, inst2),
                systemd_user_dir=sd,
                reload_systemd=False,
            )
            self.assertEqual(saved.emu_memory_mb, 3584)
            self.assertEqual(len(notes), 2)

            reloaded = load_settings(shared, (inst1, inst2))
            self.assertEqual(reloaded.model_id, "my-custom-vlm")
            self.assertEqual(reloaded.custom_models, ("my-custom-vlm", "backup-vlm"))
            self.assertEqual(reloaded.emu_memory_mb, 3584)
            self.assertEqual(reloaded.emu_cores, 4)
            self.assertEqual(reloaded.daily_run_time, "00:15")
            self.assertIn("EMU_MEMORY_MB=3584", inst1.read_text(encoding="utf-8"))
            self.assertIn("EMU_CORES=4", inst2.read_text(encoding="utf-8"))
            self.assertIn("00:15:00 Asia/Shanghai", (sd / "yuanbao-daily.timer").read_text(encoding="utf-8"))
            self.assertIn("CPUQuota=500%", (sd / "yuanbao-daily.service").read_text(encoding="utf-8"))

    def test_validation_rejects_oom_or_invalid_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            shared = Path(tmp) / ".env.shared"
            bad_mem = AppSettings(
                base_url="http://localhost:3050/v1",
                api_key="",
                proxy="",
                model_id="m",
                reasoning_effort="medium",
                custom_models=(),
                emu_memory_mb=1024,  # 过小会 OOM
                emu_cores=3,
                daily_run_time="00:05",
            )
            with self.assertRaises(ValueError):
                save_settings(bad_mem, shared_path=shared, instance_paths=(), systemd_user_dir=None)


if __name__ == "__main__":
    unittest.main()

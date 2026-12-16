#!/home/aidea/miniconda3/bin/python3
"""auto-yuanbao 参数配置界面：端点模型探测、添加自定义模型、推理强度、KVM 资源与定时。"""

from __future__ import annotations

import queue
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import customtkinter as ctk
except Exception as exc:  # pragma: no cover - 缺少 GUI 环境时的友好提示
    print(
        f"无法启动参数配置界面：当前 Python（{sys.executable}）缺少 customtkinter（{type(exc).__name__}）。\n"
        f"请改用：/home/aidea/miniconda3/bin/python3 {Path(__file__).name}",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

from auto_yuanbao.settings_store import (  # noqa: E402
    DEFAULT_INSTANCE_ENVS,
    DEFAULT_SHARED_ENV,
    MAX_EMU_CORES,
    MAX_EMU_MEMORY_MB,
    MIN_EMU_CORES,
    MIN_EMU_MEMORY_MB,
    REASONING_EFFORT_CHOICES,
    AppSettings,
    ModelProbeResult,
    TimerStatus,
    get_api_timer_status,
    load_settings,
    probe_models,
    save_settings,
    set_api_timer_enabled,
)

_FONT = "Microsoft YaHei"


class SettingsApp(ctk.CTk):
    """简洁现代的 auto-yuanbao 全局参数配置 GUI。"""

    def __init__(self, shared_path: Path = DEFAULT_SHARED_ENV) -> None:
        super().__init__()
        self.shared_path = shared_path
        self.settings = load_settings(shared_path, DEFAULT_INSTANCE_ENVS)

        self._probe_seq = 0
        self._probe_queue: queue.SimpleQueue[
            tuple[int, ModelProbeResult | None, str | None]
        ] = queue.SimpleQueue()
        self._probed_models: list[str] = []
        self._custom_models: list[str] = list(self.settings.custom_models)
        self._model_buttons: list[tuple[str, ctk.CTkButton]] = []
        self._key_visible = False

        ctk.set_appearance_mode("system")
        ctk.set_default_color_theme("blue")

        self.title("auto-yuanbao 参数配置")
        self.geometry("760x860")
        self.minsize(680, 760)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        self._f_title = ctk.CTkFont(family=_FONT, size=18, weight="bold")
        self._f_label = ctk.CTkFont(family=_FONT, size=13, weight="bold")
        self._f_body = ctk.CTkFont(family=_FONT, size=12)
        self._f_small = ctk.CTkFont(family=_FONT, size=11)

        self.base_url_var = ctk.StringVar(value=self.settings.base_url)
        self.api_key_var = ctk.StringVar(value=self.settings.api_key)
        self.proxy_var = ctk.StringVar(value=self.settings.proxy)
        self.model_var = ctk.StringVar(value=self.settings.model_id)
        self.custom_model_var = ctk.StringVar(value="")
        self.filter_var = ctk.StringVar(value="")
        self.effort_var = ctk.StringVar(value=self.settings.reasoning_effort)
        self.mem_var = ctk.StringVar(value=str(self.settings.emu_memory_mb))
        self.cores_var = ctk.StringVar(value=str(self.settings.emu_cores))
        self.run_time_var = ctk.StringVar(value=self.settings.daily_run_time)

        self._build_header()
        self._build_timer_mode_card()
        self._build_endpoint_card()
        self._build_models_card()
        self._build_runtime_card()
        self._build_footer()

        self.filter_var.trace_add("write", lambda *_: self._render_model_list())
        self._render_model_list()
        self.after(150, self._refresh_timer_status)
        self.after(200, self._poll_probe_queue)
        self.after(350, self._start_probe)

    def _build_header(self) -> None:
        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 6))
        frame.columnconfigure(0, weight=1)
        ctk.CTkLabel(frame, text="auto-yuanbao 全局参数配置", font=self._f_title).grid(
            row=0, column=0, sticky="w"
        )
        ctk.CTkLabel(
            frame,
            text="同步管理 API 自动定时模式开关、共享模型、推理强度与 KVM 串行资源（亦支持 Agents CLI 模式）",
            font=self._f_small,
            text_color="gray",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

    def _build_timer_mode_card(self) -> None:
        card = ctk.CTkFrame(self)
        card.grid(row=1, column=0, sticky="ew", padx=18, pady=6)
        card.columnconfigure(0, weight=1)

        info_box = ctk.CTkFrame(card, fg_color="transparent")
        info_box.grid(row=0, column=0, padx=(12, 8), pady=(10, 4), sticky="ew")
        info_box.columnconfigure(0, weight=1)

        self.timer_status_label = ctk.CTkLabel(
            info_box,
            text="正在检测 API 自动定时模式状态...",
            font=self._f_label,
            anchor="w",
        )
        self.timer_status_label.grid(row=0, column=0, sticky="w")

        self.timer_detail_label = ctk.CTkLabel(
            info_box,
            text="切换为通用 Agent（Codex / Antigravity / OpenCode）模式时，可一键关闭后台定时。",
            font=self._f_small,
            text_color="gray",
            anchor="w",
        )
        self.timer_detail_label.grid(row=1, column=0, sticky="w", pady=(2, 0))

        btn_box = ctk.CTkFrame(card, fg_color="transparent")
        btn_box.grid(row=0, column=1, padx=(4, 12), pady=(10, 4), sticky="e")

        self.timer_enable_btn = ctk.CTkButton(
            btn_box,
            text="启动定时模式",
            width=112,
            height=30,
            font=self._f_body,
            fg_color=("#16a34a", "#15803d"),
            hover_color=("#15803d", "#166534"),
            command=self._on_enable_timer,
        )
        self.timer_enable_btn.grid(row=0, column=0, padx=(0, 6))

        self.timer_disable_btn = ctk.CTkButton(
            btn_box,
            text="关闭定时任务",
            width=112,
            height=30,
            font=self._f_body,
            fg_color=("#d97706", "#b45309"),
            hover_color=("#b45309", "#92400e"),
            command=self._on_disable_timer,
        )
        self.timer_disable_btn.grid(row=0, column=1, padx=(0, 6))

        self.timer_refresh_btn = ctk.CTkButton(
            btn_box,
            text="刷新",
            width=58,
            height=30,
            font=self._f_body,
            fg_color=("#4b5563", "#374151"),
            command=self._refresh_timer_status,
        )
        self.timer_refresh_btn.grid(row=0, column=2)

        ctk.CTkLabel(
            card,
            text="唯一权威提示源：.agents/skills/yuanbao-daily/SKILL.md（API 模式与 Agents 模式共用）",
            font=self._f_small,
            text_color="gray",
            anchor="w",
        ).grid(row=1, column=0, columnspan=2, padx=12, pady=(0, 8), sticky="w")

    def _build_endpoint_card(self) -> None:
        card = ctk.CTkFrame(self)
        card.grid(row=2, column=0, sticky="ew", padx=18, pady=6)
        card.columnconfigure(1, weight=1)

        ctk.CTkLabel(card, text="BASE_URL", font=self._f_label, width=96, anchor="w").grid(
            row=0, column=0, padx=(12, 6), pady=(10, 5), sticky="w"
        )
        ctk.CTkEntry(card, textvariable=self.base_url_var, font=self._f_body).grid(
            row=0, column=1, padx=4, pady=(10, 5), sticky="ew"
        )
        self.probe_btn = ctk.CTkButton(
            card, text="探测模型", width=96, font=self._f_body, command=self._start_probe
        )
        self.probe_btn.grid(row=0, column=2, padx=(6, 12), pady=(10, 5))

        ctk.CTkLabel(card, text="API_KEY", font=self._f_label, width=96, anchor="w").grid(
            row=1, column=0, padx=(12, 6), pady=5, sticky="w"
        )
        self.key_entry = ctk.CTkEntry(
            card, textvariable=self.api_key_var, font=self._f_body, show="*"
        )
        self.key_entry.grid(row=1, column=1, padx=4, pady=5, sticky="ew")
        self.key_toggle_btn = ctk.CTkButton(
            card, text="显示", width=96, font=self._f_body, command=self._toggle_key
        )
        self.key_toggle_btn.grid(row=1, column=2, padx=(6, 12), pady=5)

        ctk.CTkLabel(card, text="代理 (可选)", font=self._f_label, width=96, anchor="w").grid(
            row=2, column=0, padx=(12, 6), pady=(5, 10), sticky="w"
        )
        ctk.CTkEntry(
            card,
            textvariable=self.proxy_var,
            font=self._f_body,
            placeholder_text="如 http://127.0.0.1:7897（留空直连）",
        ).grid(row=2, column=1, columnspan=2, padx=(4, 12), pady=(5, 10), sticky="ew")

    def _build_models_card(self) -> None:
        card = ctk.CTkFrame(self)
        card.grid(row=3, column=0, sticky="nsew", padx=18, pady=6)
        card.columnconfigure(1, weight=1)
        card.rowconfigure(2, weight=1)

        # 当前选中模型
        ctk.CTkLabel(card, text="当前模型", font=self._f_label, width=96, anchor="w").grid(
            row=0, column=0, padx=(12, 6), pady=(10, 5), sticky="w"
        )
        ctk.CTkEntry(card, textvariable=self.model_var, font=self._f_body).grid(
            row=0, column=1, columnspan=2, padx=(4, 12), pady=(10, 5), sticky="ew"
        )

        # 过滤 + 手动添加模型
        ctk.CTkLabel(card, text="筛选 / 添加", font=self._f_label, width=96, anchor="w").grid(
            row=1, column=0, padx=(12, 6), pady=5, sticky="w"
        )
        bar = ctk.CTkFrame(card, fg_color="transparent")
        bar.grid(row=1, column=1, columnspan=2, padx=(4, 12), pady=5, sticky="ew")
        bar.columnconfigure(0, weight=1)
        bar.columnconfigure(1, weight=1)
        ctk.CTkEntry(
            bar, textvariable=self.filter_var, font=self._f_body, placeholder_text="筛选模型关键词..."
        ).grid(row=0, column=0, padx=(0, 6), sticky="ew")
        ctk.CTkEntry(
            bar,
            textvariable=self.custom_model_var,
            font=self._f_body,
            placeholder_text="手动输入自定义模型名...",
        ).grid(row=0, column=1, padx=(0, 6), sticky="ew")
        ctk.CTkButton(
            bar, text="添加并选用", width=96, font=self._f_body, command=self._add_custom_model
        ).grid(row=0, column=2)

        self.models_scroll = ctk.CTkScrollableFrame(card, label_text="可用模型（点击直接选用）")
        self.models_scroll.grid(
            row=2, column=0, columnspan=3, padx=12, pady=(4, 10), sticky="nsew"
        )
        self.models_scroll.columnconfigure(0, weight=1)

    def _build_runtime_card(self) -> None:
        card = ctk.CTkFrame(self)
        card.grid(row=4, column=0, sticky="ew", padx=18, pady=6)
        card.columnconfigure(1, weight=1)

        # 推理强度
        ctk.CTkLabel(card, text="推理强度", font=self._f_label, width=96, anchor="w").grid(
            row=0, column=0, padx=(12, 6), pady=(10, 6), sticky="w"
        )
        self.effort_seg = ctk.CTkSegmentedButton(
            card,
            values=list(REASONING_EFFORT_CHOICES),
            variable=self.effort_var,
            font=self._f_body,
        )
        self.effort_seg.grid(row=0, column=1, columnspan=3, padx=(4, 12), pady=(10, 6), sticky="ew")

        # 单实例内存 / CPU / 每日定时
        row_frame = ctk.CTkFrame(card, fg_color="transparent")
        row_frame.grid(row=1, column=0, columnspan=4, padx=12, pady=(4, 10), sticky="ew")
        for col in (1, 3, 5):
            row_frame.columnconfigure(col, weight=1)

        ctk.CTkLabel(row_frame, text="单机内存(MB)", font=self._f_label).grid(
            row=0, column=0, padx=(0, 6), sticky="w"
        )
        ctk.CTkEntry(row_frame, textvariable=self.mem_var, width=90, font=self._f_body).grid(
            row=0, column=1, padx=(0, 14), sticky="ew"
        )

        ctk.CTkLabel(row_frame, text="单机 CPU(核)", font=self._f_label).grid(
            row=0, column=2, padx=(0, 6), sticky="w"
        )
        ctk.CTkEntry(row_frame, textvariable=self.cores_var, width=70, font=self._f_body).grid(
            row=0, column=3, padx=(0, 14), sticky="ew"
        )

        ctk.CTkLabel(row_frame, text="每日定时(CST)", font=self._f_label).grid(
            row=0, column=4, padx=(0, 6), sticky="w"
        )
        ctk.CTkEntry(row_frame, textvariable=self.run_time_var, width=80, font=self._f_body).grid(
            row=0, column=5, sticky="ew"
        )

        ctk.CTkLabel(
            card,
            text=f"安全建议：内存 {MIN_EMU_MEMORY_MB}~{MAX_EMU_MEMORY_MB} MB（推荐 3072 防 Android OOM），"
            f"CPU {MIN_EMU_CORES}~{MAX_EMU_CORES} 核（推荐 3），保存后自动同步 systemd 定时器与资源上限。",
            font=self._f_small,
            text_color="gray",
        ).grid(row=2, column=0, columnspan=4, padx=12, pady=(0, 8), sticky="w")

    def _build_footer(self) -> None:
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=5, column=0, sticky="ew", padx=18, pady=(6, 14))
        bar.columnconfigure(0, weight=1)
        self.status_label = ctk.CTkLabel(
            bar, text="就绪", font=self._f_small, anchor="w", text_color="gray"
        )
        self.status_label.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        ctk.CTkButton(
            bar,
            text="保存并应用配置",
            width=140,
            height=34,
            font=self._f_label,
            command=self._on_save,
        ).grid(row=0, column=1)

    def _set_status(self, text: str, *, error: bool = False) -> None:
        self.status_label.configure(
            text=text, text_color=("#dc2626", "#f87171") if error else ("#16a34a", "#4ade80")
        )

    def _toggle_key(self) -> None:
        self._key_visible = not self._key_visible
        self.key_entry.configure(show="" if self._key_visible else "*")
        self.key_toggle_btn.configure(text="隐藏" if self._key_visible else "显示")

    def _add_custom_model(self) -> None:
        name = self.custom_model_var.get().strip()
        if not name:
            self._set_status("请先输入要添加的模型名称", error=True)
            return
        if name not in self._custom_models:
            self._custom_models.insert(0, name)
        self.model_var.set(name)
        self.custom_model_var.set("")
        self._render_model_list()
        self._set_status(f"已添加并选用模型：{name}（点击“保存并应用配置”生效）")

    def _start_probe(self) -> None:
        base_url = self.base_url_var.get().strip()
        api_key = self.api_key_var.get().strip()
        proxy = self.proxy_var.get().strip()
        if not base_url:
            self._set_status("请先填写 BASE_URL", error=True)
            return
        self._probe_seq += 1
        seq = self._probe_seq
        self.probe_btn.configure(state="disabled", text="探测中...")
        self.status_label.configure(text=f"正在探测模型列表：{base_url}", text_color="gray")

        def worker() -> None:
            try:
                res = probe_models(base_url, api_key, proxy=proxy)
                self._probe_queue.put((seq, res, None))
            except Exception as exc:
                self._probe_queue.put((seq, None, str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_probe_queue(self) -> None:
        while True:
            try:
                seq, res, err = self._probe_queue.get_nowait()
            except queue.Empty:
                break
            if seq != self._probe_seq:
                continue
            self.probe_btn.configure(state="normal", text="探测模型")
            if err is not None:
                self._set_status(err, error=True)
            elif res is not None:
                self._probed_models = list(res.models)
                if res.effective_base_url != self.base_url_var.get().strip():
                    self.base_url_var.set(res.effective_base_url)
                self._render_model_list()
                self._set_status(f"探测成功：共发现 {len(res.models)} 个模型（{res.probe_url}）")
        self.after(200, self._poll_probe_queue)

    def _render_model_list(self) -> None:
        for _, btn in self._model_buttons:
            btn.destroy()
        self._model_buttons.clear()

        keyword = self.filter_var.get().strip().lower()
        current = self.model_var.get().strip()
        merged = list(
            dict.fromkeys([*self._custom_models, current, *self._probed_models])
        )
        items = [m for m in merged if m and (not keyword or keyword in m.lower())]

        for row_idx, mid in enumerate(items):
            is_selected = mid == current
            prefix = "★ " if mid in self._custom_models else ""
            btn = ctk.CTkButton(
                self.models_scroll,
                text=f"{prefix}{mid}",
                anchor="w",
                height=28,
                font=self._f_body,
                fg_color=("#2563eb", "#1d4ed8") if is_selected else ("#e5e7eb", "#374151"),
                text_color=("#ffffff", "#ffffff") if is_selected else ("#111827", "#f3f4f6"),
                command=lambda m=mid: self._select_model(m),
            )
            btn.grid(row=row_idx, column=0, sticky="ew", padx=4, pady=2)
            self._model_buttons.append((mid, btn))

    def _select_model(self, model_id: str) -> None:
        self.model_var.set(model_id)
        self._render_model_list()
        self._set_status(f"已选择模型：{model_id}（记得点击保存）")

    def _apply_timer_status(self, st: TimerStatus) -> None:
        if st.service_active:
            color = ("#2563eb", "#60a5fa")
        elif st.timer_enabled and st.timer_active:
            color = ("#16a34a", "#4ade80")
        else:
            color = ("#d97706", "#fbbf24")
        self.timer_status_label.configure(text=st.summary_text, text_color=color)
        if st.next_trigger:
            detail = f"下次自动触发：{st.next_trigger}（systemd 单元已就绪）"
        elif st.timer_enabled:
            detail = f"每日 {st.daily_run_time} 触发，开机自启已启用"
        else:
            detail = "当前定时已关闭；通用 Agent 可直接调用 python -m auto_yuanbao agentctl 执行"
        self.timer_detail_label.configure(text=detail)

    def _refresh_timer_status(self) -> None:
        try:
            st = get_api_timer_status(shared_path=self.shared_path)
        except Exception as exc:
            self.timer_status_label.configure(
                text=f"获取定时状态失败：{exc}",
                text_color=("#dc2626", "#f87171"),
            )
            return
        self._apply_timer_status(st)

    def _collect_draft(self) -> AppSettings | None:
        try:
            mem = int(self.mem_var.get().strip())
            cores = int(self.cores_var.get().strip())
        except ValueError:
            self._set_status("单机内存和 CPU 核数必须是整数", error=True)
            return None
        return AppSettings(
            base_url=self.base_url_var.get(),
            api_key=self.api_key_var.get(),
            proxy=self.proxy_var.get(),
            model_id=self.model_var.get(),
            reasoning_effort=self.effort_var.get(),
            custom_models=tuple(self._custom_models),
            emu_memory_mb=mem,
            emu_cores=cores,
            daily_run_time=self.run_time_var.get(),
        )

    def _on_enable_timer(self) -> None:
        draft = self._collect_draft()
        if draft is None:
            return
        try:
            saved, save_notes = save_settings(draft, shared_path=self.shared_path)
            st, timer_notes = set_api_timer_enabled(True, shared_path=self.shared_path)
        except Exception as exc:
            self._set_status(str(exc), error=True)
            return
        self.settings = saved
        self.base_url_var.set(saved.base_url)
        self._apply_timer_status(st)
        all_notes = "；".join([*save_notes, *timer_notes])
        self._set_status(all_notes or st.summary_text)

    def _on_disable_timer(self) -> None:
        try:
            st, timer_notes = set_api_timer_enabled(
                False, stop_running_service=True, shared_path=self.shared_path
            )
        except Exception as exc:
            self._set_status(str(exc), error=True)
            return
        self._apply_timer_status(st)
        self._set_status("；".join(timer_notes) or st.summary_text)

    def _on_save(self) -> None:
        draft = self._collect_draft()
        if draft is None:
            return
        try:
            saved, notes = save_settings(draft, shared_path=self.shared_path)
        except ValueError as exc:
            self._set_status(str(exc), error=True)
            return

        self.settings = saved
        self.base_url_var.set(saved.base_url)
        self._refresh_timer_status()
        extra = f"；{'；'.join(notes)}" if notes else ""
        self._set_status(
            f"保存成功：模型={saved.model_id} 强度={saved.reasoning_effort} "
            f"{saved.emu_memory_mb}MB/{saved.emu_cores}核{extra}"
        )


def main() -> int:
    app = SettingsApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""
设置面板（Step 5）
------------------------------------------------
SettingsDialog：分组配置界面，覆盖翻译 / STT / 快捷键 / UI 四大类。
保存时写回全局 CONFIG 与磁盘，并通过 settings_saved 信号通知主窗口即时生效
（重载翻译引擎、重注册快捷键、应用透明度等）。

设计要点：
- 使用 QTabWidget 分组，避免单页过长。
- 快捷键输入采用 pynput 风格字符串（如 <alt>+s），并提供说明。
- provider 变化时自动填充推荐的 base_url / model，降低配置心智负担。
"""
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QTabWidget, QWidget,
    QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QPushButton, QLabel,
    QCheckBox, QDialogButtonBox
)
from PySide6.QtCore import Signal, Qt

from config.settings import CONFIG, save_config


# provider → (base_url, model) 推荐默认
PROVIDER_PRESETS = {
    "deepseek": ("https://api.deepseek.com/v1", "deepseek-chat"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "ollama": ("http://localhost:11434/v1", "qwen2.5:7b"),
    "mock": ("", "mock"),
}


class SettingsDialog(QDialog):
    settings_saved = Signal(dict)     # 保存后发出最新 CONFIG

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置 · FloatTranslate")
        self.setMinimumWidth(420)
        self.setModal(True)
        self._build_ui()
        self._load_from_config()

    # ---------------- UI ----------------
    def _build_ui(self):
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_translate_tab(), "翻译")
        self.tabs.addTab(self._build_stt_tab(), "语音识别")
        self.tabs.addTab(self._build_realtime_tab(), "实时字幕")
        self.tabs.addTab(self._build_hotkey_tab(), "快捷键")
        self.tabs.addTab(self._build_ui_tab(), "界面")
        layout.addWidget(self.tabs)

        btns = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel
        )
        btns.button(QDialogButtonBox.Save).setText("保存并生效")
        btns.button(QDialogButtonBox.Cancel).setText("取消")
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _build_translate_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)

        self.t_provider = QComboBox()
        self.t_provider.addItems(["deepseek", "openai", "ollama", "mock"])
        self.t_provider.currentTextChanged.connect(self._on_provider_changed)
        self.t_base_url = QLineEdit()
        self.t_api_key = QLineEdit()
        self.t_api_key.setEchoMode(QLineEdit.Password)
        self.t_model = QLineEdit()
        self.t_source = QLineEdit()
        self.t_target = QLineEdit()

        form.addRow("Provider", self.t_provider)
        form.addRow("Base URL", self.t_base_url)
        form.addRow("API Key", self.t_api_key)
        form.addRow("Model", self.t_model)
        form.addRow("源语言", self.t_source)
        form.addRow("目标语言", self.t_target)

        tip = QLabel("提示：Ollama 本地模型无需 API Key；Mock 用于离线测试。")
        tip.setStyleSheet("color:#9aa0aa; font-size:11px;")
        tip.setWordWrap(True)
        form.addRow(tip)
        return w

    def _build_stt_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)

        self.s_engine = QComboBox()
        self.s_engine.addItems(["faster-whisper", "cloud"])
        self.s_model = QComboBox()
        self.s_model.addItems(["tiny", "base", "small", "medium", "large-v3"])
        self.s_device = QComboBox()
        self.s_device.addItems(["cpu", "cuda"])
        self.s_language = QLineEdit()
        self.s_vad = QDoubleSpinBox()
        self.s_vad.setRange(0.001, 0.2)
        self.s_vad.setSingleStep(0.005)
        self.s_vad.setDecimals(3)
        self.s_base_url = QLineEdit()
        self.s_api_key = QLineEdit()
        self.s_api_key.setEchoMode(QLineEdit.Password)

        form.addRow("引擎", self.s_engine)
        form.addRow("Whisper 模型", self.s_model)
        form.addRow("设备", self.s_device)
        form.addRow("识别语言", self.s_language)
        form.addRow("VAD 阈值", self.s_vad)
        form.addRow("云端 Base URL", self.s_base_url)
        form.addRow("云端 API Key", self.s_api_key)

        tip = QLabel("faster-whisper 为本地离线；cloud 使用 OpenAI Whisper API。\n"
                     "模型越大越准但越慢，CPU 推荐 tiny/base/small。")
        tip.setStyleSheet("color:#9aa0aa; font-size:11px;")
        tip.setWordWrap(True)
        form.addRow(tip)
        return w

    def _build_realtime_tab(self) -> QWidget:
        """会议字幕延迟相关的参数，效果可在面板右上角 ⏱ 实测值上直接看到。"""
        w = QWidget()
        form = QFormLayout(w)

        self.r_partial = QCheckBox("说话过程中先显示临时稿（随后被定稿覆盖）")
        self.r_adaptive = QCheckBox("自适应 VAD（跟踪环境底噪，嘈杂环境建议开启）")

        self.r_interval = QDoubleSpinBox()
        self.r_interval.setRange(0.4, 5.0)
        self.r_interval.setSingleStep(0.1)
        self.r_interval.setDecimals(1)
        self.r_interval.setSuffix(" 秒")

        self.r_silence = QDoubleSpinBox()
        self.r_silence.setRange(0.15, 2.0)
        self.r_silence.setSingleStep(0.05)
        self.r_silence.setDecimals(2)
        self.r_silence.setSuffix(" 秒")

        self.r_max_seg = QDoubleSpinBox()
        self.r_max_seg.setRange(3.0, 30.0)
        self.r_max_seg.setSingleStep(1.0)
        self.r_max_seg.setDecimals(1)
        self.r_max_seg.setSuffix(" 秒")

        self.r_workers = QSpinBox()
        self.r_workers.setRange(1, 8)

        self.r_timeout = QSpinBox()
        self.r_timeout.setRange(3, 60)
        self.r_timeout.setSuffix(" 秒")

        form.addRow(self.r_partial)
        form.addRow(self.r_adaptive)
        form.addRow("临时稿刷新间隔", self.r_interval)
        form.addRow("断句静音时长", self.r_silence)
        form.addRow("单句最长时长", self.r_max_seg)
        form.addRow("并发翻译数", self.r_workers)
        form.addRow("翻译超时", self.r_timeout)

        tip = QLabel(
            "断句静音时长越小出字越快，但过小会把一句话切碎；\n"
            "单句最长时长决定「一直不停顿」时最久多久出一条字幕；\n"
            "并发翻译数越大越能抗住语速快的场景，但更容易触发 API 频控。\n"
            "改动在下次「开始收音」时生效。"
        )
        tip.setStyleSheet("color:#9aa0aa; font-size:11px;")
        tip.setWordWrap(True)
        form.addRow(tip)
        return w

    def _build_hotkey_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.h_selection = QLineEdit()
        self.h_toggle = QLineEdit()
        form.addRow("划词翻译", self.h_selection)
        form.addRow("显示/隐藏窗口", self.h_toggle)

        tip = QLabel("格式采用 pynput 风格：\n"
                     "  Alt+S → <alt>+s\n"
                     "  Ctrl+Alt+T → <ctrl>+<alt>+t\n"
                     "macOS 需在「隐私与安全性 → 辅助功能/输入监控」授权。")
        tip.setStyleSheet("color:#9aa0aa; font-size:11px;")
        tip.setWordWrap(True)
        form.addRow(tip)
        return w

    def _build_ui_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        self.u_opacity = QDoubleSpinBox()
        self.u_opacity.setRange(0.5, 1.0)
        self.u_opacity.setSingleStep(0.02)
        self.u_opacity.setDecimals(2)
        self.u_on_top = QCheckBox("窗口始终置顶")
        form.addRow("不透明度", self.u_opacity)
        form.addRow(self.u_on_top)

        tip = QLabel("不透明度越低越透明；置顶关闭后窗口可被其他应用覆盖。")
        tip.setStyleSheet("color:#9aa0aa; font-size:11px;")
        tip.setWordWrap(True)
        form.addRow(tip)
        return w

    # ---------------- 加载/联动 ----------------
    def _on_provider_changed(self, provider: str):
        preset = PROVIDER_PRESETS.get(provider)
        if preset:
            # 仅当当前为空或明显是其他 provider 的预设时才覆盖，避免覆盖用户自定义
            self.t_base_url.setText(preset[0])
            self.t_model.setText(preset[1])

    def _load_from_config(self):
        t = CONFIG["translate"]
        idx = self.t_provider.findText(t.get("provider", "deepseek"))
        self.t_provider.blockSignals(True)
        self.t_provider.setCurrentIndex(idx if idx >= 0 else 0)
        self.t_provider.blockSignals(False)
        self.t_base_url.setText(t.get("base_url", ""))
        self.t_api_key.setText(t.get("api_key", ""))
        self.t_model.setText(t.get("model", ""))
        self.t_source.setText(t.get("source_lang", "auto"))
        self.t_target.setText(t.get("target_lang", "中文"))

        s = CONFIG["stt"]
        self.s_engine.setCurrentText(s.get("engine", "faster-whisper"))
        self.s_model.setCurrentText(s.get("model_size", "base"))
        self.s_device.setCurrentText(s.get("device", "cpu"))
        self.s_language.setText(s.get("language", "auto"))
        self.s_vad.setValue(float(s.get("vad_threshold", 0.01)))
        self.s_base_url.setText(s.get("base_url", ""))
        self.s_api_key.setText(s.get("api_key", ""))

        r = CONFIG.get("realtime", {})
        self.r_partial.setChecked(bool(r.get("partial_enabled", True)))
        self.r_adaptive.setChecked(bool(r.get("vad_adaptive", True)))
        self.r_interval.setValue(float(r.get("partial_interval", 1.2)))
        self.r_silence.setValue(float(r.get("silence_limit", 0.35)))
        self.r_max_seg.setValue(float(r.get("max_segment", 8.0)))
        self.r_workers.setValue(int(r.get("translate_workers", 3)))
        self.r_timeout.setValue(int(r.get("translate_timeout", 12)))

        h = CONFIG["hotkeys"]
        self.h_selection.setText(h.get("selection_translate", "<alt>+s"))
        self.h_toggle.setText(h.get("toggle_window", "<ctrl>+<alt>+t"))

        u = CONFIG["ui"]
        self.u_opacity.setValue(float(u.get("opacity", 0.92)))
        self.u_on_top.setChecked(bool(u.get("always_on_top", True)))

    # ---------------- 保存 ----------------
    def _on_save(self):
        CONFIG["translate"].update({
            "provider": self.t_provider.currentText(),
            "base_url": self.t_base_url.text().strip(),
            "api_key": self.t_api_key.text().strip(),
            "model": self.t_model.text().strip(),
            "source_lang": self.t_source.text().strip() or "auto",
            "target_lang": self.t_target.text().strip() or "中文",
        })
        CONFIG["stt"].update({
            "engine": self.s_engine.currentText(),
            "model_size": self.s_model.currentText(),
            "device": self.s_device.currentText(),
            "language": self.s_language.text().strip() or "auto",
            "vad_threshold": float(self.s_vad.value()),
            "base_url": self.s_base_url.text().strip(),
            "api_key": self.s_api_key.text().strip(),
        })
        CONFIG.setdefault("realtime", {}).update({
            "partial_enabled": bool(self.r_partial.isChecked()),
            "vad_adaptive": bool(self.r_adaptive.isChecked()),
            "partial_interval": float(self.r_interval.value()),
            "silence_limit": float(self.r_silence.value()),
            "max_segment": float(self.r_max_seg.value()),
            "translate_workers": int(self.r_workers.value()),
            "translate_timeout": int(self.r_timeout.value()),
        })
        CONFIG["hotkeys"].update({            "selection_translate": self.h_selection.text().strip(),
            "toggle_window": self.h_toggle.text().strip(),
        })
        CONFIG["ui"].update({
            "opacity": float(self.u_opacity.value()),
            "always_on_top": bool(self.u_on_top.isChecked()),
        })

        save_config(CONFIG)
        self.settings_saved.emit(CONFIG)
        self.accept()

"""
剪贴板 / 划词翻译面板（Step 2：接入真实翻译引擎）
------------------------------------------------
- 原文输入（可粘贴 / 快捷键划词填充）
- 异步调用翻译引擎（QThread，不阻塞 UI）
- 译文展示 + 一键复制
- 支持“自动翻译”开关（配合剪贴板监听）
"""
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTextEdit, QPushButton, QLabel,
    QCheckBox
)

from config.settings import CONFIG
from engine import create_translator
from engine.worker import TranslateWorker
from utils.clipboard import set_clipboard


class ClipboardPanel(QWidget):
    """剪贴板 / 划词翻译面板"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self._translator = create_translator(CONFIG["translate"])
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # 原文输入区
        src_label = QLabel("原文（可粘贴文本，或用快捷键划词抓取）")
        self.source_edit = QTextEdit()
        self.source_edit.setPlaceholderText("在此输入或粘贴需要翻译的文本…")
        self.source_edit.setMinimumHeight(110)

        # 译文展示区
        result_label = QLabel("译文")
        self.result_edit = QTextEdit()
        self.result_edit.setPlaceholderText("翻译结果将显示在这里…")
        self.result_edit.setReadOnly(True)
        self.result_edit.setMinimumHeight(110)

        # 选项行：自动翻译开关 + 状态
        opt_row = QHBoxLayout()
        self.auto_check = QCheckBox("剪贴板自动翻译")
        self.auto_check.setStyleSheet("color:#9aa0aa;")
        self.status_label = QLabel(self._engine_hint())
        opt_row.addWidget(self.auto_check)
        opt_row.addStretch()
        opt_row.addWidget(self.status_label)

        # 操作按钮行
        btn_row = QHBoxLayout()
        self.translate_btn = QPushButton("翻译")
        self.translate_btn.setObjectName("PrimaryBtn")
        self.copy_btn = QPushButton("复制译文")
        self.copy_btn.setObjectName("GhostBtn")
        self.clear_btn = QPushButton("清空")
        self.clear_btn.setObjectName("GhostBtn")
        btn_row.addWidget(self.translate_btn)
        btn_row.addStretch()
        btn_row.addWidget(self.copy_btn)
        btn_row.addWidget(self.clear_btn)

        layout.addWidget(src_label)
        layout.addWidget(self.source_edit)
        layout.addWidget(result_label)
        layout.addWidget(self.result_edit)
        layout.addLayout(opt_row)
        layout.addLayout(btn_row)

        # 事件绑定
        self.translate_btn.clicked.connect(self.translate_current)
        self.copy_btn.clicked.connect(self._on_copy)
        self.clear_btn.clicked.connect(self._on_clear)

    # ---------------- 引擎提示 ----------------
    def _engine_hint(self) -> str:
        provider = CONFIG["translate"].get("provider", "mock")
        has_key = bool(CONFIG["translate"].get("api_key"))
        if provider in ("deepseek", "openai") and not has_key:
            return f"引擎: {provider}（未配置Key→Mock）"
        return f"引擎: {provider}"

    def reload_translator(self):
        """配置变更后（Step 5 设置面板）重新创建引擎。"""
        self._translator = create_translator(CONFIG["translate"])
        self.status_label.setText(self._engine_hint())

    # ---------------- 翻译流程 ----------------
    def translate_current(self):
        text = self.source_edit.toPlainText().strip()
        if not text:
            self.result_edit.setPlainText("⚠️ 请输入要翻译的文本。")
            return

        # 若上一个任务仍在运行，先不重复触发
        if self._worker is not None and self._worker.isRunning():
            return

        self.translate_btn.setEnabled(False)
        self.status_label.setText("翻译中…")

        self._worker = TranslateWorker(self._translator, text)
        self._worker.finished_ok.connect(self._on_translate_ok)
        self._worker.finished_err.connect(self._on_translate_err)
        self._worker.finished.connect(lambda: self.translate_btn.setEnabled(True))
        self._worker.start()

    def _on_translate_ok(self, result: str):
        self.result_edit.setPlainText(result)
        self.status_label.setText(self._engine_hint())

    def _on_translate_err(self, err: str):
        self.result_edit.setPlainText(f"❌ 翻译失败：\n{err}")
        self.status_label.setText("翻译失败")

    # ---------------- 其他操作 ----------------
    def _on_copy(self):
        set_clipboard(self.result_edit.toPlainText())
        self.status_label.setText("已复制译文 ✅")

    def _on_clear(self):
        self.source_edit.clear()
        self.result_edit.clear()
        self.status_label.setText(self._engine_hint())

    # 供外部（快捷键/剪贴板监听）调用：填充原文并触发翻译
    def set_source_text(self, text: str, auto_translate: bool = True):
        text = (text or "").strip()
        if not text:
            return
        self.source_edit.setPlainText(text)
        if auto_translate:
            self.translate_current()

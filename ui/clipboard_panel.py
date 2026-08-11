"""
剪贴板 / 划词翻译面板（流式优化版）
------------------------------------------------
本版针对「粘贴数千字长文导致 UI 卡死」问题做了三点优化：

1. 长文本自动分块 + 流式输出：
   - TranslateWorker 内部用 TextSplitter 把长文按段落/句子切块，逐块提交；
   - 每收到一段增量译文（chunk_received），就以打字机方式追加到译文框，
     用户在开始翻译约 1 秒内即可看到内容滚动，彻底解决「视觉假死」。

2. 任务取消（Cancel）：
   - 再次点「翻译」或输入变化触发新任务前，会先 cancel 掉正在跑的旧任务，
     释放 API 连接，避免旧结果覆盖新结果、也避免资源浪费。

3. 输入防抖（Debounce）：
   - 勾选「输入实时翻译」后，停止输入 500ms 才会触发翻译，
     避免打字过程中频繁发起长文本请求。
"""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTextEdit, QPushButton, QLabel,
    QCheckBox
)

from config.settings import CONFIG
from engine import create_translator
from engine.worker import TranslateWorker
from utils.clipboard import set_clipboard

# 触发分块的字数阈值（与 worker 的 max_chars 对齐）
CHUNK_MAX_CHARS = 800
# 输入防抖时长（毫秒）
DEBOUNCE_MS = 500


class ClipboardPanel(QWidget):
    """剪贴板 / 划词翻译面板（流式）"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self._translator = create_translator(CONFIG["translate"])

        # 防抖定时器：输入停止 500ms 后才触发翻译
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(DEBOUNCE_MS)
        self._debounce.timeout.connect(self.translate_current)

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
        self.source_edit.textChanged.connect(self._on_text_changed)

        # 译文展示区
        result_label = QLabel("译文")
        self.result_edit = QTextEdit()
        self.result_edit.setPlaceholderText("翻译结果将显示在这里…")
        self.result_edit.setReadOnly(True)
        self.result_edit.setMinimumHeight(110)

        # 选项行：自动翻译开关 + 实时翻译 + 状态
        opt_row = QHBoxLayout()
        self.auto_check = QCheckBox("剪贴板自动翻译")
        self.auto_check.setStyleSheet("color:#9aa0aa;")
        self.live_check = QCheckBox("输入实时翻译")
        self.live_check.setStyleSheet("color:#9aa0aa;")
        self.status_label = QLabel(self._engine_hint())
        opt_row.addWidget(self.auto_check)
        opt_row.addWidget(self.live_check)
        opt_row.addStretch()
        opt_row.addWidget(self.status_label)

        # 操作按钮行
        btn_row = QHBoxLayout()
        self.translate_btn = QPushButton("翻译")
        self.translate_btn.setObjectName("PrimaryBtn")
        self.cancel_btn = QPushButton("停止")
        self.cancel_btn.setObjectName("GhostBtn")
        self.cancel_btn.setEnabled(False)
        self.copy_btn = QPushButton("复制译文")
        self.copy_btn.setObjectName("GhostBtn")
        self.clear_btn = QPushButton("清空")
        self.clear_btn.setObjectName("GhostBtn")
        btn_row.addWidget(self.translate_btn)
        btn_row.addWidget(self.cancel_btn)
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
        self.cancel_btn.clicked.connect(self._cancel_worker)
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
        """配置变更后（设置面板）重新创建引擎。"""
        self._translator = create_translator(CONFIG["translate"])
        self.status_label.setText(self._engine_hint())

    # ---------------- 输入防抖 ----------------
    def _on_text_changed(self):
        """输入变化时：仅在开启「实时翻译」时启动防抖定时器。"""
        if self.live_check.isChecked():
            self._debounce.start()  # 重置计时，停止输入 500ms 才触发

    # ---------------- 翻译流程（流式）----------------
    def translate_current(self):
        text = self.source_edit.toPlainText().strip()
        if not text:
            self.result_edit.clear()
            return

        # 关键：先取消正在进行的旧任务，释放资源，避免结果错乱
        self._cancel_worker(wait=True)

        self.translate_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.result_edit.clear()  # 清空以便打字机式追加
        self.status_label.setText("翻译中…")

        self._worker = TranslateWorker(
            self._translator, text, max_chars=CHUNK_MAX_CHARS
        )
        self._worker.chunk_received.connect(self._on_chunk)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_translate_ok)
        self._worker.finished_err.connect(self._on_translate_err)
        self._worker.cancelled.connect(self._on_cancelled)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()

    def _cancel_worker(self, wait: bool = False):
        """取消当前正在运行的翻译任务。"""
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            if wait:
                # 等待旧线程尽快退出（有超时，避免 UI 卡住）
                self._worker.wait(1500)

    def stop(self):
        """窗口关闭时调用：安全终止翻译线程，避免 QThread 未退出导致崩溃。"""
        self._debounce.stop()
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            if not self._worker.wait(2000):
                # 极端情况下（如网络长时间无响应）强制结束
                self._worker.terminate()
                self._worker.wait()


    # ---------------- 流式回调 ----------------
    def _on_chunk(self, delta: str):
        """收到一段增量译文 → 追加渲染（打字机效果），并保持滚动到底部。"""
        cursor = self.result_edit.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        cursor.insertText(delta)
        self.result_edit.setTextCursor(cursor)
        self.result_edit.ensureCursorVisible()

    def _on_progress(self, current: int, total: int):
        if total > 1:
            self.status_label.setText(f"翻译中… 第 {current}/{total} 段")
        else:
            self.status_label.setText("翻译中…")

    def _on_translate_ok(self, result: str):
        # 流式过程中已逐段渲染，这里只需修正最终文本（去除可能的多余空白）
        if result and result != self.result_edit.toPlainText():
            self.result_edit.setPlainText(result)
        self.status_label.setText(self._engine_hint())

    def _on_translate_err(self, err: str):
        self.result_edit.setPlainText(f"❌ 翻译失败：\n{err}")
        self.status_label.setText("翻译失败")

    def _on_cancelled(self):
        self.status_label.setText("已停止")

    def _on_worker_finished(self):
        self.translate_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)

    # ---------------- 其他操作 ----------------
    def _on_copy(self):
        set_clipboard(self.result_edit.toPlainText())
        self.status_label.setText("已复制译文 ✅")

    def _on_clear(self):
        self._cancel_worker()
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

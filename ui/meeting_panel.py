"""
会议收音与实时双语字幕面板（Step 4：STT + 翻译流水线 + 导出）
------------------------------------------------
- 控制：开始/停止收音、暂停/继续、清空
- 状态：录音状态文字 + 实时音量条
- 显示模式：双语对照 / 仅译文 / 仅原文（下拉切换）
- 实时双语字幕：原文 + 译文双行对齐，STT 出稿即显示，翻译异步回填
- 智能自动滚动：默认置底；用户上滑浏览历史时暂停置底，回到底部恢复
- 导出：Markdown / TXT / JSON（QFileDialog）+ 一键复制

音频识别在 AudioWorker(QThread)；翻译在 TranslationDispatcher(QThread)。
两条流水线均独立于 UI 线程，通过信号回传，不阻塞界面。
"""
import pyperclip
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QScrollArea, QFrame, QProgressBar, QComboBox, QFileDialog, QMessageBox
)
from PySide6.QtCore import Qt

from config.settings import CONFIG, save_config
from audio.worker import AudioWorker
from audio.pipeline import TranslationDispatcher
from utils import exporter


# 显示模式常量
MODE_BILINGUAL = "bilingual"
MODE_TRANS_ONLY = "translation"
MODE_ORIG_ONLY = "original"


class SubtitleItem(QFrame):
    """单条字幕（时间戳 + 原文 + 译文），支持按显示模式切换可见性。"""

    def __init__(self, timestamp: str, original: str, translated: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("SubtitleItem")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 8)
        layout.setSpacing(2)

        self.ts_label = QLabel(f"🕒 {timestamp}")
        self.ts_label.setStyleSheet("color:#5b9dff; font-size:11px;")

        self.orig_label = QLabel(original)
        self.orig_label.setWordWrap(True)
        self.orig_label.setStyleSheet("color:#e6e6e6; font-size:13px;")

        self.trans_label = QLabel(translated or "翻译中…")
        self.trans_label.setWordWrap(True)
        self.trans_label.setStyleSheet("color:#5bd6a0; font-size:13px; font-weight:500;")

        layout.addWidget(self.ts_label)
        layout.addWidget(self.orig_label)
        layout.addWidget(self.trans_label)

    def set_translation(self, text: str):
        self.trans_label.setText(text)
        self.trans_label.setStyleSheet("color:#5bd6a0; font-size:13px; font-weight:500;")

    def set_translation_failed(self, msg: str):
        self.trans_label.setText(f"⚠ 翻译失败")
        self.trans_label.setToolTip(msg)
        self.trans_label.setStyleSheet("color:#e06c75; font-size:12px;")

    def apply_mode(self, mode: str):
        if mode == MODE_ORIG_ONLY:
            self.orig_label.setVisible(True)
            self.trans_label.setVisible(False)
        elif mode == MODE_TRANS_ONLY:
            self.orig_label.setVisible(False)
            self.trans_label.setVisible(True)
        else:  # bilingual
            self.orig_label.setVisible(True)
            self.trans_label.setVisible(True)


class MeetingPanel(QWidget):
    """会议模式面板"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_recording = False
        self._worker = None
        self._dispatcher = None
        self._records = []            # [{id, time, ts, original, translation}]
        self._items = {}              # id -> SubtitleItem
        self._session_start = None
        self._session_end = None
        self._auto_scroll = True      # 智能自动置底开关
        self._display_mode = MODE_BILINGUAL
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # 顶部控制行
        top_row = QHBoxLayout()
        self.record_btn = QPushButton("● 开始收音")
        self.record_btn.setObjectName("RecordBtn")
        self.record_btn.setProperty("recording", False)
        self.pause_btn = QPushButton("⏸ 暂停")
        self.pause_btn.setObjectName("GhostBtn")
        self.pause_btn.setEnabled(False)
        self.status_label = QLabel("待机中")
        self.status_label.setStyleSheet("color:#9aa0aa; font-size:11px;")
        top_row.addWidget(self.record_btn)
        top_row.addWidget(self.pause_btn)
        top_row.addStretch()
        top_row.addWidget(self.status_label)

        # 显示模式 + 音量行
        opt_row = QHBoxLayout()
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("双语对照", MODE_BILINGUAL)
        self.mode_combo.addItem("仅译文", MODE_TRANS_ONLY)
        self.mode_combo.addItem("仅原文", MODE_ORIG_ONLY)
        self.mode_combo.setFixedHeight(24)
        self.level_bar = QProgressBar()
        self.level_bar.setRange(0, 100)
        self.level_bar.setValue(0)
        self.level_bar.setTextVisible(False)
        self.level_bar.setFixedHeight(8)
        opt_row.addWidget(QLabel("显示"))
        opt_row.addWidget(self.mode_combo)
        opt_row.addWidget(QLabel("🎚"))
        opt_row.addWidget(self.level_bar, 1)

        # 字幕滚动区
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.subtitle_container = QWidget()
        self.subtitle_layout = QVBoxLayout(self.subtitle_container)
        self.subtitle_layout.setAlignment(Qt.AlignTop)
        self.subtitle_layout.setSpacing(6)
        self.scroll_area.setWidget(self.subtitle_container)

        # 底部操作行
        bottom_row = QHBoxLayout()
        self.copy_btn = QPushButton("📋 复制全部")
        self.copy_btn.setObjectName("GhostBtn")
        self.export_btn = QPushButton("💾 导出纪要")
        self.export_btn.setObjectName("GhostBtn")
        self.clear_btn = QPushButton("🗑 清空")
        self.clear_btn.setObjectName("GhostBtn")
        bottom_row.addWidget(self.copy_btn)
        bottom_row.addWidget(self.export_btn)
        bottom_row.addStretch()
        bottom_row.addWidget(self.clear_btn)

        layout.addLayout(top_row)
        layout.addLayout(opt_row)
        layout.addWidget(self.scroll_area)
        layout.addLayout(bottom_row)

        # 事件绑定
        self.record_btn.clicked.connect(self._toggle_record)
        self.pause_btn.clicked.connect(self._toggle_pause)
        self.clear_btn.clicked.connect(self._clear_subtitles)
        self.export_btn.clicked.connect(self._on_export)
        self.copy_btn.clicked.connect(self._on_copy)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.scroll_area.verticalScrollBar().valueChanged.connect(self._on_scroll)

    # ---------------- 录音控制 ----------------
    def _toggle_record(self):
        if not self.is_recording:
            self._start_recording()
        else:
            self._stop_recording()

    def _start_recording(self):
        import time
        self.is_recording = True
        self._session_start = time.time()
        self._set_record_style(True)
        self.record_btn.setText("■ 停止收音")
        self.pause_btn.setEnabled(True)
        self.pause_btn.setText("⏸ 暂停")

        # 翻译流水线（后台线程，限流串行）
        self._dispatcher = TranslationDispatcher(CONFIG["translate"])
        self._dispatcher.translated.connect(self._on_translated)
        self._dispatcher.failed.connect(self._on_translate_failed)
        self._dispatcher.start()

        # 音频识别线程
        self._worker = AudioWorker(stt_cfg=CONFIG["stt"], source="mic")
        self._worker.transcript.connect(self._on_transcript)
        self._worker.level.connect(self._on_level)
        self._worker.status.connect(self.status_label.setText)
        self._worker.engine_ready.connect(
            lambda name: self.status_label.setText(f"引擎:{name}｜🎙 录音中…")
        )
        self._worker.start()

    def _stop_recording(self):
        import time
        self.is_recording = False
        self._session_end = time.time()
        self._set_record_style(False)
        self.record_btn.setText("● 开始收音")
        self.pause_btn.setEnabled(False)
        self.level_bar.setValue(0)
        if self._worker is not None:
            self._worker.stop()
            self._worker = None
        if self._dispatcher is not None:
            self._dispatcher.stop()
            self._dispatcher = None
        self.status_label.setText(f"已停止｜共 {len(self._records)} 条")

    def _toggle_pause(self):
        if self._worker is None:
            return
        if self._worker.paused:
            self._worker.resume()
            self.pause_btn.setText("⏸ 暂停")
        else:
            self._worker.pause()
            self.pause_btn.setText("▶ 继续")

    def _set_record_style(self, recording: bool):
        self.record_btn.setProperty("recording", recording)
        self.record_btn.style().unpolish(self.record_btn)
        self.record_btn.style().polish(self.record_btn)

    # ---------------- 信号回调 ----------------
    def _on_level(self, rms: float):
        val = min(100, int(rms * 800))
        self.level_bar.setValue(val)

    def _on_transcript(self, item: dict):
        """STT 出稿：先显示原文，再异步提交翻译。"""
        rid = item["id"]
        record = {
            "id": rid,
            "time": item["time"],
            "ts": item["ts"],
            "original": item["text"],
            "translation": "",
        }
        self._records.append(record)

        widget = SubtitleItem(item["time"], item["text"], "")
        widget.apply_mode(self._display_mode)
        self.subtitle_layout.addWidget(widget)
        self._items[rid] = widget
        self._maybe_autoscroll()

        # 异步翻译
        if self._dispatcher is not None:
            self._dispatcher.submit(rid, item["text"])

    def _on_translated(self, rid: int, translation: str):
        for r in self._records:
            if r["id"] == rid:
                r["translation"] = translation
                break
        item = self._items.get(rid)
        if item is not None:
            item.set_translation(translation)
            item.apply_mode(self._display_mode)
        self._maybe_autoscroll()

    def _on_translate_failed(self, rid: int, msg: str):
        item = self._items.get(rid)
        if item is not None:
            item.set_translation_failed(msg)

    # ---------------- 显示模式 ----------------
    def _on_mode_changed(self, _index: int):
        self._display_mode = self.mode_combo.currentData()
        for item in self._items.values():
            item.apply_mode(self._display_mode)

    # ---------------- 智能自动滚动 ----------------
    def _on_scroll(self, value: int):
        vbar = self.scroll_area.verticalScrollBar()
        # 距底部 <= 40px 视为“贴底”，恢复自动滚动；否则暂停
        self._auto_scroll = (vbar.maximum() - value) <= 40

    def _maybe_autoscroll(self):
        if not self._auto_scroll:
            return
        vbar = self.scroll_area.verticalScrollBar()
        vbar.setValue(vbar.maximum())

    # ---------------- 清空 ----------------
    def _clear_subtitles(self):
        while self.subtitle_layout.count():
            child = self.subtitle_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        self._records.clear()
        self._items.clear()
        self.status_label.setText("记录已清空")

    # ---------------- 复制 ----------------
    def _on_copy(self):
        if not self._records:
            self.status_label.setText("暂无记录")
            return
        text = exporter.to_clipboard_text(self._records, mode=self._display_mode)
        try:
            pyperclip.copy(text)
            self.status_label.setText(f"已复制 {len(self._records)} 条到剪贴板")
        except Exception as e:  # noqa: BLE001
            self.status_label.setText(f"复制失败: {e}")

    # ---------------- 导出 ----------------
    def _on_export(self):
        if not self._records:
            QMessageBox.information(self, "提示", "暂无会议记录可导出。")
            return
        path, selected = QFileDialog.getSaveFileName(
            self, "导出会议纪要", "会议纪要",
            "Markdown (*.md);;纯文本 (*.txt);;JSON (*.json)"
        )
        if not path:
            return
        # 依据选中的过滤器决定格式
        if "txt" in selected.lower():
            fmt = "txt"
        elif "json" in selected.lower():
            fmt = "json"
        else:
            fmt = "md"
        # 补全扩展名
        if not path.lower().endswith(f".{fmt}"):
            path = f"{path}.{fmt}"
        try:
            exporter.save_to_file(
                path, self._records, fmt=fmt, title="会议记录",
                start_ts=self._session_start, end_ts=self._session_end,
            )
            self.status_label.setText(f"已导出：{path}")
            QMessageBox.information(self, "导出成功", f"会议纪要已保存到：\n{path}")
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "导出失败", str(e))

    # ---------------- 关闭清理 ----------------
    def shutdown(self):
        if self._worker is not None:
            self._worker.stop()
            self._worker = None
        if self._dispatcher is not None:
            self._dispatcher.stop()
            self._dispatcher = None

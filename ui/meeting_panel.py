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
import time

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
    """单条字幕（时间戳 + 原文 + 译文），支持按显示模式切换可见性。

    渐进式字幕下同一行会被多次刷新：先是识别中的临时稿，句末再被定稿覆盖。
    临时态用暗色 + 斜体 + 尾部省略号标出，让「这行还会变」在视觉上可预期。
    """

    _ORIG_FINAL = "color:#e6e6e6; font-size:13px;"
    _ORIG_DRAFT = "color:#9aa0aa; font-size:13px; font-style:italic;"
    _TRANS_FINAL = "color:#5bd6a0; font-size:13px; font-weight:500;"
    _TRANS_DRAFT = "color:#3f8e6d; font-size:13px; font-style:italic;"
    _TRANS_WAIT = "color:#6b7280; font-size:12px; font-style:italic;"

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
        self.orig_label.setStyleSheet(self._ORIG_FINAL)

        self.trans_label = QLabel(translated or "翻译中…")
        self.trans_label.setWordWrap(True)
        self.trans_label.setStyleSheet(self._TRANS_WAIT if not translated
                                       else self._TRANS_FINAL)

        layout.addWidget(self.ts_label)
        layout.addWidget(self.orig_label)
        layout.addWidget(self.trans_label)

    def set_original(self, text: str, provisional: bool = False):
        self.orig_label.setText(f"{text} ···" if provisional else text)
        self.orig_label.setStyleSheet(self._ORIG_DRAFT if provisional
                                      else self._ORIG_FINAL)

    def set_translation(self, text: str, provisional: bool = False):
        self.trans_label.setText(f"{text} ···" if provisional else text)
        self.trans_label.setStyleSheet(self._TRANS_DRAFT if provisional
                                       else self._TRANS_FINAL)
        self.trans_label.setToolTip("")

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
        self._records = []            # [{id, time, ts, original, translation}] 保序供导出
        self._by_id = {}              # id -> record，避免每次回填线性扫描
        self._items = {}              # id -> SubtitleItem
        self._orig_rev = {}           # id -> 已应用的原文修订号
        self._final_rev = {}          # id -> 定稿原文所在的修订号
        self._trans_rev = {}          # id -> 已应用的译文修订号
        self._speech_end = {}         # id -> 该句语音结束时刻，用于统计延迟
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
        # 端到端延迟 HUD：说完一句 → 该句译文落地的实测耗时
        self.latency_label = QLabel("")
        self.latency_label.setStyleSheet("color:#5b9dff; font-size:11px;")
        self.latency_label.setToolTip("从说完一句话到该句译文显示出来的实测延迟")
        top_row.addWidget(self.record_btn)
        top_row.addWidget(self.pause_btn)
        top_row.addStretch()
        top_row.addWidget(self.latency_label)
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
        self.is_recording = True
        self._session_start = time.time()
        self._set_record_style(True)
        self.record_btn.setText("■ 停止收音")
        self.pause_btn.setEnabled(True)
        self.pause_btn.setText("⏸ 暂停")

        # 翻译流水线（后台线程，小并发 + 合并式限流）
        self._dispatcher = TranslationDispatcher(CONFIG["translate"],
                                                 CONFIG.get("realtime"))
        self._dispatcher.translated.connect(self._on_translated)
        self._dispatcher.failed.connect(self._on_translate_failed)
        self._dispatcher.start()

        # 音频采集 + 识别（内部再拆两条线程）
        self._worker = AudioWorker(
            stt_cfg=CONFIG["stt"], source="mic",
            vad_threshold=float(CONFIG["stt"].get("vad_threshold", 0.01)),
            realtime_cfg=CONFIG.get("realtime"),
        )
        self._worker.transcript.connect(self._on_transcript)
        self._worker.level.connect(self._on_level)
        self._worker.status.connect(self.status_label.setText)
        self._worker.engine_ready.connect(
            lambda name: self.status_label.setText(f"引擎:{name}｜🎙 录音中…")
        )
        self._worker.start()

    def _stop_recording(self):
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
        """
        STT 出稿：原文立刻上屏，再异步提交翻译。

        同一句会来多次（临时稿 → 定稿），`id` 相同则原地刷新那一行，
        不新增字幕。`rev` 用于丢弃乱序到达的旧结果。
        """
        rid = item["id"]
        rev = item.get("rev", 0)
        is_final = item.get("is_final", True)
        text = item["text"]

        if rev < self._orig_rev.get(rid, -1):
            return                       # 过期结果，已有更新的原文
        self._orig_rev[rid] = rev
        if is_final:
            self._final_rev[rid] = rev
        if item.get("speech_end_ts"):
            self._speech_end[rid] = item["speech_end_ts"]

        record = self._by_id.get(rid)
        if record is None:
            record = {
                "id": rid,
                "time": item["time"],
                "ts": item["ts"],
                "original": text,
                "translation": "",
            }
            self._records.append(record)
            self._by_id[rid] = record

            widget = SubtitleItem(item["time"], text, "")
            widget.set_original(text, provisional=not is_final)
            widget.apply_mode(self._display_mode)
            self.subtitle_layout.addWidget(widget)
            self._items[rid] = widget
        else:
            record["original"] = text
            widget = self._items.get(rid)
            if widget is not None:
                widget.set_original(text, provisional=not is_final)

        self._maybe_autoscroll()

        # 异步翻译
        if self._dispatcher is not None:
            self._dispatcher.submit(rid, text, rev, is_final)

    def _on_translated(self, rid: int, translation: str, rev: int):
        # 并发池的结果可能乱序到达，只接受不比已应用版本更旧的
        if rev < self._trans_rev.get(rid, -1):
            return
        self._trans_rev[rid] = rev
        # 只有「由定稿原文译出的那一版」才是最终态。不能拿 rev 和最新原文
        # 修订号比大小——临时译文先于下一次刷新到达时会被误判成定稿。
        provisional = rev != self._final_rev.get(rid)

        record = self._by_id.get(rid)
        if record is not None:
            record["translation"] = translation
        item = self._items.get(rid)
        if item is not None:
            item.set_translation(translation, provisional=provisional)
            item.apply_mode(self._display_mode)

        if not provisional:
            self._report_latency(rid)
        self._maybe_autoscroll()

    def _report_latency(self, rid: int):
        """把「说完 → 译文上屏」的实测耗时显示出来，用于验证优化是否生效。"""
        end_ts = self._speech_end.pop(rid, None)
        if not end_ts:
            return
        self.latency_label.setText(f"⏱ {time.time() - end_ts:.1f}s")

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
        self._by_id.clear()
        self._items.clear()
        self._orig_rev.clear()
        self._final_rev.clear()
        self._trans_rev.clear()
        self._speech_end.clear()
        self.latency_label.setText("")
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

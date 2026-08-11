"""
音频处理工作线程
------------------------------------------------
把「采集 + 切分」与「语音识别」拆成两条独立线程：

    AudioWorker(QThread)   读音频块 → StreamSegmenter 切分 → 投入 seg_queue
    _SttWorker(QThread)    消费 seg_queue → 转写 → transcript 信号

拆开的原因：转写一段音频要几百毫秒，若与采集同处一个循环（旧实现），
这段时间里既不读音频也不做 VAD，下一句无法开始组装，延迟会逐句累积。

_SttWorker 还负责「丢弃过期临时稿」：同一句若队列里已有更新的修订，
旧的直接扔掉。这是积压不会滚雪球的关键——宁可少显示一次中间态，
也不能让字幕越落越远。定稿永不丢弃。

信号：
- transcript(dict)    : 一条识别结果，见 _emit_transcript 的字段说明
- level(float)        : 实时音量 RMS（0~1），供 UI 波形/分贝显示
- status(str)         : 状态文本（如 "录音中" / "识别中…" / 错误信息）
- engine_ready(str)   : STT 引擎就绪，回传引擎名称
"""
import queue
import time
from datetime import datetime

from PySide6.QtCore import QThread, Signal

from audio.recorder import (
    AdaptiveVAD, AudioRecorder, SimpleVAD, StreamSegmenter,
)
from audio.stt_engine import create_stt_engine


class _SttWorker(QThread):
    """消费切分结果并转写。由 AudioWorker 持有，不对外暴露。"""

    transcript = Signal(dict)
    status = Signal(str)
    engine_ready = Signal(str)

    def __init__(self, stt_cfg: dict, seg_queue: "queue.Queue", parent=None):
        super().__init__(parent)
        self._stt_cfg = stt_cfg
        self._queue = seg_queue
        self._running = False
        self._stt = None
        self.ready = False

    def run(self):
        self._running = True
        self.status.emit("正在加载语音识别引擎…")
        try:
            self._stt = create_stt_engine(self._stt_cfg)
        except Exception as e:  # noqa: BLE001
            self.status.emit(f"STT 初始化失败: {e}")
            return
        self.ready = True
        self.engine_ready.emit(self._stt.name)

        while self._running:
            try:
                event = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if event is None:          # 毒丸，退出
                break
            event = self._take_freshest(event)
            self._transcribe(event)

    def _take_freshest(self, event):
        """
        排空队列，只保留最新状态：同一句的旧临时稿直接丢弃。
        队列里的定稿必须保留——它们是不同句子的最终结果，丢了就永久缺行。
        """
        pending = []
        while True:
            try:
                nxt = self._queue.get_nowait()
            except queue.Empty:
                break
            if nxt is None:
                self._running = False
                break
            pending.append(nxt)

        if not pending:
            return event

        # 把「除最后一个之外的临时稿」丢掉，其余按序放回
        keep = [e for e in pending[:-1] if e.is_final] + [pending[-1]]
        if event.is_final:
            keep.insert(0, event)
        for e in keep[1:]:
            self._queue.put(e)
        return keep[0]

    def _transcribe(self, event):
        if not event.is_final:
            self.status.emit("📝 识别中…")
        try:
            text = self._stt.transcribe(event.pcm, fast=not event.is_final)
        except Exception as e:  # noqa: BLE001
            self.status.emit(f"识别出错: {e}")
            return

        if text and text.strip():
            self._emit_transcript(event, text.strip())
        self.status.emit("🎙 录音中…")

    def _emit_transcript(self, event, text: str):
        now = time.time()
        self.transcript.emit({
            "id": event.utt_id,        # 一条字幕；临时稿与定稿共用
            "rev": event.rev,          # 修订号，全局单调，用于丢弃过期结果
            "is_final": event.is_final,
            "time": datetime.fromtimestamp(now).strftime("%H:%M:%S"),
            "ts": now,
            "speech_end_ts": event.speech_end_ts,   # 供 UI 统计端到端延迟
            "text": text,
        })

    def stop(self):
        self._running = False
        self._queue.put(None)
        self.wait(5000)


class AudioWorker(QThread):
    """采集 + 切分线程，同时作为面板与整条流水线之间的唯一门面。"""

    transcript = Signal(dict)
    level = Signal(float)
    status = Signal(str)
    engine_ready = Signal(str)

    def __init__(self, stt_cfg: dict, source: str = "mic",
                 vad_threshold: float = 0.01, realtime_cfg: dict = None,
                 parent=None):
        super().__init__(parent)
        self._stt_cfg = stt_cfg
        self._source = source
        self._vad_threshold = vad_threshold
        self._rt = realtime_cfg or {}
        self._running = False
        self._paused = False
        self._recorder = None
        self._seg_queue: "queue.Queue" = queue.Queue()
        self._stt_worker = _SttWorker(stt_cfg, self._seg_queue)
        # 直接转发子线程信号，面板只需连 AudioWorker
        self._stt_worker.transcript.connect(self.transcript)
        self._stt_worker.status.connect(self.status)
        self._stt_worker.engine_ready.connect(self.engine_ready)

    def _make_segmenter(self) -> StreamSegmenter:
        rt = self._rt
        vad = (AdaptiveVAD(self._vad_threshold) if rt.get("vad_adaptive", True)
               else SimpleVAD(self._vad_threshold))
        return StreamSegmenter(
            vad=vad,
            silence_limit=float(rt.get("silence_limit", 0.35)),
            max_segment=float(rt.get("max_segment", 8.0)),
            partial_interval=float(rt.get("partial_interval", 1.2)),
            preroll=float(rt.get("preroll", 0.25)),
            emit_partials=bool(rt.get("partial_enabled", True)),
        )

    # ---------------- 线程主循环 ----------------
    def run(self):
        self._running = True

        # STT 在自己的线程里加载模型，采集可以先跑起来
        self._stt_worker.start()

        self._recorder = AudioRecorder(source=self._source)
        if not self._recorder.start():
            self.status.emit("❌ 无法启动录音设备（检查麦克风权限/驱动）")
            return

        segmenter = self._make_segmenter()

        while self._running:
            if self._paused:
                self.msleep(50)
                continue

            block = self._recorder.read_block(timeout=0.3)
            if block is None:
                continue

            self.level.emit(self._recorder.last_rms)

            event = segmenter.add_block(block)
            if event is not None:
                self._enqueue(event)

        residual = segmenter.force_flush()
        if residual is not None:
            self._enqueue(residual)

        self._recorder.stop()
        self.status.emit("⏹ 已停止")

    def _enqueue(self, event):
        # 记录「这段语音结束的真实时刻」，UI 据此算端到端延迟
        event.speech_end_ts = time.time()
        self._seg_queue.put(event)

    # ---------------- 控制 ----------------
    def pause(self):
        self._paused = True
        self.status.emit("⏸ 已暂停")

    def resume(self):
        self._paused = False
        self.status.emit("🎙 录音中…")

    @property
    def paused(self) -> bool:
        return self._paused

    def stop(self):
        """请求停止并等待两条线程退出。"""
        self._running = False
        self.wait(3000)
        self._stt_worker.stop()

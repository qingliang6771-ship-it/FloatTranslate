"""
音频处理工作线程
------------------------------------------------
AudioWorker(QThread)：在子线程中串联「录音 → VAD 分段 → STT 识别」全流程，
通过 Qt 信号把结果安全地发回 UI 主线程。

信号：
- transcript(dict)    : 一条识别结果 {"time": "HH:MM:SS", "ts": epoch, "text": str}
- level(float)        : 实时音量 RMS（0~1），供 UI 波形/分贝显示
- status(str)         : 状态文本（如 "录音中" / "识别中…" / 错误信息）
- engine_ready(str)   : STT 引擎就绪，回传引擎名称
"""
import time
from datetime import datetime

from PySide6.QtCore import QThread, Signal

from audio.recorder import AudioRecorder, SegmentAssembler, SimpleVAD
from audio.stt_engine import create_stt_engine


class AudioWorker(QThread):
    transcript = Signal(dict)
    level = Signal(float)
    status = Signal(str)
    engine_ready = Signal(str)

    def __init__(self, stt_cfg: dict, source: str = "mic",
                 vad_threshold: float = 0.01, parent=None):
        super().__init__(parent)
        self._stt_cfg = stt_cfg
        self._source = source
        self._vad_threshold = vad_threshold
        self._running = False
        self._paused = False
        self._recorder = None
        self._stt = None
        self._seq = 0          # transcript 自增序号，供翻译回填

    # ---------------- 线程主循环 ----------------
    def run(self):
        self._running = True

        # 1) 初始化 STT 引擎（可能耗时：加载本地模型）
        self.status.emit("正在加载语音识别引擎…")
        try:
            self._stt = create_stt_engine(self._stt_cfg)
        except Exception as e:  # noqa: BLE001
            self.status.emit(f"STT 初始化失败: {e}")
            return
        self.engine_ready.emit(self._stt.name)

        # 2) 启动录音
        self._recorder = AudioRecorder(source=self._source)
        if not self._recorder.start():
            self.status.emit("❌ 无法启动录音设备（检查麦克风权限/驱动）")
            return

        assembler = SegmentAssembler(vad=SimpleVAD(self._vad_threshold))
        self.status.emit("🎙 录音中…")

        # 3) 主循环：取块 → VAD 分段 → 出段则 STT
        while self._running:
            if self._paused:
                self.msleep(50)
                continue

            block = self._recorder.read_block(timeout=0.3)
            if block is None:
                continue

            # 实时音量反馈
            self.level.emit(self._recorder.last_rms)

            segment = assembler.add_block(block)
            if segment is not None:
                self._handle_segment(segment)

        # 4) 收尾：处理残余语音段
        residual = assembler.force_flush()
        if residual is not None:
            self._handle_segment(residual)

        self._recorder.stop()
        self.status.emit("⏹ 已停止")

    def _handle_segment(self, segment):
        self.status.emit("📝 识别中…")
        try:
            text = self._stt.transcribe(segment)
        except Exception as e:  # noqa: BLE001
            self.status.emit(f"识别出错: {e}")
            return

        if text and text.strip():
            now = time.time()
            self._seq += 1
            self.transcript.emit({
                "id": self._seq,
                "time": datetime.fromtimestamp(now).strftime("%H:%M:%S"),
                "ts": now,
                "text": text.strip(),
            })
        self.status.emit("🎙 录音中…")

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
        """请求停止并等待线程退出。"""
        self._running = False
        self.wait(3000)

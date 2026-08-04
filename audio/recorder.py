"""
音频采集模块
------------------------------------------------
- AudioRecorder：基于 sounddevice 的后台音频流采集，
  以 float32 单声道 PCM 持续写入线程安全队列。
- SimpleVAD：基于能量(RMS)的简单语音活动检测，
  用于把连续音频切分成「语音段」，静音期不触发 STT，节省算力。
- SegmentAssembler：结合 VAD，将音频块累积成完整语音段，
  当检测到足够长的静音时输出一段完整 PCM 供 STT 识别。

设计目标：即使未安装 sounddevice 也能 import（内部延迟导入），
方便在无音频设备的环境下做逻辑测试。
"""
import queue
import time
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

SAMPLE_RATE = 16000       # Whisper 要求 16kHz
CHANNELS = 1
BLOCK_DURATION = 0.03     # 每个采集块时长（秒）→ 30ms
BLOCK_SIZE = int(SAMPLE_RATE * BLOCK_DURATION)


# ======================================================
# 简单 VAD（能量法）
# ======================================================
class SimpleVAD:
    """
    基于 RMS 能量的语音活动检测。
    :param threshold: 判定为语音的 RMS 阈值（float32，典型 0.005~0.02）
    """

    def __init__(self, threshold: float = 0.01):
        self.threshold = threshold

    @staticmethod
    def rms(block: np.ndarray) -> float:
        if block.size == 0:
            return 0.0
        return float(np.sqrt(np.mean(np.square(block, dtype=np.float64))))

    def is_speech(self, block: np.ndarray) -> bool:
        return self.rms(block) >= self.threshold


# ======================================================
# 语音段组装：VAD 分段
# ======================================================
@dataclass
class SegmentAssembler:
    """
    将连续音频块累积成语音段。
    - 检测到语音 → 进入录制状态，持续累积
    - 连续静音超过 silence_limit 秒 → 结束当前段并输出
    - 单段超过 max_segment 秒 → 强制切段（防止长语音无限累积）
    """
    vad: SimpleVAD = field(default_factory=SimpleVAD)
    silence_limit: float = 0.7      # 结束一段所需的静音时长（秒）
    min_segment: float = 0.4        # 有效语音段最短时长（秒），过短丢弃
    max_segment: float = 15.0       # 单段最长时长（秒）

    _buffer: list = field(default_factory=list, init=False)
    _in_speech: bool = field(default=False, init=False)
    _silence_dur: float = field(default=0.0, init=False)
    _speech_dur: float = field(default=0.0, init=False)

    def add_block(self, block: np.ndarray) -> Optional[np.ndarray]:
        """
        输入一个音频块，若刚好构成完整语音段则返回该段 PCM，否则返回 None。
        """
        dur = len(block) / SAMPLE_RATE
        speech = self.vad.is_speech(block)

        if speech:
            self._in_speech = True
            self._silence_dur = 0.0
            self._buffer.append(block)
            self._speech_dur += dur
            # 超长强制切段
            if self._speech_dur >= self.max_segment:
                return self._flush()
            return None

        # 静音块
        if self._in_speech:
            self._buffer.append(block)          # 保留尾部静音，便于识别完整词
            self._silence_dur += dur
            if self._silence_dur >= self.silence_limit:
                return self._flush()
        return None

    def _flush(self) -> Optional[np.ndarray]:
        if not self._buffer:
            self._reset()
            return None
        segment = np.concatenate(self._buffer)
        seg_dur = len(segment) / SAMPLE_RATE
        self._reset()
        if seg_dur < self.min_segment:
            return None                          # 太短，视为噪声丢弃
        return segment

    def force_flush(self) -> Optional[np.ndarray]:
        """外部主动结束（如暂停录音）时调用，输出残余段。"""
        return self._flush()

    def _reset(self):
        self._buffer = []
        self._in_speech = False
        self._silence_dur = 0.0
        self._speech_dur = 0.0


# ======================================================
# 音频采集器
# ======================================================
class AudioRecorder:
    """
    后台音频采集器。start() 后持续把音频块放入 self.audio_queue。
    :param source: 'mic' 麦克风（默认）；'system' 预留系统内录接口
    :param device: sounddevice 设备索引/名称，None 为默认设备
    """

    def __init__(self, source: str = "mic", device=None,
                 samplerate: int = SAMPLE_RATE):
        self.source = source
        self.device = device
        self.samplerate = samplerate
        self.audio_queue: "queue.Queue[np.ndarray]" = queue.Queue()
        self._stream = None
        self._running = False
        self.last_rms = 0.0        # 供 UI 显示分贝/波形

    # -------- sounddevice 回调 --------
    def _callback(self, indata, frames, time_info, status):  # noqa: ARG002
        if status:
            print(f"[AudioRecorder] 状态: {status}")
        block = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
        self.last_rms = SimpleVAD.rms(block)
        self.audio_queue.put(block)

    def start(self) -> bool:
        """启动采集流，返回是否成功。"""
        if self._running:
            return True
        try:
            import sounddevice as sd
        except Exception as e:  # noqa: BLE001
            print(f"[AudioRecorder] sounddevice 不可用: {e}")
            return False

        if self.source == "system":
            # 系统内录接口预留：
            # macOS 需 BlackHole / Soundflower 等虚拟声卡，
            # Windows 可用 WASAPI loopback。此处仍走默认输入设备。
            print("[AudioRecorder] 系统内录需虚拟声卡支持，当前回退到默认输入设备。")

        try:
            self._stream = sd.InputStream(
                samplerate=self.samplerate,
                channels=CHANNELS,
                blocksize=BLOCK_SIZE,
                dtype="float32",
                device=self.device,
                callback=self._callback,
            )
            self._stream.start()
            self._running = True
            print(f"[AudioRecorder] 采集已启动 (source={self.source}, sr={self.samplerate})")
            return True
        except Exception as e:  # noqa: BLE001
            print(f"[AudioRecorder] 启动失败: {e}")
            return False

    def stop(self):
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None

    @property
    def running(self) -> bool:
        return self._running

    def read_block(self, timeout: float = 0.5) -> Optional[np.ndarray]:
        """从队列取一个音频块，超时返回 None。"""
        try:
            return self.audio_queue.get(timeout=timeout)
        except queue.Empty:
            return None

    @staticmethod
    def list_devices():
        """列出可用音频设备（调试用）。"""
        try:
            import sounddevice as sd
            return sd.query_devices()
        except Exception as e:  # noqa: BLE001
            return f"无法查询设备: {e}"

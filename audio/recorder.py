"""
音频采集模块
------------------------------------------------
- AudioRecorder：基于 sounddevice 的后台音频流采集，
  以 float32 单声道 PCM 持续写入线程安全队列。
- SimpleVAD：基于能量(RMS)的简单语音活动检测，
  用于把连续音频切分成「语音段」，静音期不触发 STT，节省算力。
- AdaptiveVAD：在 SimpleVAD 之上跟踪环境底噪，阈值随噪声基底浮动 + 双阈值迟滞。
- SegmentAssembler：结合 VAD，将音频块累积成完整语音段，
  当检测到足够长的静音时输出一段完整 PCM 供 STT 识别。
- StreamSegmenter：渐进式切分器，说话过程中周期性产出「临时稿」快照，
  句末产出「定稿」，是实时字幕低延迟的关键。

设计目标：即使未安装 sounddevice 也能 import（内部延迟导入），
方便在无音频设备的环境下做逻辑测试。
"""
import queue
from collections import deque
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
# 自适应 VAD（跟踪环境底噪）
# ======================================================
class AdaptiveVAD(SimpleVAD):
    """
    固定阈值 VAD 在会议室里几乎必然失效：底噪长期高于 0.01，
    静音永远判不出来，切段只能靠 max_segment 硬切 → 首条字幕要等十几秒。

    本实现持续估计噪声基底，阈值随之浮动；并用双阈值迟滞
    （进入语音的门槛高于退出语音的门槛）避免在边界上反复抖动。

    底噪估计用「快降慢升」：低于当前基底时迅速跟下去（房间安静了立刻响应），
    高于时极缓慢爬升（时间常数约 15s）。注意不能只用「判为静音」的块来更新
    —— 底噪一旦高过阈值就会被判成语音，基底永远学不到，形成自锁。

    :param threshold:  绝对下限，噪声极低时兜底（等价于 SimpleVAD 的阈值）
    :param noise_mult: 判定为语音所需的「高于底噪」倍数
    :param release:    退出语音的门槛相对进入门槛的比例（迟滞）
    """

    _ATTACK = 0.002      # 基底上升速率（慢）
    _DECAY = 0.35        # 基底下降速率（快）

    def __init__(self, threshold: float = 0.01, noise_mult: float = 2.5,
                 release: float = 0.6):
        super().__init__(threshold)
        self.noise_mult = noise_mult
        self.release = release
        self._noise_floor: Optional[float] = None
        self._active = False

    @property
    def noise_floor(self) -> float:
        return self.threshold / self.noise_mult if self._noise_floor is None \
            else self._noise_floor

    @property
    def enter_threshold(self) -> float:
        return max(self.threshold, self.noise_floor * self.noise_mult)

    def is_speech(self, block: np.ndarray) -> bool:
        level = self.rms(block)

        if self._noise_floor is None:
            self._noise_floor = level        # 首块直接作为初值，省去冷启动
        elif level < self._noise_floor:
            self._noise_floor += self._DECAY * (level - self._noise_floor)
        else:
            self._noise_floor += self._ATTACK * (level - self._noise_floor)

        enter = self.enter_threshold
        # 迟滞：已在语音中时用更低的门槛，避免句中气口被误判为静音
        limit = enter * self.release if self._active else enter
        self._active = level >= limit
        return self._active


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
        # 按纯语音时长判断，不含尾部静音：段里最多带 silence_limit(0.7s) 的静音，
        # 用总长比会让 min_segment 形同虚设，一次咳嗽也能凑够长度送去识别
        speech_dur = self._speech_dur
        self._reset()
        if speech_dur < self.min_segment:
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
# 渐进式切分：说话中出临时稿，句末出定稿
# ======================================================
@dataclass
class SegmentEvent:
    """一次切分产物。

    :param utt_id:   一条字幕的编号；同一句的临时稿与定稿共用同一个 id
    :param rev:      该字幕的第几次修订，全链路单调递增，用于丢弃过期结果
    :param pcm:      从句子起点到当前时刻的完整 PCM（临时稿是前缀，非增量）
    :param is_final: True 表示本句已结束，后续不会再有更新
    :param speech_end_ts: 这段语音结束的真实时刻（由采集线程投递时打上），
                          用于统计「说完到看见译文」的端到端延迟
    """
    utt_id: int
    rev: int
    pcm: np.ndarray
    is_final: bool
    speech_end_ts: float = 0.0

    @property
    def duration(self) -> float:
        return len(self.pcm) / SAMPLE_RATE


@dataclass
class StreamSegmenter:
    """
    把连续音频切成「同一句的一串临时稿 + 一个定稿」。

    与 SegmentAssembler 的差别：后者只在句末吐一次，说话人不停顿时最长要等
    max_segment 秒；本类在说话过程中每 partial_interval 秒就吐一次前缀快照，
    让原文与译文能提前显示、随后被定稿覆盖修正。

    - preroll     ：语音起始前保留一小段音频，避免首字被 VAD 削掉
    - max_segment ：单句上限，超出则强制断句（在尾部找最安静处下刀，减少切词）
    """
    vad: SimpleVAD = field(default_factory=SimpleVAD)
    silence_limit: float = 0.35     # 结束一句所需的静音时长（秒）
    min_segment: float = 0.3        # 有效语音段最短时长（秒），过短丢弃
    max_segment: float = 8.0        # 单句最长时长（秒），超出强制断句
    partial_interval: float = 1.2   # 每累积多少秒语音产出一次临时稿
    preroll: float = 0.25           # 语音起点前额外保留的音频（秒）
    emit_partials: bool = True      # 关掉后退化为「只出定稿」

    _buffer: list = field(default_factory=list, init=False)
    _preroll_buf: "deque" = field(default=None, init=False)
    _in_speech: bool = field(default=False, init=False)
    _silence_dur: float = field(default=0.0, init=False)
    _speech_dur: float = field(default=0.0, init=False)
    _since_partial: float = field(default=0.0, init=False)
    _utt_id: int = field(default=0, init=False)
    _rev: int = field(default=0, init=False)

    def __post_init__(self):
        n = max(1, int(round(self.preroll / BLOCK_DURATION)))
        self._preroll_buf = deque(maxlen=n)

    # ---------------- 主入口 ----------------
    def add_block(self, block: np.ndarray) -> Optional[SegmentEvent]:
        """喂入一个音频块，产出临时稿/定稿则返回 SegmentEvent，否则返回 None。"""
        dur = len(block) / SAMPLE_RATE
        speech = self.vad.is_speech(block)

        if speech:
            if not self._in_speech:
                # 句子起点：把之前缓存的静音块补到前面，保住首字
                self._buffer.extend(self._preroll_buf)
                self._preroll_buf.clear()
                self._in_speech = True
            self._silence_dur = 0.0
            self._buffer.append(block)
            self._speech_dur += dur
            self._since_partial += dur

            if self._speech_dur >= self.max_segment:
                return self._force_cut()
            if self.emit_partials and self._since_partial >= self.partial_interval:
                self._since_partial = 0.0
                return self._make_partial()
            return None

        # 静音块
        if not self._in_speech:
            self._preroll_buf.append(block)
            return None

        self._buffer.append(block)          # 保留尾部静音，便于识别完整词
        self._silence_dur += dur
        if self._silence_dur >= self.silence_limit:
            return self._finalize()
        return None

    def force_flush(self) -> Optional[SegmentEvent]:
        """外部主动结束（停止收音/暂停）时调用，输出残余段作为定稿。"""
        return self._finalize()

    # ---------------- 产出 ----------------
    def _make_partial(self) -> Optional[SegmentEvent]:
        if not self._buffer:
            return None
        pcm = np.concatenate(self._buffer)
        if self._speech_dur < self.min_segment:   # 只看纯语音，preroll 不算数
            return None
        self._rev += 1
        return SegmentEvent(self._utt_id, self._rev, pcm, is_final=False)

    def _finalize(self) -> Optional[SegmentEvent]:
        if not self._buffer:
            self._reset(new_utterance=True)
            return None
        pcm = np.concatenate(self._buffer)
        # 同上：preroll 与尾部静音都不计入「这句有多长」
        speech_dur = self._speech_dur
        self._reset(new_utterance=True)
        if speech_dur < self.min_segment:
            return None                      # 太短，视为噪声丢弃
        self._rev += 1
        return SegmentEvent(self._utt_id - 1, self._rev, pcm, is_final=True)

    def _force_cut(self) -> Optional[SegmentEvent]:
        """
        超长强制断句。直接在当前位置切会把词劈成两半，所以在尾部 1 秒内
        挑 RMS 最低的块作为切点，把它之后的音频留给下一句。
        """
        tail = max(1, int(round(1.0 / BLOCK_DURATION)))
        window_start = max(1, len(self._buffer) - tail)
        levels = [SimpleVAD.rms(b) for b in self._buffer[window_start:]]
        cut = window_start + (int(np.argmin(levels)) + 1 if levels else 0)
        cut = min(max(cut, 1), len(self._buffer))

        head, rest = self._buffer[:cut], self._buffer[cut:]
        pcm = np.concatenate(head)

        # 保持 _in_speech：连续讲话应继续吐出下一句，而不是等新的语音起点
        self._buffer = rest
        self._speech_dur = sum(len(b) for b in rest) / SAMPLE_RATE
        self._silence_dur = 0.0
        self._since_partial = 0.0
        self._utt_id += 1
        self._rev += 1
        return SegmentEvent(self._utt_id - 1, self._rev, pcm, is_final=True)

    def _reset(self, new_utterance: bool):
        self._buffer = []
        self._preroll_buf.clear()
        self._in_speech = False
        self._silence_dur = 0.0
        self._speech_dur = 0.0
        self._since_partial = 0.0
        if new_utterance:
            self._utt_id += 1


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

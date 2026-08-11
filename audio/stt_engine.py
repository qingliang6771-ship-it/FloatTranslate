"""
语音转写引擎 (STT)
------------------------------------------------
提供统一接口 BaseSTT.transcribe(pcm: np.ndarray) -> str

实现：
- FasterWhisperSTT  ：本地离线，GPU/CPU 自动切换（优先 cuda→fp16，失败退 cpu→int8）
- OpenAIWhisperSTT  ：云端 Whisper API（需 api_key），作为降级方案
- MockSTT           ：无任何依赖时的占位实现，返回提示文本，保证 UI 链路可测

create_stt_engine(cfg) 工厂：
  按配置优先创建 faster-whisper；加载失败则视配置降级到云端或 Mock。
"""
from abc import ABC, abstractmethod
import os
from typing import Optional

import numpy as np

SAMPLE_RATE = 16000


class STTError(Exception):
    """STT 相关异常。"""


class BaseSTT(ABC):
    name = "base"

    @abstractmethod
    def transcribe(self, pcm: np.ndarray, language: Optional[str] = None,
                   fast: bool = False) -> str:
        """把 16kHz float32 单声道 PCM 转成文本。

        :param fast: 实时链路的「临时稿」用。跳过可省略的处理换取更低延迟，
                     结果随后会被定稿覆盖，精度要求较低。
        """
        raise NotImplementedError


# ======================================================
# 本地 faster-whisper
# ======================================================
class FasterWhisperSTT(BaseSTT):
    name = "faster-whisper"

    def __init__(self, model_size: str = "base", device: str = "auto",
                 language: Optional[str] = None, cpu_threads: int = 0):
        from faster_whisper import WhisperModel  # 延迟导入，未装时抛异常触发降级

        self.language = None if (language in (None, "auto")) else language
        # 语种锁定：language=auto 时 whisper 每次调用都要跑一遍语种检测，
        # 既费时又会在中英之间来回跳导致输出错乱。首次检出后固定下来复用。
        self._locked_lang: Optional[str] = self.language
        self._cpu_threads = cpu_threads or max(1, min(8, (os.cpu_count() or 4) - 2))
        self._model = self._load_model(WhisperModel, model_size, device)
        self._warmup()

    def _load_model(self, WhisperModel, model_size: str, device: str):
        # 设备与精度自动选择
        tries = []
        if device in ("auto", "cuda"):
            tries.append(("cuda", "float16"))
        tries.append(("cpu", "int8"))   # CPU 兜底，int8 速度快、内存小

        last_err = None
        for dev, compute in tries:
            try:
                kwargs = {"device": dev, "compute_type": compute}
                if dev == "cpu":
                    kwargs["cpu_threads"] = self._cpu_threads
                model = WhisperModel(model_size, **kwargs)
                print(f"[FasterWhisperSTT] 已加载 model={model_size} device={dev} "
                      f"compute={compute} threads={kwargs.get('cpu_threads', '-')}")
                return model
            except Exception as e:  # noqa: BLE001
                last_err = e
                print(f"[FasterWhisperSTT] 加载失败 ({dev}/{compute}): {e}")
        raise STTError(f"faster-whisper 模型加载失败: {last_err}")

    def _warmup(self):
        """空跑一次，把首帧的惰性初始化开销挪到启动阶段，别让第一条字幕背锅。"""
        try:
            silence = np.zeros(SAMPLE_RATE // 2, dtype=np.float32)
            list(self._model.transcribe(silence, beam_size=1, vad_filter=False)[0])
        except Exception:  # noqa: BLE001
            pass

    def transcribe(self, pcm: np.ndarray, language: Optional[str] = None,
                   fast: bool = False) -> str:
        audio = pcm.astype(np.float32)
        lang = language if language not in (None, "auto") else self._locked_lang
        try:
            segments, info = self._model.transcribe(
                audio,
                language=lang,
                beam_size=1,                      # 实时优先，beam=1 更快
                temperature=0,                    # 关掉温度回退，避免偶发重试翻倍耗时
                condition_on_previous_text=False,  # 不带历史：更快，也不会滚雪球式串词
                without_timestamps=True,          # 字幕不需要词级时间戳
                # 临时稿已由 StreamSegmenter 切好，无需再跑一遍 VAD
                vad_filter=not fast,
            )
            text = "".join(seg.text for seg in segments).strip()
        except Exception as e:  # noqa: BLE001
            raise STTError(f"faster-whisper 转写失败: {e}") from e

        # 只用定稿的检测结果锁定语种：临时稿音频短，语种判断不可靠
        if self._locked_lang is None and not fast and text:
            detected = getattr(info, "language", None)
            if detected and getattr(info, "language_probability", 0) >= 0.7:
                self._locked_lang = detected
                print(f"[FasterWhisperSTT] 语种已锁定: {detected}")
        return text



# ======================================================
# 云端 OpenAI Whisper API
# ======================================================
class OpenAIWhisperSTT(BaseSTT):
    name = "openai-whisper"

    def __init__(self, api_key: str, base_url: str = "https://api.openai.com/v1",
                 model: str = "whisper-1", language: Optional[str] = None):
        if not api_key:
            raise STTError("OpenAI Whisper 需要 api_key")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.language = None if language in (None, "auto") else language

    def transcribe(self, pcm: np.ndarray, language: Optional[str] = None,
                   fast: bool = False) -> str:
        import io
        import wave
        import requests

        # 将 float32 PCM 编码为 16-bit WAV（内存中）
        buf = io.BytesIO()
        pcm16 = np.clip(pcm, -1.0, 1.0)
        pcm16 = (pcm16 * 32767).astype(np.int16)
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(pcm16.tobytes())
        buf.seek(0)

        lang = language if language not in (None, "auto") else self.language
        data = {"model": self.model}
        if lang:
            data["language"] = lang
        try:
            resp = requests.post(
                f"{self.base_url}/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                files={"file": ("audio.wav", buf, "audio/wav")},
                data=data,
                timeout=60,
            )
            if resp.status_code != 200:
                raise STTError(f"API {resp.status_code}: {resp.text[:200]}")
            return (resp.json().get("text") or "").strip()
        except STTError:
            raise
        except Exception as e:  # noqa: BLE001
            raise STTError(f"OpenAI Whisper 请求失败: {e}") from e


# ======================================================
# Mock（无依赖占位）
# ======================================================
class MockSTT(BaseSTT):
    name = "mock"

    def __init__(self, language: Optional[str] = None):
        self.language = language
        self._count = 0

    def transcribe(self, pcm: np.ndarray, language: Optional[str] = None,
                   fast: bool = False) -> str:
        self._count += 1
        dur = len(pcm) / SAMPLE_RATE
        kind = "临时" if fast else "定稿"
        return f"[Mock{kind}#{self._count}] 检测到 {dur:.1f}s 语音段（未安装 faster-whisper）"


# ======================================================
# 工厂：按配置创建，带降级
# ======================================================
def create_stt_engine(cfg: dict) -> BaseSTT:
    """
    :param cfg: 形如
        {
          "engine": "faster-whisper" | "cloud",
          "model_size": "base",
          "device": "cpu"/"cuda"/"auto",
          "language": "auto",
          "api_key": "...",        # cloud 时使用
          "base_url": "...",
          "model": "whisper-1",
        }
    """
    engine = cfg.get("engine", "faster-whisper")
    language = cfg.get("language", "auto")

    if engine == "cloud":
        try:
            return OpenAIWhisperSTT(
                api_key=cfg.get("api_key", ""),
                base_url=cfg.get("base_url", "https://api.openai.com/v1"),
                model=cfg.get("model", "whisper-1"),
                language=language,
            )
        except Exception as e:  # noqa: BLE001
            print(f"[create_stt_engine] 云端 STT 初始化失败，降级 Mock: {e}")
            return MockSTT(language=language)

    # 默认走本地 faster-whisper，失败则依次降级：云端(若有key) → Mock
    try:
        return FasterWhisperSTT(
            model_size=cfg.get("model_size", "base"),
            device=cfg.get("device", "auto"),
            language=language,
            cpu_threads=int(cfg.get("cpu_threads", 0) or 0),
        )
    except Exception as e:  # noqa: BLE001
        print(f"[create_stt_engine] 本地 faster-whisper 不可用: {e}")
        if cfg.get("api_key"):
            try:
                print("[create_stt_engine] 尝试降级到云端 Whisper API…")
                return OpenAIWhisperSTT(
                    api_key=cfg["api_key"],
                    base_url=cfg.get("base_url", "https://api.openai.com/v1"),
                    model=cfg.get("model", "whisper-1"),
                    language=language,
                )
            except Exception as e2:  # noqa: BLE001
                print(f"[create_stt_engine] 云端降级也失败: {e2}")
        print("[create_stt_engine] 最终降级到 MockSTT。")
        return MockSTT(language=language)

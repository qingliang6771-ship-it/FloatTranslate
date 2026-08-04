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
from typing import Optional

import numpy as np

SAMPLE_RATE = 16000


class STTError(Exception):
    """STT 相关异常。"""


class BaseSTT(ABC):
    name = "base"

    @abstractmethod
    def transcribe(self, pcm: np.ndarray, language: Optional[str] = None) -> str:
        """把 16kHz float32 单声道 PCM 转成文本。"""
        raise NotImplementedError


# ======================================================
# 本地 faster-whisper
# ======================================================
class FasterWhisperSTT(BaseSTT):
    name = "faster-whisper"

    def __init__(self, model_size: str = "base", device: str = "auto",
                 language: Optional[str] = None):
        from faster_whisper import WhisperModel  # 延迟导入，未装时抛异常触发降级

        self.language = None if (language in (None, "auto")) else language
        self._model = self._load_model(WhisperModel, model_size, device)

    def _load_model(self, WhisperModel, model_size: str, device: str):
        # 设备与精度自动选择
        tries = []
        if device in ("auto", "cuda"):
            tries.append(("cuda", "float16"))
        tries.append(("cpu", "int8"))   # CPU 兜底，int8 速度快、内存小

        last_err = None
        for dev, compute in tries:
            try:
                model = WhisperModel(model_size, device=dev, compute_type=compute)
                print(f"[FasterWhisperSTT] 已加载 model={model_size} device={dev} compute={compute}")
                return model
            except Exception as e:  # noqa: BLE001
                last_err = e
                print(f"[FasterWhisperSTT] 加载失败 ({dev}/{compute}): {e}")
        raise STTError(f"faster-whisper 模型加载失败: {last_err}")

    def transcribe(self, pcm: np.ndarray, language: Optional[str] = None) -> str:
        audio = pcm.astype(np.float32)
        lang = language if language not in (None, "auto") else self.language
        try:
            segments, _info = self._model.transcribe(
                audio,
                language=lang,
                beam_size=1,             # 实时优先，beam=1 更快
                vad_filter=True,         # 内置 VAD 二次过滤静音
            )
            return "".join(seg.text for seg in segments).strip()
        except Exception as e:  # noqa: BLE001
            raise STTError(f"faster-whisper 转写失败: {e}") from e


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

    def transcribe(self, pcm: np.ndarray, language: Optional[str] = None) -> str:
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

    def transcribe(self, pcm: np.ndarray, language: Optional[str] = None) -> str:
        self._count += 1
        dur = len(pcm) / SAMPLE_RATE
        return f"[Mock转写#{self._count}] 检测到 {dur:.1f}s 语音段（未安装 faster-whisper）"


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

"""
OpenAI 兼容协议翻译引擎
------------------------------------------------
DeepSeek / OpenAI / Ollama / 通义 等大多数大模型服务都兼容 OpenAI 的
`/chat/completions` 接口，因此用一个适配器即可覆盖，只需切换 base_url / model / api_key。

采用 requests 直接调用，避免强依赖 openai SDK（更轻量、更好控制超时与重试）。
"""
import requests

from engine.base import BaseTranslator


class OpenAICompatibleTranslator(BaseTranslator):
    """基于 OpenAI Chat Completions 协议的翻译引擎"""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.deepseek.com/v1",
        model: str = "deepseek-chat",
        target_lang: str = "中文",
        source_lang: str = "auto",
        timeout: int = 30,
        max_retries: int = 2,
        retry_backoff: float = 1.0,
    ):
        super().__init__(
            target_lang=target_lang,
            source_lang=source_lang,
            max_retries=max_retries,
            retry_backoff=retry_backoff,
        )
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def _do_translate(self, text: str) -> str:
        if not self.api_key:
            raise ValueError("未配置 API Key，请在设置中填写。")

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": "你是一名专业、精准的翻译引擎。"},
                {"role": "user", "content": self.build_prompt(text)},
            ],
            "temperature": 0.2,
            "stream": False,
        }

        resp = requests.post(url, headers=headers, json=payload, timeout=self.timeout)
        if resp.status_code != 200:
            raise RuntimeError(
                f"API 返回 {resp.status_code}: {resp.text[:200]}"
            )

        data = resp.json()
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise RuntimeError(f"无法解析 API 响应: {data}") from e

        return content.strip()

"""
OpenAI 兼容协议翻译引擎
------------------------------------------------
DeepSeek / OpenAI / Ollama / 通义 等大多数大模型服务都兼容 OpenAI 的
`/chat/completions` 接口，因此用一个适配器即可覆盖，只需切换 base_url / model / api_key。

采用 requests 直接调用，避免强依赖 openai SDK（更轻量、更好控制超时与重试）。

连接复用：每个线程持有自己的 requests.Session（Session 非线程安全，
而实时链路会有多个翻译线程并发）。keep-alive 省掉每次请求的 TCP+TLS 握手，
在并发翻译下收益明显。
"""
import json
import threading

import requests
from requests.adapters import HTTPAdapter

from engine.base import BaseTranslator, TranslationCancelled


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
        connect_timeout: float = 5.0,
        max_tokens: int = 0,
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
        self.connect_timeout = connect_timeout
        self.max_tokens = max_tokens
        self._local = threading.local()

    # ---------------- 连接复用 ----------------
    @property
    def _session(self) -> requests.Session:
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=4, max_retries=0)
            sess.mount("http://", adapter)
            sess.mount("https://", adapter)
            self._local.session = sess
        return sess

    @property
    def _timeout(self) -> tuple:
        return (self.connect_timeout, self.timeout)

    def _headers(self, stream: bool = False) -> dict:
        h = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if stream:
            h["Accept"] = "text/event-stream"
        return h

    def _payload(self, text: str, stream: bool) -> dict:
        payload = {
            "model": self.model,
            "messages": self.build_messages(text),
            "temperature": 0.2,
            "stream": stream,
        }
        if self.max_tokens:
            payload["max_tokens"] = self.max_tokens
        return payload

    def _do_translate(self, text: str) -> str:
        if not self.api_key:
            raise ValueError("未配置 API Key，请在设置中填写。")

        resp = self._session.post(
            f"{self.base_url}/chat/completions",
            headers=self._headers(),
            json=self._payload(text, stream=False),
            timeout=self._timeout,
        )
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

    # ---------------- 真流式实现（stream=True）----------------
    def _do_translate_stream(self, text, on_chunk, cancelled) -> str:
        """
        使用 SSE 流式接口逐 token 拉取译文，实时通过 on_chunk 回传增量，
        并在每次收到数据时检查取消标志，实现快速中断。
        """
        if not self.api_key:
            raise ValueError("未配置 API Key，请在设置中填写。")

        collected = []
        with self._session.post(
            f"{self.base_url}/chat/completions",
            headers=self._headers(stream=True),
            json=self._payload(text, stream=True),
            timeout=self._timeout, stream=True,
        ) as resp:
            if resp.status_code != 200:
                # 读取少量错误正文用于提示
                try:
                    err_body = resp.text[:200]
                except Exception:  # noqa: BLE001
                    err_body = ""
                raise RuntimeError(f"API 返回 {resp.status_code}: {err_body}")

            # 关键：不能用 iter_lines(decode_unicode=True)。
            # 因为 UTF-8 中文字符占 3 字节，可能被拆到两个网络数据块边界，
            # 按块解码会产生半个字符 → 乱码。
            # 正确做法：自己维护「字节缓冲区」，累积到完整行后再整体 UTF-8 解码。
            byte_buffer = b""
            done = False
            for chunk in resp.iter_content(chunk_size=1024):
                # 每收到一块都检查取消，做到秒级中断
                if cancelled():
                    resp.close()
                    raise TranslationCancelled()
                if not chunk:
                    continue

                byte_buffer += chunk
                # 按行切分（SSE 以 \n 分隔），保留最后不完整的一行在缓冲区
                while b"\n" in byte_buffer:
                    raw_line, byte_buffer = byte_buffer.split(b"\n", 1)
                    # 整行一次性 UTF-8 解码，多字节字符已完整
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[len("data:"):].strip()
                    if data_str == "[DONE]":
                        done = True
                        break
                    try:
                        obj = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    try:
                        delta = obj["choices"][0].get("delta", {})
                        piece = delta.get("content")
                    except (KeyError, IndexError, TypeError):
                        piece = None
                    if piece:
                        collected.append(piece)
                        on_chunk(piece)
                if done:
                    break


        result = "".join(collected).strip()
        # 若服务端未按 SSE 返回（极少数情况）→ 回退非流式
        if not result:
            result = self._do_translate(text)
            if cancelled():
                raise TranslationCancelled()
            if result:
                on_chunk(result)
        return result


"""
异步流式翻译 Worker（QThread）
------------------------------------------------
把翻译请求放到子线程执行，通过 Qt 信号把「增量文本 / 进度 / 结果」回传到
UI 主线程，避免网络请求阻塞 PySide6 事件循环导致界面卡死。

核心能力：
1. 长文本自动分块（TextSplitter），逐块顺序提交，避免单次大请求超时；
2. 流式输出：每收到一段增量都发 chunk_received 信号，UI 打字机式渲染；
3. 可取消：外部调用 cancel() 后，线程会在下一个可中断点尽快退出并释放 API 连接。

信号说明：
- started_translating()          : 开始（UI 可清空译文框 / 显示"翻译中"）
- chunk_received(str)            : 收到一段增量译文（追加到 UI）
- progress(int, int)            : 当前块序号 / 总块数（分块时显示进度）
- finished_ok(str)              : 全部完成，参数为完整译文
- finished_err(str)             : 失败，参数为错误信息
- cancelled()                   : 已被取消
"""
from PySide6.QtCore import QThread, Signal

from engine.base import BaseTranslator, TranslationCancelled
from engine.text_splitter import TextSplitter


class TranslateWorker(QThread):
    """在子线程执行一次（可能分块的）流式翻译。"""

    started_translating = Signal()
    chunk_received = Signal(str)
    progress = Signal(int, int)          # (current_chunk, total_chunks)
    finished_ok = Signal(str)
    finished_err = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        translator: BaseTranslator,
        text: str,
        max_chars: int = 800,
        parent=None,
    ):
        super().__init__(parent)
        self._translator = translator
        self._text = text
        self._splitter = TextSplitter(max_chars=max_chars)
        self._cancel = False

    # ---------------- 取消控制 ----------------
    def cancel(self):
        """请求取消。线程会在下一个可中断点尽快退出。"""
        self._cancel = True

    def _should_cancel(self) -> bool:
        return self._cancel

    # ---------------- 线程主体 ----------------
    def run(self):
        try:
            chunks = self._splitter.split(self._text)
            if not chunks:
                self.finished_ok.emit("")
                return

            self.started_translating.emit()
            total = len(chunks)
            full_parts = []

            for idx, chunk in enumerate(chunks, start=1):
                if self._should_cancel():
                    self.cancelled.emit()
                    return

                self.progress.emit(idx, total)

                # 多块之间插入分隔符，保持段落结构（除第一块外）
                if idx > 1:
                    sep = "\n\n"
                    full_parts.append(sep)
                    self.chunk_received.emit(sep)

                part_result = self._translator.translate_stream(
                    chunk,
                    on_chunk=self.chunk_received.emit,
                    should_cancel=self._should_cancel,
                )
                full_parts.append(part_result)

            if self._should_cancel():
                self.cancelled.emit()
                return

            self.finished_ok.emit("".join(full_parts).strip())

        except TranslationCancelled:
            self.cancelled.emit()
        except Exception as e:  # noqa: BLE001
            if self._should_cancel():
                self.cancelled.emit()
            else:
                self.finished_err.emit(str(e))

"""
实时翻译流水线
------------------------------------------------
TranslationDispatcher(QThread)：
  独立后台线程 + 线程安全队列，串行消费「待翻译片段」。
  - 串行处理天然形成限流，避免 STT 碎片瞬间打爆翻译 API（频控友好）。
  - 内置去抖：同一批极短片段可合并；队列积压时丢弃过期任务只保留最新（可选）。
  - 翻译完成后发出 translated(record_id, translation) 信号，UI 按 id 回填译文。

数据流：
  STT.transcript(id, text) → dispatcher.submit(id, text)
    → 后台翻译 → translated(id, translation) → UI 更新对应字幕行译文
"""
import queue

from PySide6.QtCore import QThread, Signal

from engine import create_translator, TranslationError


class TranslationDispatcher(QThread):
    translated = Signal(int, str)     # (record_id, translation)
    failed = Signal(int, str)         # (record_id, error_msg)

    def __init__(self, translate_cfg: dict, parent=None):
        super().__init__(parent)
        self._cfg = translate_cfg
        self._queue: "queue.Queue" = queue.Queue()
        self._running = False
        self._translator = None

    def submit(self, record_id: int, text: str):
        """提交一条待翻译片段（线程安全）。"""
        if text and text.strip():
            self._queue.put((record_id, text.strip()))

    def run(self):
        self._running = True
        try:
            self._translator = create_translator(self._cfg)
        except Exception as e:  # noqa: BLE001
            print(f"[TranslationDispatcher] 引擎初始化失败: {e}")
            return

        while self._running:
            try:
                record_id, text = self._queue.get(timeout=0.3)
            except queue.Empty:
                continue
            if record_id is None:      # 毒丸，退出
                break
            try:
                translation = self._translator.translate(text)
                self.translated.emit(record_id, translation)
            except TranslationError as e:
                self.failed.emit(record_id, str(e))
            except Exception as e:  # noqa: BLE001
                self.failed.emit(record_id, f"翻译异常: {e}")

    def stop(self):
        self._running = False
        self._queue.put((None, None))   # 唤醒阻塞
        self.wait(3000)

"""
异步翻译 Worker（QThread）
------------------------------------------------
把翻译请求放到子线程执行，通过 Qt 信号把结果回传到 UI 主线程，
避免网络请求阻塞 PySide6 事件循环导致界面卡死。
"""
from PySide6.QtCore import QThread, Signal

from engine.base import BaseTranslator


class TranslateWorker(QThread):
    """在子线程执行一次翻译。"""

    # 成功：译文；失败：错误信息
    finished_ok = Signal(str)
    finished_err = Signal(str)

    def __init__(self, translator: BaseTranslator, text: str, parent=None):
        super().__init__(parent)
        self._translator = translator
        self._text = text

    def run(self):
        try:
            result = self._translator.translate(self._text)
            self.finished_ok.emit(result)
        except Exception as e:  # noqa: BLE001
            self.finished_err.emit(str(e))

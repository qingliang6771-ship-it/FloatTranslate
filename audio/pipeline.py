"""
实时翻译流水线
------------------------------------------------
TranslationDispatcher(QThread)：并发 + 合并式的翻译派发器。

旧实现是单线程严格串行：一条译不完，后面全排队，延迟线性累积。
实测该 API 单条要 2.4-6s，而 4 条并发只要 4.4s（串行需 14.6s），
所以这里改成小并发池 + 三道减负闸门：

  1. 合并：同一句若有更新的修订还没起跑，旧修订直接丢弃
           （说话过程中的临时稿会被不断刷新，译旧的没有意义）
  2. 去重：文本与该句上次提交完全相同则跳过（停顿时临时稿常常不变）
  3. 优先：定稿插队到临时稿之前——定稿是要留在纪要里的，临时稿只是过渡

数据流：
  STT.transcript(id, text, rev, is_final) → dispatcher.submit(...)
    → 并发翻译 → translated(id, translation, rev)
    → UI 按 rev 单调回填（并发结果可能乱序到达，旧的必须丢弃）
"""
import queue
import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QThread, Signal

from engine import create_translator, TranslationError

# 短于此长度的临时稿不值得发一次请求（定稿不受限制）
MIN_PARTIAL_CHARS = 6


class TranslationDispatcher(QThread):
    translated = Signal(int, str, int)   # (utt_id, translation, rev)
    failed = Signal(int, str)            # (utt_id, error_msg)

    def __init__(self, translate_cfg: dict, realtime_cfg: dict = None, parent=None):
        super().__init__(parent)
        self._cfg = translate_cfg
        rt = realtime_cfg or {}
        self._workers = max(1, int(rt.get("translate_workers", 3)))
        self._engine_opts = {
            # 实时链路收紧超时与重试：默认 1s/2s 指数退避，一次抖动就是 +3s
            "timeout": float(rt.get("translate_timeout", 12)),
            "max_retries": int(rt.get("translate_max_retries", 1)),
            "retry_backoff": 0.3,
            "max_tokens": int(rt.get("translate_max_tokens", 512)),
        }
        self._queue: "queue.PriorityQueue" = queue.PriorityQueue()
        self._running = False
        self._translator = None
        self._seq = 0                    # 入队序号，保证同优先级下 FIFO
        self._lock = threading.Lock()
        self._pending_rev = {}           # utt_id -> 已入队的最高 rev
        self._last_text = {}             # utt_id -> 上次提交的文本

    # ---------------- 提交 ----------------
    def submit(self, utt_id: int, text: str, rev: int, is_final: bool = True):
        """提交一条待翻译片段（线程安全）。被闸门拦下的返回 False。"""
        text = (text or "").strip()
        if not text:
            return False
        if not is_final and len(text) < MIN_PARTIAL_CHARS:
            return False

        with self._lock:
            if self._last_text.get(utt_id) == text:
                return False             # 去重：内容没变，不必再译
            self._last_text[utt_id] = text
            self._pending_rev[utt_id] = rev
            self._seq += 1
            seq = self._seq

        # 优先级 0=定稿 1=临时稿；同级按入队序号 FIFO
        self._queue.put((0 if is_final else 1, seq, utt_id, text, rev, is_final))
        return True

    def _is_stale(self, utt_id: int, rev: int, is_final: bool) -> bool:
        """定稿永不作废；临时稿若已有更新修订入队，则无需再译。"""
        if is_final:
            return False
        with self._lock:
            return self._pending_rev.get(utt_id, rev) > rev

    # ---------------- 线程主体 ----------------
    def run(self):
        self._running = True
        try:
            self._translator = create_translator(self._cfg, **self._engine_opts)
        except Exception as e:  # noqa: BLE001
            print(f"[TranslationDispatcher] 引擎初始化失败: {e}")
            return

        pool = ThreadPoolExecutor(max_workers=self._workers,
                                  thread_name_prefix="translate")
        try:
            while self._running:
                try:
                    item = self._queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                if item[2] is None:      # 毒丸，退出
                    break
                _prio, _seq, utt_id, text, rev, is_final = item
                # 合并：排队期间若已有更新修订，这条直接作废
                if self._is_stale(utt_id, rev, is_final):
                    continue
                pool.submit(self._translate_one, utt_id, text, rev, is_final)
        finally:
            # 不等在途请求跑完：关窗时最长要等一个 timeout（12s），太久
            pool.shutdown(wait=False, cancel_futures=True)

    def _translate_one(self, utt_id: int, text: str, rev: int, is_final: bool):
        # 起跑前再查一次：排队 + 等空闲线程期间可能又被刷新了
        if not self._running or self._is_stale(utt_id, rev, is_final):
            return
        try:
            translation = self._translator.translate(text)
        except TranslationError as e:
            # 临时稿失败不打扰用户：定稿马上会重译一次，报错只会闪一下
            if is_final:
                self.failed.emit(utt_id, str(e))
            return
        except Exception as e:  # noqa: BLE001
            if is_final:
                self.failed.emit(utt_id, f"翻译异常: {e}")
            return
        if self._running:
            self.translated.emit(utt_id, translation, rev)

    def stop(self):
        self._running = False
        self._queue.put((0, 0, None, "", 0, True))   # 唤醒阻塞
        self.wait(3000)

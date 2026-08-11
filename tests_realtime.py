"""
实时字幕流水线 —— 单元/集成测试
------------------------------------------------
不依赖 GUI、不依赖麦克风、不依赖网络，验证：
1. AdaptiveVAD 在高底噪下仍能判出静音（固定阈值版会失败，是本次的核心回归）；
2. StreamSegmenter 的临时稿节奏、断句、超长硬切、preroll、id/rev 单调；
3. TranslationDispatcher 的合并 / 去重 / 定稿优先 / 短临时稿过滤；
4. BaseTranslator.build_messages 精简提示词的结构正确。

运行：python tests_realtime.py
"""
import sys
import time

import numpy as np
from PySide6.QtCore import Qt

from audio.recorder import (
    AdaptiveVAD, SimpleVAD, StreamSegmenter, BLOCK_SIZE, BLOCK_DURATION,
)
from engine.mock import MockTranslator

np.random.seed(1234)


def _ok(name):
    print(f"  ✅ {name}")


def blocks(dur: float, amp: float):
    """生成一段指定时长、指定幅度的噪声块序列。"""
    n = int(round(dur / BLOCK_DURATION))
    return [(np.random.randn(BLOCK_SIZE) * amp).astype(np.float32) for _ in range(n)]


def feed(segmenter, seq):
    """把块序列喂进切分器，返回所有产出事件（含收尾 flush）。"""
    events = []
    for b in seq:
        e = segmenter.add_block(b)
        if e is not None:
            events.append(e)
    tail = segmenter.force_flush()
    if tail is not None:
        events.append(tail)
    return events


# ======================================================
# 1. 自适应 VAD
# ======================================================
def test_adaptive_vad_beats_fixed_threshold():
    """
    这是本次优化的核心回归：办公室底噪(0.02)高于固定阈值(0.01)时，
    SimpleVAD 认为「一直在说话」，两句话被粘成一大段，真实场景下会一路
    顶到 max_segment 才出字幕 —— 也就是用户反馈的十秒延迟。
    """
    seq = (blocks(2.0, 0.02) + blocks(1.2, 0.25) + blocks(1.0, 0.02)
           + blocks(1.2, 0.25) + blocks(1.5, 0.02))

    fixed = feed(StreamSegmenter(vad=SimpleVAD(0.01)), seq)
    adaptive = feed(StreamSegmenter(vad=AdaptiveVAD(0.01)), seq)

    n_fixed = sum(e.is_final for e in fixed)
    n_adaptive = sum(e.is_final for e in adaptive)
    assert n_fixed == 1, f"固定阈值本应把两句粘成一段，实得 {n_fixed}"
    assert n_adaptive == 2, f"自适应 VAD 应切出 2 句，实得 {n_adaptive}"
    _ok(f"高底噪下自适应 VAD 切出 2 句（固定阈值只有 {n_fixed} 句）")


def test_adaptive_vad_quiet_room_unaffected():
    """安静环境下不应比原来更激进（绝对下限 threshold 兜底）。"""
    seq = blocks(1.0, 0.001) + blocks(1.2, 0.25) + blocks(1.0, 0.001)
    events = feed(StreamSegmenter(vad=AdaptiveVAD(0.01)), seq)
    assert sum(e.is_final for e in events) == 1
    _ok("安静环境下正常切出 1 句")


def test_adaptive_vad_tracks_rising_noise():
    """空调突然启动导致底噪抬升后，仍要能判出静音。"""
    vad = AdaptiveVAD(0.01)
    for b in blocks(6.0, 0.04):          # 6 秒纯底噪，让基底跟上去
        vad.is_speech(b)
    quiet = np.random.randn(BLOCK_SIZE).astype(np.float32) * 0.04
    assert not vad.is_speech(quiet), "抬升后的底噪仍被当成语音"
    loud = np.random.randn(BLOCK_SIZE).astype(np.float32) * 0.3
    assert vad.is_speech(loud), "真实语音被漏判"
    _ok("底噪抬升后仍能区分语音与静音")


# ======================================================
# 2. 流式切分器
# ======================================================
def test_partials_then_final_same_utterance():
    seg = StreamSegmenter(vad=SimpleVAD(0.01), partial_interval=1.2,
                          silence_limit=0.35)
    events = feed(seg, blocks(3.0, 0.2) + blocks(0.5, 0.001))

    partials = [e for e in events if not e.is_final]
    finals = [e for e in events if e.is_final]
    assert len(partials) == 2, f"3 秒语音按 1.2s 间隔应出 2 个临时稿，实得 {len(partials)}"
    assert len(finals) == 1
    ids = {e.utt_id for e in events}
    assert len(ids) == 1, f"同一句的临时稿与定稿必须共用 utt_id，实得 {ids}"
    # 临时稿是「从句首到当前」的前缀，时长必须递增
    durs = [e.duration for e in events]
    assert durs == sorted(durs), f"临时稿应是递增前缀，实得 {durs}"
    _ok("同一句产出 2 个临时稿 + 1 个定稿，共用 utt_id 且时长递增")


def test_rev_monotonic():
    seg = StreamSegmenter(vad=SimpleVAD(0.01))
    events = feed(seg, blocks(3.0, 0.2) + blocks(0.5, 0.001)
                  + blocks(2.0, 0.2) + blocks(0.5, 0.001))
    revs = [e.rev for e in events]
    assert all(b > a for a, b in zip(revs, revs[1:])), f"rev 必须严格单调，实得 {revs}"
    _ok(f"rev 全局严格单调（{revs}）")


def test_max_segment_hard_cut():
    """一直不停顿时，必须按 max_segment 持续断句，而不是无限累积。"""
    seg = StreamSegmenter(vad=SimpleVAD(0.01), max_segment=4.0)
    events = feed(seg, blocks(14.0, 0.2))
    finals = [e for e in events if e.is_final]
    assert len(finals) >= 3, f"14 秒不停顿、上限 4 秒，应至少切 3 句，实得 {len(finals)}"
    assert all(e.duration <= 4.5 for e in finals), \
        f"硬切后仍有超长段：{[round(e.duration, 2) for e in finals]}"
    assert len({e.utt_id for e in finals}) == len(finals), "每次硬切应产生新的 utt_id"
    _ok(f"连续说话按上限持续断句（{len(finals)} 句，最长 "
        f"{max(e.duration for e in finals):.1f}s）")


def test_preroll_keeps_onset():
    """语音起点前的音频要保留，否则首字容易被削掉。"""
    quiet, speech = blocks(1.0, 0.001), blocks(1.0, 0.2)
    with_pre = feed(StreamSegmenter(vad=SimpleVAD(0.01), preroll=0.25),
                    quiet + speech + blocks(0.5, 0.001))
    without = feed(StreamSegmenter(vad=SimpleVAD(0.01), preroll=0.0),
                   quiet + speech + blocks(0.5, 0.001))
    d_with = [e.duration for e in with_pre if e.is_final][0]
    d_without = [e.duration for e in without if e.is_final][0]
    assert d_with - d_without > 0.2, \
        f"preroll 未生效：{d_with:.2f}s vs {d_without:.2f}s"
    _ok(f"preroll 多保留了 {d_with - d_without:.2f}s 起音")


def test_partials_can_be_disabled():
    seg = StreamSegmenter(vad=SimpleVAD(0.01), emit_partials=False)
    events = feed(seg, blocks(3.0, 0.2) + blocks(0.5, 0.001))
    assert all(e.is_final for e in events), "关闭后不应再产出临时稿"
    assert len(events) == 1
    _ok("emit_partials=False 时退化为「只出定稿」")


def test_short_noise_discarded():
    seg = StreamSegmenter(vad=SimpleVAD(0.01), min_segment=0.3)
    events = feed(seg, blocks(0.1, 0.2) + blocks(1.0, 0.001))
    assert events == [], f"过短的噪声应被丢弃，实得 {events}"
    _ok("过短噪声段被丢弃")


# ======================================================
# 3. 翻译派发器
# ======================================================
class _SlowMock(MockTranslator):
    """可控延迟的假引擎，用于观察并发与合并行为。"""

    def __init__(self, delay=0.25, **kw):
        super().__init__(**kw)
        self.delay = delay
        self.calls = []

    def _do_translate(self, text: str) -> str:
        self.calls.append(text)
        time.sleep(self.delay)
        return f"[译]{text}"


def _make_dispatcher(translator, **rt):
    """构造一个跳过 create_translator 的 dispatcher（不碰配置、不联网）。"""
    from audio.pipeline import TranslationDispatcher
    cfg = {"provider": "mock"}
    d = TranslationDispatcher(cfg, {"translate_workers": 3, **rt})
    d._translator = translator
    # 直接跑 run() 会重建引擎，这里替换工厂使其复用我们注入的实例
    import audio.pipeline as pl
    d._orig_factory = pl.create_translator
    pl.create_translator = lambda *_a, **_k: translator
    return d


def _collect(dispatcher, seconds=3.0):
    """在无 Qt 事件循环的环境下收集信号。

    必须显式指定 DirectConnection：默认的 AutoConnection 发现「发射线程 ≠
    接收者所在线程」会改走队列投递，而这里没有事件循环去派发，信号会永远
    卡在队列里。真实 App 有事件循环，所以这只是测试环境的差异。
    """
    got = []
    dispatcher.translated.connect(lambda i, t, r: got.append((i, t, r)),
                                  Qt.DirectConnection)
    dispatcher.start()
    deadline = time.time() + seconds
    while time.time() < deadline:
        time.sleep(0.05)
    return got


def test_dispatcher_coalesces_stale_partials():
    """
    同一句连发 5 个修订：只有最新的那个值得翻译。
    旧实现会老老实实全译一遍，正是延迟滚雪球的原因。
    """
    import audio.pipeline as pl
    tr = _SlowMock(delay=0.4)
    d = _make_dispatcher(tr, translate_workers=1)
    try:
        for rev, text in enumerate(
            ["Hello there", "Hello there my", "Hello there my friend",
             "Hello there my friend how", "Hello there my friend how are you"],
            start=1,
        ):
            d.submit(utt_id=7, text=text, rev=rev, is_final=False)
        got = _collect(d, seconds=2.0)
    finally:
        d.stop()
        pl.create_translator = d._orig_factory

    assert len(tr.calls) < 5, f"应丢弃过期临时稿，实际全部译了 {len(tr.calls)} 条"
    assert tr.calls[-1] == "Hello there my friend how are you", \
        f"最新修订必须被翻译，实得 {tr.calls}"
    _ok(f"5 个修订只实际翻译 {len(tr.calls)} 条，且包含最新的那条")


def test_dispatcher_dedups_identical_text():
    tr = _SlowMock(delay=0.05)
    d = _make_dispatcher(tr)
    accepted = [d.submit(1, "same text here", rev=r, is_final=False)
                for r in (1, 2, 3)]
    d._translator = tr
    assert accepted == [True, False, False], f"重复文本应被拦下，实得 {accepted}"
    _ok("内容未变化的临时稿被去重拦下")


def test_dispatcher_filters_tiny_partials():
    tr = _SlowMock()
    d = _make_dispatcher(tr)
    assert d.submit(1, "Hi", rev=1, is_final=False) is False, "过短临时稿不该发请求"
    assert d.submit(2, "Hi", rev=1, is_final=True) is True, "定稿再短也要翻译"
    _ok("过短临时稿被过滤，定稿不受限制")


def test_dispatcher_prioritises_finals():
    """定稿要插队：它是要留在纪要里的，临时稿只是过渡。"""
    import audio.pipeline as pl
    tr = _SlowMock(delay=0.15)
    d = _make_dispatcher(tr, translate_workers=1)
    try:
        for i in range(6):
            d.submit(utt_id=100 + i, text=f"partial number {i}", rev=i + 1,
                     is_final=False)
        d.submit(utt_id=999, text="this is the final sentence", rev=99,
                 is_final=True)
        got = _collect(d, seconds=2.0)
    finally:
        d.stop()
        pl.create_translator = d._orig_factory

    finals = [g for g in got if g[0] == 999]
    assert finals, f"定稿必须被翻译，实得 {got}"
    position = [g[0] for g in got].index(999)
    assert position <= 1, \
        f"定稿应插队到前列，实际排在第 {position + 1} 位：{[g[0] for g in got]}"
    _ok(f"定稿插队到第 {position + 1} 位返回")


# ======================================================
# 4. 精简提示词
# ======================================================
def test_compact_messages():
    tr = MockTranslator(target_lang="中文", source_lang="auto")
    msgs = tr.build_messages("Hello world")
    assert len(msgs) == 2 and msgs[0]["role"] == "system"
    assert msgs[1]["content"] == "Hello world", \
        "user 消息必须只有原文，指令都放 system（实测快 45%）"
    assert "中文" in msgs[0]["content"]

    tr2 = MockTranslator(target_lang="English", source_lang="中文")
    assert "中文" in tr2.build_messages("你好")[0]["content"], "指定源语言时应写入指令"
    _ok("build_messages 结构正确：指令在 system，user 只放原文")


# ======================================================
def main():
    groups = [
        ("自适应 VAD", [
            test_adaptive_vad_beats_fixed_threshold,
            test_adaptive_vad_quiet_room_unaffected,
            test_adaptive_vad_tracks_rising_noise,
        ]),
        ("流式切分器", [
            test_partials_then_final_same_utterance,
            test_rev_monotonic,
            test_max_segment_hard_cut,
            test_preroll_keeps_onset,
            test_partials_can_be_disabled,
            test_short_noise_discarded,
        ]),
        ("翻译派发器", [
            test_dispatcher_coalesces_stale_partials,
            test_dispatcher_dedups_identical_text,
            test_dispatcher_filters_tiny_partials,
            test_dispatcher_prioritises_finals,
        ]),
        ("精简提示词", [test_compact_messages]),
    ]

    failed = 0
    for title, tests in groups:
        print(f"\n[{title}]")
        for fn in tests:
            try:
                fn()
            except AssertionError as e:
                failed += 1
                print(f"  ❌ {fn.__name__}: {e}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"  💥 {fn.__name__}: {type(e).__name__}: {e}")

    print("\n" + ("=" * 46))
    print("全部通过 ✅" if not failed else f"失败 {failed} 项 ❌")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

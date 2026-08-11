"""
流式翻译优化 —— 单元/集成测试
------------------------------------------------
不依赖 GUI、不依赖网络，验证：
1. TextSplitter 长文本切分正确（不丢字、块大小受控、边界按标点）；
2. MockTranslator 流式逐字回传 + 取消可生效；
3. BaseTranslator.translate_stream 的非流式回退路径可用；
4. 关键模块可正常 import（语法无误）。

运行：python tests_stream.py
"""
import sys

from engine.text_splitter import TextSplitter
from engine.base import BaseTranslator, TranslationCancelled
from engine.mock import MockTranslator


def _ok(name):
    print(f"  ✅ {name}")


def test_splitter_short():
    s = TextSplitter(max_chars=800)
    assert s.split("你好，世界。") == ["你好，世界。"]
    assert s.split("") == []
    assert s.split("   ") == []
    _ok("短文本不切分 / 空文本返回空")


def test_splitter_long_no_loss():
    # 构造 ~4000 字长文（多段落 + 句号）
    para = "这是一个用于测试的句子，它包含中文标点。" * 20  # 每段约 400 字
    text = "\n\n".join([para] * 10)  # 10 段 ≈ 4000 字
    s = TextSplitter(max_chars=800)
    chunks = s.split(text)

    assert len(chunks) > 1, "长文应被切成多块"
    # 每块不显著超过 hard_max
    for c in chunks:
        assert len(c) <= s.hard_max + 5, f"块过大: {len(c)}"
    # 不丢字符：去掉空白后拼接应等于原文去空白
    joined = "".join(chunks).replace("\n", "").replace(" ", "")
    origin = text.replace("\n", "").replace(" ", "")
    assert joined == origin, "切分后字符发生丢失/错乱"
    _ok(f"长文切分为 {len(chunks)} 块，无字符丢失")


def test_splitter_hard_split():
    # 无标点超长串 → 硬切
    s = TextSplitter(max_chars=100)
    text = "a" * 500
    chunks = s.split(text)
    assert len(chunks) == 5
    assert all(len(c) <= 100 for c in chunks)
    _ok("无标点长串硬切正常")


def test_mock_stream():
    m = MockTranslator(target_lang="中文")
    received = []
    result = m.translate_stream(
        "Hello", on_chunk=received.append, should_cancel=lambda: False
    )
    # 逐字回传：chunk 数量应等于结果长度
    assert "".join(received) == result
    assert len(received) == len(result)
    assert "Hello" in result
    _ok(f"Mock 流式逐字回传（{len(received)} 个增量）")


def test_mock_cancel():
    m = MockTranslator(target_lang="中文")
    received = []
    # 收到 3 个字符后请求取消
    state = {"n": 0}

    def on_chunk(x):
        received.append(x)
        state["n"] += 1

    def should_cancel():
        return state["n"] >= 3

    try:
        m.translate_stream("A very long text " * 50, on_chunk, should_cancel)
        assert False, "取消未生效"
    except TranslationCancelled:
        pass
    assert len(received) <= 5, "取消后仍继续吐字过多"
    _ok(f"取消在 {len(received)} 字后生效")


def test_fallback_stream():
    # 自定义仅实现非流式的引擎，验证 translate_stream 回退整体回传
    class OnlySync(BaseTranslator):
        def _do_translate(self, text):
            return f"[SYNC]{text}"

    e = OnlySync()
    received = []
    result = e.translate_stream("hi", received.append, lambda: False)
    assert result == "[SYNC]hi"
    assert received == ["[SYNC]hi"], "回退应整体作为一个 chunk"
    _ok("非流式引擎自动回退（整体回传）")


def test_imports():
    import engine.worker  # noqa: F401
    import engine.openai_compatible  # noqa: F401
    _ok("engine.worker / openai_compatible 导入正常")


def main():
    tests = [
        test_splitter_short,
        test_splitter_long_no_loss,
        test_splitter_hard_split,
        test_mock_stream,
        test_mock_cancel,
        test_fallback_stream,
        test_imports,
    ]
    print("== 流式翻译优化测试 ==")
    failed = 0
    for t in tests:
        try:
            t()
        except AssertionError as e:
            failed += 1
            print(f"  ❌ {t.__name__}: {e}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"  💥 {t.__name__} 异常: {e}")
    print("-" * 40)
    if failed == 0:
        print("🎉 全部通过")
        return 0
    print(f"⚠️ {failed} 个测试失败")
    return 1


if __name__ == "__main__":
    sys.exit(main())

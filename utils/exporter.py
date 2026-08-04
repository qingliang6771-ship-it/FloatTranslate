"""
会议纪要导出工具
------------------------------------------------
统一处理会议记录的结构化数据 → Markdown / TXT / JSON 导出，
以及“一键复制”的纯文本生成。

记录条目结构 (record)::

    {
        "id": int,
        "time": "13:20:44",       # 人类可读时间戳
        "ts": 1785820844.5,        # Unix 时间戳
        "original": "原文...",
        "translation": "译文...",  # 可能为空（尚未翻译/失败）
    }
"""
import json
import time
from typing import List, Dict


def _fmt_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}小时{m}分{s}秒"
    if m:
        return f"{m}分{s}秒"
    return f"{s}秒"


def _stats(records: List[Dict], start_ts: float = None, end_ts: float = None):
    if not records:
        return {"count": 0, "start": "-", "duration": "-"}
    start = start_ts if start_ts else records[0].get("ts", 0)
    end = end_ts if end_ts else records[-1].get("ts", start)
    return {
        "count": len(records),
        "start": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(start)),
        "duration": _fmt_duration(end - start),
    }


# ---------------- Markdown ----------------
def to_markdown(records: List[Dict], title: str = "会议记录",
                start_ts: float = None, end_ts: float = None) -> str:
    st = _stats(records, start_ts, end_ts)
    lines = [
        f"# {title}",
        "",
        f"- **开始时间**：{st['start']}",
        f"- **时长**：{st['duration']}",
        f"- **片段数**：{st['count']}",
        "",
        "---",
        "",
    ]
    for r in records:
        original = (r.get("original") or "").strip()
        translation = (r.get("translation") or "").strip()
        lines.append(f"### 🕐 {r.get('time', '')}")
        lines.append("")
        lines.append(f"**原文**：{original}")
        lines.append("")
        if translation:
            lines.append(f"**译文**：{translation}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ---------------- TXT ----------------
def to_txt(records: List[Dict], bilingual: bool = True) -> str:
    lines = []
    for r in records:
        t = r.get("time", "")
        original = (r.get("original") or "").strip()
        translation = (r.get("translation") or "").strip()
        lines.append(f"[{t}] {original}")
        if bilingual and translation:
            lines.append(f"       ↳ {translation}")
    return "\n".join(lines) + "\n"


# ---------------- JSON ----------------
def to_json(records: List[Dict], title: str = "会议记录",
            start_ts: float = None, end_ts: float = None) -> str:
    st = _stats(records, start_ts, end_ts)
    payload = {
        "title": title,
        "start_time": st["start"],
        "duration": st["duration"],
        "count": st["count"],
        "records": records,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


# ---------------- 复制到剪贴板的纯文本 ----------------
def to_clipboard_text(records: List[Dict], mode: str = "bilingual") -> str:
    """
    mode: bilingual(双语) / original(仅原文) / translation(仅译文)
    """
    lines = []
    for r in records:
        original = (r.get("original") or "").strip()
        translation = (r.get("translation") or "").strip()
        if mode == "original":
            if original:
                lines.append(original)
        elif mode == "translation":
            if translation:
                lines.append(translation)
        else:  # bilingual
            if original:
                lines.append(original)
            if translation:
                lines.append(translation)
    return "\n".join(lines)


# ---------------- 写文件 ----------------
def save_to_file(path: str, records: List[Dict], fmt: str = "md",
                 title: str = "会议记录", start_ts: float = None,
                 end_ts: float = None) -> None:
    fmt = fmt.lower().lstrip(".")
    if fmt == "md" or fmt == "markdown":
        content = to_markdown(records, title, start_ts, end_ts)
    elif fmt == "json":
        content = to_json(records, title, start_ts, end_ts)
    else:  # txt
        content = to_txt(records)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)

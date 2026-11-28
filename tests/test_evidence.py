"""证据片段选择与脱敏的回归。"""

from __future__ import annotations

from bili_radar.evidence import redact_mentions, select_excerpts, split_sentences

MULTI = ("这个AI工具在整理会议纪要的时候确实省了不少时间，不过遇到特别长的文档就会明显慢下来，需要分段处理。"
         "另一个AI工具在代码补全上表现更稳，尤其是重复性重构任务，错误率明显更低一些，适合日常开发使用。"
         "不过AI工具的通病还是幻觉，关键数据和引用一定要自己再核对一遍，别直接照抄到正式文档里。")


def test_single_short_comment_is_skipped():
    spans, skipped = select_excerpts("这个AI工具很好用", "AI工具")
    assert spans == []
    assert skipped is True


def test_multi_hit_comment_collapses_to_one_window():
    spans, skipped = select_excerpts(MULTI, "AI工具")
    assert skipped is False
    assert len(spans) == 1
    start, end = spans[0]
    assert end - start <= 120


def test_partial_hit_keeps_only_hit_sentence():
    text = "前面都是废话。AI工具最怕胡说八道。"
    spans, skipped = select_excerpts(text, "AI工具")
    assert skipped is False
    assert len(spans) == 1
    start, end = spans[0]
    assert "AI工具最怕胡说八道" in text[start:end]
    assert "前面都是废话" not in text[start:end]


def test_mentions_are_redacted_with_mapping():
    sent, redactions = redact_mentions("合作请联系 @老王说AI 获取 AI工具模板")
    assert "@用户1" in sent
    assert "老王说AI" not in sent
    assert redactions == [{"original": "@老王说AI", "sent": "@用户1"}]


def test_sentence_split_keeps_order():
    assert [s for _, _, s in split_sentences("第一句。第二句！")] == ["第一句。", "第二句！"]

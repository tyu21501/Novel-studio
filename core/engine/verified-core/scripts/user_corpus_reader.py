#!/usr/bin/env python3
"""Read selected chapters from a user-supplied corpus locator manifest.

The command prints only chapters explicitly requested from local source files.
It does not persist prose. Forum-export footers are removed before inspection.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


HEADING_RE = re.compile(
    r"^\s*(?:正文\s*)?[第地]([0-9零〇一二兩两三四五六七八九十百千]+)章"
)
COMBINED_SECTION_CHAPTER_HEADING_RE = re.compile(
    r"^\s*(?:正文\s*)?第[0-9零〇一二兩两三四五六七八九十百千]+"
    r"(?:卷|部|集)\s+.+?\s+第[0-9零〇一二兩两三四五六七八九十百千]+章"
    r"(?:\s+\S.*)?\s*$"
)
BARE_SECTION_CHAPTER_HEADING_RE = re.compile(
    r"^\s*(?:正文\s*)?第[0-9零〇一二兩两三四五六七八九十百千]+"
    r"(?:卷|部|集)\s+第[0-9零〇一二兩两三四五六七八九十百千]+章"
    r"(?:\s+\S.*)?\s*$"
)
REPAIRED_MISSING_ZHANG_HEADING_RE = re.compile(
    r"^\s*正文\s*第([0-9零〇一二兩两三四五六七八九十百千]+)\s+\S"
)
FORUM_POST_RE = re.compile(r"^\d+#.*發表於")
TERMINAL_PARATEXT_RE = re.compile(
    r"^\s*(?:[（(]\s*)?(?:"
    r"P\.?S\.?\s*[:：]?|"
    r"下章更新|下一章更新|本章更新|更新(?:時間|或許|可能)|"
    r"今天已經更新一章|今天已经更新一章|明晚的更新|"
    r"作者(?:有話|有话)|求(?:推薦|推荐|月票|收藏)|"
    r"我要(?:推薦票|推荐票|月票)|"
    r"兄弟們期待下章|兄弟们期待下章|"
    r"兄弟們.*(?:節快樂|节快乐)|兄弟们.*(?:節快樂|节快乐)|"
    r"提醒下兄弟們.*(?:不更新|不要等)|提醒下兄弟们.*(?:不更新|不要等)|"
    r"明天不更新|"
    r"如果哪一天兄弟們看到更新了兩章|如果哪一天兄弟们看到更新了两章|"
    r"最近還是維持現狀|最近还是维持现状|"
    r"最近總是看到有人在書評區問|最近总是看到有人在书评区问|"
    r"書中寫的很清楚|书中写的很清楚|"
    r"後面還有一章|后面还有一章|"
    r"今天八月十五|"
    r"嗯嗯[，,]\s*說個消息|嗯嗯[，,]\s*说个消息|"
    r"感覺爽的話.*(?:投票|訂閱|订阅|推薦票|推荐票)|"
    r"(?:[*＊]{2})?未完.*(?:投票|票|支持)|"
    r"(?:看了|大家可以在)(?:書評區|书评区)|"
    r"有朋友指出.*(?:[Bb][Uu][Gg]|不應該|不应该)|"
    r"老娘召喚.*(?:回家|暫停|暂停)|"
    r"另[，,].*(?:書評區|书评区).*(?:手稿|預告|预告)|"
    r"順便說一下.*(?:週日|周日|加精)|"
    r"神墓中的謎題.*(?:書評區|书评区)|"
    r"特別在(?:書評區|书评区).*(?:加精|置頂|置顶)|"
    r"嗯嗯?[，,].*(?:推薦票|推荐票|精華|精华|加精)|"
    r"某人[—-]+她.*(?:出現|出现)|"
    r"嗯嗯[，,].*(?:書友|书友)|我(?:說|说)的是|"
    r"(?:以前)?神墓.*(?:推薦榜|推荐榜)|"
    r"希望.*(?:推薦票|推荐票|訂閱|订阅)|"
    r"鋪墊完畢.*(?:回歸|回归)主角線.*(?:等待觸發|等待触发)|"
    r"本(?:週|周).*(?:更新|沖榜|冲榜)|本集(?:將有|将有)"
    r")",
    re.IGNORECASE,
)
TERMINAL_FORUM_EDIT_RE = re.compile(
    r"^\s*\[\s*本帖(?:最後|最后)由.*(?:編輯|编辑)\s*\]\s*$"
)
TERMINAL_UPDATE_NOTE_RE = re.compile(
    r"^\s*[（(](?=[^）)]*(?:更|更新|推薦票|推荐票))"
    r"[^）)]*(?:這是|这是|昨天|今日|今天|抱歉|推薦票|推荐票)[^）)]*[）)]\s*$"
)
STANDALONE_SITE_PARATEXT_RE = re.compile(
    r"^\s*(?:"
    r"書友手打章節[，,]\s*轉載(?:請|清)保留[。.]?|"
    r"书友手打章节[，,]\s*转载请保留[。.]?|"
    r"看完後覺得好的請支持作者一票[！!。.]?|"
    r"看完后觉得好的请支持作者一票[！!。.]?|"
    r"如果覺得好[，,]\s*請投作者一票[！!。.]?|"
    r"如果觉得好[，,]\s*请投作者一票[！!。.]?"
    r")\s*$",
    re.IGNORECASE,
)
INLINE_SITE_MARKUP_RE = re.compile(
    r"(?:"
    r"【\s*www[.]整理收藏\s*】|www。|"
    r"[（(]?\s*手機看神墓\s*[,，]\s*[*＊]{2,}\s*文字版更新最快"
    r"[.。]\s*請支持手打\s*[,，]\s*進看書\s*[）)]?|"
    r"(?:會員|会员|書友|书友)手打|整理收藏"
    r")",
    re.IGNORECASE,
)
INLINE_AUTHOR_ASIDE_RE = re.compile(
    r"[（(][^（）()]{0,120}(?:後文|后文)[^（）()]{0,120}"
    r"(?:[Bb][Uu][Gg]|說明|说明)[^（）()]{0,120}[）)]"
)
PARATEXT_BLOCK_START_RE = re.compile(
    r"^\s*(?:"
    r"(?:說明|说明)(?:兩|两|[0-9一二三四五六七八九十]+)(?:點|点)\s*[:：]|"
    r"以下不(?:在)?收(?:費|费)(?:字數|字数)?|"
    r"以下是本文作者.*(?:採訪|采访)|"
    r"神墓中強者如林.*(?:哪一個|哪一个).*最強|"
    r"這兩天在合併章節|这两天在合并章节|"
    r"起點中文網歡迎廣大書友|起点中文网欢迎广大小说读者"
    r")",
    re.IGNORECASE,
)
LEADING_PARATEXT_START_RE = re.compile(
    r"^\s*(?:"
    r"推薦(?:朋友的)?一本書|推荐(?:朋友的)?一本书|"
    r"更正一下[，,].*(?:昨天|上一章).*(?:改正|更正)|"
    r"今天更新的這章|今天更新的这章|"
    r"之所以提醒|"
    r"現在我回來了|现在我回来了|"
    r"更新不會停止|更新不会停止"
    r")",
    re.IGNORECASE,
)
LEADING_SINGLE_PARATEXT_RE = re.compile(
    r"^\s*(?:"
    r"間斷性補一些的|间断性补一些的"
    r")",
    re.IGNORECASE,
)
AUTHOR_FACING_BLOCK_START_RE = re.compile(
    r"^\s*(?:"
    r"推薦(?:朋友的)?一本書|推荐(?:朋友的)?一本书|"
    r"嗯嗯?[，,].*(?:我回來|我回来|要票|呼喚票|呼唤票|加精|精華|精华)|"
    r"天大[，,].*老媽|天大[，,].*老妈|"
    r"在(?:書評區|书评区).*(?:精華樓|精华楼|精樓|精楼|加精)|"
    r"例行[，,].*(?:週末|周末)|"
    r"明天(?:星期|週|周).*(?:暫停|暂停|不更新)|"
    r"感覺.*《[^》]+》.*(?:不錯|不错|喜歡聽|喜欢听)|"
    r"兄弟們.*(?:神墓|支持|更新|惡搞|恶搞|票)|"
    r"好吧[，,].*(?:主角|更新|章)|"
    r"嗯[，,].*(?:投|票|更新|三江)|"
    r"小角色們.*BOSS|小角色们.*BOSS|"
    r"再傳這一章時我|再传这一章时我|"
    r"雨馨是一個非常重要的人物.*(?:幾章|回憶|揭曉)|"
    r"雨馨是一个非常重要的人物.*(?:几章|回忆|揭晓)"
    r")",
    re.IGNORECASE,
)
DECORATIVE_SEPARATOR_RE = re.compile(r"^\s*[※＊*~～#＃]{4,}\s*$")
VOLUME_END_RE = re.compile(
    r"^\s*[（(]?第[0-9零〇一二兩两三四五六七八九十百千]+部\s*完[）)]?\s*$"
)
VOLUME_SUMMARY_RE = re.compile(
    r"^\s*第[0-9零〇一二兩两三四五六七八九十百千]+部\s*(?:總結|总结)\s*$"
)


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def clean_lines(lines: list[str]) -> list[str]:
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and (
        HEADING_RE.match(lines[0])
        or COMBINED_SECTION_CHAPTER_HEADING_RE.match(lines[0])
        or BARE_SECTION_CHAPTER_HEADING_RE.match(lines[0])
        or REPAIRED_MISSING_ZHANG_HEADING_RE.match(lines[0])
    ):
        lines.pop(0)
        while lines and not lines[0].strip():
            lines.pop(0)
    while lines and STANDALONE_SITE_PARATEXT_RE.match(lines[0].strip()):
        lines.pop(0)
        while lines and not lines[0].strip():
            lines.pop(0)
    while lines and LEADING_SINGLE_PARATEXT_RE.match(lines[0].strip()):
        lines.pop(0)
        while lines and not lines[0].strip():
            lines.pop(0)
    if lines and LEADING_PARATEXT_START_RE.match(lines[0].strip()):
        separator_index = next(
            (
                index
                for index, line in enumerate(lines[:40])
                if DECORATIVE_SEPARATOR_RE.match(line.strip())
            ),
            None,
        )
        if separator_index is not None:
            lines = lines[separator_index + 1 :]
            while lines and not lines[0].strip():
                lines.pop(0)
    body: list[str] = []
    for line in lines:
        if STANDALONE_SITE_PARATEXT_RE.match(line.strip()):
            continue
        cleaned_line = INLINE_SITE_MARKUP_RE.sub("", line)
        cleaned_line = INLINE_AUTHOR_ASIDE_RE.sub("", cleaned_line)
        stripped = cleaned_line.strip()
        if not body and LEADING_SINGLE_PARATEXT_RE.match(stripped):
            continue
        if not stripped and line.strip():
            continue
        if AUTHOR_FACING_BLOCK_START_RE.match(stripped):
            previous_index = len(body) - 1
            while previous_index >= 0 and not body[previous_index].strip():
                previous_index -= 1
            if (
                previous_index >= 0
                and DECORATIVE_SEPARATOR_RE.match(body[previous_index].strip())
            ):
                body = body[:previous_index]
                break
        if PARATEXT_BLOCK_START_RE.match(stripped):
            while body and not body[-1].strip():
                body.pop()
            if body and DECORATIVE_SEPARATOR_RE.match(body[-1]):
                body.pop()
            break
        if (
            stripped == "UID"
            or FORUM_POST_RE.match(stripped)
            or VOLUME_END_RE.match(stripped)
            or VOLUME_SUMMARY_RE.match(stripped)
        ):
            break
        body.append(cleaned_line.rstrip())
    while body and not body[-1].strip():
        body.pop()
    while body and (
        TERMINAL_PARATEXT_RE.match(body[-1].strip())
        or TERMINAL_FORUM_EDIT_RE.match(body[-1].strip())
        or TERMINAL_UPDATE_NOTE_RE.match(body[-1].strip())
        or DECORATIVE_SEPARATOR_RE.match(body[-1].strip())
    ):
        body.pop()
        while body and not body[-1].strip():
            body.pop()
    return body


def metrics(lines: list[str]) -> dict[str, Any]:
    paragraphs = [line.strip() for line in lines if line.strip()]
    lengths = [len(re.sub(r"\s+", "", paragraph)) for paragraph in paragraphs]
    characters = sum(lengths)
    return {
        "paragraphs": len(paragraphs),
        "characters_nonspace": characters,
        "average_characters_per_paragraph": round(characters / len(paragraphs), 1) if paragraphs else 0,
        "short_paragraph_ratio_le_10": round(sum(length <= 10 for length in lengths) / len(lengths), 3) if lengths else 0,
        "long_paragraph_ratio_ge_60": round(sum(length >= 60 for length in lengths) / len(lengths), 3) if lengths else 0,
        "dialogue_lead_ratio": round(
            sum(paragraph.startswith(("“", "「", "『")) for paragraph in paragraphs) / len(paragraphs), 3
        ) if paragraphs else 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--chapter", type=int, action="append", required=True)
    parser.add_argument("--metrics-only", action="store_true")
    args = parser.parse_args()
    manifest = load_json(args.manifest)
    chapter_by_number = {
        int(item["chapter_number"]): item for item in manifest.get("chapters", [])
    }
    segment_by_label = {
        item["source_label"]: item for item in manifest.get("segments", [])
    }
    for number in args.chapter:
        locator = chapter_by_number.get(number)
        if locator is None:
            print(f"CHAPTER {number}: NOT INDEXED")
            continue
        segment = segment_by_label[locator["source_label"]]
        source = args.source_dir / locator["source_label"]
        decoded = source.read_bytes().decode(segment["encoding"], errors="replace")
        source_lines = decoded.splitlines()
        lines = clean_lines(
            source_lines[int(locator["line_start"]) - 1 : int(locator["line_end"])]
        )
        source_position = ""
        if locator.get("source_chapter_number") is not None:
            section = locator.get("source_section_title") or "未標部名"
            section_number = locator.get("source_section_number")
            section_type = locator.get("source_section_type") or "部"
            section_label = (
                f"第{section_number}{section_type} {section}"
                if section_number
                else section
            )
            source_position = (
                f" | source: {section_label} / local chapter "
                f"{locator['source_chapter_number']}"
            )
        print(
            f"===== CHAPTER {number} {locator.get('title') or ''} | "
            f"{json.dumps(metrics(lines), ensure_ascii=False)}{source_position} ====="
        )
        if not args.metrics_only:
            print("\n".join(lines))
            print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

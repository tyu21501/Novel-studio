#!/usr/bin/env python3
"""Report contract-neutral deterministic prose signals for a fiction chapter.

This script does not grade literary quality and never edits the source file.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path


SIGNAL_PATTERNS = {
    "realization_formula": r"(?:這一刻|这一刻|這時候|这时候).{0,10}(?:終於明白|终于明白|真正意識到|真正意识到)",
    "stock_expression": r"(?:嘴角勾起|眸光一凝|目光一凝|眼底閃過|眼底闪过|神色複雜|神色复杂)",
    "abstract_atmosphere": r"(?:空氣彷彿凝固|空气仿佛凝固|時間彷彿停止|时间仿佛停止|難以言喻|难以言喻)",
    "contrast_construction": r"(?:不是.{1,24}[，,]\s*而是|[與与]其說.{1,24}[，,]\s*不如說)",
    "bare_response_phrase": r"(?:沒有人回答|没有人回答|他沒有回答|他没有回答|他只是看著|他只是看着)",
    "qualifier_cluster": r"(?:微微|緩緩|缓缓|悄然|下意識|下意识|不由得|忍不住)",
}

PUNCTUATION_PATTERNS = {
    "em_dash": r"[\u2014\u2015\u2e3a\u2e3b]+",
    "ellipsis": r"……|\.\.\.",
    "semicolon": r"[；;]",
}

THREE_PART_PATTERNS = {
    "three_item_enumeration": (
        r"[^，。！？；\n]{1,18}、"
        r"[^，。！？；\n]{1,18}、"
        r"[^，。！？；\n]{1,18}"
    ),
    "ordered_three_step": (
        r"(?:首先|第一(?:步|點|点|項|项|個|个)?)"
        r".{0,100}?"
        r"(?:其次|第二(?:步|點|点|項|项|個|个)?)"
        r".{0,100}?"
        r"(?:最後|最后|第三(?:步|點|点|項|项|個|个)?)"
    ),
    "negative_reveal_triplet": (
        r"(?:不是|不靠|不為|不为)[^，。！？；\n]{1,30}[，；]"
        r"\s*(?:不是|不靠|不為|不为)[^，。！？；\n]{1,30}[，；]"
        r"\s*(?:而是|只是|只靠|只為|只为|真正)"
    ),
}

QUOTABLE_PATTERNS = {
    "not_x_but_y_maxim": (
        r"(?:真正的|真正能|所謂|所谓)[^。！？!?\n]{1,36}"
        r"(?:從來不是|从来不是|不在於|不在于|不是)"
        r"[^。！？!?\n]{1,36}(?:而是|才是|在於|在于)"
    ),
    "universal_maxim": (
        r"(?:人生|命運|命运|人心|這世上|这世上|這個世界|这个世界|強者|强者|弱者)"
        r"[^。！？!?\n]{0,42}"
        r"(?:總是|总是|永遠|永远|從來|从来|才是|不過是|不过是|無非|无非)"
    ),
}

ABSTRACT_QUOTABLE_TERMS = (
    "人生",
    "命運",
    "命运",
    "人心",
    "世界",
    "成長",
    "成长",
    "成熟",
    "真相",
    "正義",
    "正义",
    "自由",
    "希望",
    "絕望",
    "绝望",
    "孤獨",
    "孤独",
    "勇氣",
    "勇气",
    "強者",
    "强者",
    "弱者",
    "代價",
    "代价",
)

QUOTABLE_MARKERS = (
    "真正",
    "從來不是",
    "从来不是",
    "永遠",
    "永远",
    "總是",
    "总是",
    "才是",
    "不過是",
    "不过是",
    "無非",
    "无非",
    "注定",
)

DIALOGUE_START = tuple("「『\"“")
SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?])")
SENTENCE_MATCH = re.compile(r"[^。！？!?\n]+[。！？!?]+[」』”’\"']*")
HOUSE_SHORT_SENTENCE_LIMIT = 12


def nonspace_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def content_chars(text: str) -> str:
    return "".join(
        char
        for char in text
        if not char.isspace() and unicodedata.category(char)[0] not in {"P", "S", "Z"}
    )


def content_len(text: str) -> int:
    return len(content_chars(text))


def line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def compact_excerpt(text: str, limit: int = 80) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    return compact if len(compact) <= limit else compact[: limit - 1] + "…"


def paragraphs(text: str) -> list[str]:
    return [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def sentences(text: str) -> list[str]:
    return [s.strip() for s in SENTENCE_SPLIT.split(text) if s.strip()]


def sentence_records(text: str) -> list[dict[str, int | str]]:
    records: list[dict[str, int | str]] = []
    for match in SENTENCE_MATCH.finditer(text):
        raw = match.group().strip()
        length = content_len(raw)
        if not raw or not length:
            continue
        records.append(
            {
                "line": line_number(text, match.start()),
                "offset": match.start(),
                "text": compact_excerpt(raw),
                "content_length": length,
                "content": content_chars(raw),
            }
        )
    return records


def regex_hits(text: str, patterns: dict[str, str]) -> list[dict[str, int | str]]:
    hits: list[dict[str, int | str]] = []
    for category, pattern in patterns.items():
        for match in re.finditer(pattern, text, flags=re.DOTALL):
            hits.append(
                {
                    "category": category,
                    "line": line_number(text, match.start()),
                    "text": compact_excerpt(match.group()),
                }
            )
    return hits


def dedupe_hits(hits: list[dict[str, int | str]]) -> list[dict[str, int | str]]:
    unique: list[dict[str, int | str]] = []
    seen: set[tuple[object, ...]] = set()
    for hit in hits:
        key = (hit.get("category"), hit.get("line"), hit.get("text"))
        if key not in seen:
            unique.append(hit)
            seen.add(key)
    return unique


def find_three_part_hits(
    text: str,
    records: list[dict[str, int | str]],
) -> list[dict[str, int | str]]:
    hits = regex_hits(text, THREE_PART_PATTERNS)
    for first, second, third in zip(records, records[1:], records[2:]):
        contents = [str(first["content"]), str(second["content"]), str(third["content"])]
        lengths = [int(first["content_length"]), int(second["content_length"]), int(third["content_length"])]
        if (
            all(8 <= length <= 60 for length in lengths)
            and max(lengths) - min(lengths) <= 6
            and len({content[:2] for content in contents}) == 1
        ):
            hits.append(
                {
                    "category": "parallel_three_sentence_cadence",
                    "line": int(first["line"]),
                    "text": compact_excerpt(
                        f"{first['text']} {second['text']} {third['text']}"
                    ),
                }
            )
    return dedupe_hits(hits)


def find_quotable_hits(text: str) -> list[dict[str, int | str]]:
    hits = regex_hits(text, QUOTABLE_PATTERNS)
    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped:
            length = content_len(stripped)
            has_term = any(term in stripped for term in ABSTRACT_QUOTABLE_TERMS)
            has_marker = any(marker in stripped for marker in QUOTABLE_MARKERS)
            sentence_endings = len(re.findall(r"[。！？!?]", stripped))
            if 13 <= length <= 48 and has_term and has_marker and sentence_endings == 1:
                hits.append(
                    {
                        "category": "standalone_abstract_maxim",
                        "line": line_number(text, offset),
                        "text": compact_excerpt(stripped),
                    }
                )
        offset += len(line)
    return dedupe_hits(hits)


def find_short_runs(paras: list[str], limit: int = 12, run_length: int = 5) -> list[dict[str, int]]:
    hits: list[dict[str, int]] = []
    start = None
    for i, para in enumerate(paras):
        if nonspace_len(para) <= limit:
            start = i if start is None else start
        elif start is not None:
            if i - start >= run_length:
                hits.append({"start_paragraph": start + 1, "end_paragraph": i})
            start = None
    if start is not None and len(paras) - start >= run_length:
        hits.append({"start_paragraph": start + 1, "end_paragraph": len(paras)})
    return hits


def audit(
    text: str,
    min_chars: int | None,
    max_chars: int | None,
    short_limit: int = 12,
    short_run: int = 5,
    long_paragraph: int = 120,
) -> dict:
    paras = paragraphs(text)
    sents = sentences(text)
    sent_records = sentence_records(text)
    para_lengths = [nonspace_len(p) for p in paras]
    sent_lengths = [nonspace_len(s) for s in sents]
    dialogue_count = sum(p.lstrip().startswith(DIALOGUE_START) for p in paras)
    repeated = [
        {"text": sentence, "count": count}
        for sentence, count in Counter(sents).most_common()
        if count > 1 and nonspace_len(sentence) >= 8
    ]
    signals = {
        name: len(re.findall(pattern, text))
        for name, pattern in SIGNAL_PATTERNS.items()
    }
    punctuation = {
        name: len(re.findall(pattern, text))
        for name, pattern in PUNCTUATION_PATTERNS.items()
    }
    em_dash_hits = regex_hits(text, {"em_dash": PUNCTUATION_PATTERNS["em_dash"]})
    short_sentence_hits = [
        {
            "category": "short_sentence",
            "line": int(record["line"]),
            "text": str(record["text"]),
            "content_length": int(record["content_length"]),
        }
        for record in sent_records
        if int(record["content_length"]) <= HOUSE_SHORT_SENTENCE_LIMIT
    ]
    three_part_hits = find_three_part_hits(text, sent_records)
    quotable_hits = find_quotable_hits(text)
    house_violations = {
        "em_dash": em_dash_hits,
        "short_sentence": short_sentence_hits,
        "three_part_structure": three_part_hits,
        "quotable_line": quotable_hits,
    }
    house_passes = not any(house_violations.values())
    char_count = nonspace_len(text)
    in_range = (min_chars is None or char_count >= min_chars) and (
        max_chars is None or char_count <= max_chars
    )
    return {
        "characters_non_whitespace": char_count,
        "target_range": {
            "min": min_chars,
            "max": max_chars,
            "specified": min_chars is not None or max_chars is not None,
            "in_range": in_range,
        },
        "paragraphs": len(paras),
        "sentences": len(sents),
        "average_paragraph_length": round(sum(para_lengths) / len(para_lengths), 1) if para_lengths else 0,
        "average_sentence_length": round(sum(sent_lengths) / len(sent_lengths), 1) if sent_lengths else 0,
        "dialogue_paragraphs": dialogue_count,
        "dialogue_paragraph_ratio": round(dialogue_count / len(paras), 3) if paras else 0,
        "paragraph_thresholds": {
            "short_limit": short_limit,
            "short_run": short_run,
            "long_paragraph": long_paragraph,
        },
        "short_paragraph_count": sum(length <= short_limit for length in para_lengths),
        "long_paragraphs": [i + 1 for i, length in enumerate(para_lengths) if length >= long_paragraph],
        "short_paragraph_runs": find_short_runs(paras, short_limit, short_run),
        "contextual_signal_counts": signals,
        "punctuation_counts": punctuation,
        "repeated_sentences": repeated[:20],
        "style_signals": {
            "policy_scope": "advisory_unless_project_contract_adopts_rule",
            "short_sentence_limit": HOUSE_SHORT_SENTENCE_LIMIT,
            "clear": house_passes,
            "violation_counts": {
                name: len(hits) for name, hits in house_violations.items()
            },
            "violations": house_violations,
        },
    }


def human_report(path: Path, result: dict) -> str:
    target = result["target_range"]
    lines = [
        f"檔案：{path}",
        (
            f"非空白字元：{result['characters_non_whitespace']}"
            if not target["specified"]
            else (
                f"非空白字元：{result['characters_non_whitespace']}"
                f"（目標 {target['min'] if target['min'] is not None else '不限'}至"
                f"{target['max'] if target['max'] is not None else '不限'}；"
                f"{'符合' if target['in_range'] else '不符合'}）"
            )
        ),
        f"段落／句子：{result['paragraphs']}／{result['sentences']}",
        f"平均段長／句長：{result['average_paragraph_length']}／{result['average_sentence_length']}",
        f"對話段落：{result['dialogue_paragraphs']}（{result['dialogue_paragraph_ratio']:.1%}）",
        (
            f"短段（≤{result['paragraph_thresholds']['short_limit']}）：{result['short_paragraph_count']}；"
            f"長段（≥{result['paragraph_thresholds']['long_paragraph']}）：{len(result['long_paragraphs'])}"
        ),
    ]
    if result["short_paragraph_runs"]:
        runs = ", ".join(f"{r['start_paragraph']}至{r['end_paragraph']}" for r in result["short_paragraph_runs"])
        lines.append(f"連續短段警示：{runs}")
    active_signals = {k: v for k, v in result["contextual_signal_counts"].items() if v}
    lines.append("上下文檢查訊號：" + (json.dumps(active_signals, ensure_ascii=False) if active_signals else "未命中"))
    lines.append("標點統計：" + json.dumps(result["punctuation_counts"], ensure_ascii=False))
    if result["repeated_sentences"]:
        lines.append("重複句：" + json.dumps(result["repeated_sentences"], ensure_ascii=False))
    style = result["style_signals"]
    lines.append("契約化文風訊號：" + json.dumps(style["violation_counts"], ensure_ascii=False))
    for category, hits in style["violations"].items():
        if hits:
            lines.append(f"{category}：" + json.dumps(hits[:20], ensure_ascii=False))
    lines.append("注意：這些項目只作定位訊號；只有專案或任務契約明示採用的規則才能阻擋交付。")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chapter", type=Path)
    parser.add_argument("--min-chars", type=int, help="optional minimum non-whitespace character count")
    parser.add_argument("--max-chars", type=int, help="optional maximum non-whitespace character count")
    parser.add_argument("--short-limit", type=int, default=12)
    parser.add_argument("--short-run", type=int, default=5)
    parser.add_argument("--long-paragraph", type=int, default=120)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    text = args.chapter.read_text(encoding="utf-8")
    result = audit(
        text,
        args.min_chars,
        args.max_chars,
        args.short_limit,
        args.short_run,
        args.long_paragraph,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else human_report(args.chapter, result))


if __name__ == "__main__":
    main()

"""作者設定主檔的唯讀解析（§5.1／§5.2）：條目、索引行、輪次、分類列、狀態證據與問題清單。

純函式、只用標準函式庫、不寫任何檔案，也不改寫作者主檔。輸出的 inventory 只含條目／索引標題、
原始狀態欄（含〔〕標記內文）與表格第一欄，不含其他正文；作者排除的頁籤只收集編號與行號。
狀態與編號的對應只依固定文法；文法以外的狀態寫法、近似條目標題（near_miss_heading_match 的三種寫法）與證據衝突
都成為帶行號的問題（issue），不靜默對應或覆寫。不像條目標題的其他二級小節屬於所在條目的內容區段。
編號比對不計前導零（canonical_id），條目、索引行與分類列引用一致。除 StudioCoreError 外不丟出其他例外。

主檔格式逐份判定（inventory 的 format）：有 3.x 段落項目標題（去除粗體標記與反斜線跳脫後為「一、標題【正式】」、
「…【試用】」或「…【正式／試用】」）且沒有 2.x 條目標題時為 3.x-sections，每個「中文數字、標題」一、二級標題是一個
設定項目，鍵為「章節代號/中文數字」（章節是所在的一級標題「NN｜標題」）；兩種標題並存時為 mixed，整份不讀入並列出
MASTER_FORMAT_MIXED；其餘照舊以 2.x 規則（2.x-entries）解析。3.x 的狀態只看標題結尾的【…】：正式 → approved、
試用 → dynamic；正式／試用 → 狀態為空並列出需確認的 SECTION_STATUS_MIXED；沒有標記的補充段落 → 狀態為空並列出
警告 SECTION_ADDENDUM。正式、試用不是 2.x 狀態詞，2.x 文法不變。

主要介面：
- ``scan(project_root, config_or_sources) -> inventory``
- ``scan_context(context)``：使用 author_sources.prepare 的結果（同一份已讀位元組）。
- ``parse_status(text, notes)``：§5.2 固定狀態文法。
- 登錄用輔助：``lookup``、``item_for_key``、``normalize_title``、``bigram_jaccard``、``similar_titles``、
  ``select_round``、``relevant_issues``、``make_issue``、``ISSUE_SEVERITY``、``canonical_id``、``other_spellings``、
  ``near_miss_issues``、``lookup_index``。
- 3.x 段落格式：``parse_section_status``、``section_item_parts``、``section_heading_code``、``FORMAT_2X``／``FORMAT_3X``／
  ``FORMAT_MIXED``。
"""
from __future__ import annotations

import bisect
from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
import math
import re
import unicodedata
from typing import Any, Callable, Iterable, Sequence

from runtime.studio import author_sources
from runtime.studio.studio_core import StudioCoreError, canonical_json_bytes


INVENTORY_SCHEMA_VERSION = 1
INVENTORY_KIND = "setting-master-inventory"

STATUS_WORDS = ("已確認", "沿用接受", "試用中", "候選", "已撤回")
STATUS_BY_WORD = {
    "已確認": "approved",
    "沿用接受": "approved",
    "試用中": "dynamic",
    "候選": "candidate",
    "已撤回": "withdrawn",
}
STATUS_VALUES = ("approved", "dynamic", "candidate", "withdrawn")
# "mixed" is the 3.x-sections marker 【正式／試用】: both words at once, so the status stays null for the author to decide
STATUS_STATES = ("determined", "ambiguous", "absent", "reserved", "conflict", "mixed")

# Master formats (inventory["format"]); see the module docstring.
FORMAT_2X = "2.x-entries"
FORMAT_3X = "3.x-sections"
FORMAT_MIXED = "mixed"
MASTER_FORMATS = (FORMAT_2X, FORMAT_3X, FORMAT_MIXED)
# 3.x-sections status words, read only from the 【…】 at the end of a 3.x item heading; they are not 2.x status words.
SECTION_STATUS_BY_WORD = {"正式": "approved", "試用": "dynamic"}
SECTION_NUMERALS = "〇零一二三四五六七八九十百千"
SECTION_NUMERAL_MAX_CHARS = 12
# The section code of an item before any 3.x section heading (like the untabbed `_` of row keys).
NO_SECTION_CODE = "_"
SECTION_FORM = "3.x-section"
# Documentation only: what a registered status would mean for generation (not projected in this change).
GENERATION_MAPPING = {"approved": "hard", "dynamic": "adaptive"}
RESERVED_MARKER = "作者保留"
CARRIED_NOTE = "主檔未載明來源輪次"
STATUS_COLUMN = "採用狀態"
# Status separators: the four of SPEC §5.2 plus the fullwidth bar the author writes inside entry markers
# (〔試用中｜2.4拍板〕). The ASCII bar is not one: it splits Markdown table cells.
SEPARATORS = "／，；、｜"
_SEPARATOR_CLASS = "[" + SEPARATORS + "]"

STATUS_TEXT_MAX_CHARS = 200
CITATION_TEXT_MAX_CHARS = 2_000
RANGE_EXPANSION_MAX = 1_000
# REG3-05: one table row reads at most this many distinct cited ids (first cell and status cell together); more is a
# ROW_SHAPE acknowledgement ('citation-overflow'), so a 2,000-character cell of ranges cannot make a scan quadratic.
CITED_IDS_MAX = RANGE_EXPANSION_MAX
# REG3-05: ROW_CITES_UNKNOWN_ID lists at most this many ids in raw, then {"total": n}.
UNKNOWN_IDS_RAW_MAX = 100
NEAR_DUPLICATE_THRESHOLD = 0.5
NEAR_DUPLICATE_MAX_PAIRS = 2_000
# Budget of the near-duplicate search: candidate-gathering steps and comparisons together (REG3-05).
NEAR_DUPLICATE_MAX_COMPARISONS = 2_000_000
# REG3-05: title similarity (bigram Jaccard) looks at the first 200 normalised characters of a title.
TITLE_BIGRAM_CHARS = 200
ISSUE_LINES_MAX = 500
SIMILAR_LIMIT = 5

# Severity table (§5.1). Registry-diff and selection codes are reserved here for the registry layer.
ISSUE_SEVERITY = {
    # error — global ones block every write; key-scoped ones block writes that select the keys
    "TAB_HEADING_NOT_FOUND": "error",
    "TAB_ORDER": "error",
    "TAB_CODE_DUPLICATE": "error",
    "EXCLUDED_TAB_UNDECLARED": "error",
    "MASTER_UNREADABLE": "error",
    "AUTHOR_SOURCES_INVALID": "error",
    "DUPLICATE_DEFINITION": "error",
    "ROW_KEY_DUPLICATE": "error",
    "INDEX_WITHOUT_DETAIL": "error",
    "DETAIL_ONLY_IN_EXCLUDED": "error",
    "ROUND_HEADING_DUPLICATE": "error",
    "SETTING_REGISTRY_TAMPERED": "error",  # registry layer (setting_registry): a broken receipt chain refuses every write
    # 3.x item headings and 2.x entry headings in one master: nothing is read (global, parsed false)
    "MASTER_FORMAT_MIXED": "error",
    # ack — must be acknowledged by issue_id for a write that selects the keys (global ones: every write)
    "STATUS_CONFLICT": "ack",
    "DUPLICATE_TITLE": "ack",
    # REGISTRY-01: an H1/H2 line that looks like an entry heading but misses the fixed grammar; keys = its id and the
    # entry whose block it would otherwise extend; also relevant to --baseline and to rounds covering its numeric id.
    "ENTRY_HEADING_NEAR_MISS": "ack",
    "INDEX_TITLE_MISMATCH": "ack",
    "INDEX_TAB_MISMATCH": "ack",
    "ROW_SHAPE": "ack",
    "TAB_SPAN_SUSPECT": "ack",
    "STATUS_TABLE_HEADER": "ack",
    "ROUND_SIZE": "ack",
    "ROUND_INDEX_MISSING": "ack",
    "ROUND_MEMBERS_MISMATCH": "ack",
    "STATUS_TRANSITION": "ack",
    "REGISTERED_IDENTITY_CHANGED": "ack",
    "REGISTERED_KEY_MISSING": "ack",
    # 3.x item marked 【正式／試用】: the author decides which; never guessed (status null)
    "SECTION_STATUS_MIXED": "ack",
    # warn — listed, decide nothing; such keys register with status null
    "STATUS_AMBIGUOUS": "warn",
    "STATUS_ABSENT": "warn",
    "STATUS_MIXED_EVIDENCE": "warn",
    "NEAR_DUPLICATE_TITLE": "warn",
    "ROW_CITES_UNKNOWN_ID": "warn",
    "NAV_CODE_UNDECLARED": "warn",
    "REFERENCES_EXCLUDED_TAB": "warn",
    "REGISTERED_BLOCK_CHANGED": "warn",
    "EXCLUDED_SINCE_REGISTRATION": "warn",
    "REGISTRY_HEAD_BEHIND": "warn",
    # REG3-06: setting-scan and the dry run name an existing .studio/operation-locks/project.lock (a live writer holds
    # the same file, so this only warns: never blocks, never enters plan_sha256 or a receipt)
    "PROJECT_WRITE_LOCK_PRESENT": "warn",
    "BOM_PRESENT": "warn",
    # 3.x item without a status marker (an addendum such as `二十、…（v9.1）`): status null
    "SECTION_ADDENDUM": "warn",
}
REGISTRY_ISSUE_CODES = frozenset({
    "STATUS_TRANSITION", "REGISTERED_IDENTITY_CHANGED", "REGISTERED_KEY_MISSING", "REGISTERED_BLOCK_CHANGED",
    "EXCLUDED_SINCE_REGISTRATION", "REGISTRY_HEAD_BEHIND", "SETTING_REGISTRY_TAMPERED", "PROJECT_WRITE_LOCK_PRESENT",
})
SELECTION_ISSUE_CODES = frozenset({"ROUND_HEADING_DUPLICATE", "ROUND_SIZE", "ROUND_INDEX_MISSING", "ROUND_MEMBERS_MISMATCH"})

_ID_ITEM = r"(?:[A-Z]+-[0-9]{2,3}|[0-9]+|[A-Z])"
_STATUS_ID_LIST = _ID_ITEM + r"(?:–" + _ID_ITEM + r")?(?:、" + _ID_ITEM + r"(?:–" + _ID_ITEM + r")?)*"
_TAB_TOKEN = r"[0-9A-Za-z][0-9A-Za-z-]{0,15}"
_BUILTIN_NOTE_PATTERNS = (
    r"尚未採用",
    r"細項暫緩",
    r"詳見" + _TAB_TOKEN + r"頁",
    r"框架見" + _TAB_TOKEN + r"頁",
    r"[0-9]+(?:\.[0-9]+)*修訂",
)
# A decision record of the author's version log (2.4拍板, 2.5重規劃拍板). It may follow a decided status only: a
# candidate is undecided by definition, so 候選｜2.4拍板 stays ambiguous (like 取代, which only follows 已撤回).
_DECISION_RECORD_NOTE = r"[0-9]+(?:\.[0-9]+)*(?:重規劃)?拍板"
_CITE_LIST = _ID_ITEM + r"(?:[–、與]" + _ID_ITEM + r")*"
_CITE_LIST_RE = re.compile(_CITE_LIST)
_STATUS_PRE_CITE_RE = re.compile(r"候選(" + _CITE_LIST + r")(?![0-9A-Za-z])")
_STATUS_POST_CITE_RE = re.compile(r"(?<![0-9A-Za-z.\-])(" + _CITE_LIST + r")候選")
_RANGE_TOKEN_RE = re.compile(r"(?<![0-9A-Za-z.\-])([0-9]+)–([0-9]+)(?![0-9]|\.[0-9])")
_INDEX_LINE_RE = re.compile(r"(" + author_sources.ENTRY_ID_PATTERN + r")｜(.*)")
_MARKER_TAIL_RE = re.compile(r"(.*?)〔([^〔〕]*)〕")
_TAB_POINTER_RE = re.compile(r"(?:詳見|框架見)(" + _TAB_TOKEN + r")頁")
_TRIAL_LINE_RE = re.compile(r"試用\s?[0-9]+｜")
_CPWI_LINE_RE = re.compile(r"[CPWI][0-9]{2,3}｜")
_ALTERNATIVE_LINE_RE = re.compile(r"[0-9]+．")
_DELIMITER_CELL_RE = re.compile(r":?-+:?")
_NAV_TOKEN_RE = re.compile(r"([0-9A-Za-z][0-9A-Za-z-]{0,15})\s+\S")
_WHITESPACE_RE = re.compile(r"\s+")
_ROUND_LABEL_RE = re.compile(r"([0-9]{1,9})[–-]([0-9]{1,9})")
_PREFIXED_ID_RE = re.compile(r"([A-Z]+)-([0-9]+)")
# A whole token that could name a tab code (REFERENCES_EXCLUDED_TAB): a maximal run of code characters, case-insensitive.
_CODE_TOKEN_RE = re.compile(r"(?<![0-9A-Za-z-])[0-9A-Za-z-]+(?![0-9A-Za-z-])", re.IGNORECASE)
# REGISTRY-01 near-miss entry headings: after removing Cf characters, mapping lookalike vertical bars to '|' and NFKC,
# an ATX-like line (any leading whitespace, 1–6 '#', optional whitespace) whose text starts with an id-like token
# (digits, one letter, or letters-dash-digits; any case) followed by optional whitespace and a bar.
_NEAR_MISS_BARS = frozenset("｜|︱丨│∣￨❘┃")
_NEAR_MISS_RE = re.compile(r"\s*(#{1,6})\s*([0-9]+|[A-Za-z]|[A-Za-z]+-[0-9]+)\s*\|")
# REG3-02: the legacy H1 form `# 候選 <A-Z>｜…` with the same folding (one letter only, so 候選 EF／候選 1／候選｜ stay prose).
_LEGACY_NEAR_MISS_RE = re.compile(r"\s*(#{1,6})\s*候選\s*([A-Za-z])\s*\|")
# REG3-03: an H1/H2 line that starts with an id-like token followed by something other than a bar (another separator,
# a space or the title itself) and ends with a status marker 〔…〕 that the fixed grammar determines (or 作者保留).
# A token followed by an EN DASH range (`## 75–84 …`) is a range heading, never a near miss.
_MARKED_NEAR_MISS_RE = re.compile(r"\s*(#{1,2})(?!#)\s*([0-9]+|[A-Za-z]|[A-Za-z]+-[0-9]+)(?![0-9A-Za-z|])(?!–[0-9])")
_NEAR_MISS_SCAN_CHARS = 160
# 3.x-sections grammar, applied with fullmatch to heading text after author_sources.heading_plain_text (bold markers and
# backslash escapes removed): a section is an H1 `NN｜title` (two digits and an optional letter, e.g. 01, 15B); an item is
# an H1/H2 `<Chinese numeral>、title` whose last 【…】 is its status marker (no marker: an addendum).
_SECTION_HEADING_RE = re.compile(r"([0-9]{1,3}[A-Za-z]?)｜(.*\S.*)")
_SECTION_ITEM_RE = re.compile(r"([" + SECTION_NUMERALS + r"]{1," + str(SECTION_NUMERAL_MAX_CHARS) + r"})、(.*\S.*)")
_SECTION_MARKER_RE = re.compile(r"(.*?)【([^【】]*)】")
_SECTION_STATUS_SPLIT_RE = re.compile(r"\s*[／/、，,；;｜|]\s*")
# 3.x near misses, matched on the heading text with bold markers and escapes removed, then Cf characters, `*`, `_`, `~`
# and backticks removed, NFKC and lookalike bars folded to '|': a code-like token and a bar (a section heading written
# differently), a Chinese numeral followed by a separator or a space, or a trailing status marker in any bracket.
_SECTION_NEAR_MISS_DROP = frozenset("*_~`")
_SECTION_LIKE_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,15}\s*\|")
_ITEM_LIKE_RE = re.compile(r"([" + SECTION_NUMERALS + r"]{1," + str(SECTION_NUMERAL_MAX_CHARS) + r"})\s*(?:[、,.:;)]|\s)")
_ITEM_STATUS_TAIL_RE = re.compile(r"[【\[]\s*(?:正式|試用)(?:\s*[/、,;|]\s*(?:正式|試用))?\s*[】\]]\s*$")


# ---------------------------------------------------------------------------
# small shared helpers


def natural_key(value: Any) -> tuple[int, int, str]:
    text = str(value)
    if text.isascii() and text.isdigit() and len(text) <= 18:
        return (0, int(text), text)
    return (1, 0, text)


def _digest(value: Any) -> str:
    try:
        return hashlib.sha256(canonical_json_bytes(value)).hexdigest()
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise StudioCoreError(f"無法計算雜湊：{type(exc).__name__}", code="SETTING_MASTER_INTERNAL") from None


def _text_sha256(lines: Sequence[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _line_text(lines: Sequence[int], limit: int = 12) -> str:
    shown = "、".join(str(n) for n in list(lines)[:limit])
    if len(lines) > limit:
        shown += f"…（共 {len(lines)} 行）"
    return shown or "無"


def _tab_key(code: str | None) -> str:
    return code if code is not None else "_"


def collapse_whitespace(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value).strip()


def canonical_id(value: Any) -> str:
    """REGISTRY-05：作者編號的同一性。數字去前導零（`0153` 與 `153` 相同）；`ITEM-001` 與 `ITEM-01` 相同；其他原樣。

    只用字串運算（不轉整數），任意長的數字編號也不會觸發整數位數上限。"""
    if not isinstance(value, str):
        return ""
    if value.isascii() and value.isdigit():
        return value.lstrip("0") or "0"
    prefixed = _PREFIXED_ID_RE.fullmatch(value)
    if prefixed is not None:
        return f"{prefixed.group(1)}-{prefixed.group(2).lstrip('0') or '0'}"
    return value


def _round_number(value: Any) -> int | None:
    """輪次比對用的數值；只接受 ASCII 數字編號，去除前導零後最多 9 位。"""
    if isinstance(value, str) and value.isascii() and value.isdigit():
        significant = value.lstrip("0") or "0"
        if len(significant) <= 9:
            return int(significant)
    return None


def _marker_status_word(line: str, notes: Sequence[str] = ()) -> bool:
    """行尾（去除行尾空白後）是〔…〕，且內容是固定語法可判定的狀態或「作者保留」。"""
    text = line.rstrip()
    if not text.endswith("〕"):
        return False
    start = text.rfind("〔")
    if start == -1 or "〕" in text[start + 1:-1]:
        return False
    return parse_status(text[start + 1:-1], notes)["status_state"] in ("determined", "reserved")


def near_miss_heading_match(line: str, notes: Sequence[str] = ()) -> tuple[int, str, str] | None:
    """REGISTRY-01／REG3-02／REG3-03：近似條目標題 → (標題層級, 正規化編號, 寫法)；其他行 → None。

    寫法 h2：編號後有直線字元（`## 904|…`、`## 903 ｜…` 等）；legacy-h1：舊式 `# 候選 <字母>｜…` 的近似寫法
    （`# 候選E｜…`、`# 候選 e｜…`、`## 候選 E｜…` 等，只限單一字母）；marked：一、二級標題以編號開頭、編號後
    不是直線字元（`## 905：…`、`## 905 …`），且行尾有可判定的狀態標記〔…〕。呼叫端須先排除合乎語法的條目標題。"""
    head = line[:_NEAR_MISS_SCAN_CHARS]
    if "#" not in head and "＃" not in head:
        return None
    mapped = "".join("|" if character in _NEAR_MISS_BARS else character
                     for character in head if unicodedata.category(character) != "Cf")
    folded = "".join("|" if character in _NEAR_MISS_BARS else character for character in unicodedata.normalize("NFKC", mapped))
    for pattern, form in ((_NEAR_MISS_RE, "h2"), (_LEGACY_NEAR_MISS_RE, "legacy-h1")):
        match = pattern.match(folded)
        if match is not None:
            return len(match.group(1)), match.group(2).upper(), form
    match = _MARKED_NEAR_MISS_RE.match(folded)
    if match is not None and _marker_status_word(line, notes):
        return len(match.group(1)), match.group(2).upper(), "marked"
    return None


def near_miss_entry_heading(line: str) -> tuple[int, str] | None:
    """REGISTRY-01：看起來像條目標題、卻不符固定語法的行 → (標題層級, 正規化編號)；其他行 → None。

    比對前去除 Cf 字元、把形似直線的字元（｜ | ︱ 丨 │ 等）視為「｜」並做 NFKC，因此會抓到多餘或缺少的空白、
    行首空白、半形直線、全形數字、小寫編號、不可見字元與標題層級不同的寫法；也包括舊式 `# 候選 <字母>｜` 的
    近似寫法，以及以編號開頭、編號後沒有直線字元而行尾有狀態標記的一、二級標題（見 near_miss_heading_match）。
    呼叫端須先排除合乎語法的條目標題。"""
    found = near_miss_heading_match(line)
    return None if found is None else (found[0], found[1])


def near_miss_issues(inventory: dict[str, Any], *, start: int | None = None, end: int | None = None) -> list[dict[str, Any]]:
    """ENTRY_HEADING_NEAR_MISS 問題；給定範圍時只取數字編號落在 [start, end] 的（`--round` 用）。"""
    result = []
    for issue in inventory.get("issues", []):
        if not isinstance(issue, dict) or issue.get("code") != "ENTRY_HEADING_NEAR_MISS":
            continue
        if start is not None and end is not None:
            number = _round_number(issue.get("near_miss_id"))
            if number is None or not start <= number <= end:
                continue
        result.append(issue)
    return result


def make_issue(
    code: str,
    *,
    message: str,
    keys: Iterable[Any] = (),
    lines: Iterable[int] = (),
    raw: Iterable[Any] = (),
    scope: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """建立一個問題物件；issue_id = <CODE>:<scope-key>:<sha8>，sha8 涵蓋代碼、範圍、鍵、行與原始值。"""
    if code not in ISSUE_SEVERITY:
        raise StudioCoreError(f"未定義的問題代碼：{code}", code="SETTING_ISSUE_UNKNOWN")
    key_list = sorted({str(key) for key in keys}, key=natural_key)
    line_list = sorted({int(number) for number in lines})
    total_lines = len(line_list)
    if total_lines > ISSUE_LINES_MAX:
        line_list = line_list[:ISSUE_LINES_MAX]
    raw_list = list(raw)
    if scope is None:
        scope = "keys" if key_list else "global"
    if scope == "keys":
        scope_key = (key_list[0] + (f"+{len(key_list) - 1}" if len(key_list) > 1 else "")) if key_list else "keys"
    else:
        scope_key = scope
    evidence = {"code": code, "scope": scope, "keys": key_list, "lines": line_list, "lines_total": total_lines, "raw": raw_list}
    issue: dict[str, Any] = {
        "issue_id": f"{code}:{scope_key}:{_digest(evidence)[:8]}",
        "code": code,
        "severity": ISSUE_SEVERITY[code],
        "scope": scope,
        "keys": key_list,
        "lines": line_list,
        "raw": raw_list,
        "message": message,
    }
    if total_lines > len(line_list):
        issue["lines_total"] = total_lines
    if extra:
        for name, value in extra.items():
            if name not in issue:
                issue[name] = value
    return issue


# ---------------------------------------------------------------------------
# §5.2 status grammar


@lru_cache(maxsize=64)
def _status_patterns(notes: tuple[str, ...]) -> dict[str, re.Pattern[str]]:
    extra = tuple(re.escape(note) for note in sorted(set(notes), key=lambda note: (-len(note), note)))
    patterns = {}
    for word in STATUS_WORDS:
        alternatives = list(_BUILTIN_NOTE_PATTERNS) + list(extra)
        if word == "已撤回":
            alternatives.append("取代")
        if word != "候選":
            alternatives.append(_DECISION_RECORD_NOTE)
        note = "(?:" + "|".join(alternatives) + ")"
        ids = "(?P<ids>" + _STATUS_ID_LIST + ")?" if word == "候選" else ""
        patterns[word] = re.compile(re.escape(word) + ids + r"(?P<notes>(?:" + _SEPARATOR_CLASS + note + r")*)")
    return patterns


def is_reserved_marker(value: Any) -> bool:
    """§2.1 canonical：原字串 strip 後等於「作者保留」或以「作者保留：」（U+FF1A）開頭；比對前不做 NFKC。"""
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    return stripped == RESERVED_MARKER or stripped.startswith(RESERVED_MARKER + "：")


def parse_status(text: Any, notes: Iterable[str] = ()) -> dict[str, Any]:
    """§5.2：`WORD IDS? (SEP NOTE)*` 才可判定（SEP 含全形｜；拍板紀錄只接在已決定的狀態後）；其餘一律 ambiguous，不對應成 pending。"""
    result: dict[str, Any] = {"status": None, "status_state": "absent", "carried_over": False, "superseded": False, "notes": []}
    if text is None:
        return result
    if not isinstance(text, str):
        raise StudioCoreError("狀態文字必須是字串", code="SETTING_MASTER_INTERNAL")
    stripped = text.strip()
    if not stripped:
        return result
    if is_reserved_marker(text):
        result["status_state"] = "reserved"
        return result
    result["status_state"] = "ambiguous"
    if len(stripped) > STATUS_TEXT_MAX_CHARS:
        return result
    try:
        note_key = tuple(note for note in notes if isinstance(note, str) and note)
    except TypeError:
        note_key = ()
    for word in STATUS_WORDS:
        if not stripped.startswith(word):
            continue
        match = _status_patterns(note_key)[word].fullmatch(stripped)
        if match is None:
            return result
        items = [item for item in re.split(_SEPARATOR_CLASS, match.group("notes")) if item]
        result.update(
            status=STATUS_BY_WORD[word],
            status_state="determined",
            carried_over=word == "沿用接受",
            superseded=word == "已撤回" and "取代" in items,
            notes=items,
        )
        return result
    return result


# ---------------------------------------------------------------------------
# 3.x-sections grammar


def parse_section_status(text: Any) -> dict[str, Any]:
    """3.x 段落項目標題結尾【…】的內文：`正式` → approved、`試用` → dynamic（已判定）；正式與試用並列（`正式／試用`，
    也接受 `/`、`、` 等分隔與相反順序）→ mixed（狀態為空，須作者決定，不猜測）；作者保留 → reserved；
    沒有標記（None）→ absent（補充段落）；其他寫法 → ambiguous。只用於 3.x 主檔，不套用 2.x 狀態文法。"""
    result: dict[str, Any] = {"status": None, "status_state": "absent", "carried_over": False, "superseded": False, "notes": []}
    if text is None:
        return result
    if not isinstance(text, str):
        raise StudioCoreError("狀態文字必須是字串", code="SETTING_MASTER_INTERNAL")
    if is_reserved_marker(text):
        result["status_state"] = "reserved"
        return result
    result["status_state"] = "ambiguous"
    stripped = text.strip()
    if not stripped or len(stripped) > STATUS_TEXT_MAX_CHARS:
        return result
    if stripped in SECTION_STATUS_BY_WORD:
        result.update(status=SECTION_STATUS_BY_WORD[stripped], status_state="determined")
        return result
    parts = _SECTION_STATUS_SPLIT_RE.split(stripped)
    if len(parts) == len(SECTION_STATUS_BY_WORD) and set(parts) == set(SECTION_STATUS_BY_WORD):
        result["status_state"] = "mixed"
    return result


def section_heading_code(plain: Any) -> str | None:
    """3.x 章節標題（一級標題，去除粗體標記與跳脫後為 `NN｜標題`）的章節代號；其他寫法 → None。"""
    if not isinstance(plain, str):
        return None
    match = _SECTION_HEADING_RE.fullmatch(plain)
    return match.group(1) if match is not None else None


def section_item_parts(plain: Any) -> tuple[str, str, str | None] | None:
    """3.x 設定項目標題（去除粗體標記與跳脫後為 `中文數字、標題【狀態】`）→ (中文數字, 標題, 標記內文或 None)。

    只有最後一個【…】是狀態標記（必須在結尾）；沒有標記時整段是標題（補充段落）。其他寫法 → None。"""
    if not isinstance(plain, str):
        return None
    match = _SECTION_ITEM_RE.fullmatch(plain)
    if match is None:
        return None
    numeral, rest = match.group(1), match.group(2).strip()
    marker = _SECTION_MARKER_RE.fullmatch(rest)
    if marker is not None:
        return numeral, marker.group(1).strip(), marker.group(2)
    return numeral, rest, None


def _section_status_marked(plain: str) -> bool:
    """格式判定：這個標題是有 3.x 狀態標記（正式、試用或兩者並列）的設定項目標題。"""
    parts = section_item_parts(plain)
    return parts is not None and parts[2] is not None and \
        parse_section_status(parts[2])["status_state"] in ("determined", "mixed")


def _section_near_miss_text(text: str) -> str:
    plain = author_sources.heading_plain_text(text)[:_NEAR_MISS_SCAN_CHARS]
    kept = "".join(character for character in plain if unicodedata.category(character) != "Cf")
    folded = unicodedata.normalize("NFKC", kept)
    return "".join("|" if character in _NEAR_MISS_BARS else character
                   for character in folded if character not in _SECTION_NEAR_MISS_DROP).strip()


def section_near_miss(text: Any) -> tuple[str, str | None] | None:
    """3.x 主檔中看起來像章節或設定項目標題、卻不符固定寫法的標題文字 → (寫法, 中文數字或代號)；其他 → None。

    寫法 section：代號樣式的字串接直線字元（`01|…`、`01 ｜…`、`０１｜…`、`A1｜…`）；item：中文數字後接其他分隔或空白
    （`三，…`、`三 …`），或結尾有任何括號寫法的正式／試用標記（`…［試用］`、`~~三、…【試用】~~`）。呼叫端須先排除
    合乎語法的章節與設定項目標題。"""
    if not isinstance(text, str):
        return None
    loose = _section_near_miss_text(text)
    if not loose:
        return None
    section = _SECTION_LIKE_RE.match(loose)
    if section is not None:
        return "section", section.group(0).rstrip("|").strip()
    numeral = _ITEM_LIKE_RE.match(loose)
    if numeral is not None:
        return "item", numeral.group(1)
    if _ITEM_STATUS_TAIL_RE.search(loose) is not None:
        leading = re.match(r"[" + SECTION_NUMERALS + r"]{1," + str(SECTION_NUMERAL_MAX_CHARS) + r"}", loose)
        return "item", leading.group(0) if leading is not None else None
    return None


# ---------------------------------------------------------------------------
# id citation (rows)


def _group_range(group: str) -> tuple[int, Callable[[int], str]]:
    """一個 `、`／`與` 分隔的群組列出幾個編號，以及取第 i 個編號的函式（不必先展開整個範圍）。"""
    parts = group.split("–")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return 1, lambda _index: group
    first, last = parts
    if first.isdigit() and last.isdigit():
        if len(first) > 9 or len(last) > 9:
            return 1, lambda _index: group
        start, end = int(first), int(last)
        if end < start or end - start > RANGE_EXPANSION_MAX:
            return 1, lambda _index: group
        width = len(first) if first.startswith("0") and len(first) == len(last) else 0
        return end - start + 1, lambda index: str(start + index).zfill(width) if width else str(start + index)
    if len(first) == 1 and len(last) == 1 and first.isalpha() and last.isalpha():
        if ord(last) < ord(first):
            return 1, lambda _index: group
        return ord(last) - ord(first) + 1, lambda index: chr(ord(first) + index)
    prefixed = re.fullmatch(r"([A-Z]+)-([0-9]{2,3})", first)
    if prefixed is not None:
        prefix, digits = prefixed.groups()
        tail = re.fullmatch(r"(?:" + re.escape(prefix) + r"-)?([0-9]{2,3})", last)
        if tail is not None:
            start, end = int(digits), int(tail.group(1))
            if start <= end and end - start <= RANGE_EXPANSION_MAX:
                return end - start + 1, lambda index: f"{prefix}-{str(start + index).zfill(len(digits))}"
    return 1, lambda _index: group


def _expand_group(group: str) -> list[str]:
    count, nth = _group_range(group)
    return [nth(index) for index in range(count)]


def _add_ids(text: str, result: list[str], seen: set[str], limit: int) -> tuple[bool, int]:
    """把編號清單（`、`／`與` 分隔、`–` 範圍）去重後加入 result，最多 limit 個。

    回傳 (是否因上限而沒讀完, 清單列出的編號數)；列出數以範圍大小計算（含重複），不展開上限之後的範圍。
    REG3-05：去重用集合（不是逐一比對清單），讀到上限即停止展開，所以單一儲存格的範圍清單不會讓掃描變成平方時間。"""
    overflow = False
    listed = 0
    for group in re.split("[、與]", text):
        if not group:
            continue
        count, nth = _group_range(group)
        listed += count
        if overflow:
            continue
        for index in range(count):
            if len(result) >= limit:
                overflow = True
                break
            value = nth(index)
            if value not in seen:
                seen.add(value)
                result.append(value)
    return overflow, listed


def expand_id_list(text: str, *, limit: int = CITED_IDS_MAX) -> list[str]:
    """`、`／`與` 分隔、`–` 範圍；無法展開的寫法保留原樣（之後成為未知編號警告）。最多 limit 個不重複編號。"""
    result: list[str] = []
    _add_ids(text, result, set(), limit)
    return result


def citations(first_cell: str, status_cell: str | None) -> tuple[list[str], int, bool]:
    """[UI-02] 一列引用的條目編號：第一欄結尾 `／<id-list>` ∪ 狀態欄內 `候選<id-list>` 或 `<id-list>候選`。

    回傳 (編號, 列出的編號數, 是否超過上限)。REG3-05：一列最多讀 CITED_IDS_MAX 個不重複編號；超過時掃描回報
    ROW_SHAPE（citation-overflow）需確認，其後的編號不讀入。"""
    result: list[str] = []
    seen: set[str] = set()
    overflow = False
    listed = 0
    texts: list[str] = []
    cell = first_cell[:CITATION_TEXT_MAX_CHARS]
    slash = cell.rfind("／")
    if slash != -1 and _CITE_LIST_RE.fullmatch(cell[slash + 1:]) is not None:
        texts.append(cell[slash + 1:])
    if status_cell:
        status = status_cell[:CITATION_TEXT_MAX_CHARS]
        for pattern in (_STATUS_PRE_CITE_RE, _STATUS_POST_CITE_RE):
            texts.extend(match.group(1) for match in pattern.finditer(status))
    for text in texts:
        stopped, count = _add_ids(text, result, seen, CITED_IDS_MAX)
        overflow = overflow or stopped
        listed += count
    return result, listed, overflow


def cited_ids(first_cell: str, status_cell: str | None) -> list[str]:
    """[UI-02] 第一欄結尾 `／<id-list>` ∪ 狀態欄內 `候選<id-list>` 或 `<id-list>候選`（最多 CITED_IDS_MAX 個）。"""
    return citations(first_cell, status_cell)[0]


# ---------------------------------------------------------------------------
# titles and duplicates


def normalize_title(title: Any) -> str:
    """重複檢查用：NFKC → casefold → 去除 Unicode P*、S*、Z*（另去除 Cc、Cf 等不可見字元）。"""
    if not isinstance(title, str):
        return ""
    folded = unicodedata.normalize("NFKC", title).casefold()
    kept = []
    for character in folded:
        category = unicodedata.category(character)
        if category[0] in "PSZ" or category in ("Cc", "Cf"):
            continue
        kept.append(character)
    return "".join(kept)


def title_bigrams(normalized: str) -> frozenset[str]:
    """正規化標題的字元雙字組；REG3-05：只取前 TITLE_BIGRAM_CHARS 個字元，極長的標題不會拖慢掃描或耗盡記憶體。"""
    normalized = normalized[:TITLE_BIGRAM_CHARS]
    if len(normalized) > 1:
        return frozenset(normalized[index:index + 2] for index in range(len(normalized) - 1))
    return frozenset({normalized}) if normalized else frozenset()


def bigram_jaccard(first: Any, second: Any, *, normalized: bool = False) -> float:
    """字元雙字組 Jaccard；未正規化的標題先經 normalize_title。"""
    a = first if normalized else normalize_title(first)
    b = second if normalized else normalize_title(second)
    grams_a, grams_b = title_bigrams(a if isinstance(a, str) else ""), title_bigrams(b if isinstance(b, str) else "")
    if not grams_a or not grams_b:
        return 0.0
    union = len(grams_a | grams_b)
    return len(grams_a & grams_b) / union if union else 0.0


def near_duplicate_pairs(
    items: Sequence[tuple[str, str]],
    *,
    threshold: float = NEAR_DUPLICATE_THRESHOLD,
    max_pairs: int = NEAR_DUPLICATE_MAX_PAIRS,
    max_comparisons: int = NEAR_DUPLICATE_MAX_COMPARISONS,
) -> tuple[list[tuple[str, str, float]], bool]:
    """前綴過濾的 Jaccard 相似配對（不同鍵、正規化後不同）；回傳 (pairs, truncated)。

    REG3-05：max_comparisons 同時限制收集候選的步數與比對次數，超過即停止並回報 truncated。"""
    records = []
    for key, normalized in items:
        grams = title_bigrams(normalized)
        if grams:
            records.append((key, normalized, grams))
    frequency = Counter(gram for _key, _normalized, grams in records for gram in grams)
    prepared = []
    for key, normalized, grams in records:
        tokens = sorted(grams, key=lambda gram: (frequency[gram], gram))
        prepared.append((len(tokens), key, normalized, grams, tokens))
    prepared.sort(key=lambda record: (record[0], natural_key(record[1]), record[2]))
    index: dict[str, list[int]] = defaultdict(list)
    pairs: list[tuple[str, str, float]] = []
    steps = 0
    truncated = False
    for position, (size, key, normalized, grams, tokens) in enumerate(prepared):
        prefix = size - math.ceil(threshold * size) + 1
        minimum = math.ceil(threshold * size)
        candidates: set[int] = set()
        for token in tokens[:prefix]:
            postings = index[token]
            steps += len(postings)
            if steps > max_comparisons:
                truncated = True
                break
            for other in postings:
                if prepared[other][0] >= minimum:
                    candidates.add(other)
        if truncated:
            break
        for other in sorted(candidates):
            steps += 1
            if steps > max_comparisons:
                truncated = True
                break
            other_size, other_key, other_normalized, other_grams, _other_tokens = prepared[other]
            if other_key == key or other_normalized == normalized:
                continue
            shared = len(grams & other_grams)
            union = size + other_size - shared
            if union and shared >= threshold * union:
                first, second = sorted((key, other_key), key=natural_key)
                pairs.append((first, second, round(shared / union, 4)))
                if len(pairs) >= max_pairs:
                    truncated = True
                    break
        if truncated:
            break
        for token in tokens[:prefix]:
            index[token].append(position)
    pairs.sort(key=lambda pair: (natural_key(pair[0]), natural_key(pair[1])))
    return pairs, truncated


# ---------------------------------------------------------------------------
# tables


def split_cells(line: str) -> list[str]:
    """GFM 表格列切欄：去掉頭尾 `|`，`\\|` 視為欄內字元；每欄去頭尾空白。"""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    cells: list[str] = []
    buffer: list[str] = []
    index = 0
    while index < len(text):
        character = text[index]
        if character == "\\" and index + 1 < len(text) and text[index + 1] == "|":
            buffer.append("|")
            index += 2
            continue
        if character == "|":
            cells.append("".join(buffer).strip())
            buffer = []
        else:
            buffer.append(character)
        index += 1
    cells.append("".join(buffer).strip())
    return cells


def _is_delimiter_row(line: str) -> bool:
    cells = split_cells(line)
    return bool(cells) and all(_DELIMITER_CELL_RE.fullmatch(cell) is not None for cell in cells)


def _header_folded(cell: str) -> str:
    folded = unicodedata.normalize("NFKC", cell)
    return "".join(character for character in folded if unicodedata.category(character)[0] not in "PSZC")


def _is_near_miss_status_header(cell: str) -> bool:
    return cell != STATUS_COLUMN and _header_folded(cell) == STATUS_COLUMN


def _is_compound_status_header(cell: str) -> bool:
    if cell == STATUS_COLUMN or _is_near_miss_status_header(cell):
        return False
    folded = unicodedata.normalize("NFKC", cell)
    return "狀態" in folded and any(separator in folded for separator in "／/，,；;、|")


# ---------------------------------------------------------------------------
# scanner


class _Scanner:
    def __init__(self, context: author_sources.AuthorContext) -> None:
        if context.master is None:
            raise StudioCoreError("設定主檔無法讀取", code="MASTER_UNREADABLE")
        self.context = context
        self.spec = context.spec
        self.master = context.master
        self.lines = context.master.lines
        self.stripped = [line.rstrip() for line in self.lines]
        self.total = len(self.stripped)
        self.notes = context.spec.status_notes
        self.tabs_declared = bool(context.spec.tabs)
        self.issues: list[dict[str, Any]] = []
        self._issue_ids: set[str] = set()
        self.excluded_mask = bytearray(self.total + 2)
        for start, end, _code in context.excluded_spans:
            for number in range(max(start, 1), min(end, self.total) + 1):
                self.excluded_mask[number] = 1
        self.tab_starts = [tab["start"] for tab in context.tabs]
        self.not_imported: Counter[str] = Counter()
        self.status_sections: Counter[str] = Counter()

    # -- basic lookups

    def excluded(self, number: int) -> bool:
        return bool(self.excluded_mask[number]) if 0 <= number < len(self.excluded_mask) else False

    def tab_for(self, number: int) -> str | None:
        if not self.tabs_declared:
            return None
        position = bisect.bisect_right(self.tab_starts, number) - 1
        if position < 0:
            return None
        return self.context.tabs[position]["code"]

    def in_preamble(self, number: int) -> bool:
        return self.tabs_declared and (not self.tab_starts or number < self.tab_starts[0])

    def add(self, code: str, **kwargs: Any) -> None:
        issue = make_issue(code, **kwargs)
        if issue["issue_id"] not in self._issue_ids:
            self._issue_ids.add(issue["issue_id"])
            self.issues.append(issue)

    # -- passes

    def run(self) -> dict[str, Any]:
        self._headings()
        self._detect_format()
        if self.format == FORMAT_MIXED:
            return self._mixed_inventory()
        if self.format == FORMAT_3X:
            # 3.x-sections: items come from the section headings; 2.x index lines, rounds and range sections do not exist
            self._section_items()
            self.index_lines, self.rounds, self.range_sections = [], [], []
        else:
            self.section_headings = []
            self._entries()
            self._index_lines()
            self._sections()
        self._tables()
        self._statuses()
        self._duplicates()
        self._excluded_mentions()
        self._counts_not_imported()
        return self._inventory()

    # -- master format (2.x entries / 3.x sections)

    def _legacy_entry_match(self, number: int, level: int) -> re.Match[str] | None:
        line = self.stripped[number - 1]
        if level == 2:
            return author_sources.ENTRY_H2_RE.fullmatch(line)
        if level == 1:
            return author_sources.LEGACY_ENTRY_H1_RE.fullmatch(line)
        return None

    def _detect_format(self) -> None:
        """3.x：作者排除範圍外有 3.x 狀態標記的設定項目標題、且沒有 2.x 條目標題；兩者並存為 mixed；其餘為 2.x。

        排除範圍外兩種標題都沒有（例如作者排除了全部頁籤）時，改依排除範圍內的標題判定 3.x（不判為 mixed），
        讓排除的 3.x 項目照樣只記鍵與行號。"""
        self.heading_plain = {number: author_sources.heading_plain_text(text) for number, _level, text in self.headings}
        found: dict[bool, tuple[list[int], list[int]]] = {False: ([], []), True: ([], [])}
        for number, level, _text in self.headings:
            if level > 2:
                continue
            legacy_lines, sectioned_lines = found[self.excluded(number)]
            if self._legacy_entry_match(number, level) is not None:
                legacy_lines.append(number)
            elif _section_status_marked(self.heading_plain[number]):
                sectioned_lines.append(number)
        legacy, sectioned = found[False]
        if not legacy and not sectioned and found[True][1] and not found[True][0]:
            self.format = FORMAT_3X
            return
        if sectioned and legacy:
            self.format = FORMAT_MIXED
            self.add("MASTER_FORMAT_MIXED", lines=legacy + sectioned, raw=[len(legacy), len(sectioned)],
                     message=(f"設定主檔同時有 2.x 編號條目標題（「## 編號｜標題」或「# 候選 字母｜標題」，{len(legacy)} 處，"
                              f"第 {_line_text(legacy)} 行）與 3.x 段落項目標題（「一、標題【正式】」這類，{len(sectioned)} 處，"
                              f"第 {_line_text(sectioned)} 行），無法判定以哪一種格式讀取，整份主檔不讀入；"
                              "請作者把主檔統一成一種格式後再掃描"))
        elif sectioned:
            self.format = FORMAT_3X
        else:
            self.format = FORMAT_2X

    def _mixed_inventory(self) -> dict[str, Any]:
        inventory = _base_inventory(self.context, parsed=False)
        inventory["format"] = FORMAT_MIXED
        issues = _problem_issues(self.context) + sorted(self.issues, key=_issue_sort_key)
        if self.master.bom:
            issues.append(make_issue("BOM_PRESENT", message="設定主檔開頭有 UTF-8 BOM；已容許並照常讀取"))
        inventory["issues"] = issues
        inventory["counts"] = summarize(inventory)
        return inventory

    def _section_items(self) -> None:
        """3.x：每個「中文數字、標題」一、二級標題是一個設定項目，鍵為「所在章節代號/中文數字」，頁籤為章節代號；
        內容區段到下一個同級或更高級的標題前一行。排除範圍只記編號與行號（2.x 條目編號也記，排除的編號照樣拒絕）。"""
        self.entries = []
        self.excluded_ids = []
        self.section_headings: list[dict[str, Any]] = []
        handled: set[int] = set()
        current: str | None = None
        self.section_at: dict[int, str | None] = {}
        for number, level, _text in self.headings:
            excluded = self.excluded(number)
            plain = self.heading_plain[number]
            if level == 1:
                code = section_heading_code(plain)
                if code is not None:
                    current = code
                    handled.add(number)
                    self.section_headings.append({"code": code, "line": number, "excluded": excluded})
                    continue
            self.section_at[number] = current
            if level > 2:
                continue
            if excluded:
                legacy = self._legacy_entry_match(number, level)
                if legacy is not None:
                    self.excluded_ids.append({"id": legacy.group(1), "line": number})
                    continue
            parts = section_item_parts(plain)
            if parts is None:
                continue
            handled.add(number)
            numeral, title, marker = parts
            key = f"{current if current is not None else NO_SECTION_CODE}/{numeral}"
            if excluded:
                self.excluded_ids.append({"id": key, "line": number})
                continue
            block_end = self.section_end.get(number, self.total)
            block_sha = _text_sha256(self.lines[number - 1:block_end])
            self.entries.append({
                "key": key,
                "family": "entry",
                "id": key,
                "form": SECTION_FORM,
                "section": current,
                "numeral": numeral,
                "heading_level": level,
                "tab": current,
                "entry_title": title,
                "marker_raw": marker,
                "line": number,
                "block_start": number,
                "block_end": block_end,
                "lines": {"start": number, "end": block_end},
                "block_sha256": block_sha,
                "content_sha256": block_sha,
                "evidence": [],
                "status": None,
                "status_raw": None,
                "status_state": "absent",
                "carried_over": False,
                "carried_from": None,
                "carried_note": None,
                "superseded": False,
            })
        for entry in self.entries:
            self._section_status(entry)
        by_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for entry in self.entries:
            by_key[entry["key"]].append(entry)
        for key, items in by_key.items():
            if len(items) > 1:
                lines = [item["line"] for item in items]
                self.add("DUPLICATE_DEFINITION", keys=[key], lines=lines,
                         message=(f"3.x 設定項目的鍵重複：{key}（第 {_line_text(lines)} 行；同一章節內的中文數字重複，"
                                  "或缺少章節標題「NN｜標題」）；請作者決定保留哪一處"))
        self.entries_by_canonical = by_key
        self.excluded_by_canonical: dict[str, list[int]] = defaultdict(list)
        for item in self.excluded_ids:
            self.excluded_by_canonical[canonical_id(item["id"])].append(item["line"])
        self._section_tab_spans()
        near_misses = self._section_near_misses(handled)
        legacy_near_misses = self._near_miss_headings(handled | near_misses)
        self.near_miss_lines = near_misses | {number for number, _level, _identifier, _form in legacy_near_misses}
        self._near_miss_issues(legacy_near_misses, [])

    def _section_status(self, entry: dict[str, Any]) -> None:
        """3.x 項目狀態只看標題結尾的【…】；標題結尾若還有另一個可判定的狀態標記，兩者不一致時是 STATUS_CONFLICT。"""
        key, line, marker = entry["key"], entry["line"], entry["marker_raw"]
        parsed = parse_section_status(marker)
        evidence = []
        if marker is not None:
            evidence.append({"source": "item-marker", "line": line, "raw": marker, "status": parsed["status"],
                             "status_state": parsed["status_state"], "carried_over": False, "superseded": False})
            inner = _SECTION_MARKER_RE.fullmatch(entry["entry_title"])
            if inner is not None:
                second = parse_section_status(inner.group(2))
                if second["status_state"] in ("determined", "mixed", "reserved"):
                    evidence.append({"source": "item-marker", "line": line, "raw": inner.group(2), "status": second["status"],
                                     "status_state": second["status_state"], "carried_over": False, "superseded": False})
        entry["evidence"] = evidence
        if len({(item["status"], item["status_state"]) for item in evidence}) > 1:
            entry.update(status=None, status_state="conflict", status_raw=marker)
            self.add("STATUS_CONFLICT", keys=[key], lines=[line], raw=[item["raw"] for item in evidence],
                     message=f"3.x 設定項目標題結尾有兩個不一致的狀態標記：{key}（第 {line} 行）；請作者決定")
            return
        state = parsed["status_state"]
        entry.update(status=parsed["status"], status_state=state, status_raw=marker)
        if state == "mixed":
            self.add("SECTION_STATUS_MIXED", keys=[key], lines=[line], raw=[marker],
                     message=(f"3.x 設定項目同時標示正式與試用：{key}（第 {line} 行）；系統不猜測，狀態為空，"
                              "請作者決定改成【正式】或【試用】"))
        elif state == "absent":
            self.add("SECTION_ADDENDUM", keys=[key], lines=[line],
                     message=(f"3.x 設定項目沒有狀態標記【正式】或【試用】，視為補充段落（例如版本補充）：{key}（第 {line} 行）；"
                              "狀態為空。後出的補充比前面同主題的段落新，系統不自動合併或覆蓋，請作者核對"))
        elif state == "ambiguous":
            self.add("STATUS_AMBIGUOUS", keys=[key], lines=[line], raw=[marker],
                     message=f"3.x 設定項目的狀態標記不是【正式】、【試用】或【正式／試用】，未判定：{key}（第 {line} 行）")

    def _section_tab_spans(self) -> None:
        """有宣告頁籤時，3.x 項目的章節代號須與所在頁籤的代號相同（不分大小寫）；不同時可能漏宣告頁籤或代號不一致。"""
        if not self.tabs_declared:
            return
        mismatched: dict[str | None, list[dict[str, Any]]] = defaultdict(list)
        for entry in self.entries:
            declared = self.tab_for(entry["line"])
            section = entry["section"]
            if declared is None or section is None or declared.casefold() != section.casefold():
                mismatched[declared].append(entry)
        for declared, items in mismatched.items():
            sections = sorted({_tab_key(item["section"]) for item in items}, key=natural_key)
            lines = [item["line"] for item in items]
            where = "第一個宣告的頁籤之前（前言）" if declared is None else f"宣告的頁籤 {declared} 範圍內"
            self.add("TAB_SPAN_SUSPECT", keys=[item["key"] for item in items], lines=lines, scope=f"tab:{_tab_key(declared)}",
                     raw=[_tab_key(declared), sections],
                     message=(f"{where}有章節代號不同的 3.x 設定項目（章節 {'、'.join(sections)}，第 {_line_text(lines)} 行）："
                              "可能有未宣告的頁籤，或頁籤代號與章節代號不同；請以 "
                              f"{author_sources.COMMAND_HINT} 依各章節標題「NN｜標題」宣告頁籤，頁籤代號用標題的 NN"))

    def _section_near_misses(self, handled: set[int]) -> set[int]:
        """3.x：像章節或設定項目標題、卻不符固定寫法的一、二級標題成為需確認的 ENTRY_HEADING_NEAR_MISS；三級以下只計數。

        鍵是它本來會有的鍵（有中文數字時）與同一章節的全部設定項目，所以登錄該章節任何項目前都要先確認。"""
        tab_heading_lines = {tab.get("heading_line") for tab in self.context.tabs}
        keys_by_section: dict[str | None, list[str]] = defaultdict(list)
        for entry in self.entries:
            keys_by_section[entry["section"]].append(entry["key"])
        found: set[int] = set()
        for number, level, text in self.headings:
            if number in handled or number in tab_heading_lines or self.excluded(number):
                continue
            match = section_near_miss(text)
            if match is None:
                continue
            found.add(number)
            if level > 2:
                self.not_imported["id_like_subheadings"] += 1
                continue
            self.not_imported["near_miss_entry_headings"] += 1
            form, token = match
            section = self.section_at.get(number)
            keys = list(keys_by_section.get(section, []))
            would_be = None
            if form == "item" and token is not None:
                would_be = f"{_tab_key(section)}/{token}"
                keys.insert(0, would_be)
            if form == "section":
                problem = (f"第 {number} 行像 3.x 章節標題（代號 {token}），但不符固定寫法「# NN｜標題」（例如直線字元、空白、"
                           f"全形或代號寫法不同），未讀入為章節；其後的設定項目仍算在前一個章節 {_tab_key(section)}")
            else:
                problem = (f"第 {number} 行像 3.x 設定項目標題，但不符固定寫法「一、標題【正式】」（例如頓號、空白、刪除線、"
                           "全形或狀態標記寫法不同），未讀入為設定項目")
            self.add("ENTRY_HEADING_NEAR_MISS", keys=keys, lines=[number],
                     raw=[form, level, _text_sha256([self.stripped[number - 1]])[:12]],
                     extra={"near_miss_id": would_be if form == "item" else token, "heading_level": level},
                     message=f"{problem}；請作者改成固定寫法，或確認它不是{'章節' if form == 'section' else '設定項目'}")
        return found

    def _headings(self) -> None:
        self.headings: list[tuple[int, int, str]] = []
        for number, line in enumerate(self.stripped, start=1):
            if line.startswith("#"):
                level, text = author_sources.heading_level_and_text(line)
                if level:
                    self.headings.append((number, level, text))
        self.heading_level = {number: level for number, level, _text in self.headings}
        self.heading_tokens = {number: _RANGE_TOKEN_RE.findall(text) for number, _level, text in self.headings}
        self.h1_lines = [number for number, level, _text in self.headings if level == 1]
        # section end: the line before the next heading of the same or a higher level
        self.section_end: dict[int, int] = {}
        stack: list[tuple[int, int]] = []
        for number, level, _text in self.headings:
            while stack and stack[-1][0] >= level:
                _level, start = stack.pop()
                self.section_end[start] = number - 1
            stack.append((level, number))
        for _level, start in stack:
            self.section_end[start] = self.total

    def _entries(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.excluded_ids: list[dict[str, Any]] = []
        entry_heading_lines: list[int] = []
        found: list[tuple[int, int, str, str, str]] = []
        for number, level, _text in self.headings:
            line = self.stripped[number - 1]
            if level == 2:
                match = author_sources.ENTRY_H2_RE.fullmatch(line)
                form = "h2"
            elif level == 1:
                match = author_sources.LEGACY_ENTRY_H1_RE.fullmatch(line)
                form = "legacy-h1"
            else:
                match = None
                form = ""
            if match is None:
                continue
            entry_heading_lines.append(number)
            found.append((number, level, form, match.group(1), match.group(2)))
        h1_lines = self.h1_lines
        # REGISTRY-01: near-miss entry headings become issues (H1/H2) or counts (H3+); an H1/H2 near miss also ends the
        # previous `## ` entry's block, so its lines (and any status marker on it) are never merged into that entry. A
        # legacy `# 候選 X｜` entry's block runs to the next H1 (SPEC §5.1), so an H2 near miss stays inside it (REG3-04).
        near_misses = self._near_miss_headings(set(entry_heading_lines))
        self.near_miss_lines = {number for number, _level, _identifier, _form in near_misses}
        boundaries = sorted(entry_heading_lines + sorted(self.near_miss_lines))
        self._near_miss_issues(near_misses, found)
        for number, level, form, entry_id, rest in found:
            if self.excluded(number):
                self.excluded_ids.append({"id": entry_id, "line": number})
                continue
            next_h1 = h1_lines[bisect.bisect_right(h1_lines, number)] if bisect.bisect_right(h1_lines, number) < len(h1_lines) else self.total + 1
            if form == "h2":
                position = bisect.bisect_right(boundaries, number)
                next_entry = boundaries[position] if position < len(boundaries) else self.total + 1
                block_end = min(next_h1, next_entry) - 1
            else:
                block_end = next_h1 - 1
            marker_match = _MARKER_TAIL_RE.fullmatch(rest)
            if marker_match is not None:
                title, marker = marker_match.group(1).strip(), marker_match.group(2)
            else:
                title, marker = rest.strip(), None
            block_sha = _text_sha256(self.lines[number - 1:block_end])
            self.entries.append({
                "key": entry_id,
                "family": "entry",
                "id": entry_id,
                "form": form,
                "tab": self.tab_for(number),
                "entry_title": title,
                "marker_raw": marker,
                "line": number,
                "block_start": number,
                "block_end": block_end,
                "lines": {"start": number, "end": block_end},
                "block_sha256": block_sha,
                "content_sha256": block_sha,
                "evidence": [],
                "status": None,
                "status_raw": None,
                "status_state": "absent",
                "carried_over": False,
                "carried_from": None,
                "carried_note": None,
                "superseded": False,
            })
        by_canonical: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for entry in self.entries:
            by_canonical[canonical_id(entry["id"])].append(entry)
        # REG3-01: row citations and index lines compare ids like entries do (0153 is 153)
        self.entries_by_canonical = by_canonical
        self.excluded_by_canonical: dict[str, list[int]] = defaultdict(list)
        for item in self.excluded_ids:
            self.excluded_by_canonical[canonical_id(item["id"])].append(item["line"])
        # REGISTRY-05: spellings of the same number (0153 / 153, ITEM-001 / ITEM-01) are one id for duplicates
        for items in by_canonical.values():
            if len(items) > 1:
                lines = [item["line"] for item in items]
                spellings = sorted({item["id"] for item in items}, key=natural_key)
                if len(spellings) == 1:
                    message = f"條目編號重複定義：{spellings[0]}（第 {_line_text(lines)} 行）；請作者決定保留哪一處"
                else:
                    message = (f"條目編號重複定義（寫法不同但為同一編號）：{'、'.join(spellings)}（第 {_line_text(lines)} 行）；"
                               "請作者決定保留哪一處並統一寫法")
                self.add("DUPLICATE_DEFINITION", keys=spellings, lines=lines, message=message)

    def _near_miss_headings(self, entry_lines: set[int]) -> list[tuple[int, int, str, str]]:
        """REGISTRY-01：逐行（不只已解析的標題，行首有空白的也算）找近似條目標題；三級以下只計數。"""
        tab_heading_lines = {tab.get("heading_line") for tab in self.context.tabs}
        result: list[tuple[int, int, str, str]] = []
        for number, line in enumerate(self.stripped, start=1):
            if not line or number in entry_lines or number in tab_heading_lines or self.excluded(number):
                continue
            found = near_miss_heading_match(line, self.notes)
            if found is None:
                continue
            level, identifier, form = found
            if level <= 2:
                result.append((number, level, identifier, form))
            else:
                self.not_imported["id_like_subheadings"] += 1
        return result

    def _near_miss_issues(self, near_misses: list[tuple[int, int, str, str]], found: list[tuple[int, int, str, str, str]]) -> None:
        entry_lines = [item[0] for item in found]
        entry_ids = {item[0]: item[3] for item in found}
        entry_forms = {item[0]: item[2] for item in found}
        h1_lines = self.h1_lines
        for number, level, identifier, form in near_misses:
            # the entry whose block would have extended over this line (no H1 in between)
            holder = None
            holder_form = None
            position = bisect.bisect_left(entry_lines, number) - 1
            if position >= 0 and not self.excluded(entry_lines[position]):
                start = entry_lines[position]
                index = bisect.bisect_right(h1_lines, start)
                next_h1 = h1_lines[index] if index < len(h1_lines) else self.total + 1
                if next_h1 > number:
                    holder, holder_form = entry_ids[start], entry_forms[start]
            self.not_imported["near_miss_entry_headings"] += 1
            if holder is None:
                merged = ""
            elif holder_form == "legacy-h1":
                # REG3-04: a legacy entry's block runs to the next H1 (SPEC §5.1), so this line stays inside it
                merged = f"；此行仍在舊式條目 {holder} 的內容區段內（舊式一級標題條目的區段到下一個一級標題）"
            else:
                merged = f"，也不併入前一條目 {holder} 的內容區段"
            if form == "legacy-h1":
                problem = (f"第 {number} 行近似舊式條目標題（編號 {identifier}），但不符固定寫法「# 候選 字母｜標題」"
                           "（例如空白、直線字元、全形或小寫字母、標題層級不同）")
                advice = "請作者改成固定寫法，或確認它不是條目"
            elif form == "marked":
                problem = (f"第 {number} 行以編號 {identifier} 開頭、行尾有狀態標記〔…〕，像條目標題，但編號後不是「｜」，"
                           "不符固定寫法「## 編號｜標題」")
                advice = "請作者改成固定寫法，或確認它不是條目"
            else:
                problem = (f"第 {number} 行近似條目標題（編號 {identifier}），但不符固定寫法「## 編號｜標題」"
                           "（例如空白、直線字元、全形數字、大小寫或標題層級不同）")
                advice = "請作者改成固定寫法，或確認它不是條目"
            if level == 1 and form != "legacy-h1" and not self.tabs_declared:
                # REG3-09: without declared tabs a tab-style H1 (`# 01｜…`) looks like an entry id
                problem = f"第 {number} 行一級標題的寫法像條目編號（編號 {identifier}）"
                advice = (f"若是頁籤，請以 {author_sources.COMMAND_HINT} 宣告頁籤；若是條目，請改成「## 編號｜標題」；"
                          "兩者都不是時確認即可")
            self.add("ENTRY_HEADING_NEAR_MISS", keys=[identifier, *([holder] if holder is not None else [])], lines=[number],
                     raw=[identifier, level, _text_sha256([self.stripped[number - 1]])[:12]],
                     extra={"near_miss_id": identifier, "heading_level": level},
                     message=f"{problem}，未讀入為條目{merged}；{advice}")

    def _index_lines(self) -> None:
        self.index_lines: list[dict[str, Any]] = []
        current: int | None = None
        heading_set = self.heading_level
        for number, line in enumerate(self.stripped, start=1):
            if number in heading_set:
                current = number
                continue
            if not line or self.excluded(number):
                continue
            if line.lstrip().startswith("|"):
                continue
            match = _INDEX_LINE_RE.fullmatch(line)
            if match is None:
                continue
            tokens = self.heading_tokens.get(current, []) if current is not None else []
            if len(tokens) != 1 or (current is not None and self.excluded(current)):
                self.not_imported["id_lines_outside_range_sections"] += 1
                continue
            entry_id, rest = match.group(1), match.group(2)
            marker_match = _MARKER_TAIL_RE.fullmatch(rest)
            if marker_match is not None:
                title, marker = marker_match.group(1).strip(), marker_match.group(2)
            else:
                title, marker = rest.strip(), None
            pointer = _TAB_POINTER_RE.search(marker) if marker else None
            start, end = tokens[0]
            self.index_lines.append({
                "id": entry_id,
                "entry_title": title,
                "marker_raw": marker,
                "line": number,
                "tab": self.tab_for(number),
                "heading_line": current,
                "round_label": f"{start}–{end}",
                "tab_pointer": pointer.group(1) if pointer else None,
            })

    def _sections(self) -> None:
        self.rounds: list[dict[str, Any]] = []
        self.range_sections: list[dict[str, Any]] = []
        members_by_heading: dict[int, dict[str, None]] = defaultdict(dict)
        for item in self.index_lines:
            members_by_heading[item["heading_line"]].setdefault(item["id"])
        entry_lines = sorted((entry["line"], entry["id"]) for entry in self.entries)
        entry_numbers = [number for number, _entry_id in entry_lines]
        for number, level, text in self.headings:
            if self.excluded(number):
                continue
            tokens = self.heading_tokens.get(number, [])
            if len(tokens) != 1:
                continue
            start, end = tokens[0]
            section_end = self.section_end.get(number, self.total)
            low = bisect.bisect_right(entry_numbers, number)
            high = bisect.bisect_right(entry_numbers, section_end)
            detail_ids = list(dict.fromkeys(entry_id for _line, entry_id in entry_lines[low:high]))
            record = {
                "label": f"{start}–{end}",
                "start": int(start) if len(start) <= 9 else None,
                "end": int(end) if len(end) <= 9 else None,
                "heading_line": number,
                "level": level,
                "tab": self.tab_for(number),
                "section_end": section_end,
                "detail_ids": detail_ids,
            }
            members = members_by_heading.get(number)
            if members:
                record["member_ids"] = list(members)
                self.rounds.append(record)
            else:
                self.range_sections.append(record)

    def _tables(self) -> None:
        self.rows: list[dict[str, Any]] = []
        status_tables_by_tab: dict[str | None, list[int]] = defaultdict(list)
        nav_undeclared: dict[str, list[int]] = defaultdict(list)
        declared_codes = {tab["code"].casefold() for tab in self.context.tabs}
        number = 1
        while number <= self.total:
            if not self.stripped[number - 1].lstrip().startswith("|"):
                number += 1
                continue
            start = number
            while number <= self.total and self.stripped[number - 1].lstrip().startswith("|"):
                number += 1
            end = number - 1
            if self.excluded(start):
                continue
            header = split_cells(self.stripped[start - 1])
            has_delimiter = start + 1 <= end and _is_delimiter_row(self.stripped[start])
            body_start = start + 2 if has_delimiter else start + 1
            status_columns = [index for index, cell in enumerate(header) if cell == STATUS_COLUMN]
            near_miss = [index for index, cell in enumerate(header) if _is_near_miss_status_header(cell)]
            compound = [index for index, cell in enumerate(header) if _is_compound_status_header(cell)]
            if self.in_preamble(start):
                self.not_imported["preamble_tables"] += 1
                self._navigation_codes(body_start, end, declared_codes, nav_undeclared)
                continue
            self.not_imported["compound_status_columns"] += len(compound)
            if len(status_columns) > 1:
                self.add("STATUS_TABLE_HEADER", lines=[start], raw=["duplicate-status-column"],
                         message=f"表頭有 {len(status_columns)} 個「{STATUS_COLUMN}」欄（第 {start} 行）；兩欄不一致的列視為未判定")
            if near_miss:
                self.add("STATUS_TABLE_HEADER", lines=[start], raw=["near-miss-status-header"] + [header[index] for index in near_miss],
                         message=f"表頭近似「{STATUS_COLUMN}」但不完全相同（第 {start} 行）；此表格未讀入，請作者確認欄名")
            if status_columns and not has_delimiter:
                self.add("STATUS_TABLE_HEADER", lines=[start], raw=["missing-delimiter-row"],
                         message=f"採用狀態表格缺少分隔列（第 {start} 行）；已逐列讀入，請作者確認表格格式")
            if not status_columns:
                if near_miss:
                    self.not_imported["near_miss_status_tables"] += 1
                else:
                    self.not_imported["tables_without_status_column"] += 1
                continue
            tab = self.tab_for(start)
            status_tables_by_tab[tab].append(start)
            for row_number in range(body_start, end + 1):
                self._row(row_number, header, status_columns, tab, start)
        if self.tabs_declared:
            for tab_code, starts in status_tables_by_tab.items():
                if tab_code is not None and len(starts) > 1:
                    keys = [row["key"] for row in self.rows if row["tab"] == tab_code]
                    keys += [entry["id"] for entry in self.entries if entry["tab"] == tab_code]
                    self.add("TAB_SPAN_SUSPECT", keys=keys, lines=starts, scope=f"tab:{tab_code}", raw=[tab_code],
                             message=f"頁籤 {tab_code} 的範圍內有 {len(starts)} 個採用狀態表格（第 {_line_text(starts)} 行），可能有未宣告的頁籤；請以 {author_sources.COMMAND_HINT} 補宣告")
        for code, lines in sorted(nav_undeclared.items()):
            self.add("NAV_CODE_UNDECLARED", lines=lines, raw=[code],
                     message=f"前言導覽表列出未宣告的頁籤代號：{code}（第 {_line_text(lines)} 行）；若是新頁籤請以 {author_sources.COMMAND_HINT} 宣告")
        self.rows_by_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.rows:
            self.rows_by_key[row["key"]].append(row)
        for key, rows in self.rows_by_key.items():
            if len(rows) > 1:
                lines = [row["line"] for row in rows]
                self.add("ROW_KEY_DUPLICATE", keys=[key], lines=lines,
                         message=f"分類列鍵重複：{key}（第 {_line_text(lines)} 行）；請作者讓第一欄可區分")
        # 3.x item keys also contain '/': a row whose key is an item key would make the key name two settings
        item_lines: dict[str, list[int]] = defaultdict(list)
        for entry in self.entries:
            if "/" in entry["id"]:
                item_lines[entry["id"]].append(entry["line"])
        for key, rows in self.rows_by_key.items():
            if key in item_lines:
                lines = [row["line"] for row in rows] + item_lines[key]
                self.add("ROW_KEY_DUPLICATE", keys=[key], lines=lines, raw=["section-item-key"],
                         message=(f"分類列鍵與 3.x 設定項目的鍵相同：{key}（第 {_line_text(lines)} 行），同一個鍵指向兩個設定；"
                                  "請作者讓表格第一欄可區分"))

    def _navigation_codes(self, first: int, last: int, declared: set[str], undeclared: dict[str, list[int]]) -> None:
        tokens: list[tuple[str, int]] = []
        matched_declared = False
        for row_number in range(first, last + 1):
            cells = split_cells(self.stripped[row_number - 1])
            if not cells:
                continue
            match = _NAV_TOKEN_RE.match(unicodedata.normalize("NFKC", cells[0]))
            if match is None or not any(character.isdigit() for character in match.group(1)):
                continue
            token = match.group(1)
            if token.casefold() in declared:
                matched_declared = True
            else:
                tokens.append((token, row_number))
        if matched_declared:
            for token, row_number in tokens:
                undeclared[token].append(row_number)

    def _cited_keys(self, cites: Sequence[str]) -> list[str]:
        """REG3-01：問題的鍵含引用的寫法，以及主檔中同一編號（不計前導零）的條目寫法。"""
        keys = list(cites)
        for value in cites:
            keys.extend(entry["id"] for entry in self.entries_by_canonical.get(canonical_id(value), []))
        return keys

    def _row(self, number: int, header: list[str], status_columns: list[int], tab: str | None, table_line: int) -> None:
        cells = split_cells(self.stripped[number - 1])
        first = cells[0] if cells else ""
        key = f"{_tab_key(tab)}/{collapse_whitespace(first)}"
        values = [cells[index] for index in status_columns if index < len(cells)]
        status_raw = values[0] if values else None
        parsed = parse_status(status_raw, self.notes)
        if len(set(values)) > 1:
            parsed = {"status": None, "status_state": "ambiguous", "carried_over": False, "superseded": False, "notes": []}
        cites, listed, overflow = citations(first, status_raw)
        row_sha = _digest(cells)
        row = {
            "key": key,
            "family": "row",
            "tab": tab,
            "line": number,
            "table_line": table_line,
            "lines": {"start": number, "end": number},
            "status_raw": status_raw,
            "status": parsed["status"],
            "status_state": parsed["status_state"],
            "carried_over": parsed["carried_over"],
            "carried_from": None,
            "carried_note": CARRIED_NOTE if parsed["carried_over"] else None,
            "superseded": parsed["superseded"],
            "cited_ids": cites,
            "row_sha256": row_sha,
            "content_sha256": row_sha,
        }
        self.rows.append(row)
        cited_keys = self._cited_keys(cites)
        if len(cells) != len(header):
            self.add("ROW_SHAPE", keys=[key, *cited_keys], lines=[number], raw=["cell-count", len(header), len(cells)],
                     message=f"表格列欄數與表頭不同（表頭 {len(header)} 欄、此列 {len(cells)} 欄）：{key}（第 {number} 行）")
        if not collapse_whitespace(first):
            self.add("ROW_SHAPE", keys=[key, *cited_keys], lines=[number], raw=["empty-first-cell"],
                     message=f"表格列第一欄為空，無法建立可區分的分類列鍵（第 {number} 行）")
        if overflow:
            # REG3-05: the row lists more ids than one row reads; the rest are not cited (no evidence, no warning)
            self.add("ROW_SHAPE", keys=[key, *cited_keys], lines=[number], raw=["citation-overflow", listed],
                     message=(f"分類列列出 {listed:,} 個引用編號（範圍展開後計算，可能重複），超過每列 {CITED_IDS_MAX:,} 個的上限；"
                              f"只讀入前 {CITED_IDS_MAX:,} 個不重複的編號，其後的編號沒有讀入：{key}（第 {number} 行）；"
                              "請作者把引用拆成較小的清單"))

    def _statuses(self) -> None:
        # REG3-01: row citations and index lines compare ids without leading zeros, like entries (0153 is 153)
        rows_citing: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.rows:
            for value in dict.fromkeys(canonical_id(entry_id) for entry_id in row["cited_ids"]):
                rows_citing[value].append(row)
        index_by_canonical: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in self.index_lines:
            index_by_canonical[canonical_id(item["id"])].append(item)
        entries_by_canonical = self.entries_by_canonical
        excluded_by_canonical = self.excluded_by_canonical
        # rows: their own status
        for row in self.rows:
            if row["status_state"] == "ambiguous":
                self.add("STATUS_AMBIGUOUS", keys=[row["key"]], lines=[row["line"]], raw=[row["status_raw"]],
                         message=f"狀態文字不在固定語法內，未判定：{row['key']}（第 {row['line']} 行：{row['status_raw']}）")
            elif row["status_state"] == "absent":
                self.add("STATUS_ABSENT", keys=[row["key"]], lines=[row["line"]],
                         message=f"採用狀態欄為空：{row['key']}（第 {row['line']} 行）")
            unknown = [value for value in row["cited_ids"]
                       if canonical_id(value) not in entries_by_canonical and canonical_id(value) not in excluded_by_canonical]
            only_excluded = [value for value in row["cited_ids"]
                             if canonical_id(value) not in entries_by_canonical and canonical_id(value) in excluded_by_canonical]
            if unknown:
                # REG3-05: raw lists at most UNKNOWN_IDS_RAW_MAX ids, then the total
                raw: list[Any] = list(unknown[:UNKNOWN_IDS_RAW_MAX])
                if len(unknown) > UNKNOWN_IDS_RAW_MAX:
                    raw.append({"total": len(unknown)})
                shown = "、".join(unknown[:20]) + (f"…（共 {len(unknown):,} 個）" if len(unknown) > 20 else "")
                self.add("ROW_CITES_UNKNOWN_ID", keys=[row["key"]], lines=[row["line"]], raw=raw,
                         message=f"分類列引用的編號沒有條目：{shown}（{row['key']}，第 {row['line']} 行）")
            for value in only_excluded:
                lines = [row["line"], *excluded_by_canonical[canonical_id(value)]]
                self.add("DETAIL_ONLY_IN_EXCLUDED", keys=[row["key"], value], lines=lines, raw=[value],
                         message=f"分類列引用的編號只在作者排除的頁籤有條目，系統不從排除頁籤取設定：{value}（{row['key']}，第 {row['line']} 行）")
        # index lines: detail checks
        for item in self.index_lines:
            canonical = canonical_id(item["id"])
            entries = entries_by_canonical.get(canonical)
            if not entries:
                if canonical in excluded_by_canonical:
                    lines = [item["line"], *excluded_by_canonical[canonical]]
                    self.add("DETAIL_ONLY_IN_EXCLUDED", keys=[item["id"]], lines=lines, raw=[item["id"]],
                             message=f"索引行的條目只在作者排除的頁籤，系統不從排除頁籤取設定：{item['id']}（第 {item['line']} 行）")
                else:
                    self.add("INDEX_WITHOUT_DETAIL", keys=[item["id"]], lines=[item["line"]],
                             message=f"索引行沒有對應的條目標題：{item['id']}（第 {item['line']} 行）")
                continue
            entry = next((candidate for candidate in entries if candidate["id"] == item["id"]), entries[0])
            keys = [entry["id"], item["id"]]
            if item["id"] != entry["id"]:
                # REG3-01: the same id spelled differently is still its index line; the author decides the spelling
                self.add("INDEX_TITLE_MISMATCH", keys=keys, lines=[item["line"], entry["line"]],
                         raw=["id-spelling", item["id"], entry["id"]],
                         message=(f"索引行的編號寫法與條目不同：索引 {item['id']}、條目 {entry['id']}（索引第 {item['line']} 行、"
                                  f"條目第 {entry['line']} 行）；比對時不計前導零，視為同一編號，請作者統一寫法"))
            if item["entry_title"] != entry["entry_title"]:
                self.add("INDEX_TITLE_MISMATCH", keys=keys, lines=[item["line"], entry["line"]],
                         raw=[item["entry_title"], entry["entry_title"]],
                         message=f"索引標題與條目標題不一致：{item['id']}（索引第 {item['line']} 行、條目第 {entry['line']} 行）")
            pointer = item["tab_pointer"]
            if pointer is not None and (entry["tab"] is None or pointer.casefold() != entry["tab"].casefold()):
                self.add("INDEX_TAB_MISMATCH", keys=keys, lines=[item["line"], entry["line"]],
                         raw=[pointer, entry["tab"]],
                         message=f"索引指向 {pointer} 頁，但條目位於 {_tab_key(entry['tab'])} 頁：{item['id']}（索引第 {item['line']} 行、條目第 {entry['line']} 行）")
        if self.format == FORMAT_3X:
            return  # 3.x items take their status from their own heading marker only (_section_status)
        # entries: evidence combination
        for entry in self.entries:
            evidence = []
            if entry["marker_raw"] is not None:
                evidence.append(self._evidence("entry-marker", entry["line"], entry["marker_raw"]))
                # REG3-03: a second status marker left at the end of the title (`〔候選〕〔已確認〕`) is evidence too
                inner = _MARKER_TAIL_RE.fullmatch(entry["entry_title"])
                if inner is not None and parse_status(inner.group(2), self.notes)["status_state"] in ("determined", "reserved"):
                    evidence.append(self._evidence("entry-marker", entry["line"], inner.group(2)))
            for item in index_by_canonical.get(canonical_id(entry["id"]), []):
                if item["marker_raw"] is not None:
                    evidence.append(self._evidence("index-marker", item["line"], item["marker_raw"]))
            for row in sorted(rows_citing.get(canonical_id(entry["id"]), []), key=lambda candidate: candidate["line"]):
                if row["status_state"] == "absent":
                    continue
                item = {"source": "row", "line": row["line"], "key": row["key"], "raw": row["status_raw"],
                        "status": row["status"], "status_state": row["status_state"],
                        "carried_over": row["carried_over"], "superseded": row["superseded"]}
                evidence.append(item)
            entry["evidence"] = evidence
            self._combine(entry, evidence)

    def _evidence(self, source: str, line: int, raw: str) -> dict[str, Any]:
        parsed = parse_status(raw, self.notes)
        return {"source": source, "line": line, "raw": raw, "status": parsed["status"], "status_state": parsed["status_state"],
                "carried_over": parsed["carried_over"], "superseded": parsed["superseded"]}

    def _combine(self, entry: dict[str, Any], evidence: list[dict[str, Any]]) -> None:
        determined = [item for item in evidence if item["status_state"] == "determined"]
        ambiguous = [item for item in evidence if item["status_state"] == "ambiguous"]
        reserved = [item for item in evidence if item["status_state"] == "reserved"]
        statuses = sorted({item["status"] for item in determined})
        key = entry["id"]
        if len(statuses) > 1 or (statuses and reserved):
            lines = [item["line"] for item in evidence if item["status_state"] in ("determined", "reserved")]
            raws = [item["raw"] for item in evidence if item["status_state"] in ("determined", "reserved")]
            entry.update(status=None, status_state="conflict", status_raw=(determined or reserved)[0]["raw"])
            self.add("STATUS_CONFLICT", keys=[key], lines=lines, raw=raws,
                     message=f"狀態證據互相矛盾：{key}（第 {_line_text(lines)} 行）；請作者決定")
            return
        if statuses:
            entry.update(
                status=statuses[0],
                status_state="determined",
                status_raw=determined[0]["raw"],
                carried_over=any(item["carried_over"] for item in determined),
                superseded=any(item["superseded"] for item in determined),
            )
            if entry["carried_over"]:
                entry["carried_note"] = CARRIED_NOTE
        elif reserved:
            entry.update(status=None, status_state="reserved", status_raw=reserved[0]["raw"])
        elif ambiguous:
            lines = [item["line"] for item in ambiguous]
            raws = [item["raw"] for item in ambiguous]
            entry.update(status=None, status_state="ambiguous", status_raw=ambiguous[0]["raw"])
            self.add("STATUS_AMBIGUOUS", keys=[key], lines=lines, raw=raws,
                     message=f"條目狀態只有無法判定的證據：{key}（第 {_line_text(lines)} 行）")
            return
        else:
            entry.update(status=None, status_state="absent", status_raw=None)
            self.add("STATUS_ABSENT", keys=[key], lines=[entry["line"]],
                     message=f"條目沒有任何狀態證據：{key}（第 {entry['line']} 行）")
            return
        if ambiguous:
            lines = [item["line"] for item in ambiguous]
            self.add("STATUS_MIXED_EVIDENCE", keys=[key], lines=lines, raw=[item["raw"] for item in ambiguous],
                     message=f"條目已有明確狀態，但另有無法判定的證據（第 {_line_text(lines)} 行）：{key}；保留明確狀態，請作者核對")

    def _duplicates(self) -> None:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        items = []
        for entry in self.entries:
            normalized = normalize_title(entry["entry_title"])
            entry["normalized_title"] = normalized
            if normalized:
                groups[normalized].append(entry)
                items.append((entry["id"], normalized))
        for normalized, entries in groups.items():
            ids = sorted({entry["id"] for entry in entries}, key=natural_key)
            if len(ids) > 1:
                lines = [entry["line"] for entry in entries]
                self.add("DUPLICATE_TITLE", keys=ids, lines=lines, raw=sorted({entry["entry_title"] for entry in entries}),
                         message=f"條目標題重複（正規化後相同）：{'、'.join(ids)}；請作者確認是否為同一設定")
        unique_items = list(dict.fromkeys(items))
        pairs, truncated = near_duplicate_pairs(unique_items)
        self.near_duplicates_truncated = truncated
        lines_by_id: dict[str, list[int]] = defaultdict(list)
        titles_by_id: dict[str, str] = {}
        for entry in self.entries:
            lines_by_id[entry["id"]].append(entry["line"])
            titles_by_id.setdefault(entry["id"], entry["entry_title"])
        for first, second, score in pairs:
            self.add("NEAR_DUPLICATE_TITLE", keys=[first, second], lines=lines_by_id[first] + lines_by_id[second],
                     raw=[titles_by_id.get(first, ""), titles_by_id.get(second, ""), score], extra={"jaccard": score},
                     message=f"條目標題相近（雙字組 Jaccard {score:.2f}）：{first}、{second}；僅供提示")

    def _excluded_mentions(self) -> None:
        codes = list(dict.fromkeys(code for _start, _end, code in self.context.excluded_spans if code))
        mentions: dict[str, list[int]] = {code: [] for code in codes}
        if codes:
            # REG3-05: one pass over the master (each non-ASCII line NFKC'd once) instead of one pass and one NFKC per
            # code. A mention is a whole token: a maximal run of [0-9A-Za-z-] (case-insensitive, as before) equal to a
            # code ignoring case; declared codes differ ignoring case (TAB_CODE_DUPLICATE), so a run names one code.
            code_pattern = re.compile("|".join(f"(?P<c{index}>{re.escape(code)})" for index, code in enumerate(codes)),
                                      re.IGNORECASE)
            for number, line in enumerate(self.stripped, start=1):
                if self.excluded(number) or not line:
                    continue
                texts = (line,) if line.isascii() else (line, unicodedata.normalize("NFKC", line))
                found = set()
                for text in texts:
                    for token in _CODE_TOKEN_RE.finditer(text):
                        match = code_pattern.fullmatch(token.group(0))
                        if match is not None:
                            found.add(match.lastgroup)
                for name in found:
                    mentions[codes[int(name[1:])]].append(number)
        for code in codes:
            lines = mentions[code]
            if lines:
                self.add("REFERENCES_EXCLUDED_TAB", lines=lines, raw=[code],
                         message=f"排除頁籤以外有 {len(lines)} 行提到排除頁籤 {code}（第 {_line_text(lines)} 行）；請作者確認這些內容是否也應排除")
        if self.master.bom:
            self.add("BOM_PRESENT", message="設定主檔開頭有 UTF-8 BOM；已容許並照常讀取")

    def _counts_not_imported(self) -> None:
        # a near-miss entry heading (for example `# 候選E｜…`) is counted once, as near_miss_entry_headings
        entry_lines = {entry["line"] for entry in self.entries} | self.near_miss_lines
        for number, line in enumerate(self.stripped, start=1):
            if self.excluded(number) or not line:
                continue
            if line.startswith("#"):
                level = self.heading_level.get(number, 0)
                if level in (1, 2) and number not in entry_lines:
                    text = author_sources.heading_level_and_text(line)[1]
                    for word in STATUS_WORDS:
                        if text.startswith(word):
                            self.status_sections[word] += 1
                            break
                continue
            if _TRIAL_LINE_RE.match(line):
                self.not_imported["trial_lines"] += 1
            elif _CPWI_LINE_RE.match(line):
                self.not_imported["cpwi_lines"] += 1
            elif _ALTERNATIVE_LINE_RE.match(line):
                self.not_imported["alternative_lines"] += 1
        self.not_imported["excluded_lines"] = sum(self.excluded_mask[1:self.total + 1])

    def _inventory(self) -> dict[str, Any]:
        not_imported = {name: int(self.not_imported.get(name, 0)) for name in (
            "trial_lines", "cpwi_lines", "alternative_lines", "tables_without_status_column", "compound_status_columns",
            "near_miss_status_tables", "preamble_tables", "id_lines_outside_range_sections", "excluded_lines",
            "near_miss_entry_headings", "id_like_subheadings",
        )}
        not_imported["status_sections"] = {word: int(self.status_sections[word]) for word in STATUS_WORDS if self.status_sections[word]}
        inventory = _base_inventory(self.context, parsed=True)
        inventory.update({
            "format": self.format,
            "sections": [dict(item) for item in self.section_headings],
            "entries": self.entries,
            "index_lines": self.index_lines,
            "rounds": self.rounds,
            "range_sections": self.range_sections,
            "rows": self.rows,
            "excluded_ids": self.excluded_ids,
            "not_imported": not_imported,
            "duplicate_check": {"near_duplicate_pairs_truncated": bool(getattr(self, "near_duplicates_truncated", False))},
        })
        inventory["issues"] = _problem_issues(self.context) + sorted(self.issues, key=_issue_sort_key)
        inventory["counts"] = summarize(inventory)
        return inventory


def _issue_sort_key(issue: dict[str, Any]) -> tuple[Any, ...]:
    order = {"error": 0, "ack": 1, "warn": 2}
    first_line = issue["lines"][0] if issue["lines"] else 0
    return (order.get(issue["severity"], 3), issue["code"], first_line, issue["issue_id"])


def _problem_issues(context: author_sources.AuthorContext) -> list[dict[str, Any]]:
    issues = []
    seen = set()
    for problem in context.problems:
        code = problem["code"] if problem["code"] in ISSUE_SEVERITY else "AUTHOR_SOURCES_INVALID"
        raw = [problem["tab"]] if problem.get("tab") is not None else [problem["message"]]
        issue = make_issue(code, message=problem["message"], lines=problem.get("lines", []), raw=raw)
        if issue["issue_id"] not in seen:
            seen.add(issue["issue_id"])
            issues.append(issue)
    return issues


def _base_inventory(context: author_sources.AuthorContext, *, parsed: bool) -> dict[str, Any]:
    spec = context.spec
    if context.tabs:
        tabs = [{"code": tab["code"], "heading_line": tab["heading_line"], "start": tab["start"], "end": tab["end"],
                 "excluded": bool(tab.get("excluded"))} for tab in context.tabs]
    elif context.master is not None and not spec.tabs and spec.tabs_complete:
        whole = bool(context.excluded_spans)
        tabs = [{"code": None, "heading_line": None, "start": 1, "end": context.master.line_count, "excluded": whole}]
    else:
        tabs = []
    return {
        "schema_version": INVENTORY_SCHEMA_VERSION,
        "kind": INVENTORY_KIND,
        "parsed": parsed,
        "master": context.master.summary() if context.master is not None else None,
        "author_sources_sha256": author_sources.block_sha256(spec.block),
        "round_size": spec.round_size,
        "status_notes": list(spec.status_notes),
        "tabs_declared": bool(spec.tabs),
        "tabs": tabs,
        "preamble": {"start": context.preamble[0], "end": context.preamble[1]} if context.preamble else None,
        "excluded_ranges": [{"tab": code, "start": start, "end": end} for start, end, code in context.excluded_spans],
        # FORMAT_2X / FORMAT_3X / FORMAT_MIXED once the master is read; None when the sources stop parsing first
        "format": None,
        # 3.x section headings: code, line and whether the author excluded them (no titles)
        "sections": [],
        "entries": [],
        "index_lines": [],
        "rounds": [],
        "range_sections": [],
        "rows": [],
        "excluded_ids": [],
        "not_imported": {},
        "issues": [],
    }


def summarize(inventory: dict[str, Any]) -> dict[str, Any]:
    """setting-scan 用的計數：各家族、頁籤、狀態與問題代碼。"""
    entries = inventory.get("entries", [])
    rows = inventory.get("rows", [])
    issues = inventory.get("issues", [])

    def count(items: Iterable[Any]) -> dict[str, int]:
        return dict(sorted(Counter(items).items(), key=lambda pair: natural_key(pair[0])))

    return {
        "entries": len(entries),
        "index_lines": len(inventory.get("index_lines", [])),
        "rounds": len(inventory.get("rounds", [])),
        "range_sections": len(inventory.get("range_sections", [])),
        "rows": len(rows),
        "excluded_ids": len(inventory.get("excluded_ids", [])),
        "entries_by_tab": count(_tab_key(entry.get("tab")) for entry in entries),
        "rows_by_tab": count(_tab_key(row.get("tab")) for row in rows),
        "entries_by_state": count(entry.get("status_state") for entry in entries),
        "rows_by_state": count(row.get("status_state") for row in rows),
        # COMPAT-09: an undetermined status (null) is counted as "unresolved", the token setting-search uses
        "entries_by_status": count(entry.get("status") or "unresolved" for entry in entries),
        "rows_by_status": count(row.get("status") or "unresolved" for row in rows),
        "issues_by_code": count(issue.get("code") for issue in issues),
        "issues_by_severity": count(issue.get("severity") for issue in issues),
    }


# ---------------------------------------------------------------------------
# public entry points


def _block_from(value: Any) -> Any:
    if isinstance(value, dict):
        if value.get("kind") == "author-sources" and "block" in value:
            return value["block"]
        if "authorSources" in value:
            return value["authorSources"]
        raise StudioCoreError(
            f"此專案未設定作者來源（authorSources）；請先以 {author_sources.COMMAND_HINT} 指定設定主檔",
            code="SETTING_MASTER_NOT_CONFIGURED",
        )
    raise StudioCoreError("掃描需要專案設定（novel.project.json）或 load_author_sources 的結果", code="AUTHOR_SOURCES_INVALID")


def scan_context(context: author_sources.AuthorContext) -> dict[str, Any]:
    """以已準備的作者來源（同一份已讀位元組）產生 inventory；設定問題成為全域錯誤並停止解析內容。"""
    if not isinstance(context, author_sources.AuthorContext):
        raise StudioCoreError("scan_context 需要 author_sources.prepare 的結果", code="AUTHOR_SOURCES_INVALID")
    block = context.spec.block
    if context.spec.setting_master is None and not (isinstance(block, dict) and "settingMaster" in block) and not context.problems:
        raise StudioCoreError(
            f"作者來源沒有設定主檔（authorSources.settingMaster）；請以 {author_sources.COMMAND_HINT} 指定",
            code="SETTING_MASTER_NOT_CONFIGURED",
        )
    if context.fatal or context.master is None:
        inventory = _base_inventory(context, parsed=False)
        issues = _problem_issues(context)
        if context.master is not None and context.master.bom:
            issues.append(make_issue("BOM_PRESENT", message="設定主檔開頭有 UTF-8 BOM；已容許並照常讀取"))
        inventory["issues"] = issues
        inventory["counts"] = summarize(inventory)
        return inventory
    try:
        return _Scanner(context).run()
    except StudioCoreError:
        raise
    except RecursionError:
        raise StudioCoreError("設定主檔結構過深，無法解析", code="SETTING_MASTER_INTERNAL") from None
    except Exception as exc:  # fail closed: never let author Markdown crash a host
        raise StudioCoreError(f"設定主檔解析失敗：{type(exc).__name__}", code="SETTING_MASTER_INTERNAL") from None


def scan(project_root: Any, config_or_sources: Any) -> dict[str, Any]:
    """§5.1：讀主檔一次並回傳 inventory；沒有 authorSources 或沒有設定主檔時以 SETTING_MASTER_NOT_CONFIGURED 拒絕。"""
    block = _block_from(config_or_sources)
    context = author_sources.prepare(project_root, block)
    return scan_context(context)


# ---------------------------------------------------------------------------
# helpers for the registry layer


def lookup_index(inventory: dict[str, Any]) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """lookup 用的索引（REG3-05）：登錄一次選取很多鍵（--baseline、長的 --key 清單）時不必每個鍵都掃過全部條目。"""
    ids: dict[str, list[dict[str, Any]]] = defaultdict(list)
    canonical: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in inventory.get("entries", []):
        ids[item.get("id")].append(item)
        canonical[canonical_id(item.get("id"))].append(item)
    for item in inventory.get("rows", []):
        rows[item.get("key")].append(item)
    return {"ids": ids, "canonical": canonical, "rows": rows}


def lookup(inventory: dict[str, Any], key: Any, *, index: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """依鍵找條目（鍵＝編號；3.x 設定項目的鍵＝`<章節代號>/<中文數字>`）或分類列（鍵＝`<tab or _>/<第一欄>`）；
    可能 0、1 或多筆（重複定義；分類列與 3.x 設定項目同鍵時兩者都列出）。

    條目須有完全相同的寫法才算找到；找到時，寫法不同的同一編號（REGISTRY-05，例如 `0153` 與 `153`）也一併列出，
    讓呼叫端視為重複定義。index 是同一份 inventory 的 lookup_index（查很多鍵時傳入）。"""
    if not isinstance(key, str) or not key:
        return []
    if index is not None:
        if "/" in key:
            return list(index["rows"].get(key, [])) + list(index["ids"].get(key, []))
        if not index["ids"].get(key):
            return []
        return list(index["canonical"].get(canonical_id(key), []))
    if "/" in key:
        return ([item for item in inventory.get("rows", []) if item.get("key") == key]
                + [item for item in inventory.get("entries", []) if item.get("id") == key])
    entries = inventory.get("entries", [])
    if not any(item.get("id") == key for item in entries):
        return []
    canonical = canonical_id(key)
    return [item for item in entries if item.get("id") == key or canonical_id(item.get("id")) == canonical]


def other_spellings(inventory: dict[str, Any], key: Any) -> list[str]:
    """主檔中與 key 為同一編號、寫法不同的條目編號（找不到鍵時提示用）。"""
    if not isinstance(key, str) or not key or "/" in key:
        return []
    canonical = canonical_id(key)
    found = {item.get("id") for item in inventory.get("entries", [])
             if item.get("id") != key and canonical_id(item.get("id")) == canonical}
    return sorted((value for value in found if isinstance(value, str)), key=natural_key)


def item_for_key(inventory: dict[str, Any], key: Any) -> dict[str, Any]:
    matches = lookup(inventory, key)
    if not matches:
        raise StudioCoreError(f"主檔目前沒有這個鍵：{key}", code="SETTING_KEY_UNKNOWN")
    if len(matches) > 1:
        raise StudioCoreError(f"主檔中這個鍵出現多次，須先由作者處理重複：{key}", code="SETTING_KEY_AMBIGUOUS")
    return matches[0]


def inventory_keys(inventory: dict[str, Any]) -> list[str]:
    keys = [entry["id"] for entry in inventory.get("entries", [])] + [row["key"] for row in inventory.get("rows", [])]
    return list(dict.fromkeys(keys))


def relevant_issues(inventory: dict[str, Any], keys: Iterable[Any], extra: Iterable[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """§5.4：全域問題 ∪ 鍵與選取交集的問題 ∪ 額外（例如選定輪次）的問題。"""
    selected = {str(key) for key in keys}
    additional = [issue for issue in extra if isinstance(issue, dict)]
    additional_ids = {issue.get("issue_id") for issue in additional}
    result = []
    seen = set()
    for issue in list(inventory.get("issues", [])) + additional:
        identifier = issue.get("issue_id")
        if identifier in seen:
            continue
        if issue.get("scope") == "global" or selected.intersection(issue.get("keys", [])) or identifier in additional_ids:
            seen.add(identifier)
            result.append(issue)
    return result


def parse_round_label(label: Any) -> tuple[int, int, str]:
    if not isinstance(label, str):
        raise StudioCoreError("輪次須寫成 AAA–BBB", code="SETTING_ROUND_INVALID")
    match = _ROUND_LABEL_RE.fullmatch(unicodedata.normalize("NFKC", label).strip())
    if match is None:
        raise StudioCoreError(f"輪次須寫成 AAA–BBB：{label[:40]}", code="SETTING_ROUND_INVALID")
    start, end = int(match.group(1)), int(match.group(2))
    if end < start or end - start > 10_000:
        raise StudioCoreError(f"輪次範圍無效：{label[:40]}", code="SETTING_ROUND_INVALID")
    return start, end, f"{start}–{end}"


ROUND_NOT_APPLICABLE_MESSAGE = ("3.x 段落格式的設定主檔沒有數字編號的輪次，--round 不適用；"
                                "請改用 --key <章節代號>/<中文數字>（例如 01/一，可重複）或 --baseline")


def select_round(inventory: dict[str, Any], label: Any, *, round_size: int | None = None) -> dict[str, Any]:
    """`--round AAA–BBB`：選取數字編號在範圍內的條目，並與有索引的輪次標題交叉核對（§5.4／UI-03）。

    3.x 段落格式的主檔沒有數字編號，以 SETTING_ROUND_NOT_APPLICABLE 拒絕（不回傳空的選取）。"""
    if isinstance(inventory, dict) and inventory.get("format") == FORMAT_3X:
        raise StudioCoreError(ROUND_NOT_APPLICABLE_MESSAGE, code="SETTING_ROUND_NOT_APPLICABLE")
    start, end, canonical = parse_round_label(label)
    size = round_size if type(round_size) is int and round_size > 0 else inventory.get("round_size", author_sources.ROUND_SIZE_DEFAULT)
    chosen: dict[str, None] = {}
    for entry in inventory.get("entries", []):
        entry_id = entry.get("id", "")
        number = _round_number(entry_id)
        if number is not None and start <= number <= end:
            chosen.setdefault(entry_id)
    selected = sorted(chosen, key=natural_key)
    scope = f"round:{canonical}"
    rounds = [item for item in inventory.get("rounds", []) if item.get("start") == start and item.get("end") == end]
    sections = [item for item in inventory.get("range_sections", []) if item.get("start") == start and item.get("end") == end]
    issues: list[dict[str, Any]] = []
    members: list[str] | None = None
    heading_line: int | None = None
    if len(rounds) > 1:
        lines = [item["heading_line"] for item in rounds]
        issues.append(make_issue("ROUND_HEADING_DUPLICATE", keys=selected, lines=lines, scope=scope, raw=[canonical],
                                 message=f"有 {len(rounds)} 個附索引的 {canonical} 輪次標題（第 {_line_text(lines)} 行），無法判定以哪一個為準"))
    elif rounds:
        members = list(rounds[0].get("member_ids", []))
        heading_line = rounds[0]["heading_line"]
    else:
        fallback = sections[0] if len(sections) == 1 else None
        lines = [item["heading_line"] for item in sections]
        if fallback is not None:
            members = [value for value in fallback.get("detail_ids", []) if value.isdigit()]
            heading_line = fallback["heading_line"]
        issues.append(make_issue("ROUND_INDEX_MISSING", keys=selected, lines=lines, scope=scope, raw=[canonical],
                                 message=f"{canonical} 沒有附索引的輪次標題；改以範圍內的條目標題選取，請作者確認"))
    # REGISTRY-05: compare numbers, not spellings (a consistently zero-padded round 0901–0910 cross-checks cleanly);
    # the original spellings stay in raw, and an index member spelled differently from its entry is still reported
    selected_by_number: dict[int, list[str]] = defaultdict(list)
    for value in selected:
        selected_by_number[_round_number(value)].append(value)
    member_numbers = {_round_number(value) for value in (members or [])} - {None}
    missing_entries = [str(number) for number in range(start, end + 1) if number not in selected_by_number]
    member_extra = [value for value in (members or [])
                    if _round_number(value) is None or not start <= _round_number(value) <= end]
    member_missing = [str(number) for number in range(start, end + 1) if members is not None and number not in member_numbers]
    member_spelling = [value for value in (members or [])
                       if _round_number(value) in selected_by_number and value not in selected_by_number[_round_number(value)]]
    if missing_entries or member_extra or member_missing or member_spelling:
        details: dict[str, Any] = {"missing_entries": missing_entries, "index_extra": member_extra, "index_missing": member_missing}
        spelling_text = ""
        if member_spelling:
            details["index_spelling_differs"] = member_spelling
            spelling_text = f"、索引寫法與條目不同 {len(member_spelling)}"
        issues.append(make_issue(
            "ROUND_MEMBERS_MISMATCH", keys=selected, lines=[heading_line] if heading_line else [], scope=scope,
            raw=[canonical, details],
            message=(f"{canonical} 的索引成員或條目與範圍不一致（缺條目 {len(missing_entries)}、索引多 {len(member_extra)}、"
                     f"索引缺 {len(member_missing)}{spelling_text}）"),
        ))
    if len(selected) != size:
        issues.append(make_issue("ROUND_SIZE", keys=selected, lines=[heading_line] if heading_line else [], scope=scope,
                                 raw=[canonical, len(selected), size],
                                 message=f"{canonical} 選到 {len(selected)} 項，與每輪 {size} 項不同；這只是提醒，確認後可登錄"))
    # REGISTRY-01: a near-miss heading whose number falls in the round is a would-be member the author must decide on
    issues.extend(near_miss_issues(inventory, start=start, end=end))
    return {"label": canonical, "start": start, "end": end, "keys": selected, "heading_line": heading_line,
            "round_headings": [item["heading_line"] for item in rounds], "issues": issues}


def similar_titles(inventory: dict[str, Any], title: Any, *, limit: int = SIMILAR_LIMIT,
                   threshold: float = NEAR_DUPLICATE_THRESHOLD) -> dict[str, Any]:
    """`--similar-to`：正規化後完全相同者與雙字組 Jaccard ≥ 門檻的前幾名（僅供提示）。"""
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        raise StudioCoreError("比對標題必須是 1 到 200 字的字串", code="SETTING_SEARCH_INVALID")
    normalized = normalize_title(title)
    exact = []
    near = []
    for entry in inventory.get("entries", []):
        other = entry.get("normalized_title")
        if other is None:
            other = normalize_title(entry.get("entry_title", ""))
        if not other or not normalized:
            continue
        if other == normalized:
            exact.append({"key": entry["id"], "entry_title": entry["entry_title"], "line": entry["line"]})
            continue
        score = bigram_jaccard(normalized, other, normalized=True)
        if score >= threshold:
            near.append({"key": entry["id"], "entry_title": entry["entry_title"], "line": entry["line"], "jaccard": round(score, 4)})
    near.sort(key=lambda item: (-item["jaccard"], natural_key(item["key"])))
    return {"title": title, "normalized": normalized, "exact": exact, "near": near[:max(0, int(limit))]}

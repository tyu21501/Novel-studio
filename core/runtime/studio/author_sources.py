"""作者來源設定（novel.project.json 的 authorSources）：驗證、頁籤對照、排除範圍與排除來源引用檢查。

本模組只讀作者檔案：不寫入、不移動、不改寫，也不回傳主檔正文。設定沒有 authorSources 時，
所有檢查都是 no-op（舊專案與 init 建立的專案不受影響）。除 StudioCoreError 外不丟出其他例外。

主要介面：
- ``load_author_sources(project_root, config) -> (sources | None, problems)``：驗證 §2.3 的每條規則。
- ``evaluate_block(project_root, block)``：同上，但直接驗證尚未寫入設定的 authorSources 區塊（adopt 預覽用）。
- ``require_author_sources(project_root, config)``：有問題即以 AUTHOR_SOURCES_INVALID 拒絕。
- ``check_reference(project_root, config, ref, *, use)``：§2.4 的定位語法解析（NFKC、去除 Cf 與其餘預設可忽略
  字元）；乾淨定位的片段每一項都檢查，引用全文中每一處提到主檔或排除檔的地方都要有交代。被排除時以
  EXCLUDED_SOURCE_REFERENCE 拒絕，無法判定時以 AMBIGUOUS_MASTER_REFERENCE 拒絕。
- ``check_evidence_lines(...)``：以已驗證的位元組判斷敘事證據行範圍是否落在排除範圍；
  ``evidence_spans`` ／ ``check_evidence_span`` 讓呼叫端每個 (路徑, sha256) 只計算一次排除範圍。
- ``protected_identity(project_root, config, relative)``：以檔案身分（st_dev、st_ino）判斷一個路徑是否為設定主檔
  或作者排除的檔案（硬連結或符號連結的別名也算），供 workbench.project_read 與敘事證據使用。
- ``project_contract_issues(project_root, config, kind, payload) -> list[str]``：契約登錄時的專案檢查。
- 頁籤對照輔助：``heading_at_line``、``h1_lines_containing``、``resolve_tab_map``、``tab_spans``；``heading_plain_text``
  去除 Markdown 粗體標記與反斜線跳脫（Google 文件匯出的 `# **01｜標題**`），頁籤標題與 3.x 段落標題都以它比對。
"""
from __future__ import annotations

import bisect
import copy
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import posixpath
import re
import stat
import unicodedata
from typing import Any, Iterable, Sequence
from urllib.parse import unquote

from runtime.studio.studio_core import StudioCoreError, canonical_json_bytes, safe_relative_path


MASTER_MAX_BYTES = 8 * 1024 * 1024
UTF8_BOM = b"\xef\xbb\xbf"
BLOCK_KEYS = frozenset({"readOnly", "settingMaster", "tabs", "excluded", "roundSize", "statusNotes"})
TAB_KEYS = frozenset({"code", "heading"})
EXCLUDED_REQUIRED_KEYS = frozenset({"path", "reason", "decisionRef"})
EXCLUDED_KEYS = EXCLUDED_REQUIRED_KEYS | {"tab"}
MAX_TABS = 64
MAX_EXCLUDED = 64
MAX_STATUS_NOTES = 64
MAX_STATUS_NOTE_CHARS = 40
MAX_HEADING_CHARS = 500
MAX_PATH_CHARS = 1_000
MAX_REF_CHARS = 1_000
MAX_REASON_CHARS = 2_000
MAX_REFERENCE_INPUT_CHARS = 4_096
ROUND_SIZE_DEFAULT = 10
ROUND_SIZE_MIN = 1
ROUND_SIZE_MAX = 1_000
COMMAND_HINT = "novel_agents.py author-sources"
CONTRACT_KINDS = frozenset({"story-contract", "spoiler-boundary", "planning-contract"})
PLANNING_STATUS_VALUES = frozenset({"approved", "dynamic", "candidate", "withdrawn", "unresolved"})

# A status note may extend the closed note list only; it must never carry a status or decision word (§2.3).
STATUS_NOTE_FORBIDDEN_WORDS = (
    "已確認", "沿用", "試用", "候選", "撤回", "已定", "保留", "待選", "已採", "定案", "確認", "採用", "作者保留",
)
# Built-in notes that a project note must not duplicate; 取代 stays reserved for 已撤回 (§5.2).
BUILTIN_LITERAL_NOTES = ("尚未採用", "細項暫緩", "取代")
STATUS_NOTE_FORBIDDEN_CHARACTERS = "／，；、｜〔〕|"

TAB_CODE_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,15}")
ENTRY_ID_PATTERN = r"(?:[0-9]+|[A-Z]|[A-Z]+-[0-9]{2,3})"
ENTRY_ID_RE = re.compile(ENTRY_ID_PATTERN)
# Applied with fullmatch to a line after removing '\r' and trailing whitespace.
ENTRY_H2_RE = re.compile(r"## (" + ENTRY_ID_PATTERN + r")｜(.*)")
LEGACY_ENTRY_H1_RE = re.compile(r"# 候選 ([A-Z])｜(.*)")
HEADING_RE = re.compile(r"(#{1,6})(?:[ \t](.*))?")

_SCHEME_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):")
_LINE_SPEC_ONLY_RE = re.compile(r"[Ll]?[0-9]+(?:[-–][Ll]?[0-9]+)?(?=$|[#@])")
_PATH_LINE_SUFFIX_RE = re.compile(r":([Ll]?)([0-9]+)(?:([-–])([Ll]?)([0-9]*))?$")
_FRAGMENT_LINE_RE = re.compile(r"[Ll]([0-9]+)(?:[-–][Ll]?([0-9]+))?")
_FRAGMENT_TOKEN_RE = re.compile(r"[0-9A-Za-z-]+")
_DRIVE_RE = re.compile(r"[A-Za-z]:(?:/|$)")
_MAX_LINE_NUMBER_DIGITS = 9


@dataclass(frozen=True)
class MasterText:
    """主檔的已驗證位元組與行；行號自 1 起，行尾 '\\r' 已去除（未去除其他尾端空白）。"""

    path: str
    raw: bytes
    sha256: str
    bom: bool
    lines: tuple[str, ...]

    @property
    def line_count(self) -> int:
        return len(self.lines)

    def summary(self) -> dict[str, Any]:
        return {"path": self.path, "sha256": self.sha256, "bytes": len(self.raw), "lines": len(self.lines), "bom": self.bom}


@dataclass
class SourcesSpec:
    """authorSources 區塊的形狀驗證結果（不讀檔）。"""

    block: Any
    read_only: bool = False
    setting_master: str | None = None
    master_norm: str | None = None
    tabs: list[dict[str, str]] = field(default_factory=list)
    excluded: list[dict[str, Any]] = field(default_factory=list)
    round_size: int = ROUND_SIZE_DEFAULT
    status_notes: tuple[str, ...] = ()
    problems: list[dict[str, Any]] = field(default_factory=list)
    fatal: bool = False
    tabs_complete: bool = True

    @property
    def excluded_tab_codes(self) -> list[str]:
        return [item["tab"] for item in self.excluded if item.get("tab")]

    @property
    def whole_file_exclusions(self) -> list[str]:
        return [item["path_norm"] for item in self.excluded if not item.get("tab")]


@dataclass
class AuthorContext:
    """一次呼叫內共用的驗證結果；主檔只讀一次。"""

    root: Path
    spec: SourcesSpec
    master: MasterText | None
    tabs: list[dict[str, Any]]
    preamble: tuple[int, int] | None
    excluded_spans: list[tuple[int, int, str | None]]
    problems: list[dict[str, Any]]
    fatal: bool
    raw_root: Path | None = None
    _entry_lines: dict[str, list[int]] | None = None
    _entry_shapes: list[tuple[tuple[str, int], tuple[int, ...]]] | None = None
    _h1_texts: dict[str, list[int]] | None = None
    _files: dict[tuple[str, str | None, bool], tuple[tuple[int, int, int, bool], ...]] = field(default_factory=dict)
    _protected: "_ProtectedFiles | None" = None
    _names: list[tuple[str, str, str]] | None = None
    _heads: list[str] | None = None

    @property
    def has_excluded_master_spans(self) -> bool:
        return bool(self.excluded_spans)

    def regular_files(self, relative: str, original: str | None = None, *, follow: bool = False) -> tuple[tuple[int, int, int, bool], ...]:
        """專案內這個正規化相對路徑的一般檔案：[(st_dev, st_ino, st_nlink, 是否經過連結)]；只看中繼資料，不讀內容。

        original 是未 casefold 的寫法：給了時大小寫依檔案系統判斷（見 _matching_entries）。follow=False 不經連結。
        """
        key = (relative, original, follow)
        if key not in self._files:
            self._files[key] = _regular_file_ids(self.root, relative, original, follow=follow)
        return self._files[key]

    def protected_files(self) -> "_ProtectedFiles":
        """設定主檔、整檔排除檔與排除資料夾內一般檔案的檔案身分（每次呼叫只列一次，有上限）。"""
        if self._protected is None:
            self._protected = _protected_files(self.root, self.spec)
        return self._protected

    def other_regular_file(self, relative: str, spellings: Sequence[str] = ()) -> bool:
        """這個相對路徑（引用裡的寫法之一；大小寫依檔案系統）是否為專案內實際存在、且不是設定主檔或排除檔的另一個一般檔案。

        沒有寫法可比對時不算（fail closed）；排除資料夾沒列完時，有其他硬連結的檔案也不算。
        """
        protected = self.protected_files()
        for original in spellings:
            for dev, ino, nlink, _via in self.regular_files(relative, original):
                if protected.kind((dev, ino), linked=nlink > 1) is None:
                    return True
        return False

    def entry_shapes(self) -> list[tuple[tuple[str, int], tuple[int, ...]]]:
        """條目編號的正規形式（不計前導零）→ 標題行號，供條目範圍（`901–910`）判斷；只讀編號。"""
        if self._entry_shapes is None:
            shapes = []
            for entry_id, numbers in self.entry_heading_lines().items():
                shape = _entry_shape(entry_id)
                if shape is not None:
                    shapes.append((shape, tuple(numbers)))
            self._entry_shapes = shapes
        return self._entry_shapes

    def entry_heading_lines(self) -> dict[str, list[int]]:
        """所有條目標題行（含排除範圍內，只讀編號），供 §2.4 解析；鍵為 casefold 後的編號。"""
        if self._entry_lines is None:
            mapping: dict[str, list[int]] = {}
            if self.master is not None:
                for number, entry_id in iter_entry_heading_ids(self.master.lines):
                    mapping.setdefault(entry_id.casefold(), []).append(number)
            self._entry_lines = mapping
        return self._entry_lines

    def h1_text_lines(self) -> dict[str, list[int]]:
        """一級標題文字（NFKC、casefold、去頭尾空白）→ 行號；只用於比對，不回傳文字。

        去除 Markdown 粗體標記與反斜線跳脫後的寫法（heading_plain_text）也是同一行的鍵，所以 `# **15B｜標題**` 這種
        粗體標題也能以 `15B｜標題` 對到（排除頁籤的標題文字照樣拒絕）。

        原文與去除粗體後的寫法刻意共用同一張表：未排除的 `# 附錄` 與排除的 `# **附錄**` 並存時，引用 `附錄` 有兩種
        解讀，_resolve_fragment 只要任一行在排除範圍就拒絕（fail closed），不採 resolve_tab_map 宣告頁籤時的
        「原文相符優先」；未排除的那一頁仍可用頁籤代號或行號引用。引用那一側也同樣去除粗體再查一次（_resolve_fragment
        的 heading_lines），所以反過來的排列（排除的 `# 附錄`、未排除的 `# **附錄**`）引用 `**附錄**` 也拒絕。"""
        if self._h1_texts is None:
            mapping: dict[str, list[int]] = {}
            if self.master is not None:
                for number, text in h1_headings(self.master.lines):
                    folded = _fold(text)
                    mapping.setdefault(folded, []).append(number)
                    plain = _fold(heading_plain_text(text))
                    if plain and plain != folded:
                        mapping.setdefault(plain, []).append(number)
            self._h1_texts = mapping
        return self._h1_texts


# ---------------------------------------------------------------------------
# small helpers


def _problem(code: str, message: str, *, lines: Iterable[int] = (), fatal: bool = True, tab: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "message": message, "lines": sorted({int(n) for n in lines}), "fatal": fatal}
    if tab is not None:
        item["tab"] = tab
    return item


def _public_problem(problem: dict[str, Any]) -> dict[str, Any]:
    result = {"code": problem["code"], "message": problem["message"], "lines": list(problem.get("lines", []))}
    if problem.get("tab") is not None:
        result["tab"] = problem["tab"]
    return result


def _has_bad_characters(value: str) -> bool:
    """C0/C1 控制字元、代理字元與 U+2028/U+2029 不得進入設定字串（§4.1 INT-14）。"""
    for character in value:
        if character in ("\u2028", "\u2029"):
            return True
        category = unicodedata.category(character)
        if category in ("Cc", "Cs"):
            return True
    return False


def _clean_string(value: Any, *, max_chars: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= max_chars and not _has_bad_characters(value)


def _fold(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold().strip()


def _short(value: str, limit: int = 300) -> str:
    return value if len(value) <= limit else value[:limit] + "…"


def _line_list(lines: Sequence[int], limit: int = 20) -> str:
    shown = [str(n) for n in list(lines)[:limit]]
    text = "、".join(shown) if shown else "無"
    if len(lines) > limit:
        text += f"…（共 {len(lines)} 行）"
    return text


def block_sha256(block: Any) -> str | None:
    """authorSources 區塊的 canonical JSON sha256；無法序列化（例如含代理字元）時回傳 None。"""
    try:
        return hashlib.sha256(canonical_json_bytes(block)).hexdigest()
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return None


# ---------------------------------------------------------------------------
# master text and headings (shared with setting_master and adopt)


def split_master_lines(text: str) -> list[str]:
    """以 '\\n' 分行並去除每行行尾一個 '\\r'；檔尾換行後的空片段不算一行。"""
    parts = text.split("\n")
    if parts and parts[-1] == "":
        parts.pop()
    return [part[:-1] if part.endswith("\r") else part for part in parts]


def decode_master(raw: bytes) -> tuple[str, bool]:
    """UTF-8 解碼，容許並回報 BOM；不是 UTF-8 時以 MASTER_UNREADABLE 拒絕。"""
    if not isinstance(raw, (bytes, bytearray)):
        raise StudioCoreError("主檔內容必須是位元組", code="MASTER_UNREADABLE")
    bom = bytes(raw[:3]) == UTF8_BOM
    body = bytes(raw[3:]) if bom else bytes(raw)
    try:
        return body.decode("utf-8"), bom
    except UnicodeDecodeError as exc:
        raise StudioCoreError(f"設定主檔不是有效的 UTF-8（位元組位置 {exc.start}）", code="MASTER_UNREADABLE") from None


def master_from_bytes(path: str, raw: bytes) -> MasterText:
    text, bom = decode_master(raw)
    return MasterText(path=path, raw=bytes(raw), sha256=hashlib.sha256(raw).hexdigest(), bom=bom, lines=tuple(split_master_lines(text)))


def _as_lines(source: MasterText | bytes | Sequence[str]) -> Sequence[str]:
    if isinstance(source, MasterText):
        return source.lines
    if isinstance(source, (bytes, bytearray)):
        text, _bom = decode_master(bytes(source))
        return split_master_lines(text)
    if isinstance(source, (list, tuple)) and all(isinstance(line, str) for line in source):
        return source
    raise StudioCoreError("主檔行必須是 MasterText、位元組或字串序列", code="MASTER_UNREADABLE")


def heading_level_and_text(line: str) -> tuple[int, str]:
    """ATX 標題層級（1–6；非標題為 0）與標題文字；line 應已去除行尾空白。"""
    match = HEADING_RE.fullmatch(line)
    if match is None:
        return 0, ""
    return len(match.group(1)), match.group(2) or ""


# CommonMark: a backslash before ASCII punctuation is an escape (Google Docs' Markdown export writes `\*`, `\|`, `\_` …).
_MARKDOWN_ESCAPABLE = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")


def heading_plain_text(text: Any) -> str:
    """標題文字去除 Markdown 粗體標記與反斜線跳脫後的寫法（頭尾空白也去除），供頁籤標題與 3.x 段落標題比對。

    反斜線接 ASCII 標點是跳脫，留下該標點本身（`\\*` → `*`、`\\|` → `|`）；未跳脫的 `*`（不論連續幾個：`**…**` 粗體、
    `*…*`、`***…***`；Google 文件匯出時字元本身的 `*` 一律跳脫）與兩個以上連續的 `_`（`__…__`）是格式標記，一律去除。
    刪除線 `~~` 不去除（刪除的段落不當成原文）。不做 NFKC，也不改動其他字元；非字串回傳空字串。"""
    if not isinstance(text, str):
        return ""
    if "\\" not in text and "*" not in text and "__" not in text:
        return text.strip()
    kept: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        character = text[index]
        if character == "\\" and index + 1 < length and text[index + 1] in _MARKDOWN_ESCAPABLE:
            kept.append(text[index + 1])
            index += 2
            continue
        if character == "*" or (character == "_" and index + 1 < length and text[index + 1] == "_"):
            while index < length and text[index] == character:
                index += 1
            continue
        kept.append(character)
        index += 1
    return "".join(kept).strip()


def h1_headings(source: MasterText | bytes | Sequence[str]) -> list[tuple[int, str]]:
    """所有 `# ` 一級標題（§2.3 `^# (.*)$`，比對前去除行尾空白）：[(行號, 標題文字)]。"""
    result = []
    for number, line in enumerate(_as_lines(source), start=1):
        stripped = line.rstrip()
        if stripped.startswith("# "):
            result.append((number, stripped[2:]))
    return result


def heading_at_line(source: MasterText | bytes | Sequence[str], line_number: Any) -> str:
    """`--tab CODE@LINE`：回傳該行的一級標題全文（去除行尾空白）；不是一級標題即拒絕。"""
    lines = _as_lines(source)
    if type(line_number) is not int or not 1 <= line_number <= len(lines):
        raise StudioCoreError(f"行號超出主檔範圍：{line_number}（主檔共 {len(lines)} 行）", code="TAB_HEADING_NOT_FOUND")
    stripped = lines[line_number - 1].rstrip()
    if not stripped.startswith("# ") or not stripped[2:].strip():
        raise StudioCoreError(f"主檔第 {line_number} 行不是有文字的一級標題（# ）", code="TAB_HEADING_NOT_FOUND")
    return stripped[2:]


def _declared_heading_forms(heading: str) -> tuple[str, ...]:
    """宣告的頁籤標題可能是作者看到的文字（`*`、`_` 是字元本身），也可能照抄 Markdown（`**01｜標題**`、`\\_`）：兩種都試。"""
    return tuple(form for form in dict.fromkeys((heading.strip(), heading_plain_text(heading))) if form)


def h1_lines_containing(source: MasterText | bytes | Sequence[str], text: Any) -> list[int]:
    """TAB_HEADING_NOT_FOUND 的提示：含指定文字（NFKC、不分大小寫；原文或去除粗體標記與反斜線跳脫後）的一級標題行號。"""
    if not isinstance(text, str) or not text.strip():
        return []
    needles = {_fold(text), *(_fold(form) for form in _declared_heading_forms(text))} - {""}
    result = []
    for number, heading in h1_headings(source):
        haystacks = (_fold(heading), _fold(heading_plain_text(heading)))
        if any(needle in haystack for needle in needles for haystack in haystacks):
            result.append(number)
    return result


def tab_spans(heading_lines: Sequence[int], total_lines: int) -> list[tuple[int, int]]:
    """頁籤 k 由其標題行起，到頁籤 k+1 標題行前一行；最後一個頁籤到檔尾。"""
    spans = []
    for index, start in enumerate(heading_lines):
        end = heading_lines[index + 1] - 1 if index + 1 < len(heading_lines) else total_lines
        spans.append((start, end))
    return spans


def resolve_tab_map(source: MasterText | bytes | Sequence[str], tabs: Sequence[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把宣告的頁籤（依序）對到唯一相符的一級標題行並計算範圍；回傳 (resolved, problems)。

    先比對原文（去除行尾空白）；原文沒有相符的一級標題時，改以一級標題去除 Markdown 粗體標記與反斜線跳脫後的寫法
    （heading_plain_text）比對宣告標題的原字（去頭尾空白）或同樣去除後的寫法，所以 `# **01｜標題**` 這種 Google 文件
    匯出的粗體標題也能以 `01｜標題` 宣告；兩種讀法對到的行合計不是恰好一行時照常拒絕。"""
    lines = _as_lines(source)
    occurrences: dict[str, list[int]] = {}
    plain_occurrences: dict[str, list[int]] = {}
    for number, text in h1_headings(lines):
        occurrences.setdefault(text, []).append(number)
        plain = heading_plain_text(text)
        if plain:
            plain_occurrences.setdefault(plain, []).append(number)
    problems: list[dict[str, Any]] = []
    located: list[tuple[dict[str, Any], int]] = []
    for tab in tabs:
        code = tab.get("code")
        heading = tab.get("heading")
        if not isinstance(code, str) or not isinstance(heading, str) or not heading.strip():
            problems.append(_problem("AUTHOR_SOURCES_INVALID", "頁籤宣告必須有代號與標題", tab=code if isinstance(code, str) else None))
            continue
        matches = occurrences.get(heading.rstrip(), [])
        if not matches:
            matches = sorted({number for form in _declared_heading_forms(heading) for number in plain_occurrences.get(form, [])})
        if len(matches) == 1:
            located.append((tab, matches[0]))
            continue
        if not matches:
            containing = h1_lines_containing(lines, heading)
            problems.append(_problem(
                "TAB_HEADING_NOT_FOUND",
                f"頁籤 {code} 的標題在主檔找不到完全相同的一級標題；含此文字的一級標題行：{_line_list(containing)}",
                lines=containing, tab=code,
            ))
        else:
            problems.append(_problem(
                "TAB_HEADING_NOT_FOUND",
                f"頁籤 {code} 的標題在主檔出現 {len(matches)} 次（第 {_line_list(matches)} 行），無法唯一對應",
                lines=matches, tab=code,
            ))
    previous = 0
    for tab, number in located:
        if number <= previous:
            problems.append(_problem(
                "TAB_ORDER", f"頁籤 {tab['code']} 位於主檔第 {number} 行，順序與宣告不符（須依主檔由上而下宣告）",
                lines=[previous, number], tab=tab["code"],
            ))
        previous = max(previous, number)
    if problems:
        return [], problems
    heading_lines = [number for _tab, number in located]
    resolved = []
    for (tab, number), (start, end) in zip(located, tab_spans(heading_lines, len(lines))):
        resolved.append({"code": tab["code"], "heading": tab["heading"], "heading_line": number, "start": start, "end": end})
    return resolved, []


def iter_entry_heading_ids(lines: Sequence[str]) -> Iterable[tuple[int, str]]:
    """全檔條目標題的編號（H2 `## <ID>｜`、舊式 H1 `# 候選 <A-Z>｜`）；只讀編號與行號。"""
    for number, line in enumerate(lines, start=1):
        if not line.startswith("#"):
            continue
        stripped = line.rstrip()
        match = ENTRY_H2_RE.fullmatch(stripped) or LEGACY_ENTRY_H1_RE.fullmatch(stripped)
        if match is not None:
            yield number, match.group(1)


# ---------------------------------------------------------------------------
# block shape validation (no file access)


# Default_Ignorable_Code_Point characters outside category Cf (Unicode DerivedCoreProperties): the combining grapheme
# joiner, the Hangul fillers, the Khmer inherent vowels, the Mongolian free variation selectors, the variation selectors
# (VS1–VS256) and the reserved default-ignorable code points. They render as nothing, so §2.4 removes them like Cf.
_IGNORABLE_RANGES = ((0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x2065, 0x2065),
                     (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0xE0000, 0xE0FFF))
_IGNORABLE_CODE_POINTS = frozenset(code for start, end in _IGNORABLE_RANGES for code in range(start, end + 1))


def _invisible(character: str) -> bool:
    return unicodedata.category(character) == "Cf" or ord(character) in _IGNORABLE_CODE_POINTS


def normalize_reference_text(value: str) -> str:
    """§2.4 步驟 1：NFKC 後移除看不見的字元，再 NFKC 一次。

    移除所有 Unicode Cf 類字元（零寬空格、BOM、字詞連接符、軟連字號等複製貼上殘留），以及其餘預設可忽略字元
    （Default_Ignorable_Code_Point：組合字形連接符 U+034F、異體字選擇符、蒙古文自由異體選擇符、高棉文固有母音、
    韓文填充字與保留的預設可忽略碼位）。
    """
    if value.isascii():
        return value
    text = unicodedata.normalize("NFKC", value)
    if any(_invisible(character) for character in text):
        text = unicodedata.normalize("NFKC", "".join(character for character in text if not _invisible(character)))
    return text


# NFKC maps U+FF61 (｡) to U+3002 (。); both read as the dot of a file name (`MASTER。md`) when a path is compared with
# the protected names. A path part made only of dots keeps its 。 so the fold never creates `.` or `..`.
_IDEOGRAPHIC_FULL_STOP = "\u3002"


def _fold_name_dots(path: str) -> str:
    if _IDEOGRAPHIC_FULL_STOP not in path:
        return path
    parts = []
    for part in path.split("/"):
        folded = part.replace(_IDEOGRAPHIC_FULL_STOP, ".")
        parts.append(part if folded.strip(".") == "" else folded)
    return "/".join(parts)


def _normalize_path_text(value: str, *, home: bool = False, fold: bool = True) -> tuple[str, bool]:
    """路徑正規化：'\\'→'/'、合併 '//'、去掉開頭 './'、lexical normpath、'。' 當成 '.'、casefold；回傳 (路徑, 是否在根外)。

    home=True（引用用）時，開頭的 `~` 或 `~user/` 是家目錄，視為專案外（適用結尾比對；fail closed）。
    fold=False 時不 casefold（保留寫法，供依檔案系統判斷大小寫）。
    """
    text = value.replace("\\", "/")
    if re.match(r"[A-Za-z]:[^/]", text):
        text = text[:2] + "/" + text[2:]  # drive-relative `C:name` is outside the project (fail closed)
    text = re.sub(r"/{2,}", "/", text)
    while text.startswith("./"):
        text = text[2:]
    absolute = text.startswith("/") or _DRIVE_RE.match(text) is not None or (home and text.startswith("~"))
    normalized = posixpath.normpath(text) if text else ""
    if normalized == ".":
        normalized = ""
    escaping = normalized == ".." or normalized.startswith("../")
    normalized = _fold_name_dots(normalized)
    return (normalized.casefold() if fold else normalized), absolute or escaping


def normalize_config_path(value: str) -> str:
    return _normalize_path_text(normalize_reference_text(value))[0]


def parse_block(block: Any) -> SourcesSpec:
    """驗證 authorSources 區塊形狀（§2.3），不讀檔；問題列在 spec.problems。"""
    spec = SourcesSpec(block=block)
    problems = spec.problems
    if not isinstance(block, dict):
        problems.append(_problem("AUTHOR_SOURCES_INVALID", "authorSources 必須是物件"))
        spec.fatal = True
        return spec
    unknown = sorted(str(key) for key in block if key not in BLOCK_KEYS)
    if unknown:
        problems.append(_problem("AUTHOR_SOURCES_INVALID", f"authorSources 含未定義欄位：{'、'.join(_short(k, 60) for k in unknown)}", fatal=False))
    if block.get("readOnly") is not True:
        problems.append(_problem("AUTHOR_SOURCES_INVALID", "authorSources.readOnly 必須為 true（系統只讀作者檔案）", fatal=False))
    spec.read_only = block.get("readOnly") is True

    master = block.get("settingMaster")
    if master is not None:
        if not _clean_string(master, max_chars=MAX_PATH_CHARS) or not safe_relative_path(master):
            problems.append(_problem("AUTHOR_SOURCES_INVALID", "authorSources.settingMaster 必須是專案內的安全相對路徑"))
        else:
            spec.setting_master = master
            spec.master_norm = normalize_config_path(master)

    tabs = block.get("tabs", [])
    seen_codes: dict[str, str] = {}
    if not isinstance(tabs, list) or len(tabs) > MAX_TABS:
        problems.append(_problem("AUTHOR_SOURCES_INVALID", f"authorSources.tabs 必須是陣列（最多 {MAX_TABS} 項）"))
        spec.tabs_complete = False
        tabs = []
    for index, tab in enumerate(tabs):
        if not isinstance(tab, dict) or set(tab) != TAB_KEYS:
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"authorSources.tabs 第 {index + 1} 項必須是只含 code 與 heading 的物件"))
            spec.tabs_complete = False
            continue
        code, heading = tab["code"], tab["heading"]
        if not isinstance(code, str) or TAB_CODE_RE.fullmatch(code) is None:
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"頁籤代號格式不正確（英數字與連字號，最多 16 字）：第 {index + 1} 項"))
            spec.tabs_complete = False
            continue
        if not _clean_string(heading, max_chars=MAX_HEADING_CHARS):
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"頁籤 {code} 的標題必須是非空白、無控制字元且最多 {MAX_HEADING_CHARS} 字的字串", tab=code))
            spec.tabs_complete = False
            continue
        folded = code.casefold()
        if folded in seen_codes:
            problems.append(_problem("TAB_CODE_DUPLICATE", f"頁籤代號重複（不分大小寫）：{seen_codes[folded]} 與 {code}", tab=code))
            spec.tabs_complete = False
            continue
        seen_codes[folded] = code
        spec.tabs.append({"code": code, "heading": heading})
    if tabs and master is None:
        problems.append(_problem("AUTHOR_SOURCES_INVALID", "宣告了頁籤卻沒有設定主檔（authorSources.settingMaster）"))

    excluded = block.get("excluded", [])
    if not isinstance(excluded, list) or len(excluded) > MAX_EXCLUDED:
        problems.append(_problem("AUTHOR_SOURCES_INVALID", f"authorSources.excluded 必須是陣列（最多 {MAX_EXCLUDED} 項）"))
        excluded = []
    seen_exclusions: set[tuple[str, str | None]] = set()
    for index, item in enumerate(excluded):
        label = f"authorSources.excluded 第 {index + 1} 項"
        if not isinstance(item, dict) or not EXCLUDED_REQUIRED_KEYS <= set(item) or not set(item) <= EXCLUDED_KEYS:
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"{label}必須是含 path、reason、decisionRef（與選填 tab）的物件"))
            continue
        path = item["path"]
        if not _clean_string(path, max_chars=MAX_PATH_CHARS) or not safe_relative_path(path):
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"{label}的 path 必須是專案內的安全相對路徑"))
            continue
        path_norm = normalize_config_path(path)
        tab_code: str | None = None
        if "tab" in item:
            tab_value = item["tab"]
            if not isinstance(tab_value, str) or TAB_CODE_RE.fullmatch(tab_value) is None:
                problems.append(_problem("AUTHOR_SOURCES_INVALID", f"{label}的 tab 必須是頁籤代號"))
                continue
            if spec.master_norm is None or path_norm != spec.master_norm:
                problems.append(_problem("AUTHOR_SOURCES_INVALID", f"{label}：只有設定主檔可以指定排除頁籤（{_short(path, 120)}#{tab_value}）"))
                continue
            declared = seen_codes.get(tab_value.casefold())
            if declared is None:
                problems.append(_problem("EXCLUDED_TAB_UNDECLARED", f"排除的頁籤未在 authorSources.tabs 宣告：{tab_value}", tab=tab_value))
                continue
            tab_code = declared
        for key, limit in (("reason", MAX_REASON_CHARS), ("decisionRef", MAX_REF_CHARS)):
            if not _clean_string(item[key], max_chars=limit):
                problems.append(_problem("AUTHOR_SOURCES_INVALID", f"{label}的 {key} 必須是非空白、無控制字元且最多 {limit} 字的字串", fatal=False))
        identity = (path_norm, tab_code.casefold() if tab_code else None)
        if identity in seen_exclusions:
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"{label}與前面的排除項重複", fatal=False))
            continue
        seen_exclusions.add(identity)
        spec.excluded.append({
            "path": path, "path_norm": path_norm, "tab": tab_code,
            "reason": item["reason"] if isinstance(item["reason"], str) else "",
            "decisionRef": item["decisionRef"] if isinstance(item["decisionRef"], str) else "",
        })

    if "roundSize" in block:
        size = block["roundSize"]
        if type(size) is not int or not ROUND_SIZE_MIN <= size <= ROUND_SIZE_MAX:
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"authorSources.roundSize 必須是 {ROUND_SIZE_MIN} 到 {ROUND_SIZE_MAX} 的整數", fatal=False))
        else:
            spec.round_size = size

    notes = block.get("statusNotes", [])
    if not isinstance(notes, list) or len(notes) > MAX_STATUS_NOTES:
        problems.append(_problem("AUTHOR_SOURCES_INVALID", f"authorSources.statusNotes 必須是最多 {MAX_STATUS_NOTES} 個字串的陣列", fatal=False))
        notes = []
    accepted: list[str] = []
    for index, note in enumerate(notes):
        label = f"authorSources.statusNotes 第 {index + 1} 項"
        if not isinstance(note, str) or not note or len(note) > MAX_STATUS_NOTE_CHARS or note != note.strip() or _has_bad_characters(note):
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"{label}必須是 1 到 {MAX_STATUS_NOTE_CHARS} 字、頭尾無空白且無控制字元的字串", fatal=False))
            continue
        words = [word for word in STATUS_NOTE_FORBIDDEN_WORDS if word in note]
        if words:
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"{label}含狀態或決定用語（{'、'.join(words)}），不能作為狀態備註", fatal=False))
            continue
        characters = [character for character in STATUS_NOTE_FORBIDDEN_CHARACTERS if character in note]
        if characters:
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"{label}含分隔或標記字元（{' '.join(characters)}），不能作為狀態備註", fatal=False))
            continue
        if note in BUILTIN_LITERAL_NOTES or note in accepted:
            problems.append(_problem("AUTHOR_SOURCES_INVALID", f"{label}與內建或前面的備註重複", fatal=False))
            continue
        accepted.append(note)
    spec.status_notes = tuple(accepted)
    spec.fatal = any(problem["fatal"] for problem in problems)
    return spec


# ---------------------------------------------------------------------------
# reading the master safely


def _is_link_or_reparse(info: os.stat_result) -> bool:
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _read_master(root: Path, relative: str) -> tuple[MasterText | None, dict[str, Any] | None]:
    """讀取設定主檔：一般檔案、不經連結或接合點、≤ 8 MiB、UTF-8（容許 BOM）。"""
    parts = [part for part in relative.replace("\\", "/").split("/") if part not in ("", ".")]
    current = root
    try:
        for index, part in enumerate(parts):
            current = current / part
            info = current.lstat()
            if _is_link_or_reparse(info):
                return None, _problem("MASTER_UNREADABLE", f"設定主檔路徑不得經過符號連結或接合點：{_short(relative, 200)}")
            if index + 1 < len(parts) and not stat.S_ISDIR(info.st_mode):
                return None, _problem("MASTER_UNREADABLE", f"設定主檔路徑的上層不是資料夾：{_short(relative, 200)}")
        if not parts or not stat.S_ISREG(info.st_mode):
            return None, _problem("MASTER_UNREADABLE", f"設定主檔不是一般檔案：{_short(relative, 200)}")
        if info.st_size > MASTER_MAX_BYTES:
            return None, _problem("MASTER_UNREADABLE", f"設定主檔超過 8 MiB 上限：{_short(relative, 200)}")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        descriptor = os.open(current, flags)
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                return None, _problem("MASTER_UNREADABLE", f"設定主檔在讀取時被替換：{_short(relative, 200)}")
            chunks = []
            remaining = MASTER_MAX_BYTES + 1
            while remaining > 0:
                chunk = os.read(descriptor, min(remaining, 1 << 20))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
        finally:
            os.close(descriptor)
    except FileNotFoundError:
        return None, _problem("MASTER_UNREADABLE", f"設定主檔不存在：{_short(relative, 200)}")
    except OSError as exc:
        return None, _problem("MASTER_UNREADABLE", f"設定主檔無法讀取（{type(exc).__name__}）：{_short(relative, 200)}")
    raw = b"".join(chunks)
    if len(raw) > MASTER_MAX_BYTES:
        return None, _problem("MASTER_UNREADABLE", f"設定主檔超過 8 MiB 上限：{_short(relative, 200)}")
    try:
        return master_from_bytes(relative, raw), None
    except StudioCoreError as exc:
        return None, _problem("MASTER_UNREADABLE", f"{exc}：{_short(relative, 200)}")


def read_master_text(project_root: Path | str, relative: str) -> MasterText:
    """供 adopt 等呼叫端讀主檔；不可讀即以 MASTER_UNREADABLE 拒絕。"""
    if not _clean_string(relative, max_chars=MAX_PATH_CHARS) or not safe_relative_path(relative):
        raise StudioCoreError("設定主檔必須是專案內的安全相對路徑", code="MASTER_UNREADABLE")
    master, problem = _read_master(_root(project_root), relative)
    if master is None:
        raise StudioCoreError(problem["message"] if problem else "設定主檔無法讀取", code="MASTER_UNREADABLE")
    return master


def _raw_root(project_root: Path | str) -> Path | None:
    try:
        return Path(project_root).expanduser().absolute()
    except (OSError, RuntimeError, ValueError, TypeError):
        return None


def _root(project_root: Path | str) -> Path:
    if not isinstance(project_root, (str, os.PathLike)):
        raise StudioCoreError("專案路徑必須是路徑字串", code="AUTHOR_SOURCES_INVALID")
    try:
        return Path(project_root).expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise StudioCoreError(f"專案路徑無法解析：{type(exc).__name__}", code="AUTHOR_SOURCES_INVALID") from None


# ---------------------------------------------------------------------------
# context construction


def prepare(project_root: Path | str, block: Any, *, master_bytes: bytes | None = None) -> AuthorContext:
    """驗證區塊、讀主檔一次（或使用呼叫端已驗證的位元組）並解析頁籤範圍。"""
    root = _root(project_root)
    spec = parse_block(block)
    problems = list(spec.problems)
    master: MasterText | None = None
    resolved: list[dict[str, Any]] = []
    preamble: tuple[int, int] | None = None
    spans: list[tuple[int, int, str | None]] = []
    if spec.setting_master is not None:
        if master_bytes is not None:
            try:
                master = master_from_bytes(spec.setting_master, master_bytes)
            except StudioCoreError as exc:
                problems.append(_problem("MASTER_UNREADABLE", str(exc)))
        else:
            master, problem = _read_master(root, spec.setting_master)
            if problem is not None:
                problems.append(problem)
    if master is not None and spec.tabs and spec.tabs_complete:
        resolved, tab_problems = resolve_tab_map(master, spec.tabs)
        problems.extend(tab_problems)
        if resolved and resolved[0]["heading_line"] > 1:
            preamble = (1, resolved[0]["heading_line"] - 1)
    excluded_codes = {code.casefold() for code in spec.excluded_tab_codes}
    whole_master = spec.master_norm is not None and any(
        _under(spec.master_norm, path) for path in spec.whole_file_exclusions
    )
    for tab in resolved:
        tab["excluded"] = whole_master or tab["code"].casefold() in excluded_codes
        if tab["code"].casefold() in excluded_codes:
            spans.append((tab["start"], tab["end"], tab["code"]))
    if master is not None and whole_master:
        spans = [(1, max(master.line_count, 1), None)]
    fatal = any(problem.get("fatal", True) for problem in problems)
    return AuthorContext(root=root, spec=spec, master=master, tabs=resolved, preamble=preamble,
                         excluded_spans=spans, problems=problems, fatal=fatal, raw_root=_raw_root(project_root))


def _block_of(config: Any) -> tuple[bool, Any]:
    if config is None:
        return False, None
    if not isinstance(config, dict):
        raise StudioCoreError("專案設定（novel.project.json）必須是物件", code="AUTHOR_SOURCES_INVALID")
    if "authorSources" not in config:
        return False, None
    return True, config["authorSources"]


def _sources_dict(context: AuthorContext) -> dict[str, Any]:
    spec = context.spec
    warnings = []
    if context.master is not None and context.master.bom:
        warnings.append({"code": "BOM_PRESENT", "message": "設定主檔開頭有 UTF-8 BOM；已容許並照常讀取"})
    try:
        block_copy = copy.deepcopy(spec.block)
    except (TypeError, RecursionError, ValueError):
        block_copy = None
    return {
        "kind": "author-sources",
        "block": block_copy,
        "block_sha256": block_sha256(spec.block),
        "readOnly": spec.read_only,
        "settingMaster": spec.setting_master,
        "master": context.master.summary() if context.master is not None else None,
        "tabs": [dict(tab) for tab in context.tabs],
        "preamble": {"start": context.preamble[0], "end": context.preamble[1]} if context.preamble else None,
        "excluded": [{"path": item["path"], "tab": item["tab"], "reason": item["reason"], "decisionRef": item["decisionRef"]} for item in spec.excluded],
        "excluded_ranges": [{"tab": code, "start": start, "end": end} for start, end, code in context.excluded_spans],
        "roundSize": spec.round_size,
        "statusNotes": list(spec.status_notes),
        "warnings": warnings,
    }


def evaluate_block(project_root: Path | str, block: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """驗證一個 authorSources 區塊（可尚未寫入設定）；回傳 (sources, problems)。"""
    context = prepare(project_root, block)
    return _sources_dict(context), [_public_problem(problem) for problem in context.problems]


def load_author_sources(project_root: Path | str, config: Any) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """§2.3：沒有 authorSources 時回傳 (None, [])；否則回傳 (sources, problems)。"""
    present, block = _block_of(config)
    if not present:
        return None, []
    return evaluate_block(project_root, block)


def _context_for(project_root: Path | str, config: Any) -> AuthorContext | None:
    present, block = _block_of(config)
    if not present:
        return None
    return prepare(project_root, block)


def invalid_error(problems: Sequence[dict[str, Any]]) -> StudioCoreError:
    first = problems[0]["message"] if problems else "authorSources 無效"
    more = f"（共 {len(problems)} 項）" if len(problems) > 1 else ""
    return StudioCoreError(
        f"作者來源設定（authorSources）無效：{first}{more}。請以 {COMMAND_HINT} 檢視並修正後再試",
        code="AUTHOR_SOURCES_INVALID",
    )


def _require_context(project_root: Path | str, config: Any) -> AuthorContext | None:
    context = _context_for(project_root, config)
    if context is not None and context.problems:
        raise invalid_error(context.problems)
    return context


def require_author_sources(project_root: Path | str, config: Any) -> dict[str, Any] | None:
    """需要排除資訊的呼叫端使用：沒有 authorSources 回傳 None；有任何問題即 AUTHOR_SOURCES_INVALID。"""
    context = _require_context(project_root, config)
    return _sources_dict(context) if context is not None else None


def excluded_spans(context_or_sources: AuthorContext | dict[str, Any] | None) -> list[tuple[int, int, str | None]]:
    """排除範圍 [(start, end, tab)]（行號自 1 起，含頭尾）。"""
    if context_or_sources is None:
        return []
    if isinstance(context_or_sources, AuthorContext):
        return list(context_or_sources.excluded_spans)
    if isinstance(context_or_sources, dict):
        ranges = context_or_sources.get("excluded_ranges")
        if isinstance(ranges, list):
            result = []
            for item in ranges:
                if isinstance(item, dict) and type(item.get("start")) is int and type(item.get("end")) is int:
                    result.append((item["start"], item["end"], item.get("tab")))
            return result
    raise StudioCoreError("排除範圍來源格式不正確", code="AUTHOR_SOURCES_INVALID")


# ---------------------------------------------------------------------------
# §2.4 excluded-source references


@dataclass
class _Locator:
    """一個乾淨定位（去掉 scheme 後，`#` 之前沒有空白）：路徑候選、行號與片段；span 是路徑部分在掃描文字中的位置。"""

    paths: list[tuple[str, bool]]
    line_specs: list[tuple[int, int] | None]
    fragments: list[str]
    span: tuple[int, int] | None = None
    # casefold 後的專案內路徑 → 引用裡未 casefold 的寫法（「正好在那個路徑另有一般檔案」依檔案系統判斷大小寫）
    spellings: dict[str, list[str]] = field(default_factory=dict)

    @property
    def has_path(self) -> bool:
        # A path part made only of brackets or quotes (`（#X9）`, `「#X9」`) names no file: the bare-fragment rule applies.
        return any(_strip_wrapping(path) for path, _outside in self.paths)


@dataclass
class _Reference:
    """正規化後的引用：scan 是 NFKC、去除 Cf、casefold 並把 '\\' 換成 '/' 的全文；locator 是乾淨定位（若有）。"""

    scan: str
    locator: _Locator | None
    url: bool = False


@dataclass(frozen=True)
class _Verdict:
    """乾淨定位的判斷：code 為 None（可用）或拒絕代碼；named 是這個定位被判定指向的受保護路徑。"""

    code: str | None
    reason: str
    named: frozenset[str] = frozenset()
    entry_range: bool = False  # unresolvable only because of an entry range (`901–999`): its own message


# The characters of an ASCII file or folder name, scanned next to a protected name. Only a letter or a digit on either
# side, a '.' right before it, or a '.' followed by more name characters after it (`MASTER.md.bak`) make a different,
# longer name; '-', '_' and '~' (and the fullwidth forms NFKC maps to them) next to the name still name the protected
# file (`MASTER.md－X9`, `_MASTER.md`).
_ASCII_NAME_CHARACTERS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._~-")
_ASCII_ALNUM = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")
_ASCII_PATH_CHARACTERS = _ASCII_NAME_CHARACTERS | {"/"}
_FRAGMENT_SPLIT_RE = re.compile(r"([、，,；;+&#/\\:|§\s]+)")
_OPENING_EXTRA = frozenset("<\"'")
_CLOSING_EXTRA = frozenset(">\"'。．.，,、；;：:！!？?")
_HEAD_CLOSING = frozenset(">\"'")
_HEAD_TERMINATORS = frozenset("#:@?")
_MAX_SCHEMES = 8
_MAX_DECODE_ROUNDS = 3
_MAX_MENTIONS = 256
_MAX_DIRECTORY_ENTRIES = 4096
# Files listed under excluded folders (bare names, '/'-suffixes and file identities): entries visited and folder depth.
_MAX_PROTECTED_ENTRIES = 4096
_MAX_PROTECTED_DEPTH = 16
# Pieces separated only by whitespace are also read joined (`X 9` → `X9`), up to this many characters.
_MAX_JOINED_CHARS = 32
# An entry range (`901–910`, `901-910`, `901~910`, `901至910`) names at most this many ids.
_MAX_RANGE_IDS = 1000
_ENTRY_RANGE_ID = r"[0-9]+|[A-Za-z]+-[0-9]+|[A-Za-z]"
_ENTRY_RANGE_SEPARATORS = "-–~至"
# Range-shaped text with any dash, wave or 至 between two id-like ends: unresolvable unless it is a valid entry range
# (two existing entry ids of the same shape joined by one of _ENTRY_RANGE_SEPARATORS).
_RANGE_LIKE_RE = re.compile(r"(" + _ENTRY_RANGE_ID + r")([-–—―‒−‐‑~〜至])(" + _ENTRY_RANGE_ID + r")")
_PREFIXED_ID_RE = re.compile(r"[A-Za-z]+-[0-9]+")


def _under(path: str, prefix: str) -> bool:
    return bool(prefix) and (path == prefix or path.startswith(prefix + "/"))


def _project_roots(root: Path, *extra: Path | None) -> list[str]:
    candidates = []
    values = [str(root), str(root.absolute())] + [str(item) for item in extra if item is not None]
    for value in values:
        normalized = _fold_name_dots(posixpath.normpath(value.replace("\\", "/"))).casefold().rstrip("/")
        if normalized and normalized not in candidates:
            candidates.append(normalized)
    return candidates


def _line_value(digits: str) -> int | None:
    if not digits or len(digits) > _MAX_LINE_NUMBER_DIGITS:
        return None
    return int(digits)


def _range_from(start_digits: str, end_digits: str | None) -> tuple[int, int] | None:
    start = _line_value(start_digits)
    end = _line_value(end_digits) if end_digits else start
    if start is None or end is None or start < 1 or end < start:
        return None
    return start, end


def _listed(directory: Path) -> list[os.DirEntry[str]]:
    """一個資料夾最多 _MAX_DIRECTORY_ENTRIES 個項目；無法讀取時為空。"""
    listed: list[os.DirEntry[str]] = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if len(listed) >= _MAX_DIRECTORY_ENTRIES:
                    break
                listed.append(entry)
    except OSError:
        return []
    return listed


def _same_entry(directory: Path, spelling: str, entry: os.DirEntry[str]) -> bool:
    """檔案系統是否把寫法 spelling 解析成這個項目（不分大小寫的檔案系統；同一個 st_dev／st_ino）。"""
    try:
        probe = os.lstat(os.path.join(directory, spelling))
        info = entry.stat(follow_symlinks=False)
    except (OSError, ValueError):
        return False
    return (probe.st_dev, probe.st_ino) == (info.st_dev, info.st_ino)


def _matching_entries(root: Path, relative: str, original: str | None = None, *,
                      follow: bool = False) -> list[tuple[Path, os.stat_result, bool]]:
    """逐段找出 root 下這個正規化相對路徑的項目：[(路徑, stat, 是否經過連結)]；只讀目錄中繼資料，不讀內容。

    名稱以 NFKC、不分大小寫比對。給了未 casefold 的寫法 original 時，大小寫不同的項目只在檔案系統把該寫法解析成
    同一個項目時才算（大小寫依檔案系統判斷，EXC3-07）。follow=False 不經符號連結或接合點；follow=True 跟隨連結並
    把檔名裡的 '。' 當成 '.'（判斷檔案身分用，找到越多越嚴格）。每層最多保留 8 個相符的資料夾。
    """
    parts = relative.split("/") if relative else []
    if not parts or any(part in ("", ".", "..") for part in parts):
        return []
    exact: list[str] | None = None
    if original is not None:
        exact = original.split("/")
        if len(exact) != len(parts):
            return []
    level: list[tuple[Path, bool]] = [(root, False)]
    for index, part in enumerate(parts):
        last = index + 1 == len(parts)
        found: list[tuple[Path, os.stat_result, bool]] = []
        for directory, via in level:
            for entry in _listed(directory):
                name = normalize_reference_text(entry.name)
                key = _fold_name_dots(name.casefold()) if follow else name.casefold()
                if key != part:
                    continue
                if exact is not None and name != exact[index] and not _same_entry(directory, exact[index], entry):
                    continue
                try:
                    own = os.lstat(entry.path)
                    linked = _is_link_or_reparse(own)
                    if linked and not follow:
                        continue
                    info = os.stat(entry.path) if linked else own
                except (OSError, ValueError):
                    continue
                if last or stat.S_ISDIR(info.st_mode):
                    found.append((Path(entry.path), info, via or linked))
        if last:
            return found
        level = [(path, via) for path, _info, via in found][:8]
        if not level:
            return []
    return []


def _regular_file_ids(root: Path, relative: str, original: str | None = None, *,
                      follow: bool = False) -> tuple[tuple[int, int, int, bool], ...]:
    """root 下這個正規化相對路徑的一般檔案：[(st_dev, st_ino, st_nlink, 是否經過連結)]（見 _matching_entries）。"""
    return tuple((info.st_dev, info.st_ino, info.st_nlink, via)
                 for _path, info, via in _matching_entries(root, relative, original, follow=follow)
                 if stat.S_ISREG(info.st_mode))


@dataclass(frozen=True)
class _ProtectedFiles:
    """設定主檔、整檔排除檔與排除資料夾內一般檔案的檔案身分 (st_dev, st_ino)；folder_paths 是排除資料夾內檔案的
    正規化相對路徑（只寫檔名或結尾幾段時用）。排除資料夾最多看 _MAX_PROTECTED_ENTRIES 個項目、_MAX_PROTECTED_DEPTH 層；
    沒看完時 complete 為 False。"""

    master: tuple[int, int] | None = None
    excluded: frozenset[tuple[int, int]] = frozenset()
    folder_paths: tuple[str, ...] = ()
    complete: bool = True

    def kind(self, identity: tuple[int, int], *, linked: bool = False) -> str | None:
        """'excluded'、'master' 或 None；排除資料夾沒看完時，有其他名稱（硬連結或經過連結）的檔案算排除（fail closed）。"""
        if identity in self.excluded:
            return "excluded"
        if self.master is not None and identity == self.master:
            return "master"
        if linked and not self.complete:
            return "excluded"
        return None


def _folder_files(start: Path, prefix: str, budget: list[int]) -> tuple[list[tuple[str | None, tuple[int, int]]], bool]:
    """排除資料夾內的一般檔案（不經連結）：[(正規化相對路徑或 None, 身分)]，以及是否在上限內看完。

    檔名含 '\\' 等無法寫成相對路徑的項目只記身分（路徑為 None）。
    """
    found: list[tuple[str | None, tuple[int, int]]] = []
    complete = True
    stack: list[tuple[Path, str | None, int]] = [(start, prefix, 0)]
    while stack:
        directory, relative, depth = stack.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if budget[0] <= 0:
                        return found, False
                    budget[0] -= 1
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if _is_link_or_reparse(info):
                        continue
                    name = normalize_config_path(entry.name)
                    path = relative + "/" + name if relative is not None and name and "/" not in name else None
                    if stat.S_ISDIR(info.st_mode):
                        if depth + 1 > _MAX_PROTECTED_DEPTH:
                            complete = False
                            continue
                        stack.append((Path(entry.path), path, depth + 1))
                    elif stat.S_ISREG(info.st_mode):
                        found.append((path, (info.st_dev, info.st_ino)))
        except OSError:
            continue
    return found, complete


def _protected_files(root: Path, spec: SourcesSpec) -> _ProtectedFiles:
    master: tuple[int, int] | None = None
    if spec.setting_master:
        try:
            info = os.lstat(root / spec.setting_master.replace("\\", "/"))
            if stat.S_ISREG(info.st_mode):
                master = (info.st_dev, info.st_ino)
        except (OSError, ValueError):
            pass
    excluded: set[tuple[int, int]] = set()
    folder_paths: dict[str, None] = {}
    complete = True
    budget = [_MAX_PROTECTED_ENTRIES]
    for item in spec.excluded:
        if item.get("tab"):
            continue
        for path, info, _via in _matching_entries(root, item["path_norm"], follow=True):
            if stat.S_ISREG(info.st_mode):
                excluded.add((info.st_dev, info.st_ino))
            elif stat.S_ISDIR(info.st_mode):
                files, done = _folder_files(path, item["path_norm"], budget)
                complete = complete and done
                for relative, identity in files:
                    excluded.add(identity)
                    if relative is not None:
                        folder_paths[relative] = None
    return _ProtectedFiles(master=master, excluded=frozenset(excluded), folder_paths=tuple(folder_paths), complete=complete)


def _through_link(path: Path) -> bool:
    """路徑（或其上層）經過符號連結或接合點。"""
    try:
        return os.path.realpath(path) != os.path.normpath(os.path.abspath(path))
    except (OSError, ValueError):
        return True


def _protected_through_link(root: Path, spec: SourcesSpec) -> bool:
    values = [spec.setting_master, *(item["path"] for item in spec.excluded if not item.get("tab"))]
    return any(_through_link(root / value.replace("\\", "/")) for value in values if value)


def protected_identity(project_root: Path | str, config: Any, relative: Any) -> str | None:
    """以檔案身分 (st_dev, st_ino) 判斷 relative 是否為設定主檔或作者排除的檔案（含排除資料夾內的檔案）。

    回傳 'master'、'excluded' 或 None；硬連結、符號連結或經過連結的資料夾都算同一個檔案（EXC3-06）。只看中繼資料，
    不讀內容；沒有 authorSources 時為 None。呼叫端須先以 require_author_sources 拒絕有問題的設定。只有一個名稱
    （st_nlink 為 1）而且沒有經過連結的檔案，只可能是它自己的路徑，交給路徑規則判斷。
    """
    present, block = _block_of(config)
    if not present or not isinstance(relative, str) or not relative.strip():
        return None
    spec = parse_block(block)
    root = _root(project_root)
    try:
        target = root / relative.replace("\\", "/")
        info = os.stat(target)
    except (OSError, ValueError):
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    linked = info.st_nlink > 1 or _through_link(target)
    if not linked and not _protected_through_link(root, spec):
        return None
    return _protected_files(root, spec).kind((info.st_dev, info.st_ino), linked=linked)


def _protected_single_names(context: AuthorContext) -> set[str]:
    """設定主檔與整檔排除的檔名（不含資料夾）：`MASTER.md:120` 開頭的 `MASTER.md:` 不是 scheme。"""
    names = set()
    for path in [context.spec.master_norm, *context.spec.whole_file_exclusions]:
        if path:
            names.add(path.rsplit("/", 1)[-1])
    return names


def _relativised(text: str, roots: Sequence[str], *, fold: bool = True) -> tuple[str, bool]:
    """正規化並把專案內的絕對路徑換成相對路徑；fold=False 時盡量保留未 casefold 的寫法。"""
    normalized, outside = _normalize_path_text(text.strip(), home=True, fold=False)
    key = normalized.casefold()
    if outside:
        for root in roots:
            if key == root:
                return "", False
            if key.startswith(root + "/"):
                rest = key[len(root) + 1:]
                if not fold and len(key) == len(normalized):
                    rest = normalized[len(root) + 1:]  # casefold kept every position: keep the spelling
                return rest, False
    return (key if fold else normalized), outside


def _path_spellings(text: str, roots: Sequence[str]) -> list[tuple[str, bool, str]]:
    """[(正規化並 casefold 的路徑, 是否在根外, 未 casefold 的寫法)]：原樣，另加 Windows 會視為同一檔的寫法
    （各段去掉結尾的點、'。' 與空白）。"""
    trimmed = "/".join(part.rstrip(". " + _IDEOGRAPHIC_FULL_STOP) or part for part in text.replace("\\", "/").split("/"))
    result: list[tuple[str, bool, str]] = []
    for value in (text, trimmed):
        raw, outside = _relativised(value, roots, fold=False)
        item = (raw.casefold(), outside, raw)
        if item not in result:
            result.append(item)
    return result


def _path_variants(text: str, roots: Sequence[str]) -> list[tuple[str, bool]]:
    """正規化後的路徑，另加 Windows 會視為同一檔的寫法（各段去掉結尾的點與空白）。"""
    variants: list[tuple[str, bool]] = []
    for folded, outside, _raw in _path_spellings(text, roots):
        if (folded, outside) not in variants:
            variants.append((folded, outside))
    return variants


def _absolute_forms(context: AuthorContext, path: str) -> list[str]:
    """受保護相對路徑在專案根目錄下的絕對寫法（正規化、casefold）。"""
    return [root + "/" + path for root in _project_roots(context.root, context.raw_root) if path]


def _protected_heads(context: AuthorContext) -> list[str]:
    """本身含空白或 '#' 的受保護名稱（`Setting Bible.md`、`設定#2.md`，或專案根目錄含空白時的絕對路徑），長的在前：
    定位開頭的這個名稱整段算路徑（EXC3-02）。"""
    if context._heads is None:
        names: set[str] = set()
        for path in [context.spec.master_norm, *context.spec.whole_file_exclusions]:
            if path:
                names.update((path, path.rsplit("/", 1)[-1], *_absolute_forms(context, path)))
        context._heads = sorted((name for name in names if "#" in name or any(c.isspace() for c in name)),
                                key=lambda name: (-len(name), name))
    return context._heads


def _head_end(text: str, pos: int, heads: Sequence[str]) -> int:
    """text[pos:] 以含空白或 '#' 的受保護名稱開頭時（可先接 './' 或開頭括號引號），回傳名稱與收尾括號引號之後的位置；
    否則 -1。名稱之後須是結尾、空白或 `#`、`:`、`@`、`?`。比較前 casefold、'\\' 換成 '/'、'。' 換成 '.'。"""
    if not heads:
        return -1
    scan = text.casefold()
    if len(scan) != len(text):
        return -1  # casefold moved the positions: no head (the ref is read as written; fail closed)
    scan = scan.replace("\\", "/").replace(_IDEOGRAPHIC_FULL_STOP, ".")
    start = pos
    while True:
        if scan.startswith("./", start):
            start += 2
        elif start < len(scan) and (unicodedata.category(scan[start]) in ("Ps", "Pi") or scan[start] in _OPENING_EXTRA):
            start += 1
        else:
            break
    for name in heads:
        if not scan.startswith(name, start):
            continue
        end = start + len(name)
        while end < len(scan) and (unicodedata.category(scan[end]) in ("Pe", "Pf") or scan[end] in _HEAD_CLOSING):
            end += 1
        if end == len(scan) or scan[end].isspace() or scan[end] in _HEAD_TERMINATORS:
            return end
    return -1


def _strip_wrapping(text: str) -> str:
    """去掉頭尾的括號、引號與句讀（`（MASTER.md`、`X9）`、`「X9」`）。"""
    start, end = 0, len(text)
    while start < end and (unicodedata.category(text[start]) in ("Ps", "Pi") or text[start] in _OPENING_EXTRA):
        start += 1
    while end > start and (unicodedata.category(text[end - 1]) in ("Pe", "Pf") or text[end - 1] in _CLOSING_EXTRA):
        end -= 1
    return text[start:end]


def _reference_variants(ref: str, use: str = "") -> list[str]:
    """§2.4 步驟 1：正規化（NFKC、去除看不見的字元、去頭尾空白）後的原文，以及百分比解碼後的寫法（最多三層）。

    解開三層後仍會再變的引用無法核對：以 INVALID_SOURCE_REFERENCE 拒絕（EXC3-10）。
    """
    variants = [normalize_reference_text(ref).strip()]
    for _round in range(_MAX_DECODE_ROUNDS):
        decoded = normalize_reference_text(unquote(variants[-1])).strip()
        if decoded == variants[-1] or decoded in variants:
            break
        variants.append(decoded)
    else:
        further = normalize_reference_text(unquote(variants[-1])).strip()
        if further != variants[-1] and further not in variants:
            raise StudioCoreError(f"引用的百分比編碼層數過多，無法核對（{_short(use, 60)}）", code="INVALID_SOURCE_REFERENCE")
    return [variant for variant in variants if variant]


def _parse_reference(text: str, context: AuthorContext) -> _Reference:
    """§2.4 步驟 1–2（text 已正規化）。

    去掉兩個字母以上的 scheme（可連續多個，例如 `project:file:`；一個字母是磁碟代號，`MASTER.md:120` 的
    `MASTER.md:` 也不是 scheme）；`file://主機` 另去掉主機部分。scheme 後接 `//`（`file:` 除外）是網址，
    不是專案定位。其餘部分在 `#` 之前沒有空白才是乾淨定位，否則是一般文字（只適用提及規則）。
    """
    folded = text.casefold()
    if len(folded) != len(text):
        text = folded  # casefold changed the length (e.g. ß): parse the folded text so positions match the scan
    scan = folded.replace("\\", "/")
    single_names = _protected_single_names(context)
    offset = 0
    for _round in range(_MAX_SCHEMES):
        match = _SCHEME_RE.match(text, offset)
        if match is None:
            break
        scheme = match.group(1)
        rest = text[match.end():]
        lowered = scheme.casefold()
        if len(scheme) == 1 or _LINE_SPEC_ONLY_RE.match(rest) is not None or lowered in single_names:
            break  # a drive letter (`C:\…`), or `MASTER.md:120` (a path with a line suffix; fail closed)
        offset = match.end()
        if lowered == "file":
            if rest.startswith("//"):
                slash = text.find("/", offset + 2)
                offset = len(text) if slash == -1 else slash
                if re.match(r"/[A-Za-z]:", text[offset:]):
                    offset += 1
            continue
        if rest.startswith("//"):
            return _Reference(scan=scan, locator=None, url=True)  # a network URL names no project file
    remainder = text[offset:]
    lead = len(remainder) - len(remainder.lstrip())
    head = _head_end(remainder, lead, _protected_heads(context))
    if head == -1:
        head = 0
        path_part = remainder.partition("#")[0]
        loose = path_part.strip()
    else:
        # EXC3-02: a protected name with whitespace or '#' at the start is the path head; only text after it decides.
        tail = remainder[head:].partition("#")[0]
        path_part = remainder[:head] + tail
        loose = tail.rstrip()
    if any(character.isspace() for character in loose):
        return _Reference(scan=scan, locator=None)
    clean = path_part.strip()
    start = offset + len(path_part) - len(path_part.lstrip())
    locator = _locator_from(remainder, context, head=head)
    locator.span = (start, start + len(clean))
    return _Reference(scan=scan, locator=locator)


def _fragment_cut(text: str, heads: Sequence[str]) -> int:
    """text 中片段開始的 '#'：開頭若是含 '#' 的受保護名稱，從名稱之後找。"""
    skip = _head_end(text, len(text) - len(text.lstrip()), heads)
    return text.find("#", skip if skip != -1 else 0)


def _locator_from(text: str, context: AuthorContext, *, head: int = 0) -> _Locator:
    """§2.4 步驟 2：路徑部分產生多個候選（原樣、去掉 `@…` 雜湊釘、`?…`、行尾冒號與行號、頭尾括號引號、
    百分比解碼後），任一候選落在排除路徑或主檔即依該規則判斷（fail closed）。

    head 是 text 中含空白或 '#' 的受保護名稱（`設定#2.md`）結束的位置：片段從它之後的第一個 '#' 開始。
    """
    heads = _protected_heads(context)
    path_part, _, fragment = text[head:].partition("#")
    path_part = text[:head] + path_part
    raw_fragments = [fragment] if fragment else []
    line_specs: list[tuple[int, int] | None] = []
    pending = [path_part]
    seen: set[str] = set()
    while pending and len(seen) < 48:
        candidate = pending.pop()
        if candidate in seen:
            continue
        seen.add(candidate)
        suffix = _PATH_LINE_SUFFIX_RE.search(candidate)
        if suffix is not None:
            if suffix.group(3) and not suffix.group(5):
                line_specs.append(None)  # `:5-` — a malformed range stays unresolvable (fail closed)
            else:
                line_specs.append(_range_from(suffix.group(2), suffix.group(5) or None))
            pending.append(candidate[:suffix.start()])
        else:
            head, colon, tail = candidate.rpartition(":")
            if colon and head and tail.strip() and "/" not in tail and "\\" not in tail:
                # `MASTER.md:abc` names the file with an unreadable suffix: keep it unresolvable (fail closed)
                line_specs.append(None)
                pending.append(head)
        at = candidate.rfind("@")
        if at != -1 and "/" not in candidate[at:] and "\\" not in candidate[at:]:
            pending.append(candidate[:at])
        question = candidate.find("?")
        if question != -1:
            pending.append(candidate[:question])
        trimmed = candidate.rstrip(": \t")
        if trimmed != candidate:
            pending.append(trimmed)
        wrapped = _strip_wrapping(candidate)
        if wrapped != candidate:
            pending.append(wrapped)
        decoded = normalize_reference_text(unquote(candidate))
        if decoded != candidate:
            pending.append(decoded)
        cut = _fragment_cut(candidate, heads) if "#" in candidate else -1
        if cut != -1:
            extra = candidate[cut + 1:]
            if extra:
                raw_fragments.append(extra)
            pending.append(candidate[:cut])
    roots = _project_roots(context.root, context.raw_root)
    paths: list[tuple[str, bool]] = []
    spellings: dict[str, list[str]] = {}
    for candidate in sorted(seen):
        for folded, outside, raw in _path_spellings(candidate, roots):
            if (folded, outside) not in paths:
                paths.append((folded, outside))
            if folded and not outside:
                known = spellings.setdefault(folded, [])
                if raw not in known:
                    known.append(raw)
    fragments = []
    for item in raw_fragments:
        value = normalize_reference_text(unquote(item)).strip()
        if value and value not in fragments:
            fragments.append(value)
    return _Locator(paths=paths, line_specs=line_specs, fragments=fragments, spellings=spellings)


def _path_matches(locator: _Locator, protected: str, *, directory: bool) -> bool:
    if not protected:
        return False
    for path, outside in locator.paths:
        if not path:
            continue
        if not outside:
            if (_under(path, protected) if directory else path == protected):
                return True
            continue
        if path == protected or path.endswith("/" + protected):
            return True
        if directory and ("/" + protected + "/") in path:
            return True
    return False


def _suffix_matches(context: AuthorContext, locator: _Locator, protected: str) -> bool:
    """專案內的相對路徑是子資料夾中受保護檔案路徑的結尾一段或幾段（只寫檔名 `MASTER.md`，或 `b/MASTER.md` 對
    `a/b/MASTER.md`）時視同那個檔案，除非正好在那個路徑另有一般檔案（大小寫依檔案系統判斷；EXC3-07）。"""
    if "/" not in protected:
        return False
    for path, outside in locator.paths:
        if outside or not path or path == protected or not protected.endswith("/" + path):
            continue
        if not context.other_regular_file(path, locator.spellings.get(path, ())):
            return True
    return False


def _locator_identity(context: AuthorContext, locator: _Locator) -> str | None:
    """乾淨定位的專案內路徑實際存在、而且檔案身分是設定主檔或排除檔（硬連結或符號連結的別名）時回傳
    'master' 或 'excluded'（EXC3-06）；只有一個名稱又沒經過連結的檔案只可能是它自己，交給路徑規則。"""
    result: str | None = None
    through: bool | None = None
    for path, outside in locator.paths:
        if outside or not path:
            continue
        for dev, ino, nlink, via in context.regular_files(path, follow=True):
            linked = nlink > 1 or via
            if not linked:
                if through is None:
                    through = _protected_through_link(context.root, context.spec)
                if not through:
                    continue
            kind = context.protected_files().kind((dev, ino), linked=linked)
            if kind == "excluded":
                return kind
            result = result or kind
    return result


def _span_hits(spans: Sequence[tuple[int, int, str | None]], start: int, end: int) -> bool:
    return any(start <= span_end and span_start <= end for span_start, span_end, _code in spans)


def _clipped_hits(spans: Sequence[tuple[int, int, str | None]], span: tuple[int, int], total: int) -> bool:
    """行範圍超出檔尾時仍以檔內部分比對排除範圍（超出部分另列為無法判定）。"""
    start, end = span
    return start <= total and _span_hits(spans, start, min(end, total))


def _piece_candidates(piece: str) -> list[str]:
    """片段中一項的解讀候選：原樣，以及逐次去掉頭尾括號句讀、再去掉結尾「頁」後的寫法（`T1頁`、`X9）`）；
    只去掉括號的寫法也是候選（`（排除測試頁）` 是標題 `排除測試頁`）。"""
    candidates = [piece]
    current = piece
    for _round in range(4):
        stripped = _strip_wrapping(current)
        if stripped and stripped != current and stripped not in candidates:
            candidates.append(stripped)
        if stripped.endswith("頁"):
            stripped = stripped[:-1]
        if not stripped or stripped == current:
            break
        if stripped not in candidates:
            candidates.append(stripped)
        current = stripped
    return candidates


def _entry_shape(entry_id: str) -> tuple[str, int] | None:
    """條目編號的形式與數值，不計前導零（`0153` 與 `153` 相同）：數字、單一字母或「字母-數字」；位數過多時為 None。"""
    folded = entry_id.casefold()
    if re.fullmatch(r"[0-9]+", folded):
        digits = folded.lstrip("0") or "0"
        return ("#", int(digits)) if len(digits) <= _MAX_LINE_NUMBER_DIGITS else None
    if re.fullmatch(r"[a-z]", folded):
        return ("@", ord(folded))
    match = re.fullmatch(r"([a-z]+)-([0-9]+)", folded)
    if match is not None:
        digits = match.group(2).lstrip("0") or "0"
        return (match.group(1) + "-", int(digits)) if len(digits) <= _MAX_LINE_NUMBER_DIGITS else None
    return None


def _resolve_fragment(fragment: str, context: AuthorContext) -> tuple[bool, bool, bool]:
    """回傳 (resolved, excluded, entry_range)；任何一種解讀落在排除範圍即 excluded（fail closed）。

    整段與一級標題文字相同（NFKC、不分大小寫）時算已解讀，但仍逐項檢查（標題文字不遮蔽排除的代號，EXC3-05）。
    依 `、，,；;+&#/\\:|§` 與空白切成多項，每一項（去掉結尾的「頁」與括號句讀後）依頁籤代號、條目編號、
    `L<n>`／`L<n>-<m>`／`L<n>-L<m>` 行號、條目範圍或一級標題文字解讀；任一項落在排除範圍即 excluded，任一項無法解讀
    即 resolved 為 False。開頭的代號、行號或條目範圍接著其他文字（`X9決定`、`904號`、`L52行`、`903–904候選`）落在
    排除範圍時也算 excluded；只以空白隔開的幾項連起來（`X 9` → `X9`）是排除的代號或編號時也算（EXC3-11）。

    條目範圍（EXC3-08）寫成 `901–910`、`901-910`、`901~910` 或 `901至910`：兩端須是主檔中實際存在、同一種形式
    （數字、單一字母或「字母-數字」）的條目編號，最多 _MAX_RANGE_IDS 個；範圍內任何條目標題（不計前導零）在排除範圍
    即 excluded。其他像範圍的寫法無法解讀，entry_range 為 True（訊息請作者逐一列出或改用行號）。
    """
    spans = context.excluded_spans
    total = context.master.line_count if context.master is not None else 0
    headings = context.h1_text_lines()

    def heading_lines(text: str) -> list[int]:
        """這段文字指到的一級標題行：照原寫法，以及去除粗體標記與反斜線跳脫後的寫法（與 h1_text_lines 的標題側對稱），
        所以引用寫成 `**附錄**` 時也算指到標題 `附錄`；任一行在排除範圍就拒絕（fail closed）。"""
        folded = _fold(text)
        numbers = list(headings.get(folded, ()))
        plain = _fold(heading_plain_text(text))
        if plain and plain != folded:
            numbers += [number for number in headings.get(plain, ()) if number not in numbers]
        return numbers

    whole = heading_lines(fragment)
    whole_hit = bool(whole) and any(_span_hits(spans, number, number) for number in whole)
    codes = {tab["code"].casefold(): tab for tab in context.tabs}
    entries = context.entry_heading_lines()

    def token_state(token: str) -> tuple[bool, bool]:
        folded = token.casefold()
        found = False
        hit = False
        tab = codes.get(folded)
        if tab is not None:
            found = True
            hit = hit or bool(tab.get("excluded"))
        heading_lines = entries.get(folded)
        if heading_lines:
            found = True
            hit = hit or any(_span_hits(spans, number, number) for number in heading_lines)
        return found, hit

    def line_state(match: re.Match[str]) -> tuple[bool, bool]:
        span = _range_from(match.group(1), match.group(2))
        if span is None:
            return False, False
        return span[1] <= total, _clipped_hits(spans, span, total)

    def range_state(text: str) -> tuple[bool, bool, bool]:
        """(像範圍, 是有效的條目範圍, 落在排除範圍)。"""
        match = _RANGE_LIKE_RE.fullmatch(text)
        if match is None or _PREFIXED_ID_RE.fullmatch(text) is not None or text.casefold() in codes:
            return False, False, False  # `ITEM-01` is one id and a declared tab code is that tab, not a range
        first_id, separator, last_id = match.groups()
        hit = token_state(first_id)[1] or token_state(last_id)[1]
        first, last = _entry_shape(first_id), _entry_shape(last_id)
        if (separator not in _ENTRY_RANGE_SEPARATORS or first is None or last is None or first[0] != last[0]
                or not entries.get(first_id.casefold()) or not entries.get(last_id.casefold())
                or last[1] < first[1] or last[1] - first[1] + 1 > _MAX_RANGE_IDS):
            return True, False, hit
        for (shape, value), numbers in context.entry_shapes():
            if shape == first[0] and first[1] <= value <= last[1] and any(_span_hits(spans, n, n) for n in numbers):
                return True, True, True
        return True, True, hit

    def readings(candidate: str) -> tuple[bool, bool, bool]:
        """(可解讀, 落在排除範圍, 像範圍但無法解讀)。"""
        found = False
        hit = False
        line_form = _FRAGMENT_LINE_RE.fullmatch(candidate)
        if line_form is not None:
            ok, line_hit = line_state(line_form)
            found = found or ok
            hit = hit or line_hit
        if _FRAGMENT_TOKEN_RE.fullmatch(candidate) is not None:
            ok, token_hit = token_state(candidate)
            found = found or ok
            hit = hit or token_hit
        numbers = heading_lines(candidate)
        if numbers:
            found = True
            hit = hit or any(_span_hits(spans, number, number) for number in numbers)
        range_like, ok, range_hit = range_state(candidate)
        found = found or ok
        hit = hit or range_hit
        lead = _FRAGMENT_TOKEN_RE.match(candidate)
        if lead is not None and lead.end() < len(candidate):
            hit = hit or token_state(lead.group(0))[1]
        lead_line = _FRAGMENT_LINE_RE.match(candidate)
        if lead_line is not None and lead_line.end() < len(candidate):
            hit = hit or line_state(lead_line)[1]
        lead_range = _RANGE_LIKE_RE.match(candidate)
        if lead_range is not None and lead_range.end() < len(candidate):
            hit = hit or range_state(lead_range.group(0))[2]
        return found, hit, range_like and not found

    parts = _FRAGMENT_SPLIT_RE.split(fragment)
    pieces, separators = parts[0::2], parts[1::2]
    if not any(pieces):
        return bool(whole), whole_hit, False
    resolved = True
    excluded = False
    entry_range = False
    for piece in pieces:
        if not piece:
            continue
        found = False
        range_like = False
        for candidate in _piece_candidates(piece):
            ok, hit, like = readings(candidate)
            found = found or ok
            excluded = excluded or hit
            range_like = range_like or like
        resolved = resolved and found
        entry_range = entry_range or (range_like and not found)
    for first in range(len(pieces)):
        if excluded:
            break
        joined = pieces[first]
        for index in range(first, len(separators)):
            if not separators[index].isspace():
                break
            joined += pieces[index + 1]
            if len(joined) > _MAX_JOINED_CHARS:
                break
            if any(readings(candidate)[1] for candidate in _piece_candidates(joined)):
                excluded = True
                break
    if whole:
        return True, whole_hit or excluded, False
    return resolved, excluded, entry_range and not resolved


def _excluded_error(ref: str) -> StudioCoreError:
    return StudioCoreError(f"此來源已由作者排除，不能作為設定或授權依據：{_short(ref)}", code="EXCLUDED_SOURCE_REFERENCE")


def _ambiguous_error(ref: str) -> StudioCoreError:
    return StudioCoreError(
        f"引用設定主檔須指明未排除的頁籤、條目或行號（主檔含作者排除的頁籤）：{_short(ref)}",
        code="AMBIGUOUS_MASTER_REFERENCE",
    )


def _range_error(ref: str) -> StudioCoreError:
    return StudioCoreError(
        "引用設定主檔的條目範圍無法核對（兩端須是主檔中實際存在、同一種形式的條目編號，以 –、-、~ 或「至」連接，"
        f"最多 {_MAX_RANGE_IDS} 個；主檔含作者排除的頁籤）；條目範圍請逐一列出（例如 #901、902、903）或改用行號：{_short(ref)}",
        code="AMBIGUOUS_MASTER_REFERENCE",
    )


def _mentioned_master_error(ref: str) -> StudioCoreError:
    return StudioCoreError(
        "引用在單一定位以外提到設定主檔（一般文字、網址或第二個定位；主檔含作者排除的頁籤）；"
        f"請改寫成單一定位「主檔路徑#頁籤／條目／行號」，不要把主檔寫在文字裡：{_short(ref)}",
        code="AMBIGUOUS_MASTER_REFERENCE",
    )


def _evaluate_locator(context: AuthorContext, locator: _Locator) -> _Verdict:
    """§2.4 步驟 3–4：乾淨定位對整檔排除檔、設定主檔、行號與片段的判斷。

    路徑依字面比對，另外：只寫子資料夾中受保護檔案路徑的結尾一段或幾段、或排除資料夾內檔案的檔名時視同那個檔案
    （除非正好在那個路徑另有一般檔案；EXC3-07），實際存在且檔案身分是主檔或排除檔的別名也視同該檔（EXC3-06）。
    """
    spec = context.spec
    named = {path for path in spec.whole_file_exclusions
             if _path_matches(locator, path, directory=True) or _suffix_matches(context, locator, path)}
    if spec.whole_file_exclusions:
        named.update(path for path in context.protected_files().folder_paths if _suffix_matches(context, locator, path))
    identity = _locator_identity(context, locator)
    if named or identity == "excluded":
        return _Verdict("EXCLUDED_SOURCE_REFERENCE", "", frozenset(named))
    master = spec.master_norm
    names_master = master is not None and (
        _path_matches(locator, master, directory=False) or _suffix_matches(context, locator, master) or identity == "master"
    )
    named_master = frozenset({master}) if names_master and master is not None else frozenset()
    if not context.has_excluded_master_spans:
        return _Verdict(None, "master-without-exclusions" if names_master else "not-excluded-path", named_master)
    if not names_master:
        if not locator.has_path and any(_resolve_fragment(fragment, context)[1] for fragment in locator.fragments):
            # A bare `#X9` names no file; refuse it only when it points into an excluded span (fail closed).
            return _Verdict("EXCLUDED_SOURCE_REFERENCE", "", named_master)
        return _Verdict(None, "not-excluded-path", named_master)
    if not locator.fragments and not locator.line_specs:
        return _Verdict("AMBIGUOUS_MASTER_REFERENCE", "", named_master)
    total = context.master.line_count if context.master is not None else 0
    unresolved = False
    excluded = False
    entry_range = False
    for span in locator.line_specs:
        if span is None or span[1] > total:
            unresolved = True
        if span is not None:
            excluded = excluded or _clipped_hits(context.excluded_spans, span, total)
    for fragment in locator.fragments:
        resolved, hit, ranged = _resolve_fragment(fragment, context)
        excluded = excluded or hit
        unresolved = unresolved or not resolved
        entry_range = entry_range or ranged
    if excluded:
        return _Verdict("EXCLUDED_SOURCE_REFERENCE", "", named_master)
    if unresolved:
        return _Verdict("AMBIGUOUS_MASTER_REFERENCE", "", named_master, entry_range=entry_range)
    return _Verdict(None, "master-resolved", named_master)


def _protected_names(context: AuthorContext) -> list[tuple[str, str, str]]:
    """提及規則要找的名稱：[(名稱, 受保護路徑, 種類)]。

    每個整檔排除檔、排除資料夾與設定主檔（有排除頁籤時）找完整路徑、檔名與專案根目錄下的絕對路徑（根目錄含空白時，
    往前延伸的路徑會在空白處中斷）；排除資料夾內的一般檔案另找檔名（EXC3-07）。
    """
    if context._names is None:
        entries = [(path, "excluded") for path in context.spec.whole_file_exclusions]
        master = context.spec.master_norm
        if master and context.has_excluded_master_spans and not any(_under(master, path) for path, _kind in entries):
            entries.append((master, "master"))
        names: list[tuple[str, str, str]] = []
        for path, kind in entries:
            for name in dict.fromkeys((path, path.rsplit("/", 1)[-1], *_absolute_forms(context, path))):
                names.append((name, path, kind))
        if context.spec.whole_file_exclusions:
            known = {(name, path) for name, path, _kind in names}
            for path in context.protected_files().folder_paths:
                name = path.rsplit("/", 1)[-1]
                if (name, path) not in known:
                    names.append((name, path, "excluded"))
                    known.add((name, path))
        context._names = names
    return context._names


def _names_protected(scan: str, index: int, end: int, name: str, protected: str, span: tuple[int, int] | None,
                     roots: Sequence[str]) -> bool:
    """scan[index:end] 這一處是否指向受保護的路徑。

    前後緊接英文字母或數字、前面緊接 '.'，或後面接 '.' 再接其他檔名字元（`notmaster.md`、`.master.md`、
    `master.mdx`、`old.md.bak`、`archived`）是別的、較長的檔名；'-'、'_'、'~'（與其全形寫法）緊接檔名不算較長的
    檔名（`MASTER.md－X9`、`_MASTER.md`；EXC3-01）。前面接 '/' 時以整段路徑判斷（`sub/MASTER.md` 是另一個檔案；
    `./canon/MASTER.md`、專案外路徑結尾相同則是同一個）。中日韓文字、括號、`§`、`|` 等緊接檔名都不算檔名的一部分
    （`依MASTER.md#X9決定`）。只寫子資料夾中受保護檔案路徑的結尾一段或幾段時也算（fail closed；在乾淨定位內由
    該定位的判斷決定）。
    """
    tail = end
    while tail < len(scan) and scan[tail] in _ASCII_NAME_CHARACTERS:
        tail += 1
    run = scan[end:tail]
    if run[:1] in _ASCII_ALNUM or (run[:1] == "." and run.strip(".")):
        return False  # a longer name; a trailing dot alone names the same file on Windows
    if index and (scan[index - 1] in _ASCII_ALNUM or scan[index - 1] == "."):
        return False
    full = name
    if index and scan[index - 1] == "/":
        inside = span is not None and span[0] <= index and end <= span[1]
        begin = span[0] if inside and span is not None else index - 1
        if not inside:
            while begin and scan[begin - 1] in _ASCII_PATH_CHARACTERS:
                begin -= 1
        full = scan[begin:end]
    normalized, outside = _relativised(full, roots)
    if not outside and ":" in full:
        outside = True  # `https://…/MASTER.md`, `scheme:…/MASTER.md`: not a project-relative path (fail closed)
    if normalized == protected or (outside and normalized.endswith("/" + protected)):
        return True
    name_only = protected.rsplit("/", 1)[-1]
    if outside:
        # A path outside the project or a URL that ends with the protected file name may be that file (fail closed).
        return normalized == name_only or normalized.endswith("/" + name_only)
    return "/" in protected and bool(normalized) and protected.endswith("/" + normalized)


def _mention_codes(context: AuthorContext, reference: _Reference, named: frozenset[str]) -> set[str]:
    """§2.4 提及規則：引用全文中每一處設定主檔或整檔排除檔的完整路徑或檔名都要有交代（不設邊界條件）。

    只有落在乾淨定位的路徑部分之內、而且該定位已被判定為這個受保護檔案，或該路徑是專案內實際存在的另一個
    一般檔案時才算交代；其餘每一處都拒絕：整檔排除檔 → EXCLUDED_SOURCE_REFERENCE，設定主檔 →
    AMBIGUOUS_MASTER_REFERENCE（請改寫成單一定位）。名稱以 '。' 當成 '.' 尋找，前後字元依原文判斷。
    """
    scan = reference.scan
    search = scan.replace(_IDEOGRAPHIC_FULL_STOP, ".")
    locator = reference.locator
    span = locator.span if locator is not None else None
    roots: list[str] | None = None
    existing: bool | None = None
    codes: set[str] = set()
    examined = 0
    for name, protected, kind in _protected_names(context):
        code = "EXCLUDED_SOURCE_REFERENCE" if kind == "excluded" else "AMBIGUOUS_MASTER_REFERENCE"
        start = 0
        while True:
            index = search.find(name, start)
            if index == -1:
                break
            start = index + 1
            examined += 1
            if examined > _MAX_MENTIONS:
                codes.add(code)  # an unbounded number of mentions is never accounted for (fail closed)
                break
            end = index + len(name)
            if roots is None:
                roots = _project_roots(context.root, context.raw_root)
            if not _names_protected(scan, index, end, name, protected, span, roots):
                continue
            if locator is not None and span is not None and span[0] <= index and end <= span[1]:
                if protected in named:
                    continue
                if existing is None:
                    existing = _existing_other_file(context, locator)
                if existing:
                    continue
            codes.add(code)
    return codes


def _existing_other_file(context: AuthorContext, locator: _Locator) -> bool:
    """乾淨定位的路徑是否為專案內實際存在、且不是主檔或排除檔的另一個一般檔案（例如根目錄另有同名檔）。"""
    spec = context.spec
    for path, outside in locator.paths:
        if not path or outside or path == spec.master_norm or any(_under(path, item) for item in spec.whole_file_exclusions):
            continue
        if context.other_regular_file(path, locator.spellings.get(path, ())):
            return True
    return False


def _check_reference_in(context: AuthorContext, ref: Any, use: Any) -> dict[str, Any]:
    if not isinstance(use, str) or not use.strip():
        raise StudioCoreError("引用檢查必須說明用途（use）", code="INVALID_SOURCE_REFERENCE")
    if not isinstance(ref, str) or not ref.strip():
        raise StudioCoreError(f"引用必須是非空白字串（{_short(use, 60)}）", code="INVALID_SOURCE_REFERENCE")
    if len(ref) > MAX_REFERENCE_INPUT_CHARS:
        raise StudioCoreError(f"引用過長（{_short(use, 60)}）", code="INVALID_SOURCE_REFERENCE")
    variants = _reference_variants(ref, use)
    if not variants:
        raise StudioCoreError(f"引用只有不可見的格式字元（{_short(use, 60)}）", code="INVALID_SOURCE_REFERENCE")
    reason: str | None = None
    codes: set[str] = set()
    mentioned_master = False
    entry_range = False
    for variant in variants:
        reference = _parse_reference(variant, context)
        if reference.locator is not None:
            verdict = _evaluate_locator(context, reference.locator)
        else:
            verdict = _Verdict(None, "not-project-locator" if reference.url else "not-excluded-path")
        if reason is None:
            reason = verdict.reason
        if verdict.code is not None:
            codes.add(verdict.code)
        entry_range = entry_range or verdict.entry_range
        mentions = _mention_codes(context, reference, verdict.named)
        mentioned_master = mentioned_master or "AMBIGUOUS_MASTER_REFERENCE" in mentions
        codes |= mentions
    if "EXCLUDED_SOURCE_REFERENCE" in codes:
        raise _excluded_error(ref)
    if "AMBIGUOUS_MASTER_REFERENCE" in codes:
        if mentioned_master:
            raise _mentioned_master_error(ref)
        raise _range_error(ref) if entry_range else _ambiguous_error(ref)
    return {"ref": ref, "use": use, "allowed": True, "reason": reason or "not-excluded-path"}


def check_reference(project_root: Path | str, config: Any, ref: Any, *, use: str) -> dict[str, Any] | None:
    """§2.4：被排除即 EXCLUDED_SOURCE_REFERENCE；主檔引用無法判定即 AMBIGUOUS_MASTER_REFERENCE。

    沒有 authorSources 時回傳 None（no-op）；設定有問題時以 AUTHOR_SOURCES_INVALID 拒絕。
    主檔每次呼叫最多讀一次，解析結果只含行號，不回傳正文。
    """
    context = _require_context(project_root, config)
    if context is None:
        return None
    return _check_reference_in(context, ref, use)


def check_references(project_root: Path | str, config: Any, refs: Iterable[Any], *, use: str) -> list[dict[str, Any]]:
    """多個引用共用一次主檔讀取；第一個被拒絕的引用即丟出 StudioCoreError。"""
    context = _require_context(project_root, config)
    if context is None:
        return []
    return [_check_reference_in(context, ref, use) for ref in refs]


def protected_paths(config: Any, project_root: Path | str | None = None) -> list[str]:
    """workbench.project_read 須拒絕的路徑（settingMaster 與所有整檔／頁籤排除檔），正規化並 casefold。

    給了 project_root 時，寫成專案內絕對路徑的值會換成相對路徑（不丟棄）；專案外的值無法對應而不列入，
    呼叫端須先以 require_author_sources 拒絕有問題的設定。
    """
    present, block = _block_of(config)
    if not present:
        return []
    if not isinstance(block, dict):
        raise invalid_error([_problem("AUTHOR_SOURCES_INVALID", "authorSources 必須是物件")])
    roots = _project_roots(_root(project_root), _raw_root(project_root)) if project_root is not None else []
    result: list[str] = []
    candidates = [block.get("settingMaster")]
    excluded = block.get("excluded")
    if isinstance(excluded, list):
        candidates.extend(item.get("path") for item in excluded if isinstance(item, dict))
    for value in candidates:
        if isinstance(value, str) and value.strip() and not _has_bad_characters(value):
            text = normalize_reference_text(value)
            normalized, outside = _normalize_path_text(text)
            if outside and roots:
                normalized, outside = _relativised(text, roots)
            if normalized and not outside and normalized not in result:
                result.append(normalized)
    return result


def is_protected_path(project_root: Path | str, config: Any, relative_path: Any) -> bool:
    """相對路徑是否為設定主檔或作者排除的檔案（含排除資料夾之下）；NFKC、去除 Cf 並不分大小寫比較。"""
    protected = protected_paths(config, project_root)
    if not protected:
        return False
    if not isinstance(relative_path, str) or not relative_path.strip():
        return True
    roots = _project_roots(_root(project_root), _raw_root(project_root))
    for normalized, outside in _path_variants(normalize_reference_text(relative_path), roots):
        for path in protected:
            if _under(normalized, path) or (outside and (normalized.endswith("/" + path) or ("/" + path + "/") in normalized)):
                return True
    return False


# ---------------------------------------------------------------------------
# narrative evidence (bytes already verified by the caller)


def _splitlines_starts(text: str) -> list[int]:
    starts = []
    offset = 0
    for piece in text.splitlines(keepends=True):
        starts.append(offset)
        offset += len(piece)
    return starts


def _newline_starts(text: str) -> list[int]:
    starts = [0]
    for index, character in enumerate(text):
        if character == "\n":
            starts.append(index + 1)
    if starts and starts[-1] == len(text) and len(starts) > 1:
        starts.pop()
    return starts


def _spans_in_splitlines(text: str, spans: Sequence[tuple[int, int, str | None]]) -> list[tuple[int, int, str | None]]:
    """把以 '\\n' 計的範圍換算成 str.splitlines() 行號（narrative_state 以 splitlines 計行）。"""
    newline_starts = _newline_starts(text)
    split_starts = _splitlines_starts(text)
    if not split_starts:
        return []
    converted = []
    for start, end, code in spans:
        if start > len(newline_starts):
            continue
        first_offset = newline_starts[start - 1]
        last_offset = (newline_starts[end] - 1) if end < len(newline_starts) else len(text) - 1
        first = bisect.bisect_right(split_starts, first_offset)
        last = bisect.bisect_right(split_starts, max(last_offset, first_offset))
        converted.append((first, max(first, last), code))
    return converted


@dataclass(frozen=True)
class EvidenceSpans:
    """一個證據檔版本（呼叫端已核對 sha256 的位元組）的排除資訊；只含行號，不含正文。

    excluded_file：整檔排除；unresolvable：主檔無法解碼或頁籤對不上（任何行都無法判定）；
    newline／splitlines：以 '\\n' 與 str.splitlines() 計的排除範圍。
    """

    excluded_file: bool = False
    unresolvable: bool = False
    newline: tuple[tuple[int, int, str | None], ...] = ()
    splitlines: tuple[tuple[int, int, str | None], ...] = ()


def evidence_spans(project_root: Path | str, config: Any, path: Any, raw: bytes, *,
                   identity: str | None = None) -> EvidenceSpans | None:
    """narrative_state 用：一個證據檔版本的排除資訊，每個 (路徑, sha256) 只需計算一次；沒有 authorSources 回傳 None。

    identity 是 protected_identity 的結果：路徑本身不是受保護路徑、檔案卻是主檔或排除檔的別名（硬連結）時，
    'excluded' 視同整檔排除，'master' 以同一份已驗證位元組套用主檔的排除範圍（EXC3-06）。
    """
    present, block = _block_of(config)
    if not present:
        return None
    spec = parse_block(block)
    if spec.problems:
        raise invalid_error(spec.problems)
    if not isinstance(path, str) or not path.strip():
        raise StudioCoreError("敘事證據路徑必須是非空白字串", code="INVALID_SOURCE_REFERENCE")
    roots = _project_roots(_root(project_root), _raw_root(project_root))
    locator = _Locator(paths=_path_variants(normalize_reference_text(path), roots), line_specs=[], fragments=[])
    if identity == "excluded" or any(_path_matches(locator, excluded_path, directory=True) for excluded_path in spec.whole_file_exclusions):
        return EvidenceSpans(excluded_file=True)
    names_master = identity == "master" or (spec.master_norm is not None and _path_matches(locator, spec.master_norm, directory=False))
    if not names_master or not spec.excluded_tab_codes:
        return EvidenceSpans()
    try:
        text, _bom = decode_master(raw)
    except StudioCoreError:
        return EvidenceSpans(unresolvable=True)
    lines = split_master_lines(text)
    resolved, problems = resolve_tab_map(lines, spec.tabs)
    if problems:
        return EvidenceSpans(unresolvable=True)
    codes = {code.casefold() for code in spec.excluded_tab_codes}
    spans = [(tab["start"], tab["end"], tab["code"]) for tab in resolved if tab["code"].casefold() in codes]
    return EvidenceSpans(newline=tuple(spans), splitlines=tuple(_spans_in_splitlines(text, spans)))


def check_evidence_span(spans: EvidenceSpans | None, path: Any, line_start: Any, line_end: Any) -> None:
    """以 evidence_spans 的結果判斷一個行範圍：整檔排除或碰到排除範圍（兩種行號任一）即拒絕。"""
    if spans is None:
        return
    if type(line_start) is not int or type(line_end) is not int or not 1 <= line_start <= line_end:
        raise StudioCoreError("敘事證據行定位無效", code="INVALID_SOURCE_REFERENCE")
    label = f"{_short(str(path), 200)}:L{line_start}-L{line_end}"
    if spans.excluded_file:
        raise _excluded_error(label)
    if spans.unresolvable:
        raise _ambiguous_error(label)
    if _span_hits(spans.newline, line_start, line_end) or _span_hits(spans.splitlines, line_start, line_end):
        raise _excluded_error(label)


def check_evidence_lines(project_root: Path | str, config: Any, path: Any, raw: bytes, line_start: Any, line_end: Any) -> None:
    """narrative_state.evidence 用：證據檔為整檔排除檔，或為主檔且行範圍碰到排除頁籤即拒絕。

    範圍以呼叫端已核對 sha256 的同一份位元組計算，不重讀磁碟上的主檔。'\\n' 與 splitlines 兩種行號
    任一碰到排除範圍都拒絕（fail closed）。
    """
    present, block = _block_of(config)
    if not present:
        return
    spec = parse_block(block)
    if spec.problems:
        raise invalid_error(spec.problems)
    if not isinstance(path, str) or not path.strip():
        raise StudioCoreError("敘事證據路徑必須是非空白字串", code="INVALID_SOURCE_REFERENCE")
    if type(line_start) is not int or type(line_end) is not int or not 1 <= line_start <= line_end:
        raise StudioCoreError("敘事證據行定位無效", code="INVALID_SOURCE_REFERENCE")
    check_evidence_span(evidence_spans(project_root, config, path, raw), path, line_start, line_end)


# ---------------------------------------------------------------------------
# §3.2 record-time project hook for the three contract kinds


def _string_items(value: Any) -> list[tuple[int, str]]:
    if not isinstance(value, list):
        return []
    return [(index, item) for index, item in enumerate(value) if isinstance(item, str)]


def _contract_refs(kind: str, payload: dict[str, Any]) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    for key in ("source_refs", "research_refs", "continuity_refs"):
        if key == "continuity_refs" and kind != "story-contract":
            continue
        for index, value in _string_items(payload.get(key)):
            refs.append((f"{key}[{index}]", value))
    resolutions = payload.get("author_resolutions")
    if isinstance(resolutions, list):
        for index, item in enumerate(resolutions):
            if isinstance(item, dict) and isinstance(item.get("source_ref"), str):
                refs.append((f"author_resolutions[{index}].source_ref", item["source_ref"]))
    return refs


def inventory_status_for(inventory: dict[str, Any], entry_id: str) -> str:
    """planning-contract candidates[].status_seen 的比對值：未判定、衝突、缺、保留、重複或不存在 → unresolved。

    與 setting-register --key 一樣以 setting_master.lookup 找條目（REGISTRY-05）：須有完全相同的寫法；寫法不同的
    同一編號（`0153` 與 `153`）算重複 → unresolved。含 '/' 的鍵是分類列，不是條目編號 → unresolved。"""
    from runtime.studio import setting_master

    if not isinstance(entry_id, str) or "/" in entry_id:
        return "unresolved"
    matches = setting_master.lookup(inventory, entry_id)
    if len(matches) != 1:
        return "unresolved"
    entry = matches[0]
    if entry.get("status_state") != "determined" or entry.get("status") not in PLANNING_STATUS_VALUES:
        return "unresolved"
    return entry["status"]


def project_contract_problems(project_root: Path | str, config: Any, kind: Any, payload: Any) -> list[dict[str, Any]]:
    """record_artifact 對三種契約的專案檢查；回傳 [{code, message}]，沒有 authorSources 時為空。"""
    if kind not in CONTRACT_KINDS:
        return []
    present, _block = _block_of(config)
    if not present:
        return []
    context = prepare(project_root, _block)
    if context.problems:
        error = invalid_error(context.problems)
        return [{"code": error.code, "message": str(error)}]
    if not isinstance(payload, dict):
        return []
    problems: list[dict[str, Any]] = []
    for label, ref in _contract_refs(kind, payload):
        try:
            _check_reference_in(context, ref, label)
        except StudioCoreError as exc:
            problems.append({"code": exc.code, "message": f"{label}：{exc}"})
    if kind == "planning-contract":
        declared = {tab["code"].casefold(): tab for tab in context.tabs}
        if context.spec.tabs:
            for _index, code in _string_items(payload.get("affected_tabs")):
                tab = declared.get(code.casefold())
                if tab is None:
                    problems.append({"code": "INVALID_PLANNING_CONTRACT", "message": f"影響頁籤未在作者來源宣告：{_short(code, 40)}"})
                elif tab.get("excluded"):
                    problems.append({"code": "INVALID_PLANNING_CONTRACT", "message": f"影響頁籤已由作者排除，不能列為企劃影響範圍：{tab['code']}"})
        candidates = payload.get("candidates")
        if isinstance(candidates, list) and candidates:
            from runtime.studio import setting_master

            inventory: dict[str, Any] = {"entries": []}
            if context.master is not None:
                inventory = setting_master.scan_context(context)
            # An id defined only inside an excluded tab is never a setting the plan may handle (same rule as
            # setting-register --key and the MASTER.md#<id> locator). Ids also compare by canonical_id like the registry
            # (REG3-01, N2): `0904` is refused when 904 exists only inside the excluded tab, while a spelling written
            # exactly as only the excluded tab writes it stays refused as setting-register --key refuses it.
            defined = {entry.get("id") for entry in inventory.get("entries", [])}
            excluded = {item.get("id") for item in inventory.get("excluded_ids", [])}
            excluded_only = excluded - defined
            canonical_excluded_only = ({setting_master.canonical_id(value) for value in excluded}
                                       - {setting_master.canonical_id(value) for value in defined})
            for item in candidates:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                if item["id"] in excluded_only or setting_master.canonical_id(item["id"]) in canonical_excluded_only:
                    problems.append({
                        "code": "EXCLUDED_SOURCE_REFERENCE",
                        "message": f"候選只在作者排除的頁籤，系統不從排除頁籤取設定：{_short(item['id'], 40)}",
                    })
                    continue
                # Written differently from the master's entry (`0153` for 153): refused with the hint setting-register
                # --key gives, instead of being read as an unknown id (N2).
                others = [] if item["id"] in defined else setting_master.other_spellings(inventory, item["id"])
                if others:
                    problems.append({
                        "code": "INVALID_PLANNING_CONTRACT",
                        "message": f"候選編號在主檔沒有相同寫法的條目：{_short(item['id'], 40)}"
                                   f"；主檔有寫法不同的同一編號：{'、'.join(others[:5])}",
                    })
                    continue
                expected = inventory_status_for(inventory, item["id"])
                if item.get("status_seen") != expected:
                    problems.append({
                        "code": "INVALID_PLANNING_CONTRACT",
                        "message": f"候選狀態與主檔不符：{_short(item['id'], 40)} 主檔為 {expected}",
                    })
    return problems


def project_contract_issues(project_root: Path | str, config: Any, kind: Any, payload: Any) -> list[str]:
    """§3.2 的 record-time hook：回傳錯誤訊息清單；空清單表示可登錄。"""
    return [problem["message"] for problem in project_contract_problems(project_root, config, kind, payload)]

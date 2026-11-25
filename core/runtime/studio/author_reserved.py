#!/usr/bin/env python3
"""「作者保留」標記、欄位路徑與保留記憶的純函式（只用標準函式庫，不讀寫檔案）。

規則（SPEC §2.1／§2.2）：
- 標準寫法只檢查原始字串去除前後空白後的內容：等於「作者保留」或以「作者保留：」（全形冒號 U+FF1A）開頭。
  判斷前不做任何正規化，因為 NFKC 會把全形冒號變成半形冒號。
- 提及（mention）：NFKC 後移除空白（str.isspace，含全形空白、Unicode Z* 分隔字元與換行）、組合記號（Mn、Me）
  與所有 Unicode Cf 類字元（BOM、零寬空格、字詞連接符等）仍含「作者保留」。
  例如【作者保留】、「作者保留」、〔作者保留〕、未定（作者保留）、作者保留。、半形冒號、BOM／零寬字元、相容表意字，
  以及「作者 保留」「作者　保留」與兩詞之間夾組合記號或異體字選擇符的寫法。
- 可保留的內容欄位：提及但不是標準寫法 → MALFORMED_AUTHOR_RESERVED_MARKER。一般文字也可能提及（例如
  「原作者保留所有權利」），所以訊息同時提示：不是標記時請改寫措辭，避免「作者」與「保留」相連。
- 不可保留的欄位（識別、修訂、列舉／常數、引用陣列、作者決定紀錄、陣列項目代號、未定義欄位與物件鍵名）：
  任何提及都是錯誤。
- 舊紀錄（沒有 author_reserved／author_resolved 紀錄鍵）重建保留記憶時，以不正確寫法提及作者保留的內容欄位
  也視同保留：無從得知作者原意是否為保留，所以失敗關閉，填入其他值時須記錄作者決定。
- 欄位路徑：物件鍵以「.」相連；字串陣列整體算一個欄位；物件陣列以穩定代號定位，例如
  candidates[id=901].role_in_scope、pending_decisions[topic=測試條目甲].options、
  outline.units[unit_id=U2].function、outline.units[unit_id=U2].foreshadowing[id=F1].note。
  代號值中的「\\」與「]」以反斜線跳脫；缺少有效代號的項目只在訊息中以位置 [#n] 標示，不能用於作者決定。
- writingContract 模式：路徑一律以「writingContract.」開頭（相對於 novel.project.json），
  除 authorResolutions 外的所有鍵都是內容欄位；無法寫成路徑的鍵名視為不可保留。其一般文字提及作者保留時，
  生成前檢查與編輯稿把關只顯示文風契約專用的改寫提示（writing_rephrase_messages），不連續接兩段提示。

保留記憶與作者決定的紀錄由呼叫端（帳本、生成前檢查、完成檢查）讀檔後傳入；本模組只做比對。
所有作者決定、來源定位都是呼叫端記錄（caller-recorded-not-independent-human-verification），不是獨立的人工驗證。
本模組失敗時只拋出 StudioCoreError（延遲匯入，避免與 studio_core 循環匯入）。
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field as dataclass_field
import hashlib
import json
import re
import unicodedata
from typing import Any

MARKER = "作者保留"
NOTE_PREFIX = MARKER + "："

STORY_CONTRACT = "story-contract"
PLANNING_CONTRACT = "planning-contract"
SPOILER_BOUNDARY = "spoiler-boundary"
WRITING_CONTRACT = "writingContract"
CONTRACT_KINDS = frozenset({STORY_CONTRACT, PLANNING_CONTRACT, SPOILER_BOUNDARY})
KINDS = CONTRACT_KINDS | {WRITING_CONTRACT}
RESOLUTIONS_KEY = "author_resolutions"
CONFIG_RESOLUTIONS_KEY = "authorResolutions"
RESOLUTION_ENTRY_KEYS = frozenset({"field", "source_ref", "note"})
RESOLVED_RECORD_KEYS = frozenset({"field", "source_ref", "value_sha256"})
RECORD_RESERVED_KEY = "author_reserved"
RECORD_RESOLVED_KEY = "author_resolved"

# 超過此深度的容器不再展開：掃描回報 SCAN_LIMIT，並以失敗關閉處理。
MAX_DEPTH = 64

MALFORMED_MARKER = "MALFORMED_AUTHOR_RESERVED_MARKER"
FORBIDDEN_FIELD = "AUTHOR_RESERVED_FIELD_FORBIDDEN"
SCAN_LIMIT = "AUTHOR_RESERVED_SCAN_LIMIT"
SCAN_FAILED = "AUTHOR_RESERVED_SCAN_FAILED"
FILLED_WITHOUT_DECISION = "AUTHOR_RESERVED_FILLED_WITHOUT_DECISION"
DECISION_CHANGED = "AUTHOR_DECISION_CHANGED"
NOTHING_TO_RESOLVE = "AUTHOR_RESOLUTION_NOTHING_TO_RESOLVE"
KIND_CHANGE = "AUTHOR_RESERVED_KIND_CHANGE"
KIND_UNKNOWN = "AUTHOR_RESERVED_KIND_UNKNOWN"
PATH_INVALID = "AUTHOR_RESERVED_PATH_INVALID"
FIELD_AMBIGUOUS = "AUTHOR_RESERVED_FIELD_AMBIGUOUS"
VALUE_UNHASHABLE = "AUTHOR_RESERVED_VALUE_UNHASHABLE"
MEMORY_INVALID = "AUTHOR_RESERVED_MEMORY_INVALID"
MEMORY_UNREADABLE = "AUTHOR_RESERVED_MEMORY_UNREADABLE"
# 逐層帶入保留記憶的其他任務超過安全上限（studio_core.SEED_TASK_LIMIT）；帳本都可讀，只是引用鏈過長。
SEED_LIMIT = "AUTHOR_RESERVED_SEED_LIMIT"
UNSTABLE_ID = "AUTHOR_RESERVED_UNSTABLE_ID"

# 一般文字也可能提及作者保留（例如「這位作者 保留了一份舊稿」）：格式錯誤的訊息一併提示改寫措辭。
MALFORMED_REPHRASE_HINT = "若不是作者保留標記，請改寫措辭，避免「作者」與「保留」相連（含中間空白或換行）"
_MALFORMED_MESSAGE = "作者保留標記格式不正確：只能寫「作者保留」或「作者保留：說明」：{path}；" + MALFORMED_REPHRASE_HINT
# novel.project.json writingContract 的一般文字（例如 hardRules 的版權聲明）含這四個字時的改寫提示（ADST-05）。
WRITING_REPHRASE_HINT = "一般文字含「作者保留」四字時請改寫（例如「版權所有」），標記只用於待作者決定的值"
_FORBIDDEN_MESSAGE = "作者保留只可用於待作者決定的內容欄位：{path}"
_DEPTH_MESSAGE = "內容巢狀超過 {limit} 層，無法完整檢查作者保留標記：{path}"
_SCAN_FAILED_MESSAGE = "作者保留標記檢查失敗，內容結構或欄位型別不符契約：{error}"
_ROOT_LABEL = "（根節點）"
_SHOW_LIMIT = 200


# ---------------------------------------------------------------------------
# 錯誤（延遲匯入：studio_core 會匯入本模組，載入時不可反向匯入 studio_core）


def _core_error_class() -> type[Exception]:
    from runtime.studio.studio_core import StudioCoreError

    return StudioCoreError


def _studio_error(message: str, code: str) -> Exception:
    return _core_error_class()(message, code)


# ---------------------------------------------------------------------------
# 標記寫法


def is_canonical(value: Any) -> bool:
    """標準寫法：原始字串 strip() 後等於「作者保留」或以「作者保留：」開頭；不做任何正規化。"""
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    return stripped == MARKER or stripped.startswith(NOTE_PREFIX)


_IGNORED_IN_MENTIONS = frozenset({"Cf", "Mn", "Me"})


def _ignored_in_mentions(character: str) -> bool:
    """提及判斷時略過的字元：空白（str.isspace，含 Unicode Z* 分隔字元與換行）、組合記號（Mn、Me）與 Cf 類字元。"""
    return character.isspace() or unicodedata.category(character) in _IGNORED_IN_MENTIONS


def mentions(value: Any) -> bool:
    """提及：NFKC 後移除空白（含全形空白與換行）、組合記號（Mn、Me）與 Unicode Cf 類字元仍含「作者保留」
    （標準寫法也算提及）。所以「作者 保留」「作者　保留」或兩詞之間夾組合記號都算提及，不是標準寫法即為格式不正確。

    呼叫端只檢查契約欄位、企劃值、決策值與各種定位（refs），不掃描正文或設定主檔，所以兩詞之間換行不是一般寫作情形。
    """
    if not isinstance(value, str):
        return False
    folded = unicodedata.normalize("NFKC", value)
    if MARKER in folded:
        return True
    # 移除字元不會增加字元：缺少任一標記字元的字串不可能符合。
    if not all(character in folded for character in MARKER):
        return False
    return MARKER in "".join(character for character in folded if not _ignored_in_mentions(character))


def is_malformed(value: Any) -> bool:
    """提及「作者保留」但不是標準寫法（例如企劃決策值、設定值的單一字串檢查）。"""
    return mentions(value) and not is_canonical(value)


def marker_flags(value: Any) -> tuple[bool, bool]:
    """(canonical, malformed)：value 底下任一字串是否為標準／不正確的作者保留寫法（企劃決策值等任意 JSON 值）。

    鍵名提及作者保留、內容過深無法完整檢查或掃描失敗都算不正確（失敗關閉）。
    """
    try:
        canonical, malformed, key_mention, too_deep = _scan(value, 0)
    except Exception:
        return False, True
    return canonical, malformed or key_mention or too_deep


# ---------------------------------------------------------------------------
# 欄位規則


class _Content:
    """可標記作者保留的內容欄位（字串、可為 null 的字串或字串陣列；整體算一個欄位）。"""

    __slots__ = ()


class _Fixed:
    """不可標記作者保留的欄位（識別、修訂、列舉／常數、引用、作者決定紀錄、項目代號）。"""

    __slots__ = ()


class _Object:
    __slots__ = ("fields", "open")

    def __init__(self, fields: dict[str, Any], *, open: bool = False) -> None:
        self.fields = fields
        self.open = open


class _Records:
    """物件陣列；項目以 id_key 的字串值作為穩定代號。"""

    __slots__ = ("id_key", "item")

    def __init__(self, id_key: str, item: _Object) -> None:
        self.id_key = id_key
        self.item = item


_CONTENT = _Content()
_FIXED = _Fixed()
_OPEN_OBJECT = _Object({}, open=True)


def _reveals() -> _Object:
    return _Object({"allowed": _CONTENT, "forbidden": _CONTENT})


# story-contract：依 contracts/story-contract.schema.json 整理（沒有物件陣列）；唯一的 const 欄位是
# schema_version，引用陣列是 continuity_refs 與 research_refs。
_STORY_RULES = _Object({
    "schema_version": _FIXED,
    "task_id": _FIXED,
    "revision": _FIXED,
    "viewpoint": _Object({"character": _CONTENT, "person": _CONTENT, "knowledge_boundary": _CONTENT}),
    "scene": _Object({
        "time": _CONTENT,
        "place": _CONTENT,
        "function": _CONTENT,
        "start_state": _CONTENT,
        "obstacles": _CONTENT,
        "turning_point": _CONTENT,
        "decision": _CONTENT,
        "expected_change": _CONTENT,
        "ending_effect": _CONTENT,
    }),
    "reveal_policy": _reveals(),
    "continuity_refs": _FIXED,
    "research_refs": _FIXED,
    "prose_constraints": _Object({"hard": _CONTENT, "adaptive": _CONTENT}),
    RESOLUTIONS_KEY: _FIXED,
})

# planning-contract：SPEC §3.2 欄位清單（scope.kind、status_seen、level、action、owner 是 enum／const）。
_PLANNING_RULES = _Object({
    "schema_version": _FIXED,
    "task_id": _FIXED,
    "revision": _FIXED,
    "scope": _Object({"kind": _FIXED, "summary": _CONTENT, "range": _CONTENT}),
    "candidates": _Records("id", _Object({"id": _FIXED, "role_in_scope": _CONTENT, "status_seen": _FIXED})),
    "affected_tabs": _FIXED,
    "pending_decisions": _Records(
        "topic", _Object({"topic": _FIXED, "options": _CONTENT, "blocks": _CONTENT, "owner": _FIXED}),
    ),
    "operating_engine": _CONTENT,
    "variable_state": _CONTENT,
    "follow_up_obligations": _CONTENT,
    "outline": _Object({
        "units": _Records("unit_id", _Object({
            "unit_id": _FIXED,
            "level": _FIXED,
            "function": _CONTENT,
            "causes": _CONTENT,
            "effects": _CONTENT,
            "reveals": _reveals(),
            "foreshadowing": _Records("id", _Object({"id": _FIXED, "action": _FIXED, "note": _CONTENT})),
        })),
    }),
    "source_refs": _FIXED,
    RESOLUTIONS_KEY: _FIXED,
})

# spoiler-boundary：SPEC §3.3 欄位清單。
_SPOILER_RULES = _Object({
    "schema_version": _FIXED,
    "task_id": _FIXED,
    "revision": _FIXED,
    "reveal_policy": _reveals(),
    "source_refs": _FIXED,
    RESOLUTIONS_KEY: _FIXED,
})

# writingContract 沒有 schema：除作者決定清單外，每個可寫成路徑的鍵都是內容欄位。
_WRITING_RULES = _Object({WRITING_CONTRACT: _Object({CONFIG_RESOLUTIONS_KEY: _FIXED}, open=True)})

_ROOT_RULES: dict[str, _Object] = {
    STORY_CONTRACT: _STORY_RULES,
    PLANNING_CONTRACT: _PLANNING_RULES,
    SPOILER_BOUNDARY: _SPOILER_RULES,
    WRITING_CONTRACT: _WRITING_RULES,
}


def _root_rule(kind: Any) -> _Object:
    if isinstance(kind, str) and kind in _ROOT_RULES:
        return _ROOT_RULES[kind]
    raise _studio_error(f"未知的作者保留檢查種類：{_show(kind)}", KIND_UNKNOWN)


def _require_contract_kind(kind: Any) -> str:
    if isinstance(kind, str) and kind in CONTRACT_KINDS:
        return kind
    raise _studio_error(f"作者保留記憶只適用於 story-contract、planning-contract、spoiler-boundary：{_show(kind)}", KIND_UNKNOWN)


def _document(kind: str, payload: Any) -> Any:
    """writingContract 的路徑相對於 novel.project.json，因此把設定物件包回原本的位置。"""
    return {WRITING_CONTRACT: payload} if kind == WRITING_CONTRACT else payload


def _resolutions_key(kind: str) -> str:
    return CONFIG_RESOLUTIONS_KEY if kind == WRITING_CONTRACT else RESOLUTIONS_KEY


def _resolutions_label(kind: str) -> str:
    return f"{WRITING_CONTRACT}.{CONFIG_RESOLUTIONS_KEY}" if kind == WRITING_CONTRACT else RESOLUTIONS_KEY


def field_rules(kind: str) -> dict[str, str]:
    """各欄位樣式的分類（content／forbidden），供文件與測試核對；物件陣列寫成 name[id_key=*]，開放物件寫成 *。"""
    out: dict[str, str] = {}

    def visit(rule: Any, path: str) -> None:
        if isinstance(rule, _Content):
            out[path] = "content"
        elif isinstance(rule, _Fixed):
            out[path] = "forbidden"
        elif isinstance(rule, _Records):
            visit(rule.item, f"{path}[{rule.id_key}=*]")
        elif isinstance(rule, _Object):
            for name, child in rule.fields.items():
                visit(child, _join(path, name))
            if rule.open:
                out[_join(path, "*")] = "content"

    visit(_root_rule(kind), "")
    return out


# ---------------------------------------------------------------------------
# 欄位路徑

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
# 位數有上限，int() 不會碰到 Python 整數字串轉換上限。
_INDEX = re.compile(r"0|[1-9][0-9]{0,8}")


class _AbsentType:
    """欄位不存在（與 JSON null 不同）。"""

    __slots__ = ()
    _instance: "_AbsentType | None" = None

    def __new__(cls) -> "_AbsentType":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "ABSENT"

    def __copy__(self) -> "_AbsentType":
        return self

    def __deepcopy__(self, memo: Any) -> "_AbsentType":
        return self

    def __reduce__(self) -> tuple[Any, ...]:
        return (_AbsentType, ())


ABSENT = _AbsentType()


def _show(value: Any) -> str:
    if isinstance(value, str):
        return value if len(value) <= _SHOW_LIMIT else value[:_SHOW_LIMIT] + "…"
    return f"<{type(value).__name__}>"


def _label(path: str) -> str:
    return path or _ROOT_LABEL


def _join(parent: str, name: str) -> str:
    return f"{parent}.{name}" if parent else name


def _join_key(parent: str, key: Any) -> str:
    """訊息用的子路徑；無法寫成路徑的鍵名以 JSON 字串加中括號標示（這種路徑不能用於作者決定）。"""
    if isinstance(key, str) and _NAME.fullmatch(key):
        return _join(parent, key)
    return f"{parent}[{json.dumps(str(key), ensure_ascii=False)}]"


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("]", "\\]")


def _stable_id(item: Mapping[str, Any], id_key: str) -> str | None:
    value = item.get(id_key)
    return value if isinstance(value, str) and value.strip() else None


def _select(path: str, id_key: str, value: str) -> str:
    return f"{path}[{id_key}={_escape(value)}]"


def _position(path: str, index: int) -> str:
    return f"{path}[#{index}]"


def unit_prefix(unit_id: str) -> str:
    """大綱單元的路徑前綴，例如 outline.units[unit_id=U2]。"""
    if not isinstance(unit_id, str) or not unit_id.strip():
        raise _studio_error("大綱單元代號必須是非空白字串", PATH_INVALID)
    return _select("outline.units", "unit_id", unit_id)


def _parse(path: Any) -> list[tuple[str, tuple[Any, ...] | None]] | None:
    """解析欄位路徑；格式不符時回傳 None。選擇器為 ("id", id_key, value) 或 ("pos", index)。"""
    if not isinstance(path, str) or not path:
        return None
    segments: list[tuple[str, tuple[Any, ...] | None]] = []
    index = 0
    length = len(path)
    while True:
        match = _NAME.match(path, index)
        if match is None:
            return None
        name = match.group(0)
        index = match.end()
        selector: tuple[Any, ...] | None = None
        if index < length and path[index] == "[":
            index += 1
            if index < length and path[index] == "#":
                number = _INDEX.match(path, index + 1)
                if number is None:
                    return None
                selector = ("pos", int(number.group(0)))
                index = number.end()
            else:
                key = _NAME.match(path, index)
                if key is None or key.end() >= length or path[key.end()] != "=":
                    return None
                index = key.end() + 1
                characters: list[str] = []
                while index < length and path[index] != "]":
                    character = path[index]
                    if character == "\\":
                        if index + 1 < length and path[index + 1] in "\\]":
                            characters.append(path[index + 1])
                            index += 2
                            continue
                        return None
                    characters.append(character)
                    index += 1
                if not characters:
                    return None
                selector = ("id", key.group(0), "".join(characters))
            if index >= length or path[index] != "]":
                return None
            index += 1
        segments.append((name, selector))
        if index == length:
            return segments
        if path[index] != ".":
            return None
        index += 1


def is_field_path(path: Any) -> bool:
    """欄位路徑語法是否正確（不檢查種類規則）。"""
    return _parse(path) is not None


def _classify(kind: str, segments: list[tuple[str, tuple[Any, ...] | None]]) -> tuple[str, bool]:
    """回傳 (content|forbidden|container|unknown, 是否用到位置選擇器)。"""
    rule: Any = _root_rule(kind)
    positional = False
    last = len(segments) - 1
    for number, (name, selector) in enumerate(segments):
        if isinstance(rule, _Fixed):
            return "forbidden", positional
        if not isinstance(rule, _Object):
            return "unknown", positional
        if name in rule.fields:
            child = rule.fields[name]
        elif rule.open:
            if selector is not None:
                return "unknown", positional
            if number == last:
                return "content", positional
            rule = _OPEN_OBJECT
            continue
        else:
            return "unknown", positional
        if isinstance(child, _Records):
            if selector is None:
                rule = child
                continue
            if selector[0] == "pos":
                positional = True
            elif selector[1] != child.id_key:
                return "unknown", positional
            rule = child.item
        elif selector is not None:
            return "unknown", positional
        else:
            rule = child
    if isinstance(rule, _Content):
        return "content", positional
    if isinstance(rule, _Fixed):
        return "forbidden", positional
    return "container", positional


def is_reservable_field(kind: str, path: Any) -> bool:
    """路徑是否指向此種類可標記作者保留的內容欄位（並以穩定代號定位陣列項目）。"""
    segments = _parse(path)
    if segments is None:
        return False
    category, positional = _classify(kind, segments)
    return category == "content" and not positional


def field_value(document: Any, path: str) -> Any:
    """依欄位路徑取值；欄位不存在時回傳 ABSENT。

    契約種類傳入契約物件；writingContract 路徑請傳入 novel.project.json 物件（或 {"writingContract": 設定}）。
    路徑格式不符拋出 AUTHOR_RESERVED_PATH_INVALID；同一穩定代號對應多個項目拋出 AUTHOR_RESERVED_FIELD_AMBIGUOUS。
    """
    segments = _parse(path)
    if segments is None:
        raise _studio_error(f"欄位路徑格式不正確：{_show(path)}", PATH_INVALID)
    node = document
    for name, selector in segments:
        if not isinstance(node, Mapping) or name not in node:
            return ABSENT
        node = node[name]
        if selector is None:
            continue
        if not isinstance(node, (list, tuple)):
            return ABSENT
        if selector[0] == "pos":
            if selector[1] >= len(node):
                return ABSENT
            node = node[selector[1]]
            continue
        _, id_key, value = selector
        matches = [item for item in node if isinstance(item, Mapping) and item.get(id_key) == value]
        if not matches:
            return ABSENT
        if len(matches) > 1:
            raise _studio_error(f"欄位路徑對應多個同代號項目：{_show(path)}", FIELD_AMBIGUOUS)
        node = matches[0]
    return node


def config_field_value(writing_contract: Any, path: str) -> Any:
    """以 writingContract. 開頭的路徑在 writingContract 物件本身取值（不需整份 novel.project.json）。"""
    if not isinstance(path, str) or not path.startswith(WRITING_CONTRACT + "."):
        raise _studio_error(f"設定欄位路徑須以 writingContract. 開頭：{_show(path)}", PATH_INVALID)
    return field_value({WRITING_CONTRACT: writing_contract}, path)


def value_sha256(value: Any) -> str | None:
    """欄位值的 sha256（正規緊湊、鍵排序的 JSON）；ABSENT 回傳 None。"""
    if value is ABSENT:
        return None
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise _studio_error(f"欄位值無法轉成正規 JSON 計算雜湊：{type(exc).__name__}", VALUE_UNHASHABLE) from exc
    return hashlib.sha256(encoded).hexdigest()


# ---------------------------------------------------------------------------
# 掃描


def _scan(value: Any, level: int) -> tuple[bool, bool, bool, bool]:
    """掃描一個欄位值底下的所有字串與鍵名（反覆而非遞迴）。

    回傳 (有標準寫法, 有不正確寫法, 有鍵名提及, 超過深度上限)。
    """
    canonical = malformed = key_mention = too_deep = False
    stack: list[tuple[Any, int]] = [(value, level)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, str):
            if mentions(node):
                if is_canonical(node):
                    canonical = True
                else:
                    malformed = True
        elif isinstance(node, (Mapping, list, tuple)):
            if depth >= MAX_DEPTH:
                too_deep = True
                continue
            if isinstance(node, Mapping):
                for key, child in node.items():
                    if mentions(key):
                        key_mention = True
                    stack.append((child, depth + 1))
            else:
                stack.extend((child, depth + 1) for child in node)
    return canonical, malformed, key_mention, too_deep


class _Findings:
    def __init__(self) -> None:
        self.reserved: set[str] = set()
        self.malformed: set[str] = set()  # 以不正確寫法提及作者保留的內容欄位（舊紀錄的保留記憶用）
        self.issues: dict[tuple[str, str], None] = {}

    def issue(self, code: str, path: str) -> None:
        self.issues.setdefault((code, path), None)

    def content(self, path: str, canonical: bool, malformed: bool, key_mention: bool, too_deep: bool) -> None:
        if canonical or too_deep:  # 無法完整掃描的內容欄位視同作者保留
            self.reserved.add(path)
        if malformed:
            self.malformed.add(path)
            self.issue(MALFORMED_MARKER, path)
        if key_mention:
            self.issue(FORBIDDEN_FIELD, path)
        if too_deep:
            self.issue(SCAN_LIMIT, path)

    def forbidden(self, path: str, canonical: bool, malformed: bool, key_mention: bool, too_deep: bool) -> None:
        if canonical or malformed or key_mention:
            self.issue(FORBIDDEN_FIELD, path)
        if too_deep:
            self.issue(SCAN_LIMIT, path)

    def messages(self) -> list[tuple[str, str]]:
        templates = {MALFORMED_MARKER: _MALFORMED_MESSAGE, FORBIDDEN_FIELD: _FORBIDDEN_MESSAGE, SCAN_LIMIT: _DEPTH_MESSAGE}
        return [
            (code, templates[code].format(path=_label(path), limit=MAX_DEPTH))
            for code, path in self.issues
        ]


def _walk(rule: Any, value: Any, path: str, level: int, out: _Findings) -> None:
    if isinstance(rule, _Content):
        out.content(path, *_scan(value, level))
    elif isinstance(rule, _Fixed):
        out.forbidden(path, *_scan(value, level))
    elif isinstance(rule, _Records):
        if not isinstance(value, (list, tuple)):
            out.forbidden(path, *_scan(value, level))
            return
        for index, item in enumerate(value):
            if isinstance(item, Mapping):
                identifier = _stable_id(item, rule.id_key)
                item_path = _position(path, index) if identifier is None else _select(path, rule.id_key, identifier)
                _walk(rule.item, item, item_path, level + 1, out)
            else:
                out.forbidden(_position(path, index), *_scan(item, level + 1))
    elif isinstance(rule, _Object):
        if not isinstance(value, Mapping):
            out.forbidden(path, *_scan(value, level))
            return
        if rule.open and level >= MAX_DEPTH:
            out.content(path, *_scan(value, level))
            return
        for name, child in rule.fields.items():
            if name in value:
                _walk(child, value[name], _join(path, name), level + 1, out)
        extras = [key for key in value if not (isinstance(key, str) and key in rule.fields)]
        for key in sorted(extras, key=str):
            child_path = _join_key(path, key)
            child_value = value[key]
            if mentions(key):
                out.issue(FORBIDDEN_FIELD, child_path)
            if rule.open and isinstance(key, str) and _NAME.fullmatch(key):
                child_rule = _OPEN_OBJECT if isinstance(child_value, Mapping) else _CONTENT
                _walk(child_rule, child_value, child_path, level + 1, out)
            else:
                out.forbidden(child_path, *_scan(child_value, level + 1))


def _findings(kind: str, payload: Any) -> _Findings:
    rule = _root_rule(kind)
    out = _Findings()
    _walk(rule, _document(kind, payload), "", 0, out)
    return out


def marker_issues(kind: str, payload: Any) -> list[tuple[str, str]]:
    """標記問題清單 [(code, message)]；code 為 MALFORMED_AUTHOR_RESERVED_MARKER、AUTHOR_RESERVED_FIELD_FORBIDDEN、
    AUTHOR_RESERVED_SCAN_LIMIT 或 AUTHOR_RESERVED_SCAN_FAILED（掃描本身失敗時，比照 _contained_validator 視為驗證失敗）。
    """
    _root_rule(kind)
    try:
        return _findings(kind, payload).messages()
    except Exception as exc:  # RecursionError 等意外錯誤視為驗證失敗，不外洩例外
        return [(SCAN_FAILED, _SCAN_FAILED_MESSAGE.format(error=f"{type(exc).__name__}: {exc}"))]


def marker_errors(kind: str, payload: Any) -> list[str]:
    """契約驗證器使用的錯誤訊息（臺灣繁中，含欄位路徑）；沒有問題時回傳空清單。

    writingContract 傳入 novel.project.json 的 writingContract 物件；生成前檢查應同時檢查此結果。
    """
    return [message for _code, message in marker_issues(kind, payload)]


def reserved_fields(kind: str, payload: Any) -> list[str]:
    """目前內容中標記作者保留的內容欄位路徑（排序、不重複）。

    只回報可保留欄位；不可保留位置的標記由 marker_errors 回報。超過深度上限而無法掃描的內容欄位視同保留。
    掃描本身失敗時拋出 AUTHOR_RESERVED_SCAN_FAILED。
    """
    _root_rule(kind)
    try:
        return sorted(_findings(kind, payload).reserved)
    except Exception as exc:
        raise _studio_error(
            _SCAN_FAILED_MESSAGE.format(error=f"{type(exc).__name__}: {exc}"), SCAN_FAILED,
        ) from exc


def malformed_fields(kind: str, payload: Any) -> list[str]:
    """以不正確寫法提及作者保留的內容欄位路徑（排序、不重複；不可保留位置的提及不在其中）。

    舊紀錄（沒有紀錄鍵）重建保留記憶時把這些欄位視同保留（memory_from_records）。掃描本身失敗時拋出
    AUTHOR_RESERVED_SCAN_FAILED。
    """
    _root_rule(kind)
    try:
        return sorted(_findings(kind, payload).malformed)
    except Exception as exc:
        raise _studio_error(
            _SCAN_FAILED_MESSAGE.format(error=f"{type(exc).__name__}: {exc}"), SCAN_FAILED,
        ) from exc


def reserved_config_fields(writing_contract: Any) -> list[str]:
    """novel.project.json writingContract 中標記作者保留的欄位（路徑以 writingContract. 開頭）。"""
    return reserved_fields(WRITING_CONTRACT, writing_contract)


def contains_malformed_marker(value: Any) -> bool:
    """縱深防護：任一字串以不正確寫法提及作者保留、任一鍵名提及作者保留，或內容過深無法檢查時為 True。"""
    try:
        _canonical, malformed, key_mention, too_deep = _scan(value, 0)
    except Exception:
        return True
    return malformed or key_mention or too_deep


def writing_rephrase_messages(messages: Iterable[str], writing_contract: Any) -> list[str]:
    """writingContract 標記錯誤的顯示訊息（N5）：一般文字（例如 hardRules 的版權聲明）含這四個字時，只留文風契約專用的
    改寫提示 WRITING_REPHRASE_HINT（列在最後、只列一次），各訊息結尾的通用提示 MALFORMED_REPHRASE_HINT 不再重複；
    writingContract 沒有不正確的寫法時原樣回傳。其他契約與企劃決策的訊息仍用通用提示。"""
    shown = list(messages)
    if not contains_malformed_marker(writing_contract):
        return shown
    generic = "；" + MALFORMED_REPHRASE_HINT
    return [message[:-len(generic)] if message.endswith(generic) else message for message in shown] + [WRITING_REPHRASE_HINT]


def reveal_overlap(allowed: Any, forbidden: Any) -> list[str]:
    """allowed 與 forbidden 的重疊項目（忽略作者保留項目與非字串項目）。"""

    def items(values: Any) -> set[str]:
        if not isinstance(values, (list, tuple)):
            return set()
        return {value for value in values if isinstance(value, str) and not is_canonical(value)}

    return sorted(items(allowed) & items(forbidden))


def stable_id_errors(kind: str, payload: Any) -> list[str]:
    """物件陣列的穩定代號檢查：每個項目的代號須是非空白字串，且在同一陣列內不重複。

    欄位路徑以這些代號定位，契約驗證器可直接沿用此檢查；型別不符的部分留給驗證器的型別檢查回報。
    """
    errors: list[str] = []

    def visit(rule: Any, value: Any, path: str) -> None:
        if isinstance(rule, _Records) and isinstance(value, (list, tuple)):
            seen: set[str] = set()
            for index, item in enumerate(value):
                if not isinstance(item, Mapping):
                    continue
                identifier = _stable_id(item, rule.id_key)
                if identifier is None:
                    errors.append(f"{_position(path, index)} 的 {rule.id_key} 必須是非空白字串（作為穩定代號）")
                    visit(rule.item, item, _position(path, index))
                    continue
                if identifier in seen:
                    errors.append(f"{path} 的 {rule.id_key} 重複：{_show(identifier)}")
                seen.add(identifier)
                visit(rule.item, item, _select(path, rule.id_key, identifier))
        elif isinstance(rule, _Object) and isinstance(value, Mapping):
            for name, child in rule.fields.items():
                if name in value:
                    visit(child, value[name], _join(path, name))

    visit(_root_rule(kind), _document(kind, payload), "")
    return errors


def unit_reserved_fields(payload: Any, unit_id: str) -> list[str] | None:
    """企劃契約中指定大綱單元底下的作者保留欄位；大綱沒有唯一的此代號單元時回傳 None。"""
    prefix = unit_prefix(unit_id)
    outline = payload.get("outline") if isinstance(payload, Mapping) else None
    units = outline.get("units") if isinstance(outline, Mapping) else None
    if not isinstance(units, list):
        return None
    if sum(1 for unit in units if isinstance(unit, Mapping) and unit.get("unit_id") == unit_id) != 1:
        return None
    return [path for path in reserved_fields(PLANNING_CONTRACT, payload) if path.startswith(prefix + ".")]


# ---------------------------------------------------------------------------
# 作者決定


def _resolution_entries(kind: str, payload: Any) -> list[tuple[str, str]]:
    """格式大致正確的作者決定 (field, source_ref)；完整檢查由 validate_resolutions 負責。

    定位本身提及作者保留的項目不算作者決定（即使呼叫端略過驗證也維持關閉）。
    """
    entries = payload.get(_resolutions_key(kind)) if isinstance(payload, Mapping) else None
    if not isinstance(entries, list):
        return []
    out: list[tuple[str, str]] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        field = entry.get("field")
        source_ref = entry.get("source_ref")
        if (
            isinstance(field, str) and _parse(field) is not None
            and isinstance(source_ref, str) and source_ref.strip() and not mentions(source_ref)
        ):
            out.append((field, source_ref))
    return out


def resolution_fields(kind: str, payload: Any) -> list[str]:
    """內容中作者決定所指的欄位（排序、不重複）。"""
    _root_rule(kind)
    return sorted({field for field, _source_ref in _resolution_entries(kind, payload)})


def validate_resolutions(kind: str, payload: Any) -> list[str]:
    """純檢查作者決定清單（SPEC §2.2）；回傳臺灣繁中錯誤訊息。

    每筆為封閉物件 {field, source_ref, note?}：field 是此種類可保留內容欄位的有效路徑（陣列項目用穩定代號）、
    在此內容中不是作者保留、不重複；source_ref 是非空白字串且不含作者保留標記；note 若有須為非空白字串。
    field 可以不存在於內容中（作者明確決定刪除）；是否可接受由登錄時的保留記憶判斷（check_transition 第 3 條）。
    writingContract 的清單鍵名是 authorResolutions，field 須以 writingContract. 開頭。
    """
    _root_rule(kind)
    key = _resolutions_key(kind)
    label = _resolutions_label(kind)
    if not isinstance(payload, Mapping) or key not in payload:
        return []
    entries = payload[key]
    if not isinstance(entries, list):
        return [f"{label} 必須是陣列"]
    try:
        reserved = _findings(kind, payload).reserved
    except Exception as exc:  # 掃描失敗視為驗證失敗（marker_errors 也會回報）
        return [_SCAN_FAILED_MESSAGE.format(error=f"{type(exc).__name__}: {exc}")]
    errors: list[str] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"{label}[{index}]"
        if not isinstance(entry, Mapping):
            errors.append(f"{where} 必須是物件")
            continue
        missing = [name for name in ("field", "source_ref") if name not in entry]
        if missing:
            errors.append(f"{where} 缺少必要欄位：{'、'.join(missing)}")
        extra = sorted(_show(name) for name in entry if not isinstance(name, str) or name not in RESOLUTION_ENTRY_KEYS)
        if extra:
            errors.append(f"{where} 含契約未定義的欄位：{'、'.join(extra)}")
        if "field" in entry:
            errors.extend(_field_errors(kind, where, entry["field"], reserved, seen))
        if "source_ref" in entry:
            source_ref = entry["source_ref"]
            if not isinstance(source_ref, str) or not source_ref.strip():
                errors.append(f"{where}.source_ref 必須是非空白字串（作者決定的定位）")
            elif mentions(source_ref):
                errors.append(f"{where}.source_ref 不可含作者保留標記")
        if "note" in entry and (not isinstance(entry["note"], str) or not entry["note"].strip()):
            errors.append(f"{where}.note 必須是非空白字串")
    return errors


def _field_errors(kind: str, where: str, field: Any, reserved: set[str], seen: set[str]) -> list[str]:
    if not isinstance(field, str):
        return [f"{where}.field 必須是欄位路徑字串"]
    segments = _parse(field)
    if segments is None:
        return [f"{where}.field 不是有效的欄位路徑：{_show(field)}"]
    category, positional = _classify(kind, segments)
    if positional:
        return [f"{where}.field 陣列項目須以穩定代號指定（例如 outline.units[unit_id=U2].function），不能用位置：{_show(field)}"]
    if kind == WRITING_CONTRACT and segments[0][0] != WRITING_CONTRACT:
        return [f"{where}.field 須以 writingContract. 開頭（路徑相對於 novel.project.json）：{_show(field)}"]
    if category != "content":
        return [f"{where}.field 不是此契約可標記作者保留的內容欄位：{_show(field)}"]
    errors: list[str] = []
    if field in reserved:
        errors.append(f"{where}.field 在此內容中仍是作者保留，不能同時記錄作者決定：{_show(field)}")
    if field in seen:
        errors.append(f"{where}.field 重複：{_show(field)}")
    seen.add(field)
    return errors


# ---------------------------------------------------------------------------
# 保留記憶（SPEC §2.2）


def record_reservation_keys(kind: str, payload: Any) -> dict[str, Any]:
    """登錄紀錄上由系統計算的鍵（只用於三種契約，空的鍵省略）。

    {"author_reserved": [路徑...], "author_resolved": [{"field", "source_ref", "value_sha256"}...]}；
    value_sha256 是該欄位目前值的雜湊，欄位不存在時為 None。呼叫端應先通過契約驗證；
    陣列項目缺少唯一的穩定代號時拋出 AUTHOR_RESERVED_UNSTABLE_ID，避免位置路徑或歧義路徑進入保留記憶。
    """
    _require_contract_kind(kind)
    unstable = stable_id_errors(kind, payload)
    if unstable:
        raise _studio_error("作者保留紀錄需要穩定的陣列項目代號：" + "；".join(unstable[:8]), UNSTABLE_ID)
    keys: dict[str, Any] = {}
    reserved = reserved_fields(kind, payload)
    if reserved:
        keys[RECORD_RESERVED_KEY] = reserved
    resolved = [
        {"field": field, "source_ref": source_ref, "value_sha256": value_sha256(field_value(payload, field))}
        for field, source_ref in sorted(_resolution_entries(kind, payload))
    ]
    if resolved:
        keys[RECORD_RESOLVED_KEY] = resolved
    return keys


@dataclass(frozen=True)
class ReservationMemory:
    """任務（及引用的舊任務）中某種契約的保留記憶 M 與已記錄的作者決定 RP。

    unknown 列出缺少紀錄鍵、且目前檔案無法核對（已改動或無法讀取）的現行紀錄路徑：這些舊紀錄的保留內容無從得知。
    """

    reserved: frozenset[str] = dataclass_field(default_factory=frozenset)
    resolved: frozenset[tuple[str, str, str | None]] = dataclass_field(default_factory=frozenset)
    unknown: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # 呼叫端可能傳入清單：一律轉成不可變集合並檢查格式，格式不正確時以 StudioCoreError 失敗。
        object.__setattr__(self, "reserved", frozenset(_memory_paths(self.reserved, "ReservationMemory.reserved")))
        object.__setattr__(self, "resolved", frozenset(_resolved_triples(self.resolved, "ReservationMemory.resolved")))
        if isinstance(self.unknown, (str, bytes)) or not isinstance(self.unknown, Iterable):
            raise _studio_error("ReservationMemory.unknown 必須是路徑清單", MEMORY_INVALID)
        unknown = tuple(self.unknown)
        if not all(isinstance(item, str) for item in unknown):
            raise _studio_error("ReservationMemory.unknown 必須是路徑字串清單", MEMORY_INVALID)
        object.__setattr__(self, "unknown", tuple(sorted(set(unknown))))

    def union(self, *others: "ReservationMemory") -> "ReservationMemory":
        reserved = set(self.reserved)
        resolved = set(self.resolved)
        unknown = set(self.unknown)
        for other in others:
            if not isinstance(other, ReservationMemory):
                raise _studio_error("只能合併 ReservationMemory", MEMORY_INVALID)
            reserved |= other.reserved
            resolved |= other.resolved
            unknown |= set(other.unknown)
        return ReservationMemory(frozenset(reserved), frozenset(resolved), tuple(sorted(unknown)))

    def as_dict(self) -> dict[str, Any]:
        return {
            "reserved": sorted(self.reserved),
            "resolved": [
                {"field": field, "source_ref": source_ref, "value_sha256": digest}
                for field, source_ref, digest in sorted(self.resolved, key=lambda item: (item[0], item[1], item[2] or ""))
            ],
            "unknown": list(self.unknown),
        }


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(character in "0123456789abcdef" for character in value)


def _memory_paths(values: Any, where: str) -> set[str]:
    if isinstance(values, (str, bytes, Mapping)) or not isinstance(values, Iterable):
        raise _studio_error(f"作者保留記憶必須是欄位路徑清單：{where}", MEMORY_INVALID)
    paths: set[str] = set()
    for value in values:
        if not isinstance(value, str) or _parse(value) is None:
            raise _studio_error(f"作者保留記憶含無效的欄位路徑：{where}：{_show(value)}", MEMORY_INVALID)
        paths.add(value)
    return paths


def _resolved_triples(values: Any, where: str) -> set[tuple[str, str, str | None]]:
    if isinstance(values, (str, bytes, Mapping)) or not isinstance(values, Iterable):
        raise _studio_error(f"已記錄的作者決定必須是清單：{where}", MEMORY_INVALID)
    triples: set[tuple[str, str, str | None]] = set()
    for value in values:
        if isinstance(value, Mapping):
            if set(value) != RESOLVED_RECORD_KEYS:
                raise _studio_error(f"已記錄的作者決定須含 field、source_ref、value_sha256：{where}", MEMORY_INVALID)
            item = (value["field"], value["source_ref"], value["value_sha256"])
        elif isinstance(value, (tuple, list)) and len(value) == 3:
            item = (value[0], value[1], value[2])
        else:
            raise _studio_error(f"已記錄的作者決定格式不正確：{where}", MEMORY_INVALID)
        field, source_ref, digest = item
        if not (
            isinstance(field, str) and _parse(field) is not None
            and isinstance(source_ref, str) and source_ref.strip()
            and (digest is None or _is_sha256(digest))
        ):
            raise _studio_error(f"已記錄的作者決定內容不正確：{where}：{_show(field)}", MEMORY_INVALID)
        triples.add((field, source_ref, digest))
    return triples


def memory_from_records(
    records: Mapping[str, Any],
    kind: str,
    current_payload_loader: Callable[[Mapping[str, Any]], Mapping[str, Any] | None],
    *,
    include_current_bytes: bool = False,
) -> ReservationMemory:
    """從帳本紀錄重建保留記憶 M(task, K) 與作者決定 RP(task, K)（SPEC §2.2）。

    records：task-state.json 的 artifacts 對照 {路徑: {"current": 紀錄, "history": [紀錄...]}}；
    跨任務種入（seeding）時只傳入被引用的那一條 {路徑: 容器}，再以 ReservationMemory.union 合併。
    只計入 kind 相符的紀錄（現行與歷史、任何路徑）：有 author_reserved／author_resolved 鍵的紀錄直接採用鍵值；
    兩個鍵都沒有的現行紀錄（舊紀錄或沒有保留內容的紀錄）呼叫 current_payload_loader(紀錄) 取得目前內容，
    以 reserved_fields 與作者決定補入；舊紀錄內容以不正確寫法提及作者保留的內容欄位（malformed_fields，例如
    「作者保留（待定）」）也視同保留，因為無從得知作者原意。include_current_bytes=True 時每一筆現行紀錄都讀目前內容
    （跨任務種入用）。
    current_payload_loader 必須自行核對檔案 sha256 與紀錄相符，不符、缺檔或無法解析時回傳 None
    （該路徑列入 unknown）；本函式不讀檔。紀錄格式不正確拋出 AUTHOR_RESERVED_MEMORY_INVALID，
    loader 拋出非 StudioCoreError 的例外時轉成 AUTHOR_RESERVED_MEMORY_UNREADABLE。
    """
    _require_contract_kind(kind)
    if not isinstance(records, Mapping):
        raise _studio_error("帳本產物紀錄必須是物件", MEMORY_INVALID)
    if not callable(current_payload_loader):
        raise _studio_error("current_payload_loader 必須可呼叫", MEMORY_INVALID)
    reserved: set[str] = set()
    resolved: set[tuple[str, str, str | None]] = set()
    unknown: set[str] = set()
    for path, container in records.items():
        where = _show(path)
        if not isinstance(container, Mapping) or not isinstance(container.get("current"), Mapping):
            raise _studio_error(f"帳本產物紀錄缺少 current：{where}", MEMORY_INVALID)
        history = container.get("history", [])
        if not isinstance(history, list):
            raise _studio_error(f"帳本產物紀錄的 history 必須是陣列：{where}", MEMORY_INVALID)
        for record, is_current in [(item, False) for item in history] + [(container["current"], True)]:
            if not isinstance(record, Mapping):
                raise _studio_error(f"帳本產物紀錄必須是物件：{where}", MEMORY_INVALID)
            if record.get("kind") != kind:
                continue
            keyed = RECORD_RESERVED_KEY in record or RECORD_RESOLVED_KEY in record
            if keyed:
                reserved |= _memory_paths(record.get(RECORD_RESERVED_KEY, []), where)
                resolved |= _resolved_triples(record.get(RECORD_RESOLVED_KEY, []), where)
            if not is_current or (keyed and not include_current_bytes):
                continue
            payload = _load_current(current_payload_loader, record, where)
            if payload is None:
                if not keyed:
                    unknown.add(str(path))
                continue
            computed = record_reservation_keys(kind, payload)
            reserved |= set(computed.get(RECORD_RESERVED_KEY, []))
            resolved |= _resolved_triples(computed.get(RECORD_RESOLVED_KEY, []), where)
            if not keyed:
                # 標記規則之前的舊紀錄（RSV3-06）：「作者保留（待定）」這類寫法可能就是作者的保留，
                # 所以記住它（失敗關閉），不讓它變成可以直接填寫的欄位。
                reserved |= set(malformed_fields(kind, payload))
    return ReservationMemory(frozenset(reserved), frozenset(resolved), tuple(sorted(unknown)))


def _load_current(
    loader: Callable[[Mapping[str, Any]], Mapping[str, Any] | None], record: Mapping[str, Any], where: str,
) -> Mapping[str, Any] | None:
    try:
        payload = loader(record)
    except Exception as exc:
        if isinstance(exc, _core_error_class()):
            raise
        raise _studio_error(
            f"無法讀取已登錄契約以重建作者保留記憶：{where}：{type(exc).__name__}: {exc}", MEMORY_UNREADABLE,
        ) from exc
    if payload is not None and not isinstance(payload, Mapping):
        raise _studio_error(f"current_payload_loader 必須回傳物件或 None：{where}", MEMORY_INVALID)
    return payload


def check_transition(
    kind: str,
    new_payload: Any,
    memory: Iterable[str],
    resolved_pairs: Iterable[Any],
) -> list[tuple[str, str]]:
    """登錄新內容 P 時的作者保留轉移規則第 1–3 條（SPEC §2.2）；回傳 [(code, message)]，空清單表示可登錄。

    memory 是保留記憶 M 的欄位路徑；resolved_pairs 是 RP，每項為 (field, source_ref, value_sha256) 或同名鍵的物件
    （可直接傳 ReservationMemory.reserved／.resolved）。
    1. M 中每個在 P 不再保留的欄位都須出現在 P 的作者決定中 → 否則 AUTHOR_RESERVED_FILLED_WITHOUT_DECISION；
    2. P 的作者決定 (f, s) 若在 RP 中以不同的值雜湊記錄過 → AUTHOR_DECISION_CHANGED；
    3. 作者決定的欄位既不在 P 也不在 M → AUTHOR_RESOLUTION_NOTHING_TO_RESOLVE。
    第 4 條（作者排除來源檢查）由呼叫端處理。呼叫前 P 應已通過契約驗證；格式不正確的作者決定在此忽略。
    生成前檢查也可用 check_transition(kind, 使用中的契約, M, RP) 檢查「已填但沒有作者決定」的欄位。
    內容無法掃描時回傳 [(AUTHOR_RESERVED_SCAN_FAILED, message)]；memory／resolved_pairs 格式不正確時拋出
    AUTHOR_RESERVED_MEMORY_INVALID。
    """
    _root_rule(kind)
    remembered = _memory_paths(memory, "memory")
    recorded = _resolved_triples(resolved_pairs, "resolved_pairs")
    document = _document(kind, new_payload)
    try:
        reserved_now = _findings(kind, new_payload).reserved
    except Exception as exc:  # 掃描失敗比照驗證失敗，拒絕轉移
        return [(SCAN_FAILED, _SCAN_FAILED_MESSAGE.format(error=f"{type(exc).__name__}: {exc}"))]
    entries = _resolution_entries(kind, new_payload)
    decided = {field for field, _source_ref in entries}
    issues: list[tuple[str, str]] = []

    filled = sorted(path for path in remembered if path not in reserved_now and path not in decided)
    if filled:
        issues.append((
            FILLED_WITHOUT_DECISION,
            f"作者保留欄位不能由 AI 自行填入：{'、'.join(filled)}。"
            f"請記錄作者決定（{_resolutions_label(kind)} 的 field 與 source_ref）後再登錄",
        ))

    changed: list[str] = []
    orphaned: list[str] = []
    for field, source_ref in entries:
        current = field_value(document, field)
        digest = value_sha256(current)
        if any(item[0] == field and item[1] == source_ref and item[2] != digest for item in recorded):
            changed.append(field)
        if current is ABSENT and field not in remembered:
            orphaned.append(field)
    if changed:
        issues.append((
            DECISION_CHANGED,
            f"已記錄的作者決定內容被改動：{'、'.join(sorted(set(changed)))}；請以新的作者決定定位（source_ref）登錄",
        ))
    if orphaned:
        issues.append((
            NOTHING_TO_RESOLVE,
            f"作者決定指向的欄位不在此內容中，也不曾標記作者保留，沒有可記錄的決定：{'、'.join(sorted(set(orphaned)))}",
        ))
    return issues


def kind_change_issue(
    previous_record: Mapping[str, Any], new_kind: str, current_payload: Mapping[str, Any] | None,
) -> tuple[str, str] | None:
    """同一路徑改以其他種類登錄時的檢查（SPEC §2.2 Kind change）。

    previous_record 是該路徑的現行紀錄；current_payload 是目前檔案內容以原種類解析的結果（無法解析時傳 None，
    此時改用紀錄上的 author_reserved）。原種類是三種契約之一、種類改變且仍有作者保留欄位時回傳
    (AUTHOR_RESERVED_KIND_CHANGE, message)，否則回傳 None。
    """
    if not isinstance(previous_record, Mapping):
        raise _studio_error("現行紀錄必須是物件", MEMORY_INVALID)
    previous_kind = previous_record.get("kind")
    if not isinstance(previous_kind, str) or previous_kind not in CONTRACT_KINDS or new_kind == previous_kind:
        return None
    if isinstance(current_payload, Mapping):
        reserved = reserved_fields(previous_kind, current_payload)
    else:
        reserved = sorted(_memory_paths(previous_record.get(RECORD_RESERVED_KEY, []), _show(previous_record.get("path"))))
    if not reserved:
        return None
    return (
        KIND_CHANGE,
        f"此檔目前以 {previous_kind} 登錄且仍有作者保留欄位：{'、'.join(reserved)}；不能改以 {_show(new_kind)} 登錄。"
        f"請先記錄作者決定（author_resolutions 的 field 與 source_ref）並以 {previous_kind} 登錄新修訂",
    )


def unresolved_reserved_fields(kind: str, payloads: Iterable[Any]) -> list[str]:
    """完成檢查用（SPEC §3.7c i）：在任一份目前內容中保留、且沒有任何一份目前內容記錄作者決定的欄位。"""
    _require_contract_kind(kind)
    if isinstance(payloads, (str, bytes, Mapping)) or not isinstance(payloads, Iterable):
        raise _studio_error("目前契約內容必須以清單傳入", MEMORY_INVALID)
    reserved: set[str] = set()
    decided: set[str] = set()
    for payload in payloads:
        reserved |= set(reserved_fields(kind, payload))
        decided |= {field for field, _source_ref in _resolution_entries(kind, payload)}
    return sorted(reserved - decided)


def unresolved_config_fields(writing_contract: Any, adoption_reserved: Iterable[str]) -> list[str]:
    """接入時保留的 writingContract 欄位（.studio/adoption.json reserved_config_fields）中，
    目前已不再保留、卻沒有 writingContract.authorResolutions 作者決定的欄位（SPEC §3.7a／§3.7c ii）。
    """
    remembered = _memory_paths(adoption_reserved, "adoption reserved_config_fields")
    reserved_now = set(reserved_config_fields(writing_contract))
    decided = {field for field, _source_ref in _resolution_entries(WRITING_CONTRACT, writing_contract)}
    return sorted(path for path in remembered if path not in reserved_now and path not in decided)

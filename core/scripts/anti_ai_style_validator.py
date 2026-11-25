#!/usr/bin/env python3
"""Contract-neutral prose signal auditor.

Historical class/module names are kept for compatibility.  Findings are
heuristics, not an AI detector and not a universal quality gate.  They become
blocking only when a trusted host verifies a task/project contract binding.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Callable, Mapping


FORMULAIC_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("formulaic.omniscient-transition", re.compile(r"然而(?:他|她|它|眾人)?不(?:曾|知|知道)的是"), "可能造成視角跳脫；需依專案 POV contract 判斷"),
    ("formulaic.summary-judgment", re.compile(r"這(?:場戰鬥|一幕|一次)?無疑(?:是|宣告了)"), "抽象總結訊號；不一定是問題"),
    ("formulaic.discourse-marker", re.compile(r"不得不(?:承認|說)|從某種意義上(?:來說|而言)|值得一提的是"), "說明性轉折訊號；依敘事聲音判斷"),
    ("formulaic.frozen-air", re.compile(r"空氣彷彿在這一刻凝固(?:了)?"), "高頻慣用表達訊號"),
    ("formulaic.mouth-curve", re.compile(r"嘴角(?:微微)?勾起(?:了?一[抹絲個]|了一抹)?(?:冷笑|微笑|弧度|玩味)"), "高頻表情慣用語訊號"),
    ("formulaic.gasp", re.compile(r"倒吸(?:了?一口)?(?:涼氣|冷氣)"), "高頻群體反應訊號"),
    ("formulaic.pupil", re.compile(r"瞳孔(?:猛地|驟然)?(?:收縮|一縮)"), "高頻生理反應訊號"),
]


NARRATIVE_REVIEW_AXES: tuple[dict[str, str], ...] = (
    {
        "rule_id": "structure.theme-interpretation",
        "layer": "architecture",
        "question_zh_tw": "敘事者或關鍵對話是否替讀者收束成唯一解讀，並因此削弱事件本身的作用？",
        "evidence_hint_zh_tw": "檢查結尾、轉折後評論與角色辯論；必須引用短句並說明功能損失。",
    },
    {
        "rule_id": "structure.causal-neatness",
        "layer": "architecture",
        "question_zh_tw": "情節是否形成過度整齊的單線因果與全數回收，且這與核准大綱或類型需求不符？",
        "evidence_hint_zh_tw": "列出事件鏈與未被允許鬆動的依賴；不能只因故事完整就判定有問題。",
    },
    {
        "rule_id": "structure.resolution-default",
        "layer": "architecture",
        "question_zh_tw": "結局是否同時依賴主角選擇、成長理解與內在接受，並把所有帳目收得過滿？",
        "evidence_hint_zh_tw": "對照故事契約的結尾效果；開放、完整或災難性結局本身都不是缺陷。",
    },
    {
        "rule_id": "structure.revelation-timing",
        "layer": "architecture",
        "question_zh_tw": "關鍵背景與揭露是否在故事尚未運作前集中交代，或違反已核准的資訊邊界？",
        "evidence_hint_zh_tw": "對照 approved outline、story contract 與實際揭露位置，不預設倒敘一定較好。",
    },
    {
        "rule_id": "performance.emotion-mode",
        "layer": "architecture",
        "question_zh_tw": "強情緒是否反覆只靠同一種身體感受、環境映照或抽象標籤呈現？",
        "evidence_hint_zh_tw": "跨多個情緒節點分類呈現方式；單一身體反應或感官描寫不是問題。",
    },
    {
        "rule_id": "character.network-shape",
        "layer": "architecture",
        "question_zh_tw": "角色關係是否無功能地全部互連或一致友善，因而削弱衝突、資訊差或社會層次？",
        "evidence_hint_zh_tw": "僅在角色數量足夠時檢查互動圖；小型或封閉場景可標記 n/a。",
    },
    {
        "rule_id": "discourse.qud-sequence",
        "layer": "discourse",
        "question_zh_tw": "逐段隱含問題是否只按簡報、解釋、後果、反思的行政順序前進？",
        "evidence_hint_zh_tw": "為相關段落各寫一個隱含問題；工具提供段首證據，但不會自動推論問題類型。",
    },
    {
        "rule_id": "discourse.middle-function",
        "layer": "discourse",
        "question_zh_tw": "中段是否只執行開頭已能預測的結果，缺少新的驗證、比較、阻力或狀態變化？",
        "evidence_hint_zh_tw": "使用三等分證據窗與段落質地資料；長度均勻本身不構成缺陷。",
    },
    {
        "rule_id": "style.project-fit",
        "layer": "prose",
        "question_zh_tw": "字句是否在當前作品聲音與文風契約中造成模板感、重複解釋或語域錯位？",
        "evidence_hint_zh_tw": "以已接受正文與 style contract 為準，不使用跨作品禁詞表。",
    },
)


@dataclass(frozen=True)
class AuditPolicy:
    """Diagnostic settings which carry no blocking authority by themselves."""

    blocking_rules: frozenset[str] = field(default_factory=frozenset)
    paragraph_cv_min: float | None = None
    dialogue_ratio_min: float | None = None
    dialogue_ratio_max: float | None = None
    disabled_rules: frozenset[str] = field(default_factory=frozenset)
    scan_quoted_material: bool = False

    @staticmethod
    def _finite_number(
        value: Any,
        *,
        minimum: float | None = None,
        maximum: float | None = None,
    ) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            number = float(value)
        except (OverflowError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        if minimum is not None and number < minimum:
            return None
        if maximum is not None and number > maximum:
            return None
        return number

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> "AuditPolicy":
        if not isinstance(value, dict):
            return cls()
        raw_rules = value.get("blocking_rules", [])
        rules = (
            frozenset(x for x in raw_rules if isinstance(x, str))
            if isinstance(raw_rules, list)
            else frozenset()
        )
        raw_disabled = value.get("disabled_rules", [])
        disabled = (
            frozenset(x for x in raw_disabled if isinstance(x, str))
            if isinstance(raw_disabled, list)
            else frozenset()
        )
        paragraph_cv_min = cls._finite_number(
            value.get("paragraph_cv_min"), minimum=0.0
        )
        dialogue_ratio_min = cls._finite_number(
            value.get("dialogue_ratio_min"), minimum=0.0, maximum=1.0
        )
        dialogue_ratio_max = cls._finite_number(
            value.get("dialogue_ratio_max"), minimum=0.0, maximum=1.0
        )
        if (
            dialogue_ratio_min is not None
            and dialogue_ratio_max is not None
            and dialogue_ratio_min > dialogue_ratio_max
        ):
            dialogue_ratio_min = None
            dialogue_ratio_max = None
        return cls(
            blocking_rules=rules,
            paragraph_cv_min=paragraph_cv_min,
            dialogue_ratio_min=dialogue_ratio_min,
            dialogue_ratio_max=dialogue_ratio_max,
            disabled_rules=disabled,
            scan_quoted_material=value.get("scan_quoted_material") is True,
        )

    def normalized(self) -> "AuditPolicy":
        """Return the bounded representation used for auditing and binding."""

        return self.from_dict(
            {
                "blocking_rules": sorted(
                    item for item in self.blocking_rules if isinstance(item, str)
                ),
                "paragraph_cv_min": self.paragraph_cv_min,
                "dialogue_ratio_min": self.dialogue_ratio_min,
                "dialogue_ratio_max": self.dialogue_ratio_max,
                "disabled_rules": sorted(
                    item for item in self.disabled_rules if isinstance(item, str)
                ),
                "scan_quoted_material": self.scan_quoted_material,
            }
        )

    def canonical_payload(self) -> dict[str, Any]:
        """Return stable policy bytes for an independently verified binding."""

        policy = self.normalized()
        return {
            "blocking_rules": sorted(policy.blocking_rules),
            "paragraph_cv_min": policy.paragraph_cv_min,
            "dialogue_ratio_min": policy.dialogue_ratio_min,
            "dialogue_ratio_max": policy.dialogue_ratio_max,
            "disabled_rules": sorted(policy.disabled_rules),
            "scan_quoted_material": policy.scan_quoted_material,
        }


HostPolicyVerifier = Callable[[dict[str, Any]], Mapping[str, Any] | None]
_VERIFIED_POLICY_FACTORY_TOKEN = object()


@dataclass(frozen=True, init=False)
class VerifiedContractPolicy:
    """Opaque policy capability issued only after a host-side verification call.

    The policy document never contains a trusted/verified flag.  Instead, the
    host receives a digest-bound request and must independently authorize that
    exact project, task, contract revision and policy digest.  The standalone
    CLI intentionally has no route for creating this capability.
    """

    policy: AuditPolicy
    project_id: str
    task_id: str
    contract_revision: str
    contract_sha256: str
    policy_sha256: str
    verifier_id: str

    def __init__(
        self,
        *,
        policy: AuditPolicy,
        project_id: str,
        task_id: str,
        contract_revision: str,
        contract_sha256: str,
        policy_sha256: str,
        verifier_id: str,
        _factory_token: object,
    ) -> None:
        if _factory_token is not _VERIFIED_POLICY_FACTORY_TOKEN:
            raise TypeError(
                "VerifiedContractPolicy must be created through bind_with_trusted_host()"
            )
        for name, value in {
            "project_id": project_id,
            "task_id": task_id,
            "contract_revision": contract_revision,
            "verifier_id": verifier_id,
        }.items():
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        if not isinstance(contract_sha256, str) or not re.fullmatch(
            r"[0-9a-fA-F]{64}", contract_sha256
        ):
            raise ValueError("contract_sha256 must be a 64-character hexadecimal digest")
        if not isinstance(policy_sha256, str) or not re.fullmatch(
            r"[0-9a-f]{64}", policy_sha256
        ):
            raise ValueError("policy_sha256 must be a lowercase SHA-256 digest")
        object.__setattr__(self, "policy", policy)
        object.__setattr__(self, "project_id", project_id.strip())
        object.__setattr__(self, "task_id", task_id.strip())
        object.__setattr__(self, "contract_revision", contract_revision.strip())
        object.__setattr__(self, "contract_sha256", contract_sha256.lower())
        object.__setattr__(self, "policy_sha256", policy_sha256)
        object.__setattr__(self, "verifier_id", verifier_id.strip())

    @classmethod
    def bind_with_trusted_host(
        cls,
        policy: AuditPolicy,
        *,
        project_id: str,
        task_id: str,
        contract_revision: str,
        contract_sha256: str,
        host_verifier: HostPolicyVerifier,
    ) -> "VerifiedContractPolicy":
        """Bind a policy to independently trusted contract-ledger evidence.

        ``contract_sha256`` and the expected identifiers must come from the
        trusted host/ledger, not from the policy JSON.  ``host_verifier`` is an
        out-of-band programmatic capability and is never accepted by the CLI.
        """

        if not callable(host_verifier):
            raise TypeError("host_verifier must be callable")
        normalized = policy.normalized()
        canonical = json.dumps(
            normalized.canonical_payload(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        policy_sha256 = hashlib.sha256(canonical).hexdigest()
        request = {
            "schema_version": 1,
            "binding_kind": "narrative-diagnostic-policy",
            "project_id": project_id,
            "task_id": task_id,
            "contract_revision": contract_revision,
            "contract_sha256": contract_sha256,
            "policy_sha256": policy_sha256,
        }
        try:
            verification = host_verifier(dict(request))
        except Exception as exc:
            raise ValueError("trusted host policy verification failed") from exc
        if not isinstance(verification, Mapping):
            raise ValueError("trusted host policy verifier returned no decision")
        if verification.get("decision") != "ALLOW_VERIFIED_CONTRACT_POLICY":
            raise ValueError("trusted host did not authorize this contract policy binding")
        verifier_id = verification.get("verifier_id")
        if not isinstance(verifier_id, str) or not verifier_id.strip():
            raise ValueError("trusted host decision must identify verifier_id")
        return cls(
            policy=normalized,
            project_id=project_id,
            task_id=task_id,
            contract_revision=contract_revision,
            contract_sha256=contract_sha256,
            policy_sha256=policy_sha256,
            verifier_id=verifier_id,
            _factory_token=_VERIFIED_POLICY_FACTORY_TOKEN,
        )

    def report(self) -> dict[str, Any]:
        return {
            "status": "VERIFIED_CONTRACT_POLICY",
            "source": "TRUSTED_HOST_VERIFIER",
            "project_id": self.project_id,
            "task_id": self.task_id,
            "contract_revision": self.contract_revision,
            "contract_sha256": self.contract_sha256,
            "policy_sha256": self.policy_sha256,
            "verifier_id": self.verifier_id,
        }


class AntiAIStyleValidator:
    """Backward-compatible API for deterministic prose signals."""

    def __init__(
        self,
        text: str,
        chapter_title: str = "",
        policy: AuditPolicy | None = None,
        *,
        _verified_contract_policy: VerifiedContractPolicy | None = None,
    ):
        if policy is not None and _verified_contract_policy is not None:
            raise ValueError("provide either policy or _verified_contract_policy, not both")
        self.raw_text = text
        self.chapter_title = chapter_title
        self.lines = text.splitlines()
        (
            self.paragraph_records,
            self.paragraph_segmentation_mode,
        ) = self._build_paragraph_records(self.lines)
        # Preserve the historical pacing input while the new structural packet
        # uses prose-only records with explicit line locations.
        self.paragraphs = [line.strip() for line in self.lines if line.strip()]
        self._unverified_policy_supplied = policy is not None
        self._verified_contract_policy = _verified_contract_policy
        self.policy = (
            _verified_contract_policy.policy
            if _verified_contract_policy is not None
            else (policy or AuditPolicy()).normalized()
        )

    @classmethod
    def from_verified_contract(
        cls,
        text: str,
        *,
        policy: AuditPolicy,
        project_id: str,
        task_id: str,
        contract_revision: str,
        contract_sha256: str,
        host_verifier: HostPolicyVerifier,
        chapter_title: str = "",
    ) -> "AntiAIStyleValidator":
        """Create a blocking-capable audit after trusted host verification."""

        binding = VerifiedContractPolicy.bind_with_trusted_host(
            policy,
            project_id=project_id,
            task_id=task_id,
            contract_revision=contract_revision,
            contract_sha256=contract_sha256,
            host_verifier=host_verifier,
        )
        return cls(
            text,
            chapter_title,
            _verified_contract_policy=binding,
        )

    @property
    def _blocking_policy_active(self) -> bool:
        return self._verified_contract_policy is not None

    def _policy_binding_report(self) -> dict[str, Any]:
        if self._verified_contract_policy is not None:
            return self._verified_contract_policy.report()
        if self._unverified_policy_supplied:
            return {
                "status": "UNVERIFIED_POLICY_ADVISORY",
                "source": "DIRECT_OR_STANDALONE_CLI_INPUT",
            }
        return {
            "status": "NO_POLICY_ADVISORY",
            "source": "DEFAULT_DIAGNOSTIC_PROFILE",
        }

    @staticmethod
    def _is_prose_line(text: str) -> bool:
        stripped = text.strip()
        return bool(stripped) and not re.fullmatch(r"#{1,6}\s+.*|[-*_]{3,}", stripped)

    @classmethod
    def _build_paragraph_records(cls, lines: list[str]) -> tuple[list[dict[str, Any]], str]:
        nonempty_indices = [index for index, line in enumerate(lines) if cls._is_prose_line(line)]
        if not nonempty_indices:
            return [], "none"
        raw_records = [
            {"line_start": index + 1, "line_end": index + 1, "text": lines[index].strip()}
            for index in nonempty_indices
        ]
        mode = "non-empty-lines"

        return [
            {
                "paragraph_number": number,
                "line_number": record["line_start"],
                **record,
            }
            for number, record in enumerate(raw_records, start=1)
        ], mode

    @staticmethod
    def _quoted_ranges(text: str) -> list[tuple[int, int]]:
        ranges: list[tuple[int, int]] = []
        for opening, closing in (("「", "」"), ("『", "』"), ("“", "”"), ('"', '"')):
            cursor = 0
            while cursor < len(text):
                start = text.find(opening, cursor)
                if start < 0:
                    break
                end = text.find(closing, start + len(opening))
                if end < 0:
                    break
                ranges.append((start, end + len(closing)))
                cursor = end + len(closing)
        return sorted(set(ranges))

    @staticmethod
    def _quoted_ranges_by_line(lines: list[str]) -> list[list[tuple[int, int]]]:
        """Return quote spans while carrying an unmatched opener across lines."""

        quote_pairs = {"「": "」", "『": "』", "“": "”", '"': '"'}
        active_closer: str | None = None
        ranges_by_line: list[list[tuple[int, int]]] = []
        for raw_line in lines:
            text = raw_line.strip()
            ranges: list[tuple[int, int]] = []
            range_start: int | None = 0 if active_closer is not None else None
            for index, character in enumerate(text):
                if active_closer is not None:
                    if character == active_closer:
                        ranges.append((range_start or 0, index + 1))
                        active_closer = None
                        range_start = None
                    continue
                closer = quote_pairs.get(character)
                if closer is not None:
                    active_closer = closer
                    range_start = index
            if active_closer is not None and range_start is not None:
                ranges.append((range_start, len(text)))
            ranges_by_line.append(ranges)
        return ranges_by_line

    @staticmethod
    def _inside_range(start: int, end: int, ranges: list[tuple[int, int]]) -> bool:
        return any(start >= range_start and end <= range_end for range_start, range_end in ranges)

    @staticmethod
    def _excerpt(text: str, limit: int = 80) -> str:
        compact = re.sub(r"\s+", " ", text).strip()
        return compact if len(compact) <= limit else compact[: max(1, limit - 1)] + "…"

    @classmethod
    def _lead_sentence(cls, text: str, limit: int = 80) -> str:
        sentence = re.split(r"(?<=[。！？!?；;])", text, maxsplit=1)[0]
        return cls._excerpt(sentence, limit)

    @staticmethod
    def _coefficient_of_variation(values: list[int]) -> float | None:
        if not values:
            return None
        mean = sum(values) / len(values)
        if not mean:
            return 0.0
        variance = sum((value - mean) ** 2 for value in values) / len(values)
        return round(math.sqrt(variance) / mean, 4)

    @staticmethod
    def _section_name(index: int, count: int) -> str:
        if count < 3:
            return "whole"
        if index < math.ceil(count / 3):
            return "opening"
        if index < math.ceil(2 * count / 3):
            return "middle"
        return "ending"

    @staticmethod
    def _sample_indices(count: int, limit: int) -> list[int]:
        if count <= 0 or limit <= 0:
            return []
        if count <= limit:
            return list(range(count))
        if limit == 1:
            return [0]
        return sorted({round(index * (count - 1) / (limit - 1)) for index in range(limit)})

    def audit_abstract_telling_and_cliches(self) -> list[dict[str, Any]]:
        findings: list[dict[str, Any]] = []
        quoted_ranges_by_line = self._quoted_ranges_by_line(self.lines)
        for line_idx, (line, quoted_ranges) in enumerate(
            zip(self.lines, quoted_ranges_by_line), start=1
        ):
            cleaned = line.strip()
            if not cleaned:
                continue
            for rule_id, pattern, advice in FORMULAIC_PATTERNS:
                if rule_id in self.policy.disabled_rules:
                    continue
                for match in pattern.finditer(cleaned):
                    if (
                        not self.policy.scan_quoted_material
                        and self._inside_range(match.start(), match.end(), quoted_ranges)
                    ):
                        continue
                    start = match.start()
                    snippet = cleaned[max(0, start - 15): min(len(cleaned), match.end() + 15)]
                    findings.append({
                        "rule_id": rule_id,
                        "line_number": line_idx,
                        "matched_term": match.group(0),
                        "snippet": f"...{snippet}...",
                        "advice": advice,
                        "severity": (
                            "BLOCKING"
                            if self._blocking_policy_active
                            and rule_id in self.policy.blocking_rules
                            else "ADVISORY"
                        ),
                    })
        return findings

    def audit_structural_discourse(
        self,
        *,
        max_paragraph_leads: int = 24,
        excerpt_chars: int = 80,
    ) -> dict[str, Any]:
        """Build bounded evidence for human editorial review; never infer authorship."""

        records = self.paragraph_records
        count = len(records)
        lead_limit = min(max(max_paragraph_leads, 0), 24)
        excerpt_limit = min(max(excerpt_chars, 1), 80)
        status = "REVIEW_REQUIRED" if count >= 3 else "NOT_APPLICABLE"
        sampled_indices = self._sample_indices(count, lead_limit)
        outline_leads = [
            {
                "paragraph_number": records[index]["paragraph_number"],
                "line_number": records[index]["line_start"],
                "line_start": records[index]["line_start"],
                "line_end": records[index]["line_end"],
                "section": self._section_name(index, count),
                "quote": self._lead_sentence(records[index]["text"], excerpt_limit),
            }
            for index in sampled_indices
        ]

        section_texture: dict[str, Any] = {}
        texture_applicable = count >= 9
        for section in ("opening", "middle", "ending"):
            section_records = [
                record
                for index, record in enumerate(records)
                if self._section_name(index, count) == section
            ]
            section_reference_records = [
                section_records[index]
                for index in self._sample_indices(len(section_records), 8)
            ]
            if not section_records or not texture_applicable:
                section_texture[section] = {
                    "status": "NOT_APPLICABLE",
                    "paragraph_count": len(section_records),
                    "line_numbers": [
                        record["line_start"] for record in section_reference_records
                    ],
                    "line_ranges": [
                        {"line_start": record["line_start"], "line_end": record["line_end"]}
                        for record in section_reference_records
                    ],
                    "line_references_truncated": (
                        len(section_reference_records) < len(section_records)
                    ),
                    "reason_code": "REQUIRES_AT_LEAST_9_PARAGRAPHS",
                    "observed_sample": count,
                    "required_sample": 9,
                }
                continue
            lengths = [len(record["text"]) for record in section_records]
            dialogue_paragraphs = sum(
                bool(re.search(r"[「『\"“].+[」』\"”]", record["text"]))
                for record in section_records
            )
            section_texture[section] = {
                "status": "OBSERVED",
                "paragraph_count": len(section_records),
                "line_numbers": [
                    record["line_start"] for record in section_reference_records
                ],
                "line_ranges": [
                    {"line_start": record["line_start"], "line_end": record["line_end"]}
                    for record in section_reference_records
                ],
                "line_references_truncated": (
                    len(section_reference_records) < len(section_records)
                ),
                "mean_paragraph_characters": round(sum(lengths) / len(lengths), 2),
                "paragraph_length_cv": self._coefficient_of_variation(lengths),
                "dialogue_paragraph_ratio": round(dialogue_paragraphs / len(section_records), 4),
            }

        quotation_positions = {"whole_paragraph": 0, "paragraph_end": 0, "embedded": 0}
        quotation_examples: list[dict[str, Any]] = []
        quote_pattern = re.compile(r"「[^」]*」|『[^』]*』|“[^”]*”|\"[^\"]*\"")
        trailing_pattern = re.compile(r"^[\s。！？!?；;，,、]*$")
        for record in records:
            text = record["text"]
            for match in quote_pattern.finditer(text):
                if match.start() == 0 and match.end() == len(text):
                    position = "whole_paragraph"
                elif trailing_pattern.fullmatch(text[match.end():]):
                    position = "paragraph_end"
                else:
                    position = "embedded"
                quotation_positions[position] += 1
                if len(quotation_examples) < 8:
                    quotation_examples.append(
                        {
                            "line_number": record["line_number"],
                            "line_start": record["line_number"],
                            "line_end": record["line_end"],
                            "position": position,
                            "quote": self._excerpt(match.group(0), excerpt_limit),
                            "quote_truncated": len(match.group(0)) > excerpt_limit,
                        }
                    )

        ending_lines = {
            record["line_number"] for record in records[-min(3, count):]
        }
        ending_formulaic_signals = [
            {
                "rule_id": "discourse.ending.formulaic-match",
                "source_rule_id": finding["rule_id"],
                "assessment": "OBSERVED",
                "layer": "discourse",
                "observation": finding["advice"],
                "evidence": [
                    {
                        "line_start": finding["line_number"],
                        "line_end": finding["line_number"],
                        "quote": self._excerpt(finding["snippet"], excerpt_limit),
                        "quote_truncated": len(finding["snippet"]) > excerpt_limit,
                    }
                ],
                "interpretation_limits": [
                    "單一命中不代表作者身分或品質問題。",
                    "只有造成當前文本功能損失且契約採用時才可升級嚴重度。",
                ],
                "severity": "ADVISORY",
                "source_policy_severity": finding["severity"],
            }
            for finding in self.audit_abstract_telling_and_cliches()
            if finding["line_number"] in ending_lines
            and finding["rule_id"] in {
                "formulaic.summary-judgment",
                "formulaic.discourse-marker",
            }
        ][:12]

        review_axes = [
            {
                **axis,
                "status": "REVIEW_REQUIRED" if count >= 3 else "NOT_APPLICABLE",
                "evidence_required": True,
                "automatic_judgment": False,
                "default_blocking": False,
            }
            for axis in NARRATIVE_REVIEW_AXES
        ]

        quote_count = sum(quotation_positions.values())
        not_applicable: list[dict[str, Any]] = []
        if not texture_applicable:
            not_applicable.append(
                {
                    "rule_id": "discourse.section-texture",
                    "assessment": "NOT_APPLICABLE",
                    "reason_code": "INSUFFICIENT_PARAGRAPHS",
                    "observed_sample": count,
                    "required_sample": 9,
                }
            )
        if quote_count < 8:
            not_applicable.append(
                {
                    "rule_id": "discourse.quote-position",
                    "assessment": "NOT_APPLICABLE",
                    "reason_code": "INSUFFICIENT_QUOTATIONS",
                    "observed_sample": quote_count,
                    "required_sample": 8,
                }
            )

        return {
            "authority": "ADVISORY",
            "diagnostic_mode": "EVIDENCE_PACKET_NOT_AUTHORSHIP_DETECTION",
            "status": status,
            "input_sha256": hashlib.sha256(self.raw_text.encode("utf-8")).hexdigest(),
            "predictive_claim": False,
            "aggregate_score": None,
            "revision_threshold": None,
            "segmentation_mode": self.paragraph_segmentation_mode,
            "paragraph_count": count,
            "outline_leads": outline_leads,
            "section_texture": section_texture,
            "quotation_position_observation": {
                "status": "OBSERVED" if quote_count >= 8 else "NOT_APPLICABLE",
                "counts": quotation_positions,
                "examples": quotation_examples,
                "automatic_judgment": False,
            },
            "ending_formulaic_signals": ending_formulaic_signals,
            "observed_signal_count": len(ending_formulaic_signals),
            "not_applicable": not_applicable,
            "review_axes": review_axes,
            "evidence_contract": {
                "semantic_findings_require_short_quote": True,
                "automatic_semantic_judgment": False,
                "not_applicable_increases_advisory_count": False,
                "quoted_material_scanned": self.policy.scan_quoted_material,
            },
            "excerpt_policy": {
                "max_characters_per_excerpt": excerpt_limit,
                "max_paragraph_leads": lead_limit,
                "max_section_line_references": 8,
                "max_quotation_examples": 8,
                "max_ending_formulaic_signals": 12,
                "persisted_by_tool": False,
                "warning_zh_tw": "輸出可能包含短引文證據；呼叫端不得把私人正文或完整診斷輸出提交到 Agent 倉庫。",
            },
        }

    def calculate_pacing_and_variance(self) -> dict[str, Any]:
        if not self.paragraphs:
            return {
                "paragraph_count": 0,
                "mean_paragraph_length": 0.0,
                "std_deviation": 0.0,
                "coefficient_of_variation": 0.0,
                "dialogue_ratio": 0.0,
                "pacing_evaluation": "INSUFFICIENT_SAMPLE",
                "signals": [],
            }
        lengths = [len(p) for p in self.paragraphs]
        mean_len = sum(lengths) / len(lengths)
        variance = sum((x - mean_len) ** 2 for x in lengths) / len(lengths)
        cv = math.sqrt(variance) / mean_len if mean_len else 0.0
        # Keep the schema-2.2 policy metric byte-for-byte compatible: only a
        # paragraph consisting entirely of quoted speech counts as dialogue.
        dialogue_pattern = re.compile(r"^[「『\"“].*[」』\"”]$")
        ratio = sum(1 for p in self.paragraphs if dialogue_pattern.match(p)) / len(self.paragraphs)
        signals: list[dict[str, Any]] = []

        paragraph_cv_rule = "pacing.paragraph-cv-min"
        paragraph_cv_min = AuditPolicy._finite_number(
            self.policy.paragraph_cv_min, minimum=0.0
        )
        if (
            paragraph_cv_rule not in self.policy.disabled_rules
            and paragraph_cv_min is not None
            and len(lengths) >= 10
            and cv < paragraph_cv_min
        ):
            signals.append(
                {
                    "rule_id": paragraph_cv_rule,
                    "severity": "BLOCKING" if self._blocking_policy_active else "ADVISORY",
                    "threshold": paragraph_cv_min,
                }
            )
        elif (
            "pacing.uniform-paragraph-length" not in self.policy.disabled_rules
            and len(lengths) >= 10
            and cv < 0.30
        ):
            signals.append(
                {
                    "rule_id": "pacing.uniform-paragraph-length",
                    "severity": "ADVISORY",
                    "reference_threshold": 0.30,
                }
            )

        dialogue_ratio_min = AuditPolicy._finite_number(
            self.policy.dialogue_ratio_min, minimum=0.0, maximum=1.0
        )
        dialogue_ratio_max = AuditPolicy._finite_number(
            self.policy.dialogue_ratio_max, minimum=0.0, maximum=1.0
        )
        if (
            dialogue_ratio_min is not None
            and dialogue_ratio_max is not None
            and dialogue_ratio_min > dialogue_ratio_max
        ):
            dialogue_ratio_min = None
            dialogue_ratio_max = None
        if (
            "pacing.dialogue-ratio-min" not in self.policy.disabled_rules
            and dialogue_ratio_min is not None
            and ratio < dialogue_ratio_min
        ):
            signals.append(
                {
                    "rule_id": "pacing.dialogue-ratio-min",
                    "severity": "BLOCKING" if self._blocking_policy_active else "ADVISORY",
                    "threshold": dialogue_ratio_min,
                }
            )
        if (
            "pacing.dialogue-ratio-max" not in self.policy.disabled_rules
            and dialogue_ratio_max is not None
            and ratio > dialogue_ratio_max
        ):
            signals.append(
                {
                    "rule_id": "pacing.dialogue-ratio-max",
                    "severity": "BLOCKING" if self._blocking_policy_active else "ADVISORY",
                    "threshold": dialogue_ratio_max,
                }
            )

        return {
            "paragraph_count": len(lengths),
            "mean_paragraph_length": round(mean_len, 2),
            "std_deviation": round(math.sqrt(variance), 2),
            "coefficient_of_variation": round(cv, 4),
            "dialogue_ratio": round(ratio, 4),
            "pacing_evaluation": "NEEDS_PACING_VARIANCE_TUNING" if signals else "PASS",
            "signals": signals,
            "warnings": [signal["rule_id"] for signal in signals],
        }

    def speaker_removal_test(self) -> dict[str, Any]:
        quote_pattern = re.compile(r"[「『\"“]([^」』\"”]{2,100})[」』\"”]")
        dialogues = [m.group(1).strip() for line in self.lines for m in quote_pattern.finditer(line)]
        if len(dialogues) < 3:
            return {"dialogue_count": len(dialogues), "status": "INSUFFICIENT_SAMPLE", "warnings": []}
        average = sum(map(len, dialogues)) / len(dialogues)
        uniform_ratio = sum(1 for d in dialogues if abs(len(d) - average) <= 2) / len(dialogues)
        warnings: list[str] = []
        if (
            "dialogue.uniform-length-signal" not in self.policy.disabled_rules
            and len(dialogues) >= 8
            and uniform_ratio > 0.60
        ):
            warnings.append("dialogue.uniform-length-signal")
        return {
            "dialogue_count": len(dialogues),
            "average_dialogue_length": round(average, 2),
            "uniform_length_ratio": round(uniform_ratio, 4),
            "status": "SIGNALS_FOUND" if warnings else "CLEAR",
            "warnings": warnings,
            "note": "This does not identify speakers and is not a voice-distinctiveness classifier.",
        }

    def run_comprehensive_audit(self) -> dict[str, Any]:
        formulaic = self.audit_abstract_telling_and_cliches()
        pacing = self.calculate_pacing_and_variance()
        dialogue = self.speaker_removal_test()
        structural_discourse = self.audit_structural_discourse()
        blocking = [f for f in formulaic if f["severity"] == "BLOCKING"] + [
            s for s in pacing.get("signals", []) if s.get("severity") == "BLOCKING"
        ]
        advisory_count = sum(f["severity"] == "ADVISORY" for f in formulaic) + sum(
            s.get("severity") == "ADVISORY" for s in pacing.get("signals", [])
        ) + len(dialogue.get("warnings", []))
        return {
            "schema_version": "2.2.0",
            "diagnostic_profile_version": "narrative-naturalness-evidence-packet-v1",
            "chapter_title": self.chapter_title,
            "detector_claim": "HEURISTIC_PROSE_SIGNALS_NOT_AI_DETECTION",
            "policy_binding": self._policy_binding_report(),
            "overall_status": "BLOCKED_BY_VERIFIED_CONTRACT" if blocking else "ADVISORY_ONLY",
            "blocking_count": len(blocking),
            "advisory_count": advisory_count,
            "formulaic_signals": {"count": len(formulaic), "findings": formulaic},
            # compatibility key
            "abstract_telling_and_cliches": {"count": len(formulaic), "findings": formulaic},
            "pacing_and_variance": pacing,
            "speaker_removal_test": dialogue,
            "structural_discourse": structural_discourse,
            "craft_health_score": None,
            "score_is_predictive": False,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Contract-neutral prose signal auditor")
    parser.add_argument("file_path", type=Path)
    parser.add_argument(
        "--policy",
        type=Path,
        help="Standalone diagnostic settings JSON; CLI input is advisory and cannot authorize blocking",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not args.file_path.exists():
        print(f"Error: File not found: {args.file_path}", file=sys.stderr)
        return 1
    policy = AuditPolicy()
    if args.policy:
        try:
            policy = AuditPolicy.from_dict(json.loads(args.policy.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Error reading policy: {exc}", file=sys.stderr)
            return 1
    result = AntiAIStyleValidator(
        args.file_path.read_text(encoding="utf-8"), args.file_path.stem, policy
    ).run_comprehensive_audit()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Status: {result['overall_status']}")
        print(f"Advisories: {result['advisory_count']} | Blocking: {result['blocking_count']}")
    return 1 if result["blocking_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

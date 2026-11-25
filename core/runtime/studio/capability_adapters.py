#!/usr/bin/env python3
"""Provider-neutral, optional capability-adapter boundary for Novel Studio V2.9.

The core has no plugin imports. Hosts may bind replaceable adapters at runtime.
All bindings are non-authoritative, private-manuscript payloads are rejected, and
writes require a host-attested grant that cannot be supplied by the request.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any, Callable, Mapping, Protocol


ADAPTER_POLICY_VERSION = "1.1.0"
PAYLOAD_CONTRACT_VERSION = "1.0.0"
OPTIONAL_UNAVAILABLE = "OPTIONAL_UNAVAILABLE"
CAPABILITY_CATALOG: dict[str, dict[str, Any]] = {
    "source-control": {
        "allowed_actions": frozenset({"read", "write"}),
        "purpose_zh_tw": "讀取或在明確授權後更新技能來源與審查分支。",
    },
    "drive-source-index": {
        "allowed_actions": frozenset({"read"}),
        "purpose_zh_tw": "讀取外部來源索引與定位；原始來源仍留在其唯一權威位置。",
    },
    "evidence-research": {
        "allowed_actions": frozenset({"read"}),
        "purpose_zh_tw": "按需查找科學、心理、歷史或其他外部證據。",
    },
    "quantitative-reasoning": {
        "allowed_actions": frozenset({"read"}),
        "purpose_zh_tw": "核對數學、物理、距離、時間或機率。",
    },
    "project-tracking": {
        "allowed_actions": frozenset({"read", "write"}),
        "purpose_zh_tw": "同步人類看板；不得取代任務狀態帳本。",
    },
    "visual-assets": {
        "allowed_actions": frozenset({"read", "write"}),
        "purpose_zh_tw": "製作封面或宣傳視覺候選；不得改變小說權威。",
    },
}
CAPABILITY_IDS = frozenset(CAPABILITY_CATALOG)
SAFE_AUTHORITIES = frozenset({"candidate-support", "external-source-only", "presentation-only"})
PRIVATE_CONTENT_KEYS = frozenset(
    {
        "body",
        "content",
        "raw_text",
        "raw_content",
        "full_text",
        "novel_text",
        "chapter_text",
        "draft_text",
        "manuscript",
        "prose",
        "accepted_prose",
        "text",
    }
)
SELF_ASSERTED_AUTH_KEYS = frozenset({"authorized", "authorization", "permission", "grant", "user_approved"})
ADAPTER_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
MAX_STRING_LENGTH = 4096
MAX_CONTAINER_ITEMS = 256


@dataclass(frozen=True)
class PayloadFieldPolicy:
    """One explicitly permitted metadata field in an adapter request."""

    kind: str
    max_length: int | None = None
    max_items: int | None = None
    item_max_length: int | None = None
    minimum: int | None = None
    maximum: int | None = None
    choices: frozenset[str] = frozenset()
    pattern: re.Pattern[str] | None = None


@dataclass(frozen=True)
class PayloadContract:
    """Closed request schema for one capability/action pair."""

    fields: Mapping[str, PayloadFieldPolicy]
    required_all: frozenset[str] = frozenset()
    required_any: tuple[frozenset[str], ...] = ()
    required_together: tuple[frozenset[str], ...] = ()


def _string(
    max_length: int,
    *,
    choices: frozenset[str] = frozenset(),
    pattern: re.Pattern[str] | None = None,
) -> PayloadFieldPolicy:
    return PayloadFieldPolicy(kind="string", max_length=max_length, choices=choices, pattern=pattern)


def _string_list(max_items: int, item_max_length: int) -> PayloadFieldPolicy:
    return PayloadFieldPolicy(kind="string-list", max_items=max_items, item_max_length=item_max_length)


def _integer(minimum: int, maximum: int) -> PayloadFieldPolicy:
    return PayloadFieldPolicy(kind="integer", minimum=minimum, maximum=maximum)


SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")
READ_LIMIT = _integer(1, 100)
IDENTIFIER = _string(256)
REVISION = _string(256)
LOCATOR = _string(1024)
SHA256 = _string(64, pattern=SHA256_PATTERN)
PAGE_TOKEN = _string(1024)
SHORT_QUERY = _string(256)


PAYLOAD_CONTRACTS: dict[tuple[str, str], PayloadContract] = {
    ("source-control", "read"): PayloadContract(
        fields={
            "repository": IDENTIFIER,
            "path": LOCATOR,
            "ref": REVISION,
            "revision": REVISION,
            "sha256": SHA256,
            "object_id": IDENTIFIER,
            "query": SHORT_QUERY,
            "limit": READ_LIMIT,
        },
        required_all=frozenset({"repository"}),
    ),
    ("source-control", "write"): PayloadContract(
        fields={
            "repository": IDENTIFIER,
            "operation": _string(
                32,
                choices=frozenset({"create-branch", "create-review", "update-ref", "update-review"}),
            ),
            "path": LOCATOR,
            "branch": REVISION,
            "base_revision": REVISION,
            "head_revision": REVISION,
            "artifact_path": LOCATOR,
            "artifact_sha256": SHA256,
            "review_id": IDENTIFIER,
            "title": _string(256),
            "labels": _string_list(32, 64),
        },
        required_all=frozenset({"repository", "operation"}),
        required_together=(frozenset({"artifact_path", "artifact_sha256"}),),
    ),
    ("drive-source-index", "read"): PayloadContract(
        fields={
            "source_id": IDENTIFIER,
            "parent_id": IDENTIFIER,
            "locator": LOCATOR,
            "query": SHORT_QUERY,
            "mime_type": _string(128),
            "sha256": SHA256,
            "modified_after": _string(64),
            "modified_before": _string(64),
            "page_token": PAGE_TOKEN,
            "limit": READ_LIMIT,
            "include_trashed": PayloadFieldPolicy(kind="boolean"),
        },
        required_any=(frozenset({"source_id", "parent_id", "locator", "query", "sha256"}),),
    ),
    ("evidence-research", "read"): PayloadContract(
        fields={
            "query": _string(512),
            "source_ids": _string_list(32, 256),
            "domains": _string_list(20, 253),
            "source_types": _string_list(16, 64),
            "published_after": _string(64),
            "published_before": _string(64),
            "language": _string(32),
            "recency_days": _integer(0, 36500),
            "limit": _integer(1, 50),
        },
        required_any=(frozenset({"query", "source_ids"}),),
    ),
    ("quantitative-reasoning", "read"): PayloadContract(
        fields={
            "expression": _string(512),
            "unit_system": _string(
                32,
                choices=frozenset({"SI", "imperial", "none", "project-contract"}),
            ),
            "target_units": _string_list(16, 64),
            "precision": _integer(0, 15),
            "assumption_refs": _string_list(16, 256),
            "variable_refs": _string_list(32, 256),
        },
        required_all=frozenset({"expression"}),
    ),
    ("project-tracking", "read"): PayloadContract(
        fields={
            "source_id": IDENTIFIER,
            "record_id": IDENTIFIER,
            "board_id": IDENTIFIER,
            "project_id": IDENTIFIER,
            "query": SHORT_QUERY,
            "status": _string(64),
            "labels": _string_list(32, 64),
            "revision": REVISION,
            "page_token": PAGE_TOKEN,
            "limit": READ_LIMIT,
            "include_archived": PayloadFieldPolicy(kind="boolean"),
        },
        required_any=(frozenset({"source_id", "record_id", "board_id", "project_id", "query"}),),
    ),
    ("project-tracking", "write"): PayloadContract(
        fields={
            "record": IDENTIFIER,
            "record_id": IDENTIFIER,
            "operation": _string(
                32,
                choices=frozenset({"archive", "create", "link", "transition", "update"}),
            ),
            "board_id": IDENTIFIER,
            "project_id": IDENTIFIER,
            "status": _string(64),
            "revision": REVISION,
            "title": _string(256),
            "labels": _string_list(32, 64),
            "due_at": _string(64),
            "external_ref": LOCATOR,
        },
        required_any=(frozenset({"record", "record_id"}),),
    ),
    ("visual-assets", "read"): PayloadContract(
        fields={
            "asset_id": IDENTIFIER,
            "source_id": IDENTIFIER,
            "collection_id": IDENTIFIER,
            "template_id": IDENTIFIER,
            "query": SHORT_QUERY,
            "revision": REVISION,
            "page_token": PAGE_TOKEN,
            "limit": READ_LIMIT,
        },
        required_any=(frozenset({"asset_id", "source_id", "collection_id", "template_id", "query"}),),
    ),
    ("visual-assets", "write"): PayloadContract(
        fields={
            "operation": _string(32, choices=frozenset({"archive", "create", "export", "update"})),
            "asset_id": IDENTIFIER,
            "template_id": IDENTIFIER,
            "source_asset_id": IDENTIFIER,
            "spec_path": LOCATOR,
            "spec_sha256": SHA256,
            "revision": REVISION,
            "destination_id": IDENTIFIER,
            "title": _string(256),
            "output_format": _string(
                16,
                choices=frozenset({"jpeg", "pdf", "png", "svg", "webp"}),
            ),
            "width": _integer(1, 16384),
            "height": _integer(1, 16384),
        },
        required_all=frozenset({"operation"}),
        required_any=(frozenset({"asset_id", "template_id", "spec_path"}),),
        required_together=(frozenset({"spec_path", "spec_sha256"}),),
    ),
}


class AdapterPolicyError(RuntimeError):
    """Fail-closed policy error with a stable machine code."""

    def __init__(self, message: str, code: str = "ADAPTER_POLICY_ERROR") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AdapterDescriptor:
    adapter_id: str
    capability: str
    supported_actions: frozenset[str]
    authority: str = "candidate-support"
    core_required: bool = False
    persists_private_content: bool = False


@dataclass(frozen=True)
class AdapterRequest:
    request_id: str
    task_id: str
    adapter_id: str
    capability: str
    action: str
    scope: str
    payload: Mapping[str, Any]


@dataclass(frozen=True)
class AdapterGrant:
    authorization_id: str
    granted_by: str
    task_id: str
    adapter_id: str
    capability: str
    action: str
    scopes: tuple[str, ...]
    expires_at: datetime


class CapabilityAdapter(Protocol):
    descriptor: AdapterDescriptor

    def read(self, request: AdapterRequest) -> Mapping[str, Any]: ...

    def write(self, request: AdapterRequest, grant: AdapterGrant) -> Mapping[str, Any]: ...


WriteAuthorizationResolver = Callable[[AdapterRequest, AdapterDescriptor], AdapterGrant | None]


def deny_all_writes(_request: AdapterRequest, _descriptor: AdapterDescriptor) -> AdapterGrant | None:
    """Default resolver: no request can self-authorize an external write."""
    return None


def _validate_bounded_data(value: Any, *, path: str, reject_auth: bool) -> None:
    if isinstance(value, Mapping):
        if len(value) > MAX_CONTAINER_ITEMS:
            raise AdapterPolicyError(f"{path} has too many fields", code="ADAPTER_PAYLOAD_TOO_LARGE")
        for key, child in value.items():
            key_text = str(key)
            folded = key_text.casefold()
            if folded in PRIVATE_CONTENT_KEYS:
                raise AdapterPolicyError(f"{path} contains private manuscript field {key_text}", code="PRIVATE_CONTENT_REJECTED")
            if reject_auth and folded in SELF_ASSERTED_AUTH_KEYS:
                raise AdapterPolicyError(
                    f"{path} cannot carry self-asserted authorization field {key_text}",
                    code="SELF_ASSERTED_AUTHORIZATION",
                )
            _validate_bounded_data(child, path=f"{path}.{key_text}", reject_auth=reject_auth)
        return
    if isinstance(value, (list, tuple)):
        if len(value) > MAX_CONTAINER_ITEMS:
            raise AdapterPolicyError(f"{path} has too many items", code="ADAPTER_PAYLOAD_TOO_LARGE")
        for index, child in enumerate(value):
            _validate_bounded_data(child, path=f"{path}[{index}]", reject_auth=reject_auth)
        return
    if isinstance(value, str):
        if len(value) > MAX_STRING_LENGTH:
            raise AdapterPolicyError(f"{path} string is too long for metadata-only transport", code="PRIVATE_CONTENT_REJECTED")
        return
    if value is not None and not isinstance(value, (bool, int, float)):
        raise AdapterPolicyError(f"{path} contains unsupported value type", code="INVALID_ADAPTER_PAYLOAD")


def _validate_payload_field(name: str, value: Any, policy: PayloadFieldPolicy) -> None:
    """Validate one metadata value against its closed capability contract."""

    path = f"payload.{name}"
    if policy.kind == "string":
        if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
            raise AdapterPolicyError(
                f"{path} must be a non-empty single-line string",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
        if policy.max_length is not None and len(value) > policy.max_length:
            raise AdapterPolicyError(
                f"{path} exceeds its metadata length limit",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
        if policy.choices and value not in policy.choices:
            raise AdapterPolicyError(
                f"{path} is not an allowed value",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
        if policy.pattern is not None and policy.pattern.fullmatch(value) is None:
            raise AdapterPolicyError(
                f"{path} does not match the required format",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
        return
    if policy.kind == "string-list":
        if not isinstance(value, (list, tuple)) or isinstance(value, (str, bytes)):
            raise AdapterPolicyError(
                f"{path} must be an array of strings",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
        if policy.max_items is not None and len(value) > policy.max_items:
            raise AdapterPolicyError(
                f"{path} has too many items",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
        for index, item in enumerate(value):
            if (
                not isinstance(item, str)
                or not item.strip()
                or "\n" in item
                or "\r" in item
                or (policy.item_max_length is not None and len(item) > policy.item_max_length)
            ):
                raise AdapterPolicyError(
                    f"{path}[{index}] is not bounded metadata",
                    code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
                )
        return
    if policy.kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise AdapterPolicyError(
                f"{path} must be an integer",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
        if policy.minimum is not None and value < policy.minimum:
            raise AdapterPolicyError(
                f"{path} is below the allowed minimum",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
        if policy.maximum is not None and value > policy.maximum:
            raise AdapterPolicyError(
                f"{path} exceeds the allowed maximum",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
        return
    if policy.kind == "boolean":
        if not isinstance(value, bool):
            raise AdapterPolicyError(
                f"{path} must be boolean",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
        return
    raise AdapterPolicyError(
        f"{path} has an unknown field policy",
        code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
    )


def _validate_payload_contract(request: AdapterRequest) -> None:
    """Reject fields not explicitly typed for the capability/action pair."""

    contract = PAYLOAD_CONTRACTS.get((request.capability, request.action))
    if contract is None:
        raise AdapterPolicyError(
            "adapter payload contract is unavailable for this capability/action",
            code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
        )
    supplied = set(request.payload)
    unknown = sorted(str(key) for key in supplied - set(contract.fields))
    if unknown:
        raise AdapterPolicyError(
            f"adapter payload contains fields outside its typed contract: {unknown}",
            code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
        )
    missing = sorted(contract.required_all - supplied)
    if missing:
        raise AdapterPolicyError(
            f"adapter payload is missing required fields: {missing}",
            code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
        )
    for alternatives in contract.required_any:
        if not supplied.intersection(alternatives):
            raise AdapterPolicyError(
                f"adapter payload requires one of: {sorted(alternatives)}",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
    for linked in contract.required_together:
        present = supplied.intersection(linked)
        if present and present != linked:
            raise AdapterPolicyError(
                f"adapter payload fields must be supplied together: {sorted(linked)}",
                code="ADAPTER_PAYLOAD_SCHEMA_VIOLATION",
            )
    for name, value in request.payload.items():
        _validate_payload_field(str(name), value, contract.fields[str(name)])


def _validate_descriptor(descriptor: AdapterDescriptor) -> None:
    if ADAPTER_ID_PATTERN.fullmatch(descriptor.adapter_id) is None:
        raise AdapterPolicyError("adapter_id is invalid", code="INVALID_ADAPTER_DESCRIPTOR")
    capability = CAPABILITY_CATALOG.get(descriptor.capability)
    if capability is None:
        raise AdapterPolicyError("adapter capability is unknown", code="INVALID_ADAPTER_DESCRIPTOR")
    if not descriptor.supported_actions or not descriptor.supported_actions <= capability["allowed_actions"]:
        raise AdapterPolicyError("adapter actions exceed the capability policy", code="INVALID_ADAPTER_DESCRIPTOR")
    if descriptor.authority not in SAFE_AUTHORITIES:
        raise AdapterPolicyError("adapter cannot claim project or manuscript authority", code="ADAPTER_AUTHORITY_ESCALATION")
    if descriptor.core_required:
        raise AdapterPolicyError("external adapters cannot become core requirements", code="CORE_DEPENDENCY_FORBIDDEN")
    if descriptor.persists_private_content:
        raise AdapterPolicyError("adapters cannot persist private manuscript content", code="PRIVATE_CONTENT_PERSISTENCE_FORBIDDEN")


def _validate_request(request: AdapterRequest, descriptor: AdapterDescriptor) -> None:
    for label, value in (
        ("request_id", request.request_id),
        ("task_id", request.task_id),
        ("scope", request.scope),
    ):
        if not isinstance(value, str) or not value.strip() or len(value) > 256 or "\n" in value or "\r" in value:
            raise AdapterPolicyError(f"{label} is invalid", code="INVALID_ADAPTER_REQUEST")
    if request.adapter_id != descriptor.adapter_id or request.capability != descriptor.capability:
        raise AdapterPolicyError("request is bound to another adapter or capability", code="ADAPTER_BINDING_MISMATCH")
    if request.action not in {"read", "write"} or request.action not in descriptor.supported_actions:
        raise AdapterPolicyError("requested action is not supported", code="ADAPTER_ACTION_FORBIDDEN")
    if not isinstance(request.payload, Mapping):
        raise AdapterPolicyError("adapter payload must be an object", code="INVALID_ADAPTER_PAYLOAD")
    _validate_bounded_data(request.payload, path="payload", reject_auth=request.action == "write")
    _validate_payload_contract(request)


def _validate_grant(grant: AdapterGrant | None, request: AdapterRequest, now: datetime) -> AdapterGrant:
    if not isinstance(grant, AdapterGrant):
        raise AdapterPolicyError("external write lacks a host-attested user grant", code="WRITE_NOT_AUTHORIZED")
    if grant.granted_by != "user":
        raise AdapterPolicyError("external write grant is not user-attested", code="WRITE_NOT_AUTHORIZED")
    if (
        grant.task_id != request.task_id
        or grant.adapter_id != request.adapter_id
        or grant.capability != request.capability
        or grant.action != "write"
        or request.scope not in grant.scopes
    ):
        raise AdapterPolicyError("external write grant does not match the exact request", code="WRITE_NOT_AUTHORIZED")
    if not isinstance(grant.authorization_id, str) or not grant.authorization_id.strip():
        raise AdapterPolicyError("external write grant has no authorization ID", code="WRITE_NOT_AUTHORIZED")
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise AdapterPolicyError("host authorization clock must be timezone-aware", code="INVALID_AUTHORIZATION_CLOCK")
    if not isinstance(grant.expires_at, datetime) or grant.expires_at.tzinfo is None or grant.expires_at <= now:
        raise AdapterPolicyError("external write grant is expired or lacks timezone", code="WRITE_NOT_AUTHORIZED")
    return grant


class AdapterBroker:
    """Register optional host bindings and invoke them under fail-closed policy."""

    def __init__(
        self,
        *,
        authorization_resolver: WriteAuthorizationResolver | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._adapters: dict[str, CapabilityAdapter] = {}
        self._authorization_resolver = authorization_resolver or deny_all_writes
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def register(self, adapter: CapabilityAdapter) -> None:
        descriptor = adapter.descriptor
        _validate_descriptor(descriptor)
        if descriptor.adapter_id in self._adapters:
            raise AdapterPolicyError("adapter_id is already registered", code="DUPLICATE_ADAPTER")
        self._adapters[descriptor.adapter_id] = adapter

    def status(self) -> dict[str, Any]:
        bindings: dict[str, list[str]] = {capability: [] for capability in CAPABILITY_CATALOG}
        for adapter in self._adapters.values():
            bindings[adapter.descriptor.capability].append(adapter.descriptor.adapter_id)
        capabilities = [
            {
                "capability": capability,
                "allowed_actions": sorted(policy["allowed_actions"]),
                "available_adapters": sorted(bindings[capability]),
                "required_for_core": False,
            }
            for capability, policy in CAPABILITY_CATALOG.items()
        ]
        return {
            "ok": True,
            "adapter_policy_version": ADAPTER_POLICY_VERSION,
            "payload_contract_version": PAYLOAD_CONTRACT_VERSION,
            "core_ready": True,
            "core_required_adapters": [],
            "registered_adapter_count": len(self._adapters),
            "capabilities": capabilities,
        }

    def invoke(self, request: AdapterRequest) -> dict[str, Any]:
        capability_policy = CAPABILITY_CATALOG.get(request.capability)
        if capability_policy is None:
            raise AdapterPolicyError("unknown capability", code="INVALID_ADAPTER_REQUEST")
        if ADAPTER_ID_PATTERN.fullmatch(request.adapter_id) is None:
            raise AdapterPolicyError("adapter_id is invalid", code="INVALID_ADAPTER_REQUEST")
        if request.action not in capability_policy["allowed_actions"]:
            raise AdapterPolicyError("requested action is forbidden for this capability", code="ADAPTER_ACTION_FORBIDDEN")
        if not isinstance(request.payload, Mapping):
            raise AdapterPolicyError("adapter payload must be an object", code="INVALID_ADAPTER_PAYLOAD")
        _validate_bounded_data(request.payload, path="payload", reject_auth=request.action == "write")
        _validate_payload_contract(request)
        adapter = self._adapters.get(request.adapter_id)
        if adapter is None:
            return {
                "ok": False,
                "status": OPTIONAL_UNAVAILABLE,
                "adapter_id": request.adapter_id,
                "capability": request.capability,
                "core_blocked": False,
                "authoritative": False,
            }
        descriptor = adapter.descriptor
        _validate_descriptor(descriptor)
        _validate_request(request, descriptor)
        try:
            if request.action == "read":
                result = adapter.read(request)
                authorization_id = None
            else:
                grant = _validate_grant(
                    self._authorization_resolver(request, descriptor),
                    request,
                    self._clock(),
                )
                result = adapter.write(request, grant)
                authorization_id = grant.authorization_id
        except AdapterPolicyError:
            raise
        except Exception as exc:
            return {
                "ok": False,
                "status": "OPTIONAL_ADAPTER_FAILURE",
                "adapter_id": descriptor.adapter_id,
                "capability": descriptor.capability,
                "core_blocked": False,
                "authoritative": False,
                "error_type": type(exc).__name__,
            }
        if not isinstance(result, Mapping):
            raise AdapterPolicyError("adapter result must be an object", code="INVALID_ADAPTER_RESULT")
        _validate_bounded_data(result, path="result", reject_auth=False)
        return {
            "ok": True,
            "status": "ADAPTER_RESULT_CANDIDATE",
            "adapter_id": descriptor.adapter_id,
            "capability": descriptor.capability,
            "action": request.action,
            "authority": descriptor.authority,
            "authoritative": False,
            "core_blocked": False,
            "authorization_id": authorization_id,
            "data": dict(result),
        }


def default_adapter_status() -> dict[str, Any]:
    """Return the provider-free status used by CI and offline installations."""
    return AdapterBroker().status()

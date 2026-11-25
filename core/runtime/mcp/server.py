#!/usr/bin/env python3
"""Dependency-free MCP 2025-06-18 stdio server for the local Novel Studio core."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import traceback
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime.mcp.tool_api import ToolApiError, call_tool  # noqa: E402


PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE_BYTES = 4 * 1024 * 1024


def package_version() -> str:
    try:
        value = json.loads((ROOT / "package.json").read_text(encoding="utf-8")).get("version")
    except (OSError, json.JSONDecodeError):
        value = None
    return value if isinstance(value, str) and value else "unknown"


from runtime.mcp.tool_contracts import TOOLS  # noqa: E402


def _result(message_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _error(message_id: Any, code: int, message: str, data: Any | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        payload["data"] = data
    return {"jsonrpc": "2.0", "id": message_id, "error": payload}


def _tool_error(message_id: Any, warning: str) -> dict[str, Any]:
    payload = {
        "schema_version": "1.0.0",
        "request_id": None,
        "status": "error",
        "data": None,
        "receipts": [],
        "warnings": [warning],
    }
    return _result(message_id, {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}],
        "structuredContent": payload,
        "isError": True,
    })


def report_unexpected_tool_exception(name: str, exc: Exception) -> str:
    """Write the traceback to stderr and return a short warning naming only the type.

    stdout carries the JSON-RPC stream, and tool results must not expose
    tracebacks, file paths or exception text.
    """
    # 不用 traceback.print_exception：stderr 為 None 時它會改寫到 stdout，污染 JSON-RPC 串流。
    stream = sys.stderr
    if stream is not None:
        try:
            stream.write(f"MCP tool {name!r} raised an unexpected exception; the session continues.\n"
                         + "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
            stream.flush()
        except Exception:  # 診斷只是盡力而為；stderr 失效也不得結束共用 session。
            pass
    return f"unexpected tool error: {type(exc).__name__}"


class McpSession:
    def __init__(self, *, tools=None, dispatcher=None) -> None:
        self.negotiated_version: str | None = None
        self.initialized = False
        self.tools = TOOLS if tools is None else tools
        self.dispatcher = call_tool if dispatcher is None else dispatcher

    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        message_id = message.get("id")
        method = message.get("method")
        if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
            return _error(message_id, -32600, "Invalid Request")
        params = message.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error(message_id, -32602, "Invalid params")

        if method == "initialize":
            if self.negotiated_version is not None:
                return _error(message_id, -32600, "Connection is already initialized")
            requested = params.get("protocolVersion")
            self.negotiated_version = requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            return _result(message_id, {
                "protocolVersion": self.negotiated_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "novel-ai-agents", "title": "Novel Studio Local Core", "version": package_version()},
                "instructions": "Use the director-led role contracts. Manuscripts remain in the user's external local project. No API key is required by this server.",
            })
        if method == "notifications/initialized":
            if self.negotiated_version is not None:
                self.initialized = True
            return None
        if method == "ping":
            return _result(message_id, {})
        if not self.initialized:
            return _error(message_id, -32002, "Server is not initialized")
        if method == "tools/list":
            return _result(message_id, {"tools": self.tools})
        if method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or name not in {item["name"] for item in self.tools}:
                return _error(message_id, -32602, "Unknown tool", {"name": name})
            try:
                payload = self.dispatcher(name, params.get("arguments"))
                text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                return _result(message_id, {
                    "content": [{"type": "text", "text": text}],
                    "structuredContent": payload,
                    "isError": payload.get("status") in {"blocked", "error"},
                })
            except (ToolApiError, OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
                return _tool_error(message_id, str(exc))
            except Exception as exc:  # 未預期例外只結束本次呼叫；BaseException（中斷、結束）照常向上傳遞。
                return _tool_error(message_id, report_unexpected_tool_exception(name, exc))
        return _error(message_id, -32601, "Method not found")


def write_message(message: dict[str, Any]) -> None:
    rendered = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    try:
        rendered.encode("utf-8")
    except UnicodeEncodeError:
        # 回覆含單獨的代理字元時（例如呼叫端傳入被截斷的表情符號跳脫，工具照樣回傳），UTF-8 寫不出來；
        # 改以 \uXXXX 跳脫輸出同一則訊息，連線不中斷。
        rendered = json.dumps(message, ensure_ascii=True, separators=(",", ":"))
    sys.stdout.write(rendered + "\n")
    sys.stdout.flush()


def serve(session: McpSession) -> int:
    # MCP 固定使用 UTF-8；不能依賴宿主的 Python 環境變數或 Windows 碼頁。
    sys.stdout.reconfigure(encoding="utf-8", errors="strict", newline="\n")
    while True:
        raw = sys.stdin.buffer.readline(MAX_LINE_BYTES + 1)
        if not raw:
            return 0
        if len(raw) > MAX_LINE_BYTES:
            write_message(_error(None, -32700, "Request exceeds the stdio line limit"))
            return 1
        try:
            message = json.loads(raw.decode("utf-8"))
            if not isinstance(message, dict):
                raise ValueError("message root must be an object")
        except RecursionError:
            # 巢狀過深的請求只算這一則解析失敗；不帶例外文字，連線照常繼續。
            write_message(_error(None, -32700, "Parse error", "request is nested too deeply"))
            continue
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            write_message(_error(None, -32700, "Parse error", str(exc)))
            continue
        response = session.handle(message)
        if response is not None and "id" in message:
            write_message(response)


def main() -> int:
    return serve(McpSession())


if __name__ == "__main__":
    raise SystemExit(main())

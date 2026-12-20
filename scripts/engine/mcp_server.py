"""Zero-dependency stdlib JSON-RPC 2.0 MCP Server (stdio transport)."""

from __future__ import annotations

import json
import sys
from typing import Any

from . import __version__
from .doctor import build_doctor_report
from .orchestrator import SearchOrchestrator

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "x_search",
        "description": "Search X/Twitter posts with multi-engine deduplication and automatic free engagement enrichment (likes/views/full text). Zero browser/cookie risk.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keywords or X search syntax"},
                "cn": {"type": "boolean", "default": False, "description": "Prefer Chinese posts (lang:zh)"},
                "hours": {"type": "number", "description": "Restrict to posts from the last N hours"},
                "min_likes": {"type": "integer", "description": "Minimum likes threshold"},
                "from_user": {"type": "string", "description": "Filter by author handle"},
                "limit": {"type": "integer", "default": 10},
                "free_only": {"type": "boolean", "default": False},
            },
            "required": ["query"],
        },
    },
    {
        "name": "web_search",
        "description": "Multi-engine deduplicated web/news/developer/social/paper search with automatic failover across zero-key and free-key engines.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "scope": {"type": "string", "enum": ["all", "web", "news", "dev", "social", "papers", "ai"], "default": "all"},
                "lang": {"type": "string", "default": "zh"},
                "cn": {"type": "boolean", "default": False, "description": "Strongly prioritize Chinese results"},
                "freshness": {"type": "string", "enum": ["day", "week", "month", "year"]},
                "limit": {"type": "integer", "default": 10},
                "free_only": {"type": "boolean", "default": False},
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_url",
        "description": "Read any X/Twitter post, full X Article, or general webpage as clean Markdown with automatic mirror fallback.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "X post URL, numeric tweet ID, or any public http(s) URL"},
                "max_chars": {"type": "integer", "default": 16000},
            },
            "required": ["url"],
        },
    },
    {
        "name": "x_replies",
        "description": "Read the root X post and its replies/comments for free without login.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "description": "Tweet URL or numeric ID"},
                "count": {"type": "integer", "default": 20},
            },
            "required": ["ref"],
        },
    },
    {
        "name": "x_user",
        "description": "Fetch an X user's profile and latest public posts via the healthiest available channel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "handle": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
                "free_only": {"type": "boolean", "default": False},
            },
            "required": ["handle"],
        },
    },
    {
        "name": "get_trends",
        "description": "Fetch live trending topics across X, Chinese hotlists (Weibo/Zhihu/V2EX/ITHome), and Hacker News.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "enum": ["x", "cn", "tech", "all"], "default": "x"},
                "region": {"type": "string", "default": "global"},
                "platform": {"type": "string", "default": "weibo"},
                "limit": {"type": "integer", "default": 15},
            },
        },
    },
    {
        "name": "search_doctor",
        "description": "Inspect active zero-key channels, cooldown statuses, and recommended 1-minute free no-card API keys.",
        "inputSchema": {
            "type": "object",
            "properties": {"live": {"type": "boolean", "default": False}},
        },
    },
]


def handle_mcp_request(req: dict[str, Any], orchestrator: SearchOrchestrator) -> dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    # Notifications have no id and require no response
    if req_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "open-x-search", "version": __version__},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "x_search":
                payload = orchestrator.search_x(
                    args["query"],
                    cn=bool(args.get("cn", False)),
                    hours=args.get("hours"),
                    min_likes=args.get("min_likes"),
                    from_user=args.get("from_user"),
                    limit=int(args.get("limit", 10)),
                    free_only=bool(args.get("free_only", False)),
                )
            elif name == "web_search":
                payload = orchestrator.search_web(
                    args["query"],
                    scope=str(args.get("scope", "all")),
                    lang=str(args.get("lang", "zh")),
                    cn=bool(args.get("cn", False)),
                    freshness=args.get("freshness"),
                    limit=int(args.get("limit", 10)),
                    free_only=bool(args.get("free_only", False)),
                )
            elif name == "read_url":
                payload = orchestrator.read(args["url"], max_chars=int(args.get("max_chars", 16000))).to_dict()
            elif name == "x_replies":
                payload = orchestrator.replies(args["ref"], count=int(args.get("count", 20)))
            elif name == "x_user":
                payload = orchestrator.monitor_user(
                    args["handle"],
                    limit=int(args.get("limit", 10)),
                    free_only=bool(args.get("free_only", False)),
                )
            elif name == "get_trends":
                payload = orchestrator.get_trends(
                    source=str(args.get("source", "x")),
                    region=str(args.get("region", "global")),
                    platform=str(args.get("platform", "weibo")),
                    limit=int(args.get("limit", 15)),
                )
            elif name == "search_doctor":
                payload = build_doctor_report(health=orchestrator.health, live=bool(args.get("live", False)))
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {e}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(orchestrator: SearchOrchestrator | None = None) -> int:
    orch = orchestrator or SearchOrchestrator()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_mcp_request(req, orch)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0

#!/usr/bin/env python3
"""
MCP server (stdio) that exposes projectlayer.py's commands as tools.

Why a server rather than running the script with Bash: Claude Code can give a plugin's
saved API token to the plugin's own MCP server alone. A command run with Bash could only
get it from the environment that every other command in every session shares.

This file only describes the tools and speaks the protocol. The API calls, validation
and error messages all live in projectlayer.py.

Long text (plans, descriptions, test steps) is taken as an argument, never as a file
path, so a tool call can't make the server read and upload an arbitrary file.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys

import projectlayer as pl

SERVER_NAME = "projectlayer"
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TOKEN_VAR = "CLAUDE_PLUGIN_OPTION_PROJECTLAYER_API_TOKEN"

NO_TOKEN = (
    "No ProjectLayer API token is saved. Ask the user to run "
    "`/plugin configure projectlayer-build@xegen-skills`, enter a write-scoped token from "
    "ProjectLayer (Settings → API Keys), then start a new session. Don't ask them to paste "
    "the token into the chat."
)


def _str(description, **extra):
    return {"type": "string", "description": description, **extra}


def _int(description, **extra):
    return {"type": "integer", "description": description, **extra}


def _bool(description):
    return {"type": "boolean", "description": description}


def _list_of(allowed, description):
    return {"type": "array", "items": {"type": "string", "enum": list(allowed)},
            "description": description}


TASK = _str("Numeric task id (42) or task key (API-42)")
INTAKE = _int("Numeric Intake item id, from list_intake")
PROJECT = _int("Project id, from list_projects")
LIMIT = _int("Stop after this many matching items", minimum=1)

# Shared by create_task and convert_intake.
TICKET_FIELDS = {
    "description": _str("Description as HTML"),
    "priority": _str("Priority", enum=list(pl.VALID_PRIORITIES)),
    "type": _str("Task type", enum=list(pl.VALID_TYPES)),
    "assignee": _int("User id of an active member"),
    "milestone": _int("Milestone id in the same project"),
    "epic": _str("File the task under this epic (id or task key)"),
    "story_points": _int("Story points", minimum=0, maximum=10000),
}

READ, WRITE = True, False

# name: (function, read-only?, description, properties, required)
TOOLS = {
    "list_projects": (pl.cmd_list_projects, READ, "List all active projects.", {}, []),
    "list_tasks": (
        pl.cmd_list_tasks, READ,
        "List every matching task, across all pages. Leaves out plan text; use get_task for that.",
        {
            "project": PROJECT,
            "has_plan": _bool("Only tasks that have a plan"),
            "status": _list_of(pl.VALID_STATUSES, "Only these statuses"),
            "test_outcome": _str("Outcome of the latest test round", enum=list(pl.VALID_TEST_OUTCOMES)),
            "type": _list_of(pl.VALID_TYPES, "Only these types"),
            "epic": _str("Only items in this epic (id or task key), or 'none' for items in no epic"),
            "limit": LIMIT,
        }, []),
    "list_epics": (
        pl.cmd_list_epics, READ, "List epics with their progress (items and points, done and total).",
        {"project": PROJECT, "include_finished": _bool("Also list done and closed epics")}, []),
    "get_task": (
        pl.cmd_get_task, READ, "Get one task, including its description (HTML) and claude_plan (Markdown).",
        {"identifier": TASK}, ["identifier"]),
    "update_status": (
        pl.cmd_update_status, WRITE, "Change a task's status. Logged, and notifies people.",
        {"identifier": TASK, "status": _str("New status", enum=list(pl.VALID_STATUSES))},
        ["identifier", "status"]),
    "set_plan": (
        pl.cmd_set_plan, WRITE, "Write a build plan to a task, replacing any existing plan.",
        {"identifier": TASK, "plan": _str("The whole plan, as Markdown")}, ["identifier", "plan"]),
    "get_test_steps": (
        pl.cmd_get_test_steps, READ, "Get a task's current test steps.",
        {"identifier": TASK}, ["identifier"]),
    "set_test_steps": (
        pl.cmd_set_test_steps, WRITE, "Replace all of a task's test steps.",
        {
            "identifier": TASK,
            "steps": {
                "type": "array", "minItems": 1, "maxItems": pl.MAX_TEST_STEPS,
                "description": "Every step, in order",
                "items": {
                    "type": "object",
                    "properties": {
                        "instruction": _str("What the tester does", maxLength=pl.MAX_STEP_TEXT),
                        "expected_result": _str("What the tester should see", maxLength=pl.MAX_STEP_TEXT),
                    },
                    "required": ["instruction", "expected_result"],
                },
            },
        }, ["identifier", "steps"]),
    "list_test_runs": (
        pl.cmd_list_test_runs, READ, "List a task's testing rounds, newest first.",
        {"identifier": TASK}, ["identifier"]),
    "get_test_run": (
        pl.cmd_get_test_run, READ, "Get one testing round with its results.",
        {"identifier": TASK, "run": _str("Run number, or 'current' (the default)")}, ["identifier"]),
    "record_result": (
        pl.cmd_record_result, WRITE, "Record one step's result in the open testing round.",
        {
            "identifier": TASK,
            "result_id": _int("The result's id, from get_test_run"),
            "result": _str("Result", enum=list(pl.VALID_RESULTS)),
            "note": _str("What happened instead (required for a fail)"),
        }, ["identifier", "result_id", "result"]),
    "sign_off": (
        pl.cmd_sign_off, WRITE, "Sign off a fully passed testing round and mark the task done.",
        {"identifier": TASK}, ["identifier"]),
    "create_task": (
        pl.cmd_create_task, WRITE, "Raise a new task (ticket) in a project.",
        {
            "project": PROJECT, "title": _str("Task title", maxLength=500), **TICKET_FIELDS,
            "plan": _str("A build plan to store on the task, as Markdown"),
        }, ["project", "title"]),
    "list_intake": (
        pl.cmd_list_intake, READ,
        "List every matching Intake item, across all pages. Leaves out descriptions; use get_intake.",
        {"project": PROJECT, "status": _list_of(pl.VALID_INTAKE_STATUSES, "Only these statuses"),
         "limit": LIMIT}, []),
    "get_intake": (
        pl.cmd_get_intake, READ, "Get one Intake item, including its description.",
        {"identifier": INTAKE}, ["identifier"]),
    "accept_intake": (
        pl.cmd_accept_intake, WRITE, "Accept a pending Intake item.",
        {"identifier": INTAKE}, ["identifier"]),
    "reject_intake": (
        pl.cmd_reject_intake, WRITE, "Reject a pending Intake item.",
        {"identifier": INTAKE}, ["identifier"]),
    "convert_intake": (
        pl.cmd_convert_intake, WRITE,
        "Convert an Intake item into a task. Fields left out are taken from the item.",
        {"identifier": INTAKE, "title": _str("Replacement title", maxLength=500), **TICKET_FIELDS},
        ["identifier"]),
}

# Tool arguments whose name differs from the one the command functions use. Their values
# are text, where the command line has a path.
TEXT_ARGS = {
    "set_plan": {"plan": "file"},
    "set_test_steps": {"steps": "file"},
    "create_task": {"description": "description_file", "plan": "plan_file"},
    "convert_intake": {"description": "description_file"},
}


class BadArguments(Exception):
    pass


def _check(name, value, schema):
    """Validate one argument. Integers and strings are accepted in place of each other
    where the meaning is clear (task 42 or "42")."""
    kind = schema["type"]
    if kind == "integer" and isinstance(value, str) and value.strip().isdecimal():
        value = int(value)
    if kind == "string" and isinstance(value, int) and not isinstance(value, bool):
        value = str(value)

    python_type = {"string": str, "integer": int, "boolean": bool, "array": list}[kind]
    if not isinstance(value, python_type) or (kind == "integer" and isinstance(value, bool)):
        raise BadArguments(f"{name} must be of type {kind}.")
    return value


def _namespace(tool, arguments) -> argparse.Namespace:
    _, _, _, properties, required = TOOLS[tool]
    arguments = {k: v for k, v in arguments.items() if v is not None}
    unknown = sorted(set(arguments) - set(properties))
    if unknown:
        raise BadArguments(f"Unknown argument: {', '.join(unknown)}.")
    missing = [k for k in required if k not in arguments]
    if missing:
        raise BadArguments(f"Missing required argument: {', '.join(missing)}.")

    renames = TEXT_ARGS.get(tool, {})
    values = {}
    for name, schema in properties.items():
        value = _check(name, arguments[name], schema) if name in arguments else None
        if name in renames:
            if value is not None:
                value = pl.InlineText(value if isinstance(value, str) else json.dumps(value))
            name = renames[name]
        elif isinstance(value, list):
            value = ",".join(str(v) for v in value)
        elif name in ("identifier", "result_id"):
            value = str(value)
        values[name] = value
    if tool == "get_test_run" and values["run"] is None:
        values["run"] = "current"
    return argparse.Namespace(**values)


def call_tool(tool, arguments):
    """Run a command and return (text, is_error)."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    try:
        args = _namespace(tool, arguments)
        if not pl.has_token():
            return NO_TOKEN, True
        # Commands print their result and exit on failure. Capturing stdout also keeps it
        # clear for the protocol.
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            TOOLS[tool][0](args)
    except BadArguments as e:
        return f"ERROR: {e}", True
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 1
    except Exception as e:  # keep serving after an unexpected failure
        return f"ERROR: {type(e).__name__}: {e}", True

    if code:
        prefix = "UNSUPPORTED: " if code == pl.EXIT_UNSUPPORTED else ""
        return prefix + (err.getvalue().strip() or "The command failed."), True
    return "\n".join(t for t in (err.getvalue().strip(), out.getvalue().strip()) if t), False


def list_tools():
    return [
        {
            "name": name,
            "description": description,
            "inputSchema": {
                "type": "object", "properties": properties, "required": required,
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": read_only},
        }
        for name, (_, read_only, description, properties, required) in TOOLS.items()
    ]


def _version():
    manifest = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".claude-plugin", "plugin.json")
    try:
        with open(manifest, encoding="utf-8") as fh:
            return str(json.load(fh)["version"])
    except (OSError, ValueError, KeyError):
        return "0"


def handle(message):
    """Return the JSON-RPC response to one message, or None if it needs no response."""
    if not isinstance(message, dict):
        return _error(None, -32600, "Invalid request")
    if "id" not in message or "method" not in message:
        return None  # a notification, or a response we never asked for
    method, params = message["method"], message.get("params") or {}

    if method == "initialize":
        wanted = params.get("protocolVersion")
        result = {
            "protocolVersion": wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": _version()},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": list_tools()}
    elif method == "tools/call":
        tool, arguments = params.get("name"), params.get("arguments") or {}
        if tool not in TOOLS or not isinstance(arguments, dict):
            return _error(message["id"], -32602, f"Unknown tool or invalid arguments: {tool}")
        text, is_error = call_tool(tool, arguments)
        result = {"content": [{"type": "text", "text": text}], "isError": is_error}
    else:
        return _error(message["id"], -32601, f"Method not found: {method}")
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def _error(id_, code, text):
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": text}}


def main():
    # An option with no saved value may arrive as the unexpanded "${user_config...}".
    if os.environ.get(TOKEN_VAR, "").startswith("${"):
        del os.environ[TOKEN_VAR]

    # Messages are UTF-8, one per line, whatever the platform's defaults are.
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            response = handle(json.loads(line))
        except ValueError:
            response = _error(None, -32700, "Parse error")
        if response is not None:
            print(json.dumps(response, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, BrokenPipeError):
        pass

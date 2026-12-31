"""Run with: python3 -m unittest discover tests"""

import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugins",
                       "projectlayer-build", "skills", "projectlayer-build", "scripts")
sys.path.insert(0, SCRIPTS)
import mcp_server  # noqa: E402
import projectlayer  # noqa: E402

TOKEN = "pl_live_dummy"


class FakeApi(BaseHTTPRequestHandler):
    requests = []

    def _reply(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.loads(body) if body else None
        self.requests.append((self.command, self.path, body, self.headers))
        path = self.path.split("?")[0]
        status, reply = 200, {"id": 7, "epic": None}
        if path == "/projects":
            reply = {"data": [{"id": 1, "prefix": "API"}], "meta": {"total_pages": 1}}
        elif path in ("/tasks", "/backlog") and self.command == "GET":
            reply = {"data": [{"id": 7, "task_key": "API-7", "status": "open", "type": "bug", "epic": None},
                              {"id": 8, "task_key": "API-8", "status": "done", "type": "bug", "epic": None}],
                     "meta": {"total_pages": 1}}
        elif path == "/tasks/7" and self.command == "PATCH":
            reply = {"id": 7, "claude_plan": body["claude_plan"]}
        elif path == "/tasks/9/test-steps":
            status, reply = 404, {"error": "Not found"}
        elif path == "/tasks/500":
            status, reply = 403, {"error": {"code": "forbidden", "message": "lacks the 'write' scope"}}
        data = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PATCH = do_PUT = _reply

    def log_message(self, *args):
        pass


class McpServerTest(unittest.TestCase):
    def setUp(self):
        FakeApi.requests.clear()
        api = HTTPServer(("127.0.0.1", 0), FakeApi)
        threading.Thread(target=api.serve_forever, daemon=True).start()
        self.addCleanup(api.server_close)
        self.addCleanup(api.shutdown)
        for patch in (mock.patch.object(projectlayer, "BASE_URL", f"http://127.0.0.1:{api.server_port}"),
                      mock.patch.dict(os.environ, {mcp_server.TOKEN_VAR: TOKEN})):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("PROJECTLAYER_API_TOKEN", None)

    def call(self, tool, **arguments):
        reply = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": tool, "arguments": arguments}})
        return reply["result"]["content"][0]["text"], reply["result"]["isError"]

    def ok(self, tool, **arguments):
        text, is_error = self.call(tool, **arguments)
        self.assertFalse(is_error, text)
        self.assertNotIn(TOKEN, text)
        return json.loads(text)

    def fails(self, expected, tool, **arguments):
        text, is_error = self.call(tool, **arguments)
        self.assertTrue(is_error, text)
        self.assertIn(expected, text)
        self.assertNotIn(TOKEN, text)

    def test_every_tool_reaches_the_api(self):
        steps = [{"instruction": "Click “Export”", "expected_result": "A file"}]
        calls = {
            "list_projects": ({}, "GET", "/projects"),
            "list_tasks": ({}, "GET", "/tasks"),
            "list_epics": ({}, "GET", "/tasks"),
            "get_task": ({"identifier": "7"}, "GET", "/tasks/7"),
            "update_status": ({"identifier": "7", "status": "open"}, "PATCH", "/tasks/7/status"),
            "set_plan": ({"identifier": "7", "plan": "1. Do it"}, "PATCH", "/tasks/7"),
            "get_test_steps": ({"identifier": "7"}, "GET", "/tasks/7/test-steps"),
            "set_test_steps": ({"identifier": "7", "steps": steps}, "PUT", "/tasks/7/test-steps"),
            "list_test_runs": ({"identifier": "7"}, "GET", "/tasks/7/test-runs"),
            "get_test_run": ({"identifier": "7"}, "GET", "/tasks/7/test-runs/current"),
            "record_result": ({"identifier": "7", "result_id": 3, "result": "pass"}, "PATCH",
                              "/tasks/7/test-runs/current/results/3"),
            "sign_off": ({"identifier": "7"}, "POST", "/tasks/7/test-runs/current/sign-off"),
            "create_task": ({"project": 1, "title": "T"}, "POST", "/tasks"),
            "list_intake": ({}, "GET", "/backlog"),
            "get_intake": ({"identifier": 5}, "GET", "/backlog/5"),
            "accept_intake": ({"identifier": 5}, "POST", "/backlog/5/accept"),
            "reject_intake": ({"identifier": 5}, "POST", "/backlog/5/reject"),
            "convert_intake": ({"identifier": 5}, "POST", "/backlog/5/convert"),
        }
        self.assertEqual(set(calls), set(mcp_server.TOOLS))
        for tool, (arguments, method, path) in calls.items():
            with self.subTest(tool):
                FakeApi.requests.clear()
                self.ok(tool, **arguments)
                got_method, got_path, _, headers = FakeApi.requests[-1]
                self.assertEqual((got_method, got_path.split("?")[0]), (method, path))
                self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")
                self.assertIn("projectlayer-build", headers["User-Agent"])

    def test_text_is_sent_as_given_and_never_read_from_disk(self):
        self.ok("set_plan", identifier=7, plan=__file__)
        self.assertEqual(FakeApi.requests[-1][2], {"claude_plan": __file__})
        self.ok("create_task", project=1, title="T", description="-", plan="1. Café",
                type="bug", priority="high", story_points=0, epic="API-7", assignee=2, milestone=3)
        self.assertEqual(FakeApi.requests[-1][2], {
            "project_id": 1, "title": "T", "description": "-", "claude_plan": "1. Café", "type": "bug",
            "priority": "high", "story_points": 0, "epic_id": 7, "assignee_id": 2, "milestone_id": 3})

    def test_filters_and_task_keys(self):
        tasks = self.ok("list_tasks", project=1, status=["open", "testing"])
        self.assertEqual([t["id"] for t in tasks["data"]], [7])
        self.ok("get_task", identifier="api-8")
        self.assertEqual(FakeApi.requests[-1][1], "/tasks/8")

    def test_failures_are_reported(self):
        self.fails("Missing required argument: identifier", "get_task")
        self.fails("Unknown argument: nope", "get_task", identifier="7", nope=1)
        self.fails("project must be of type integer", "list_tasks", project="x")
        self.fails("not a valid status", "update_status", identifier="7", status="nope")
        self.fails("empty plan", "set_plan", identifier="7", plan="  ")
        self.fails("needs a note", "record_result", identifier="7", result_id=3, result="fail")
        self.fails("Step 1 must be an object", "set_test_steps", identifier="7", steps=["x"])
        self.assertEqual(FakeApi.requests, [])
        self.fails("lacks the 'write' scope", "get_task", identifier="500")
        self.fails("UNSUPPORTED: ", "get_test_steps", identifier="9")

    def test_no_token(self):
        os.environ[mcp_server.TOKEN_VAR] = " "
        self.fails("/plugin configure", "list_projects")
        self.assertEqual(FakeApi.requests, [])

    def test_stdio(self):
        messages = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "server/unknown"},
            {"id": 3, "method": "tools/list"},
            {"id": 4, "method": "tools/call", "params": {"name": "list_projects"}},
        ]
        env = {**os.environ, mcp_server.TOKEN_VAR: "${user_config.projectlayer_api_token}"}
        run = subprocess.run(
            [sys.executable, "-B", os.path.join(SCRIPTS, "mcp_server.py")], env=env, timeout=20,
            input="".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in messages) + "not json\n",
            capture_output=True, text=True, encoding="utf-8")
        replies = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4, None])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(replies[1]["error"]["code"], -32601)
        self.assertEqual(len(replies[2]["result"]["tools"]), len(mcp_server.TOOLS))
        self.assertIn("/plugin configure", replies[3]["result"]["content"][0]["text"])
        self.assertEqual((run.stderr, run.returncode), ("", 0))


if __name__ == "__main__":
    unittest.main()

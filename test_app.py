from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from app import create_app, initialize


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        initialize(self.directory)
        self.tokens = json.loads((self.directory / "tokens.json").read_text())
        self.client = TestClient(create_app(self.directory))

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def call(self, method, path, actor="codex", **kwargs):
        return self.client.request(method, path, headers={"Authorization": f"Bearer {self.tokens[actor]}"}, **kwargs)

    def task(self, request_id="task-1", assignee="muse"):
        return self.call("POST", "/v1/tasks", json={
            "request_id": request_id, "title": "连接器闭环测试", "objective": "核对交接任务",
            "acceptance": "返回检查结果及依据", "constraints": "仅测试；不发送邮件或更改外部系统",
            "assignee": assignee, "references": ["README.md"],
        })

    def event(self, task, action, actor="muse", **extra):
        return self.call("POST", f"/v1/tasks/{task['id']}/events", actor, json={
            "request_id": f"{task['id']}-{action}-{task['version']}",
            "expected_version": task["version"], "action": action, "summary": "已核对当前任务",
            **extra,
        })

    def test_authentication_validation_and_actor_cannot_be_forged(self):
        self.assertEqual(self.client.get("/v1/tasks").status_code, 401)
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(self.client.get("/v1/tasks", headers={"Authorization": "Bearer wrong"}).status_code, 401)
        self.assertEqual(self.client.get("/v1/tasks", headers={"Authorization": "Bearer 中文".encode()}).status_code, 401)
        self.assertEqual(self.call("POST", "/v1/tasks", json={"request_id": "bad"}).status_code, 422)
        task = self.task().json()
        self.assertEqual(task["created_by"], "codex")
        forged = {"request_id": "forged", "expected_version": 1, "action": "claim",
                  "summary": "claim", "actor": "muse"}
        self.assertEqual(self.call("POST", f"/v1/tasks/{task['id']}/events", json=forged).status_code, 422)
        self.assertEqual(self.event(task, "claim", actor="codex").status_code, 403)

    def test_handoff_and_completion_keep_attributed_history(self):
        created = self.task()
        self.assertEqual(created.status_code, 201)
        task = created.json()
        self.assertEqual(self.event(task, "complete", references=["test evidence"]).status_code, 409)
        task = self.event(task, "claim").json()
        task = self.event(task, "block", references=["缺少验收口径"]).json()
        self.assertEqual(task["status"], "blocked")
        task = self.event(task, "progress").json()
        self.assertEqual(self.event(task, "complete").status_code, 422)
        task = self.event(task, "handoff", to_actor="codex", references=["test_app.py"]).json()
        self.assertEqual((task["assignee"], task["status"]), ("codex", "queued"))
        self.assertEqual(self.event(task, "claim").status_code, 403)
        task = self.event(task, "claim", actor="codex").json()
        task = self.event(task, "complete", actor="codex", references=["测试通过：交接记录完整"]).json()
        self.assertEqual(task["status"], "done")
        self.assertEqual(self.event(task, "progress", actor="codex").status_code, 409)
        detail = self.call("GET", f"/v1/tasks/{task['id']}").json()
        self.assertEqual([e["actor"] for e in detail["events"]], ["codex", "muse", "muse", "muse", "muse", "codex", "codex"])
        self.assertEqual(len(detail["events"]), task["version"])
        self.assertEqual(detail["events"][4]["to_actor"], "codex")

    def test_retries_are_idempotent_and_changed_payload_is_rejected(self):
        first = self.task().json()
        self.assertEqual(self.task().json(), first)
        self.assertEqual(self.task(assignee="codex").status_code, 409)
        claim = self.event(first, "claim")
        self.assertEqual(claim.status_code, 200)
        self.assertEqual(self.event(first, "claim").json(), claim.json())
        # A retry returns its original receipt even after subsequent changes.
        self.event(claim.json(), "progress")
        self.assertEqual(self.event(first, "claim").json(), claim.json())
        self.assertEqual(self.event(first, "claim", summary="different").status_code, 409)
        detail = self.call("GET", f"/v1/tasks/{first['id']}").json()
        self.assertEqual(len(detail["events"]), 3)

    def test_competing_claims_have_one_winner(self):
        task = self.task().json()

        def claim(i):
            with TestClient(create_app(self.directory)) as client:
                return client.post(f"/v1/tasks/{task['id']}/events", headers={
                    "Authorization": f"Bearer {self.tokens['muse']}"
                }, json={"request_id": f"concurrent-{i}", "expected_version": 1,
                         "action": "claim", "summary": "claim"}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(claim, range(2))), [200, 409])

    def test_persistence_filtering_and_pagination(self):
        self.task("one")
        self.task("two")
        self.task("three", assignee="codex")
        page = self.call("GET", "/v1/tasks?assignee=muse&status=queued&limit=1").json()
        self.assertEqual(len(page["tasks"]), 1)
        self.assertEqual(page["next_offset"], 1)
        next_page = self.call("GET", "/v1/tasks?assignee=muse&status=queued&limit=1&offset=1").json()
        self.assertIsNone(next_page["next_offset"])
        self.assertNotEqual(next_page["tasks"][0]["id"], page["tasks"][0]["id"])
        tokens_before = (self.directory / "tokens.json").read_text()
        initialize(self.directory)
        self.assertEqual((self.directory / "tokens.json").read_text(), tokens_before)
        with TestClient(create_app(self.directory)) as restarted:
            response = restarted.get("/v1/tasks", headers={"Authorization": f"Bearer {self.tokens['codex']}"})
            self.assertEqual(len(response.json()["tasks"]), 3)
        self.assertEqual(self.call("GET", "/v1/tasks?limit=101").status_code, 422)

    def test_event_pagination_and_invalid_transitions(self):
        task = self.task().json()
        self.assertEqual(self.event(task, "claim", to_actor="codex").status_code, 422)
        task = self.event(task, "claim").json()
        self.assertEqual(self.event(task, "handoff").status_code, 422)
        self.assertEqual(self.event(task, "handoff", to_actor="muse").status_code, 422)
        for _ in range(100):
            task = self.event(task, "progress").json()
        detail = self.call("GET", f"/v1/tasks/{task['id']}").json()
        self.assertEqual(len(detail["events"]), 100)
        self.assertEqual(detail["next_after_version"], 100)
        tail = self.call("GET", f"/v1/tasks/{task['id']}?after_version=100").json()
        self.assertEqual([e["version"] for e in tail["events"]], [101, 102])
        self.assertIsNone(tail["next_after_version"])
        self.assertEqual(self.call("GET", "/v1/tasks/missing").status_code, 404)

    def test_schema_has_bearer_auth_and_describes_all_tools(self):
        schema = self.client.get("/openapi.json").json()
        ids = {operation["operationId"] for path in schema["paths"].values() for operation in path.values()}
        self.assertEqual(ids, {"health", "create_task", "list_tasks", "get_task", "advance_task"})
        self.assertEqual(schema["components"]["securitySchemes"]["HTTPBearer"]["scheme"], "bearer")
        for path, methods in schema["paths"].items():
            if path.startswith("/v1/"):
                for operation in methods.values():
                    self.assertIn({"HTTPBearer": []}, operation["security"])


if __name__ == "__main__":
    unittest.main()

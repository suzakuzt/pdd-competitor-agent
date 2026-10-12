"""Isolated read-only report binding; no business service or real API requests."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
import uuid

import server


class ReportBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.queue = server.Queue(Path(self.tmp.name) / "queue.sqlite3", clock=lambda: 1000.0)
        self.host, self.tab = str(uuid.uuid4()), str(uuid.uuid4())
        self.queue.heartbeat({"host_id": self.host})
        self.queue.submit(self.tab, {"message": "看二次元分类的增长榜"}, str(uuid.uuid4()))
        self.claim = self.queue.claim({"host_id": self.host})
        self.ref = {"sha256": "a" * 64, "scope_label": "二次元"}
        self.report = {"report_version": "agent_market_report_v2", "snapshot": {"sha256": "a" * 64},
                       "scope_label": "二次元", "scope": {"shop_count": 1, "shops": [{"shop_id": "shop_" + "1" * 24}]},
                       "growth_top_groups": [{"key": "yesterday", "products": [{"rank": i, "title": "真实标题", "observation_id": i, "private_detail": "excluded"} for i in range(1, 31)]}]}
        self.ref["report_sha256"] = server.market_report_fingerprint(self.report)

    def tearDown(self):
        self.queue.close()
        self.tmp.cleanup()

    def respond(self, **extra):
        payload = {"host_id": self.host, "request_id": self.claim["request_id"], "lease_token": self.claim["lease_token"],
                   "response": {"answer": "已核对实际增长，见图卡。", "market_report_ref": self.ref}}
        return self.queue.respond(payload, **extra)

    def test_cannot_submit_arbitrary_report_or_unresolved_reference(self):
        with self.assertRaises(server.BridgeError):
            self.respond()
        with self.assertRaises(server.BridgeError):
            server.market_reference({**self.ref, "url": "http://other.invalid"})

    def test_scope_and_snapshot_changes_are_rejected(self):
        for changed in ({**self.ref, "scope_label": "宠物"}, {**self.ref, "sha256": "b" * 64}):
            with self.assertRaises(server.BridgeError) as raised:
                server.checked_market_report(self.report, changed)
            self.assertEqual(409, raised.exception.code)

    def test_private_or_operation_payload_is_rejected(self):
        for key in ("operation_confirmation", "dialogue_token", "api_key"):
            report = deepcopy(self.report)
            report["growth_top_groups"][0][key] = "unexpected"
            self.ref["report_sha256"] = server.market_report_fingerprint(report)
            with self.assertRaises(server.BridgeError):
                server.checked_market_report(report, self.ref)

    def test_real_bound_report_attached_without_arbitrary_write_tools(self):
        self.assertFalse(self.respond(resolved_report=self.report)["idempotent"])
        self.assertTrue(self.respond(resolved_report=self.report)["idempotent"])
        result = self.queue.result(self.tab, self.claim["request_id"])
        self.assertEqual(self.report, result["market_report"])
        self.assertEqual("completed", result["status"])

    def test_large_readonly_output_keeps_admin_submission_bounded(self):
        self.report["readonly_data"] = "数据" * 150000
        self.ref["report_sha256"] = server.market_report_fingerprint(self.report)
        self.assertGreater(len(json.dumps(self.report).encode()), server.MAX_ADMIN_BODY)
        self.assertEqual("completed", self.respond(resolved_report=self.report)["status"])
        self.assertEqual(131072, server.MAX_ADMIN_BODY)

    def test_followup_has_only_bounded_card_context(self):
        self.respond(resolved_report=self.report)
        self.queue.submit(self.tab, {"message": "第三款", "conversation_id": self.claim["conversation_id"]}, str(uuid.uuid4()))
        claimed = self.queue.claim({"host_id": self.host})
        context = claimed["last_server_display"]["market_report_context"]
        self.assertEqual(20, len(context["growth_top_groups"][0]["products"]))
        self.assertNotIn("private_detail", context["growth_top_groups"][0]["products"][0])
        self.assertNotIn("market_report", claimed["last_server_display"])

    def test_cancelled_request_cannot_deliver_report(self):
        self.queue.reset(self.tab, {"conversation_id": self.claim["conversation_id"]})
        with self.assertRaises(server.BridgeError) as raised:
            self.respond(resolved_report=self.report)
        self.assertEqual(409, raised.exception.code)


if __name__ == "__main__":
    unittest.main()

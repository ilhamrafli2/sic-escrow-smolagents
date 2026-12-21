import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from sic_smolagents import MockSicTransport, SicConfig, SicMcpClient, make_tools  # noqa: E402
from sic_smolagents.client import McpError  # noqa: E402
from sic_smolagents.safety import SafetyError  # noqa: E402

FAKE_KEY = "0x" + "ab" * 32
WORKER = "0x" + "34" * 20


def armed(transport):
    config = SicConfig(chain_id=31337, allow_writes=True, private_key=FAKE_KEY)
    return SicMcpClient(config=config, transport=transport)


def dry(transport):
    return SicMcpClient(config=SicConfig.from_env({}), transport=transport)


class TestRoleSeparation(unittest.TestCase):
    def test_role_tool_counts_and_worker_cannot_accept(self):
        counts = {
            role: [t.name for t in make_tools(dry(MockSicTransport()), role=role)]
            for role in ("all", "read-only", "poster", "worker", "arbiter")
        }
        self.assertEqual(len(counts["all"]), 15)
        self.assertEqual(len(counts["read-only"]), 5)
        self.assertEqual(len(counts["poster"]), 12)
        self.assertEqual(len(counts["worker"]), 7)
        self.assertEqual(len(counts["arbiter"]), 6)
        for forbidden in ("sic_accept_task", "sic_post_task", "sic_resolve_dispute"):
            self.assertNotIn(forbidden, counts["worker"])
        self.assertIn("sic_claim_task", counts["worker"])
        self.assertIn("sic_submit_result", counts["worker"])
        write_names = [n for n in counts["all"] if n not in counts["read-only"]]
        for name in write_names:
            self.assertNotIn(name, counts["read-only"])

    def test_unknown_role_rejected(self):
        with self.assertRaises(ValueError):
            make_tools(dry(MockSicTransport()), role="admin")


class TestRecoveryDryRun(unittest.TestCase):
    def test_new_writes_never_touch_transport_in_dry_run(self):
        transport = MockSicTransport()
        client = dry(transport)
        results = [
            client.sic_assign_worker("1", WORKER),
            client.sic_dispute_task("1", "wrong result"),
            client.sic_cancel_task("1"),
            client.sic_finalize_task("1"),
            client.sic_resolve_dispute("1", "5000"),
        ]
        for result in results:
            self.assertTrue(result["dryRun"])
        self.assertEqual(transport.calls, [])

    def test_bps_validation(self):
        client = dry(MockSicTransport())
        for bad in ("10001", "-1", "1.5", "", True, 10_001):
            with self.assertRaises(SafetyError):
                client.sic_resolve_dispute("1", bad)
            with self.assertRaises(SafetyError):
                client.sic_preview_resolve("1", bad)


class TestRecoveryArmed(unittest.TestCase):
    def setUp(self):
        self.chain = MockSicTransport(poster_balance=10_000_000)
        self.poster = armed(self.chain.as_actor("poster"))
        self.worker = armed(self.chain.as_actor("worker"))
        self.arbiter = armed(self.chain.as_actor("arbiter"))

    def _submitted_task(self, amount="1"):
        posted = self.poster.sic_post_task(spec="summarize", amount_usdc=amount)
        task_id = posted["taskId"]
        self.worker.sic_claim_task(task_id)
        self.worker.sic_submit_result(task_id, "done")
        return task_id

    def test_assign_then_cancel_refunds_full(self):
        posted = self.poster.sic_post_task(spec="x", amount_usdc="2")
        assigned = self.poster.sic_assign_worker(posted["taskId"], WORKER)
        self.assertEqual(assigned["status"], "Assigned")
        cancelled = self.poster.sic_cancel_task(posted["taskId"])
        self.assertEqual(cancelled["status"], "Cancelled")
        self.assertEqual(self.chain.balances["poster"], 10_000_000)
        self.assertEqual(self.chain.escrow_locked, 0)

    def test_finalize_pays_worker_minus_fee(self):
        task_id = self._submitted_task("1")
        final = self.worker.sic_finalize_task(task_id)
        self.assertEqual(final["status"], "Paid")
        self.assertEqual(self.chain.balances["worker"], 995_000)
        self.assertEqual(self.chain.balances["treasury"], 5_000)
        self.assertEqual(self.chain.escrow_locked, 0)

    def test_worker_self_accept_refused_then_dispute_resolve_zero(self):
        task_id = self._submitted_task("1")
        with self.assertRaises(McpError):
            self.worker.sic_accept_task(task_id)
        # Nothing moved: still submitted, escrow still locked.
        self.assertEqual(self.poster.sic_read_task(task_id)["status"], "Submitted")
        self.assertEqual(self.chain.escrow_locked, 1_000_000)

        preview = self.poster.sic_preview_resolve(task_id, "0")
        self.assertEqual(preview["workerNet"], "0")
        self.assertEqual(preview["posterRefund"], "1000000")

        self.assertEqual(
            self.poster.sic_dispute_task(task_id, "wrong result")["status"],
            "Disputed",
        )
        resolved = self.arbiter.sic_resolve_dispute(task_id, "0")
        self.assertEqual(resolved["status"], "Resolved")
        self.assertEqual(self.chain.balances["poster"], 10_000_000)
        self.assertEqual(self.chain.balances["worker"], 0)
        self.assertEqual(self.chain.balances["treasury"], 0)
        self.assertEqual(self.chain.escrow_locked, 0)

    def test_resolve_fifty_fifty_split_exact(self):
        task_id = self._submitted_task("2")
        self.poster.sic_dispute_task(task_id, "half done")
        preview = self.arbiter.sic_preview_resolve(task_id, "5000")
        self.assertEqual(preview["workerGross"], "1000000")
        self.assertEqual(preview["fee"], "5000")
        self.assertEqual(preview["workerNet"], "995000")
        self.assertEqual(preview["posterRefund"], "1000000")
        self.arbiter.sic_resolve_dispute(task_id, "5000")
        self.assertEqual(self.chain.balances["worker"], 995_000)
        self.assertEqual(self.chain.balances["treasury"], 5_000)
        self.assertEqual(self.chain.balances["poster"], 10_000_000 - 1_000_000)
        self.assertEqual(self.chain.escrow_locked, 0)

    def test_only_arbiter_resolves_and_only_poster_disputes(self):
        task_id = self._submitted_task("1")
        with self.assertRaises(McpError):
            self.worker.sic_dispute_task(task_id, "nope")
        self.poster.sic_dispute_task(task_id, "wrong")
        with self.assertRaises(McpError):
            self.poster.sic_resolve_dispute(task_id, "0")
        with self.assertRaises(McpError):
            self.worker.sic_resolve_dispute(task_id, "10000")

    def test_tool_forward_new_surface_json(self):
        tools = {t.name: t for t in make_tools(dry(MockSicTransport()))}
        out = json.loads(
            tools["sic_resolve_dispute"].forward(task_id="1", worker_share_bps="0")
        )
        self.assertTrue(out["dryRun"])
        self.assertEqual(out["wouldCall"], "sic_resolve")


if __name__ == "__main__":
    unittest.main()

class TestUnknownToolDeny(unittest.TestCase):
    def test_unknown_tool_denied_before_transport(self):
        from sic_smolagents.client import ALL_TOOLS
        self.assertEqual(len(ALL_TOOLS), 15)
        class _Boom:
            def call_tool(self, n, a): raise AssertionError("transport touched")
        c = SicMcpClient(transport=_Boom())
        with self.assertRaises(Exception):
            c._call("sic_evil_injected", {})

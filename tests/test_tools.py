import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from sic_smolagents import MockSicTransport, SicConfig, SicMcpClient, make_tools  # noqa: E402
from sic_smolagents.safety import SafetyError  # noqa: E402

FAKE_KEY = "0x" + "ab" * 32
WORKER = "0x" + "34" * 20


def dry_client(transport=None):
    return SicMcpClient(config=SicConfig.from_env({}), transport=transport or MockSicTransport())


def armed_client(transport):
    config = SicConfig(chain_id=31337, allow_writes=True, private_key=FAKE_KEY)
    return SicMcpClient(config=config, transport=transport)


class TestDryRunDefault(unittest.TestCase):
    def test_write_tools_never_touch_transport_in_dry_run(self):
        transport = MockSicTransport()
        client = dry_client(transport)
        results = [
            client.sic_post_task(spec="do a thing", amount_usdc="1"),
            client.sic_claim_task("1"),
            client.sic_submit_result("1", "done"),
            client.sic_accept_task("1"),
            client.sic_refund_task("1"),
        ]
        for result in results:
            self.assertTrue(result["dryRun"])
            self.assertFalse(result["writesEnabled"])
        self.assertEqual(transport.calls, [])  # nothing was sent anywhere

    def test_dry_run_preview_shows_exact_call(self):
        client = dry_client()
        preview = client.sic_post_task(
            spec="summarize", amount_usdc="1.5", worker=WORKER
        )
        self.assertEqual(preview["wouldCall"], "sic_post_task")
        self.assertEqual(preview["call"], "postAndAssign")
        self.assertEqual(preview["amount"], "1500000")
        self.assertEqual(preview["amountUsdc"], "1.500000")
        self.assertEqual(preview["worker"], WORKER)

    def test_cap_rejected_even_in_dry_run(self):
        client = dry_client()
        with self.assertRaises(SafetyError):
            client.sic_post_task(spec="too big", amount_usdc="5.000001")

    def test_mainnet_write_refused_before_transport(self):
        transport = MockSicTransport()
        config = SicConfig(
            chain_id=8453, allow_writes=True, private_key=FAKE_KEY
        )  # no SIC_MAINNET opt-in
        client = SicMcpClient(config=config, transport=transport)
        with self.assertRaises(SafetyError):
            client.sic_post_task(spec="x", amount_usdc="1")
        with self.assertRaises(SafetyError):
            client.sic_config()
        self.assertEqual(transport.calls, [])


class TestArmedLoopAgainstMock(unittest.TestCase):
    def test_full_hire_and_pay_loop_exact_deltas(self):
        transport = MockSicTransport(poster_balance=10_000_000)
        client = armed_client(transport)
        before = dict(transport.balances)

        quote = client.sic_quote(amount_usdc="1")
        self.assertEqual(quote["fee"], "5000")
        self.assertEqual(quote["workerNet"], "995000")

        posted = client.sic_post_task(spec="summarize", amount_usdc="1")
        self.assertFalse(posted["dryRun"])
        task_id = posted["taskId"]

        self.assertEqual(client.sic_read_task(task_id)["status"], "Open")
        self.assertEqual(client.sic_claim_task(task_id)["status"], "Claimed")
        self.assertEqual(
            client.sic_submit_result(task_id, "done")["status"], "Submitted"
        )
        accepted = client.sic_accept_task(task_id)
        self.assertEqual(accepted["status"], "Paid")
        self.assertEqual(accepted["workerNet"], "995000")

        deltas = {k: transport.balances[k] - before[k] for k in before}
        self.assertEqual(
            deltas, {"poster": -1_000_000, "worker": 995_000, "treasury": 5_000}
        )
        self.assertEqual(transport.escrow_locked, 0)
        self.assertEqual(client.sic_read_task(task_id)["status"], "Paid")

    def test_refund_returns_full_amount_no_fee(self):
        transport = MockSicTransport(poster_balance=10_000_000)
        client = armed_client(transport)
        posted = client.sic_post_task(spec="x", amount_usdc="2", worker=WORKER)
        self.assertEqual(client.sic_refund_task(posted["taskId"])["status"], "Refunded")
        self.assertEqual(transport.balances["poster"], 10_000_000)
        self.assertEqual(transport.balances["treasury"], 0)

    def test_key_never_appears_in_results(self):
        transport = MockSicTransport()
        client = armed_client(transport)
        blob = json.dumps(
            [
                client.sic_config(),
                client.sic_post_task(spec="x", amount_usdc="1"),
                client.sic_list_tasks(),
            ]
        )
        self.assertNotIn("abab", blob)


class TestSmolagentsToolSurface(unittest.TestCase):
    def test_fifteen_tools_with_names_descriptions_inputs(self):
        tools = make_tools(dry_client())
        self.assertEqual(
            [t.name for t in tools],
            [
                "sic_config",
                "sic_quote",
                "sic_list_tasks",
                "sic_read_task",
                "sic_post_task",
                "sic_claim_task",
                "sic_submit_result",
                "sic_accept_task",
                "sic_refund_task",
                "sic_preview_resolve",
                "sic_assign_worker",
                "sic_dispute_task",
                "sic_cancel_task",
                "sic_finalize_task",
                "sic_resolve_dispute",
            ],
        )
        for tool in tools:
            self.assertTrue(tool.description)
            self.assertEqual(tool.output_type, "string")
            self.assertIsInstance(tool.inputs, dict)

    def test_tool_forward_returns_json_string_dry_run(self):
        tools = {t.name: t for t in make_tools(dry_client(MockSicTransport()))}
        out = json.loads(tools["sic_post_task"].forward(spec="x", amount_usdc="1"))
        self.assertTrue(out["dryRun"])
        quote = json.loads(tools["sic_quote"].forward(amount_usdc="1"))
        self.assertEqual(quote["workerNet"], "995000")


if __name__ == "__main__":
    unittest.main()

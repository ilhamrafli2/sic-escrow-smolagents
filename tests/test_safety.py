import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from sic_smolagents.safety import (  # noqa: E402
    SafetyError,
    SicConfig,
    assert_distinct_keys,
    format_base_units,
    parse_amount_base_units,
    parse_task_id,
    parse_usdc_to_base_units,
    redact_secrets,
    validate_worker_address,
)

FAKE_KEY = "0x" + "ab" * 32


class TestAmounts(unittest.TestCase):
    def test_decimal_to_base_units(self):
        self.assertEqual(parse_usdc_to_base_units("1"), 1_000_000)
        self.assertEqual(parse_usdc_to_base_units("1.5"), 1_500_000)
        self.assertEqual(parse_usdc_to_base_units("0.000001"), 1)

    def test_rejects_floats_and_garbage(self):
        for bad in ("1.0000001", "-1", "1e3", "abc", "", "1.5.2"):
            with self.assertRaises(SafetyError):
                parse_usdc_to_base_units(bad)

    def test_amount_xor_amount_usdc(self):
        with self.assertRaises(SafetyError):
            parse_amount_base_units("1000000", "1")
        with self.assertRaises(SafetyError):
            parse_amount_base_units(None, None)
        with self.assertRaises(SafetyError):
            parse_amount_base_units("0", None)
        self.assertEqual(parse_amount_base_units("1000000", None), 1_000_000)

    def test_format_round_trip(self):
        self.assertEqual(format_base_units(995_000), "0.995000")
        self.assertEqual(format_base_units(-1_000_000), "-1.000000")


class TestValidation(unittest.TestCase):
    def test_task_id(self):
        self.assertEqual(parse_task_id("7"), "7")
        for bad in ("0", "-1", "x", ""):
            with self.assertRaises(SafetyError):
                parse_task_id(bad)

    def test_worker_address(self):
        good = "0x" + "12" * 20
        self.assertEqual(validate_worker_address(good), good)
        for bad in ("0x123", "12" * 20, ""):
            with self.assertRaises(SafetyError):
                validate_worker_address(bad)


class TestConfigGates(unittest.TestCase):
    def test_defaults_are_dry_run_local(self):
        config = SicConfig.from_env({})
        self.assertFalse(config.allow_writes)
        self.assertFalse(config.writes_armed)
        self.assertEqual(config.chain_id, 31337)
        self.assertEqual(config.max_task_base_units, 5_000_000)
        config.assert_network_allowed()  # local chain: fine

    def test_mainnet_refused_without_opt_in(self):
        for env in (
            {"SIC_CHAIN_ID": "8453"},
            {"SIC_RPC_URL": "https://mainnet.base.org"},
        ):
            config = SicConfig.from_env(env)
            with self.assertRaises(SafetyError):
                config.assert_network_allowed()

    def test_mainnet_allowed_only_with_explicit_opt_in(self):
        config = SicConfig.from_env(
            {"SIC_CHAIN_ID": "8453", "SIC_MAINNET": "true"}
        )
        config.assert_network_allowed()

    def test_writes_need_flag_and_key(self):
        self.assertFalse(
            SicConfig.from_env({"SIC_MCP_ALLOW_WRITES": "true"}).writes_armed
        )
        self.assertFalse(
            SicConfig.from_env({"SIC_PRIVATE_KEY": FAKE_KEY}).writes_armed
        )
        self.assertTrue(
            SicConfig.from_env(
                {"SIC_MCP_ALLOW_WRITES": "true", "SIC_PRIVATE_KEY": FAKE_KEY}
            ).writes_armed
        )

    def test_spend_cap(self):
        config = SicConfig.from_env({"SIC_MCP_MAX_TASK_USDC": "5"})
        config.assert_amount_within_cap(5_000_000)
        with self.assertRaises(SafetyError):
            config.assert_amount_within_cap(5_000_001)

    def test_child_env_never_arms_writes_in_dry_run(self):
        config = SicConfig.from_env({"SIC_PRIVATE_KEY": FAKE_KEY})
        env = config.child_env()
        self.assertEqual(env["SIC_MCP_ALLOW_WRITES"], "false")
        self.assertNotIn("SIC_MAINNET", env)

    def test_key_not_in_repr_and_redacted(self):
        config = SicConfig.from_env({"SIC_PRIVATE_KEY": FAKE_KEY})
        self.assertNotIn("abab", repr(config))
        leaked = f"error signing with {FAKE_KEY} and {FAKE_KEY[2:]}"
        self.assertNotIn("abab", config.redact(leaked))
        self.assertEqual(redact_secrets("nothing", [""]), "nothing")

    def test_distinct_keys(self):
        assert_distinct_keys(FAKE_KEY, "0x" + "cd" * 32)
        with self.assertRaises(SafetyError):
            assert_distinct_keys(FAKE_KEY, FAKE_KEY)
        with self.assertRaises(SafetyError):
            assert_distinct_keys("", FAKE_KEY)


if __name__ == "__main__":
    unittest.main()

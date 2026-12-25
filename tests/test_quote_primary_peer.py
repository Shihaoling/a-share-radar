"""Only the configured primary may receive a request, including on failure."""
import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from pipeline import data_service as gate
from pipeline.equity_data import DailyClient
from pipeline.stock_api import _Client, _Failure

PRIMARY = "ac" * 28
LEGACY = "bd" * 28
API = "rt_idx_k"
NOW = datetime(2026, 12, 18, 2, 30, tzinfo=timezone.utc)


class PrimaryOnlyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.state = base / "gate.json"
        self.token = base / "primary-data-token"
        self.token.write_text(PRIMARY)
        (base / "sxdata-token").write_text(LEGACY)
        env = patch.dict(os.environ, {
            "CREDENTIALS_DIRECTORY": str(base),
            "STOCK_API_TOKEN": LEGACY,
            "RADAR_SERVICE_GATE_FILE": str(self.state),
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        transport = patch("urllib.request.build_opener")
        self.open = transport.start().return_value.open
        self.addCleanup(transport.stop)
        self.reply = Mock(status=200, headers={})
        self.reply.geturl.return_value = gate.PRIMARY_ENDPOINT
        self.reply.read.return_value = b'{"code":0,"data":{"fields":[],"items":[]}}'
        self.open.return_value = nullcontext(self.reply)

    def check_single_call(self):
        self.open.assert_called_once()
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, gate.PRIMARY_ENDPOINT)
        self.assertEqual(json.loads(request.data)["token"], PRIMARY)
        self.assertEqual(json.loads(self.state.read_text())["last_route"], "primary")

    def check_failure(self):
        with self.assertRaises(_Failure):
            _Client(LEGACY, {}, NOW).request(API, {})
        self.check_single_call()

    def test_timeout(self):
        self.open.side_effect = TimeoutError()
        self.check_failure()

    def test_http_rate_limit(self):
        self.reply.status = 429
        self.check_failure()
        self.assertGreater(gate.gate_delay(API)[0], 0)

    def test_permission_error(self):
        self.reply.read.return_value = b'{"code":-2001}'
        self.check_failure()

    def test_invalid_payload(self):
        self.reply.read.return_value = b'{'
        self.check_failure()

    def test_redirect_rejected(self):
        self.reply.geturl.return_value = "https://other.invalid/"
        self.check_failure()

    def test_empty_result_does_not_trigger_fallback(self):
        self.assertEqual(_Client(LEGACY, {}, NOW).request(API, {}), [])
        self.check_single_call()

    def test_missing_mount_cannot_use_old_token_or_environment(self):
        self.token.unlink()
        os.environ["PRIMARY_DATA_TOKEN"] = PRIMARY
        with self.assertRaisesRegex(_Failure, "primary_not_configured"):
            _Client(LEGACY, {}, NOW).request(API, {})
        with self.assertRaisesRegex(_Failure, "primary_not_configured"):
            DailyClient(LEGACY).request("2026-12-18")
        self.open.assert_not_called()

    def test_standalone_accepts_only_explicit_primary(self):
        del os.environ["CREDENTIALS_DIRECTORY"]
        self.assertFalse(gate.primary_token())
        os.environ["PRIMARY_DATA_TOKEN"] = PRIMARY
        self.assertEqual(gate.primary_token(), PRIMARY)
        os.environ["RADAR_EXPECTED_PRIMARY_KEY_SHA256"] = "0" * 64
        self.assertFalse(gate.primary_token())

    def test_disabled_api_and_alternate_endpoint_never_sent(self):
        with self.assertRaises(_Failure):
            _Client(PRIMARY, {}, NOW).request("rt_sw_k", {})
        with self.assertRaisesRegex(_Failure, "invalid_endpoint"):
            _Client(PRIMARY, {"endpoint": "https://other.invalid/"}, NOW)
        self.open.assert_not_called()

    def test_old_cooldown_does_not_change_primary_gate(self):
        self.state.write_text(json.dumps({"host_until": 4102444800, "host_code": "rate_limited"}))
        self.assertEqual(gate.gate_delay(API)[0], 0)
        gate.failed(API, 60, host=True)
        self.assertGreater(gate.gate_delay(API)[0], 0)
        self.open.assert_not_called()

    def test_cannot_reserve_a_secondary_route(self):
        with self.assertRaises(ValueError):
            gate.reserve_request(API, 5, 20, primary=False)
        self.assertFalse(self.state.exists())

    def test_no_service_mounts_legacy_credentials(self):
        root = Path(__file__).resolve().parents[1] / "deploy" / "tencent-preview"
        files = [*root.glob("*.service"), *root.glob("*.service.d/*.conf")]
        self.assertTrue(files)
        for unit in files:
            self.assertNotIn("sxdata-token", unit.read_text(), unit.name)

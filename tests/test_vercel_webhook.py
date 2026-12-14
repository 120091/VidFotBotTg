import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.telegram import _authorized as webhook_authorized, _secret_name
from api.cron import _authorized as cron_authorized


class VercelWebhookAuthTests(unittest.TestCase):
    def test_route_selects_separate_secrets(self):
        self.assertEqual(_secret_name("pay"), "PAY_WEBHOOK_SECRET")
        self.assertEqual(_secret_name("12345"), "MAIN_WEBHOOK_SECRET")
        self.assertIsNone(_secret_name("unknown"))

    def test_webhook_secrets_are_compared_and_missing_secret_rejected(self):
        with patch.dict(os.environ, {
            "MAIN_WEBHOOK_SECRET": "main-secret",
            "PAY_WEBHOOK_SECRET": "pay-secret",
        }):
            self.assertTrue(webhook_authorized("12345", "main-secret"))
            self.assertFalse(webhook_authorized("12345", "pay-secret"))
            self.assertTrue(webhook_authorized("pay", "pay-secret"))
            self.assertFalse(webhook_authorized("pay", ""))
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(webhook_authorized("pay", "anything"))

    def test_cron_requires_bearer_secret(self):
        with patch.dict(os.environ, {"CRON_SECRET": "cron-secret"}):
            self.assertTrue(cron_authorized("Bearer cron-secret"))
            self.assertFalse(cron_authorized("cron-secret"))
            self.assertFalse(cron_authorized("Bearer wrong"))
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(cron_authorized("Bearer anything"))


if __name__ == "__main__":
    unittest.main()

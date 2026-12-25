"""Removing readings must not erase user data or leave a paid endpoint."""
from unittest.mock import patch

from lab_case import ServiceCase


class RemovedInterpretations(ServiceCase):
    def test_offline_home_preserves_legacy_rows(self):
        old = self.store.put("dashboard_readings", "previous", {"model": "offline"})
        with patch.object(self.app.state.chat, "run", side_effect=AssertionError("model request")):
            path = "/api/dashboard/interpret"
            self.assertFalse(any(getattr(r, "path", None) == path for r in self.app.routes))
            # A mounted frontend rejects POST to unmatched static paths with 405.
            self.assertIn(self.api.post(path, json={}).status_code, (404, 405))
            home = self.api.get("/api/dashboard").json()
            self.assertIn("risks", home)
            self.assertNotIn("readings", home)
            self.assertNotIn("brief", home)
            self.assertEqual(old, self.store.get("dashboard_readings", "previous"))

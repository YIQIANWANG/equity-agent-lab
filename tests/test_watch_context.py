from lab_case import ServiceCase


class WatchContext(ServiceCase):
    def test_stale_context_never_silently_changes(self):
        row = {"symbol": "600001.SH", "reason": "关注收入结构", "metrics": ["price"], "invalid_if": "需求假设失效"}
        item = self.api.post("/api/watch", json=row).json()
        data = {"title": "研究", "context": {"kind": "watch", "id": item["id"], "rev": item["rev"]}}
        session = self.api.post("/api/sessions", json=data).json()
        self.assertIn("600001.SH", session["context"]["label"])
        url = "/api/sessions/" + session["id"]
        received = []

        async def capture(message, resume, emit, approve):
            received.append(message)
        self.app.state.chat.run = capture
        self.api.post(url + "/turns", json={"request_id": "first", "message": "分析"}).raise_for_status()
        self.api.get(url + "/events").raise_for_status()
        self.assertIn(row["reason"], received[0])
        self.assertNotIn("quote_time", received[0])
        self.api.post("/api/watch/" + item["id"] + "/delete", json={"rev": item["rev"]}).raise_for_status()
        self.api.post("/api/watch", json=row).raise_for_status()
        self.assertEqual(self.api.post("/api/sessions", json=data).status_code, 409)
        result = self.api.post(url + "/turns", json={"request_id": "second", "message": "继续"})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(len(received), 1)

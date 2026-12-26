"""Exercise HTTP, dispatch and Route.runner together. Only replace the SDK boundary."""
import json
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench import dispatch, models, runtime

ROOT = dispatch.ROOT
FINANCE = "financial-analysis"
VALUE = "valuation"


class AgentModels(ServiceCase):
    def setUp(self):
        super().setUp()
        self.catalog = self.app.state.chat.catalog
        for name, rates in [("base", (1, 1)), ("session", (2, 4)),
                            ("finance", (10, 20)), ("unpriced", (None, None))]:
            provider = "expert" if name == "finance" else "ordinary"
            spec = models.FileModel(provider=provider, model=name, input_rate=rates[0], output_rate=rates[1])
            self.catalog._register(spec, "file")
        self.ids_by_name = {route.model: route.id for route in self.catalog.routes.values()}
        self.calls = []
        self.missing_usage = None
        sdk = patch.object(runtime, "run", self.respond)
        sdk.start()
        self.addCleanup(sdk.stop)
        self.configure({FINANCE: "finance"})

    async def respond(self, prompt, resume, emit, approve, *, route, **options):
        name, model = emit.agent_id, route[1]
        self.calls.append((name, model, resume, prompt))
        emit.activity(model=True)
        if name is None:
            emit("delta", json.dumps({"agents": [FINANCE, VALUE]}))
        else:
            if not options.get("review"):
                emit("session", f"private-{name}-{model}")
            emit("delta", "已核对" + name)
        if model == self.missing_usage:
            return
        # Cumulative samples, including untrusted metadata. Only the last sample counts.
        emit("usage", {"input_tokens": 1, "output_tokens": 1})
        incoming, read = (200, 150) if model == "finance" else (100, 40)
        counts = {"input_tokens": incoming, "output_tokens": incoming // 10,
                  "cache_read_tokens": read, "cache_write_tokens": 0, "uncached_input_tokens": incoming - read}
        attempt = dict(counts, step=1, retry=0, status="done", agent_id="private-raw", model="private-raw")
        emit("usage", dict(counts, attempts=[attempt], breakdown=[{"model": "private-raw"}]))

    def post(self, path, **body):
        result = self.api.post("/api/" + path, json=body)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def configure(self, overrides):
        catalog = self.api.get("/api/models").json()
        defaults = dict.fromkeys(dispatch.roster())
        defaults[ROOT] = self.ids_by_name["base"]
        defaults.update({agent: self.ids_by_name[name] for agent, name in overrides.items()})
        self.post("models/defaults", defaults=defaults, rev=catalog["rev"])

    def create(self, **fields):
        row = self.post("sessions", title="跨模型追问", auto_dispatch=True, **fields)
        self.path = "sessions/" + row["id"]
        return row

    def turn(self, message, request="first"):
        self.post(self.path + "/turns", message=message, request_id=request)
        event = json.loads(self.api.get("/api/" + self.path + "/events").text.splitlines()[-1])
        self.assertEqual(event["type"], "done", event)
        return event["usage"]

    def test_reconfigure_while_chatting_keeps_session_routes_and_resume_boundaries(self):
        body = {"request_id": "start", "model_id": self.ids_by_name["session"], "model_rev": self.catalog.rev}
        old = self.create(**body)
        self.assertEqual(old["agent_models"], {FINANCE: self.ids_by_name["finance"]})
        self.turn("请记住代号石竹，门槛 16%")
        self.turn("核对现金流", "two")
        self.configure({VALUE: "finance"})
        stale = self.api.post("/api/sessions", json={
            "title": "旧页面", "model_rev": body["model_rev"], "auto_dispatch": True})
        self.assertEqual(stale.status_code, 409)
        replay = self.create(**body)
        self.assertEqual((replay["id"], replay["agent_models"]), (old["id"], old["agent_models"]))
        self.turn("估值呢", "three")
        fourth = self.turn("门槛改为 20%，再看净利润", "four")
        self.turn("复述代号和门槛", "five")
        self.turn("再详细些", "six")
        self.assertEqual([c[:3] for c in self.calls], [
            (ROOT, "session", None), (FINANCE, "finance", None), (VALUE, "session", None),
            (FINANCE, "finance", f"private-{FINANCE}-finance"),
            (ROOT, "session", f"private-{ROOT}-session"), (ROOT, "session", f"private-{ROOT}-session")])
        self.assertIn("石竹", self.calls[2][3])
        self.assertIn("估值呢", self.calls[3][3])
        self.assertNotIn("核对现金流", self.calls[3][3])
        self.assertIn("20%", self.calls[4][3])
        self.assertNotIn("会话摘录", self.calls[5][3])
        self.assertEqual((fourth["model"], fourth["cost_usd"]), ("finance", .0024))
        ledger = self.api.get("/api/usage").json()["items"]
        self.assertEqual(len(ledger), 6)
        for field, total in [("input_tokens", 800), ("output_tokens", 80), ("cache_read_tokens", 460)]:
            self.assertEqual(sum(row[field] for row in ledger), total)
        self.assertAlmostEqual(sum(row["cost_usd"] for row in ledger), .00576)
        self.create()
        self.turn("核对现金流")
        self.turn("估值呢", "two")
        self.assertEqual([c[:3] for c in self.calls[-2:]], [(FINANCE, "base", None), (VALUE, "finance", None)])
        self.assertNotIn("石竹", self.calls[-1][3])

    def test_plan_helpers_and_answer_charge_once_at_their_actual_rates(self):
        self.create(model_id=self.ids_by_name["session"])
        message = "请核对现金流和估值"
        usage = self.turn(message)
        self.assertEqual(self.turn(message), usage)
        self.assertEqual(len(self.calls), 4)
        parts = usage["breakdown"]
        self.assertEqual([(p["phase"], p["agent_id"], p["provider"], p["model"]) for p in parts], [
            ("plan", ROOT, "ordinary", "session"), ("assist", FINANCE, "expert", "finance"),
            ("assist", VALUE, "ordinary", "session"), ("answer", ROOT, "ordinary", "session")])
        self.assertEqual([p["cost_usd"] for p in parts], [.00024, .0024, .00024, .00024])
        self.assertAlmostEqual(usage["cost_usd"], .00312)
        self.assertTrue(usage["estimated"])
        self.assertEqual((usage["input_tokens"], usage["output_tokens"], usage["cache_read_tokens"],
                          usage["cache_hit_pct"], len(usage["attempts"])), (500, 50, 270, 54, 4))
        self.assertEqual(self.api.get("/api/usage").json()["items"], [usage])
        self.assertNotIn("private-", str(self.store.all("usage")) + str(usage))

    def test_missing_price_or_incomplete_sample_never_charges_all_at_root_rate(self):
        self.configure({FINANCE: "unpriced"})
        self.create()
        known = self.turn("请核对现金流和估值")
        self.assertEqual(known["input_tokens"], 400)
        self.assertIsNone(known["cost_usd"])
        self.missing_usage = "unpriced"
        unknown = self.turn("请核对现金流和估值", "again")
        self.assertIsNone(unknown["input_tokens"])
        self.assertIsNone(unknown["cost_usd"])
        self.assertIsNone(unknown["cache_hit_pct"])

    def test_unavailable_explicit_expert_does_not_fall_back_to_session_model(self):
        self.create()
        self.catalog.routes.pop(self.ids_by_name["finance"])
        self.turn("估值呢")
        response = self.api.post("/api/" + self.path + "/turns", json={"message": "核对现金流", "request_id": "two"})
        self.assertEqual(response.status_code, 200)
        event = json.loads(self.api.get("/api/" + self.path + "/events").text.splitlines()[-1])
        self.assertEqual(event["type"], "error")
        self.assertIn("财务分析", event["text"])
        self.assertEqual([c[:2] for c in self.calls], [(VALUE, "base")])
        self.assertEqual(len(self.store.all("usage")), 1)

    def test_old_automatic_session_does_not_move_its_resume_to_new_expert_provider(self):
        self.store.put("sessions", "existing", {
            "title": "已有会话", "agent_id": ROOT, "auto_dispatch": True,
            "model_id": self.ids_by_name["session"], "resume_agent": FINANCE, "resume": "private-previous"})
        self.path = "sessions/existing"
        self.turn("核对净利润")
        self.assertEqual(self.calls[0][:3], (FINANCE, "session", "private-previous"))

    def test_isolated_answer_uses_explicit_model_without_overwriting_live_context(self):
        self.create()
        self.turn("核对现金流")
        self.turn("不要联网，按上文解释财报里的代号青竹", "isolated")
        self.turn("再看财务", "resume")
        self.assertEqual([c[:3] for c in self.calls], [
            (FINANCE, "finance", None), (FINANCE, "finance", None),
            (FINANCE, "finance", f"private-{FINANCE}-finance")])
        self.assertIn("青竹", self.calls[-1][3])
        self.assertNotIn("核对现金流", self.calls[-1][3])

    def test_material_entry_cannot_bypass_dispatch_with_a_fixed_specialist(self):
        self.configure({"strategy-research": "finance"})
        source = {"kind": "strategy", "id": self.ids[0]}
        for endpoint in ("sessions/preview", "sessions"):
            row = self.post(endpoint, title="策略材料", context=source, auto_dispatch=False,
                            agent_id="strategy-research")
            self.assertEqual((row["agent_id"], row["model_id"]), (ROOT, self.ids_by_name["base"]))
            self.assertTrue(row["auto_dispatch"])
        self.path = "sessions/" + row["id"]
        self.turn("请把已有材料整理成研究提纲")
        self.assertEqual([c[:2] for c in self.calls], [(ROOT, "base")])

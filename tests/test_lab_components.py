"""Workstation strategy upgrades keep old replay, associations and chat bindings."""
from lab_case import ServiceCase
from validation_fixture import portfolio, single, validation_fixture
from equity_agent_lab.workbench.context import resolve
from equity_agent_lab.workbench.store import Store
from equity_agent_lab.workbench.strategies import matches


class ComponentVersions(ServiceCase):
    def setUp(self):
        super().setUp()
        self.legacy = self.api.get("/api/strategies").json()[-1]
        self.body = {k: v for k, v in self.legacy.items() if k != "id"}
        self.body.update(schema_version=2, version=2, market={}, universe={}, factors={},
                         risk={"stop_loss_pct": 2}, execution={"timing": "next_open", "on_blocked": "defer"})

    def post(self, url, body):
        response = self.api.post(url, json=body)
        response.raise_for_status()
        return response.json()

    def linked(self, spec):
        response = self.api.get(f'/api/strategies/{spec["id"]}/records')
        response.raise_for_status()
        return {row["id"] for row in response.json()}

    def test_conflicts_never_create_or_overwrite_versions(self):
        for conflict in [dict(risk={"max_position_pct": 40}), dict(factors={"lookback": 2, "min_pct": 0})]:
            result = self.api.post("/api/strategies", json={**self.body, **conflict})
            self.assertEqual(result.status_code, 400)
        self.assertEqual([row["id"] for row in self.api.get("/api/strategies").json()], self.ids)
        new = self.post("/api/strategies", self.body)
        self.assertEqual(self.api.post("/api/strategies", json=dict(self.body, risk={})).status_code, 409)
        self.post("/api/strategies", dict(self.body, version=3, risk={}))
        persisted = Store(self.root)
        for spec in (self.legacy, new):
            self.assertEqual(resolve(persisted, "strategy", spec["id"])[1], spec)

    @validation_fixture()
    def test_saved_runs_replay_and_link_only_to_the_exact_component_definitions(self):
        def run_single(spec):
            return self.post("/api/validation", dict(single(), strategies=[spec["id"]], save=True))

        original = run_single(self.legacy)
        new = self.post("/api/strategies", self.body)
        result = run_single(new)
        self.assertEqual(result, run_single(new))
        self.assertEqual(original, run_single(self.legacy))
        self.assertNotEqual(original["id"], result["id"])
        self.assertEqual(result["traces"][0]["orders"][1]["trigger"], "stop_loss")
        summary = self.api.get("/api/records/" + result["id"]).json()
        self.assertEqual(summary["strategy"], self.body)
        self.assertFalse(matches(summary, dict(new, risk={"stop_loss_pct": 3})))
        mixed = self.post("/api/validation", dict(portfolio(), save=True,
                                                  strategies=[self.legacy["id"], new["id"]]))
        self.assertEqual(self.linked(self.legacy), {original["id"], mixed["id"]})
        self.assertEqual(self.linked(new), {result["id"], mixed["id"]})
        self.assertFalse(matches(mixed["summary"], dict(new, execution={"timing": "next_open",
                                                                       "on_blocked": "cancel"})))

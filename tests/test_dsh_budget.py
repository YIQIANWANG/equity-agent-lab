"""Offline checks of the actual workbench policy, without a model or user profile."""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from equity_agent_lab.workbench import research_cli

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node"), "Node is required for the DSH policy harness")
class TurnBudgetTests(unittest.TestCase):
    def test_budget_counts_dispatches_retries_and_parallel_batches_per_turn(self):
        script = """
import assert from "node:assert/strict";
import { apply as configure } from "./integrations/dsh/research-policy.mjs";
const apply = (ctx, options) => configure(ctx, {cli: {root:process.cwd(),commands:COMMANDS}, ...options});
const hooks = new Map();
const ctx = {tools:{register:()=>{}}, on: (key, handler) => hooks.set(key, handler)};
apply(ctx, {tools:["records"], skills:["stock-analysis"]});
const event = type => hooks.get("session/event")({}, {type});
let models = 0, tools = 0;
const stream = () => hooks.get("llm/stream")({}, () => ++models);
const dispatch = async name => hooks.get("tools/execute")({name}, async () => ++tools);
const start = () => event("turn/start");
start();
for (let i = 0; i < 12; i++) {
  event(i % 2 ? "step/start" : "llm/retry-started");
  assert.equal(stream(), i + 1);
}
assert.throws(stream, /EAL_MODEL_BUDGET/);
assert.throws(stream, /EAL_MODEL_BUDGET/);
assert.equal(models, 12);
event("turn/end");
start();
assert.equal(stream(), 13);
const calls = Array.from({length: 30}, (_, i) =>
  dispatch(i % 2 ? "skill" : "eal_records"));
const results = await Promise.allSettled(calls);
assert.equal(tools, 24);
for (const x of results.slice(24)) assert.match(x.reason.message, /EAL_TOOL_BUDGET/);
assert.throws(stream, /EAL_TOOL_BUDGET/);
assert.equal(models, 13);
event("step/start");
await assert.rejects(dispatch("skill"), /EAL_TOOL_BUDGET/);
event("turn/end");
start();
assert.equal(stream(), 14);
assert.equal(await dispatch("skill"), 25);
const limits = {tools:["records"], skills:["stock-analysis"], modelLimit:1, toolLimit:0};
assert.throws(() => apply(ctx, {...limits, modelLimit:13}));
assert.throws(() => apply(ctx, {...limits, toolLimit:25}));
apply(ctx, limits);
start();
assert.equal(stream(), 15);
assert.throws(stream, /EAL_MODEL_BUDGET/);
await assert.rejects(dispatch("skill"), /EAL_TOOL_BUDGET/);
for (const config of [{probe:true}, {reviewSha256:"b".repeat(64)}]) {
  hooks.clear();
  apply(ctx, config);
  assert.equal(hooks.has("session/event"), false);
  assert.equal(hooks.has("tools/execute"), false);
  assert.equal((await hooks.get("tools/pre-execute")({})).kind, "deny");
}
"""
        script = "const COMMANDS=" + json.dumps(research_cli.TOOLS) + ";\n" + script
        test = subprocess.run([shutil.which("node"), "--input-type=module", "-"], cwd=ROOT,
                              input=script, env={"PATH": os.defpath}, text=True,
                              capture_output=True, check=False, timeout=10)
        self.assertEqual(test.returncode, 0, test.stderr)

import test from "node:test";
import assert from "node:assert/strict";
import {mkdtempSync, rmSync, cpSync, writeFileSync, readFileSync, symlinkSync, unlinkSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {pathToFileURL} from "node:url";
import {apply, definitions} from "../integrations/dsh/equity-presets/index.mjs";

const standard = [
  {id:"persona",config:{prefix:"standard"}},
  {id:"tool-subagent",config:{provider:"spawn",modelSelection:true}},
  {id:"tool-subagent-fork",config:{provider:"fork"}},
  {id:"tool-bash",disabled:true},
  {id:"tool-web",config:{fetch:false}},
];
function fixture(t) {
  const dir = mkdtempSync(join(tmpdir(), "eal-plugin-"));
  t.after(() => rmSync(dir, {recursive:true,force:true}));
  cpSync("agents", join(dir, "agents"), {recursive:true});
  const file = "integrations/dsh/equity-presets";
  cpSync(file, join(dir,file), {recursive:true});
  return {dir, url:pathToFileURL(join(dir,file,"index.mjs")).href};
}

test("preserve Standard restrictions and pass the six specialists only to spawn", async () => {
  const original = structuredClone(standard);
  const roles = definitions(standard);
  const pub = [];
  const row = {id:"preset-standard",config:{id:"standard", plugins:standard}};
  const ctx = {fiber:{entry:{parent:{data:[row]}}}, agentPresets:{register:async r=>{
    pub.push(r.id);
    return () => pub.splice(pub.indexOf(r.id),1);
  }}};
  const disposers = [];
  for await (const release of apply(ctx)) disposers.push(release);
  assert.deepEqual(pub, roles.map(r=>r.id));
  assert.equal(roles.length,6);
  for (const role of roles) {
    const [,spawn,...rest] = role.plugins;
    assert.deepEqual(spawn.config.allowedAgentPresets,pub);
    assert.deepEqual(rest,original.slice(2));
    assert.equal(spawn.config.modelSelection,true);
    const prefix = role.plugins[0].config.prefix;
    assert.ok(prefix.includes(".venv/bin/python -B -m equity_agent_lab.workbench.research_cli"));
    for (const action of ["stock_lookup","stock_research","stock_backtest","strategies","records","shared_reports"])
      assert.ok(prefix.includes(action));
    assert.ok(prefix.includes("--strategy-id"));
  }
  disposers.forEach(release=>release());
  assert.equal(pub.length,0);
  assert.deepEqual(standard,original);
  const restricted = structuredClone(standard);
  restricted[1].config.allowedAgentPresets = ["local"];
  assert.deepEqual(definitions(restricted)[0].plugins[1], restricted[1]);
  assert.throws(()=>definitions([]));
});

test("reopening reads the linked checkout, rejects path traversal and linked prompts", async t => {
  const {dir,url} = fixture(t);
  const api = await import(url);
  const path = join(dir,"agents/valuation/prompt.md");
  const selected = () => api.definitions(standard).find(r=>r.id==="eal-valuation");
  const original = selected().description;
  writeFileSync(path,"新提示语");
  assert.notEqual(original, selected().description);
  assert.match(selected().plugins[0].config.prefix,/新提示语/);
  unlinkSync(path);
  symlinkSync("../risk-review/prompt.md",path);
  assert.throws(selected,/角色文件/);
  const parent = join(dir,"agents/investment-assistant/preset.yml");
  const data = JSON.parse(readFileSync(parent));
  data.children[0] = "../outside";
  writeFileSync(parent,JSON.stringify(data));
  assert.throws(selected,/角色目录/);
});

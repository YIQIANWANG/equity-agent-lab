// DSH 0.3.0-rc.2 ToolRuntime hook. Admit only read-only operations with known arguments.
export const name = "equity-research-policy";
export const inject = ["tools", "skills"];

const optionalSkills = new Set([
  "investing-market-data", "investing-company-research", "investing-industry-research",
  "investing-valuation", "investing-options", "investing-commodity-futures",
]);
const queries = new Set([
  "mcp__equity-lab__records",
  "mcp__equity-lab__strategies",
  "mcp__equity-lab__replay",
]);
const denied = { kind: "deny", reason: "该操作不在工作台研究权限内。" };
const inventory = new Set([...queries, "mcp__equity-lab__sample", "skill",
  "mcp__equity-lab__stock_lookup", "mcp__equity-lab__stock_research", "mcp__equity-lab__stock_backtest"]);
const scopes = new Set(["overview", "quote", "history", "financials", "announcements", "news", "valuation"]);

function exact(items, allowed) {
  const names = new Set(items.map(item => item.name));
  return items.length === allowed.size && [...allowed].every(name => names.has(name));
}

function date(value) {
  return typeof value === "string" && /^(?!0000)\d{4}-\d{2}-\d{2}$/.test(value)
    && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value;
}

function symbol(value) {
  return typeof value === "string" && (
    /^(?:600|601|603|605|688)\d{3}(?:\.SH)?$/.test(value)
    || /^(?:000|001|002|003|300|301)\d{3}(?:\.SZ)?$/.test(value));
}

function readOnly(name, args, skills) {
  if (!args || typeof args !== "object" || Array.isArray(args)) return false;
  const keys = Object.keys(args);
  if (queries.has(name)) return keys.length === 0;
  if (name === "skill") return keys.length === 1 && skills.has(args.name);
  if (name === "mcp__equity-lab__stock_lookup") {
    return keys.length === 1 && typeof args.name === "string" && (symbol(args.name)
      || /^(?=.*[\u4e00-\u9fff])[\u4e00-\u9fffA-Za-z0-9*ＡＢ－-]{2,16}$/.test(args.name));
  }
  const strategy = typeof args.strategy_id === "string" && /^[a-f0-9]{64}$/.test(args.strategy_id);
  if (name === "mcp__equity-lab__sample") {
    return keys.length === 2 && strategy && (args.mode === "single" || args.mode === "portfolio");
  }
  if (!symbol(args.symbol)) return false;
  if (name === "mcp__equity-lab__stock_research") {
    return scopes.has(args.scope) && keys.every(k => k === "scope" || k === "symbol"
      || (["start", "end", "period"].includes(k) && date(args[k])))
      && (!args.start || !args.end || args.start <= args.end);
  }
  return name === "mcp__equity-lab__stock_backtest" && keys.length === 4
    && strategy && date(args.start) && date(args.end) && args.start < args.end;
}

export function apply(ctx, {investing = []} = {}) {
  if (!Array.isArray(investing) || !investing.every(name => optionalSkills.has(name))) {
    throw new Error("工作台投资 Skill 清单无效。");
  }
  const skills = new Set(["strategy-research", "stock-analysis", ...investing]);
  // Session restoration uses the saved preset. Check what the agent actually
  // sees, not only what this launch requested, before a turn can start.
  ctx.on("agent/created", async ({ agent }) => {
    const catalog = await ctx.skills.list({ scope: agent, cwd: process.cwd() });
    if (!exact(ctx.tools.getAll(agent), inventory) || !exact(catalog, skills)) {
      throw new Error("工作台研究工具或项目 Skill 清单不匹配。");
    }
  });
  ctx.on("tools/pre-execute", async ({ name, arguments: args }, next) =>
    readOnly(name, args, skills) ? next() : denied, true);
  process.stderr.write("EAL_POLICY_READY_V1\n");
}

// DSH ToolRuntime hook. Admit only read-only operations with known arguments.
import { createHash } from "node:crypto";
import { registerCli } from "./research-cli.mjs";

export const name = "equity-research-policy";
export const inject = ["tools", "skills"];

const projectSkills = new Set([
  "strategy-research", "stock-analysis",
  "investing-market-data", "investing-company-research", "investing-industry-research",
  "investing-valuation", "investing-options", "investing-commodity-futures",
]);
const queries = new Set([
  "eal_records",
  "eal_strategies",
]);
const denied = { kind: "deny", reason: "该操作不在工作台研究权限内。" };
const inventory = new Set([...queries, "skill",
  "eal_stock_lookup", "eal_stock_research", "eal_stock_backtest"]);
const scopes = new Set(["brief", "overview", "quote", "history", "financials", "announcements", "originals", "news", "valuation"]);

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
  if (Object.values(args).some(v => typeof v !== "string" || /[\r\n]/.test(v))) return false;
  const keys = Object.keys(args);
  if (queries.has(name)) return keys.length === 0;
  if (name === "skill") return keys.length === 1 && skills.has(args.name);
  if (name === "eal_stock_lookup") {
    return keys.length === 1 && typeof args.name === "string" && (symbol(args.name)
      || /^(?=.*[\u4e00-\u9fff])[\u4e00-\u9fffA-Za-z0-9*ＡＢ－-]{2,16}$/.test(args.name));
  }
  const strategy = typeof args.strategy_id === "string" && /^[a-f0-9]{64}$/.test(args.strategy_id);
  if (!symbol(args.symbol)) return false;
  if (name === "eal_stock_research") {
    if (args.scope === "brief") return keys.length === 2;
    if (args.start !== undefined && !["overview","history","announcements","originals","news"].includes(args.scope)) return false;
    if (args.period !== undefined && args.scope !== "financials") return false;
    return scopes.has(args.scope) && keys.every(k => k === "scope" || k === "symbol"
      || (["start", "end", "period"].includes(k) && date(args[k])))
      && (!args.start || !args.end || args.start <= args.end);
  }
  return name === "eal_stock_backtest" && keys.length === 4
    && strategy && date(args.start) && date(args.end) && args.start < args.end;
}

function isolatedTurn(ctx, reviewSha256) {
  const matches = reviewSha256
    ? text => text.startsWith("投研评审：") && createHash("sha256").update(text).digest("hex") === reviewSha256
    : text => /^不要调用工具。请仅回复 EAL_[0-9a-f]{8}$/.test(text);
  ctx.on("agent/created", async ({ agent }) => {
    const skills = await ctx.skills.list({scope: agent, cwd: process.cwd()});
    if (ctx.tools.getAll(agent).length || skills.length) throw new Error("隔离会话不允许工具或 Skill。");
  });
  ctx.on("tools/pre-execute", async () => denied, true);
  // Check the final envelope before the provider adapter sees it. Even a new
  // SDK prompt plugin must not silently attach a system message or tools.
  let sent = false;
  ctx.on("llm/stream", (request, next) => {
    const user = request.messages?.[0], block = user?.content?.[0];
    if (sent || request.system || request.purpose || request.tools?.length
        || request.toolHistory?.tools?.length || request.toolHistory?.updates?.length
        || request.messages?.length !== 1 || user?.role !== "user" || user.source?.kind !== "user"
        || user.content?.length !== 1 || block?.type !== "text" || typeof block.text !== "string"
        || Object.keys(block).length !== 2 || !matches(block.text)) {
      throw new Error("隔离请求与已核对的内容不符。");
    }
    sent = true;
    return next();
  }, true);
  process.stderr.write(reviewSha256 ? "EAL_REVIEW_READY_V1\n" : "EAL_PROBE_READY_V1\n");
}

function limitTurn(ctx, modelLimit = 12, toolLimit = 24) {
  if (!Number.isInteger(modelLimit) || modelLimit < 1 || modelLimit > 12 ||
      !Number.isInteger(toolLimit) || toolLimit < 0 || toolLimit > 24) {
    throw new Error("本轮剩余调用次数无效。");
  }
  // One SDK process owns one session. Only the committed start of a new
  // turn resets its counters, never a retry, a step or a tool batch.
  let models = 0, tools = 0;
  ctx.on("session/event", (_session, event) => {
    if (event.type === "turn/start") models = tools = 0;
  });
  ctx.on("llm/stream", (_request, next) => {
    // Tool failures can be converted to tool results. Also fail the next
    // model step so an over-budget batch cannot become a successful answer.
    if (tools > toolLimit) throw new Error("EAL_TOOL_BUDGET");
    if (++models > modelLimit) throw new Error("EAL_MODEL_BUDGET");
    return next();
  }, true);
  ctx.on("tools/execute", (_exec, next) => {
    if (++tools > toolLimit) throw new Error("EAL_TOOL_BUDGET");
    return next();
  }, true);
}

export function apply(ctx, {skills: names, tools, cli, quoteOnly = false, previewOnly = false, probe = false, reviewSha256, modelLimit, toolLimit} = {}) {
  if (reviewSha256 !== undefined
      && (probe || typeof reviewSha256 !== "string" || !/^[0-9a-f]{64}$/.test(reviewSha256))) {
    throw new Error("投研评审模式或请求指纹无效。");
  }
  if (probe || reviewSha256) return isolatedTurn(ctx, reviewSha256);
  if (!Array.isArray(names) || !names.length || new Set(names).size !== names.length
      || !names.every(name => projectSkills.has(name))) {
    throw new Error("工作台项目 Skill 清单无效。");
  }
  if (!Array.isArray(tools) || !tools.length || new Set(tools).size !== tools.length
      || !tools.every(name => typeof name === "string" && inventory.has("eal_" + name))) {
    throw new Error("工作台角色工具清单无效。");
  }
  if (typeof quoteOnly !== "boolean" || typeof previewOnly !== "boolean" || (quoteOnly && previewOnly)) throw new Error("行情查询范围无效。");
  limitTurn(ctx, modelLimit, toolLimit);
  const skills = new Set(names);
  const allowed = new Set(["skill", ...tools.map(name => "eal_" + name)]);
  const deny = [...inventory].filter(name => !allowed.has(name));
  // Session restoration uses the saved preset. Check what the agent actually
  // sees, not only what this launch requested, before a turn can start.
  ctx.on("agent/created", async ({ agent }) => {
    const catalog = await ctx.skills.list({ scope: agent, cwd: process.cwd() });
    if (!exact(ctx.tools.getAll(agent), inventory) || !exact(catalog, skills)) {
      throw new Error("工作台研究工具或项目 Skill 清单不匹配。");
    }
    if (deny.length) {
      agent.ctx.tools.restrict({deny});
      if (!exact(ctx.tools.getAll(agent), allowed)) throw new Error("角色工具限制未生效。");
    }
  });
  function permits(name, args) {
    if (!allowed.has(name) || !readOnly(name, args, skills)) return false;
    if (previewOnly) return name === "skill" && args.name === "strategy-research";
    if (quoteOnly) return name === "eal_stock_lookup" || (name === "eal_stock_research" && args.scope === "quote");
    return true;
  }
  ctx.on("tools/pre-execute", async ({name, arguments: args}, next) =>
    permits(name, args) ? next() : denied, true);
  registerCli(ctx, cli, permits);
  process.stderr.write("EAL_POLICY_READY_V1\n");
}

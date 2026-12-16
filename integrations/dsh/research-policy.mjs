// DSH 0.3.0-rc.2 ToolRuntime hook. Only the SDK approval bridge can grant MCP calls.
export const name = "equity-research-policy";
export const inject = ["tools", "skills"];

const skills = new Set(["strategy-research", "stock-analysis"]);
const queries = new Set([
  "mcp__equity-lab__records",
  "mcp__equity-lab__strategies",
  "mcp__equity-lab__replay",
]);
const denied = { kind: "deny", reason: "该操作不在工作台研究权限内。" };
const inventory = new Set([...queries, "mcp__equity-lab__sample", "skill"]);

function exact(items, allowed) {
  const names = new Set(items.map(item => item.name));
  return names.size === allowed.size && [...allowed].every(name => names.has(name));
}

async function authorize({ name, arguments: args }, next) {
  if (!args || typeof args !== "object" || Array.isArray(args)) return denied;
  const count = Object.keys(args).length;
  if (name === "skill" && count === 1 && skills.has(args.name)) return next();
  const sample = name === "mcp__equity-lab__sample" && count === 2
    && typeof args.strategy_id === "string" && /^[a-f0-9]{64}$/.test(args.strategy_id)
    && (args.mode === "single" || args.mode === "portfolio");
  if (!(sample || (queries.has(name) && count === 0))) return denied;
  const decision = await next();
  return decision.kind === "allow" ? { kind: "ask" } : decision;
}

export function apply(ctx) {
  // Session restoration uses the saved preset. Check what the agent actually
  // sees, not only what this launch requested, before a turn can start.
  ctx.on("agent/created", async ({ agent }) => {
    const catalog = await ctx.skills.list({ scope: agent, cwd: process.cwd() });
    if (!exact(ctx.tools.getAll(agent), inventory) || !exact(catalog, skills)) {
      throw new Error("工作台研究工具或项目 Skill 清单不匹配。");
    }
  });
  ctx.on("tools/pre-execute", authorize, true);
  process.stderr.write("EAL_POLICY_READY_V1\n");
}

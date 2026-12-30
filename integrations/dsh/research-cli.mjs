// Native DSH tools invoke a single fixed Python entrypoint. The model supplies only field values.
import { execFile } from "node:child_process";
import { isAbsolute, join } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

export function registerCli(ctx, {root, commands}, permits) {
  if (!isAbsolute(root)) throw new Error("项目路径无效。");
  const python = join(root, ".venv/bin/python");
  for (const [operation, {description, inputSchema}] of Object.entries(commands)) {
    const name = "eal_" + operation;
    ctx.tools.register({
      name, description, parameters: inputSchema,
      output: {
        schema: {type: "string"},
        render: (_args, text) => [{type: "text", text}],
      },
      async execute(args, exec) {
        // Recheck after policy/approval. Never accept an executable, shell fragment or arbitrary flag.
        if (!permits(name, args)) throw new Error("不在本轮研究权限内。");
        const argv = ["-B", "-E", "-s", "-X", "utf8", "-m", "equity_agent_lab.workbench.research_cli", operation];
        for (const key of Object.keys(inputSchema.properties)) {
          if (Object.hasOwn(args, key)) argv.push("--" + key.replaceAll("_", "-"), args[key]);
        }
        try {
          const {stdout} = await run(python, argv, {
            cwd: root, shell: false, signal: exec.signal, timeout: 120000, maxBuffer: 1024 * 1024,
            killSignal: "SIGKILL", env: {PATH: "/usr/bin:/bin", LANG: "en_US.UTF-8"},
          });
          const result = JSON.parse(stdout);
          if (!result || typeof result !== "object") throw new Error();
          return stdout.trim();
        } catch {
          // Node errors include argv, absolute paths and child diagnostics.
          throw new Error("研究命令未完成，请核对参数、数据来源和项目环境。");
        }
      },
    });
  }
}

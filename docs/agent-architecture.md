# 从个股问答到完整投研

[工作台说明](../README.md) · [现有系统架构](../README.md#整体架构) · [目标架构](#目标架构) · [交付顺序与验收](#交付顺序与验收)

**桌面预设与子 Agent 选择规则按 DSH `0.4.0-rc.1` 核对。** 工作台可从对话生成有来源的研究草稿和策略预览。归档、评审和跟踪分别授权，已有业务页面仍可独立使用。

## 现在怎样加载 Agent

### 项目目录与各自的运行目录

| 位置 | 谁使用 | 内容和版本边界 |
| --- | --- | --- |
| 仓库根目录 `equity-agent-lab/` | Desktop 打开的项目、工作台研究会话的工作目录 | [项目说明](../AGENTS.md)、`.agents/skills/`、[预设构造代码](../equity_agent_lab/workbench/preset.py)、[Hook](../integrations/dsh/research-policy.mjs) 和 [研究 CLI](../equity_agent_lab/workbench/research_cli.py) 随 Git 维护 |
| 仓库内 `.agents/skills/` | 工作台与支持项目 Skill 的宿主 | 八个独立入口及其资源随仓库分发，见[依赖说明](skill-dependencies.md) |
| 默认的 `~/.dsh/` | [DSH Desktop](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/desktop/README.zh.md) | 启动时若设置了 `DSH_HOME` 则改用指定目录。桌面端的插件包和配置补丁位于 `$DSH_HOME/profiles/desktop/`，切换项目时仍共用这份配置 |
| 项目内的 `data/dsh-home/` | 工作台在桌面 GPT 模式下启动的 DSH 子进程 | 后端为该子进程设置独立的 `HOME` 和 `DSH_HOME`，放置运行时配置、插件依赖和会话状态。独立模型模式使用 `EAL_DSH_HOME` |

`~` 表示当前系统用户的主目录。创建独立目录的代码在 [runtime.py 的 _launch](../equity_agent_lab/workbench/runtime.py)。工作台复用桌面 GPT 时，[凭据适配器](../integrations/dsh/desktop-gpt.mjs)按限定的名称读取桌面凭据引用。桌面登录状态、插件组合和工作台会话各有自己的加载方式。不要把这几个目录合并，也不要为清理项目临时文件而删除 DSH 会话目录。

### 两端共享哪些文件

项目根目录下的相对路径可随 Git 迁移。图中以 `~/.dsh` 表示 Desktop 默认的 `DSH_HOME`。插件依赖只链接到本机检出目录，项目里不记录机器路径。

```mermaid
flowchart TB
    A["角色定义<br/>agents/角色名/preset.yml<br/>agents/角色名/prompt.md"]
    B["项目技能<br/>.agents/skills/技能名/SKILL.md"]
    C["本机模型与凭据<br/>~/.dsh/profiles/desktop/cordis.patch.yml<br/>~/.dsh/.credentials.yaml"]
    D["DSH 项目适配插件<br/>integrations/dsh/equity-presets/<br/>package.json · cordis.patch.yml · index.mjs"]
    E["工作台后端<br/>equity_agent_lab/workbench/<br/>app.py · agents.py · preset.py"]
    F["投研助手与六个专家<br/>dispatch.py · runtime.py<br/>agents/investment-assistant/preset.yml"]
    G["Desktop 六个专家预设<br/>~/.dsh/profiles/desktop/package.json<br/>node_modules/equity-lab-presets → 项目插件"]
    H["本机模型绑定<br/>data/desktop-gpt.json 或 data/models.json<br/>integrations/dsh/desktop-gpt.mjs"]
    I["共享研究文档<br/>workbench/reports.py · data/lab.sqlite3<br/>data/reports/ 为选定成品和导出快照"]
    J["工作台受限工具<br/>integrations/dsh/research-policy.mjs<br/>integrations/dsh/research-cli.mjs"]
    K["共享研究命令<br/>equity_agent_lab/workbench/research_cli.py"]
    L["Python 业务服务<br/>stock_research.py · strategies.py · context.py"]
    A --> D --> G
    A --> E --> F
    B --> G
    B --> E
    C --> G
    C -->|仅显式绑定时读取指定凭据| H --> E
    F --> J --> K
    G -->|Standard 命令工具| K
    K --> L
    G <-->|shared_reports.py| I
    F <-->|业务服务| I
```

| 位置 | 用途 |
| --- | --- |
| [角色目录](../agents/) 与 [工作台加载器](../equity_agent_lab/workbench/agents.py) | `children` 确定六位专家的顺序，`label` 和 `prompt.md` 供两端使用。工作台把 `tools` 作为角色可用的研究命令白名单。 |
| [项目技能](../.agents/skills/) | 两端均可按需加载。同一 Skill 在不同宿主能执行哪些命令，由宿主的工具与审批决定。 |
| [项目插件](../integrations/dsh/equity-presets/) | `package.json` 声明入口，`cordis.patch.yml` 只挂载插件，`index.mjs` 在插件激活时按软链接的真实位置定位项目，读取六个专家并复用当前 Standard 声明。 |
| `~/.dsh/profiles/desktop/` | `package.json`、`pnpm-lock.yaml` 和 `node_modules/equity-lab-presets` 保存安装关系。个人补丁 `cordis.patch.yml` 留在本机。插件在内存注册六个预设，无需额外角色文件。 |
| [工作台入口](../equity_agent_lab/workbench/app.py)、[分派器](../equity_agent_lab/workbench/dispatch.py)、[预设](../equity_agent_lab/workbench/preset.py) | 研究对话使用投研助手，按角色、任务和授权缩小工具集。桌面插件无法通过安装改变工作台工具权限。 |
| [型号管理](../equity_agent_lab/workbench/models.py) 与 [只读凭据适配](../integrations/dsh/desktop-gpt.mjs) | `data/desktop-gpt.json` 只含型号和上下文、输出上限。桌面 GPT 路线当前固定从 `~/.dsh/.credentials.yaml` 读取指定登录记录，Desktop 自定义根目录不会自动改变此路径。独立路线由 `data/models.json` 和独立 DSH 环境配置。型号选择保存在本机 SQLite。 |
| [权限 Hook](../integrations/dsh/research-policy.mjs)、[命令适配器](../integrations/dsh/research-cli.mjs) 和[共享研究 CLI](../equity_agent_lab/workbench/research_cli.py) | 工作台使用原生工具，校验角色、任务和参数后执行固定命令。Desktop 通过 Standard 调用同一 CLI，取数、查版本和回测均无需启动 Web 服务。 |
| [报告交换](../equity_agent_lab/workbench/shared_reports.py) 与 [业务服务](../equity_agent_lab/workbench/reports.py) | 两端通过同一个数据库共享已授权的报告。写入是有回执的显式操作，文件与文档版本独立。无需移动旧数据库或启动网页服务。 |

**信任边界。** Desktop 在插件激活时执行本机链接目录内的 JavaScript，请先审阅仓库变更。工作区只是任务目录，切换到其他仓库不会自动更换插件来源。仅在目标仓库根目录执行共享命令。文件、Shell 和网络工具均遵守 Desktop 当前审批设置。桌面专家可以使用这些工具，工作台的五项只读命令白名单仅约束工作台。切勿把模型登录文件、个人配置、原始行情或密钥当作报告内容。

### Desktop 打开哪个目录

打开仓库根目录，选择支持项目指令和 Skill 的 [Standard 预设](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/web-app/presets/standard.patch.yml)。DSH 通过[项目 Skill 发现规则](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md)查找 `.agents/skills/` 和 `.dsh/skills/`。发现 Skill 后，模型再按任务选择加载。

- **Desktop 普通会话**使用桌面端所选预设。项目名只标识工作区，无法据此判断当前会话用了哪个 Loop、Hook 或工具。打开目录不会自动执行仓库里的 Python 预设构造函数。
- **工作台研究会话**由 FastAPI 管理。自动会话由投研助手调度六个专业子 Agent，固定会话保留原角色。执行研究时，后端为主答和协作者分别注入对应的 `eal-*` 预设、Skill 目录、权限 Hook 和受限 CLI 工具。规划、明确禁止工具的普通问答、模型测试与投研评审使用隔离预设。
- **Desktop 专家任务**使用[六个预设](../README.md#dsh-desktop-专家预设)之一。按宿主授权读写项目文件、调用研究 CLI 与原生子 Agent。桌面和工作台会话独立，已保存的报告可双向访问。

### 会话、对话轮次与热重载

一次研究会话可以包含多轮问答。一轮从提交一条消息开始，可能包含多次模型推理和工具调用。热重载指进程继续运行时应用配置变化。**是否常驻、是否监听配置、是否恢复历史是三个不同的选择。**

| 改动 | 何时生效 |
| --- | --- |
| 原生 DSH 中支持实时更新的参数 | 由插件控制。例如 [Agent Loop](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/README.zh.md) 的 `maxParallelToolCalls` 可以从下一批工具调用起使用新值 |
| 默认预设 ID、预设内的插件列表 | [原生 sdk-preset](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/sdk-preset/README.zh.md) 支持配置热重载。新建会话使用当前默认值，已有的运行中会话保留已挂载的组合。恢复时按日志中的 ID 解析[预设定义](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/preset/agent-preset-registry/README.zh.md)，原 ID 消失可能导致恢复失败 |
| 工作台所用 Profile 的补丁 | 下次启动子进程重新合成配置，项目生成的补丁后应用。当前轮次不切换配置，续聊仍受会话恢复规则约束 |
| 工作台 Python 预设、路由或环境变量 | 更新后重启工作台后端。涉及插件组合或 Loop 时，用新会话验证，再单独验证旧会话恢复 |

[工作台预设](../equity_agent_lab/workbench/preset.py)关闭配置和 Skill 热重载。同一个工作台会话中，各主答角色可以分别拥有一个 DSH 会话。[进程池](../equity_agent_lab/workbench/runtime_pool.py)按 DSH 会话复用宿主进程。CLI 按次运行，每次执行结束后退出。进程回收后可通过 `session/resume` 恢复该角色的会话。需要模型规划时使用隔离短进程，禁用工具的普通问答、评审与连通测试也分别隔离。修改宿主配置后重启后端再验证新会话。

在 DSH `0.3.0-rc.3` 的隔离目录中用 `--dump-config` 核对过配置合成。单独把 `cordis.patch.yml` 放在仓库根目录、项目 `.dsh/` 或 `agents/`，均未改变该版本的 `sdk-preset`。生效的用户层位于 `$DSH_HOME/profiles/sdk-preset/cordis.patch.yml`。配置合成只能验证声明，不能证明自定义插件能执行或恢复会话。当前工作台也会拒绝额外的 `EAL_DSH_PATCH`。

### 怎样判断缓存是否生效

重启子进程会丢失进程内存中的临时状态。DSH 可以从会话日志恢复历史。模型提供方的提示缓存另有规则，例如 [OpenAI 的提示缓存](https://developers.openai.com/api/docs/guides/prompt-caching/)取决于可复用的输入前缀和缓存可用性。常驻进程也不能保证命中。热重载处理配置变化，不负责保留会话或复用模型输入。

从 M27 起，工作台分列未缓存输入、缓存读取、缓存写入和输出，费用按配置的单价估算。总输入增长不足以判断缓存是否失效。评估优化效果时，按模型和任务分别比较首步与后续工具调用、同一会话跨轮续聊、独立评审三种情形，单列缓存读取占总输入的比例。缺失字段保留未知，不用总输入反推实际扣费。

## 目标架构

研究请求只生成待审核的成果。受限 CLI 返回研究摘要，由工作台提取证据、核对回执。用户从聊天确认要保存的材料，再选择评审与跟踪操作，也可在已有业务页面查看和修改。

```mermaid
flowchart TB
    web["工作台 · 研究对话"] --> run["任务目标、进度与预算"]
    desk["Desktop · 独立任务"] -->|首轮前选一位专家| local["专家预设 · Standard 工具与项目 Skill"]
    run --> assistant["投研助手 · 主 Agent"]
    assistant -->|常规问答或汇总| answer["本轮主答"]
    assistant -->|按需分派| specialists["六个专业子 Agent · 每轮最多三位"]
    specialists -->|专项主答或独立摘要| answer
    answer -->|按主答角色恢复会话| loop
    answer -->|明确禁用工具的普通问答| isolated["隔离请求 · 角色说明与问答摘录"]
    subgraph dsh["DSH · 研究预设"]
      loop["Loop · 控制执行步骤"] <--> llm["模型 · 判断与解释"]
      skill["Skill · 方法与证据要求"] --> llm
      loop --> hook["Hook · 参数与权限校验"]
    end
    hook -->|固定命令与参数| cli["共享研究 CLI · 只读"]
    cli --> read["Python 业务服务 · 取数、校验、计算、回测"]
    llm --> draft["研究与策略草稿"]
    read --> draft
    draft --> gate{"工作台预览与核对"}
    gate -->|确认所选内容| save["业务服务 · 版本校验与保存"]
    gate -->|退回| revise["修订草稿和未决问题"]
    save --> home["投研首页 · 个股、策略与事件日历"]
    save -->|单独授权| task["评审、追踪、模拟或定时任务"]
    local -->|Standard 命令工具| cli
    local <-->|报告交换命令| records["共享文档 · 本机 SQLite"]
    save <--> records
    classDef entry fill:#e4f3ee,stroke:#468775,color:#173e37
    classDef runtime fill:#eff1fc,stroke:#7c83af,color:#353a67
    classDef business fill:#e9f3fd,stroke:#6a92b8,color:#224965
    classDef action fill:#fdf2dd,stroke:#b88432,color:#684313
    class web,desk,run,home entry
    class assistant,specialists,answer,llm,loop,skill,hook,isolated,local runtime
    class cli,read,draft,save business
    class gate,revise,task action
    style dsh fill:#fafaff,stroke:#afb3d2,color:#353a67
```

[两端共享的研究命令](../README.md#共享研究-cli)直接调用 Python 业务函数，按需从本地读取日线策略版本及研究记录。命令没有 HTTP 转发，也没有写入参数。Desktop 可独立运行，另通过报告交换命令复用工作台的 Python 文档服务。工作台模型只能选择已授权工具和参数，不直接访问数据库。工作台在服务端复核授权，不能仅依赖模型提示词或前端按钮。

### 一句话分析一家公司

以“帮我分析贵州茅台”为例。如需验证策略，请单独指定策略、区间和基准。

1. **确认研究范围。** 确认标的、资料截止日、已有策略版本和验证区间。区分只想问答、需要生成草稿和准备持久跟踪。只问行情时，流程到回答即可结束。
2. **自主查询和核对。** 查询行情、财报及公告索引，逐项标明时间和缺口。需要核对巨潮公告原件时，指定范围并核实页码、更正线索与原文。外部文章只作为资料。缺失数据不得用合成样本填补。
3. **分开形成研究与实验结果。** 股票研究整理公司判断、正反证据、失效条件、产业链和复核事项。策略研究预先固定参数、成本、基准和样本外区间。Python 返回可复算摘要。后见信息不得回填为历史决策依据。
4. **集中预览。** 展示报告、投资论点、事件、候选池与策略定义的依赖关系。组合实验仍在实验室单独确认。用户可逐项勾选、修改或退回。未确认的项不进入正式档案。依赖项被修改或剔除时，重新核对受影响的内容。
5. **单独处理高影响动作。** 发起多角色评审前展示材料、模型、调用次数上限和可能的费用。启用模拟、持续跟踪及调度分别确认。评审结果与用户最终决定分开保存，不自动交易。
6. **回到首页。** 按来源版本展示已保存成果与复核进度。首页汇总个股榜、策略榜和事件日历，不发起模型请求。模型输出不能替用户确认投资判断。跨日、数据变更或网络中断后先核对状态，避免重复写入和重复计费。

### 插件与工具边界

优先使用默认 Loop、Preset、Skill 与 Hook。只有标准的“推理、调用工具、继续推理”无法表达任务调度时，再评估自定义 Loop。换 Loop 不会自动增加工具权限。插件替换涉及正在运行的 Agent，可能中断当前轮次，不能按普通参数更新处理。

| 组件 | 设计职责 |
| --- | --- |
| 工作台和任务服务 | 管理工作台会话，记录任务进度、已确认步骤及结果引用。取消后停止新调用，重启后可检查已完成部分 |
| Preset、Loop、LLM | 预设组合可用插件，循环控制下一步和结束条件，模型组织证据与解释。研究与策略可以有不同预设，复用确定性引擎 |
| Skill | 定义研究方法、核验要求和交接格式。脚本执行权限由宿主决定。当前聊天不会执行个人 Skill 的任意命令 |
| 研究 CLI 与权限 Hook | 注册五项只读操作，按角色和任务限制工具、参数与调用次数。工作台将参数逐项传给固定程序，不经 Shell。草稿和确认写入由工作台处理。新增操作时同步更新命令定义、角色白名单、业务校验和测试 |
| 业务服务 | 复用报告、追踪、论点、事件、评审、回测和模拟已有接口。保存前校验目标版本、材料指纹及请求编号。相同请求只产生一份结果，冲突返回预览 |
| 本地数据 | 工作台业务记录留在 `data/lab.sqlite3`，实验文件位于 `data/results/`，个人参考材料存放于 `data/strategy-references/`。原始行情、财务表和公告正文按需处理，持久化范围沿用[数据边界](../README.md#数据与结果边界) |

### 可分发的项目配置

完整路径和升级步骤见[项目目录](../README.md#项目目录)。内置 JSON 随 `examples/strategies/` 分发。个人数据、DSH 运行文件和凭据不参加分发。下图只展示角色加载涉及的目录。

新电脑通过仓库获得八个独立 Skill、一个主 Agent 和六个专业子 Agent 的定义，工作台单独初始化运行目录。加载方式见[现在怎样加载 Agent](#现在怎样加载-agent)。

```text
equity-agent-lab/
├── AGENTS.md                       项目工作约定
├── .agents/skills/                 两个项目 Skill 和六个独立的 investing-* Skill
├── agents/                         每个角色有 preset.yml 和 prompt.md
│   ├── investment-assistant/        投研助手（主 Agent）
│   ├── industry-research/           行业分析
│   ├── financial-analysis/          财务分析
│   ├── risk-review/                 风险分析
│   ├── valuation/                   估值分析
│   ├── equity-research/             个股分析
│   └── strategy-research/           策略分析
├── integrations/dsh/               适配代码和桌面链接插件 equity-presets/
├── data/reports/                  已确认的成品和导出快照
├── data/strategies/               个人策略文件
├── data/strategy-references/      个人策略参考资料
├── data/results/                  已保存的实验成果
└── data/dsh-home/                  工作台本机运行目录，Git 忽略
    ├── profiles/sdk-preset/         DSH 初始化的运行配置和插件依赖
    └── sessions/                    DSH 会话状态
```

根目录的 `AGENTS.md` 给出工作约定，`.agents/skills/` 提供可独立调用的方法与资源。M26 的工作台加载器按 `agents/*/preset.yml` 发现角色，校验唯一 ID、提示词、工具权限和子 Agent 引用，再向 DSH 注册。快捷入口、计划预览和桌面专家的角色提示共用角色定义中的 `label`。投研助手是唯一的主 Agent，排在首位，六个专业子 Agent 按它的 `children` 顺序排列。显示名调整不改变角色 ID 或工具权限。旧论点的五角色评审由[评审服务](../equity_agent_lab/workbench/reviews.py)依次发起独立调用。导入时由[整理服务](../equity_agent_lab/workbench/sources.py)验证主模型及配置版本，按同一份授权中的两项选择绑定型号。若同时授权评审，报告和评审任务在同一笔事务登记，前端切页不再影响任务。新工作台的[文档评审](../equity_agent_lab/workbench/opinions.py)按同一份报告、同一投研助手配置的型号发起五次隔离调用，前四方互不读取意见，风控汇总。每步核对原文引用并记录进度。只有规则可执行时才在同一事务中保存观点及日历事件。[观点复核](../equity_agent_lab/workbench/verdict.py)按证据时点判断，与模型分离。

[桌面插件](../integrations/dsh/equity-presets/index.mjs)直接读取项目角色，不需要生成预设副本。更改角色后重新加载插件并开启新任务，旧任务保留宿主已加载的上下文。升级旧版插件前请检查[旧版桌面配置](../README.md#旧版桌面配置升级)。

`integrations/` 集中放置外部系统适配代码。当前 [desktop-gpt.mjs](../integrations/dsh/desktop-gpt.mjs) 解析允许的桌面凭据引用，[research-policy.mjs](../integrations/dsh/research-policy.mjs) 校验研究工具和权限，[research-cli.mjs](../integrations/dsh/research-cli.mjs) 执行受限命令。三者由工作台按需加载。可复用的代码随仓库发布，凭据由各自宿主管理。

- **提交到 Git** 的内容包括可共享的预设、提示词、插件源码、依赖锁文件、配置样例、校验脚本和测试。路径以项目根目录为基准解析。样例只说明字段和可选值。
- **只保存在本机** 的内容包括凭据、个人模型选择、会话、研究结果和机器绝对路径。工作台从共享定义和本机配置初始化运行环境。一个 `sdk-preset` 运行环境可以承载多个角色，无需为每个角色复制一份 `profiles/`。
- **首次启动验证**在没有原机目录和个人软链接的干净克隆中完成依赖检查、逐一加载八个 Skill 并运行离线样例。缺少模型凭据时保留本地功能并提示配置。工作台可独立使用，启动时不改动 Desktop 配置。
- **切换和回退**先在隔离配置中检查插件来源与兼容性，再验证新会话、旧会话恢复、工具限制、取消和计费。保留原预设 ID 和定义供回退，不在执行中的任务里替换 Loop。

### 怎样选择投研 Agent

DSH 的[预设注册表](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/preset/agent-preset-registry/README.zh.md)只接受显式注册的预设，不扫描仓库中的 `agents/`。打开项目根目录只确定工作区。投研助手在工作台可用，Desktop 用户可自行选择单个专家。

| 目标 | 操作 | 验收方式 |
| --- | --- | --- |
| 在工作台新建研究对话（M26） | 投研助手默认自动分派，点击「投研助手」恢复自动模式。其余六个入口可指定本轮专业主答，输入框下方直接选择实际型号 | 对照计划预览和任务进度，确认入口不改变型号、专业偏好仅对本轮生效，后续追问可切换角色 |
| 在 Desktop 新建独立任务（可选） | 按[安装说明](../README.md#dsh-desktop-专家预设)启用插件，打开仓库根目录。在新任务首条消息前选择一位专家 | 在[设置 → Agent 预设 → 自定义](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/client/ui-agent-preset/README.zh.md)核对项目的六个预设。发送后从标题栏核对所选专家，换角色时新建任务 |
| 继续原有工作台研究 | 在工作台「历史会话」中打开对话 | 核对关联材料及本轮分工。已归档会话需要先恢复 |

**原版 Standard 的配置保持不变。** 在六位专家自己的预设中，若原生 [spawn](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/subagent/tool-subagent/README.zh.md) 既未指定固定预设，也未设置白名单，插件把六个专家 ID 作为可选的 `agent_preset`。沿用已有的模型选择、深度上限、禁用项和审批设置。fork 仍沿用原规则。桌面端是否发起委派由任务和模型决定，下面的投研助手自动分派只在工作台运行。

### 分派和协作怎样运行

[投研助手](../equity_agent_lab/workbench/dispatch.py) 是工作台自动会话的主 Agent，使用 [investment-assistant](../agents/investment-assistant/) 的角色定义。所有页面的材料讨论都由投研助手接收。首次发送时，后端保存用户选中的主型号和各专家单独指定的型号。未单独指定的专家随该会话的主型号。以后即使工作台修改默认配置，该会话仍使用原绑定。规划和投研助手汇总采用会话主型号，`preferred_agent` 可指定本轮专业主答。投研助手本身从不充当协作者。

1. **预览。** 本地规则根据草稿和快捷偏好给出预计主答与协作者。此时不提交模型请求。发送后「任务进度」显示实际分工。
2. **分派。** 常规问题由投研助手直接答复，明确的单项任务通常直达对应专业角色。纯行情和策略规则草稿使用限定流程。需要判断模糊意图或跨专业分工时，隔离请求加载投研助手提示词、本轮问题、关联材料类型、可选角色、指定偏好和最近一次成功问答的摘录。模型只能从投研助手及其 `children` 中选择角色，不能通过计划追加工具参数或子任务指令。计划无效或超时时，界面提示并改用本地匹配结果。
3. **协作。** 多专业请求默认由投研助手汇总，最多三位专家分别核对。若已指定专业主答，则该专家负责汇总，另可请最多两位协作者。各协作者按顺序独立读取问题、关联资料与问答摘录，并在各自的权限内执行。主答从每位协作者接收最多 1,600 字符的摘要，缺失或截断均有标记。证据卡保留在本轮事件中，只有主答正文可用于报告草稿。
4. **用量。** 每轮合计最多 12 次模型调用、24 次工具调用。每个协作者最多 4 次模型调用、6 次工具调用，至少留一次模型调用给主答。后端按各执行器最后的累计快照记录角色、环节和实际型号，分项计费后整轮只记一笔，缺失值保留未知。协作者失败时主答说明缺口，用户停止时取消后续步骤。

### 如何延续多轮上下文

[事件处理](../equity_agent_lab/workbench/runtime.py)在核对会话后，对同一轮客户端内重复的有效事件序号去重，再分发正文、预算和工具回执。行情核验限定快照类型和目标证券。回测核验证券、时间区间与唯一策略版本。事件去重与模型服务的上下文缓存分别计量。

- 常规主答成功后，工作台按角色保存 DSH 会话编号和上次主答的轮次。连续追问同一角色时直接恢复。若从财务分析切到风险分析再回到财务分析，恢复财务分析的 DSH 会话，只补入此后缺失且仍可用的成功问答摘录。协作角色的临时执行不更新自己的主答会话。
- 摘录选取本工作台会话首次成功问答和最近四次成功问答，重叠的只取一次。问题最多 240 个字符，回答最多 320 个字符，长文本保留首尾。只取最后一次工具或证据事件后的回答内容，排除失败、取消、工具返回和证据原文。摘录来自后端内存，重启后无法跨角色补回旧摘录。关键依据应保存在研究文档或用关联材料明确提供。
- 普通问答若明确要求“不调用工具”，工作台使用隔离请求向对应角色提供提示词和有限的对话摘录。无须分工时只调用一次模型。该请求不恢复或覆盖主答角色的 DSH 会话编号，也不保存新的续聊编号。
- 已有固定角色会话继续固定。旧会话没有专家覆盖时，所有角色继续使用原会话型号。执行前检查本轮需要的专家型号，缺失时提示检查设置并新建会话。旧自动会话仅有一个 DSH 续聊编号时，只有与原主答相符的角色可以恢复它。详见[工作台如何匹配 Agent](../README.md#工作台如何匹配-agent)。

## 交付顺序与验收

| 顺序 | 范围 | 通过条件 |
| --- | --- | --- |
| 1 | M25 至 M27 的迁移、角色选择与常驻运行 | 干净克隆通过离线验证，已有安装可恢复和回退。接入模型后分别验证六个独立桌面预设、工作台角色权限、连接复用和故障恢复 |
| 2 | 研究与策略草稿 | 一条请求生成有来源的报告、论点和实验预览。数据缺失有明确提示，不新增正式业务记录 |
| 3 | 集中审核与可恢复执行 | 未选内容不写入，修改后旧授权失效，断线重试不重复归档。原有页面可打开同一条记录 |
| 4 | 评审与后续跟踪 | 分别验证模型预算、取消、模拟、调度、到期复核及来源回跳。无授权时不启动额外服务或任务 |

各阶段的功能范围见[开发计划](../README.md#开发计划)，包括 [M25 至 M34 投研自动化](../README.md#m25-至-m34-投研自动化)、[M35 至 M38 投研体验与版本维护](../README.md#m35-至-m38-投研体验与版本维护)和 [M39 至 M48 工作台改版](../README.md#m39-至-m48-工作台改版)。

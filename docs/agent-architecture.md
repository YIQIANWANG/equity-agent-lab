# 从个股问答到完整投研

[工作台说明](../README.md) · [现有系统架构](../README.md#整体架构) · [目标架构](#目标架构) · [交付顺序与验收](#交付顺序与验收)

**核对版本为 DSH `0.3.0-rc.3`。** 工作台可从对话生成有来源的研究草稿和策略预览。归档、评审和跟踪分别授权，已有业务页面仍可独立使用。

## 现在怎样加载 Agent

### 项目目录与各自的运行目录

| 位置 | 谁使用 | 内容和版本边界 |
| --- | --- | --- |
| 仓库根目录 `equity-agent-lab/` | Desktop 打开的项目、工作台研究会话的工作目录 | [项目说明](../AGENTS.md)、`.agents/skills/`、[预设构造代码](../equity_agent_lab/workbench/preset.py)、[Hook](../integrations/dsh/research-policy.mjs) 和 [MCP 服务](../equity_agent_lab/workbench/mcp.py) 随 Git 维护 |
| 仓库内 `.agents/skills/` | 工作台与支持项目 Skill 的宿主 | 八个独立入口及其资源随仓库分发，见[依赖说明](skill-dependencies.md) |
| 默认的 `~/.dsh/` | [DSH Desktop](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/desktop/README.zh.md) | 启动时若设置了 `DSH_HOME` 则改用指定目录。桌面端的插件包和配置补丁位于 `$DSH_HOME/profiles/desktop/`，切换项目时仍共用这份配置 |
| 项目内的 `data/dsh-home/` | 工作台在桌面 GPT 模式下启动的 DSH 子进程 | 后端为该子进程设置独立的 `HOME` 和 `DSH_HOME`，放置运行时配置、插件依赖和会话状态。独立模型模式使用 `EAL_DSH_HOME` |

`~` 表示当前系统用户的主目录。创建独立目录的代码在 [runtime.py 的 _launch](../equity_agent_lab/workbench/runtime.py#L106)。工作台复用桌面 GPT 时，[凭据适配器](../integrations/dsh/desktop-gpt.mjs)按限定的名称读取桌面凭据引用。桌面登录状态、插件组合和工作台会话各有自己的加载方式。不要把这几个目录合并，也不要为清理项目临时文件而删除 DSH 会话目录。

### Desktop 打开哪个目录

打开仓库根目录，选择支持项目指令和 Skill 的 [Standard 预设](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/web-app/presets/standard.patch.yml)。DSH 通过[项目 Skill 发现规则](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md)查找 `.agents/skills/` 和 `.dsh/skills/`。发现 Skill 后，模型再按任务选择加载。

- **Desktop 普通会话**使用桌面端所选预设。项目名只标识工作区，无法据此判断当前会话用了哪个 Loop、Hook 或工具。打开目录不会自动执行仓库里的 Python 预设构造函数。
- **工作台研究会话**由 FastAPI 启动 DSH，按会话注入所选的 `eal-*` 角色（旧会话保留 `equity-research`）、Skill 目录、权限 Hook 和 `equity-lab` 研究 MCP 服务。模型测试与投研评审使用隔离预设，不注入研究工具。
- **Desktop 操作同一会话**需要按[桌面控制说明](../README.md#dsh-运行时和可选桌面扩展)启用独立的控制服务，再从工作台移交。控制工具负责转发，研究仍由工作台后端执行。只想日常使用工作台时无需打开 Desktop。

### 会话、对话轮次与热重载

一次研究会话可以包含多轮问答。一轮从提交一条消息开始，可能包含多次模型推理和工具调用。热重载指进程继续运行时应用配置变化。**是否常驻、是否监听配置、是否恢复历史是三个不同的选择。**

| 改动 | 何时生效 |
| --- | --- |
| 原生 DSH 中支持实时更新的参数 | 由插件控制。例如 [Agent Loop](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/README.zh.md) 的 `maxParallelToolCalls` 可以从下一批工具调用起使用新值 |
| 默认预设 ID、预设内的插件列表 | [原生 sdk-preset](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/sdk-preset/README.zh.md) 支持配置热重载。新建会话使用当前默认值，已有的运行中会话保留已挂载的组合。恢复时按日志中的 ID 解析[预设定义](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/preset/agent-preset-registry/README.zh.md)，原 ID 消失可能导致恢复失败 |
| 工作台所用 Profile 的补丁 | 下次启动子进程重新合成配置，项目生成的补丁后应用。当前轮次不切换配置，续聊仍受会话恢复规则约束 |
| 工作台 Python 预设、路由或环境变量 | 更新后重启工作台后端。涉及插件组合或 Loop 时，用新会话验证，再单独验证旧会话恢复 |

[工作台预设](../equity_agent_lab/workbench/preset.py)关闭配置和 Skill 热重载。普通研究对话由[进程池](../equity_agent_lab/workbench/runtime_pool.py)按会话复用 DSH 和 MCP。重启和回收后通过 session/resume 恢复。评审和连通测试均使用隔离短进程。修改宿主配置后重启后端再验证新会话。

在隔离目录中用 `--dump-config` 核对过配置合成。单独把 `cordis.patch.yml` 放在仓库根目录、项目 `.dsh/` 或 `agents/`，均未改变本版 `sdk-preset`。生效的用户层位于 `$DSH_HOME/profiles/sdk-preset/cordis.patch.yml`。配置合成只能验证声明，不能证明自定义插件能执行或恢复会话。当前工作台也会拒绝额外的 `EAL_DSH_PATCH`。

### 怎样判断缓存是否生效

重启子进程会丢失进程内存中的临时状态。DSH 可以从会话日志恢复历史。模型提供方的提示缓存另有规则，例如 [OpenAI 的提示缓存](https://developers.openai.com/api/docs/guides/prompt-caching/)取决于可复用的输入前缀和缓存可用性。常驻进程也不能保证命中。热重载处理配置变化，不负责保留会话或复用模型输入。

从 M27 起，工作台分列未缓存输入、缓存读取、缓存写入和输出，费用按配置的单价估算。总输入增长不足以判断缓存是否失效。评估优化效果时，按模型和任务分别比较首步与后续工具调用、同一会话跨轮续聊、独立评审三种情形，单列缓存读取占总输入的比例。缺失字段保留未知，不用总输入反推实际扣费。

## 目标架构

研究请求只生成待审核的成果。只读 MCP 把证据交回任务服务。用户从聊天确认要保存的材料，再选择评审与跟踪操作，也可在已有业务页面查看和修改。

```mermaid
flowchart TB
    web["工作台 · 研究对话"] --> run["任务目标、进度与预算"]
    desk["Desktop · 可选接管"] -->|已移交会话| run
    run --> loop
    subgraph dsh["DSH · 研究预设"]
      loop["Loop · 控制执行步骤"] <--> llm["模型 · 判断与解释"]
      skill["Skill · 方法与证据要求"] --> llm
      loop --> hook["Hook · 参数与权限校验"]
    end
    hook --> mcp["研究 MCP 服务"]
    mcp --> read["取数、校验、计算、回测"]
    run --> draft["研究与策略草稿"]
    read --> draft
    draft --> gate{"工作台预览与核对"}
    gate -->|确认所选内容| save["业务服务 · 版本校验与保存"]
    gate -->|退回| revise["修订草稿和未决问题"]
    save --> home["投研首页 · 来源与复核进度"]
    save -->|单独授权| task["评审、追踪、模拟或定时任务"]
    cli["CLI · 脚本复算"] --> read
    classDef entry fill:#e4f3ee,stroke:#468775,color:#173e37
    classDef runtime fill:#eff1fc,stroke:#7c83af,color:#353a67
    classDef business fill:#e9f3fd,stroke:#6a92b8,color:#224965
    classDef action fill:#fdf2dd,stroke:#b88432,color:#684313
    class web,desk,run,cli,home entry
    class llm,loop,skill,hook runtime
    class mcp,read,draft,save business
    class gate,revise,task action
    style dsh fill:#fafaff,stroke:#afb3d2,color:#353a67
```

图中箭头展示决策和数据流。实际取数、计算和保存复用现有 FastAPI 业务服务与 Python 引擎。模型不直接访问数据库。工作台在服务端复核授权，不能仅依赖模型提示词或前端按钮。

### 一句话分析一家公司

以“帮我分析贵州茅台”为例。如需验证策略，请单独指定策略、区间和基准。

1. **确认研究范围。** 确认标的、资料截止日、已有策略版本和验证区间。区分只想问答、需要生成草稿和准备持久跟踪。只问行情时，流程到回答即可结束。
2. **自主查询和核对。** 查询行情、财报及公告索引，逐项标明时间和缺口。需要核对巨潮公告原件时，指定范围并核实页码、更正线索与原文。外部文章只作为资料。缺失数据不得用合成样本填补。
3. **分开形成研究与实验结果。** 股票研究整理公司判断、正反证据、失效条件、产业链和复核事项。策略研究预先固定参数、成本、基准和样本外区间。Python 返回可复算摘要。后见信息不得回填为历史决策依据。
4. **集中预览。** 展示报告、投资论点、事件、候选池与策略定义的依赖关系。组合实验仍在实验室单独确认。用户可逐项勾选、修改或退回。未确认的项不进入正式档案。依赖项被修改或剔除时，重新核对受影响的内容。
5. **单独处理高影响动作。** 发起多角色评审前展示材料、模型、调用次数上限和可能的费用。启用模拟、持续跟踪及调度分别确认。评审结果与用户最终决定分开保存，不自动交易。
6. **回到首页。** 按来源版本展示已保存成果与复核进度。首页汇总个股和策略榜单、事件与研究记录，不发起模型请求。模型输出不能替用户确认投资判断。跨日、数据变更或网络中断后先核对状态，避免重复写入和重复计费。

### 插件与工具边界

优先使用默认 Loop、Preset、Skill 与 Hook。只有标准的“推理、调用工具、继续推理”无法表达任务调度时，再评估自定义 Loop。换 Loop 不会自动增加工具权限。插件替换涉及正在运行的 Agent，可能中断当前轮次，不能按普通参数更新处理。

| 组件 | 设计职责 |
| --- | --- |
| 工作台和任务服务 | 保持当前会话所有权，记录任务进度、已确认步骤及结果引用。取消后停止新调用，重启后可检查已完成部分 |
| Preset、Loop、LLM | 预设组合可用插件，循环控制下一步和结束条件，模型组织证据与解释。研究与策略可以有不同预设，复用确定性引擎 |
| Skill | 定义研究方法、核验要求和交接格式。脚本执行权限由宿主决定。当前聊天不会执行个人 Skill 的任意命令 |
| MCP 与权限 Hook | 保留一个研究服务，按业务动作扩展工具。只允许受限的只读查询与计算，草稿和确认写入由工作台处理。工具参数、策略白名单、业务权限和测试同步更新 |
| 业务服务 | 复用报告、追踪、论点、事件、评审、回测和模拟已有接口。保存前校验目标版本、材料指纹及请求编号。相同请求只产生一份结果，冲突返回预览 |
| 本地数据 | 业务记录留在 `data/`，已保存实验留在 `results/`。原始行情、财务表和公告正文按需处理，持久化范围沿用[数据边界](../README.md#数据与结果边界) |

### 可分发的项目配置

新电脑通过仓库获得八个独立 Skill 和七个 Agent 定义，工作台单独初始化运行目录。加载方式见[现在怎样加载 Agent](#现在怎样加载-agent)。

```text
equity-agent-lab/
├── AGENTS.md                       项目工作约定
├── .agents/skills/                 两个项目 Skill 和六个独立的 investing-* Skill
├── agents/                         每个角色有 preset.yml 和 prompt.md
│   ├── investment-assistant/        默认对话入口，投研助手
│   ├── equity-research/             个股研究
│   ├── strategy-research/           策略研究
│   ├── financial-analysis/          财务分析
│   ├── industry-research/           行业研究
│   ├── valuation/                   估值
│   └── risk-review/                 风险评审
├── integrations/dsh/               适配代码和可选预设包 equity-presets/
└── data/dsh-home/                  工作台本机运行目录，Git 忽略
    ├── profiles/sdk-preset/         DSH 初始化的运行配置和插件依赖
    └── sessions/                    DSH 会话状态
```

根目录的 `AGENTS.md` 给出工作约定，`.agents/skills/` 提供可独立调用的方法与资源。M26 的工作台加载器按 `agents/*/preset.yml` 发现角色，校验唯一 ID、提示词、工具权限和子 Agent 引用，再向 DSH 注册。角色清单直接来自目录。旧论点的五角色评审由[评审服务](../equity_agent_lab/workbench/reviews.py)依次发起独立调用。新工作台的[文档评审](../equity_agent_lab/workbench/opinions.py)按同一份报告、同一研究型号发起五次隔离调用，前四方互不读取意见，风控汇总。每步核对原文引用并记录进度。只有规则可执行时才在同一事务中保存观点及日历事件。[观点复核](../equity_agent_lab/workbench/verdict.py)按证据时点判断，与模型分离。

`integrations/` 集中放置外部系统适配代码。当前 [desktop-gpt.mjs](../integrations/dsh/desktop-gpt.mjs) 解析允许的桌面凭据引用，[research-policy.mjs](../integrations/dsh/research-policy.mjs) 校验研究工具和权限。两者由工作台加载。可复用的代码随仓库发布，凭据由各自宿主管理。

- **提交到 Git** 的内容包括可共享的预设、提示词、插件源码、依赖锁文件、配置样例、校验脚本和测试。路径以项目根目录为基准解析。样例只说明字段和可选值。
- **只保存在本机** 的内容包括凭据、个人模型选择、会话、研究结果和机器绝对路径。工作台从共享定义和本机配置初始化运行环境。一个 `sdk-preset` 运行环境可以承载多个角色，无需为每个角色复制一份 `profiles/`。
- **首次启动验证**在没有原机目录和个人软链接的干净克隆中完成依赖检查、逐一加载八个 Skill 并运行离线样例。缺少模型凭据时保留本地功能并提示配置。工作台可独立使用，启动时不改动 Desktop 配置。
- **切换和回退**先在隔离配置中检查插件来源与兼容性，再验证新会话、旧会话恢复、工具限制、取消和计费。保留原预设 ID 和定义供回退，不在执行中的任务里替换 Loop。

### 怎样选择投研 Agent

DSH 的[预设注册表](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/preset/agent-preset-registry/README.zh.md)只接受显式注册的预设，不扫描仓库中的 `agents/`。打开项目根目录确定工作区。选择哪种入口取决于要新建对话还是接续已有研究。

| 目标 | 操作 | 验收方式 |
| --- | --- | --- |
| 在工作台新建研究对话（M26） | 默认进入投研助手，也可在首条消息前选择允许直接使用的角色，如个股研究或策略研究 | 对照会话绑定的预设 ID、提示词和实际可用工具，确认角色权限生效 |
| 在 Desktop 新建独立任务（M26，可选） | 项目将共享定义打包为可安装的 DSH 插件，用户在桌面端[安装并启用](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/client/ui-plugin-manager/README.zh.md)后打开仓库根目录。在新任务首条消息前用模式选择器选择已注册的预设 | 在[设置 → Agent 预设 → 自定义](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/client/ui-agent-preset/README.zh.md)核对配置。验证首轮后预设绑定、换角色新建任务，以及插件未启用时的行为。保留用户原有默认预设 |
| 用 Desktop 继续工作台已有会话（已有控制入口） | 按[桌面控制说明](../README.md#dsh-运行时和可选桌面扩展)接入控制 MCP，在工作台选择“交给桌面端” | 继续同一会话，由工作台执行研究工具。核对会话归属和历史，避免两个入口重复执行 |

## 交付顺序与验收

| 顺序 | 范围 | 通过条件 |
| --- | --- | --- |
| 1 | M25 至 M27 的迁移、角色选择与常驻运行 | 干净克隆通过离线验证，已有安装可恢复和回退。接入模型后分别验证角色权限、会话移交、连接复用和故障恢复 |
| 2 | 研究与策略草稿 | 一条请求生成有来源的报告、论点和实验预览。数据缺失有明确提示，不新增正式业务记录 |
| 3 | 集中审核与可恢复执行 | 未选内容不写入，修改后旧授权失效，断线重试不重复归档。原有页面可打开同一条记录 |
| 4 | 评审与后续跟踪 | 分别验证模型预算、取消、模拟、调度、到期复核及来源回跳。无授权时不启动额外服务或任务 |

各阶段的功能范围见[开发计划](../README.md#开发计划)，包括 [M25 至 M34 投研自动化](../README.md#m25-至-m34-投研自动化)、[M35 至 M38 投研体验与版本维护](../README.md#m35-至-m38-投研体验与版本维护)和 [M39 至 M48 工作台改版](../README.md#m39-至-m48-工作台改版)。

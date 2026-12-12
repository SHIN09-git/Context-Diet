# Context Diet · 模型能否管好下一轮上下文？

**模型能自己选资料，也能在后续步骤找回原文。这样做是否更省，取决于任务和对照策略。** 本仓库公开运行时、预登记、输入与产物、评分卡和失败记录。实验覆盖跨文件编程、多章小说修订和跨期账册核对。

[读研究结论](reports/acm/README.md) · [查看小说工作台实验](reports/novel/README.md) · [下载完整项目与离线报告](https://github.com/SHIN09-git/Context-Diet/archive/refs/heads/main.zip) · [复现实验](experiments/acm/README.md)

Context Diet 让模型自己决定下一轮保留、移出、摘要和找回哪些资料。宿主保管原件、硬规则、业务权限和预算。每次调用使用独立会话，下一次请求会实际反映模型选择。项目同时保留了第一阶段的只读仓库审计、指导文本消融和可执行约束补丁。

## 小说工作台与研究的关系

我们用 [Novel Director 小说工作台](https://github.com/SHIN09-git/novel/tree/88516009efc4787d9c1792bbeef7644d71fa6104) 的服务处理虚构作品，在隔离环境里做创作、审稿和修订。小说任务中，自主组与静态精简组的质量中位数同为 93 分。下面的目录起步实验只测试了账册，不能把它的节省比例套用到写小说上。

|工作台源码|续写方式|下载|
|---|---|---|
|[原版 main](https://github.com/SHIN09-git/novel/tree/main)|沿用原有的上下文组装流程|[原版 ZIP](https://github.com/SHIN09-git/novel/archive/refs/heads/main.zip)|
|[模型按目录选材](https://github.com/SHIN09-git/novel/tree/feature/model-context-selection)|规划模型直接选择下一次起草要携带的历史条目|[选材版 ZIP](https://github.com/SHIN09-git/novel/archive/refs/heads/feature/model-context-selection.zip)|

选材版是研究结束后的工程应用。章节任务、硬设定、角色状态和伏笔规则沿用原有保护。模型选错编号时，程序为起草恢复完整的候选资料。[接入与核对方法](https://github.com/SHIN09-git/novel/blob/feature/model-context-selection/docs/MODEL_CONTEXT_SELECTION.md)说明了五章离线测试的范围。这个分支尚未做真实模型的写作质量和总用量对照实验。

## 自主上下文治理

**[研究总报告](reports/acm/README.md)** · [离线看三类任务](reports/acm/v1/index.html) · [目录起步实验](reports/acm/v2/index.html) · [容量检查](reports/acm/limit/index.html) · [汇总数据](reports/acm/summary.json)

三任务初测中，自主组和每项最强非自主对照的质量中位数都相同。自主组比固定完整组少用 40.79% 的作答 Token，比逐任务选出的对照合计多用 1.65%。[初测分析](reports/acm/v1/readout.md)展示哪些资料被移出、何时又被找回，以及额外请求如何影响总消耗。

在第二项研究中，[由模型从目录选册](reports/acm/v2/readout.md)比按单号自动选册少用 16.02% 作答 Token，加入复验后少用 15.51%，各组都得满分。把外部请求限制为 24,000 字节后，三个样本只有两个合格。[失败分析](reports/acm/limit/readout.md)追踪五次超限及新接口如何按原段调阅。本轮没有达到相对最强对照节省至少 20% 的目标。

三项正式研究共有 71 份评分卡，记录了 652 个独立会话和 8,817,177 个 Token，含作答和盲评。第一阶段和连通性校准单独统计。

|研究|冻结协议|逐次评分|逐次调用|上下文动作|
|---|---|---|---|---|
|工程、小说、账册|[四组对照](experiments/acm/v1.json)|[评分](reports/acm/v1/scores.csv)|[会话](reports/acm/v1/sessions.csv)|[动作](reports/acm/v1/operations.csv)|
|先看目录再选册|[目录起步](experiments/acm/v2.json)|[评分](reports/acm/v2/scores.csv)|[会话](reports/acm/v2/sessions.csv)|[动作](reports/acm/v2/operations.csv)|
|收紧容量后的失败|[容量检查](experiments/acm/limit.json)|[评分](reports/acm/limit/scores.csv)|[会话](reports/acm/limit/sessions.csv)|[动作](reports/acm/limit/operations.csv)|

在根目录用 Python 3.11+ 运行下面两条命令，无需安装依赖或登录。第一条重放一次真实的检索和交付。第二条核对所有正式实验的评分、请求包、用量和预算。查看页下载解压后可离线打开，例如 `reports/acm/v1/index.html`。

```powershell
python -m acm demo
python -m acm.synthesis
```

|目标|入口|
|---|---|
|把治理动作接入自己的任务|[Host 示例和恢复方法](experiments/acm/HOST.md) · [Python 接口](acm/host.py)|
|了解自主、固定和检索策略|[研究设计与边界](experiments/acm/METHOD.md) · [原件库](acm/memory.py) · [执行器](acm/engine.py)|
|重建输入、执行隐藏测试或重新抽样|[安装与复现实验](experiments/acm/README.md)|
|核对工作台或工程接入|[Novel Director 服务](experiments/acm/novel.mjs) · [d3-dsv 沙箱](experiments/acm/d3.mjs)|

## 第一阶段的指导文本消融

**第一次实验已完成。** [小说工作台专项报告](reports/novel/README.md)记录了 18 次作答、18 次首评和 18 次追加盲评。最简组在工程题和创作题上分别少用约 76.1% 和 16.0% 的输入 Token。工程题排名在复评后发生变化，创作成稿逐字相同。仅适用于本轮固定投递的两道题。

|入口|用途|
|---|---|
|[审计说明](reports/novel/audit.md) · [证据链](reports/novel/trace.json)|从原文定位到实现、类型和测试|
|[首轮预登记](experiments/novel/protocol.json) · [复评预登记](experiments/novel/review-v2.json)|查条件、预算、随机化、评分和失败规则|
|[两轮逐项对照](reports/novel/paired.md) · [原始提交](reports/novel/submissions.json) · [首评](reports/novel/cards.json) · [复评](reports/novel/review-v2/judgments.json)|按相同数组下标核对一份提交的两轮结果|
|[建议补丁](patches/novel-selected-revision.patch) · [验证结果](reports/novel/patch-check.json)|防止锁定对白在去 AI 味修订中被换到另一段|
|[复用方法](#在其他仓库使用)|扫描自己的项目，设计新的实验|

### 先在本机复算

在仓库根目录运行。标准库部分使用 Python 3.11 或更新版本，无需安装 Python 包。以下命令无需模型、网络或 GitHub 登录。

```powershell
python -m diet replay
python -m diet review-replay
python -m diet compare
python -m unittest discover -s tests -v
```

前两条从已提交的评分卡重新计算得分、资格、方差和 MCV（每增加一千输入 Token 的质量增分），并与发布结果核对。它们不执行答卷代码或调用评委。`compare` 重建逐项对照和材料档案。没有实验依赖时，上游集成测试会标记为跳过。公开数据可验证内部一致性。只有保留原始 CLI 事件的机器能再核对会话和用量。

### 重建实验材料与补丁

实测环境为 Windows、Python 3.12.10、Node.js 24.14.0、npm 和 Git。准备命令只取[固定版本](experiments/novel/source.json)，不追随远端分支。若 Git 的 HTTPS 抓取失败，备用下载方式需要可用的 GitHub CLI `gh`。它会校验完整 Git 树和特定的未签名提交对象。获取依赖需要能访问 npm。

```powershell
python -m diet prepare
python -m diet audit
python -m diet verify
python -m diet migrate
python -m diet check-patch
python -m diet smoke
python -m unittest discover -s tests -v
```

1. `prepare` 在 `.lab/snapshot` 分离检出，独立在 `.lab/deps` 按上游 lockfile 执行 `npm ci --ignore-scripts`。请在空闲时准备依赖，避免与正在运行的构建共用安装目录。已有快照若哈希不对或夹带其他文件会停止，换干净的项目副本即可。
2. `audit` 扫描 Git 跟踪内容，额外从固定源码读取 TypeScript 字符串和工具定义。它不会调用产品工具或打开书库。通用静态扫描不会执行任意仓库代码。
3. `verify` 核对两个预登记版本、六个提示词、原始交付、产物哈希和复评输入。它用原版工作台的严格选区函数重新拼接虚构小说。对工程提交只重建源码，不执行模型代码。
4. `migrate` 对比原版与[实验前的迁移样例](experiments/novel/locked-dialogue.patch)。`check-patch` 从原版独立验证最终补丁，包含额外的锁句位置组合。两个补丁互为替代，不能顺序叠加。两个命令都针对临时副本，不动快照。原仓库测试范围限于 `scripts/validate-selected-revision-contract.mjs`、类型检查、应用构建与 Agent 打包，不包含全量测试或桌面安装。
5. `smoke` 使用固定的离线对照答卷和假评委。输出只在 `.runs/smoke`，不会写进正式评分。

如需人工检查补丁是否适用于另一个**隔离副本**，可在 Context Diet 根目录运行。把 `<隔离副本>` 换成该副本路径。

```powershell
$patch = (Resolve-Path .\patches\novel-selected-revision.patch).Path
git -C "<隔离副本>" apply --check $patch
```

### 重新执行模型实验

**下面的 run 命令消耗订阅。** 只有在拥有明确预算且希望重新抽样时才使用。首次版本把还原全文直接给评委，存在交付格式偏差，原始执行器和历史分数为复现保留。新研究请采用下文的复评呈现方式。

正式预登记固定 Codex CLI 0.177.1、ChatGPT 订阅、`gpt-6.3-astra`、`medium`。实际环境、提示摘要、运行顺序与代码哈希见[冻结清单](experiments/novel/novel-v1.lock.json)。若 CLI 不在 PATH 首位或订阅在非默认目录，在 PowerShell 中显式指定已登录的安装路径。以下为路径示意，使用默认路径时省略前两行。

```powershell
$env:DIET_CODEX = 'D:\your-tools\codex.exe'
$env:CODEX_HOME = 'D:\your-codex-home'
& $env:DIET_CODEX --version
& $env:DIET_CODEX login status
python -m diet register
```

`register` 校验本轮预登记，不启动模型。确认输出的 CLI 版本和 `Logged in using ChatGPT` 后，在完成 prepare 的干净副本运行。每轮次目录只能新建一次。

```powershell
python -m diet run
python -m diet report --out .runs/my-report
python -m diet replay --out .runs/my-report
```

- 每次启动新的 `codex exec --ephemeral`。运行器仅接受 ChatGPT 登录，使用临时配置目录与已有 `auth.json` 的同卷硬链接，文件系统需支持硬链接。登录信息不写入项目。CLI 子进程只继承必要系统环境和本机代理，不传模型 API 密钥变量。没有 API 回退。
- 范围为 18 次作答、最多 18 次盲评，并行上限 2。单次 240 秒，提示不超过 165,000 UTF-8 字节，设置 65,536 Token 上下文窗口。总 Token 以返回的使用量事后核验，超限淘汰。窗口设置和超时无法提供服务端的硬性货币封顶，CLI 自身可能重连。
- 模型在临时目录接收任务。运行器预先投递资料，拒绝带工具操作的答卷。工程评分在不同的源码副本里执行。编辑只能落在指定函数体，运行环境与当前用户配置分开。执行未审查的第三方模型补丁仍应使用专用系统账户或虚拟机。当前实现没有虚拟机隔离。
- 如果中断，`python -m diet run --resume` 只处理还未创建目录的任务。已尝试但中断的请求不会被重复调用。请在运行结束后生成报告，缺失记录保留。重新抽样的分数不必与本项目相同。默认报告路径是 `reports/novel`，新采样请使用 `--out` 保存到别处。

#### 复评

第二轮针对已冻结的 18 份原始作答，最多再用 18 个会话。只将原始提交和还原全文分开呈现，规则见[复评说明](experiments/novel/review-v2.json)。`review-register` 会核对本机原始事件和首轮公开结果。缺少原始事件的新副本可用 `verify` 重建全部复评输入，或用 `review-replay` 离线复算。

```powershell
python -m diet review-register
python -m diet review-run
python -m diet review-report
python -m diet review-replay
```

同样可用 `review-run --resume` 继续尚未开始的复评。已经完成的轮次不重复扣用量。变更题目、环境、判据或改用新一批答卷时，给新协议独立的 ID 和锁文件，先保存再运行。不要修改历史锁文件来适应新结果。

### 在其他仓库使用

通用扫描只需 Python，若目标是 Git 仓库则还需 Git。将结果写到目标仓库以外的空目录。

```powershell
python -m diet scan 'D:\src\my-project' --out '.lab\my-audit'
```

Git 仓库只读跟踪文件的当前内容。普通目录扫描文件，排除常见构建、环境、数据库和凭据路径。含私密数据的仓库应先导出经过筛选的快照。输出中可能有原文，默认保存在本地。通用扫描不上传数据，不改目标项目。

- `files.json` 记录文件字节、用途、估算量、加载方式与证据 ID。`statements.jsonl` 逐条列出路径、行号、稳定 ID、原文、分类、重复与疑似冲突。`trace.json` 留给人工查证。`null` 或 `unknown` 表示暂不能判定。
- L1 为可判定约束，L2 为接口契约，L3 为流程与策略，L4 为判断与审美，L5 为任务知识。处理建议有 REMOVE、ENFORCE、GENERATE、LAZY_LOAD、KEEP、PROTECT、INVESTIGATE。它们不触发文件删除。L5 不进入普通删除实验。
- 通用部分识别 Markdown、隐藏规则、技能和本地链接、常见模板及源码提示线索。复杂模板、运行时组合、隐含引用需要目标仓库适配。当前只有 Novel Director 提供从源码编译描述符、真实提示组装与自动验收的适配器。

复用实验方法时，先区分开发者指令和产品内指令。固定 Git 树，选择一个可重现的问题。参考 `experiments/novel/` 建立原文锚点、实现、正反例和保留边界。接着在新的研究版本中替换 `diet/design.py` 的资料视图和 `diet/score.py` 的验收器。共用任务知识单独计算哈希，改动前后必须一致。评委输入采用 `diet/review.py` 的 `packet`，显式区分实际提交和还原产物。先运行离线正反对照，再冻结新轮次。每个仓库需要自己的验收标准。

## 数据与许可

`.lab/` 保存快照、依赖、完整扫描、测试和构建副本。`.runs/` 保存按试次分开的实际输入、CLI 事件、暴露记录、答卷、diff、日志、构建产物索引与评分。两者都被 Git 忽略。第一阶段的提示、输出格式和运行配置保存在各次的 `request.json`。自主治理研究用每次尝试的 `input.json` 记录实际请求包。CLI 事件不等于服务端内部记录。公开目录收录可复算的证据、评分和报告，省去账号文件与本地运行环境。

本项目采用 [MIT 许可](LICENSE)。Novel Director 的引用材料和补丁上下文保留上游署名。d3-dsv 的原始材料遵循随附的 [ISC 许可](experiments/acm/d3/LICENSE)。实验使用独立快照和虚构书稿。实验结束后发布的工作台选材分支与复现使用的冻结版本相互独立。

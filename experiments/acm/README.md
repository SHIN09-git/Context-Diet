# 运行与复核自主上下文实验

在项目根目录运行命令。项目有两个命令入口。`diet` 保留第一阶段静态消融。`acm` 对应[自主治理研究](../../reports/acm/README.md)。每个协议的评分与锁文件单独保存。

[研究设计与可观测边界](METHOD.md)说明每个策略能做什么、宿主为何需要保留少量固定规则、硬限制与实际 Token 的区别。

## 三分钟复核

准备 Python 3.11 或更新版本。以下命令只读随项目提供的档案，无需模型、登录、网络、工作台或 npm。

```powershell
python -m acm demo
python -m acm.synthesis
```

第一条命令用一次真实模型实验的记录重建虚构账册的上下文动作和业务判定，逐次显示目标原件与源签是否可见。第二条命令核对所有已启动研究、跨研究会话去重、查看页中的每一份请求包和评分、合格成本、校准记录、容量检查的准入决定和[汇总账](../../reports/acm/summary.json)。网页档案可以下载后在支持 `DecompressionStream` 的浏览器里直接打开。所有数据内嵌，页面不会发送网络请求。

如需单独验证发布的模型输入，运行 `python -m unittest tests.test_release -v`。这项[离线检查](../../tests/test_release.py)逐轮对照完整组的原件目录，按实际字节提取正文并核对硬规则，还会查找评委或作答请求中是否含样本编号或会话哈希。

|协议|以登记文本和锁文件为准|复核命令中的选择项|
|---|---|---|
|[v1](v1.json) · [锁](v1.lock.json)|工程、小说、跨期账册，A 至 D 四组|省略或 `--protocol v1`|
|[v2](v2.json) · [锁](v2.lock.json)|合袋账册，新增目录起步 E 和按号选册的强对照 C|`--protocol v2`|
|[limit](limit.json) · [锁](limit.lock.json)|条件验证，E 的输入硬上限降至 24,000 字节|`--protocol limit`。先查[准入结果](../../reports/acm/limit/eligibility.json)，只有已实际运行才有可回放档案|

## 选择验证深度

|操作|能验证的内容|本地依赖|
|---|---|---|
|`python -m acm audit`|核对预登记、档案校验和、唯一会话、轨迹哈希链、计量记录、评分算术、分组和复验选择|Python 3.11+，无网络|
|`python -m acm replay`|按已记录回答重建每一轮输入，检查完整请求包，执行沙箱测试、工作台校验和自动评分，重建评委收到的输入|隔离快照、Node.js、锁定 npm 依赖|
|`python -m acm replay --raw main`|增加本机原始请求、CLI 事件、提交文件、源版本和每轮回执的交叉核对|还需原执行机的 `.runs`|
|`python -m acm run --id new-sample --subscription`|重新抽样，产生新的回答和评委结果|消耗已登录订阅，见下文|

前三项均不启动作答或评委模型。离线回放不能证明服务商实际计费、确认外部身份或重建不可见的服务内部状态。重新抽样会有随机差异。

## 安装隔离环境

实测 Python 3.12.10、Node.js 24.14.0、Git 和 npm。第一个命令获取锁定的 [Novel Director 快照](../novel/source.json) 和第一阶段依赖。已有合格快照和依赖时可略过。它会核对 Git 提交和整棵树，拒绝有未跟踪文件的目录。第二个命令在本实验目录安装 esbuild 和 QuickJS Wasm，禁止安装脚本。

```powershell
python -m diet prepare
npm ci --prefix experiments/acm --ignore-scripts --no-fund --no-audit
python -m acm check
python -m acm check --protocol v2
python -m acm check --protocol limit
python -m unittest discover -s tests -v
python -m acm replay
python -m acm replay --protocol v2
python -m acm replay --protocol limit
```

`check` 会核对预登记源文件及工作台 Git 树，`audit` 则可以直接读取发布包中的哈希和数据。`replay` 执行档案里的候选代码，需信任仓库的适配器和锁定依赖。只在隔离环境中处理第三方改过的档案。这里不依赖本机原始会话目录。

软件工程样本来自 [d3-dsv](https://github.com/d3/d3-dsv/tree/485751b00344f95f0fd9aee75e262ee09eef7f88)，已包含本题实际使用的原文和 [ISC 许可](d3/LICENSE)。工作台使用固定版本中的纯服务函数，模型只处理虚构书稿。无需工作台账号、作者书库、桌面自动化或正式仓库路径。不要把现有工作树放到 `.lab/snapshot`。

## 逐项查看证据

在 [v1 评分卡](../../reports/acm/v1/scores.csv) 或 [v2 评分卡](../../reports/acm/v2/scores.csv) 找到 `id`。下面以 v1 自主组第一次账册提交为例。数字参数表示第几次作答请求，`store` 展示各版原件，`card` 包含逐步输入清单、回答、变更回执、评分和用量。核对另一项研究时，在 `inspect` 后加 `--protocol v2` 并换用对应 ID。

```powershell
python -m acm inspect 188ca5ab12d038a6 4
python -m acm inspect 188ca5ab12d038a6 delivery
python -m acm inspect 188ca5ab12d038a6 judge
python -m acm inspect 188ca5ab12d038a6 card
python -m acm inspect 188ca5ab12d038a6 store
```

每份 `card.steps[i].view` 都带原文版本、字节数、文本 SHA-256 和实际请求的 SHA-256。`memory` 是本次操作请求及回执，`applied` 对照上一次操作与本次实际投递。最后一轮没有下一次投递，不能把其请求直接算作成功。日志含模型的业务输出和简短交接，不采集不可见的推理内容。

[汇总账](../../reports/acm/summary.json)里的 `studies.<协议>.handoffs` 是额外的交接分析。对已逐字核对正确的签号，程序先定位交单时的请求，再去掉紧邻的上次交接。只有签号出现在交接中、且去掉该段后其余输入全部不含该字串时，才把 `only_in_memo` 记为真。旧稿、已提交草表或其他检索结果里有副本都会排除。它能证明投递来源，无法证明模型在另一种上下文下会怎样回答。

### 数据文件

|文件|内容与边界|
|---|---|
|`evidence.json.gz`|每份交付、每次结构化回答和评委原文、用量、轨迹、登记摘要、会话标识的哈希和计量预留。完整请求正文通过冻结代码和原件重建。登录文件与原始账号事件不发布|
|`checksums.json`|核心证据包、两份 JSON 和三份 CSV 的字节校验和。外部签名仍须另行提供|
|`scores.csv`、`trials.json`|逐样本质量、失败、后期错误、计量、耗时、动作、恢复证据和签号轨迹|
|`sessions.csv`、`operations.csv`|各评分卡逐次作答、评委及操作。技术补救和无评分卡的请求另查 `evidence.json.gz` 中的 `observed` 与 `extras`|
|`results.json`、`tables.md`|分组、复验触发原因、合并敏感性结果。条件容量检查只作配对展示|
|`differences.json`、`differences.md`|按同一变体的请求序号分解作答差额。逐一去掉配对块的结果属于登记后的敏感性分析|
|`index.html`|逐轮请求、资料轨迹、业务回执、实际交付和盲评的离线查看页。可用 `#样本ID/轮次/flow` 定位|

### 重建派生文件

在已准备依赖的独立副本中运行。生成器对已有路径只接受字节一致的内容。不同 Python 或压缩库版本可能产生字节不同、解压后相同的 gzip。比较不同环境时以 `audit` 和 `replay` 为准。以下命令不会启动模型。

```powershell
python -m acm.tables
python -m acm.decompose
python -m acm.explorer
python -m acm.compatibility
python -m acm.feedback
python -m acm.tables --protocol v2
python -m acm.decompose --protocol v2
python -m acm.explorer --protocol v2
python -m acm.explorer --protocol limit
python -m acm.capacity
```

`compatibility` 使用[单独冻结的诊断集](d3-diagnostic.lock.json)，不给任何正式样本重新计分。`feedback` 核对工程题最后一批需求发布后的各版代码，并用新的原版对照入口复查所有有分歧的样例。`explorer` 和 `replay` 都需要先核对快照。校准记录保留了较早的模型窗口、操作说明和实际请求，独立于主实验。

`python -m acm.capacity` 只依赖 Python 和本轮已归档的容量样本。它核对每一次指定分册的搜索在改为[整段调阅](HOST.md#取回一段原文)后，原文是否能在同一上限内投递。该诊断只比较下一次请求的字节数，未生成新的模型回答或成绩。参见[容量分析](../../reports/acm/limit/readout.md)。

## 在独立目录重新抽样

只在明确愿意消耗订阅额度时执行。命令使用已登录 ChatGPT 的 Codex CLI 0.177.1 和 `gpt-6.3-astra` 的 `medium` 档。它会新建独立的临时配置，使用同一文件系统中现有订阅登录文件的临时硬链接。配置所在的文件系统须支持硬链接。不会读取 API 密钥来补足容量。若系统存在多个 CLI，可先将 `DIET_CODEX` 设为正确可执行文件的绝对路径，将 `CODEX_HOME` 设为相应的登录目录。不要将登录凭证放入项目。

```powershell
python -m acm quota
python -m acm run --id new-sample --subscription
python -m acm status --id new-sample
```

`status` 也可以在另一个终端查看。新样本写入 `.runs/acm/v1/new-sample`。系统在预留会话前核对次数，并按 [协议](v1.json) 查询用量。外部并发、已在运行的请求和额度回报延迟可能使实际用量超过最后一次读数。达到停止条件后不要重复启动以越过它。若进程异常退出，保留 `active`、已预留记录和原始数据以供核对，避免重复消耗。

等到实验结束后，以下命令将独立结果写入 `.runs/acm/v1/new-sample/report`，不覆盖随项目发布的研究。`main` 是历史报告的保留名称。复做 v2 时给以下命令和上面的 `run`、`status` 都加上 `--protocol v2`。预登记机制、评分或题目发生变化时，应另建研究。

```powershell
python -m acm archive --id new-sample
python -m acm audit --id new-sample
python -m acm replay --id new-sample --raw new-sample
python -m acm.tables --id new-sample
python -m acm.decompose --id new-sample
python -m acm.explorer --id new-sample
```

## 将操作接口接到别的业务

新任务先看 [Host 接入样例](HOST.md)，它提供逐次请求、用量校验和恢复日志。以下是底层接口。

[上下文存储](../../acm/memory.py) 只需 Python。主机用 `Shelf("D")` 建立会话，按业务更新调用 `put`，每次从 `render` 得到完整新请求。调用方必须使用独立、无历史消息的推理会话。主机验证结构后把模型返回的 `memory` 交给 `change`。模型发来的业务指令由业务适配器单独检查并执行，不允许把非结构化指令直接当作系统命令。业务工具结果以新版本回写，下一轮重新生成请求。

|模型操作|效果|
|---|---|
|`read`|只为下一次请求调阅某版原件，可指定 `ch1@1`|
|`search`|在已发布资料中按字面串查找片段，可限定单个资料或版本|
|`drop`、`restore`|移出常驻区，或持续装回最新版全文|
|`summarize`|用模型写出的较短文本替代刚读到的原件。不能直接套用到已有摘要，原件不变|
|`pin`、`unpin`|固定原件，或解除模型自选的固定状态|
|`first`|前移常驻项，不改原文|

业务接入示例见 [工程](../../acm/code.py)、[虚构工作台](../../acm/novel.py) 和 [跨期账册](../../acm/ledger.py)。每个任务都实现 `release`、`act`、`deliverable`、`evaluate`、`blind`。在新研究中定义自己的业务类和评分入口，保留已登记的源码。不要把验收答案、未发布材料或其他实验的日志放进可搜索的资料库。即使模型卸载了某份文本，权限检查、原始版本和提交规则仍由主机保管。

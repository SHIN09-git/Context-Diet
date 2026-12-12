# 运行与复核自主上下文实验

在项目根目录运行命令。第一阶段保留在 `experiments/novel` 和 `reports/novel`，两套预登记、提交物和评分均独立。

## 选择验证深度

|操作|能验证的内容|本地依赖|
|---|---|---|
|`python -m acm audit`|核对预登记、档案校验和、唯一会话、轨迹哈希链、计量记录、评分算术、分组和复验选择|Python 3.11+，无网络|
|`python -m acm replay`|按已记录回答重建每一轮输入，执行沙箱测试、工作台校验和自动评分，重建评委收到的输入|隔离快照、Node.js、锁定 npm 依赖|
|`python -m acm replay --raw main`|增加本机原始请求、CLI 事件、提交文件、源版本和每轮回执的交叉核对|还需原执行机的 `.runs`|
|`python -m acm run --id new-sample --subscription`|重新抽样，产生新的回答和评委结果|消耗已登录订阅，见下文|

前三项均不启动作答或评委模型。离线回放不能证明服务商实际计费、确认外部身份或重建不可见的服务内部状态。重新抽样会有随机差异。

## 安装隔离环境

实测 Python 3.12.10、Node.js 24.14.0、Git 和 npm。第一个命令获取锁定的 [Novel Director 快照](../novel/source.json) 和第一阶段依赖。已有合格快照和依赖时可略过。它会核对 Git 提交和整棵树，拒绝有未跟踪文件的目录。第二个命令在本实验目录安装 esbuild 和 QuickJS Wasm，禁止安装脚本。

```powershell
python -m diet prepare
npm ci --prefix experiments/acm --ignore-scripts --no-fund --no-audit
python -m acm check
python -m unittest discover -s tests -v
python -m acm replay
```

软件工程样本来自 [d3-dsv](https://github.com/d3/d3-dsv/tree/485751b00344f95f0fd9aee75e262ee09eef7f88)，已包含本题实际使用的原文和 [ISC 许可](d3/LICENSE)。工作台使用固定版本中的纯服务函数，模型只处理虚构书稿。无需工作台账号、作者书库、桌面自动化或正式仓库路径。不要把现有工作树放到 `.lab/snapshot`。

## 逐项查看证据

在 [scores.csv](../../reports/acm/v1/scores.csv) 找到 `id`，例如第一组账册中的一份提交。数字参数表示第几次作答请求，`store` 展示各版原件，`card` 包含逐步输入清单、回答、变更回执、评分和用量。

```powershell
python -m acm inspect 27f8e2c18f72169e 1
python -m acm inspect 27f8e2c18f72169e delivery
python -m acm inspect 27f8e2c18f72169e judge
python -m acm inspect 27f8e2c18f72169e card
python -m acm inspect 27f8e2c18f72169e store
```

每份 `card.steps[i].view` 都带原文版本、字节数、文本 SHA-256 和实际请求的 SHA-256。`memory` 是本次操作请求及回执，`applied` 对照上一次操作与本次实际投递。最后一轮没有下一次投递，不能把其请求直接算作成功。日志含模型的业务输出和简短交接，不采集不可见的推理内容。

## 在独立目录重新抽样

只在明确愿意消耗订阅额度时执行。命令使用已登录 ChatGPT 的 Codex CLI 0.177.1 和 `gpt-6.3-astra` 的 `medium` 档。它会新建独立的临时配置，使用同一文件系统中现有订阅登录文件的临时硬链接。配置所在的文件系统须支持硬链接。不会读取 API 密钥来补足容量。若系统存在多个 CLI，可先将 `DIET_CODEX` 设为正确可执行文件的绝对路径，将 `CODEX_HOME` 设为相应的登录目录。不要将登录凭证放入项目。

```powershell
python -m acm quota
python -m acm run --id new-sample --subscription
python -m acm status --id new-sample
```

`status` 也可以在另一个终端查看。新样本写入 `.runs/acm/v1/new-sample`。系统在预留会话前核对次数，并按 [协议](v1.json) 查询用量。外部并发、已在运行的请求和额度回报延迟可能使实际用量超过最后一次读数。达到停止条件后不要重复启动以越过它。若进程异常退出，保留 `active`、已预留记录和原始数据以供核对，避免重复消耗。已封存的研究报告不接受覆盖。新的研究应另设登记和报告路径。

## 将操作接口接到别的业务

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

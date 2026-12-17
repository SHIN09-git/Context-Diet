# 在自己的业务中使用上下文运行时

[Host](../../acm/host.py) 是可嵌入的 Python 接口。你可以用它为一个独立业务对象提供上下文操作、逐次请求、响应检查、日志和本地恢复。它不自动启动模型。项目包含严格固定的科研执行器和这个供新接入使用的入口，两者共享同一套上下文存储与动作执行逻辑。

## 查看模型可用的动作

以下命令只打印结构，离线可用。

```powershell
python -m acm.host novel
python -m acm.host novel --arm E
python -m acm.host code
python -m acm.host ledger --arm C
```

自主策略的每次回答包含 `memory`、`memo`、`work`。前者可以为空，最后一项完全由业务定义。模型只能提出动作，业务执行权限和原件保管都在调用方。固定策略只把读和搜索放进动作枚举。任务对象、工具权限和硬规则由宿主提供。

用 `Host(job, arm="D")` 从全部已发布资料开始。用 `Host(job, arm="E")` 让首轮发布的事实、技能、源码参考和普通文档只显示目录。两者都始终投递硬规则。标成工作稿的可编辑文件仍会随首次发布进入活跃区。后续资料发布和调阅逻辑相同，模型自行选择操作。这里的 `C` 使用通用词项检索，第二轮实验的按号选册只适用于合袋账册。

一个只展示操作字段的例子如下。移出后，下一次独立请求不含被移出正文。第一个动作的原件仍在目录中，第二个动作把指定分册里的片段送到下一轮。

```json
[
  {"op":"drop","key":"press/1","text":""},
  {"op":"search","key":"book/A","text":"A022"}
]
```

### 取回一段原文

如果需要的文字比搜索片段长，但不需要整册，可以由模型在 `read` 的键后加 `#p`。例如，调阅 E 册第一版中含 E007 的完整段落。

```json
{"op":"read","key":"book/E@1#p","text":"E007"}
```

[段落读取器](../../acm/passages.py)在指定版本中按空行分段，精确查找模型提供的字串。定位词最多 120 个 UTF-8 字节，可在一个段落内重复。没有命中或命中多个段落时拒绝操作。段落只投递一次，保留原始换行，不进入永久原件库，也不会替换硬规则。读取某个段落不会赋予模型给整册写摘要的资格。

回执中的 `parent` 和 `parent_sha256` 指向原件，`byte_range` 是从零开始、右端不含的 UTF-8 字节区间，`source` 是取回段落的 SHA-256。下一轮的 `applied` 可以核对该段是否实际出现。选段过大时走原有的容量暂停流程。接口向新接入的所有策略开放。它来自[容量实验后的离线检查](../../reports/acm/limit/readout.md)，没有改动任何登记任务。

## 可选：由模型保留多段原文

仅在新接入中使用 `Host(job, exact_spans=True)`（D/E）。模型可以保留指定版本的若干原段或只调阅一次，原件、硬规则与容量检查不变。[动作、边界和离线结果](EXACT_SPANS.md)。默认仍沿用旧协议。

## 可选：模型分页找原件

对目录大的新任务使用 D/E 的 paged_catalogue=True。模型决定查哪段目录；原件和激活决策不变。见[操作、版本边界和 120 轮复算](PAGED_CATALOGUE.md)。

## 配对测量与占额恢复

用[离线配对运行入口](PAIR_GATE.md)固定同一资料、配置与预算，比较旧上下文和新能力。入口不调用模型；接真实服务前需另确认访问与配额。

## 可选：提交前核对这轮的原文证据

选择 ProvenanceHost 才启用，普通 Host 默认不变。模型自己决定引用哪一版；宿主核对这轮实际送达的字节，并区分当前和明确的历史引用。[约束与独立复测](EXACT_PROOF.md)。

## 接到已授权的订阅模型

以下示例**会消耗订阅**。若要复算正式成绩，请改用 [复核步骤](README.md)，不要执行本段。示例只向 CLI 发送隔离的虚构资料。先确认本机登录、CLI 版本、配额、工作台快照和 npm 依赖符合要求。示例设置最多 11 次作答，无自动重试，不包含评委。每一次都从空会话开始。

```python
from pathlib import Path
from tempfile import mkdtemp

from acm.base import TRACES, save
from acm.host import Host
from acm.novel import Novel
from acm.provider import invoke, quota, version

version()
TRACES.mkdir(parents=True, exist_ok=True)
folder = Path(mkdtemp(dir=TRACES, prefix="personal-"))
host = Host(Novel(1), arm="D", turns=11, byte_limit=48000)
while not host.finished:
    quota()
    packet = host.request()
    save(folder / "journal.json", host.journal())
    _, measured = invoke(packet.prompt, packet.schema, folder / f"call-{packet.turn:02}")
    receipt = host.accept(measured)
    save(folder / "journal.json", host.journal())
    print(packet.turn, receipt["feedback"])
print(host.job.done, folder)
```

`host.finished` 也可能表示用尽请求数。只有 `host.job.done` 表示业务对象接受了交付。无论模型返回什么都要执行自己的验收。示例不向正式书库写入内容。

`Host` 信任调用方从提供商获取的计量记录，不能直接信任模型自报用量。使用其他传输层时也要由传输层强制设置会话容量、启动次数、请求时限和身份隔离。不得把专有数据发送给未授权的服务。这里的 CLI 适配器只允许订阅登录，并按预登记本地上限检查输入与输出。服务端内部生成量只能在收到用量事件后核对。

## 恢复已确认的请求

```python
from acm.base import load

resumed = Host.restore(Novel(1), load(folder / "journal.json"))
assert resumed.journal() == host.journal()
```

恢复会重放历史动作，核对每个请求、回执、来源档案和最终状态。仅对无外部副作用的隔离业务对象使用。真实系统应在回放时接入只读快照，并对已办业务使用幂等提交。存在未决请求、传输失败、预算不一致或来源变动时，`restore` 会停止。先核对原始记录，不能盲目补发。

## 新任务的最小接口

1. 定义一个继承 [Job](../../acm/base.py) 的类，给出 `name`、`contract` 和 `schema`。后者只定义业务动作。模型无法设置本地路径、启动命令或增加预算。
2. 用 `release(shelf, turn)` 发布本轮可见的原件和硬规则。硬约束用 `rule`，事实用 `fact`，通用技能用 `skill`。在实际业务入口重复检查所有可机械判定的权限、作者锁句、时限和状态不变量。
3. 用 `act(work, shelf, turn)` 验证请求。先在临时对象上检查整批变更，成功后才把新版 `work` 写入存储。对未通过的动作抛出 `Invalid`。不要把隐藏答案塞进错误信息。交付时设置 `done`。
4. 用 `deliverable()` 返回可归档的业务结果。只有要加入正式研究时才需要 `evaluate()`、`blind()`、评分规则和新预登记。自定义任务例子在 [test_host.py](../../tests/test_host.py)。

主机把 `render` 的结果交给新的无状态调用。把生成的视图追加到保留全部旧消息的线程里，会破坏移出和卸载的语义。审计日志应当对模型不可见。日志哈希可以发现错误或不一致，不能取代外部签名、权限管理或不可变存储。

### 自定义合同的检查范围

用 `acm.base.shape` 声明字段全部必填、禁止额外字段的对象。可以嵌套对象、数组、字符串、整数和布尔值。数组支持 `minItems` 和 `maxItems`，字符串支持 `enum`、`minLength` 和 `maxLength`，整数支持 `minimum` 和 `maximum`。字符串长度按 Unicode 码点计。字节配额以 UTF-8 单独计算。`title` 和 `description` 只提供说明。

`Host` 在构造时拒绝不支持的关键字或相互矛盾的上下界。收到回复后，它先检查结构和上述界限，再执行上下文与业务动作。字段超界属于传输合同失败，整次拒收并停止。符合结构但违反业务权限的动作仍由业务入口处理。如果硬规则等必要内容本身就装不下，`request()` 抛出 `Fault` 并停止该实例。只有可选正文过多时，模型才会收到暂停业务、重新选材的机会。详见[离线边界测试](../../tests/test_host.py)。

## 依据实验调整的接口

- 冻结的小说工作流在执行时才提示每批最多 6 条审稿和 10 处替换。新入口把条数、章节编号和长度约束写入 JSON Schema，业务端仍然拒绝非法提交。结构已做本地校验。正式调用记录来自旧结构，新结构的用量与得分尚未实测。
- 旧工程题用 Python 的 CSV 解析器核对用户自选样例。在未闭合引号、非法尾字符等情况下，原库的处理可能不同。`CompatibleCode` 对自选样例实际执行固定版本的原解析器。两边都在 QuickJS 的 Wasm 沙箱中运行。官方 v1 成绩保留原参照。
- 摘要只对应一版明确读到过的原文。要再压缩同一项，先调回原件。更新的工作稿不继承旧摘要。这限制了连续转述的错误传播，不能保证首次摘要正确。

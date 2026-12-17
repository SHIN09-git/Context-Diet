# 配对运行入口：候选与旧版共用数据、请求预算和验收

PairGate 是**离线控制端**，不会调用模型、访问网络、登录或购买额度。它给经过授权的调用方生成逐轮独立请求、绑定模型和推理设置、记录计量回执，然后让真正的 Host 检查动作并应用到虚构业务。默认计划只允许脚本测试。它提供的是正式测试所需的运行能力，不是已得到的正式模型成绩。

## 两套冻结夹具

- [账册配置](pairgate-sandbox.json)：固定数据、固定预算，按同一案例配对比较原 E、E 加原段、E 加原段与分页三种能力。流程在原先的 Dispatch 业务入口评分，不依靠回帖包含某个关键词。
- [游标与修订配置](pairgate-revision.json)：两臂都启用原段，只改变是否分页；每例要分别交历史和当前的值、来源版本、原文链接。四例含稳定、在游标之后发布、在游标之前发布、只有草稿而应弃答。两臂从相同生成种子和字节指纹开始。

游标夹具第 1 次查询仅返回 case/027、case/032，当时已经有 case/090。之后发布更正 case/014。沿用 case/032 之后的游标，即使 since=1，也不能看到这条较小的新键；在同一发布轮重开 delta 查询，可以得到 case/014。**这是实时字典序目录的合同，不是自动替模型纠偏的逻辑。** 手动测试包含旧值被当成当前时的明确扣分，以及只有未签字记录时的正确弃答。报告把未完成、预算/信封停止、旧值误报、漏当前值和合理弃答分开，不能把失败记为零花费的成功。

## 本地流程

在有父目录的空路径初始化。以下命令可在不连接任何服务的环境执行：

    python -m acm.pairgate init .runs/revision-pairs experiments/acm/pairgate-revision.json
    python -m acm.pairgate reserve .runs/revision-pairs > packet.json
    python -m acm.pairgate report .runs/revision-pairs

reserve 先把票据以独占方式写入并同步磁盘，再打印提示、结构合同、系统约束与本轮票据。它不会发送报文。每个案例与模式有同样的最坏请求次数和 Token 预留。尚有未结票据时，禁止重新 reservation。若确定无法拿到该次真实用量，操作人可显式 abandon，整笔预留保守扣减，试次以未观测状态收口，不冒充失败或成功的模型答案：

    python -m acm.pairgate abandon .runs/revision-pairs <ticket-id> provider-unconfirmed

接受一条**已获许可的可信传输层**提供的回执：

    python -m acm.pairgate accept .runs/revision-pairs receipt.json

回执必须包含从票据原样复制的 ticket（票据 id）、schema_sha256、system_sha256、configuration（精确模型与推理设置），usage_source，以及旧 Host 支持的 call（绑定 prompt_sha256、不同的 thread_sha256、实际 JSON 回复、UTF-8 计数、耗时与 Token 用量；禁止内置工具）。原始未缓存与缓存输入、输出及其内部推理分别按调用方真实记录提供。Host 会拒绝不同模型/设置、令牌或时间超限、输入不对应、复用会话、越权动作。外部计量不可由模型自报，也不能由期望模型名反推。配置锁、真实素材授权、网络调用、订阅预算和服务端硬上限由启动者负责，PairGate 不替外部请求提供价格保证。

实验计划 kind=scripted 阻止把脚本回放标成正式结果。只有在另确认授权与预算后，才从新计划设置 kind=authorized-transport、将 configuration 替换成真实且可独立核验的设置。不要修改已经冻结的目录或将模拟统计同真实结果合并。试次使用受控虚构资料，不接正式工作台。接受或放弃后重新打开 Run 快照；目录中的既有结果只读。日志重放会核对源代码、数据指纹、请求包和业务结果，但 Git/文件哈希不是外部签名。

## 复跑

    python -B -m unittest tests.test_pairgate tests.test_revision_case -v
    python -B -m acm.synthesis

脚本测试走真实 Host 请求和业务回执：两臂给出预定核账答案后分别得到 100/100 个自动字段，无硬违规；这验证路线和评分接通，不验证模型能在该预算内独立完成。游标四例则验证实际报文的版本、新排序范围和可区分结局。若随后进行真实对照，应分别保留用量、准确率、完成率、解释性失败与删失案例；不能把本文件当成真实模型跑完的报告。

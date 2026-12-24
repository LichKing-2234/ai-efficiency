# 私有现场适配合同 v2

[私有控制器](ae-private-controller.md)和[公开演练](ae-public-controller.md)只装入同一受信工具树中的 `deploy/delivery/private_field.py`。交接点是[固定接口](delivery/field_port.py)。入口、现场模块和 CI 必须重新核定同一提交、树、工具指纹与判据。接口本身不提供构建、制品存取、现场操作或验收能力。缺少模块、动作、可信原件或授权时停在原单。

## 调用和原件

模块导出常量 `PROTOCOL = "ae-private-field-v2"` 和精确等于下表动作集合的 `ACTIONS`。以下都是同步函数。禁止根据订单加载代码、命令、模块名、回调地址或外接通道。

- `validate(config, site, actors)` 只读核对配置、制品库范围、实际身份、专属站点与动作支持。只有布尔值 `True` 可以继续。该函数不能创建资源。
- `perform(job)` 只在独立批准、目录持久受理和控制器首次写入意图后调用一次。再次核对目标、当地容量、隔离性及权限。以 `accepted.request` 为键，在实际写入前持久化操作标识和意图。返回终态或 `None`。
- `original(job)` 仅查同一操作及权威原件。已受理等待、丢回复和中断后均走此口。没有可核事实时返回 `None`，不得重新执行。已知失败和未知写入应如实返回并保留。
- `wait(job, seconds)` 有界等待原操作事件。返回值只唤醒，随后重查 `original`。禁止新建定时器、后台服务或自动化。
- `verify(job)` 由授权方另行只读重查实际来源，独立重建同一结果。它不接收拟签回包或摘要，不能照抄执行日志或只验证执行端自报。

`FieldJob` 包含 `root repo request approval accepted config`。前两者是仓外私有目录和独立应用检出。请求、批准和受理记录完整传入。配置取本单预先固定的 `field.json`。使用 `scope.anchor grant source target repo`、请求摘要和操作标识归属本单。`scope.lane` 为 `private` 或 `public-rehearsal`。公开模式只改变代码和检查的可见性，现场始终私有。公开模式的前版为固定红版，起点是仅附加获准控制文件的本机单亲提交。现场端不得改写授权、控制器、调度及 v1 日志。

设 `K=fingerprint(request)`，`P=sha256(wire(approval))`。持久受理含 `request=K approval=P actor operation at`。终态精确包含以下字段。

~~~text
request approval actor operation outcome started_at at evidence data
~~~

前四项逐字回填原受理。时间为 UTC Unix 整秒，实际起始须在本次短期批准和请求期限内，`at` 来自真实完成时刻。长任务可以超过启动窗口。重查时不得改写原时刻。`outcome` 取 `done failed unknown` 之一，`data` 为对象。`evidence` 固定 `root/field/<K 去掉 sha256:>/original` 的原始字节摘要。该文件为本次新取得的非空脱敏外证，最大 4 MiB。可为包含大件原件位置及摘要的来源索引。目录 0700、文件 0600，拒绝链接。独立核验者须能从实际后端重查原件。不得用回包、审批、日志、合成记录或同一证据的另一种编码替代。各步骤内的证据另行独立保存。

## 动作

`site` 精确包含 `control` 中的 `local field capacity`。容量和可用量字段均为 `cpu_millis memory_bytes disk_bytes` 三个正整数，逐项不得不足。目标 `target.context` 必须等于本单新建的 `local.name`。沿用 v1 的目标字段标识逻辑工作负载和容器，绝不将此名称解析为 Kubernetes 集群或远端连接。唯一可写的运行环境是获准的一次性本机 Colima 环境，卷、网络、合成数据、制品库权限和计费边界全部预先核实。

首次两步的 `request.v1=null`，还没有 `scope.start`。表中每个动作单独核准。表格列出 `arguments` 和成功的 `data`。未列出的字段不能加入回包。

| action | arguments | data |
| --- | --- | --- |
| preflight | local target previous_release required | local target observed_at available isolated=true vacant=true |
| provision | 上一步全部参数和 preflight 回执摘要 | local target observed_at before environment fixture |
| build | implementation repository | repository commit tree build index images |
| inspect-artifact | build 回执摘要 | artifact order |
| observe | challenge | live export |
| verify-local | plan site after | source plan order local environment fixture image platform running isolated observed_at evidence |
| assign | case step mode | instance |
| measure | case step mode instance token executor assignment | 原 v1 result |
| resume-read | case step mode stopped | instance proof |

- 预检只读。确认闲置、独占、旧实例保护、本机容量及私有不可变制品存取后才可创建。创建前再核。实际运行上一版，按 [v1 起点](ae-delivery.md)产生完整 `before`，时间等于本次 `observed_at`。`environment fixture` 分别标识真实新环境与全新合成数据。不能把历史 Kubernetes 记录写成新环境的当前观察。
- `build` 只在最终候选双审清空后执行一次。`commit tree` 是候选提交和树，`build index` 是不同的构建及 OCI 索引摘要，`images` 仅含目标平台及其子摘要。独立验物方须从授权库实取并核对构建来源、索引、子清单及不可变身份，返回字节对应的 `artifact` 和下列本机订单。全程禁止重建或按可变标签晋级。
- 本机订单精确含 `version=1 tool target candidate image suite environment fixture cases start previous_release colima`。`colima=site`。除本机范围外，其余沿用 [v1](ae-delivery.md) 正反例、前版、起点及等价实例合同。冻结套件在 `root / ("reviews-" + scope["round"][7:]) / "suite.json"`。
- `observe.live` 沿用带实际构建映射的全量运行观察。`export` 精确含 `source="colima-capacity" target local environment available observed_at evidence challenge`。两个观察均核本次 `challenge=start` 和独立来源。工具对比起点连续性、完整提交图及真实容量。`verify-local` 独立实查验收实例，`source="colima-inspect"`，回填计划头、订单摘要及真实身份，`running=isolated=true`，时间严格晚于 `after`。本机证据使用单独的 `--private-colima` 校验与 `colima-ready` 事件，不能流入普通 `merge`、`gate` 或服务端预演。
- 指派、测量和只读续领沿用[原动作表](ae-flow.md#动作与原件)。只向测量端交当前步骤和认领令牌，不交预期。写入只执行一次，失败或结果未知不可重放。独验、裁定、GitHub 操作和 CI 核对由控制器完成。

## 公开模式的只读准备

在首次受理前，外层用 [`delivery.private_field.read_intake`](ae-isolated.md#外层一次受理的只读编译) 对照同版工具、受信清单和独立原件，固定判据、红版、现场配置、容量、出站和恢复依据。现场执行端的[本机实现](ae-isolated.md)使用同一 `FieldJob`，只在独立签发及受理后允许实际预检和创建。默认直连。[受限 Docker Hub 回环出口](ae-isolated.md#docker-hub-取物出口)只供本单宿主取物端使用。编译输出不证明授权、可用性或实测结果。

## 公开模式的三次现场对照

`scope.lane=public-rehearsal` 时，以下字段和阶段**全部必需**。私有策略沿用原表。五个动作在原 `arguments` 中增加同一 `baseline`，按[红版核定来源](ae-public-controller.md#先核真实起点)取值。动作集合与调用签名仍为 v2。只有独立核准方复查来源、`verify(job)` 重建原收据并封印后，才可进入下一步。

| baseline 字段 | 唯一来源 |
| --- | --- |
| `run job tag commit` | [preview.225 原构建](https://github.com/LichKing-2234/ai-efficiency/actions/runs/50019814678/job/154194865117)的运行 ID、作业 ID（整数）、`v0.1.0-preview.225` 和原提交。 |
| `index image platform configuration` | 签准的原 OCI 索引、前版平台子摘要、目标平台和 `previous.json` 中固定的恢复配置摘要。 |
| `executor case step` | 冻结测量器、用例和只读步骤标识。控制器不下发红版缺陷值或修复预期。 |

1. `preflight` 在创建现场前从授权制品源按摘要只读实取，核来源、平台、原配置和可恢复性。`data` 增加 `baseline` 原样回填。在本动作 `root/field/<K 去前缀>/` 内保留 `previous-index.oci` 和 `previous-manifest.oci` 的未重编码原始字节。控制器核二者的 SHA-256、唯一目标平台、描述符摘要和长度。来源不明、内容缺失或平台不符即停。
2. `provision` 只在新建专属环境按上一步验过的子摘要和配置启动红版。实查 `before.managed` 和全部 `before.running`，实测原缺陷，核零业务保存。`data` 增加下表 `comparison`。控制器核原件、缺陷值及实际运行身份后才可 `start` 和派实施。制品检查或容器就绪单独通过均不够。
3. 候选只构建一次，仍走原 `inspect-artifact`、完整正反例、独验、裁定、普通 PR、两轮自然 CI 和真实读回。`inspect-promotion` 除原要求外，在同一专属环境、同一数据集对已晋级的候选摘要执行同一只读对照，`data` 增加 `comparison`。必须达到该步骤的修复预期。独验者另取初始红版及本次晋级原件，核对可比性、行为和副作用。
4. `restore` 使用 `baseline` 中同一红版索引、子摘要和配置，禁止按标签解析或重新构建。`inspect-restore` 在原 `data` 中增加 `comparison`，独立重查实际运行状态，按同一只读步骤重新复现原缺陷，确认零业务保存。缺任一原件均不得 `close`。

`comparison` 精确含 `actual runtime probe saves`。`actual` 是本次观测的 HTTP 状态码或约定状态向量摘要。后三项为各自同名 `.json` 文件的原始字节摘要。文件放在**本动作** `root/field/<K 去前缀>/`，与 `original` 分开。三次对照分别提供新原件，不得复用。每份文件含以下公共字段及表内字段。

~~~text
request operation environment fixture source at instance
~~~

`request operation` 取本动作持久受理，`environment fixture` 始终绑定同一次 `provision`。`instance` 是这次实际容器实例的身份摘要，三个文件必须一致。`at` 取原观察 UTC 整秒，满足本次 `started_at ≤ saves.since ≤ runtime.at ≤ probe.at ≤ saves.at ≤ observed_at ≤ at`，末尾 `at` 为本动作真实完成时间。

| 文件 | source | 额外字段及检查 |
| --- | --- | --- |
| `runtime.json` | `colima-inspect` | `platform commit index image`。两次红版另含 `configuration`。核实拉取的不可变子摘要与运行中容器的真实对应关系。候选取原构建的 `candidate index image`，另由合后 `subject` 绑定同树集成提交。 |
| `probe.json` | `read-only-probe` | `executor case step actual`。取实际读回，不可用预期值、封印或 HTTP 请求成功代替判据约定的状态。 |
| `saves.json` | `business-save-audit` | `since attempts committed before after`。从观测前起采集隔离目标的保存请求和实际提交，前后对同范围业务数据取摘要。两个计数均为整数零且摘要相同。禁止只比较末态推断没有中间保存。 |

实际提供方须从独立运行时、探针和审计后端取得上述脱敏投影，并在 `original` 保留来源索引与原始依据。`verify` 必须按原事件标识和时刻重查外部来源，不能因为三个本地文件相符就通过。所有镜像信息、数据、日志、请求标识和原件仅在本机受控范围内保管。控制器在恢复回放时再次核对这些原件。上面各阶段复用现有动作的同一 `K` 和 `operation`。现场端须给动作内每次写入留持久意图，中断后只通过 `original` 和 `wait` 接原操作。不可再建环境、重做保存、补跑探针或第二次恢复。

## 合后授权和恢复

一次受理中的独立策略必须预先明确 `post_merge="same-digest-verify-restore-close"` 并逐项列出合后动作。仅在自然 PR 四项、真实 squash 合入、集成分支读回和对应 push 四项全部核实后，才由授权通道按实际收据逐次签发短期 `policy`。不代写 `human`。合后每个现场动作均在表内字段外附加相同的 `subject` 参数，结果也须原样返回 `subject` 和本次 `observed_at`。

[subject](delivery/promotion.py) 按原请求范围逐项取 `anchor grant target site provision environment fixture candidate tree suite round build build_id artifact index image application number pr pr_ci merge integrated main_receipt main_ci`。`build` 是构建回执摘要，`build_id` 是实际构建标识，`artifact` 是独立验物回执。`candidate` 为制品来源，`integrated` 为实际同树 squash 提交。两者不能互换。`active` 和下表的 `candidate` 都是 `{commit, image}`。前版取上一版固定值，新版取候选及同一目标平台摘要。

| action | 额外 arguments | 额外 data |
| --- | --- | --- |
| prepare-promotion | previous_release | active 为前版，candidate 为新版，available，isolated=true |
| promote | prepared | active 为新版 |
| inspect-promotion | promotion | active 为新版，ready=true，isolated=true，checks |
| restore | validation，previous_release | active 为前版 |
| inspect-restore | restoration | active 为前版，ready=true，isolated=true |
| close | restored | closed=true |
| inspect-close | closure | environment_absent=true，volume_absent=true，network_absent=true，others_unchanged=true |

`prepared promotion validation restoration restored closure` 依次引用前一步回执。`promote` 在准备观察后 300 秒内起动，写前重查集成提交和原推送作业。`inspect-promotion` 为每个需求返回 `positive negative side_effects` 三个独立的现场外证摘要。只做本次新读观察，不重放先前写入。控制器另派全新原生 `independent-site-check` 独验会话核实本次晋级与现场原件，其回执才可用于恢复。恢复前版并实查后，仅收口本次新建的专属资源，保留原件并核对既有资源未变。

中断时由[同一控制器原地恢复](ae-private-controller.md#原地恢复)。已执行但回执未索引时，`wait` 只等待原事件，`original` 只查原操作。任何已归属的失败、拒签、变更或未知结果都停止后续动作。现场可能仍存在，不能宣称已恢复、自动清理或换单重试。全部成功才有 `private-restored-and-closed` 或 `public-rehearsal-restored-and-closed`。不签发正式发布、生产准入或生产验收。

# 原目标的前台监护

[目标控制器](delivery/goal.py)可以在送达委托时独立启动。整个目标只使用一份原始委托、一个私有目录和同一个外部锚。换聊天、交接、开单、CI 完成或控制器退出都不建立第二个计时起点。只有原目标的独立实体验收原件或明确取消能结案。

## 接入和防漏

在已有的本机 Run 中使用同一受信检出。旧入口限定原协调会话。需由受派者运行时，在原委托中固定下述 `supervision`，由该席位用自身身份调用。Python 用 `-IBS`，只将该检出的 `deploy` 绝对路径加入 `sys.path[0]`。受理方可以直接调用以下接口。

```python
from delivery.common import Blocked
from delivery.goal import Goal

watch = Goal(root, anchor)
initial = watch.check("entrusted", originals=verified_records)
state = watch.check("before-return", wait_ms=remaining_foreground_ms)
if not state["can_return"]:
    raise Blocked("goal-uncovered")
```

保留私有 `state`，由上层已有的交回路径处理 `goal-uncovered`。监护器只提示原链，不能派新任务、改负责人、审批、执行原业务或代签。原会话在每次准备结束和最后一个业务任务退出时必须检查 `can_return`。无覆盖时保留负责人、可做步骤、解除方、条件、回交路径和下次到点，不能报告目标完成。有覆盖也只允许当前调用交回，完成与否单看 `closed`。

- 事件名为 `entrusted`、`before-return`、`task-exit`、`admitted`、`blocked`、`native`、`resume`、`timeout`。任一名称只唤醒重读，消息体、已读标志、评论、CI 绿灯和普通回信均不作凭据。
- 接入受理时用原目录调用 `watch.check("admitted", originals=[admission_record])`。已有独立订单授权的调用方可把同一对象作为 `delivery.controller.control(args, goal=watch)` 的关键字参数。核对订单摘要、原协调身份、Run、代次和二进制后，提供方等待返回、原生工人终态和控制器返回时分别复查。驱动方核实所派任务或派发已终止，即使另一索引、邮件或报告尚缺，也在等候补件前复查目标。终态提示本身不能补作回执。内层等待取原时限与最近到点的较小值。整秒提供方按秒向上取整，本机补件退避按毫秒限时，醒后重核。重复未读退出邮件不触发连续空转。不延长动作许可、订单或收件期限。
- 调用方另读 `watch.last`。监护失败记 `supervision-unavailable` 和 `can_return=false`，保留原业务的真实返回或失败。监护不能把未知写入变成重试。原 `flow --controller` 不自动绑定新目标，原 `--status` 不挂接监护。受理端仍须把本目标经过核验的业务任务交给监护器，未登记的任务不会被猜作执行者。
- 复查和前台守候可独立执行 `deploy/ae-delivery goal --root "$ROOT" --anchor "$ANCHOR" --event before-return --wait-ms 1800000`。只在已核定的前台身份下运行。该命令可能提示原链，无需订单、部署许可或 CI。它没有导入外来消息作凭据的选项。缺少承接时退出 1 并给出 `goal-uncovered`，不会因观察调用成功而放行。CLI 只输出精简状态，不输出人员、原件和任务标识。私有调用结果与日志仍须由持有人保存。
- `wait_ms` 是单次前台原生等待预算，0 至 1800000，默认 0。通过现有 `orchestration check --run … --peek --wait --types worker_done,escalation,handoff,question,decision_gate --timeout-ms …` 在当前进程内等到事件、有效期或提醒点。等待时释放写锁。碰到未读批次重核一次，返回 `wake=unread` 给原会话正常处理，不消费、不确认、不在旧批次上循环。用尽预算且未到下一时点时保留 `next_at`，返回 `budget-ended`。恰好到点先核原件，预算已尽可直接返回。早退空包或等待错误返回 `listener-unavailable`。已证早退从失效时刻截断等待。仅有读取错误时，本次不能凭这个等待交回，仍须复查。两级都已尝试后，受派前台仍可在剩余预算内等至授权截止。此时监听失败既不撤销既有尝试，也不证明实收。已读时重读任务和派发原件，并只读原 Run 收件箱最近 100 条，历史邮件缺失不能当作未发生。

## 受信输入

使用仓外独占 0700 规范绝对目录，文件 0600、无链接。持有人创建 `mandate.json` 等原件时就要指定 0600，不依赖宿主的默认权限。监护器只读核验委托文件。沿用 [flow](ae-flow.md) 的规范 JSON 和 LF。各摘要均为 `sha256:` 加 64 个小写十六进制字符。时刻均为 UTC Unix **毫秒**，窗口左闭右开。持有人先核对实际委托、路由、原始时刻、目标、职责和已有 Run。目录内的输入不能给自己背书。

`original` 保存已脱敏的原始委托，`anchor` 是独立保管的 `mandate.json` 完整原始字节摘要。该文件含以下字段。

| 字段 | 来源 |
| --- | --- |
| `version location goal received_at target` | 1、`delivery.flow.directory(root)`、`original` 字节摘要、首次真实送达毫秒、原实体验收范围及判据的固定摘要 |
| `coordinator run generation binaries` | 既有协调会话、原 Run、实际 consumer_generation 和只含 orca 程序摘要的对象 |
| `owner origin` | 原负责人及原委托会话。会话地址一律为 `orca_session_id:` 加小写 UUID |
| `verifier`（可选） | 已确定的独立验收原件保管人。尚未确定时省略，后续只允许原委托方以原件绑定一次 |
| `supervision`（可选） | 原协调方核定的同 Run 受派前台和有效期，见下文。省略时维持原协调方入口 |
| `handover`（可选） | 原目标首次交接专用。只含原保管域标识 `registry` 和既有唯一持有人承诺摘要 `holder`。要求原负责人兼原协调者，原委托会话不同，受派模式为 `original` |
| `origin_route`（可选） | 只在新的 `original` 首批锚定前固定。仅为两个原收件方核准下述跨域地址与发件权限，不授予任务、监听其他域或业务权限 |
| `coverage`（可选） | 新的 `original` 首批可固定其他域的受命工作和已结束的独立等待。只用于核算同一目标的覆盖区间 |
| `direct`（可选） | 原委托预先核定的单个负责人直接操作，固定 `stage next subject until`，独立于订单 |
| `stages` | 阶段名到 `{next,needs}` 的非空无环图。`next` 是核定的下一步标识，`needs` 是其前置阶段名数组。阶段、步骤、条件和选项为小写英文字母开头的字母、数字或短横线，最长 40 字符，只作提示，无命令解释 |

可信宿主在一次 `check` 中可交入一批 `originals`。每项是一对 `(expected, raw)`，分别为独立取得的投影字节摘要和规范投影 bytes。每份投影含 `goal at kind by proof` 和下表字段。`proof` 锚定原始依据，按其十六进制部分从固定 `root/proofs/` 私有目录重读非空文件，不跟随来信路径。引用其他投影时用其完整字节摘要。重复输入不得刷新期限，事后补件按原始事件时间排序。

| kind | 额外字段及语义 |
| --- | --- |
| `assigned` | `stage next session taskId dispatchId spec until`。实际业务执行者、具体下一步及其有效依据。`spec` 是真实任务全文 UTF-8 字节摘要。失联后只有重新核实的新进展原件可续接 |
| `observed` | `ref` 指经核定的业务分派。由原协调者交接下述专属事实，`at` 为实际观察毫秒。只用于受派前台的原目标模式 |
| `execution-bound` | 仅首批交接模式。原协调方在已核 `admitted` 后，以同一 `order` 及独立的 `run generation coordinator` 原件绑定一次执行域 |
| `holder-wait` | 仅首批交接模式。原负责人为其阻断投影固定 `stage blocker holder channel trigger until`，解除者须为原负责人。只接受已核定的持有人、观察席的固定 `dispatch:<派发号>` 和 `handoff` |
| `historical-wait` | 只随首批交接的旧等待，须同时固定原阻断、实际唤醒、时限和解除原件。不能续作当前等待 |
| `notice-result` | 仅补首批中结果未知的原尝试。原协调方交 `ref status`，以及下述原账对应的 `request` 和 `message`。禁止变更尝试及其结果 |
| `dispatch-reviewed` | 仅在交接后，由原负责人按下述复核流程提交。额外字段 `ref` 指向已记的派发冲突事件。不能选取新时钟或签发提示 |
| `direct` | `stage next until` 与委托的直接操作严格一致。独立原委托方核实已发生的负责人操作后提供，`at` 为首次核实正在执行的毫秒 |
| `blocked` | `stage reason resolver condition`。只封住该阶段和依赖项。身份、范围、受理或写入未知分别为 `identity-unknown scope-unknown admission-unknown write-unknown`，此时条件只能是 `read-original`。另有 `dependency permission failure user-decision` |
| `wait` | `stage blocker session taskId dispatchId spec until trigger`。`blocker` 指原阻断，解除者必须是同一真实执行者。只有原协调前台可凭已核派发的 `worker_done` 等待。受派观察席不能靠另一派发的终态获得覆盖 |
| `decision` | `stage blocker basis choices until`。必须是已核实确需本人决定的原始待办，关联 `user-decision` 和原委托会话。依据限定 `permission cost scope irreversible`，至少两个不同选项 |
| `released` | `ref reason`。原阻断只有其解除者凭原件报 `resolved`。执行、等待或决定可按真实变化登记 `failed exited lost invalid-route answered resolved` |
| `stage-done`、`admitted` | 分别只附 `stage`、`order`。后者固定原 flow 文件字节摘要。两者均不结案 |
| `verifier-bound`、`entity-accepted`、`cancelled` | 分别附验收保管人 `session`、原 `target`、原 `target`。原委托方绑定保管人或确认明确取消，独立保管人提供已核实的实体验收原件。首次指定、后绑及重开均排除原负责人、监护协调者和所有受派监护席位 |

除表中另指的解除者、原委托方和独立验收保管人外，`by` 为原负责人。可信宿主必须从原授权链独立核实来源、角色、原件和业务语义，再交投影及独立锚。例如，验收必须覆盖原实体和原判据，单一布尔值、软件测试、阶段回执或自报不能替代。监护器核字节、身份、引用与时序，不鉴定投影签发者，也不从任意文件内容推断实体验收结论。同一系统用户的文件权限不构成对其他同 UID 进程的安全隔离。私有目录、投影来源和日志头由原持有人独立保管，禁止复制、回滚或重建目标以重发提醒。

## 受派前台和最小交接

[身份适配](delivery/goal_access.py)的 `supervision` 含 `mode goal target coordinator at until seats`。前三个身份关联值与委托完全一致，`at` 为真实核定时刻，`until` 为有限截止。模式 `original` 只能有一个 `observer` 席。模式 `receipt-test` 必须另有独立的 `owner` 和 `origin` 两个测试席，均为同一 Run 已获授权的非本人受监督工人。测试席和观察席均须与原负责人、委托会话、协调者及验收保管人分离。会话、任务、派发和终端分别唯一。测试必须另用隔离的匿名委托、独立原件及目录，不能用于真实目标，除明确取消外不接收其他业务原件。

各席位的固定投影用 `goal_access.seat(config, role, actor, bound_run, task, show)` 从协调者已核的 `run-current` 返回的 Run、`task-list` 的原行及对应的 `worker-show` 产生。保留 `role session taskId dispatchId run generation handle spec identity`。协调者须核对实际职责、任务全文和外部委托后固定摘要。只交该投影，不能把原任务正文、派发能力、私有原账或其他会话的邮件转给观察者。受派者每次打开和准备提示都按自身真实会话读 `dispatch-show --task` 和 `worker-show --dispatch`，核原协调者、Run、消费代次、派发与会话、终端、属主、准入运行时和实际可达性。任何取代、撤权、过期或漂移均停止。受派者只用自己的 `--dispatch` 等候，不读原 Run 收件箱、不切换 Run，也不能用身份参数冒充原协调者。

受派前台需要原协调专属事实时，原保管链用 `goal_access.project(config, assigned_bytes, task, show, at, until)` 从原生核查产生必要投影，按上述 `proof` 和 `observed` 交接。投影丢失、过期或无法核实，须沿原账重核。收到与投影匹配的终态后仍按真实终态时钟收口。其他派发的 `worker_done` 不会唤醒本席位，不能将它登记为本席位的有效等待。原协调与执行在不同 Run 时，原侧在已核受理后用 `check("admitted", originals=...)` 交接，执行端不读原 Run。`Goal.attach` 仍只接受同一协调者、同一 Run、同代次并已核受理的订单。

## 首批交接与恢复

仅对事先选定此模式的原委托使用[交接接口](delivery/goal_handover.py)。不改旧锚或旧日志。保管域是监护执行目录 `root` 的既有私有父目录。每个目标在同一保管域只能有一份外部固定件。生成次序如下。

1. 原保管方先核原委托、受托席和持有人承诺，在 `mandate.handover` 只放 `registry=directory(root.parent)` 和 `holder`。按 `wire(mandate)` 原字节一次固定 `anchor=sha256(wire(mandate))`。此时还没有首批清单、来源头或清单摘要。原送达、范围接续及原生身份由原保管链核准。
2. 原协调方仅在自己的授权域核查首批来源。受理侧只读 `Batch` 约定含 `goal anchor head holder received originals observations attempts`。前三个摘要分别指原目标、上述完整锚和独立核准的来源日志头。`holder` 必须等于原承诺，`received` 保留首次 UTC 投递原串，按原生格式换算的毫秒必须等于 `received_at`。受理侧的 `prepare(trust)` 没有导入、签发或发送语义。
3. 原协调方用 `raw = goal_handover.manifest(config, root, batch, at=through, until=expiry, proof=coverage)` 生成规范字节。`through` 是首批实核截止，`expiry` 是首批导入许可上界，均在原受派有效期内。`coverage` 是外部独立核查覆盖范围、历史时段、当前状态、源进程和既有尝试的非空原件摘要，沿 `proofs` 复核。未核、缺页或未明范围不得固定。清单含 `version=1 goal anchor head holder received at until proof` 及三组按摘要排序的完整投影索引。
4. 原受托方独立比对上述来源、职责和根头，按 `expected=sha256(raw)` 在 `root.parent` 独占固定 `goal-holder-<goal 的 64 位十六进制部分>`，内容仅为 `wire({anchor, holder, head, expected})`。`goal_handover.commitment(config, raw)` 只返回比较用的文件名和规范字节，不能建立信任、写件或批准导入。已有固定件只比对，禁止覆盖、移动保管域、另领或自签。私有权限不能隔离同 UID 写入者，唯一性依赖独立保管该域及外锚。
5. 受派观察席用自己的真实身份调用下列接口。导入和重开均重读外部固定件；只给调用参数或本目录自制文件不能通过。独立保存返回的导入头，供后续比对。

```python
watch = Goal(root, anchor)
receipt = watch.handover(expected, raw, originals=batch.originals,
                         observations=batch.observations, attempts=batch.attempts)
state = watch.check("resume")
```

`originals` 是非空的 `(sha256(raw), raw)` 元组序列，沿用上表规范投影，原件先由保管链交入 `proofs`。`observations` 是 `goal_access.project` 产生的规范 bytes 元组，按原分派引用自动构成 `observed`，不重复放入 `originals`。每个分派有对应观察，仍在执的必须有有效投影。当前状态不明时不能只交一个空列表。三个序列均用 tuple，按字节摘要核齐且不得重复。原始收发材料不经此接口外发。

`attempts` 为规范 bytes 元组，每份只含 `goal level key gap_since issued_at status proof` 及确有的 `request message`。两级 `owner` 和 `origin` 分别核原截止及 `fingerprint([goal, level, gap_since])`。成功的 `accepted queued` 要有实际消息号，`unknown rejected` 不带消息号。早到的退出补件可前移真实空档，原发送键仍占用同一空档的相应级别。旧尝试在私有明细标为 `historical`，不推测当时的发件席，不代查他人请求。

若先按终态任务索引尝试，后补同一派发的高精度完成钟使起点进位，原保管方须分别交两次实际观察的原投影。发出时或之前已有的观察须能复现原起点。仅移除发出后才观察到的同一派发、同一原始毫秒的精度更正，再用其他全部证据重放，也须能复现原起点。单凭相差一毫秒、事后才见的组合快照或其他派发的退出均不足以认定同段。首批合交、分批补件和重开均核对原尝试。即使只补等待、本人决定或解除，也重放历史键。与首批合交同样冲突的补件不得入账。

在线尝试按发出前已入账的观察核同一派发的精度更正。同段按级别去重，原键、发出时刻、当时的截止及结果原件保持不变。未尝试的下一级按更正后的起点计算。真正恢复后再失去承接形成新段。若迟到证据重划了区间，实际发生在新段内且已到该级时点的本地尝试仍占该级，早于新时点的旧提示不能抵扣。在线到点和结案欠发使用同一归段规则。

首批只在有效期内以一个 `handover` 事件记账，无发送。返回 `{head, holder, cutoff}`。其中 `head` 是该导入事件的固定头，区别于来源头和后续检查头；`cutoff` 是本次导入实际 UTC 毫秒。在受派许可内重交同一清单只返回原结果，不刷新截止。首批落盘前中断只能凭原件续接，撕裂、缺件、根头或授权冲突即停。已到或早于 `cutoff` 的时点只审计，未结束区间的历史欠发用 `ended_at=null` 和 `audit_through` 表示。之后的时点仍按原连续空档计算。先前阻断不倒发提示，恢复后再空档单独记录。

未知尝试或当前可能有承接却无法核实，交回 `read-original`，不开新动作。首批未知结果只接受原协调方核原账后的 `notice-result`，`ref` 指原尝试 bytes 摘要。有原请求号时必须完全一致，无号时不补造。结果只可为带消息号的 `accepted queued` 或不带消息号的明确 `rejected`，同一尝试只能补一次。保留最早未知、原件和结果时刻。旧路径的本次发送可凭独立收件对账。带 `origin_route` 的发送必须先由原发端核准原回包，再由各自收端独立核收。丢失、未见、缺号、状态查询完成均不授权重发。

完整首批导入后，`check` 接受影响覆盖或退出时点的补件时也先在原日志记 `segment-input`。它只固定同批呈交关系，不改变清单、取钟、输入签名或交接前缀。来源与目标相符的覆盖材料在缺件或中断后仍须整组重交。独立结案原件按下文单独核实。此时完整模式的检查结果另列 `pending_inputs` 原摘要，命令摘要只给数量。缺件期间只查原账，保留其他独立职责，不能沿受影响的旧在执或空档新发或核算欠发。不同授权域的输入不能占用该目标。已经固定的原钟不能由一次矛盾重读替换，单独被拒、没有任何新来源或更紧见证的重复读数也不能消除原有事实。

完整模式核明进展与永久退出相冲时，由 `dispatch-conflict` 保管该冲突涉及的原件，其他未核齐的同批项仍然待核。真实收件对账和独立复核沿用各自的原停点。结案后只按原约补核历史，不借旧待核件新增工作。有限后段仍须逐项按下述受托流程核销，不能因时间等价跳过原件。两种模式均不承认日志尚未持久记录、来源方未交接或原件已缺失的事实。

### 有独立恢复依据的有限后段

只有原委托明确允许且旧缺页能与后段完全切开时，才可在同一目标的首次交接选择[有限接口](delivery/goal_segment.py)。它沿用原委托字节、首次投递原串、同一外锚、原持有人、受派观察席、`origin_route` 双端和原有验收分母。不得把缺页批次交给完整接口。已经交接或已有外部固定件时只能比对原账，不能切模式、另开实例、迁根、重受理或另找发件人。直接模式与隔离收件保持各自原合同。

原保管方必须能独立核实全部代次连续性、当前唯一占有、旧授权和发送能力失效、重开和恢复排他、队列与迟到原件不再影响后段。旧进程已退、未读到消息、空目录等均不足为据。交界须有同目标实际履职及其原始进展，另有对应的受命身份、任务和派发原件。登记、仅派单、续令、回复、监督和普通待问均不能划界。由各域核齐交界时仍可能生效的执行、等待、本人待决、终态、撤权和全部已知尝试。缺件能否排除影响由原独立保管方据原件裁定。无法裁定或旧空档可能与后段相连时只查原账。

沿用首批的第 1、2 步。此时 `Batch` 和核验头只证明从实际恢复至首批实核截止的完整性，另保留跨界影响和旧尝试。每份独立依据按摘要交入 `proofs`。保管方按以下次序形成比较件。

1. `boundary` 为规范字节，含 `goal target anchor holder head received through owner origin observer recovery epochs carried proofs`。其中 `through` 等于首批实核截止，`observer` 为原受派席投影的 `fingerprint`。`proofs` 逐项给出 `lineage exclusive intents queue returns work waits decisions closures revocations` 的不同原件摘要，涵盖代次、排他、在途和各类交界状态或其不适用依据。`carried` 为所有交界时点及以前的已交事实摘要升序表，含按 `goal_handover.observation` 转换的观察。更晚看到的原件也参加回算。
2. `epochs` 为非空的旧代清单，每代有唯一 `run generation`。确未授予发送能力的给出独立 `unissued` 依据摘要。其余逐代固定 `retired_at` 及 `grant send reopen recover` 四份失效依据摘要和该代 `attempts` 的原字节摘要升序表。所有代次合起来恰好覆盖首批尝试且无重复，原尝试不得晚于该代失效时刻。交界前的尝试只记原键和结果，不能证明旧空档或抵扣后段。跨界同键、重叠不清或未知回执不得追发。
3. `recovery` 含 `at claim observation role proof`。交界 `at` 取有据实际开始时刻，`claim` 指同刻 `assigned` 的摘要，`observation` 指同一职责的原生观察投影字节摘要，`role` 为 `implementation review verification` 之一。独立 `proof` 指规范业务进展投影，含 `goal target holder run generation taskId dispatchId session identity role stage next at until action source`。其中 `identity` 对应观察的原生身份摘要，`action=business-progress` 只标明原件类别，`source` 必须另指独立核过的实际业务产出原件。交界时仍须有该项有效执行。仅有状态或投影字段不能证明业务发生。
4. 用 `raw = goal_segment.manifest(config, root, batch, at=through, until=expiry, proof=coverage, boundary=boundary)` 固定版本 2。按同一 `goal_handover.commitment(config, raw)` 独占固定原持有人。首批和之后每次核验都由原保管方复核两个原收端、唯一持有人及从交界至当次核验的完整原账。调用 `goal_segment.review(config, raw, head=head, cursor=cursor, at=checked, until=expiry, proofs=proofs, prompt=prompt)` 取得规范比较件。`proofs` 分别引用当次 `permission coverage exclusive` 原件。比较件保存在 `proofs`，其摘要用作下文原 `goal_route.lease` 的 `permission`，核验时刻和期限必须相同。首批用原 `batch.head`、`cursor=sha256(raw)` 和 `prompt=None`。比较函数不签发、授权或写保管域。

```python
receipt = watch.handover_segment(sha256(raw), raw, originals=batch.originals,
                                  observations=batch.observations, attempts=batch.attempts)
position = watch.segment_status()
state = watch.check("resume")
```

导入、只读位置和检查结果均保留 `mode=limited`、投递原串、`unverified`、`verified_from` 和交界摘要。导入回执和检查在 `segment` 内返回这些值。未知区间从原始投递至交界前，不能算全期通过，也不推断早段欠发。导入无发送，重复导入只返回原回执。`segment_status()` 只读原账给出当前 `cursor changed_at`，不批准动作，默认 `pending`。独立核验须绑定这个位置及核到的来源头。新事实、实际尝试、回执或处理改变位置。失联、缺证、既有授权回退、迟到事实推翻交界或核验过期时停止，保留原账。后补证据须重新核准，未决先查原件。已知终态仍停，不借结案补发。

仅对仍未恢复的后段空档，从最后有效承接实际结束算两级时点。有效等待、本人待决、独立执行及终态仍按原规则共同判定。接入前已经过的时间照计，已恢复的区间只审计。到点后、每级发前，保管方还须核清既有占位、旧代冲突、当前路由及全部最新事实，在当次比较件单独固定 `prompt={level, gap_since, key}`，键仍为 `fingerprint([goal, level, gap_since])`。未获该级核验只返回 `read-original`。占位后须重新核验下一位置，不能以同一比较件跨两级。阻断仍列可做项，不另发其他类型消息。已发、明确拒绝、未确认及发前抑制均保留原占位。原收端核收与处理不授予执行权。独占保管、真实原件的语义和时限内持续覆盖需要外部保证，软件不能从摘要推断它们，更不能保证检查与外部发送原子。

#### 有限后段的补件和独立复核

后段核验未通过时，详细结果的 `active` 仍单列能从已采信原件独立核实的当期在执。待核组不给新职责记功。同一派发的身份、时钟、解除或所依赖的原件、执行域存在争议时，暂不列该职责。每轮重新核证，按同刻最短新鲜期到界撤去在执，不能据过期推断退出。其他独立职责仍可见，但整体保持 `indeterminate=true`，未结案时不得交回、推算空档、认定欠发或发出提示。沿用已有唤醒原因或 `read-original`，命令摘要不披露职责明细。

业务进展的 `source` 必须与本目标已知的控制材料分开。首批、补件、重开和当前授权比对都排除同一原件的重复用途，包括受命记录及其依据、原始投递、观察、授权及其底账、既有尝试和保管依据。原址批准件和当次授权内的两端观察、执行投影内的观察子记录也有各自的规范字节。取出子记录、增减末尾 LF 或另存原摘要文本，均不能充作产出。程序只比较已知身份和字节，无法鉴别一份未标明用途的外部材料是否真是业务产出。原保管方仍须独立核实这一点。

首批格式和 `handover` 前缀不变。交接后，持锁的已验真观察席在校验补件原文和联合核算前，先把同一目标、来源合格的新投影按摘要写入 `segment-input`。此时 `cursor` 即已改变。该事件保留待核材料，不参与执行、退出或尝试计数。通过全部核查才以 `facts` 采信。同批中互相冲突的材料不能拆开部分采信。独立核实的目标结案不裁决这些冲突。已见的冲突、缺页或中断使旧核验失效。`segment_status()` 的 `pending_inputs` 列未核销摘要，`retired_heads` 列已退役的来源头。即使重新打开、空输入、重交首批或换发逐级比较件，仍有待核材料就只查原账。已入账的停止、尝试和未决结果原样保留。

同一批中先前已待核的投影也随新件记入 `segment-input`。重叠的提交按共同出现的关系联核，重复或调序不刷新位置。先前只留有单项记录时，原本就只能绑定一次的验收席、执行域、直接履职及同一对象的处置或回执也不能任选其一。缺项补齐后可按原 `check(..., originals=...)` 重交这一组尚待核的原件及补件。无关的独立退出等证据仍可单独核实。已采信的事实不重复入账。实际恢复会按原时点重算。只有经独立复查证实交错或无效的材料才能按下列步骤排除。真实冲突尚未裁清时不能办理排除，也不能覆盖既有事实。

1. 原独立保管方按当前 `segment_status()` 的位置核原账。用新来源头及逐件独立依据生成 `goal_segment.reconciliation(config, raw, head=new_head, cursor=position["cursor"], at=checked, excluded=excluded)`。其中 `excluded` 将每个要排除的待核摘要映射到不同的排除依据原件摘要，不能用待核材料自身或旧授权。把比较件和依据保留在 `proofs`。
2. 保管方按原 `review` 和原址授权流程固定同一头、位置和时刻，将本次比较件摘要用于 `proofs["coverage"]`，另核本次权限和唯一占有，`prompt=None`。只在原授权域核定，不改原锚、持有人、原交接或地址。
3. 原观察席调用 `Goal.reconcile_segment()`，按原身份、位置、有效期与独立原件核对。成功只记 `segment-reconciled` 并交回新位置，不能发送。旧来源头不再生效。未排除的原件仍须核实，已排除的不能再入账。结果未知先查原位置和日志。全部核清后仍须另取绑定新位置的核验及对应级别的批准。已占用的级别不重发。

裁定和重开按原日志复核曾见的授权、两端见证、比较件及所引底账。按每次裁定当时已呈交的范围，复读 `segment-input` 指向的观察原件。待核件纵未被采信，其原生 `source`、规范 `observation` 及内含的控制记录也不能用于排除自身或其他件。后到的待核件不回填此前的裁定。这些原件及其摘要不能兼作独立排除依据。已核来源但比现有核验更早的授权首次另记 `route-stale`，不降低原时限、不启用也不计尝试。同一清单已见的来源头即使在待核期间、过期、发生冲突或未获准发送，也不能换位置或换时间变作新裁定头。允许重读同一份当前裁定。新裁定使先前的头退役，不能重新引用它们逐级批准。缺少相应原件时停查。

原比较件所引 `coverage permission exclusive` 三份底账须按原字节独立保留。裁定、重开、逐级核准与提交前都按摘要复读。过期只结束授权，不解除原件保管责任，也不改变历史效果。恢复缺页只补同一份原件，仍需有效的当级核准。已有占位即使提交前受抑也不重发。若尚无裁定，独立保管方仍可只读位置查缺；检查发现缺件时不使用旧核准。

尚未获锁、调用未交到本席或耐久记录前中断的材料，程序无法从空日志还原。外部保管方须保留原件、暂停旧核验并核对交接结果。忙返回不证明收件。旧软件未记录的冲突同样须由保管方补核，不能用旧版解释新增事件。

### 执行域与等待

原协调方核原 Run 的任务和派发。登记另一执行域时，先由原协调方核准该目标唯一订单和不同的执行协调者，固定 `execution-bound`。原负责人在该域的 `assigned` 或 `wait` 增加 `authority=sha256(binding_bytes)`。只由获准执行协调者核本域任务和派发，调用 `goal_access.project(..., authority=binding_bytes)`，以自己的 `by` 交付 `observed`。任务、派发、会话、代次、原件与生效次序必须吻合。投影函数本身只作最小化，不授权查询或证明谁调用了它。观察席只核自己的席位和可信宿主交接的投影，不能自认执行、替换协调者或转读另一 Run。此路径不改变控制器的同 Run 挂接要求。

原持有人确有可达的交回路径时，原负责人可为依赖、权限或失败阻断交接 `holder-wait`，附独立核验的通道原件。受派模式在首批历史核对、`entrusted`、`before-return` 和恢复时都只把本席的 `holder-wait` 计作可唤醒等待。确需本人决定的 `decision` 仍单独核验。受派席每次核自己的在役派发及 `check --dispatch … --peek --types handoff`，按已有 `wait_ms` 预算用非消费等待接收唤醒。

探测、等待和信箱读取都要求原生调用正常退出、成功信封及由对象组成的 `result.messages` 数组。空数组只表明这次读取成功。命令层或其直接 `mutation` 含错误、拒绝等矛盾信号时，不能确认监听可用或据此核收。单一登记、另一派发的结束或普通来信不产生有效解除。原负责人在确认解除后提交对应 `released`。监听失效、早退和有效期届满均不得继续覆盖，读取暂缺只交回原账复核。读取暂缺时记 `unknown`，不以读错时刻开空档。后续成功读取只可核实原有效期内的等待。独立在执、明确解除及实际截止照常计算。软件本身不运行后台转发器，也不能担保一个已退出的前台收到跨会话唤醒。

#### 已收回关联的原任务

在有权核该来源的原域按原 `taskId` 取唯一的 Task 原行。即使另有执行者仍在执，也要单独核实每个已登记任务。若 `dispatch_id` 和 `assignee_handle` 均明示为 `null`，不要回填原行或按终端名找替代者。独立核同一任务的 `dispatch-show --task` 与原派发的 `worker-show --dispatch`。仅在两次原生读取成功、原始来源和权限有效时，给原 `goal_access.project(..., authority=...)` 增加关键字 `dispatch=dispatch_result["dispatch"]`。其中 `dispatch_result` 是已核成功信封的 `result`，`show` 仍是完整的 worker-show 结果。旧等待的 `goal_coverage.wakeup(..., task=task, show=show, dispatch=...)` 用同一原件，仍须核原消息发端及任务、派发号。原关联未收回时保留原调用。

核验 Task 原文摘要、原域和代次、两端会话、任务和派发号、结构化句柄、本机范围、进程、工作区、启动原串及对应的完成和撤权原串。独立派发未证实完成或撤权时不能只凭双空关联认定离开，也不能沿用宿主的存活外观。只有撤权时只作截断，后续仍可补入独立完成。Task 的结束钟与派发结束钟分别核对，即使只差一毫秒也保存各自原串。新增投影的 `observation.linkage` 只保留索引摘要、状态和派发所核字段的摘要。原协调直读仅为本域已核双空的任务补读本派发。受派观察席不作跨域读取。

初次交接前缺件先停。首批后如双空原行已核而独立补证未齐或有矛盾，来源方用 `goal_access.unlinked(config, assigned_bytes, task, at, until, authority=...)` 交原 `observed` 通道，无执行域时省略 `authority`。这份投影只保留待核索引及已有的 Task 终钟，不能证明派发已结束、履职或失联。原持有人按 `check(..., originals=...)` 持久记录后，`pending_coverage` 标出受影响的职责。重开、过期、重交旧在执观察均不能解除。须补同一派发、同一原索引的独立核验，观察时刻不早于待核件。未有原钟时可后补。原端若无法核对任务归属或未能交入，须停止沿用旧核验并查原账。程序无法从空输入推断外域发生了什么。

原协调者的 `Goal.check` 直接重读本域索引，包括此前仅有 Task 终钟的任务。索引重复、代次、原文或关联冲突不产生失联时刻。已见双空先记待核，再查原派发和执行者。中断、以后读不到或重现旧关联都不能代替这次补证。已验真的退出或撤权继续截断相应进展。只读失败不抹去独立核实的派发终态，也不把读时当作退出。重核只影响依赖该职责的时段。其他执行者仍可承接，独立确认的新空档按其实际起点计时。

待核影响当前空档时返回 `indeterminate`、`pending_coverage` 和 `wake=read-original`，不按该空档新增尝试或欠发。保留派发终钟或身份变化的诊断时，`provisional_since` 及与其同值的兼容显示 `gap_since` 不参与到点判断。补齐原件后按原时段重算，已尝试的级别不重发。

#### Task 的终态值

同一来源域、代次、任务和原派发已明示的 Task 终态 `completed` 或 `failed` 必须一致。仅收回两项关联且补证齐全时仍可确认原结束。派发状态、执行者结果及宿主存活均不能代填 Task 终态。原协调者如另核得同一身份的独立派发结束或撤权，可保留其时点并标明 `index_disputed`，待核的任务值和任务钟不入账。

调用签名不变。来源方保留同版 `project` 和 `wakeup` 返回的原字节。新投影在 Task 已终止时分别带 `observation.task_status` 和 `terminal.task_status`。旧件仅核明示的值，包括 `linkage.status` 和 `unlinked` 的 `status`，不从摘要猜测。完整首批、有限后段及补件联核同源职责与等待，终态互斥时以 `conflicting-goal-task-status` 停查。完整首批后须有晚于首次呈交冲突时刻的同源核验，确认已固定的值。涉及双空的冲突还须有独立关联补证。时间相同或重交旧件均不足以核销。

已知派发结束钟时仍须单独核 Task 终态。合交互斥值且此前未固定终态时，两份均留待核，不能按顺序选取。分交时保留先前已采信的值和相反的待核件。按两值首次同时可见的时刻核后续原证，先呈交一件即中断的时刻不能算作已经出现冲突。空查、调序或重开不改变首次呈交时刻。确认终态也不能替代尚未核实的完成钟、撤权钟或更早的见证上界。有限后段仍按原保管方的独立裁定及逐次核验办理。

### 受理前的只读来源和已结束等待

在原保管域核齐全量来源后，先固定原持有人，再用 [goal_coverage](delivery/goal_coverage.py) 的 `config["coverage"] = goal_coverage.pin(config, work=tuple(grants), waits=tuple(waits))` 纳入新委托，最后算外锚和首批清单。两组均为规范 bytes。原 `Batch`、`manifest`、`handover` 和 `check` 的参数不变。已有根不增补此字段。每项职责和等待都须在首批有对应投影，缺页或来源未决时不得提交一份声称完整的空清单。

每项职责原件由独立保管方核准 `goal target holder run generation coordinator role stage next session taskId dispatchId spec at until proof`。按实际受命的实现、复核、验收工作分别填 `implementation review verification`，`proof` 指独立核准范围的原件。原负责人把 `coverage=sha256(grant_bytes)` 加入限定时段内的 `assigned`，与 `authority` 互斥。只有相应来源协调者核本域的 Task、Dispatch 和真实身份，再用原 `goal_access.project(config, assigned_bytes, task, show, at, until)` 交 `observed`。授权摘要区分来源域、代次和派发，同一域同代同派发只能固定一次。范围、业务性质及来源完整性须由原保管方独立核查，函数不能证明调用者身份。这条路径不要求开单，不能建立执行域、改变收端、代查信箱、发出任务或签发写许可。

并行职责以实际覆盖时段的并集计算，空隙独立计时。观察席、事项开放期、问答及只有登记或失联的记录均不能证明履职。已核在执和原解除可以还原历史。活跃状态按最新观察验证，同刻取更短的有效期。缺少新观察且没有可信终止或解除时保留 `pending_coverage` 和 `read-original`，不以过期时间冒充真实退出，不推断从该职责起的欠发，不新发。结案仍保留原终态，后续只按原件重算历史。失败完成、撤权、不同来源的精度补正、同源冲突和既有发送继续遵守原有规则。

旧等待只计原时限内的实际区间。原负责人先备 `historical-wait` 的通用字段和 `stage blocker target holder run generation coordinator session trigger woke_at until`。`session` 为原解除者，`proof` 绑定独立核实的旧等待、触发条件与监听实际返回依据，`woke_at` 取原返回时刻。旧域保管方用 `goal_coverage.wakeup(config, wait, bound_run, message_bytes, task=task, show=show)` 约减本域原行。`worker_done` 核同派发的终态任务和派发，解除者本人的 `handoff` 不传任务和派发。保留返回 bytes 在 `proofs`，把其摘要作为 `wake` 加回等待再算该项 bytes。首批同时提交该等待、对应 `blocked` 与原负责人对等待的 `released`，实际阻断另由原解除者解除。等待最迟在原期限或真实唤醒两者较早时结束，有其他独立工作时不能掩盖空档。消息出现本身不能证明旧监听曾被唤醒。该投影不授权任何在场监听或当前交回。

同一 Run 的一个原消息号只准归属一段等待。原行没有代次，换代重用同号、改写同号内容或重复引用相同原字节都不能延长等待。不同消息仍须各自有原监听、唤醒和解除原件。

`worker_done` 的约减结果保留原 `worker`、`identity` 及新增的 `terminal`。其中 `spec` 是原职责文本摘要，`dispatch_clock` 为启动原串，`state clock` 为首要终态和原串，另有同件中实际存在的 `also` 伴随时钟。监听只证明首要终态不晚于唤醒，其他来源另按首批实核时点核界。不能借这份投影证明曾在更早的提示时已看到某个补件。

完整首批、有限后段及其重开都按原 Run、代次和派发联核各阶段的职责与等待。核准协调方、原 Task、身份、角色、启动和各自来源的终止原串须相符。等待的实际期限独立计算。已有履职证据时，同派发的完成和撤权同时约束在执，不能沿用未到期的在执观察跨过终态，或用迟到登记重开已结束的派发。唤醒本身不补作业务履职。旧版仅有摘要的唤醒若与职责相交，须交同一 `worker` 摘要的原终态观察，否则停查。新来源可按原有规则补齐，同一来源相差一毫秒或改变原精度都不能改账。

## 负责人直接执行

[直接操作来源](delivery/goal_direct.py)只支持委托明确指定的本版工具离线核验，固定 `subject` 中的 `commit tree tool criteria` 四值、原阶段、下一步和截止。仅当这是该目标已核定的真实工作时才能使用。由原负责人受信宿主在自己原有操作已启动后，将仍在运行的原始 `subprocess.Popen` 交给 `goal_direct.capture(config, child)`。只接受当前 Python 的 `-IBS`、同一检出的 `deploy/ae-delivery assure --offline` 及四个固定参数，完整 argv 由 `goal_direct.command(config)` 给出。监护器不启动此操作。

独立原委托方核对真实来源、动作与目标，将返回的规范字节作为 `direct` 的原件。重开仅以固定的 `/bin/ps` 检查批准的单一 PID、属主、启动时间、运行状态和完整命令，不读环境、不保留命令行。进程消失、停止或发生可见替换即失效。进程启动显示精度为秒，不能靠它单独辨认同秒同命令复用同一 PID 或证明会话归属。必须保留独立宿主核验。进程核验不可用时不放行。其他操作、登记、评论、活动标签、监护自身、无关命令及单独的自述均不获得直接执行覆盖。离线工作结束不能证明实体验收。

原可信宿主取得原子进程退出结果时调用 `goal_direct.finish(config, child, started_bytes)`，以其规范字节作为原负责人 `released` 的依据。必须匹配原启动摘要、PID、退出码、时刻和 `exited` 或 `failed` 原因。成对补件可重放历史区间。该时钟证明宿主读取退出结果的时刻，不反推内核退出瞬间。未取得结果时使用首次可证失联时刻或原定有效期。每份预核绑定只容纳这一原操作。

原负责人兼任协调者时，同样须由独立原委托方核对既有操作。受派观察席不能替负责人生成操作原件。一般会话的在场、回复、状态和角色映射无法证明正在执行哪项获准操作、执行有效期及其终止。当前没有可核对这些事实的通用会话操作原件，因而不将一般直接履职计入覆盖。自行填写的活动或一段命令文本不能替代可信宿主观测。

## 时钟、提示和停点

[原生适配端](delivery/goal_native.py)核当前协调者的 `run-current`，按原 Run 的 `task-list` 及 `worker-show` 复查任务原文、派发、会话、准入运行时、资源属主和实际可达性。只认可核下一步且未失联、失败、过期或被阻断的相关业务执行者。监护本身不算执行。只有所有相关阻断均有有效等待或本人待办且没有独立可做工作时，才可单凭这些等待交回。

派发的 `completedAt` 只在同派发状态为 `completed` 或 `failed` 时证明永久结束。状态缺失、未知或仍为 `dispatched` 却带完成钟时须回查派发原件，后续读取失败不能消除此冲突。已核身份的终态任务 `completed_at` 也能独立证明结束。Task 和派发是不同来源，允许先后有别。宿主仍在线或持有终端不会延长已结束的职责。投影前分别按原始精度核两项及撤权时钟，拒绝确定早于该派发启动的终止。只到一项即计时，两项齐全时先按原串区分所在毫秒，再按较早的有效时钟计时。同一毫秒内以派发原件的精度为准，亚毫秒向上取整，避免任务索引把提醒提前。若整个派发暂不可读，协调方须从同一派发原日志复核已绑定终端和启动原串 `dispatch_clock`，按原精度比较任务终点。只有进位毫秒或终端摘要的旧记录不可代替，缺证或原钟倒置均待查原件。启动前的进展不能继承该派发的终态，也不能使另一条有效进展失联。补齐启动依据后按同一界限重算历史。跨域投影缺派发原件时停止，不代查。后到的存活外观、邮件或处理时钟不能续期。

同一快照如还带有可核的 `capabilityRevokedAt`，撤权独立截断此前的在执区间。较晚的永久退出仍阻止续接。原生直读一次记下同一快照的全部界限。交接投影保留原 `observation`，仅在有额外时钟时增加 `also`，其中 `lost` 保存撤权原串，`task-ended` 保存同一快照中的终态任务原串，交接时即使与派发完成钟相等也保留两份来源。只在永久结束投影内接受相应补充，各时刻分别核对派发、分派及观察窗口。结案后的补证只用截至结案时已生效的部分。单时钟旧投影只证明其中明示的来源。

完整首批与有限后段都把已登记和本次新交的进展放在同一派发上核对，包括旧等待中已核的终态。设按上述原钟选出的永久退出为 D。最初的受命与结束可同刻，此时不产生执行区间。之后每项进展的实际起点必须严格早于 D。观察或交件时刻可以更晚。另一项进展的终态可以截断此项的时段，不能替代此项所缺的履职原件。撤权或读失败都不充当永久退出。

首批冲突以 `closed-goal-dispatch` 拒绝导入。交接后发现同样的冲突，持锁先记 `dispatch-conflict`，保存涉事进展和终态原串及有关输入，再拒绝该批。该记录只供核对，不把冲突材料记成已采信的事实。重开或重复输入不消除停点。原接口 `check` 的 `pending_dispatches` 列待核事件的 `fingerprint`，普通命令摘要只给数量。缺少涉事退出原件时不沿用其旧空档推算欠发。

完整首批和有限后段都保留其他独立履职和已确认的时段。只要仍有待核派发冲突，未结案的检查就返回 `indeterminate=true`、`can_return=false`，不提交新提示。唤醒原因沿用本次已有值，否则返回 `read-original`。已结案仍只核历史，原有尝试、已知终态与结案时点不变。

只有原保管链能独立复查原始登记、进展、全部终态和既有动作。确认真实退出后，用 `goal_handover.dispatch_review(config, manifest_bytes, ref=event_digest, at=checked_ms, proof=original_digest)` 约减独立处置依据。该依据和返回字节分别按摘要保留在原 `proofs`。原负责人交 `dispatch-reviewed`，其 `ref at` 与约减件相同，`proof` 指约减件字节摘要。按原 `check(..., originals=...)` 补齐仍未入账的原终态及该投影。程序核原清单、事件、身份、来源、原钟与见证上界。比对不能新增矛盾进展或改写日志，原先已登记的进展仍受该退出截断。复核入账当次不发，后续检查沿原空档和既有占位处理。有限后段须先按原有独立裁定排除确已证伪的待核输入，仍须核实真实退出和更新逐次核验。缺件、未裁清或无法独立证明处置来源时停查。

复核必须逐一匹配原冲突投影中的全部来源，包括同一快照的任务终态、派发完成和撤权。原串不变，见证上界只能收紧。可用已入账的相同来源和其他真实投影共同补齐，未曾出现的另一来源也可首次交入。仅主项相同而较早撤权消失，不足以解除待核。

派发复核与有限后段的排除均要求独立依据。原目标、保管固定件、清单、交界、授权、比较件和所引底账、被复核材料、既有核销及原日志均属于已知用途。原件、摘要文本、规范记录及其日志整行（含末尾 LF）不能换作独立依据。两类复核都比对已呈交观察的内层来源和子记录。重开旧账若发现已用的依据与这些材料相同，停止沿用该处置，保留原记录和既有占位，不重发。程序能拒绝可识别的复用，但无法据摘要不同认定来源独立或断定未知外件的语义。实质独立性和原件完整性须由原保管方核实。

独立固定首批的 `handover` 按同一派发分别绑定 `completedAt`、`completed_at` 和 `capabilityRevokedAt` 的原串。单独投影的撤权钟和 `also.lost` 指向同一来源。首批、晚到、重开及结案补证遇到同源原串变更即以 `conflicting-goal-clock` 停止，即便只差亚毫秒或仅改变精度。部分观察未带某字段时，既有原串仍然有效。可以首次补入另一来源，或用同一整秒原串的更早见证缩窄区间。撤权仍只截断此前的在执区间。普通直读和未采用首批固定件的原路径沿用同派发退出补正规则。合成测试覆盖这些字段的组合，未证明特定原生版本必然同时返回它们。

首批交接的原送达及新派发投影只有整秒时，原串给出的毫秒区间为该秒的 000 至 999。以区间上界和首次可证已发生时刻中较早者起算，后续重开不能把首次观察推迟。原送达可由已核实的更早事件或首批实核截止缩窄，终态按该份原生观察缩窄。带小数的时间继续使用原有进位规则。旧模式原件保留其已记录的有效时刻。

首次观察已明确失联或 `released` 原件注明失联时，截断同一派发在该时刻及之前的全部进展，包括后到的旧进展。恢复可达后须有严格晚于失联的新进展。已退出的派发永不续接。在线与结案时均保留已核的撤权与退出原件，同批或分批补到更早的真实截止时前移空档和未提示级别的到点，不重发已占用的级别。仅仍在执的投影需要按新鲜期复查。

同一职责有多份在执投影时，完整首批、有限后段和后续检查均按最近的 `observed` 选取。同刻以最早的 `fresh_until` 为共同上界，不依赖交入顺序或摘要。导入截止和交回判断各按当次时刻核对。到达上界即不能凭该投影交回，也不据此认定退出。后到的较早观察不续期，新的有效观察可恢复覆盖，已证退出仍按原钟截断。

读取失败单独记 `unknown`。原覆盖可能仍有效而无法确认时，`indeterminate=true`、`can_return=false`，不给出虚构的空档起点。前台交回 `wake=read-original` 或已有唤醒原因，由原会话沿原账补核。最迟在原有效期届满重新检查，未补齐时按可证的最晚结束界限防提前提示。合法补证还原真实时间轴，其他独立在执者仍单独核实。旧日志中可辨识的读错沿用相同规则，旧发送意图不清除。

[重放](delivery/goal_facts.py)合并同刻事件后按真实覆盖区间计算当前连续空档。无承接时从原送达或最后有效承接结束的时刻 t 起算。新阻断出现且仍有独立工作，向原负责人提示一次可做项。全部完成但缺实体验收原件时明确交回核实原件。连续空档到 t+900 秒提示原负责人，到 t+1800 秒仍无承接才向原委托会话升级。迟到跨两点也在第二级前重新加锁核对。真实恢复后的新空档独立计时。取消、结案、恢复或已确定的派发退出不能被旧事件逆转。

每次提示在私有 `continuity` 日志中先记 `issue`，按目标、级别和空档起点占用一次。只发 `question`，不使用 `status`、派发、后续任务或自动化。原协调自己运行且收件方就是自己时只返回 `foreground`，不能证明唤醒。在受派的 `original` 模式下，原协调者使用 `run:<原 Run>`，其他原收件方使用固定的原会话地址。发送者始终是核实过的本席位。隔离模式的两级只指向各自固定的 `dispatch:<原派发>`，无任何人的地址回退。

`issued` 表示占用了尝试。私有结果 `notices` 按唯一键保留级别、空档、应发和意图毫秒、结果原件摘要及其观察时刻。有效消息号至多证明 `accepted` 或明示的 `queued`。结构化明确忙、挂起、结束、拒绝等记 `rejected`。无回包、矛盾、崩溃等记 `unknown` 和 `unresolved`。已有请求号才查 `request-show --request`。协调入口可另凭原收发身份、消息类型、唯一引用和原文核原账 `inbox`。受派入口不查询他人收件箱。`absent`、未见或超出查询窗口均不重发。结案后仍返回这些明细和 `missed`。后者按每段严格早于恢复或结案且无实际尝试的到点列出，明确拒绝和未知结果另列，均不补发。

受理和排队都不重置空档，也不证明投递、核收、处理或恢复。无首批的普通和隔离入口分级占位。一级未决时仍保留其原键，满 30 分钟后可单独核二级。须重新持锁核实同段空档仍在、没有有效承接、等待、本人待决或终态，原目标和权限仍有效且二级未占用。共用前提不明时停查。二级不能核销一级。使用首批交接时，未决尝试仍按首批规则阻止后续提示。

已落账的取消或验收使后续提示失效。若已核准的取消遇到忙锁，原授权调用保留不可替换的 `cancelled.original` 并返回忙锁。重入核原件再入账。发送前最后一次本地检查能看到的取消抑制发送，记 `suppressed`。本地检查与 Orca 适配端不能原子提交，越过交付点后无法承诺撤回。已入队的保留原事实，未知的只能对账。忙锁本身不能证明取消或发送成功。日志撕裂、目录或委托漂移即停。

结案重算 `missed` 时合并已核观察和原协调方的 `observed` 原件，不查询当前进程状态来猜测过去。以真实退出或失联时刻起算，到点与取消、验收或恢复同刻时不欠发。同批、逆序、重复或分批交入相同事实应得到相同明细。结案后仍在原授权内时，只接收已登记职责的 `observed` 和已登记执行、等待、本人待办或阻断的 `released` 历史补证。解除必须在结案时或之前生效。原阻断仍由登记的解除者凭原件报 `resolved`，本人待办的解除仍由原负责人提交。旧等待的解除随首批核定。补证的观察时刻可以较晚，退出、撤权或解除的有效时刻必须可核。只追加原件并重算历史，不改结案原件和时刻、不建立新工作、不补发。已经尝试的级别沿用原结果，拒绝和无回执分别保留。

`check` 先核既有和同批登记的职责与结案原件，再按同一结案时点核补证。越过该时点的解除不进 `facts`，返回 `post-close-goal-event`。补证不得借用已绑定的依据。多份补证共用一份原件时，不能按顺序择一采信。同批独立核实的取消或验收与合法历史仍会落账，调用方遇到拒绝或结案写入结果不明时先沿原账核对。

固定首批必须整批核准，不能删件导入或从失败的首批中提取结案。普通账和已导入的完整或有限历史均沿用原授权。后续合交因派发原钟、任务终态等冲突被拒时，监护器仍用已核原账复查本次提交的取消或验收。复查须通过原件、身份、目标、时点、依据用途和既有尝试核算。验收需要后绑保管人时，同时核实原委托方的绑定原件，不能从互斥的新授权中择一。只将独立核实的最早结案及其必要绑定记入 `facts`，同刻原件沿用原排序。原冲突仍返回给调用方，结案不解除派发争议，不核销未知发送，也不触发补发。

导入后的 `segment-input` 保留呈交关系。空查、重开和重交首批都不能凭它认定解除或结案。若中断或旧账只留下呈交记录，先查原账，仍未入账时可沿原 `check` 交回结案原件及必要绑定独立复核。其余待核材料仍须按原呈交关系处理。完整模式下已确定越界的输入不阻断此前的核算，有限后段仍须沿原独立核销流程处置待核件。

结案迟到或重开旧账时保留原日志前缀和实际尝试。历史重算排除结案后生效的解除和观察，逐一核对同份投影中各个退出和撤权原钟。在执按原观察时刻核对，本地探测按其日志时刻核对，不能用登记起点代替见证。只有登记或进程启动原件、缺少区间内有效见证时，相关时段仍待核，不能凭此判定欠发。

## 跨域原收端

[原址接口](delivery/goal_route.py)只用于新首批。原负责人兼协调者在本机域 A，原委托会话在另一固定本机域 B。两端必须是已独立核明的非本人 Bot。B 不能兼作 `execution-bound`。下列步骤不创建 Run、不核发权限、不修改旧锚。

1. 原保管链先核唯一持有人、原委托和受派观察席。在生成完整锚前，两端各自在自己的本机身份调用 `goal_route.capture(config, root, until=expiry)`，只读自己的 `run-current`。输出规范投影 `by run generation at until source`，含原回包摘要与核验时间，期限由受托方核定。原件由各自来源独立保管。缺少任一真实来源、非本人依据、唯一映射或对该席位这两种发件参数、接收及查账能力的授权均须停查。协调方能发或另一席曾发不能证明当前席位获准。
2. 此时由原保管方准备独立核准的规范原文 `approved`。字段为 `kind=local-observer-bot-question`、原 `goal target holder`、`observer=fingerprint(supervision.seats.observer)`、两份解码投影 `owner origin`、`at until`、`sender`、`bots` 和 `permission`。最后三者分别为两级原生发件句柄表、两端非本人身份依据摘要表和本次独立权限依据摘要。两表均仅以 `owner origin` 为键，两个发件句柄都必须是原观察席的精确 `structworker_…`。原文和三份独立依据按摘要存于 `proofs`。仅当核实完成，才能将 `goal_route.mapping(config, approved)` 的返回值 `run generation at until sender proof` 固定为 `origin_route`，其中域与代次指 B。此前不引用锚或首批摘要。随后按原顺序核完整锚、只读 Batch、首批清单和持有人固定件。
3. 在导入前重新核两端，由原受托方以 `goal_route.lease(config, owner_bytes, origin_bytes, at=checked, until=expiry, permission=proof)` 生成待比对的文件名和规范字节。只有独立保管方能在原保管域持有该 `goal-route-<目标摘要十六进制部分>`。原锚、角色、会话、域与代次不变，逐次核验凭据也须在 `proofs` 可读。新的核验时刻须递增，两端观察不倒退，有效区间不得超出任一方。独立撤销件为 `anchor revoked_at proof`，所引非空原件也须在 `proofs` 中按摘要核回。待核与确认都停用路由，旧租约重现不能恢复。缺件、失联、时限不明或变更均不能改道。核真和独立保管是外部前提，本地字节比较不证明授权者身份。
4. `Goal.handover` 仍只导入。提示前按原席自身的派发、代次和终端核身份，再核两端有效绑定并占用原键。新映射只用本机观察席默认身份，固定 `send --run A --to run:A --type question` 或二级 `send --run A --to <原委托会话> --type question`，均取完整 JSON，不指定 `--from`、`--delivery`、备用地址或重试。前者必须返回域 A 与 `run:A`，后者必须返回域 B 与 `run:B`。隔离的 `dispatch:` 探针仍严格使用 `--delivery immediate`。旧锚继续保留原有即时参数，不能据此在只允许派发地址即时投递的版本中使用默认排队。遇到原生参数拒绝即保留拒绝，不切换发送方式。
5. `issue` 是占位，`submitted` 只证明发件前的本地检查，检查与外部发送不原子。发件成功必须核验唯一 `result.message.id`、一致的 `result.mutation.requestId`、明确未重放、原生 `current_delivery`、发件句柄、解析地址、域、题文与创建时间。整秒按区间相交，亚毫秒按原精度核验。允许发端 `delivered_at=null`。保留核实的原回包字节及摘要。错误或混合回包只保留核查依据，不能按受理、投递或处理记账。明确拒绝单列。失联或不确定时只查原请求，`completed`、`absent`、待问或回复都不解除未知。
6. 丢回包时，须由独立保管方找到原发端的原始成功 stdout 及当次观察记录。原字节按摘要存于 `proofs`，原保管域独占件 `goal-return-<尝试键十六进制部分>` 只含 `anchor attempt at returncode proof`，其中 `attempt` 是完整原 `issue` 数据的规范摘要，`at` 是当次实取观察毫秒，退出码必须为零。只有仍有效的原观察席能用 `Goal.recover(key)` 对账。缺提交前记录、原件不符、已拒绝、重放或只有状态时不得补造。找不到原件就保留未知。
7. 两原收端各自在本人当前原生绑定内用 `Goal.receive(message_id)` 自读 `check --all --types question --full --json`，不指定其他邮箱。只保留同号唯一原行，核双端来源、角色、域、原题文及键、创建原串和有效投递时间。行里另有请求号时须一致。只见预览、待问、未投递行或回复均不记收件。核对前后都检查本域代次和有效映射，随后仅收方调用 `Goal.handle(message_id)` 记录一次本地处理。已核的发件与收件原字节按各自 `source` 在 `proofs` 复核。两者各自只证明对应阶段，不代答、不重开执行，也不证明业务恢复或人已读。软件无法原子地阻止检查后瞬时迁移或保证前台永远存活。

### 见证顺序和查原账

发件及原回包复核只检查四处命令字段（顶层、`result`、`mutation`、`result.mutation`）及各处直接包含的 `message` 对象。同一事实在多处出现时，类型和值必须一致。额外副本只供比对，不能补足原位置缺失的必需字段。下表中的兼容拼写用于识别矛盾，不表示某一原生版本一定返回这些组合。

| 事实 | 取值位置 | 同时核对的字段 |
| --- | --- | --- |
| 消息号 | 普通、隔离和旧原址取 `result.messageId` 或 `result.message.id`。映射原址必须有后者。信箱行必须有 `id` | 四处命令字段及直接消息对象的 `messageId`、`message_id`，消息对象和原行的 `id` 及上述两种拼写。命令自身的 `id` 不作消息号 |
| 原请求号 | 只有原发送回包顶层、`result` 或 `result.mutation` 的 `requestId` 能用于查原请求。映射原址确认发件成功必须有 `result.mutation.requestId` | 四处命令字段、直接消息对象和选中原行的 `requestId`、`request_id`。旧原行可以没有请求号，有则必须与已见的原号相符 |
| 解析域与地址 | 以原绑定和尝试核 `run_id`、`from_handle`、`to_handle`。跨域二级按解析后的 B 核对 | 四处发件字段和消息对象中的同名值及 `runId`、`fromHandle`、`toHandle`。消息对象和原行另核 `from`、`to`。别名不能替代规定的字面地址 |
| 内容与投递 | 消息对象及原行的 `type`、`subject`、`body`、`created_at`、`delivered_at`、`delivery_contract` | 同一回包内核对各副本及 `createdAt`、`deliveredAt`、`deliveryContract`。四处发件字段直接给出的 `delivered_at` 或 `deliveredAt` 也参与比对，不能补原消息缺失的字段 |

发件的四处命令字段及各自直接消息对象中，明示的 `status` 必须一致，并与排队、投递和拒绝信号相符。明确失败与成功信号混合时保留未知。即使已给出合法消息号，任一处拒绝也不能记为受理。原回包补核、重开复核沿用同一规则。`error=null`、独立警告、`metadata`、`pending_ask`、跟踪号和 `payload` 内的引用不能代替或否定原件。

- 成功回包可以省略 `status`。各模式规定的原字段齐全且其余证据相容时，任一处 `queued=true` 或 `status=queued` 都记 `queued`，其余成功最多记 `accepted`。明示的 `accepted`、`queued`、`delivered` 等标志须为布尔值。仅有 `status=null` 的原生含义未证，本次保留 `unknown` 和已见的标识、排队等事实，不推定拒绝或相反证据。另有不同的明示状态时，按冲突处理。
- 同一观察中，`delivered=false` 可与排队、发端 `delivered_at=null` 并存。有效投递钟、`delivered=true` 或 `status=delivered` 与明示未投递或仍在排队互斥。相反标志、矛盾投递钟或混合成败保留冲突，后来的弱证据不能清账。独立补核仍比对同一次发件的已见事实。收端自读是另一次观察，发件时尚未投递、收件时已投递可以依次成立。明示未投递、仍在排队或自相矛盾的行不能记 `received`，可重新核对原行。

普通对账仍须按原地址和题文命中唯一行。各模式还须在本次读取的整组原行中核同一消息号只出现一行，包括错址、异文和兼容字段中出现的同号。同一行内相符的副本只算一行，别名不能代替 `id`。协调者也不把有同号冲突的 `worker_done` 关联到退出记录，独立核实的终钟仍然有效。列表查询自身的请求号不属于其中的消息。

普通协调者在读本 Run 的 `inbox` 前后复核本席绑定。普通对账、隔离及原址核收都须有原行字面 `created_at`，不能用别名或送达钟补。创建时刻须与本次 `issue` 至实取原行的区间相容。映射发件还受实际提交及原回包时刻约束。已见创建或投递钟要同时满足各自更早的观察上界，先创建才可能投递。整秒取该秒全段求交集，有小数的原钟保留原精度与毫秒区间比较。相交只说明可能，不能从中推定精确先后或另加固定时长。

新 `via=inbox` 回执保留原创建串和行摘要，事件钟取这次信箱读取完成时刻。旧回执若只有行摘要，须在原权限内核回同号同摘要的唯一行，并以旧回执时刻为上界。未见、缺钟、越界或不符时保留旧记录和占位，本次列为未决。未处理的旧核收也须先重核已留创建串。重开不改写原事件，不重复处理。

先逐项比对上述字段，再判定整份回包。可选容器缺省与显式给出 `null` 或错误类型分别处理。例如 `mutation` 缺省不妨碍普通回包使用消息号，显式 `mutation=null` 则保留未知。即使某一层不可用，其他层的标识和冲突仍入账。某项值非法或互斥时不从该项任选一个值。重复键、非法数字或截断导致严格解码失败时，只比对首个对象中沿规定路径可完整解出的字段，遇到无法解析的部分即停。小数、指数形式和非有限数均在该处停止，不从后文猜取，不据此发起请求查询或确认成败。

普通模式只按原信箱唯一原行对账，隔离和旧原址由原收方自行核对。发件未确认但各项事实自洽时，可凭符合原要求的独立原行核销。失败回包中的消息号仅供定位。例如非零退出、`ok=false` 和忙错误同时带消息号，且没有正向受理、排队或投递信号时，保留未知并允许原收方核对原行。原行可以没有请求号，显式提供时须与所有已知值一致。原发件已见的矛盾不能由较弱的回件消除，已占用的消息号也不能核销其他尝试。仅在查账时读到的无关错件不记为收件，仍可重新核对原件。

映射原址仍要求独立核实原发送结果。进程超时只留未知，有输出时另记 `prefix_bytes`，恢复须比对同长度的原字节摘要和独立保管的完整成功原件。进程已正常返回的非空输出须整份匹配。保管件已核对原锚和尝试，且同一消息副本的域、双方地址、类型及题文均指向原提示时，即使尚不能确认为成功，也保留其中可比对的事实和 `custody` 摘要。它们不授予查询权限。后续补齐仍须前后一致，不得换件覆盖冲突。

独立补核时，单个直接 `message` 副本须有 `run_id`、`from_handle`、`to_handle`、`type`、`subject`、`body` 六个原字段，各次解码值都须与原提示一致。等值重复仍能确定归属，只供比对。字段缺失或取值互斥的副本不能依靠别名、其他副本或引用拼齐。已归属回包中的标识冲突随原尝试保留，重开、结案或后来的原行省略请求号都不能清除。仅有格式错误且已见事实自洽时，仍可补核一致的完整成功原件。

同一次发件的多次补核共用原观察毫秒。按每份已归属保管件的 `source` 重读原字节，复算其 `custody`，将历次副本中的标识、地址、题文、时钟、状态、受理、排队、投递、错误、拒绝、重放及 `ok` 一并核对。只有本次完整原件可以证明成功。先见 `status=null` 后见明确的 `accepted` 属于明示异值，后续再省略也不能消除冲突。若只见过空值，后来完整原件省略状态且其余事实自洽，则可以补核。已知排队仍按排队计。错锚、错尝试、不匹配的超时前缀或不能单独归属的回包不为该键增加事实。

后来的复查有自己的时刻，不能改写发端当次实取钟。完整和有限首批都会比较已归属的原命令、`return-seen`、各次补件及既有补核回执。即使原字节完全相同，实取钟相差一毫秒也是冲突。原观察席在锁内保留含该钟和保管件摘要的 `unknown`。换回旧值、迟到补件、已收、已处理或结案都不消除此冲突。该键继续占位，停止新查原号、核收、处理和后续提示，不重发。暂缺原字节时仅停查，补回后仍须按原归属和原钟复核。

仅有 `origin_route` 的完整或有限首批，在导入后的本地 `issue` 和 `submitted` 之后，核到完整成功回包时先记 `return-seen`，固定 `key source observed returncode`，独立补核另含 `custody`。在此中断，原键仍占位且未决，此前的 `check` 失效。不得重发、转入核收处理或推进下一级。有效原观察席仍可按同一观察毫秒复核同一原件，末核通过并落下 `receipt` 才按回执核算。有限后段须按变化后的 `cursor` 重核。旧账不补写这条记录。无首批、未映射首批和隔离核收均不产生此记录。

映射原址查账只用本次原发件记录独立核准的唯一请求号。`return-seen`、保管补件、旧 `check`、查询状态和不完整前缀均不能授予查询权或改换原号。超时记录的 `prefix_bytes` 只表示捕获长度。若当次输出已能完整解码并从上表规定位置独立确定原号，单处状态未证不妨碍只读查该号。若仅从截断处之前读到回显，即使补件带有完整原号也不查询。原观察席每次须重核当前权限、绑定、代次及同次发件已见事实。标识或标志互斥、同次观察钟冲突、与其他尝试已占用的标识冲突时，保留原账并停止新查询。

每次调用 `request-show --request` 前，均在本次输入处理后复核原调用席的授权、绑定与代次。有首批时还核原持有人的固定件，映射原址另核本次发件的原键、收发地址与当前路由授权。临调用失配就不查。调用后再次复核，失配时读取已经发生，但不记有效状态，保留未决，不能用失配的席位继续核对信箱。两次检查之间的真实身份连续性仍由宿主保证。

每次调用都是一次实际读取，不要求每次空查都调用。同键与上一次相同的状态及来源摘要只记一次 `request-status`，不能从日志条数推断实际调用次数。状态变化或重复均不核销原键。有限后段新增状态记录也会改变 `cursor`。

重开映射原址账时，原观察席复核保留的发件字节。原文可证的排队在当前结果中体现，原事件不改写。缺件、状态未证或冲突保留原事件和占位，当前结果列为 `unknown`，不推进下一级。收方在未处理的核收重读和处理前复核发收两份原文，已处理的重复调用仅返回原记录。旧账只存摘要的位置无法还原当时未留存的字段。

经补核的 `receipt` 仍绑定原 `goal-return` 和历次已归属的发件原文。临时缺件可补回原字节，已核实的矛盾继续约束该键。仅原观察席能将新归属的补件留作比较。收方不能替换发端原件。已有 `receipt`、`received` 或 `handled` 的历史键仍可能出现在本次 `check` 的 `state.unresolved` 中，当前核算以本次复核为准。结案沿用同一核算法，仍不补发。

核收只选 `result.messages` 中同号唯一的原行。映射模式保存该对象从左花括号到右花括号的原始 UTF-8 字节，保留对象内部缩进和转义，排除数组分隔符和对象外空白。其他层的同名数组不能提供原件。各模式缺少规定的收发地址、创建时间等必需字段时，沿原账停查，不记收件、不重发。

独立授权通过锚、来源和权限原件比对且已到生效时刻后，先在原日志持锁记 `route-seen`，再使用其时限。即便首次看到时已经过期、随后读取或核收失败、处理前中断，重开也不能回退到较旧的长授权。授权及任一端同一时点的内容矛盾记 `route-conflict`，还原冲突任一方都不能继续。需要更晚的独立核验，端点证据保持原样或取更晚的原件。已确认的 `route-revoked` 不可用续期覆盖。重复比对相同件不重记，不更换尝试键。误时、缺证和未通过身份核验不能取得权限。

原保管域内的撤销陈述须匹配原锚，`revoked_at` 不早于原映射生效且不晚于本次核验。核到归属后先记 `route-revocation-pending` 并停用。原证缺失、暂不可读、为空或摘要不符时，保留陈述，不能确认永久撤销。以后核路由先复核已见陈述，原证核实后记一次 `route-revoked`，以后即使缺件也不可逆。旧账单独的 `route-revoked` 可能只核过摘要格式，仍停用，补证核实后另记 `route-revocation-verified`，不重写旧标记。

独立保管方须核实撤销者、权限、原证语义和实际时刻。若陈述有误，须另保留错件和独立纠正依据，重新核清当前绑定及同刻冲突。本接口没有解除该待核状态的纠错通道。删除文件、换回原件或给出更新的租约均不能代替纠正。两次核查之间的撤权及保管防回退也须外证。

首批落账前也可能已有上述事件，按 `handover` 事件类型和返回的固定头核对，不能按行号取交接。旧账保留已有动作上的最后见证。无记录的旧读取、两次核查间未见的更换和进程在耐久写入前退出都无法从本地事后还原，仍依赖原独立保管方保留真实历史并禁止回滚。原收端重新提交已处理消息只返回既有记录，不再执行。核验日志的增加本身不证明已发、已收或已处理。

原址收端在投影和核收时要求本机 `run-current` 正常退出、`ok=true`、无矛盾错误、`result.run.id` 和正整数 `consumer_generation` 齐备且匹配。观察席对原尝试的 `request-show --request` 必须取得同号的 `result.requestId`。这次只读查询没有自己的写动作。若顶层、结果或二者的 `mutation` 还带 `requestId` 或 `request_id`，均须指向该次原请求。查询跟踪号不作原请求号。状态取 `result.state`，兼容既有 `result.status`，两者并存须完全一致。只有 `completed pending absent` 三种可记录为 `request-status`，解释文字、缺项或错误不能补作凭据。查询只留状态及来源摘要，任何状态均不替代原回包、实际投递与独立核收，不引起第二次发送。

监督的原生读取统一检查顶层、`result` 以及两处直接的 `mutation`。即使顶层成功，任一命令层明示拒绝、失败、重放、非空错误或相互矛盾的成功标志，也不能据此核身份、确认监听、记录请求状态或核收。四层明示的 `queued` 和 `delivered` 须为布尔值且同义副本一致。对应状态和直接提供的投递钟也参与比对，不能既在排队又已投递。单条消息的投递状态不代表读取命令的状态。命令成功时，仍按各自合同解释返回对象。例如 Task 或 Dispatch 的 `failed`、已结算的 worker 及消息载荷中的失败结果可以是有效业务事实。无关元数据不参与命令判定。

## 原收端与隔离核查

在未启用 `origin_route` 的旧首批 `original` 模式，原协调者和原上游会话分别在自己原生环境中调用 `Goal(root, anchor).receive(message_id)`，随后用 `handle(message_id)` 独立记录本地处理。原协调者核自己当前 Run 和代次，再读 `check --run <原 Run> --all --types question`。原上游仅读自己当前绑定的 `check --all --types question`。原收方须命中完整原行、相同 Run、固定收发身份、原消息号、目标、级别、唯一引用、原文和创建时间窗。两级提示按空档起点核键。独立工作提示只交原负责人，按当时实际触发的阻断引用排序核键。没有可见的准确行、地址被改写、只剩其他信箱或权限过期时停止。不得改用其他身份、重发、从全 Run 搜集或用发送方转述代替核收。不能把早于交接的尝试补作本席实收。

只在另获准的 `receipt-test` 中，两个收端分别在自己原派发上用同一隔离目录和外部锚调用 `Goal(root, anchor).receive(message_id)`。只读 `check --dispatch <自身派发> --all --types question`，包括已读原件，不确认邮件。校验消息号、Run、原收发映射、目标、级别、唯一键、原文及消息创建时钟。秒精度的原生时间仅证明该秒与发送区间相交。只有收端核到原件才记录 `received`。同一席位随后用 `handle(message_id)` 执行本地核查并记录一次 `handled` 或已关闭的无动作结果。重复调用只回读。收端记录仅证明该席位程序核对了原消息和处理事件，不证明人已读、业务恢复或原目标完成。

隔离及旧模式的原生发送成功回包可以给出 `result.messageId` 或完整的 `result.message.id`，两者同在时必须一致。允许可选的 `warning`。没有请求号也能核对有效消息号。`requestId`、`result.requestId` 和 `result.mutation.requestId` 一旦提供须合法且一致，只用于查原请求。缺消息号、请求号异常或矛盾、消息号与错误并存时只记未知并查原账。取得请求号、消息号或排队回执均不证明收件。隔离收端按固定映射核 `from_handle` 的原 `structworker_…` 和 `to_handle` 的 `dispatch:ctx_…`。隔离模式下会话别名、收端终端句柄和互换地址均不可代替，拒绝时不写 `received`。不从 `payload`、发送者自述或 `sender_pane_key` 推断身份，不要求消息行另带派发号。原生 `delivered_at` 不能代替本席位主动核对及处理的时间。

**能力界限**。本机没有跨所有会话的强制退出钩子。需原受监督方实际接入、保持前台调用或在原生事件到达时重入。进程全部退出、主机休眠、旧未读滞留或原会话不可达时，不能承诺墙钟准点唤醒。下次合法重入仍核原时点和已占用级别。请求回执、队列记录和前台提示均不能证明人已收件。没有后台服务、计划任务、额外 Run、业务派发或自动追发。

## 定向离线回归

在仓根串行运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal*.py' -v`。只用匿名合成原件、受控毫秒时钟、隔离临时目录和本地替身，覆盖两级边界、最后退出、其他真实职责、重开、崩溃、乱序、阻断、授权边界与最小命令协议。真实收发、原目标验收和守候可用性须另行独立核实。

只核同次回包实取钟、待核撤销、命令层矛盾、普通信箱与旧账创建钟，运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_originals.py' -v`。替身逐次记录调用，单独核对落账、未决、处理和两级发送次数。

只核结案前后与同刻的补证、合批与分批、旧账重开和失去写入回执，运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_closing.py' -v`。

只核独立结案与同批冲突、首批完整性、验收绑定、未知尝试及中断重开，运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_termination.py' -v`。

只核信箱唯一性、监听、结案补证、混合回包、补读边界、派发终态及待核交回，运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal*.py' -k inbox_binds -k worker_done_same_id -k holder_probe -k holder_listener -k closed_release -k send_status_across -k mixed_mutation_error -k partial_stream -k dispatch_completion_requires -k dispatch_conflict_cannot_turn -k terminal_dispatch_is_independent -k terminal_conflict_cannot_bury -v`。

只核原址、授权时限、缺回包对账和独立核收可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_route.py' -v`。

只核各层投递信号、排队、未决分级、多次补核、核验中断和原收端复核，运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_signals.py' -v`。这些合成组合不证明真机曾返回相同字段。

只核原号来源、补核中断、冲突停查、实际读取与状态记录的区别，运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal*.py' -k original_request -k mixed_mutation_error -k partial_send_on_both -k request_show -k completed_request_alone -v`。

只核各模式消息号、请求号与来源冲突，运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal*.py' -k inbox_binds -k unmapped_send -k native_send_echoes -k echoed_message -k retained_send -k first_send_proof -k query_metadata -v`。

只核残缺回包、重复字段、超时、原件补齐及重开，运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal*.py' -k Ports.test_partial_ -k Routed.test_partial_ -k Routed.test_repeated_ -k rejected_json -k unmapped_send -v`。这些组合用于离线检验，不证明某一原生版本会返回指定异常。

只核跨域职责、历史等待、空档重算和缺证停查可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_coverage.py' -v`。

只核同派发的等待与执行相交、原钟联核和唤醒归属可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_wakes.py' -v`。

只核永久退出与进展的先后、异源精度和原账复核可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_progress.py' -v`。

只核清单和日志复用、缺件联核、伴随钟、历史核准原件及提交前抑制可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_evidence.py' -v`。

只核任务收回两项关联、独立派发补证及待核恢复可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_linkage.py' -v`。

只核原协调者主动重读、已封任务终态、交接后待核与重开可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_reread.py' -v`。

只核有限后段、旧权排他、迟到原件、当前核验和逐级防重可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_segment.py' -v`。

只核产出与控制材料分离、冲突后独立复查、进程中断及重开可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_segment_recheck.py' -v`。

只核已见授权与原依据、来源头退役及重复合交的待核关系可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_custody.py' -v`。

只核空根到独立交接可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_handover.py' -k blank_root -v`。去掉 `-k blank_root` 可一并核持有人冲突、授权、历史、时钟和两级原收端。

只核尝试键、后补精度和空档分段可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal_attempts.py' -v`。用隔离的原前台生成尝试和匿名回包，再由另一测试目录核对首批及后补证据。

只核驱动方终态、补件退避和唤醒可运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_reconciliation.py' -k test_goal_ -v`。

只核多时钟与第二根建档，可分别在子 shell 内用 `0022` 和 `0077` 运行以下命令。

```sh
(umask 0022 && python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal*.py' -k Endings -k restart_preserves_cutoff -v)
(umask 0077 && python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal*.py' -k Endings -k restart_preserves_cutoff -v)
```

# 原目标的前台监护

[目标控制器](delivery/goal.py)可以在送达委托时独立启动。整个目标只使用一份原始委托、一个私有目录和同一个外部锚。换聊天、交接、开单、CI 完成或控制器退出都不建立第二个计时起点。只有原目标的独立实体验收原件或明确取消能结案。

## 接入和防漏

在原有、受监督且已经绑定 Run 的本机协调会话内使用同一受信检出。Python 用 `-IBS`，只将该检出的 `deploy` 绝对路径加入 `sys.path[0]`。受理方可以直接调用以下接口。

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
- 接入受理时用原目录调用 `watch.check("admitted", originals=[admission_record])`。已有独立订单授权的调用方可把同一对象作为 `delivery.controller.control(args, goal=watch)` 的关键字参数。核对订单摘要、原协调身份、Run、代次和二进制后，提供方等待返回、原生工人终态和控制器返回时分别复查。内层等待至多取原时限与最近到点的较小值，按提供方整秒精度向上取整。不延长动作许可、订单或收件期限。
- 调用方另读 `watch.last`。监护失败记 `supervision-unavailable` 和 `can_return=false`，保留原业务的真实返回或失败。监护不能把未知写入变成重试。原 `flow --controller` 不自动绑定新目标，原 `--status` 不挂接监护。受理端仍须把本目标经过核验的业务任务交给监护器，未登记的任务不会被猜作执行者。
- 复查和前台守候可独立执行 `deploy/ae-delivery goal --root "$ROOT" --anchor "$ANCHOR" --event before-return --wait-ms 1800000`。只有在已核定的原协调身份下才运行。该命令可能提示原链，无需订单、部署许可或 CI。它没有导入外来消息作凭据的选项。缺少承接时退出 1 并给出 `goal-uncovered`，不会因观察调用成功而放行。CLI 只输出精简状态，不输出人员、原件和任务标识。私有调用结果与日志仍须由持有人保存。
- `wait_ms` 是单次前台原生等待预算，0 至 1800000，默认 0。通过现有 `orchestration check --run … --peek --wait --types worker_done,escalation,handoff,question,decision_gate --timeout-ms …` 在当前进程内等到事件、有效期或提醒点。等待时释放写锁。碰到未读批次重核一次，返回 `wake=unread` 给原会话正常处理，不消费、不确认、不在旧批次上循环。预算不足返回时保留 `next_at`。早退空包或等待错误使对应等待失效。已读时重读任务和派发原件，并只读原 Run 收件箱最近 100 条，历史邮件缺失不能当作未发生。

## 受信输入

使用仓外独占 0700 规范绝对目录，文件 0600、无链接。沿用 [flow](ae-flow.md) 的规范 JSON 和 LF。各摘要均为 `sha256:` 加 64 个小写十六进制字符。时刻均为 UTC Unix **毫秒**，窗口左闭右开。持有人先核对实际委托、路由、原始时刻、目标、职责和已有 Run。目录内的输入不能给自己背书。

`original` 保存已脱敏的原始委托，`anchor` 是独立保管的 `mandate.json` 完整原始字节摘要。该文件含以下字段。

| 字段 | 来源 |
| --- | --- |
| `version location goal received_at target` | 1、`delivery.flow.directory(root)`、`original` 字节摘要、首次真实送达毫秒、原实体验收范围及判据的固定摘要 |
| `coordinator run generation binaries` | 既有协调会话、原 Run、实际 consumer_generation 和只含 orca 程序摘要的对象 |
| `owner origin` | 原负责人及原委托会话。会话地址一律为 `orca_session_id:` 加小写 UUID |
| `verifier`（可选） | 已确定的独立验收原件保管人。尚未确定时省略，后续只允许原委托方以原件绑定一次 |
| `stages` | 阶段名到 `{next,needs}` 的非空无环图。`next` 是核定的下一步标识，`needs` 是其前置阶段名数组。阶段、步骤、条件和选项为小写英文字母开头的字母、数字或短横线，最长 40 字符，只作提示，无命令解释 |

可信宿主在一次 `check` 中可交入一批 `originals`。每项是一对 `(expected, raw)`，分别为独立取得的投影字节摘要和规范投影 bytes。每份投影含 `goal at kind by proof` 和下表字段。`proof` 锚定原始依据，按其十六进制部分从固定 `root/proofs/` 私有目录重读非空文件，不跟随来信路径。引用其他投影时用其完整字节摘要。重复输入不得刷新期限，事后补件按原始事件时间排序。

| kind | 额外字段及语义 |
| --- | --- |
| `assigned` | `stage next session taskId dispatchId spec until`。实际业务执行者、具体下一步及其有效依据。`spec` 是真实任务全文 UTF-8 字节摘要。失联后只有重新核实的新进展原件可续接 |
| `blocked` | `stage reason resolver condition`。只封住该阶段和依赖项。身份、范围、受理或写入未知分别为 `identity-unknown scope-unknown admission-unknown write-unknown`，此时条件只能是 `read-original`。另有 `dependency permission failure user-decision` |
| `wait` | `stage blocker session taskId dispatchId spec until trigger`。`blocker` 指原阻断，解除者必须是同一真实执行者，当前只认已核派发的 `worker_done`。不把被动状态、普通信件或无接收路径的定时描述算作等待 |
| `decision` | `stage blocker basis choices until`。必须是已核实确需本人决定的原始待办，关联 `user-decision` 和原委托会话。依据限定 `permission cost scope irreversible`，至少两个不同选项 |
| `released` | `ref reason`。原阻断只有其解除者凭原件报 `resolved`。执行、等待或决定可按真实变化登记 `failed exited lost invalid-route answered resolved` |
| `stage-done`、`admitted` | 分别只附 `stage`、`order`。后者固定原 flow 文件字节摘要。两者均不结案 |
| `verifier-bound`、`entity-accepted`、`cancelled` | 分别附验收保管人 `session`、原 `target`、原 `target`。原委托方绑定保管人或确认明确取消，独立保管人提供已核实的实体验收原件。保管人不能是负责人或监护协调者 |

除表中另指的解除者、原委托方和独立验收保管人外，`by` 为原负责人。可信宿主必须从原授权链独立核实来源、角色、原件和业务语义，再交投影及独立锚。例如，验收必须覆盖原实体和原判据，单一布尔值、软件测试、阶段回执或自报不能替代。监护器核字节、身份、引用与时序，不鉴定投影签发者，也不从任意文件内容推断实体验收结论。同一系统用户的文件权限不构成对其他同 UID 进程的安全隔离。私有目录、投影来源和日志头由原持有人独立保管，禁止复制、回滚或重建目标以重发提醒。

## 时钟、提示和停点

[原生适配端](delivery/goal_native.py)核当前协调者的 `run-current`，按原 Run 的 `task-list` 及 `worker-show` 复查任务原文、派发、会话、准入运行时、资源属主和实际可达性。只认可核下一步且未失联、失败、过期或被阻断的相关业务执行者。监护本身不算执行。只有所有相关阻断均有有效等待或本人待办且没有独立可做工作时，才可单凭这些等待交回。

派发已有终态时采用 `completedAt`。派发结束钟暂缺时，已核身份的终态任务按 `completed_at` 立即计时。若整个派发暂不可读，须能从原日志复核任务的已绑定终端。原生时间保留原字串，亚毫秒向上取整。后到的更早退出可以前移起点，后到的存活外观、邮件、任务索引或处理时钟不能续期。明确失联以首次有据的观察或原始撤销时刻截断，补到真实结束原件时再核更早的界限。

读取失败单独记 `unknown`。原覆盖可能仍有效而无法确认时，`indeterminate=true`、`can_return=false`，不给出虚构的空档起点。原会话须沿原账补核。最迟在原有效期届满重新检查，未补齐时按可证的最晚结束界限防提前提示。合法补证还原真实时间轴，其他独立在执者仍单独核实。旧日志中可辨识的读错沿用相同规则，旧发送意图不清除。

[重放](delivery/goal_facts.py)合并同刻事件后按真实覆盖区间计算当前连续空档。无承接时从原送达或最后有效承接结束的时刻 t 起算。新阻断出现且仍有独立工作，向原负责人提示一次可做项。全部完成但缺实体验收原件时明确交回核实原件。连续空档到 t+900 秒提示原负责人，到 t+1800 秒仍无承接才向原委托会话升级。迟到跨两点也在第二级前重新加锁核对。真实恢复后的新空档独立计时。取消、结案、恢复或已确定的派发退出不能被旧事件逆转。

每次提示在私有 `continuity` 日志中先记 `issue`，同段同级即已占用。对不同会话只向原地址发 `question --delivery immediate`，不使用 `status`、派发、后续任务或自动化。收件人即当前协调者时仅随前台结果返回 `foreground`，不发自信、不记作原生收件。发送返回有效消息号只证明命令回包。回包不明或写前记录后崩溃，保留 `unresolved`。有原请求号才读 `request-show --request`，并凭原 Run、收发身份、消息类型、唯一引用及原文查原账。找不到、`absent` 或超出收件窗口都不重发。忙锁交回原监督者重入。日志撕裂、目录或委托漂移停止，不能自修重发。

**能力界限**。本机没有跨所有会话的强制退出钩子。需原受监督方实际接入、保持前台调用或在原生事件到达时重入。进程全部退出、主机休眠、旧未读滞留或原会话不可达时，不能承诺墙钟准点唤醒。下次合法重入仍核原时点和已占用级别。请求回执、队列记录和前台提示均不能证明人已收件。没有后台服务、计划任务、额外 Run、业务派发或自动追发。

## 定向离线回归

在仓根串行运行 `python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_goal.py' -v`。只用匿名合成原件、受控毫秒时钟、隔离临时目录和本地替身，覆盖两级边界、最后退出、其他真实职责、重开、崩溃、乱序、阻断、授权边界与最小命令协议。真实收发、原目标验收和守候可用性须另行独立核实。

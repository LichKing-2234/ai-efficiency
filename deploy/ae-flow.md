# AE 平台有界自动交付

**新单**用 `deploy/ae-delivery flow`。一次调用从当前停点推进到完成、缺原件、失败或预算用尽。它真实调用 [v1 命令](ae-delivery.md)和[软件质量检查](ae-assurance-v1.md)。不要另建 `start` 或混用单项命令推进日志。旧单仍用原受信工具、原订单与原目录。

默认入口只执行固定 Git 读取和本版本 CLI。外部实施、模型评审、构建、业务操作、SCM 和平台动作由持有人接入的受控对端负责。默认入口不安装依赖、不读取账号、不直接连接外部服务，也不授予操作权限。无授权或缺原件即停。

独立核准的新单可用 [私有模式](ae-private-controller.md) 或显式签名的[公开演练模式](ae-public-controller.md)运行 `flow --controller`。它自带本机核准与执行对端，使用原生 Orca、GitHub 和[固定现场端口](ae-private-field.md)。一次受理后由前台控制器持锁等原操作的事件、查原件。持锁时 `--status` 返回 `flow-busy`，释放锁后才可[只读回放](ae-private-controller.md#原地恢复)。新隔离集成分支的合后 CI 通过后，仅按原单授权在本机专属 Colima 环境晋级同一制品、独验、恢复和收口。下面的 `handoff` 与 `test` 合同、人工批准和发布门禁保持原样，不同模式的订单和状态不能互换。

## 从无新制品的起点下单

工具检出固定到已核准的完整提交与树，保留入口、同级 `delivery/`、合成输入和所有 `test_delivery*.py`。`APP` 是独立应用检出。`PRIVATE` 在两棵树外的本机文件系统上。仅存脱敏材料，目录 0700、文件 0600。

~~~sh
umask 077
export GIT_NO_LAZY_FETCH=1 GIT_NO_REPLACE_OBJECTS=1 GIT_ALLOW_PROTOCOL='' GIT_TERMINAL_PROMPT=0
D="$PWD/deploy/ae-delivery"
R=$(mktemp -d "$PRIVATE/ae-flow.XXXXXXXX")
R=$(cd "$R" && pwd -P)
python3 -IBS -c 'import hashlib, os, sys
print("sha256:" + hashlib.sha256(os.fsencode(sys.argv[1])).hexdigest())' "$R"
~~~

把打印的目录路径摘要填入 `workspace`。`$R/flow.json` 形状如下。`INTENT` 与 `BEFORE` 原样嵌入 [v1 起点对象](ae-delivery.md#构建前核实起点)，含 `intent.previous_release`、`intent.tool = source.tool`、原目标、受管及全部实跑观察。`H…` 代表带 `sha256:` 前缀的 64 位小写摘要，`C…`、`T…` 为 40 位小写 Git ID。`authority` 固定独立核准主体身份。`scm` 指源代码仓库，`intent.target.repository` 指镜像仓库。此时只确定拟发的[平台版本](../docs/contracts/release-units.md)，无需新候选、制品或业务套件。

~~~json
{"version":1,"id":"example-order","lane":"handoff","workspace":"Hpath",
 "authority":"Hcustodian","release":"v1.2.0-preview.1","scm":"example/project","main":"Cmain",
 "node":"original-node",
 "source":{"commit":"Ctool","tree":"Ttool","tool":"Htool","criteria":"Hcriteria"},
 "intent":"INTENT","before":"BEFORE"}
~~~

持有人独立核对工具四项、应用引用、旧发布和观察出处，按同一目标原始观察固定原节点标识 `node`，从受信记录取得 `FLOW_SHA`，对应**文件原始字节**摘要。不能把待验输出自填为批准值。

~~~sh
advance_ae_delivery() {
  "$D" flow --order "$R/flow.json" --anchor "$FLOW_SHA" \
    --repo "$APP" --state "$R/state" --max-steps 64 --timeout 600 "$@"
}
advance_ae_delivery
advance_ae_delivery --status
advance_ae_delivery --head "$FLOW_HEAD"
~~~

首调建立新状态并执行 `start` 和 `assure --offline`。无外接能力时通常在 `implement` 非零退出。分别保管调度 `head`、首条 `start`、`order` 和 `v1_head`。续跑 `FLOW_HEAD` 必须等于**最新可信调度头**。`--status` 只读，不申领、不补发，不把读到的头自动升级为可信值。每次限 1 至 256 步、1 至 900 秒，默认 64 步、180 秒。核对已封存步骤不计入新执行。

### 仅允许 squash 的应用主线

`main` 固定实际应用主线。直接起步时 `intent.base` 填 `main`，仍须通过原图检查。若 squash 后实际发行提交没有进入主线祖先链，先由外部独立审定一个**接续提交**，在 `intent.base` 固定其完整 ID。工具只读核对，不代建。

~~~sh
git --no-lazy-fetch --no-replace-objects -C "$APP" show -s --format='%H %T %P' "$BASE" "$MAIN"
~~~

接续提交的直属双亲必须严格按 `[最终应用 main, 原发行提交]` 排列，树必须等于该 main 的树。例如继承已审定的 preview.229 时，第二亲取其实际发行提交。还须通过 `start` 的 v1 图和快照检查，新候选要真正延续起点。树相等不能证明祖先关系。合入后核实际 main SHA 和树，发布仍绑定经检验和构建的**应用候选**。禁止把原制品重标为 squash SHA。下一版按届时的实际主线和发行提交重新核接续引用。工具自身的提交和树始终单独固定。

## 受控交接

工具只从显式受信的本机输入接收数据，不接受命令、脚本、模板、模块、网络地址或回调路径。签发身份、实际授权和事实独立性由外部持有人核实。对端必须独立取证，不能以执行回包自签外锚。

- **自动方式**。可信父进程用 `--authority-fd N --adapter-fd M` 传入两条预先建立、彼此独立的 AF_UNIX 流。审批、回执、`seal` 和 `waiting` 都逐字节核对完整帧。每帧最多 4 MiB，UTF-8 紧凑 JSON，键排序、保留非 ASCII、末尾一个 LF。拒绝额外空白、乱序、重复键、浮点和非有限数。`fingerprint` 是不带 LF 的规范 JSON 字节摘要。`seal` 是含 LF 的完整原始字节摘要。
- **文件方式**。不传描述符。`pending=approval` 时一次交一份审批原件和独立字节锚。`pending=original` 时视为已交接，先核对实际受理情况，再只补原动作回执。保留每份文件和独立锚。若不知道动作是否已经发出，禁止补发。

~~~sh
advance_ae_delivery --head "$FLOW_HEAD" --record "$R/approval-01.json" --seal "$APPROVAL_SHA"
# 核实新的调度头和原动作，再补该动作的独立封存回执
advance_ae_delivery --head "$FLOW_HEAD" --record "$R/original-01.json" --seal "$ORIGINAL_SHA"
~~~

[协议实现](delivery/flow.py)采用以下顺序，`T` 为 UTC Unix 整秒。

1. 核准方收到 `{"op":"authorize","request":REQUEST}`。`REQUEST` 含 `action scope v1 arguments manual until previous nonce`。`scope` 固定订单锚、工具、目标、版本、应用检出和主线，逐步加入起点、候选、套件、制品和前序回执。`v1` 是业务日志头，`previous` 是上一个调度头。`K=fingerprint(REQUEST)`。未获准可答 `{"waiting":"K"}`，工具立即停。下方 `APPROVAL` 的 `issuer` 必须是 `authority`，并与执行方 `actor` 不同。`manual=true` 只接受 `human`，其余也可用 `policy`。审批有效期最多 300 秒。
2. 先同步 `sent`，再只发一次 `{"op":"perform","request":REQUEST,"approval":APPROVAL}`。执行方按 `K` 去重，返回下方 `ORIGINAL`。`P` 是审批完整帧摘要。未知或失败在 `outcome` 填 `unknown` 或 `failed`，禁止填 `done`。接纳时须为发出后产生、300 秒内的回执。
3. 工具保存收到的字节摘要，只向核准方发送 `{"op":"seal","request":"K","approval":"P"}`。核准方从独立保管的原件回答 `{"request":"K","anchor":"Horiginal"}`。审批与结果的 `evidence` 各指向独立、一次性的实际证明。调度头、业务日志头、身份、请求摘要、旧发布证据、工具源码及固定工具响应均不得代用。
4. 已发未结时只查询 `{"op":"original","request":"K","approval":"P"}`。只能答同一原件或 `{"waiting":"K"}`。已见字节必须完全相同。受理后若有矛盾原件，使用 `--record` 与独立 `--seal` 提交，冲突持久阻断。

双通道在请求审批、查询原件或请求封印前，先检查对应通道。收到审批后，在写入 `sent` 前再次检查两条通道。检查用非阻塞 `MSG_PEEK`，不等待也不消费字节。此时已排队的内容（含单个 LF 或过往回包）报 `invalid-flow-frame`，已知对端结束发送报 `channel-closed`。未发出的请求保留原头，可换干净通道对同一请求重新核准。已写 `sent` 的仍只能查原件，已写 `seen` 的还要逐字节相符。检查只能发现当时已可见的情况，不能排除随后到达的字节。可信对端仍须一问一答、按请求去重。

补交文件与查询回包先核对阶段、字段、请求、审批摘要和执行人。错单、错执行人或重复提交审批时，保留原调度头，可按该头补交本单正确原件。已归属本动作的失败和未知结果必须保留，不得补成成功或重发。

直接执行回包与补交原件的处理有以下区别。

- `sent` 后确实未收到字节，只能查询或补交原件。发现首字节后，工具先持久化 `receiving` 再读取。同一时间只允许一问一答，禁止对端预发下一帧。
- 解析前将已读字节的摘要写入 `seen`。截断、额外换行、尾随字符、多帧和超界也绑定本次所读字节，最多读 4 MiB 加 1 字节，拒绝后不能换件。若已写 `receiving` 却因中断没有 `seen`，以 `incomplete-flow-reply` 停止，由持有人独立核实。
- 完整帧还须通过归属和封印核验。封印缺失可按原请求查询完全相同的回执。写入 `received` 前按本次日志事件秒核对 `sent ≤ started_at ≤ at ≤ received ≤ at + 300`。启动须早于审批到期和适用的挑战截止。已合法启动的长动作按完成秒 `at` 计算收件窗口。超窗保留 `seen`，不追加收件或下一关请求。回放已收件记录使用原日志秒。

本机按角色核对证据。应用检出、状态位置、执行主体、日志头、请求与回执（含规范正文和整帧摘要）、v1 运行编号和已知制品等事实不能充当新审批或新外证。首次提交的旧发布、起点观察、跨平台映射、验收实例及逐步证明也必须各有独立原件。后续按同一订单引用已冻结的旧发布和映射、再次使用完全相同的实例，沿用原件。调度回放时恢复这些约束。

以下材料自本单可知时起保留原来的用途。若早先已把它们用作外证，发现冲突的当关即停。已知冲突的批准不会写入 `sent`。同一停点的 `flow --status` 成功回包也是本单已知记录。调度按当时的头和 `steps=0` 还原完整正文及单 LF 帧，覆盖步数用完时尚未发出请求、等待批准、已发待补件和已见原件的阶段。补齐旧发行原件后仍保留补件前的状态。读取状态本身不写日志。

推进命令在本单内实际返回的停点也按完整记录核对。动作结束即停止本次计时，避免通道超时后进程定时器再次打断停点写回。写出回复前，工具保留该次的头、阶段、实际步数、原因和当时可见的请求等完整字段。等待审批、已发待补件、步数用尽等回复的规范正文和单 LF 帧指向同一内容。不能用它们批准下一步、证明执行结果或分充两份独立观察。重入和续核按原头恢复这些关系，不推测没发生过的步数或错误组合。未发的请求可按原头换独立证明重新核准，已发的动作仍只核原件。

- 完整证明记录及其集合都按规范正文和单 LF 帧登记。例如两轮 CI 的触发信息、作业表及每项作业，实拉事件和运行观察，只读续领和服务端预演的逐项证明，实跑副本清单和每个副本的记录。即使来自同一回执，事件也不能给对应的运行观察作证。审批、外部回执、内部逐项证明都适用，文件和双通道规则相同。旧发布原件仍保留自己的锚。逐项检查只登记完整记录，不给数量、名称、空列表或单个 HTTP 状态码新增限制。v1 已保留的身份（含空列表的规范正文摘要）仍按原规则核对。
- 首次登记完整的起始 `scope`、请求输入、资源导出和评估结果。探针按规格、容器组、单个容器和每个容器的请求与上限组合核对。资源规则按规则组、每条规则、适用范围和配额状态核对。核算表逐项比对上限、使用量、保留量、探针用量和余额。重读历史时按当时的导出复算，新的观察仍按当前时间检查。单个计量值和普通名称列表不会单独占用证明。
- 按字节锚核验的 JSON 原件（包括报告、完成回执、映射和旧发布文件）同时保留原始字节、规范正文及单 LF 帧的同一用途。它们不能以另一种编码充当观察、环境或新外证。同单续核仍可复引原实现材料和旧发布原件。
- 调度调用两种 `assure` 时都加 `--trial-digests`，由固定子进程在 `trial_digests` 返回本次汇总前已登记的试验材料摘要，随完整响应写入私有日志。它只增加输出，不接受外部填写的摘要，不改变单独运行 `assure` 的默认输出。调度核对固定拒绝响应、主工具和本单各变异工具的完整 `version` 响应，并保留实际命令、完整回包和试验记录的身份。完整回包核对规范正文及带单个 LF 的帧摘要。
- 同一单的离线检查、每次应用检查和续核都有各自的试验原件。重启时逐条核对日志中的原始响应，合并保留已知的工具来源，包括阻断前生成的试验输入、资源导出、变异结果和试验证明。试验用探针、容器、规则和核算结果也保留完整的子记录。每条实际核对的变异条件命中记录保留容器序号、资源、规则序号和界限四项。一次新试验不会解除旧材料的限制。
- 冻结时核对业务执行器、各项验收条件的汇总预期、正反例和步骤预期，随后核对制品、实测和评审材料。调度在双方都已知的第一关核对来源，业务材料与工具材料冲突报 `tool-observation-in-application`，已知事实充当新外证仍报 `reused-evidence`。原 v1 自身的检查和错误保持不变。例如，把工具试验证明填作步骤预期，冻结时即停。先交的评审检查若与之后生成的试验材料重合，应用核验时即停。
- 订单仍须引用受信工具版本。业务预期与独立实测可以一致，也可以使用普通 HTTP 状态码。独验、业务步骤及交接仍需各自的独立证明。
- 整条验收条件、业务步骤、独验检查、两份初审的检查与发现、裁决和逐项复核记录也不能拆出来当作新证明。预期、检查、观察、问题详情和处置理由按 v1 整字段规则核对。完整摘要按同一身份处理，非空 JSON 对象或数组同时登记规范正文和帧摘要，保留字符串内部空格。续核保留先前轮次的约束。

独立评审与调度共用本单已核记录的内容索引。同一条完整记录的规范正文与单 LF 帧只算一份内容，不能分充同一项的检查与观察、两份初审各自唯一的新内容或新的逐项复核。若稍后的预演检查、CI 作业、实拉事件或续核原件才揭示两个摘要同源，收到时立即复核已受理各轮的独立性和复核证据，冲突时停止后续交接。按原头重入会恢复这些关系。两位评审仍可用不同的独立检查确认相同业务事实。

本机只能比对已知内容及可还原的形式，无法识别任意改写的散文或推断不透明摘要的来源。持有人仍须核验原件、签发人、权限、受理和实际结果。

~~~json
{"request":"K","actor":"Hactor","issuer":"Hcustodian","method":"human","decision":"authorize",
 "issued_at":"T","expires_at":"T","evidence":"HapprovalProof"}
~~~

~~~json
{"request":"K","approval":"P","actor":"Hactor","started_at":"T","at":"T",
 "outcome":"done","evidence":"HoriginalProof","data":"DATA"}
~~~

### 动作与原件

下表字段均在 `data` 内。每一步都受单次审批和外部封存约束。实际开始时间 `started_at` 必须在发出之后、批准和本次操作窗口失效之前，且不晚于结果时间 `at`。对端按摘要从已保管材料取证，回复不提供执行入口。完整清样见[合成对端](test/test_delivery_flow.py)的 `perform`，判定见 [workflow.py](delivery/workflow.py)。

| 动作 | 依赖与原件 |
| --- | --- |
| `implement` | 起点及本次工具对照、变异通过后才交接。返回 `commit tree session taskId dispatchId`，收件时核任务、派发和会话标识，核候选实际树及起点祖先覆盖。 |
| `freeze` | 独立提供 `suite round implementation`。`$R/suite.json` 是[本单冻结套件](ae-assurance-v1.md#开发前和构建后)，`suite` 为其字节摘要，`round` 为新轮次，`implementation` 为 v1 索引中的实现来源。首次冻结和每次 `renew-round` 都先核套件归属、用例和步骤格式、验收条件正反映射与完整覆盖，再派发评审。按冻结顺序取全部用例 ID 组成数组，保留 v1 的 `coverage` 摘要及该完整数组的单 LF 帧摘要。其他名称列表和用例数量不受这项检查影响。正式订单仍逐项核对，并绑定同一份套件原始字节。 |
| `review-first`、`review-second` | 两者只取相同的冻结输入。各自返回 `source`，先封存再分享。实现者、评审的 `actor` 是去掉 `orca_session_id:` 前缀后 UUID 字符串的 `fingerprint`。比对实施与冻结来源时，同一 UUID 可带或不带此前缀。`taskId`、`dispatchId` 须逐字相同。续核仍绑定原实现来源和原件字节。跨轮核对每个已完成的 `dispatchId`，对应任务、会话和已锚定的进程不得改变。原件放在 `$R/reviews-<round 去前缀后的 64 位>`，沿用[双审格式](ae-assurance-v1.md#独立双审)。实现和每份初审来源在收到时即核任务、会话、绝对原件路径格式、准入模型、映射、时序和报告。每增加一份就核对已知来源及内容的独立性，两种评审模型须不同。裁决时再核全套原件。 |
| `build`、`inspect-artifact` | 构建返回 `repository commit tree build index images`。`images` 按平台列子摘要。独立检查者从制品原件复核，返回 `artifact order`，前者逐项核构建，后者是正式 v1 订单。异平台验收固定同一构建、OCI 索引和两个子摘要。首轮 `observe` 和每次 `recheck` 都须复引正式订单的完整映射及其原证，单平台订单不得添映射。即使观察过期，增删或改变映射也在收件时以 `candidate-build-mismatch` 停止。回放按各命令当时的 v1 头逐段核对 `consume.sources`，拒绝记录仍保留原件的用途。 |
| `observe`、`dry-run` | 取得新 `live export`，运行 `compare resources plan`。再独立核准预演交接，`data` 直接用 [v1 预演回执](ae-delivery.md#验证已获准的服务端预演)，实际调用 `admission`。 |
| `assign`、`measure`、`resume-read` | 按原顺序核每步 `instance`，再 `claim`。执行器只收本步标识、领取编号、实例及执行器摘要，不给答案。`measure` 返回 [v1 result](ae-delivery.md#领取记录和续跑)，以 `finish` 记录实测、失败、未发或未知。写入的指派与执行都须精确人工核准。只读停点按 v1 规则先核范围再请求人工 `instance proof`。`failed` 只续当前一步。`withheld` 要求本例从当前步到例末全为读，逐步证明未发。若该范围含写，记录 `finish` 后即停，不发 `resume-read`。后续用例的写入不影响这一判断。符合条件仍须独立核准并通过原 `resume`。未知、写入、缺证明或不等价均停。 |
| `independent-check`、`adjudicate` | 独验方与实施、评审、实测方分离，核原始测量及副作用。返回 `acceptance`（订单摘要、v1 头）、`measurements`（有序回执摘要列的 `fingerprint`）和 `checks`。逐 AC 给 `positive negative evidence`，保持冻结用例集合和顺序。独立人工裁定后交回 `anchor`，核 `index.json`、`decision.json` 和三方原件，实跑 `assure --application`。 |
| `open-pr`、`pr-ci` | 获准后提供 `repository base head tree number`。PR 的 `trigger` 含上述字段和 `event=pull_request`。受测提交可为该候选，或仅双亲 `[base,head]` 且树与候选相同的实际合并测试提交。 |
| `integrate`、`read-main`、`main-ci` | 独立人工核准合入，返回 `change commit method`。独立回读相同事实并查实际 Git 对象。`squash` 必须是原 main 的直属单亲且树等于候选，`fast-forward` 必须是候选本身。另核自然 `push` 的 `trigger`，含 `event ref repository before after tree`，固定 `refs/heads/main` 从原 main 到**实际合入 SHA**。 |
| `verify-pull` | 独立查验已获准的目标平台实拉原件。`subject` 等于此次 `target node image commit probe admission`。核 `source=target-runtime-pull`、本次探针 `pod_uid`、`observed_at`、`event` 和 `runtime`。事件与实跑逐项核原节点、同一探针 UID、目标容器。 |
| `verify-rollback` | 独立复核 `$R/previous.json`，字节摘要须等于 `intent.previous_release.evidence`。按下文核保留配置和旧平台子镜像仍可回退。不自动回滚。 |
| `recheck`、`publish` | 原 `merge` 只签发一次挑战。用两份新 `live export` 实跑 `gate`。仍在有效期才接受本次人工发布批准。`publish` 返回 `tag commit image target revision`，精确对应候选和目标子摘要，受管修订须更新。 |
| `read-runtime`、`accept`、`close` | 独立回读 `managed running replicas observed_at`。`managed` 对齐发布回执，每个实跑项有唯一 `id`、`commit image ready evidence`，就绪实测为 HTTP 200。现场验收另经人工交接返回 `release runtime checks`，`runtime` 绑定此次回读，逐 AC 另取目标新证。人工收尾逐项绑定发布、回读、验收、合入、两轮 CI、业务检查、实拉、回退和 gate 收据。 |

两轮 CI 各提供 `trigger workflow run tested started_at completed_at jobs`。`workflow` 为 `.github/workflows/ci.yml`。`run` 是独立运行标识，两轮不能相同。起止时间须在对应 PR 或合入发出之后、该次原件产生之前。`jobs` 覆盖 `backend ae-cli frontend deploy-static`，每项含 `run tested conclusion evidence`。逐一核同一运行、同一受测提交、`success` 和各自新原件。缺项、跳过、失败、错树、旧运行或把 PR 结果当 main 结果均不可发布。

实拉的 `event` 只把原始明确成功拉取事件投影成 `result="Successfully pulled"`。只见 `Pulled`、缓存命中或本地已有均不能这样填。运行端 `runtime.image` 必须是目标平台实际子摘要。两份原件的摘要分开保管。无需传输字节，数字不能证明实拉。示例中的 `SUBJECT` 取本单审批请求的完整参数。

~~~json
{"subject":"SUBJECT","source":"target-runtime-pull","pod_uid":"sample-probe","observed_at":"T",
 "event":{"node":"original-node","pod_uid":"sample-probe","container":"main",
          "result":"Successfully pulled","evidence":"Hevent"},
 "runtime":{"node":"original-node","pod_uid":"sample-probe","container":"main",
            "platform":"linux/arm64","image":"HtargetChild","evidence":"Hruntime"}}
~~~

`previous.json` 是上版保留的发布原件，含 `version=1`、完整 `target`、`commit image revision tag configuration`。`configuration` 为留存的回退配置摘要。

- 开单时若已有 `$R/previous.json`，`open` 记录待核的独立字节锚。在 `start` 前核对文件、上版身份和已知材料。后续订单的夹具或环境若借用同一内容，收取订单时即停。
- 可先按 `intent.previous_release.evidence` 固定上版，稍后将原文件补到这个固定位置。推进时在交接边界核对，首次匹配锚后记入 `previous`，立即与先交材料核对。收件会更新调度头，保管最新头再续跑。只读 `--status` 不登记新文件。已登记的文件须一直保留，缺失、替换或冲突均停。补件不结清未决操作，不允许补发。
- 最迟到独立回退核验前必须有上版原件。静态原件不能证明当前可回退。`verify-rollback` 返回 `release`（相同原件内容）、`resolved`（当前可用的旧目标平台子摘要）、`configuration observed_at valid_until registry_evidence restore_evidence`。独立核有效期、实际可取制品及可用恢复材料。旧标签或过去的观察不能代替当前批准。

## 失败、恢复与边界

- 原子写入沿用 [v1 日志](delivery/journal.py)。`state/flow` 锁住整单，含请求、审批、受理与回执链。`state/v1` 独立记录原门禁。`state/stops` 在同一整单锁内按开单锚保存停点回复链，完全相同的回复只记一次，不推进调度头或业务头，不占用补件位置。三处状态都须保管，链损坏或缺尾时停止。每个本地动作先记录输入绑定，再核退出码、完整响应、业务含义与 v1 实际头。交接前后复核版本与原件。禁止截尾、复制日志、换目录、改锚或重领已有动作。
- 发布受本轮实拉、回退外证和挑战的 300 秒窗口及更早的回退截止限制。仅在尚未发出且窗口过期，或 `gate` 已明确拒绝过期观察时进入续核。新 `renew-dry-run` 和 `renew-round` 都要独立人工核准。原实现和套件不变，新轮次、新头、新双审原件按[重检要求](ae-assurance-v1.md#已领取挑战或已完成重检)再走独验、裁定、业务检查、实拉、回退、`merge` 和 `gate`，不重做业务写入、构建、PR 或合入。
- v1 的 `stale-or-future-evidence` 同时表示过期、未来或时间类型错误。调度保留原始拒绝及两侧消耗记录，按原回执和 v1 日志中的合并、消耗与拒绝时点确认过期。重启不会把当时的未来时间改判为过期。仅对超过 300 秒的观察或挑战确认过期。两侧时间都须为正整数且不晚于该次回执。仍在有效期内的观察须晚于初始事实，并在本次观察开始后取得（允许同秒）。即使挑战已过期，也须核对目标、挑战、受管与实跑清单、构建和有效资源规则。时间错误、范围错误或漂移时不发起续核。
- 文件与双通道均按日志本次事件的整秒时刻 `T` 核准，重入沿用原事件时间。只有 `issued_at ≤ T < expires_at` 且操作窗口仍有效才可写入 `sent`。若仅审批过期，返回 `expired-flow-approval`，保留待审批请求。按返回的头为同一请求取得新审批和锚。
- 未发出的 `recheck` 或 `publish` 在 `T ≥ until` 时只记录 `expired`，即使审批也在该秒到期。工具丢弃本次针对旧请求的文件。保管新调度头，按新请求摘要取得新审批及锚，再用上面的 `--head --record --seal` 方式续交。可继续走文件或切换到双通道。历史到期记录不影响当前请求，旧批准不能批准新请求。
- 双通道在同步 `sent` 后、发送 `perform` 前再次核时。若同步期间过期，不发送执行请求。已写的 `sent` 仍只准核实原件，禁止重发。执行方也须在实际开始时核验两项期限。
- `flow-busy`、头不一致、原件冲突、候选或资源漂移、子进程结果不确定、超时均停止。先保留现场和已有证据。`invoke` 没有可核验完成记录时不可自动重试。已受理的外部动作只取原回执。若状态和原件不能相互证明，由持有人独立处理，不重置状态。
- `--status` 成功只说明读到当前状态。执行成功区分 `test-complete` 与 `handoffs-verified`。所有响应都是 `deployment_authorized=false`。工具使用显式受信通道或独立文件锚，不认证真实签发身份，不能防御同时控制原件、两条通道和本机状态的人。`lane=test` 只认 `fixture`，`lane=handoff` 拒绝这种审批。普通 CI 只运行合成替身，不调用真实模型、SCM 或发布设施。

~~~sh
python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery_flow.py' -v
python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery*.py' -v
~~~

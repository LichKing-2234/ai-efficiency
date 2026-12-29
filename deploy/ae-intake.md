# 公开演练的一次受理

[ae-intake](ae-intake) 负责[公开演练合同](ae-public-controller.md)下的一次本机受理。入口为 **`foreground --mode accept`**。先核委托、历史和签发资格，再登记、准备、独立核查和签发，最后交给一次 `ae-delivery flow --controller --public-rehearsal`。只有原控制器可推进交付并写 GitHub。执行者不能递交授权文件、指定核查命令、签发或选择另一张订单。

[ae-intake-peer](ae-intake-peer) 是已有受托主体在各自权限域中运行的前台命令。它包含原生读取、核查、非人策略和保管的处理程序。它不创建身份、授予权限、安装服务或补造证据。**本地代码、测试通过和签名有效都不能证明现实授权成立。** 使用前需经独立核准的同版控制器和现场端、合法的原生上下文、有效宿主管控、完整外部观测和已获签发资格的非人策略主体。

受理与重开均先核同版来源。只准以清单内的控制文件覆盖红版。`ci.yml` 取已批准版本的原件。其余工作流逐项全等，只有[公开合同](ae-public-controller.md)指定的这一对平台发布文件可按固定方向核对。红版和 SEED 保留旧 `release.yml` 及其根测试，受信工具只用已核定的新件和对应脚本。不得以订单扩展覆盖、换根或省略核验。通过来源检查仍须同一驱动核收原关联，独判须另核本域原件。

## 从委托送达到首次受理

已绑定[原目标](ae-goal-continuity.md)的调用使用同一受信检出、原负责人和外置锚。原协调在收到委托时即可从自己的受保护视图只读核对。此时可以还没有事项、问题、回答、专属执行 Run 或订单。

~~~sh
deploy/ae-intake first-batch --trust "$ORIGIN_VIEW"
~~~

[首批核对](intake/batch.py)验证启动身份、原协调会话和 Run 代次。此路径适用于原负责人兼原协调、另一原聊天委托的场景。按独立登记的消息 ID 对照原 Run 的完整收件箱和非消费 handoff 投影。每次接续须同源，匿名转述不赋权。保留创建、投递原串和首次时钟精度。原委托有 `handover` 时，入口和清单都按首次投递原串以 `goal_native.milliseconds` 核 `received_at`，不足一毫秒的尾数向上取整。整秒投递的锚取该秒下界，首段起算另按秒末和最早见证中较早者核定。普通直读仍取原纳秒值的整毫秒部分。原锚不符或旧账无法判明欠发时停查，后续交接不移钟。

原协调的命令只返回数量和状态。缺当前覆盖、缺页、过期、撤权、冲突或未知写入均拒绝。程序内由原端调用 `intake.batch.prepare(trust)` 获得不可变的 `Batch`。`commitments()` 只给出 `goal anchor head holder received` 和三组原字节摘要。原件是 `(摘要, 规范 JSON 加 LF 字节)`，观察及尝试各是规范字节序列。历史空档仅留下 `missed`，不追发。首批核对不会创建目标、登记新持有人、导入事实、发送、签发或启动业务。成功时 `imported`、`admitted`、`can_return` 均为假。

### 原事项换聊天后只读查账

获准的新协调在自己的本机聊天中使用同一条 `first-batch` 命令。独立保管方须给该进程有效的 `origin` 只读视图，保留原主体、`roles.scope=fingerprint(goal)`、原目录及外锚。`goal.request`、首件双方、原 Run 和代次、原键、首钟及监督席都不改。旧版没有 `goal.holder` 的直管原账仍须由 `goal-batch.holder` 逐项核原键、原锚和原协调。

仅支持原生事项上一次可核的直接转交。`goal-batch.decision.route` 的会话、Run 和代次定位现核查者，`request.handoff` 和 `sender` 仍指首件及原委托方。`updates` 对应独立固定的 `series` 后续各项，末项是原委托方给现聊天的同单交接。仍在同一 Run 时重核全序列。跨 Run 时先查现 Run 的交接原件。若完整核对未见该号，只能在当前聊天自己的信箱核同号直投原行和非消费投影。直投可早于工作 Run 的创建，须由原委托方发给现聊天，且 `thread_id` 为空。`run_id` 按发件方原值核入信封，不查询发件方或原协调的 Run。保管方用[原生核对](intake/transfer.py)的 `decision` 首个返回值固定 `expected`，独立核准原事项、原提问和主人回答、唯一 `reassigned` 及其后全部决定。两轮均核实际聊天、当前 Run 绑定、事项持有人和完整分页。缺证、另一次转交或核查中变动均停。

`original-history` 只展示独立账头下最后一次检查的 `checked_at`、当时覆盖、原空档、两级待发时点、已记尝试及未决数。受派原账还须核 `goal-checkpoint`、原导入头和原持有人固定件。没有可信检查时停查。没有受理原件不能推断未消费，已有受理须按原键核两份回执。未决意图和旧址投递不明只由原端查原号。换手不刷新覆盖、不产生可导入批次、不授权 `watch`、受理、恢复或发件。旧版可凭原权单独发件，原账锁只能串行化访问，无法证明旧权失效或在途已清。

### 首批来源和交接

原保管方在原协调的受保护视图中独占固定下列记录。完整性、当前性和撤销来自这一独立来源。未见回执、同机文件权限、CLI 参数都不能证明没有历史操作。不得从其他事项或其他 Run 扩大检索范围。

* `goal` 在下表送达字段上增加 `holder=fingerprint(goal-batch.holder)`。新交接先用 `goal_access.seat` 固定已获准的观察席。`goal-batch.holder` 含原消费键 `key`、监督的 `at until` 和观察席的 `session taskId dispatchId spec identity`。把该承诺摘要和 `directory(root.parent)` 作为 `mandate.handover` 的 `holder registry`，随后一次计算完整委托外锚。承诺本身不引用外锚。该席与业务、验收和委托方分开，不计入覆盖。不得自行改席或续期。仅旧版预核的承诺保留 `anchor` 并允许原协调本人持有。
* `goal-batch` 以 `link=fingerprint(goal)` 绑定唯一视图。核查时须在 UTC 毫秒 `[at,through)` 内，时效沿用工具的新鲜度限制并受真实启动与席位期限约束。`series` 依次列出本目标原件及全部接续的 `id envelope`。仅核这些原件，范围及列举完整性由原保管方独立核定。原生回答已存在时 `decision` 为含完整已批准 `route` 和 `expected=issuer.mandate(origin.resolve(...))` 的绑定，复核事项至末页。仅受理前尚无决定时为 null，不能借此下单。
* `originals` 逐项固定 `goal-fact-<不含前缀的摘要>` 原字节，按原目标合同校验对应 `proofs/`。原协调只核自己 Run 的 `task-list` 和相应 `worker-show`。任务号和派发号必须唯一命中同一行，归属、代次、会话、已准入模型及指令须与原承接一致。等待须有真实阻断、正确处理人、可唤醒派发和有效期限，不能掩盖仍可做的独立步骤。外部执行 Run 须由其本域另行核实，原端不冒名查询或借用确认。
* 新交接的 `head` 必须是独立固定的来源日志头。`coverage` 是 `proofs/` 下相应时段的完整覆盖原件摘要。`observations` 和 `attempts` 逐项固定 `goal-observation-<摘要>` 和 `goal-attempt-<摘要>` 原字节，文件名均去掉 `sha256:` 前缀。两组均沿用[首批交接格式](ae-goal-continuity.md#首批交接与恢复)。原端补核当前派发并用 `goal_access.project` 生成投影。原委托已钉住 `coverage` 时，历史职责和已结束等待须由对应来源域提供完整投影。旧 `worker_done` 由有权的原监听方核原消息和派发后以 `goal_coverage.wakeup` 保留。它不能证明本席仍在等待。新订单的跨 Run 执行仍须待同单 `execution-bound` 后由获准执行协调者自行提供。
* 旧预核的 `head` 固定原账最新头。只有保管方确认从未建账，且原目录没有首条登记和日志时才可为 null。旧版 `attempts` 按原账顺序固定 `key level at issue status evidence` 投影的字节摘要。未对账的意图或 `pending` 非空时只查原动作。已受理记录须在原账中并与下表两份原件一致。

原委托及接续只在选中的完整收件箱行上核投递。按[监护的投递信号](ae-goal-continuity.md#见证顺序和查原账)比对原钟。明示仍在排队、未投递、状态为 null 或同一行的投递钟互相矛盾时停查。无时钟的 `check` 投影不能补投递依据。

原账中的 `request-status` 必须对应同一未决尝试及原请求号。即使请求显示完成，仍需原回执才能对账。普通模式可保留发送时已见的 `message`、`echoes` 和 `delivery`。旧账只核明列的事实。回显仅供比对，不能用其中的请求号发起查询。发端 `status=null` 保留未知，可比对的排队等事实仍然有效。结果未知时只认原监护按唯一原行核回的 `inbox` 回执。已见冲突、消息号复用或从已投递倒退到排队都停查。

普通 `via=inbox` 的 `source` 是原行摘要，`clock` 是原行的 `created_at` 原串，事件钟取读完时刻。首批先核原委托、本席、独立头和尝试摘要。对已由同版监护核过的唯一行，按原发起时刻、读完时刻和先前各次已见的创建及投递钟复核，无须再次取件。旧回执缺 `clock` 时，只能由原协调在原权限内经监护的 `check_local_mail` 核回同号同摘要的唯一行。原 Run 绑定须在读取前后成立，并受旧回执时刻限制。末次固定重比同头同批，保留原回执字节。缺相应读口或原证、超时及冲突均停查，保留占位。后续检查还须核当前 `unresolved`，不凭已有回执另发。

映射原址重开由原观察席核发件原文。原协调按受保护检查头的 `unresolved` 和原账分别核对，任一未决都停。若旧回执漏记排队，观察席可在当前结果中核回 `queued`，原协调的历史投影仍按旧回执显示 `accepted`。两者都不能证明已收件、已处理或仍在执。受理不代读发件原文，不补投。

已核身份的任务先有终态和 `completed_at`、派发仍为 `dispatched` 时，任务原件已经截断该次在执。首批实核时派发已结束而任务仍在途、终态缺对应原钟、来源冲突或身份失效时，受理端停止核查。两个结束时刻可以任意先后，不规定钟差上限。仅原协调直读监护在派发暂不可读时，可凭本派发原日志已核终端和启动原串 `dispatch_clock` 检查任务终态。只有进位毫秒或终端摘要时须查原件。首批实核和跨域投影仍须有派发原件。

首批和重开复用[监护端的计时规则](ae-goal-continuity.md)。受派交接的完整退出投影以 `observation.clock` 保留派发原串，`also["task-ended"]` 保留任务原串，同值也逐项保留。旧单钟只证明明列的来源。早先任务仍在派发中，或旧格式省略了同值任务钟时，可以按对应的原映射比对摘要。不能从摘要补写未列的任务钟。两源落在同一原始毫秒时以派发精度为准，否则按较早有效界限核算。整秒来源取本次实际观察所能证明的上界。

原协调直读时，每轮共用索引在先，随后按实际读取顺序核各次 `worker-show`。`task-list` 返回该份索引时即取本轮实见钟。校验后再核顺序和截止，整页完整且任务与派发唯一命中后，仍用返回时刻限制该轮各 Task 终钟。同轮复用同一派发只计首次读取。首轮最后一次读取、轮间授权复核、次轮索引及其各次读取、末次复核均须按序落在核查窗口内。以同端可比的实见钟核序，允许同毫秒。整秒样本只定位于该秒内，不能掩盖两边已见的倒序。持续在执项和持有人即使没有终态条目，也在读取时核序。末核按保留的两轮实见重比，再投影终点。受派仅核本端实际采样，不补直读索引钟，不给其他端的观察排先后。

入口按原权限核当前主体和受保护视图。取得批次后，以批次、身份和已有命令期限中最早的一项为截止。首次委托复核、轮间复核及两轮查询均在程序定位后临发核时，受理端取得返回值时再核。到界即停，不再发起下一笔或交付结果，不能由迟到推断未发。末锁内在调用监护核验前、返回时、末核及交付前按本端实见核序。末锁内的 `Goal.verify` 用同一次本机取钟核委托接收下界和本批顺序、截止。普通监护核验不带批次约束。相邻读钟不能代证内部时点，旧件缺同次依据时不得补写、推定越界或据此确认整批。

终值可以早于本批。每轮按各自实见核算，逐项比对身份、终值、原钟串、关联和来源。整秒原钟的临时上界可随读取时刻变化。两读确为同件后，Task 取秒末与首次索引实见时刻的较早者，派发完成和撤权各取秒末与首次 `worker-show` 实见时刻的较早者。复用该次读取或稍后再核都不能放宽原界。明列 `.000` 仍按原精度核。

普通直读在回放时将本轮读取时刻与原终态分开，保留批次原始记录。原账在执见证沿用该条实见，缺独立字段时按监护原日志的事件时刻核对。等待材料不能据此改写成在执或本项终态。

原账主项沿用原头已固定且来源可核的有效 `at`，旧件保留其原口径。合记时单独按 `task_observed` 限制 `also["task-ended"]`，不能用稍后的派发观察或落账时刻放宽。当前监护不能按原限复算时停查。先见终态的 `unknown` 只约束已证的值及明列的原钟，缺钟不计退出。

已核撤权可在两份终态前单独以 `lost` 交接，终态投影中的撤权原串保存在 `also.lost`。撤权只截断在执，不提供业务承接，也不能解除派发永久结束的限制。观察席本身须始终有效。原协调可在 `prepared.terminal_sources` 查阅受派交接的 `ref source started completed task_completed`。仅有任务终态时 `completed` 为 null。这些字段仅供原域保管，清单和终端输出不另带这组数据。

同一派发的 `lost` 与 `also.lost` 均来自 `capabilityRevokedAt`。首批用每份原件的派发、分派与观察时刻核撤权原串，再对照来源摘要。后来快照省略撤权字段时，旧撤权仍然生效，程序保留两份原字节，不给新快照补写字段。同一整秒原串可由更早的真实见证收窄。更改原串的精度或时刻均须停查。

已有真实尝试时，原保管方须保留原键、发出时刻、结果和当时已有的独立投影。若按任务原钟发出后才补到同一派发的高精度结束钟，首批同时交两次 `goal_access.project` 的实测原字节。已交首批的，按同一目标追加后一次 `observed`。每次观察均保留实核时刻，后到快照内的附加时钟不能代替先前的独立观察。重开核对最新头下的全部原投影并重新校验导入的尝试。每次尝试只在所归空档占用对应级别。迟到的恢复证据若把空档拆开，原账中早于新段截止的旧提示不能抵扣新段欠发。已过的历史欠发不追发。

### 受派交接

完整和有限首批在准备核完时和实际导入时分别核齐所有已到点的受派项，包括没有跨域覆盖授权的本域项。按原头逐项核原投影。重开按对应检查头复算，当前读取只能收窄仍可用的在执项。汇总、比较件、旧账抄录和别项原件均不能给本项补证。

同一派发的终点截断各项。首次受命可以与终点同刻，后续进展不得在终点或之后起算。本项在执见证须落在起点至本项期限、解除、适用的失联或撤权和永久终点的最早界限内，含两端。同刻不新增时长。已证且截断的旧项不要求当前在执，仍在执的项另核新鲜度。迟到的本项终态按原始启动和终钟核对，缺钟不推算退出。

1. 原协调在其受托上下文中调用 `prepared = intake.batch.prepare(trust)`。完整首批的 `prepared.manifest` 是同版 `goal_handover.manifest` 返回的原字节，截止点为实际核完时刻 `checked_at`，导入上限为 `through`。原保管方须确认尚未交接，原址不得已有持有人固定件、`enrolled` 或 `continuity`。命令行只作预核，不把私有材料输出到终端。
2. 原保管方独立核准后，用 `goal_handover.commitment(config, prepared.manifest)` 取得比较用文件名及原字节。在执行域外独占固定 `root.parent/goal-holder-<目标摘要>`，绑定原锚、持有人、来源头和清单字节摘要。不能回填原委托。受派只读视图包含 `goal-import` 的 `root anchor expected`、`goal-manifest` 和按清单摘要命名的三组投影，排除事项、原始信箱和启动凭据。
3. 原受派席调用 `intake.supervised.import_bound(trust)` 取得并独立保存导入回执。也可用 `deploy/ae-intake import-batch --trust "$OBSERVER_VIEW"` 仅看状态。按已固定的清单调用 `Goal.handover` 或下述 `Goal.handover_segment`，均不调用会发提示的 `check`。中断后凭同一清单、原锚和原固定件重查。历史未知尝试只能进入 `read-original`，须由原端核查后提交对应 `notice-result`，不发送第二次。
4. 受派席在同一目标用自己的原生权限检查。保管方在原协调视图固定 `goal-checkpoint` 的 `link holder imported head`，分别对应原绑定、持有人、首次导入头和该次检查后的最新头。原端沿 `watch` 或受理链只读核对同事件、同阶段、实核覆盖和期限。启动、重开、交接和返回均从该头的在执集合出发，重读原域对应任务和派发，与原核定投影核对身份和来源，再确认头、登记、外件和时限都未变。失联、已退出或读数不明的承接不能启动该步。仍有独立承接的其他阶段可以继续。检查只收窄当前可用范围，不回写历史退出，也不以在窗旧头或外域快照代替当前执行。外域承接由获准执行方核实，单凭外域投影不能启动原域受理。
5. 控制器首次推进前须同时有保管方开单回读、原 `goal-admitted` 和观察席已核该份投影的 `admitted` 检查头。重开沿原单，准备返回核 `before-return`。既有宿主须按事件及时交接投影和独立固定件。本入口不替代其隔离、唤醒或登记能力。

#### 原址和有限接续

交接只认同一目标的原目录与外锚。首次写入后 `enrolled` 与 `continuity` 必须同时存在。原址授权核验可能在 `entrusted` 后、首个 `handover` 前留下 `route-seen`、`route-conflict`、`route-revoked` 或 `route-stale`。重开按同版 `goal_handover.reopen` 识别前缀和唯一交接事件。`imported` 必须等于该事件的实际头。仅有前缀时只能从原导入重查。已有完整交接禁止换模式，禁止另根或改键。若登记和日志全部丢失，本机空目录无法识别回退，外部保管方必须扣留原导入视图与检查头，查原账。

原委托已固定 `origin_route` 时，原收端分别按[监护合同](ae-goal-continuity.md)核地址，保管方固定同一头和期限的证据。原协调读头前后均核当前原址原件及日志见证。过期、已撤、冲突或尚未见证的变更均停。完整交接换发原址比较件时，获准观察席在原 `Goal.journal()` 内用 `route_snapshot(log)` 留见证，随后再核实际事件并固定新检查头。原协调端不代写见证。

两次读头都核整条原址撤销记录。同版监护识别的 `route-revocation-pending` 和缺核实依据的旧 `route-revoked` 都先停用。仅由监护按原证确认撤销，旧件核实后另记 `route-revocation-verified`。缺相应核验能力时保持停用。新租约、后到的 `route-seen` 和空未决列表均不能解锁，交接前能识别这些记录也不代表已交接。

仅当原址已获核实，且原保管方能独立证明交界以前的权能已失效、交界工作真实、后段来源完整时，才可在首次 `goal-batch` 提供 `segment`。其中 `recovery epochs proofs` 沿用 `goal_segment.boundary_refs` 的原件和逐代清单。`recovery.observation` 引用 `observations` 中同一职责的实际投影，`recovery.proof` 另指原业务进展及产出。受理端据实际核查时刻、委托、投影和交界计算 `prepared.boundary` 及 `goal_segment.manifest` 字节。原保管方独立核实并按摘要存放交界原件，按原址合同核对 `goal_segment.review` 和 `goal_route.lease`。调用方不能借清单自授权限。

有限模式的两个命令都标出 `limited_history=true`。原受派席保留 `segment.unverified` 和交界前的真实尝试。首批回执只证明导入。每次受理核对还要比较当前位置、独立复查、待核输入、已退役来源头和剩余期限。两种模式均保留 `segment-input`。缺页补齐后由原席按同批关系提交，有限模式须再核新位置。有限模式中的排除只由独立保管方裁定，原席通过 `reconcile_segment()` 留下 `segment-reconciled` 后仍需新的有效核验。已退役的头不能复活。

#### 终态和待核

原协调同时核对受保护检查头内的 `unresolved` 和原账每个尝试的处置。观察席重新核对原址发送依据后，即使账中仍有旧回执，也可能把该键列为未决。原协调无权替观察席查收或解锁。若同批争议中另有独立核实的结案，仍保留结案、待核原件与原尝试。相关区间的欠发核算可暂缓。结案不能用作新检查头，也不恢复启动权。

原端每次读检查头都核对导入及后续全部 `observed` 原件。同一派发的多条进展共用同一组原钟。任务终态、派发终态、撤权各按自己已明列的原串比较，即使进位后毫秒相同、未改变欠发或该步已有其他执行者，同一来源自相矛盾也须停在原账核查。旧单钟只证明所列来源，两钟同值且均列出时逐项核对。新来源补齐可以改变联合终点。

核观察席及逐项重读在执时，原 Run 的每份完整 `task-list` 都按原任务号和派发号核对本域已封存的 `task-ended`。仍列出的任务须唯一，Run、代次、指令、终态和 Task 结束原串须与已证事实相符。派发号与句柄仍在时逐项核对。若完成后两字段均显式为 `null`，按原任务号比较剩余事实，不回填关联，也不用 Dispatch 的钟替代 Task 的钟。缺字段、仅回收一项、歧义或同源矛盾均停查。整行归档可沿用固定原件。

原钟相同也要区分 `completed` 与 `failed`。每次核检查头时，原协调只为本域仍列出的任务核原投影的 `source`。若原件是可由现有索引独立比对的旧格式，就直接比较。联合摘要还需按已封存的派发号只读 `worker-show --dispatch`，核会话、工位、准入模型、原始启动钟和句柄，再按各原件当时已列出的字段比对。新到的派发终态、撤权和可变的 Worker 阶段或活性均不能改写原 Task 终态。核过的状态只在这次检查中用于后续各页比对。再次核头须重新验证。缺页或仍列出但无法核实的原件会阻断本次检查。整行已归档时，同组字段的联合原件仍须一致。

两项关联均明示为空时，原域还须按同一任务号读取 `dispatch-show --task`，按原派发读取 `worker-show --dispatch`。用同版 `dispatch=result["dispatch"]` 补证，保留 `linkage`、`observation.task_status` 和历史等待的 `terminal.task_status`。旧件只核明示字段，摘要仅供与实际映射比对。状态先于 Task 终钟明示时，后来可补钟，不能改状态。首次交接仍须有完整关联证据及所需终钟，不能拿旧投影、`live` 或另一项在执代替。

交接后原协调用 `raw = intake.supervised.observe_bound(trust, ref)` 复核本域原账中指定的 `assigned` 摘要，返回同版投影字节。双空原行已核但独立补证不成立时，仅返回 `goal_access.unlinked`。受托来源方按摘要独立固定原字节，再将 `fact = goal_handover.observation(raw)` 交原席按实际事件用 `originals=[(sha256(fact), fact)]` 核对。该读取不写监护账、不查外域、不授予续领。缺原行、来源不明或未交入时，原保管方须停交旧头。`pending_inputs`、`pending_coverage`、`pending_dispatches` 或未决尝试均不能作启动依据。补同源原件或按监护合同独立裁定后，保管方仍须核对最新检查头。原端不会替观察席清除待核项。

保管方在观察席复核期间应暂停向原协调视图提供 `goal-checkpoint`。已有待核事项可经原 `goal-batch.pending` 标明。任一条件都使 `intake.supervised.checkpoint` 停止。仅在核清原件并取得成功检查的最新头后恢复提供。监护拒绝新投影时可能尚未追加任何事件。若保管方仍提供同事件旧头且原端当前可见的任务没有矛盾，独立在执的步骤仍可能通过。执行端的 `goal-check` 不能代替保管方撤回旧头。

绑定目标的 `prepare`、`accept` 和准备中断后的 `resume` 以原端检查头的 UTC 毫秒期限为准。受派模式的 `next_at` 取监护下次到点、检查头有效期和监督授权期限的最早值。仅当 `now < next_at` 时才能继续。独立检查须对应同一委托、步骤、原协调会话和 Run。同头不得更改事件、延长时效或抹去已受理订单。已到期时停止本次准备。另有同一步在执的，重开时须从原账取得新核过的依据。其他步骤和本席等待不能替代在执。

原协调前台核完两端身份后，只向保管和策略子进程交付本次登记的 `next_at`，上限为原委托的 `through`。旧式前台耗尽提示时，登记仍受原委托期限限制。执行方不能指定期限。两端在读完保管历史、预留和使用签发材料前各自核时。执行端读完历史再核原头，首次独占登记后才准备本机库。预算检查、临时库发布、意图的原件归档和输入安装均受期限约束。登记仓库和创建每个工位时，先核 Run 和存储，再用 `native_process.invoke` 的 `issue` 在校验原生程序后、启动进程前复核原头。切换实施检出、发起独立调查和申请签发前也要复核。

独占登记已落盘就保留该单，已完成动作的回执即使迟到也归档。已有意图但回包未知时，只核原动作的独立原件，不能因未见回执或已过期重发。启动和重开先核本地版本、原账和必要的中断证据，再向原端核对该事件的检查头。执行端收到回复、归档证据后追加意图时、核完宿主和创建子进程前都核对应期限。子进程接收监护回复和前台交回时同样核时。传输仍有效不能延长承接。重开仍须独立证实原中断，不能重发启动。

保管 SEED 回执后，回读该提交的树和父项、启动隔离导入分别核时。导入程序只得到原截止值，启动后和每次派生子进程前均须仍在期限内。已发命令可收完结果。导入返回后再核时才能继续绑定。中断后沿原根重验，不能凭已存 SEED 回执延长承接。

两个受信前台程序在自己的解释器内使用 `subprocess.Popen` 审计事件，覆盖同一调用中由共享函数发起的下一条命令。期限只作用于准备新动作的代码段，嵌套只可缩短。导入检查在自己的隔离解释器内核时。这些检查不改变 Git、宿主或其他进程的设置。

| 动作 | 本机核时边界 |
| --- | --- |
| 准备新的本地资源 | 首次核协调身份和现场输入、构造临时库、复验已保管库、导入、工位与模型查询、切换检出前的检查、编订与预检均逐命令核时。 |
| 新的调查或签发 | 两端核独立窗口。新签发的策略解析先受信封和两端启动期限限制，再核受信许可。每次使用签发材料时仍核其原期限。 |
| 已发动作的回读 | 发布后的首次库核验、已申请切换的实际 HEAD、原请求和签发回执、签名验证及封存可完成。下一项准备须另核时。 |
| 原账、阻断和返回 | 状态查询、主体与原件核对、撤权检查及中断对账不授予新动作。不得因超时重放。 |

同一次准备保留历次有效检查中最早的截止时间。后到的回复只能缩短这个窗口。绑定目标的独立调查和申请签发在通道信封中携带这个 `next_at`，签发查询仍只含原消费键。前台通道在宿主复核、托管通道在对端身份核验后，都在消息编码完毕、交给 `sendall` 前核时。接收者独立核权限和时效。调查端还须从保管端的 `lookup(subject)` 取得与当前写前意图相符的 `inspection_until`，核原委托后才可占用调查位置。策略端只能读已有调查，并在预留和使用签发材料时再核原目标。所有这些期限都不能单独授权。

原信封和写前意图保留同一截止值。两端还须遵守各自启动身份与委托的较早期限。核过的独占、接收方、费用及调查原件只能进一步缩短有效期。请求的 60 秒收件窗和回包新鲜度用于核验通道，不能给调查续期。

调查端每次读取引用、活动、运行、PR、工作流、钩子、保护或分支规则前均核时。执行端和策略端重读清单也逐条核时。受理的 `NativeReads` 限定这些只读调用取得原工作目录的时间。同版 `native_process.invoke` 在校验程序后、交给 `subprocess.run` 时才取 `ctx.root`。这些调用不能指定其他 `cwd` 或提前缓存工作目录。已发命令的回包和错误照常处理。中途到期只留已有依据，不补发剩余查询。末条命令按时发出且回包齐全时可归档，下一动作仍须在期限内。

| 独立调查所处位置 | 同一原根的处理 |
| --- | --- |
| 尚无调查意图 | 双端先记录 `intent-inspect-N`，固定消费键、范围摘要与期限。序号从零开始。 |
| 本地确认在交给传输前已到期 | 归档 `receipt-inspect-N` 的 `unsent=true` 并停止。下一次重开须重新证明同一步有效，才能使用下一序号。 |
| 已有意图且未证明未发，包括传输中断或对端拒绝 | 保留拒绝回包或未决状态。只用 `original-inspection` 取回同键原件。调查端先独占记录开始，再逐项核时读取证据。只有开始记录时不能续做或另开调查。 |
| 调查完成 | 独立存档保持原件和原有效期。执行端先保管已核回包，再核时决定是否继续清单比对和安装。重开复用已存回包，缺件或变更即停。 |

核账、回执保管、阻断和返回审计不产生新的动作许可。调用方在交给内核后不能断言请求未发。宿主仍须保证跨域时钟、通道身份、唯一占用和在途撤权，外部接收者须在实际操作前核实资格。已预留的签发只查原件，不能沿用调查的未发处理另行签发。

原端在回复生成前能发现复核过程中已可见的撤回或换头。在途回复只带当时的检查结果。保管方还须在交付和动作执行期间持续执行撤回，阻止已作废的回复生效。执行端只凭时间和这份回复无法发现其生成后的跨域变更。下一次核查仍从原端读最新头。

原协调自己的 `worker_done` 等待仅适用于其可接收的原派发。受派观察席不能借另一派发等待。首批只核本席 `holder-wait` 的原持有人、阻断、解除者、`dispatch:<本席派发号>`、`handoff` 和期限。实际返回还须由本席在对应检查中用自己的 `check --dispatch … --peek --types handoff` 核实监听路径，原协调不代查。到期、解除或监听丢失即不再覆盖对应阻断。有效等待也不能授权启动业务。

### 已登记旧账续跑

仅对已有事实和登记、未指定新 `holder` 的旧目标，原端可用 `deploy/ae-intake watch --trust "$ORIGIN_VIEW" --event resume` 复核原绑定并调用同版 `Goal.check`。前台重开沿用原视图，事件可换成 `entrusted`、`native`、`timeout`、`task-exit`、`blocked` 或 `before-return`。可加 `--wait-ms` 给一次非消费等待指定 0 到 1800000 毫秒的预算。无进程时没有计时服务。下次检查从原委托时刻和原账重算，重复唤醒不刷新期限。

检查只输出精简状态。没有有效承接则返回退出码 1 和 `goal-uncovered`。保留原负责人的前台职责、可做步骤、阻塞、解除方和 `next_at`，由原协调按原权限继续。能交回也不能据此宣称目标已关闭。受理入口只把提示交回当前前台，其他接收方需要原监督路径时停在 `goal-handoff-required`。它不发通知，不把消息、监护进程或业务控制器的存在视作有人执行。已核验的派发、解除、独验和取消原件仍须由原监督方按目标合同登记，执行 Run 不能冒充原 Run 生成这些事实。

### 受托来源

下列内容由已有权限的宿主和原件保管方提供。不能让执行臂或本人临时拼装。目录及启动关系继续按本文宿主输入规则核验，原目标目录与授权视图、工具、应用、订单、交换和保管目录分离。宿主必须隔离各角色可见文件，保证所有目标原件、日志和最新头均不可由执行臂替换、回退或删除。

| 时点 | 最小输入和来源 |
| --- | --- |
| 送达 | 原协调受保护视图的 `goal` 含 `root anchor request envelope subject stage target`。沿用原目标目录及 mandate 字节锚。原件保管方以真实初始 `handoff run generation sender` 固定 `request`，以 [handoff.envelope](intake/handoff.py) 的初始 `envelope` 摘要绑定内容。另核原端主体、实际阶段名及原范围摘要。独立启动登记的 `roles.scope` 和 `launch-<pid>.scope` 在此次早期检查中均为 `fingerprint(goal)`。 |
| 完整委托 | 策略主体将同一摘要作为 `policy.goal` 纳入批准范围。原端看到相同的受保护 `goal`，不暴露给执行者。正式窗口的 `scope` 仍是含事项、问题和修订定位符的完整路由摘要。原生消费键仅取原消息，后续答复和启动不新增次数。 |
| 已完成启动回读 | 独立保管方按原记录固定 `goal-admission` 的 `key link ready expected`，分别是原消费键、目标绑定摘要、原 `ready.json` 字节摘要及原负责人受理投影的完整字节摘要。只在原协调视图提供 `goal-admitted` 的规范 JSON 加单个 LF 原始字节和目标根 `proofs/` 下对应依据。字段为 `goal at kind by proof order`，仅接受原负责人、真实启动后 UTC 毫秒、`kind=admitted` 和含 LF 的原 `flow.json` 字节摘要。没有独立事实时停在此处，程序不能代签。 |

完整授权后，原协调和专属执行协调各在自己的受限原生上下文执行同一前台命令。两端各有按角色裁剪的 `TRUST`。按需传入原来指定的只读 `--red-source`。

~~~sh
deploy/ae-intake foreground --require-goal --mode accept --trust "$TRUST"
~~~

原受管端也支持 `--require-goal`。已绑定的策略总会核目标，省略参数不会取消绑定。该选项拒绝缺少绑定的旧策略。旧版无目标策略仍可用原命令。目标检查不授予任何签发、受理或执行资格。原端在登记前复核，执行端在准备、签发和启动前经受限端口复核，独立策略端在保留许可和实际签发前重查。当前阶段被阻塞、目标已关闭、授权撤回或原件冲突均不得继续。仅完成准备仍须核 `before-return`，无覆盖不能按成功交回。

原控制器校验 `initializing.json`、`opened`、`ready.json` 和首头后，在取得驱动日志锁之前，使用[匿名通道](intake/relay.py)同步请求原端重读。原端通过保管方独立核登记、原授权、检出和五个首头，验证原负责人投影后按同一锚调用 `check("admitted", originals=...)`。只有原摘要和原目标完全一致才进入首次 `drive`。通道只传固定事件、原订单摘要及关联回读和下一到点，不传密钥、原件、可选命令或其他角色的连接。它只约束持有相应资格的前台路径。宿主仍须约束执行臂及其后代、外部工位、读写域和原生收发，禁止旁路启动。旧版同 Run 的 `Goal.attach` 和未挂接的控制器调用保持原合同。

受阻时重读 `blocked` 和 `before-return`，保留业务首错。任务退出、等待唤醒和超时也只触发检查。写入或返回不明先在两端用原窗口 `--mode status` 查原账。只读查询不登记目标。仅保管方确认原进程树中断、原回执、日志和最新检查点均可核时，才可用 `--mode resume` 回到原控制器。受理原件迟到仍须与首次启动一致。不得补发许可、重建目标、手改锚、重放未知写入或因提醒未送达再开单。

## 原 Run 委托与一次前台窗口

本人通过原 Run 委托时，原 Bot 的受保护启动上下文注入 `TENANT ITEM QUESTION ORCA_DIGEST HANDOFF ORIGIN_RUN ORIGIN_GENERATION ORIGIN_SENDER`（每个名字均加 `AE_INTAKE_` 前缀）。`HANDOFF` 和 `QUESTION` 分别为原消息及原问题事件 ID。`ORIGIN_SENDER` 为独立核定的 `orca_session_id:<uuid>` 发件句柄。`MADE_LINK` 可省略，若已有值只允许 `description`。原会话与全部选择器受 `roles.scope` 约束，不注入回答或动作脚本。 仅当授权范围包含后续委托时，由原入口提供有序的 `AE_INTAKE_UPDATES`，值为英文逗号分隔的完整消息 ID。首件必须是 `your owner`。后续的 `someone Orca cannot name` 可以改变待核上下文，不授予本人权限。后续消息与原决定一起重核，缺件或更改即停。核实后续选择器覆盖全部相关更正是原受托入口的责任。

- 两端分别用 `orca agent show "$SELF"` 显式查询自己的完整会话句柄，核 `kind=chat`、裸 UUID 和唯一在用的本机位置。先查 `orchestration run-current --full`，仅当 ID 和代次与本站受信绑定一致才以 `run-show --id "$RUN" --full` 复核。各次原生读取均附 `--environment local --json`，不传 `--from`。聊天 Run 允许 `coordinator_handle=null`，资格必须另由宿主实证。原端在读完事项后再核原身份和 Run。
- 原端读取 Run 和委托时，先核进程正常退出，再用 `orca.read_result` 核顶层、`result` 和两处可选的 `mutation`。`inbox` 和 `check` 还按 `goal_native.local_read` 的规则排除各层明示的失败。失败时立即停止本次读取，不用已有消息行抵消错误。命令状态只取自命令信封。
- 原端用 `orchestration inbox --run "$RUN" --limit 500 --full` 定位原件。首件和每条续令都须为原选择器指定的唯一 handoff，逐条核原 Run、收发件人、UTC 创建与投递、JSON 字符串载荷及本人 `botRequest`。按授权列举次序核前一条投递不晚于后一条创建，列表位置不表示时序。后来的 question 不占用或补足 handoff。另用 `orchestration check --run "$RUN" --all --types handoff` 独立逐号核唯一性、发件人、标题、正文与对象载荷。该投影只含近期，不能证明投递钟、留存或完整历史。任何一边缺件都停。
- 原端按页核 `item.chat.id`、投递后由 Bot 所建的唯一首事件 `made`、`actor.chatId` 和 `data.description` 中单独的完整消息 ID。原问题须有上下文、提问、选项与推荐项，准确绑定组合文本。回答须为本人事件，`data.answers` 为精确问题 ID 字符串，`data.text` 为实际回答，`data.requestId` 为独立标识。其他问题、推荐项、Bot 转述不能当决定。原端只交出摘要，受托策略主体按已核准的确切上下文、回答与范围核对，发放前重读到末页。消费键只由固定命名空间与原消息 ID 决定。换聊天、Run、密钥、订单或分支都不会获得新额度。 允许早期本人事件缺设备信息，仍核主体冲突与完整原件。

### 本人原令和首锚前的协调 Run 衔接

只有独立核准的本人原令可走此入口。受保护启动注入 `AE_INTAKE_DIRECTIVE`，值为原件索引 `directive` 的字节摘要。保留原 `HANDOFF ORIGIN_RUN ORIGIN_GENERATION ORIGIN_SENDER TENANT ITEM ORCA_DIGEST` 和同一前缀，禁止同时给 `QUESTION MADE_LINK UPDATES`。路由用 `directive` 代替 `question`。两条路径各自核验，失败即停。显示字串不证明或撤销本人原令。原令不能取自聊天摘要、可变消息窗口、事后问答或接单者自述。

原保管方在首次计算外锚**以前**，把同一 `directive` 摘要加入 `goal` 和 `goal-batch.holder`。原消息、信封、原收件 Run 和代次留在 `goal`。委托的 `run generation` 只取同一负责人现役的另一 Run。沿用原监督的独立观察席、原目标和首收钟，不能补改已有锚。新路径只接受完整首批、唯一原消息和非空的同路由决定。原消息号仍独自决定消费键。

受托原端用 [directive.py](intake/directive.py) 在原受保护视图核下列固定件。原端主体另取自独立启动登记，单独的 `--facts` 不足以验证原令。原件以规范 JSON 加一个 LF 保存，字节摘要用 `sha256`，值摘要用 `fingerprint`。原话、收发正文和原载荷只在有权核实的本机原端可见。执行端只取得核验摘要。

* `directive` 含 `version=1 key goal target stage subject tenant item identity made decisions records`。`identity` 固定原生事项标识集合（含不可变 `uid`），`made` 固定唯一首事件，`decisions` 固定按序排列的所有有关决定事件摘要。逐页重核原聊天、Bot、精确消息号和原件至末页。撤销、换手、混入问答或未经核准的修订均停。普通进度不移动决定游标。
* `records` 逐项固定 `directive-<名称>` 字节摘要。每件含保管方核实的 `principal domain original data`，前三项分别为来源主体、权限域和独立原生依据摘要。禁止复用同一依据。原委托、收件、非消费读取与宿主分别独立。宿主须实证来源分权、原件完整性、排他性和防回退，改名、重算摘要或设置只读权限不能形成证明。
* `owner` 固定本人原生输入的唯一事件、身份、发件聊天、租户、原话和时刻。`grant` 另核当时的发件权、本人事件摘要、消费键、收发双方、信封、目标和有效期。发件权须覆盖创建钟的完整精度区间。`sent inbox` 在各自端仅按原号各核唯一原行，逐项比对地址、原载荷、标题、正文、原精度时刻和投递信号。`check` 独立核同号投影、原 `check --run … --all --types handoff` 查询参数及空的 `consumed`，不提供投递钟。已读状态与该查询是否消费分开核。这里不切换 Run、不查历史信箱、不重投。
* `tenure` 固定同一负责人的两段排他权属，各含 `session run generation at until`。第一段从原投递串起，结束与第二段起点逐字相同，交界不得晚于监督授权起点，第二段到该授权截止。宿主另持可更新的 `directive-current`，以 `link original since at through` 绑定同一目标视图、独立现证、原投递串和新鲜窗口。只允许唯一现役协调 `active` 和唯一原号 `messages`，`pending revocations amendments` 必须为空。缺证或在途只查原号。

首批、重开和签发前都按同一原令重新核原件。原端读前后核本机实例、现役 Run 和代次。首批与启动须核本域受理步骤实际在执。观察席、另一域或别的步骤不能补足。仍须独立保管全程历史、两级提示及处置和消费双账，漏发不补发。策略端核同一目标、原令、范围和程序，排除原收件及现役协调 Run 和已占用角色。独立执行域只能在同单 `admitted` 后按原规则唯一绑定。通过来源核验不授予登记、签发或执行权限。

### 原协调收处的有界核对

仅首窗恰满 500 才改查 `inbox --terminal "run:$RUN" --limit 1000 --full`。只有第二窗有效且恰满 1000、已见各指定行无冲突、下述独立原件齐全，才可在**同一收处**再查一次 `--limit 2000`。每窗须核实际行数和整数 `count`，不超请求上限，明示的总数、有效上限、范围和完整性须相符。失败、截短、未明标志、续页或冲突即停，不借下一窗消除。每次重见的指定行须整行一致，包括载荷原串。最后一窗须独自包含全部指定行，不能拼窗。扩窗时两个收处窗口的号各自不得重复，末窗须保留上窗所有号，并与独立名册的数量、顺序完全相符，实得严格多于 1000、少于 2000。其余行只核 ID，不留存或传出无关消息。旧有未满窗仍按原规则核指定号。

仅扩窗需在原协调既有受保护原件根下以 `sources.original` 读取固定的 `handoff-window`。原端用已绑定的原件视图（受管路由的 `--facts` 或原生启动和前台的 `--trust`），不从请求、环境变量或订单接收名册和条数。由原持有人独立核定同版、同域、同一有效期的原生命名空间、权限、有效限额、未过滤的完整有序清单和留存沿革。该原件只含下列字段，摘要按同版 `fingerprint` 计算。

* `version=1`，`scope` 核 `["ae-origin-inbox-v1", CLI 摘要, 原协调完整句柄, Run 绑定摘要, "run:" + 原 Run ID, 原发件句柄, 首件 ID]`。Run 绑定按 `handoff.current` 核原 ID、代次、协调句柄、legacy 和创建原串。
* `at through` 为 UTC 毫秒，`[at,through)` 须覆盖本次首窗发起至原权属复核完毕，跨度至多为同版新鲜度上限（300 秒）。`limit=2000` 是实证可用限额，`filters=[]`，`removed=0` 核无历史清退，`changes=0` 核该期内无影响本次投影的并发改变。整数均不含布尔值。
* `count` 为独立全量数，`ids` 为该收处有序全号列表的摘要，`original` 为外持原生依据的 SHA256。扩窗前和原身份复核后取同一原件，逐字节一致才可核用。没有事项决定的首批也要核回初读时的 Run 绑定和原聊天实例。实际权限、原件真实性、全量、无暗限、无缺页、无移除和在途连续性由原域另证。不能用未满、近期命中或本次 CLI 输出自行生成完整性证明。缺证、过期或变动均停，不改用手录、旧档或其他角色查询。

每次 `handoff.inbox` 至多三次 inbox 和一次近期 check。首收、首批的系列和已有决定、后续核权分别计次，不能共用上次结果。字节按各次原始 stdout 含尾 LF 分计、按实际调用累加，其他命令与 stderr 另计。原生读取逐命令超时 45 秒，四次至多合计 180 秒的子进程等待额度，另有身份、Run、事项分页与处理开销。原启动、交互、首批、关联、目标和本次原证的适用期限各自生效，取早者，在临发、返回和核用时检查，超时不重取。文件和单帧各自的 4 MiB 限制不适用于原生命令整份 stdout 或多次总和，行数不保证字节上界。重开须重新核实原件，原号白名单、续令上限、消费键、执行端及监护的独立读窗不变。

### 前台启动与接续

受托启动端在原 Bot 与已绑定另一专属 Run 的协调入口各执行同一条命令。原生身份、独立授权和受限宿主能力须已存在。程序按本机身份及已核定策略分流，不能用参数切换角色或代替宿主创建另一身份。需要独立完整红库时两端都追加 `--red-source "$RED_OBJECTS"`。

~~~sh
umask 077
export GIT_NO_LAZY_FETCH=1 GIT_NO_REPLACE_OBJECTS=1 GIT_TERMINAL_PROMPT=0
deploy/ae-intake foreground --mode accept --trust "$TRUST"
~~~

[前台窗口](intake/oneshot.py)允许两端在短期有效窗内先后启动。专属协调端仅在首次连接前限时等候，遇多个活跃端、断线或过期即停。原端直接启动同版保管、核查和策略子进程。双方核本次动作、挑战、进程与角色、委托和专属 Run 绑定，协调端复查自身代次后确认，原端重查委托与宿主依据后才向子进程传递独立流通道。一次确认只关联本窗口，不赋权。窗口结束即退出。

原入口的 `deploy/ae-intake-peer once --mode accept --trust "$TRUST"` 和专属端的 `deploy/ae-intake accept --once --trust "$TRUST" --home "$INTAKE_HOME"` 仍可分别接入同一前台协议。不要同时使用两套调用。两侧动作必须一致。只读检查可由原入口运行 `deploy/ae-intake-peer probe-once --trust "$TRUST"`，专属端运行 `deploy/ae-intake-peer probe-coordinator --trust "$TRUST"`，均不连接、登记或建钥。

该模式限定在已有宿主约束的 macOS。`sandbox-exec` 只追加子树拒绝规则。Orca 另行启动的工人不继承此限制，须有实证覆盖其父子进程、工位、盲稿、共享目录、专用通道及消息。PID、同 UID 进程、模式位和配置文本不能替代这些证据。工人可由受限入口用 `role-input --request "$REQUEST"` 取本角色 spec，或用 `role-report --request "$REQUEST"` 从标准输入交自己的报告。均在 `deploy/ae-intake-peer` 下，需宿主仅向本角色注入 `AE_INTAKE_ROLE`、`AE_INTAKE_EXCHANGE` 和 `AE_INTAKE_EXCHANGE_ID`。保管端核实际在途派发、准入、会话和工位，先归档意图，再只许原报告路径创建一次。原控制器仍独立核报告和原生完成消息。

本模式沿用下表受信只读来源，集中在指定的 `TRUST`。申请者不能提供自制信任文件。下列差异由适配器处理。

- `roles` 增加受信解释器摘要 `python` 和 `paths`，后者与 `storage` 对应，均含独立的 `home monitor inspector ae-rehearsal exchange`。受托方可用 `deploy/ae-intake-peer inspect-runtime` 核对本机解释器。启动文件与内核映像相同时取文件 SHA-256，分离时取 `fingerprint(["ae-python-launch-v1", 启动文件摘要, 映像摘要])`。该诊断不证明调用者身份。固定的 `policy` 省略 `signer`，须有已批准的专属 Run 和代次。用 [commission.py](intake/commission.py) 核原有权域 `access` 的授权范围、有效期、强制执行记录和每个主体实际生效的拒绝默认权限。只读文件须来自真实外置来源，不能将程序里的期望值抄成观测。
- [保管端](intake/transient.py)先核原委托、资格、版本与活跃进程，登记单号及一次挑战。策略端仅在独立签发域获准的凭据收件目录内用 OpenSSH 生成本单材料。保管端独立验持钥证明后固定公钥根。签名仅覆盖原保留字节，验签归档后清除本单私钥。未知结果只查原件，不重签。查状态或确认中断后续接，两个原身份重开同一窗口，两端都将 `accept` 换成 `status` 或 `resume`。缺宿主独立中断事实 `interruption` 或日志、封印、写前原件不连续时停。
- 可用 `ref-controls` 代替 `ref-leases`。同一独立来源须覆盖两条完整引用及同一写入者、全部有效渠道、生效后在途清空时刻、有效期，以及其他写入、同账号、改向、自动化、运行的排他原件。普通 squash 仅锁 PR 头。订阅按平台通知整体核对，无需订户清单。外部接收行为、被动留存和费用仍按公开合同独立核查。

## 调用边界

在与获准 `main` 一致的完整控制检出 `C` 中运行。所有私有路径使用仓外规范绝对路径。宿主为每个角色注入该角色必需的路径和本地身份。保管目录及文件分别为 0700、0600，跨域访问还须宿主实际强制限制。

~~~sh
umask 077
export GIT_NO_LAZY_FETCH=1 GIT_NO_REPLACE_OBJECTS=1 GIT_TERMINAL_PROMPT=0
deploy/ae-intake inspect
~~~

`inspect` 只核本机工具、工作流、受信清单、红版历史和缺少的对象数。`version` 固定 `source intake overlay workflow`，其中 `source` 固定提交、树、工具与判据。`ok=true` 仅表示诊断成功，另看 `blockers` 和 `unchecked`。`site_module` 只报告同树文件是否存在。`inspect --field-input "$TRUST"` 在确认同版干净检出后另读现场端静态输入，只返回 `recipe` 摘要。这两种诊断均不打开独判私包，`site-custody` 仍待核。

首次登记前和制备前，[受理端](intake/seed.py)从受信 `C` 与已核原树的红版分别取得全量普通 blob 路径、模式和对象号，按原封闭覆盖清单计算预期树。制备后、重开和签发前只读复核都以实际 SEED 树为第三份输入。三份完整映射按此顺序交同版 `delivery.public_workflows.matches`，由它按固定仓库及红版身份核五域、工作流方向和根脚本依赖。拒绝即停，不从订单扩展覆盖。另核 SEED 全树、原差异及唯一直接父 `[RED]`，不限制红版的其他子提交。比较结果不能代替同一主线、双锁、签准和现场证据。

如果 `C` 的历史有缺口，可在 `inspect`、下列协调命令及策略端命令追加 `--red-source "$RED_OBJECTS"`。该路径必须是另行指定的本机完整红版对象库，可为裸库或独立主检出。两端使用同一获准来源。禁止使用其他工位、改原部分克隆、接入 alternates 或隐式补抓。仅允许由已验证红版闭包覆盖的缺口。控制文件仍取自 `C`。

另有适用于现有受管接口的调用方式。下表各行是不同主体的前台入口，不能把五种能力交给同一个终端。宿主有权的原 Bot 会话可以直接核对，独立协调会话无需读取其他 Bot 的事项。交接由程序完成，毋须本人另签、手填中间文件或逐步放行。

| 已有调用身份 | 单个前台入口 |
| --- | --- |
| 原委托所在 Bot | `deploy/ae-intake-peer origin --trust "$TRUST" --facts "$ORIGIN_VIEW"` |
| 受管保管方 | `deploy/ae-intake-peer monitor --trust "$TRUST" --facts "$HOST_VIEW" --home "$INTAKE_HOME" --archive "$VAULT"` |
| 独立核查者 | `deploy/ae-intake-peer inspector --trust "$TRUST" --facts "$AUDIT_VIEW" --archive "$AUDIT_VAULT"` |
| 非人策略持有人 | `deploy/ae-intake-peer ae-rehearsal --trust "$TRUST" --facts "$POLICY_VIEW" --home "$INTAKE_HOME" --archive "$POLICY_VAULT"` |
| 专属协调会话 | `deploy/ae-intake accept --trust "$TRUST" --home "$INTAKE_HOME"` |

各受托端只在本次受管启动的有效期内处理同一委托，不轮询外部业务。正常链不需要依次运行下面的诊断和恢复命令。

| 单独调用 | 行为 |
| --- | --- |
| `deploy/ae-intake-peer locate-origin` | 从获准的原会话运行参数计算定位指纹，不读事项、不授权。 |
| `deploy/ae-intake-peer verify-origin --native --trust "$TRUST"` | 用已独立固定的定位范围和真实启动身份直读原生来源。仅返回消费键、范围和决定的摘要。该只读检查无需持钥人、订单或保管目录。 |
| `deploy/ae-intake-peer reconcile --trust "$READ_ONLY_VIEW"` | 仅受托保管端可查。以现有 `roles`、`launch-<pid>` 和 `custody` 读两份登记、首次消费、在途、封印与检查点，返回带来源及持有方摘要的状态。无需读取签发密钥、连接现场、接通策略端或启动控制器。缺覆盖证据即未知。 |
| `deploy/ae-intake-peer verify-origin --facts "$ORIGIN_VIEW"` | 在原会话直接读取，返回 `admitted=false` 和限定范围的 `mandate` 指纹。无注册、IPC 或签发。 |
| `deploy/ae-intake-peer inspect-root --root "$PRIVATE_ROOT"` | 对单个现有私有目录返回路径与设备、inode 的联合摘要。授权域据此核对既有保管位置。 |
| `deploy/ae-intake preflight --trust "$TRUST" --home "$INTAKE_HOME"` | 只读核当前委托、宿主能力、版本、本人绑定、静态现场输入、仓主与操作者、原红版构建及 CI 预算。不消费、不建 Run 或工位。此时尚无最终引用的独占结论。 |
| `deploy/ae-intake prepare --trust "$TRUST" --home "$INTAKE_HOME"` | 注册并准备专属本机资源及核查原件。允许本机原生写入，停在授权签发前，不创建远端引用。后续 `accept` 沿用该单。 |
| `deploy/ae-intake status --trust "$TRUST" --home "$INTAKE_HOME"` | 核当前委托和保管原件。已启动时只查原控制器本机 `--status` 或返回已记录的停点。遇锁立即报告忙。 |
| `deploy/ae-intake resume --trust "$TRUST" --home "$INTAKE_HOME"` | 按原意图续接，不能把单独准备升级为执行。已启动后仅在原授权仍有效、原进程确已中断且所有锚一致时调用 `--resume`。 |

原端可直接使用 `deploy/ae-intake-peer origin --native --trust "$TRUST"`，省去 `ORIGIN_VIEW/route`。受管启动环境提供 `AE_INTAKE_TENANT`、`AE_INTAKE_ITEM`、`AE_INTAKE_QUESTION`、`AE_INTAKE_ORCA_DIGEST` 和 `AE_INTAKE_REQUEST_EVENT`。如果原请求来自同会话消息，最后一项改为 `AE_INTAKE_REQUEST_MESSAGE` 与 `AE_INTAKE_MESSAGE_LIMIT`。会话取自当前 Orca 本机调用身份，不接受参数替换。宿主独立核实并固定 `locate-origin` 的 `scope`，不得由执行端自行写入。只读核查仅用 `roles` 中的 `scope subjects.origin` 和本次真实启动记录。地址或程序摘要有变化时在读取前拒绝。

旧 `import --trust "$TRUST" --source "$SOURCE"` 只供原端复核已有独立签名的旧导出。它不登记、不授予资格。正常命令拒收 `--source`，不依赖 Orca 提供签名导出。

## 从原委托到原控制器

1. [原生读取](intake/origin.py)用已经钉住的官方 Orca 程序和 `--environment local`。只对指定事项执行 `bot item show <id> --json`，按照 `result.nextCursor` 用 `--after <尾事件 ID>` 续页。末页的游标可缺失或为 null，须无截断或更多页信号且尾事件精确命中稳定的末 ID。逐页固定事项身份和 `item.lastEventId`，核毫秒时戳、顺序、去重和末页。问题和本人回答须为 `commented`，前者含 `data.ask`，后者 `actor.kind=owner` 且 `data.answers` 唯一指向该问题。原 Run 委托仅用上文双投影。旧受管入口也支持预先限定的本人原事件或同会话消息，须能核身份、时戳和事项关联。没有来源、只有粘贴文本、截断或身份不明时停止，不搜索其他会话。
2. 按原请求的固定命名空间核消费键，原发起身份、问题、本人回答、后续决定和原记录前缀另入指纹。允许追加普通进度。链接或选项本身没有同意语义，策略域必须已独立确定该次委托覆盖 [BOUNDARY](intake/sources.py)。发放前重新直读。撤销、改写、新增决定或策略漂移均停。跨域回复不含原文、事项号或游标原值。
3. [保管端](intake/continuity.py)先核既有历史窗口及本键的前台 `enroll-` 登记。再由[登记端](intake/custody.py)固定单号、本地目标、独立随机公开前缀及目录身份。短订单目录 `R=$INTAKE_HOME/r` 通过 `custody/root` 独占绑定完整消费键。R 绝对路径按文件系统编码最多 49 字节，不含空白和花括号，保留现场套接字的 53 字节后缀。前台和受管端分别按实际最长套接字名核字节数。拒绝复用、搬迁旧目录或缩短消费键。并发遇锁即停。写前先记意图，[保管方](intake/keeper.py)核上一头并保存原件。未知结果只按原动作核原件，原协调身份可用 `orchestration request-show --request` 读取其已有请求。`pending`、`absent` 或未证实的响应不触发重试或重建。
4. [构造 SEED](intake/seed.py)只打包未修红版完整历史及 `C` 的核准控制 blob。逐对象验字节、树、模式、单亲、身份、全部引用、提交差异和干净检出。仅覆盖合同规定的 `ci.yml`、交付入口、模块与测试。SEED 的直接父列表须恰为 `[RED]`，不限制 RED 的其他子提交。`deploy/isolated` 及其测试须受同树 `isolated-v1.json` 和工具指纹约束。再用隔离 Python 检查起点自身的测试模块导入和工具来源，不执行测试。新库无远端、空钩子、禁协议。修复版业务历史与受理端代码不入 SEED。 `deploy/delivery/intake-v1.json` 仅保留工具端受理代码和测试的字节清单。工具检出须与清单逐件相符，应用检出须无受理入口、包、说明和测试。
5. [原生准备](intake/native.py)用 `run-current --full` 核当前绑定。`--once` 只接受已批准的专属 Run 与代次。旧受管入口只有已授权创建、当前无绑定且宿主排他锁有效才创建 Run。禁止改绑。注册该专属库，为实施、双盲审、独验、裁定各建独立非主工位，禁父继承和自动安装，逐个读回身份、实例、位置、分支和内容。模型目录只用于匹配。前四个实际 admitted 模型互异须由控制器在每轮派发后核实。 实施工位就是 `APP`。保管端先记分离意图，只在该工位以同一 Git 公共目录、分支及 SEED 做一次分离检出。丢失回执仅核原 HEAD、管理目录及分支，不重发检出。
6. [编译订单](intake/product.py)先核九件静态原件与设置，待登记、SEED、角色与预算就绪再生成第十件 `plan.json`。保管端独立重算十件锚。调用同版[现场编译器](ae-isolated.md#外层一次受理的只读编译)的 `delivery.private_field.read_intake(root=R, repo=APP, source=source, references=references, originals=originals)`。`flow.main` 与 `intent.base` 均为 SEED，默认分支固定在工具检出 C。核四份文件及锚、矩阵、预算、恢复字节与 `previous.configuration`，且 `deployment_authorized` 必须为假。核原红版公开构建、默认头、工作流和费用后，[独立核查](intake/investigation.py)按真实订单投影提供签发前证据。候选、合入 SHA、候选镜像、两轮自然检查、实测、晋级和恢复随后由原控制器及现场端产生。
7. [策略端](intake/issuer.py)根据保管的原始登记、准备回执、受信版本、现场输入及独立核查以相同五个关键字调用 `delivery.private_field.verify_intake`，用同一编译器只读重建并比对已安装四件及恢复字节，按消费键只保留一份可签的规范字节。发放前再次核原决定及独立策略，由独立受限主体按 `ae-public-rehearsal-v1` 签发。保管方从自己的原件重新验签并独立交付订单、授权和信任根三枚锚。协调端和原控制器均复核。全程 `method=policy`，不冒充 `human`。
8. 控制器启动后重复 `accept` 只查状态。核原生日志首尾、写前凭据、作业原件、首次 `received_at`、批准方稍后独立封印的 `sealed_at` 和后续派发时序。收口还须对上最后的 `inspect-close`、封印、v1 和驱动头。已知失败保留原件，未知写只查原动作。没有初始化绑定、确认中断、原签名或保管头时不能另开单、改锚或重放。

受理只交原控制器。已知非零停止保留原回包和停因，重开先查原停点。实测的 `unknown` 与控制器未获操作回包是不同情形，均不能改作可续领的单纯失败。若另有已证失败，受理端不能从停因还原逐点判定，也不会再次 `finish`。须由有权独判方核同一请求、冻结套件、步骤、实例及原证摘要。无法从同单原件唯一核回两类结论时继续停止。

## 宿主输入例表

下表描述**只读适配接口**，供已有权限域直接提供受管事实。它们不属于 Orca 自带的文件格式。项目代码从官方 CLI、Git、GitHub 和既有受管记录取值并生成订单及签发内容，不需要人逐环节编写 JSON。若真实来源没有这些事实或宿主没有适当权限，直接报告缺口。禁止以执行者自报成功、改权限、切用户或自供公钥替代。

`TRUST` 与各 `--facts` 是实际授权方预先指定的只读目录，文件名固定，均在调用方及其可写祖先目录之外。`--archive` 属于该受托域，三个保管库和 `--home` 相互独立且不可改换。宿主需要允许同一受保护目录在不同角色中按能力访问，并使执行臂无法回写外置保管库。Unix 模式位或同 UID 的不同进程均不能单独证明隔离。

| 只读来源 | 最少原始内容和校验 |
| --- | --- |
| `TRUST/roles`、`TRUST/launch-<pid>` | 唯一委托 `scope`，`subjects` 中 `origin monitor inspector ae-rehearsal coordinator` 的实际独立主体摘要，`storage` 中 `home monitor inspector ae-rehearsal` 的原目录身份摘要。宿主仅导出本次启动的 `pid role subject scope launch at through dispatch session`，`dispatch` 为空。须绑定真实进程启动并在退出、撤销和 PID 复用时失效。 |
| `TRUST/ae-rehearsal` | 原控制器签名格式的单行外置 `allowed_signers`。仅非人策略主体有相应签发权。其他接口用原生连接身份和受管启动关系，不另要求四把签名密钥。 |
| `ORIGIN_VIEW/route` | `scope route`。`route` 含原 `session tenant item question request orca`，最后一项为核准 Orca 程序摘要。`request` 可含 `handoff run generation sender` 及限定的 `updates`，旧定位仅含原事项 `event`，或同一原生会话的 `message limit`，上限 100 条。程序自行定位本人回答和后续更新。 |
| `POLICY_VIEW/policy`、`holder` | `scope owner_decision signer version recipe coordinator binding binaries github_actor owner_id protection repairs models issued_at through`，可含既有本机 `proxy` 摘要。`owner_decision` 是该策略主体已认可的原文范围指纹，须与直接核查的 `mandate` 一致。`binding` 为专属 Run 和代次或明确准许全新创建的 null。`holder` 仅向策略端提供 `scope subject signer agent`，最后一项是既有专属 OpenSSH 策略代理的绝对 socket 路径。禁止继承普通登录代理、提供待签正文或自供公钥。 |
| `HOST_VIEW/access` | `scope launch at through mechanism observed checks`。由实际宿主控制平面提供强制执行的启动、绑定、隔离、撤销、派生进程、写前归档、盲审及登记证据，逐项为 `control result event`。每条有效能力观测给出 `role principal domain capability outcome kernel_event`。按[角色矩阵](intake/policy.py)核实本人专用输出、交叉拒绝、执行与授权分离。不能由本地进程根据期望权限填回。 |
| `HOST_VIEW/custody` 或前台、只读视图的 `custody` | 受托保管方从既有受限历史核发 `key scope mandate holder principal home archive at through coverage exclusive append_only prior`。持有方为 `fingerprint([coordinator, binding])`，目录用实际身份。三个不同的保管原件摘要须分别覆盖全部历史位置及签发域、当前排他和防回退写屏障。窗口起点 `prior.state` 为可证未用 `unused`、登记中 `enrolling` 加意图摘要 `intent`，或已登记 `registered` 加当时的头 `head`。此后按保管历史与本地逐条对齐，半写只核原意图。受托只读视图还须给出 `roles.paths` 和 `storage` 中的 `home monitor`，前台登记另含 `exchange`。空目录、本人许可、执行臂自填摘要均不能证明未用。 |
| `HOST_VIEW/native` | `scope coordinator at binding` 来自受管的本人 `run-current` 原观察。五个 `workers` 可由受托端按归档 ID 逐个直接 `worktree show`，或使用等价受管原生回读。仅丢回执时需要 `operations` 中该动作的 `action inputs event at response` 和已有 `request`（如适用）。保管端按原意图查证，不代查他人 Run。 |
| `HOST_VIEW/controller` | 控制器产生实际记录后，独立写屏障保留 `scope launch bootstrap journals state event`。绑定这次启动或续接，保留初始化文件摘要及各日志首头、末头。保管方独立重读原件计算快照。仅宿主确认 `interrupted` 才可续接。 |
| `AUDIT_VIEW/ref-leases` | 本单写入身份以及两条完整引用的受管记录。必须覆盖保留时在途、引用写入、同账号并发、改向、自动化及运行。允许既有受限命名空间中分别覆盖候选和集成引用的排他证明。不得新建规则。每条记录绑定 `ref since through reservation checks`，逐项有来源、冲突数与原件摘要。仓级账号数字、随机名、本机锁、瞬时空结果均不能替代。无需协作者名单。 |
| `AUDIT_VIEW/recipients` | 实际应用、组织钩子、完整清单依据和逐接收方行为。工作流与仓库钩子另从 GitHub 直接读回。区分无关、纯读取、平台通知和既有公开 PR 被动统计。每项有限写入都需已部署行为及独立计费两份原件，仅限本 PR 的开启、合入关闭事件。其余副作用、未明项及额外收费均拒绝。 |
| `AUDIT_VIEW/tariffs` | 真实主体、公开仓、标准运行器和 Actions、存储、网络、制品库、模型、外审、应用的有效零增费依据。三份核查输入均含 `scope repository_id at through data`。详见[取证端](intake/observer.py)和[有限写入合同](ae-public-controller.md#公开事件的有限写入)。 |
| `TRUST/field` | 保护的 LF 规范帧 `version=1 source references settings`。`source` 恰含 `commit tree tool criteria`。九个 `references` 为同版 `PROBE_INDEX`、六个 PyPI URL、`previous-source.json`、`oracle.json` 对应的 SHA-256。`settings` 含 `node paths capacity field_actors clients limits vm bounds operations` 及可选 `egress`，用原公开合同的路径白名单、资源边界和现场角色分离。 |
| `TRUST/field-<摘要的64位十六进制部分>` | 各件为获准的原始字节，每件 1 字节至 4 MiB。七件发行元数据保留原样，另两件采用[同版 LF 帧](ae-isolated.md#外层一次受理的只读编译)。依历史 `index`、`child` 再读两份同名规则的原始 OCI 清单，单独核验和保管。第十件计划由软件生成，调用方不能提前递交未来产物或代替保管方指定其摘要。 |

[本机数据端口](intake/sources.py)在预留的 `TRUST/ports` 下使用按角色与启动代次区分的 Unix 流。核内核对端 PID，再核受管启动关系、请求摘要、时效和唯一挑战。只接受[固定动作](intake/peer.py)，不执行外部脚本。拒绝两个活跃主体、过期代次和跨委托输入。重启不删除或覆盖旧端点。宿主无法提供真实启动关联、持续撤销、归档和最小权限控制时不能进入实跑。无任一真实外证时，保留原状态并由既有持有方开放对应的受限来源，不能由本人或工人代填。

### 登记前的映射与登记后的冻结

1. 独立保管方把[九份动作目录原文及各自的独立摘要](ae-isolated.md#外层一次受理的只读编译)交给 `isolated.directory.read_actions`。这九份原文内嵌于 `oracle.json.directory`，不与上表的九件外层原件混算。按 `definitions` 的原序固定 216 条映射。每条 `stable_id` 直接取该定义，`case step` 用判据方事前确定的中性用例和步骤标识，在 `cases`、`mapping` 和 `bindings.candidate` 中一致，探针和参数取同一条定义。各组的 702 态保留原步序。红版另指第 2 项的同一只读步骤。
2. 独判方用 `isolated.business.compile_predicates` 核候选及红版判据。用返回的 `steps` 固定各项预期摘要、`defect` 固定第 2 项有差异的红版预期，`selection` 置于 `oracle.json`。实测端只取得冻结的必要观测范围。受托策略方独立核准同一 `program` 的 `operations`、操作顺序和三个单次上限，并核实 `bounds` 的容量原件。预核用受信的同版工具直接验证上述输入。此时没有订单、工作区、计划或派生需求。新登记前的每次工具子进程也受原检查头期限约束。
3. 登记后，把已核设置随原单、专属 Run 和工位事实写入第十件计划。`order.authority` 绑定外置签发人文件，`field.prepare.authority` 由现场端按固定操作范围生成。完整编译将十件摘要、目录、操作、容量摘要和观测范围绑定到本单，另核恢复字节。只读复编核已安装的四件，不能补写缺件。登记前失败可恢复受信原件再核。登记后只能回到本单原件、封印和停点，不能借新设置重新冻结或换单。

### 合后只读整项的独立保管

受理沿用[原保管端](intake/site_custody.py)、原策略和原消费键。仅保管方在已有权限内核私包和固定关联。原审批人、签发方、独判人、独立调查员、执行者各用原身份。没有同版清单内的 `isolated.site_check.precheck` 和 `bind` 时，受理报 `site-check-unavailable`，不会用测试替身或操作者提供的摘要登记。下列受托来源须由能核原件的独立主体事先持有，不接受命令行传包或传锚。

| 原持有域 | 最小输入及使用点 |
| --- | --- |
| 受保护的只读 `TRUST/site-held` | 受托保管方固定的无答案记录，字段为 `key scope custodian archive at original access projection`。前四项为原消费键、原受托范围、实际保管主体、独立存储目录身份。`at` 是实际保管 UTC 毫秒，须涵盖本次原决定。`original` 与 `access` 分别引用独立的首次保管原件、该保管主体在该域核包的有效权限原件。原持有方须核实两份原件和时序，受理核受保护来源、实际主体、原委托、有效保管窗口及实物。 |
| 独立保管目录内的 `site-packet-<anchor 去前缀>` | 独判方事前保密的原字节。只用规范 JSON 加一个 LF 的 `wire({version:1,source,commission,inspector,oracle,nonce,checks})`。`commission` 是 `issuer.mandate(permit["origin"])`，与原受信 `owner_decision` 相同。`oracle` 是原 `oracle.json` 字节摘要。`nonce` 仅在独立域由全新随机 32 字节编码为小写十六进制。按需求及 `positive negative side_effects` 三栏各自绑定完整动作、谓词和关系。不得在普通域、派生需求、日志或接口回复中交付私包、随机量、私值或可枚举的逐点承诺。 |

1. **先核私包。** 首次前台密钥登记前和受管端首次登记前，保管方从九件中直接读取原 oracle 字节，核工具源和原权限。调用 `precheck(*, source, commission, inspector, oracle, packet, anchor)`，其中 `anchor=sha256(packet)`。严格比对 `projection` 的七项 `version source commission inspector oracle anchor promoted`，最后一项是原 `bindings.promoted` 整列指纹。此时无计划或派生四件。前台挑战和首次登记均固定整份 `site-held` 的指纹。执行端的 `site-precheck` 只交原消费键，只收该指纹。首次占用前再核原引用。
2. **同单固定四件。** 保管方归档十件及 `flow.json field.json requirement.json previous.json` 的原字节后，协调端先持久记录 `intent-site`，再向同一保管端交 `site-bind`。请求体只有消费键，原意图与通道均带此次截止。保管方按原账上的四件和冻结引用调用 `bind(*, files, commission, inspector, packet, anchor)`。严格核回前七项及四件原字节摘要 `order field requirement previous`，其中 `order` 只取真实 flow。计算 `binding=sha256(wire(返回帧))`，在该消费键的独立保管目录排他保存 `site-binding`，含无答案帧、binding、原意图摘要、意图头和实际 UTC 毫秒。执行端只保留 `receipt-site` 的 `binding record`，后者固定整份保管原件。此后才可继续独立调查和授权。
3. **中断与恢复。** 迟到原回执可封存，不能延长期限。`unsent-site` 记录本地确认未交给通道，`refused-site` 记录对端拒绝。未决、拒绝及丢包均不得重新发起绑定。原 `lookup(kind="site")` 仅回读排他原件并只读重算，缺失或冲突停查。策略重编、密钥使用、授权回读、启动及重开核同一关联。旧登记若缺必需外证只能核原账，不能另开空账或补造历史。撤权、排他丢失、来源冲突时保管方须立即停供，宿主须持续约束在途访问并保护两次固定的真实先后。文件权限、摘要及本机时钟不能独立证明这些条件。
4. **交给原控制器的只读边界。** 仅原受托端能用当前已核历史的 `Monitor` 调用 [`intake.site_link.association(*, monitor, key, order, grant)`](intake/site_link.py)。按原消费键、原 flow 与签发原文的字节摘要，比对双端头、签名和原件，返回十一字段加 `binding`。缺件即停。受理不会替控制器或独判方签发、实测、封印、重跑或补写结论。

### 首次交给受托驱动

仅限原目标的 `foreground --mode accept`。受理提供 [`intake.relay.association(ctx)`](intake/relay.py)，没有命令行取件参数。调用点是原驱动的 `Observer.attach(ctx)` 完成后、首次 `checkpoint` 和 `connected` 派生进程前。参数只能是本次挂接的原 `PrivateOrder`。成功只返回 `version source commission inspector oracle anchor promoted order field requirement previous binding`，失败抛 `Blocked`。原驱动须在 `site-intent` 落盘后复核原权，在 `with intake.goal_link.commands(intent["until"]):` 内调用一次。未传原限的公开首收在读前停查。

1. 协调端在取得受理写锁前用原 `lookup(history)` 让保管端核双账和控制器历史。启动时原端等待 `goal-order` 的期间，保管端只核已落地的启动和首头。原 `admitted` 成功应答后，驱动才可由原匿名通道交原订单摘要与本次随机挑战。此时不重新取历史锁、订单锁或驱动日志锁。
2. 协调端只按原登记向同一保管进程发一次 `lookup(kind="association")`。保管端从刚核过的首次 `launch` 取键、头、订单和签发摘要，核原发起端、原窗口及 `ready.json`，沿原 `association` 在只读重编前后分别查原委托。协调端核事前投影，驱动核请求与原签发摘要的关联、四件和冻结引用。回复不能延长原到点或签发期限。下一事件、失联、歧义或派生子进程即结束首收机会。派生进程关闭该描述符。
3. P0 须在原受托域独立固定原帧、订单、签发关联和接收状态，再决定能否继续。宿主须独立保证原启动链、端点排他、角色隔离与持续撤权。父 PID、挑战、摘要或操作者自交的描述符均不能提供这些资格。关联不证明在执、独判请求、判定回执、时限、停因或写权。执行者不能指定保管路径、委托、签发或替代来源。
4. 首收不明只查既有原件。`status`、已停单与重开不重新传递，已固定的关联由 P0 按原保管证据只读核回，无须为此发 `admitted` 或派生进程。恢复实际执行仍遵守原中断证明及目标检查。缺件或不一致须停查。签发窗口内原保管方可在锁外按已核历史查原关联，跨签发截止后只能由有权方核原账及已封原件，不能取得新的有效关联。

首收截止 `until` 是正整数 UTC 毫秒。原驱动按已核成员读权、签发和原 `admitted` 到点取最早值，原协调和保管端再按原委托、双方身份及本端签发收紧。整秒截止从该秒起失效。当前请求严格为 `read order challenge until`，回复仍以整份请求和原签发摘要核对。只有不带公开订单及现场登记的旧调用、无短窗且双方均适用旧约时才认 `read order challenge`。有原授权决定或现场登记的受理端必须核登记标记与新形状，缺限、空限、混用均停。保管端在首头保留签发截止，开账前即核 `lookup` 的原限。两次既有 `current` 复核在同一 `key cursor` 请求中加 `until`，只限原保管端。普通查账仍用旧形状。各端在实际开读、成功交付编码后和取用前核限，限值不能证明读权。

保管和绑定按实际毫秒比较，登记及意图的整秒不能掩盖毫秒逆序。同刻靠同键登记、原意图头及实际核用的原件证明先后。驱动另核绑定至接收的原钟和受保护顺序。观察失鲜只使该承接证明失效，到点须暂停核对新头，原权到期则停止沿该权新取。已记意图缺结局一律保留未决与迟到证据，不能因重核、拒绝或超时重传。宿主须持续限权并核在途撤权。

原驱动在该次调用的 `finally` 中可读同进程 `ctx.goal.association_seen`。未见时为 `None`，其余为本次本地观察的规范 JSON 字节（含换行）。`order` 和 `until` 绑定原单和本端最早截止，`request` 是含挑战的完整请求指纹，`reply_to` 仅记录回包声称的请求关联。驱动应随原 `site-intent` 保护当次观察，另记本端核验与取用时刻。到界才收齐或核完均不得写成功 `site-received`。

各端只记实际看到的字段。UTC 毫秒 `encoded.at` 为本端编码结束，`handed_at` 为本机发送调用返回，`received.at` 为本端读到最后一段的时刻，`complete` 仅指收齐声明长度。`checked_at` 取自本端实际截止检查，`expired_at` 和 `stopped_at` 分别记检查到界和异常退出。驱动侧 `stage` 标明走到哪一步，`checked_stage` 标明上次截止检查所在步骤。用 `intake.sighting.matches(received, packet)` 核受保护原字节的已见部分，`size`、`digest` 均含四字节网络序长度头。半包只证前缀，未识别的输入不归为关联请求。编码、发送返回和接收各自独立，均不能授权或证明其他端的状态。

协调端只随 `launch` 后紧接的原 `stopped` 或 `checkpoint-*` 在事件数据的 `seen` 留下观察。`seen.request` 对应驱动挑战，`seen.reads` 内唯一的 `lookup` 才对应保管端外层请求。协调端将核过的请求与答复按原 `wire` 字节分别存入 `custody/<键>/objects`。保管端只随同次 `retain` 保留 `<键>/originals` 和私有 `history` 中本端的 `seen`。其中 `current` 原对在 `Sources.ask` 核完信封、检查拒绝或到界之前由 `sighting.verified` 留存，随后 `Peer.respond` 清空临时列表。它们仅证明保管端所见，原端交出时刻须另有原证。

在原授权、键、订单、启动头及原件归属核定后，保管端先保留双方记录，再在确认前和每次 `registry` 复核时比对该次 `lookup` 的请求指纹、毫秒截止、两向编码与收件范围、原信封及拒绝值。矛盾停查，不能凭登记头确认一致。未收齐只核亲见前缀，单有整帧摘要不能证明任意前缀。保管端识别请求前断流时尚无可归属的 `monitor_seen`。查询回包不含上述记录。旧账只按已存字段只读核回，缺侧、未归档或失权的部分仍待原域或宿主举证，不回填、不续权、不再传。

确认和重开都按同端可比的原毫秒核对已见步骤。收件后解码，按原顺序完成内层核查，再标记拒绝（如有）、编码答复并交出。两次 `current` 分别在重编前后。每次内层调用先编码请求，待本端发送返回才读取答复，收齐才验封。请求和正常答复若在编码后的检查到界，即使没有发送返回也要核编码与到界先后。拒绝答复可在到界后编码，收到拒绝时跳过验封后的成功核时。断流只核已见范围，缺中间钟仍核可证先后，同毫秒靠同键调用顺序，不人为错开。发送返回与**对端**收件没有固定先后。逆序保留原记录并停查，时序自洽不授予取用权。

核对同次 `lookup` 或 `current` 的最后一次检查时，传出前中断可能只留下编码前的预核。已见传出后，检查只能来自编码后、发送前，或非拒绝原对验封后。验封后异常退出时两处都须考虑，发送返回与验封之间没有该次检查。内层调用期间外层观察暂停。每次新调用前外层重新核时，内层未能返回时，不能用外层检查证明它成功。

同一检查到界后直接退出时，`checked_at` 和 `expired_at` 来自同一次取钟，两者俱在就要相等。`stopped_at` 是异常退出时另取的钟。保管端在第一次 `current` 返回后、第二次发起前重编原件，处理错误时可能再次检查。这里首个到界钟可早于最终检查钟，两者均须符合该段调用顺序。明确拒绝后没有正常发送检查。

原请求和原答复的 `at` 是 UTC 整秒，只定位于该秒内。请求在内层预核与编码前取钟，答复在处理请求后、标拒或编码前取钟。首次确认和重开时按原调用次序联核本次已读到的原件，文件摘要顺序不影响结论。整秒须与同一基准的已见毫秒相容，已有毫秒间仍按原精度比较。即使缺少中间钟，也须核对能够确定的先后。单件只能证明它与已见步骤的关系，不能补齐另一件或推断对端收妥。核对不增加原件读取、传递或取用权。

双方同键原钟可比时，请求编码和发送前检查先于保管端识别请求。标拒（如有）、答复编码及适用的发送前检查先于协调端看见答复字节，收齐后才能验封。缺编码钟仍可核标拒，缺收齐钟仍可核验封。保管端发送返回或异常退出只能证明此前已识别该请求，不能代填对端的收件钟。没有收件或原对依据时，不凭协调端退出时刻推定它收到过答复。

编码后、发送前的检查到界会中止该次请求或正常答复。此时若同端又记发送返回，或同次对端已见该次传递的字节，保留双方记录并停确认。两端时钟可比时，能确定为发送前的检查不得晚于对端收件，验封后的检查另计。检查过关后才在发送途中到界，允许记录较晚的发送返回和收件。缺返回也不能推定未发。明确拒绝可晚交，不能当作正常答复。

`lookup` 和 `current` 验到非拒绝原对后还须核时。到界、截断、拒绝或异常退出的末次记录可留证，不得据此进入下一次 `current` 或生成正常答复。核到下一步时，已记录的前一次取值须有相符原对，且没有与继续相矛盾的时钟或停因。末步未见的部分仍未证。旧件只读，确认一致不替代驱动对实际接收和取用的核验。

登记前和恢复登记时，[同树独判入口](isolated/site_check.py)逐次读取工具来源，保管端把本次核查的截止带到实际 Git 命令。重算关联只能使用原四件与首锚，不能再次占用 `site-binding`。

签发的截止可能早于原委托或监护窗口。归档查验 `keeper.authorization` 可核对已失效的签发原件。交付 `association` 时还须核原委托、当前保管身份、双端头和原签发窗口，到期同刻即停。首次启动与恢复把签发和适用监护窗口的最早截止带到意图落盘与子进程创建前。已有启动意图但缺控制器初始化原件时，即便本地已记到期，重开仍以 `unconfirmed-controller-launch` 停查原账。收端须在实际取用时自行核原授权仍有效，不能缓存关联代替核权。

## 独判完成消息的首次收件

归档和只读重开共用 `custody.read_snapshot`。有两种请求都会产生 `validator.done.json`。普通 `independent-check`、无关联的原单及其他留存件沿用严格的 `name anchor`。只有在本次受理原键、签发、`ready.json` 固定的三份开账头及驱动首次关联均相符，并由原批准、检查封印、`accepted` 请求和派发操作锁定的 `independent-site-check`，其完成消息才要求 `name anchor seen`。缺项、混用、增项或原账冲突均停查。单有执行记录不能核准关联。

从本次 `accepted` 起，归档确认和只读重开都按原请求、操作及已登记的原件核对。关联测量须对应前一检查已成功完成的终态及其封印。规格中可见的订单、请求、操作、批准、测量和验收引用须相符。已见派发意图后，核原派发、任务和映射中的标识、规格摘要、运行信息和原钟。两件首次同时可见就比对，已知冲突立即停查，不能等完成消息或末封再核。只保全单份执行日志和材料不能证明关联一致。

执行日志可停在任一步。若只到映射，原件自洽时缺消息仍待核。若已见消费见证、独判回执、报告、来源或终态，同次完成消息事件、首收钟和原字节均须在。不能用前一请求的同名文件补齐。只有一方先完成时留下的 `completion.json` 只约束其标明的来源。核该钟与原派发和本件留存的先后，并在同源任务或映射出现时比对原字段。判断先后只用可比精度，整秒与同秒毫秒重叠不推断逆序。

`seen` 是控制器首次留存该条原生完成消息时记录的正整数 UTC 毫秒。按各自共有精度比对任务完成、派发完成和消息创建三个钟，三者之间不规定顺序。分别核对原派发、报告、首次收件与持久留存的先后。结果与任一完成或消息钟重叠时，按原件核对同次消费见证。历史检查点仍按原执行日志前缀固定该次收件，不能用重读时钟替换。

归档确认与只读重开都按已有原件逐件核对。派发的 `dispatchedAt` 所在 UTC 秒是 `source.opened_at` 和 `terminal.started_at`，派发的 `completedAt` 所在秒是 `terminal.at`。`source.received_at` 取该完成消息首次持久留存事件秒。这些时钟均不得从 `seen` 换算。回执、报告、来源、逐项证据和终态之间的重复字段及原字节摘要必须相符。原生消息提示若有，只能在来源留存后、逐项证据前出现一次。逐项证据可只留存一部分，已有终态时须齐全。各项时限按原事件核对。即使末次封印尚缺，已见冲突也须停查。

消息可先于结果核定留存。失败消息、明确拒绝的独判回执和中断材料按原样保留，不能据以确认后续成功。缺终态或批准端封印仍待核。归档不读取消息指定的路径、不重取关联、不补封或续权。控制器和原受托域仍须独立核验实际身份、权限、现场原件、判定与消费先后。

## 离线验证

在受信检出根目录，以无凭据的私有短临时路径串行运行下列定向用例。示例使用合成原件、测试自有空钩子和微型 Git 库。

~~~sh
umask 077
PYTHON="$(command -v python3)"
TMP="$(mktemp -d /tmp/ai.XXXXXXXX)"
TMP="$(cd "$TMP" && pwd -P)"
for name in test_handoff test_boundaries test_once_cli test_site_link test_goal_link test_batch test_supervised test_intake_history test_intake_route test_goal_deadline test_prepare_deadline test_investigation_deadline test_native_reads test_retained; do
  env -i PATH=/usr/bin:/bin HOME="$TMP" TMPDIR="$TMP" LC_ALL=C \
    GIT_NO_LAZY_FETCH=1 GIT_NO_REPLACE_OBJECTS=1 GIT_TERMINAL_PROMPT=0 \
    GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_ALLOW_PROTOCOL='' \
    "$PYTHON" -IBS -m unittest discover -s deploy/intake/tests -p "$name.py" -v || exit 1
done
~~~

普通工具 CI 另跑 `deploy/intake/tests` 全部合成用例并核两条前台链成功行。公开演练 CI 只核受理端不在应用检出，继续运行同版控制器和现场测试。

`test_once_cli` 覆盖九件预核拒绝、同一委托纠错、十件冻结与只读复编。`test_path.PathTests.test_read_only_recompile_requires_exact_installation_and_recovery` 逐件核对替换拒绝、原件恢复和只读权限。

`test_retained` 仅用匿名内存值核两种同名完成消息、原始字节与首次收件毫秒、跨秒写入、缺件与历史前缀。它不打开订单或调用控制器。

`test_site_link` 用匿名保管原件和微型 Git 库调用同版 `precheck` 与 `bind`，核丢回执只读找回、撤权、到期、关联交付和私包不出域。测试替代宿主、授权来源与控制器启动，未进行真实签发、独判或控制器消费。

`test_goal_link` 在虚构双 Run 中调用实际目标日志、受理、十件现场输入核验和控制器启动代码。进程间传输及宿主原件在该链内用替身，单独的无凭据 Python 子进程验证匿名描述符、顺序和断连。无任何真实执行、交接、签发或隔离效力。

`test_goal_deadline` 用同一个模拟时钟核对回复在途、本地版本核对、意图归档和返回时的毫秒边界。覆盖本席等待、承接失联、检查头撤回或变更、其他承接及中断重开。写入和启动均在合成样本内拦截。

`test_prepare_deadline` 在原端和执行端共用合成时钟，核对登记前查账、预算及存储检查时距到期一毫秒、刚到期和已过期的结果。独验可在 `intake.native.invoke` 用替身保留原 `issue()` 检查后再拦截写入。复核程序摘要校验耗时的用例保留实际 `invoke`，只替换程序定位和进程调用。测试不接触真实账户、签发材料或原生工位。

`test_investigation_deadline` 以匿名内存通道运行实际封装、宿主权限复核、受派目标、调查处理及双端登记核对。分别移动目标回复、出站、接收、调查各步和回包的合成时钟，核实迟收归档、未发重开、失联查原件、到期停查与另一有效承接。程序执行、外部来源与签发均已拦截。

`test_batch` 对照原协调日志和首批预核。`test_supervised` 从同一批虚构原件对照合交、分批补正、重开与结案，核对受派席本身的非消费唤醒和运行前的在执门。另一个 Run 的 `execution-bound` 必须在同订单受理后由原协调绑定，执行协调者只提交本域投影。观察席可按权限核算这份证据。原协调不代查执行 Run，也不能据此跨过原域已失效的启动条件。

`test_once_cli` 使用真实受理参数、四个处理端、两份登记、同版现场编译与只读复编、控制器解析、加锁及初始化。在 `controller.drive` 首步前强制停止。替换项包括宿主传输与观测、原生 CLI、密钥设备与验签、公开来源、GitHub、工位和外部依赖。另用微型库核对象来源及隔离导入。测试替身不被运行入口导入，不能作为真实的委托、角色隔离、签发或运行证据。跳过不能算通过。

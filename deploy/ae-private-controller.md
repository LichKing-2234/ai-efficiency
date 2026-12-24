# 私有演练的事件控制器

本页的 `deploy/ae-delivery flow --controller` 只受理**一次性获准的私有新单**。[公开演练](ae-public-controller.md)另需显式模式、独立签名和专用范围。它在前台实际派发原生 Orca 工作、调用现场端、创建两条新分支、提交普通 PR 并按授权合入。合后在同一单内继续核对现场、恢复前版并收口。没有具体执行授权时不得启动。默认分支始终只读。常规 [flow](ae-flow.md) 的通道、人工审批、[v1](ae-delivery.md) 和生产发布门禁保持原样。

**依赖和可见范围**。只装入同一受信工具树内的[现场实现](ae-private-field.md)。先查五个工位的模型及努力等级目录，再核实模块、协议和能力。缺件时保留具体停因。测试替身没有 CLI 入口。软件合入、模型目录可见、离线检查和合成链测试都不能证明真实准入、无人值守交付或现场通过。

## 一次受理

独立持有人先核实版本、执行权限、隔离、保管和额度。使用受信 macOS 或 Linux 本机会话和独立的应用 Git 检出。沿用 [flow 建单](ae-flow.md#从无新制品的起点下单) 的 `D APP R`、规范 JSON、摘要、权限及原件保管方式。`R` 必须是两棵树外独占的规范绝对路径。仅使用脱敏原件和本机已有凭据路径，禁止复制令牌、账号或未脱敏账单。

1. 在 `requirement.json` 固定 `description` 和 `oracle`。后者精确含 `executor requirements cases`，取[业务套件](ae-assurance-v1.md#开发前和构建后)中的三个原字段，逐项给出有序正反例及每步预期。另备 `previous.json` 和[现场配置](ae-private-field.md) `field.json`。前版制品及配置由独立来源核定，当前运行事实必须在新环境实查。
2. `flow.json` 沿用原订单，加下表的 `control`，固定 `lane=private`、`before=null`、`intent.target.context=control.local.name`。`main` 是获准导入新集成分支的基线提交，另核私有仓现有默认分支。直接起点或[接续提交](ae-flow.md#仅允许-squash-的应用主线)仍由 `intent.base` 固定。基线工作流、工具和测试须与 `source` 指定的受信版本一致。`release` 只沿用原字段格式，本通道无发版动作。
3. 按下文用订单原始字节摘要 `FLOW_SHA` 绑定独立隔离原件和一次性 `grant.json`，从独立保管方取得文件字节摘要 `GRANT_SHA`。输入文件不能给自身背书。签发人身份、来源原件、费用、模型别名和访问隔离由独立持有人核实。控制器不认证签发人，输出保留 `issuer_authenticated=false`。
4. 在该单绑定的本机 Orca 协调会话内，核实当前运行及代次后首次调用一次。控制器自行取得起点观察并调用原 `start`。不要手工下第二单、推进 v1、补造收件时间或逐关喂入结果。

~~~sh
umask 077
export GIT_NO_LAZY_FETCH=1 GIT_NO_REPLACE_OBJECTS=1 GIT_TERMINAL_PROMPT=0
run_private_delivery() {
  "$D" flow --controller --order "$R/flow.json" --anchor "$FLOW_SHA" \
    --grant "$GRANT_SHA" --state "$R/state" --repo "$APP" "$@"
}
run_private_delivery
~~~

### 订单的 control

| 字段 | 固定值或来源 |
| --- | --- |
| `version` | 整数 1 |
| `repository_id owner_id github_actor` | GitHub 私有仓、所有者、实际操作账户的正整数 ID。仓库全名在 `scm`。 |
| `default` | 现有默认分支的 `ref` 短名和完整 `commit`。不得位于演练前缀下。 |
| `branch integration` | 同一全新前缀下的 `ae-private/<唯一标识>/candidate` 与 `ae-private/<唯一标识>/integration`。标识 8 至 63 位小写字母、数字或连字符，首位为字母或数字。均须从未使用。 |
| `protection` | `server` 或明确批准的 `private-policy`，见下文。 |
| `paths repairs` | 逐文件相对路径白名单，仅限 `frontend/`、`backend/`、`ae-cli/`、`docs/` 下普通应用文件。返修预算 0 至 2 次。 |
| `run generation coordinator` | 当前 `run_…`、其 `consumer_generation` 和绑定的 `orca_session_id:<UUID>`。 |
| `workers` | `implementation first second validator judge` 各含 `worktree instance agent model effort`。五个预先隔离的本机已有工位，分别固定真实工位 ID、实例 UUID、`codex` 或 `claude`、模型 ID 和努力等级。实施工位是 `APP`，其余工位共享同一 Git 对象库，独立检出。前四角色的模型必须两两不同。 |
| `binaries` | `orca git gh` 三个受信可执行文件的字节摘要。Orca 使用 `ORCA_CLI_COMMAND` 或 PATH，另两项使用 PATH。 |
| 可选 `proxy` | 默认直接传输。已有获准回环代理时固定 `AE_DELIVERY_HTTPS_PROXY` 的非凭据地址字节摘要，只接受 `http://127.0.0.1:<端口>`。不改变系统或 Git 配置。 |
| `requirement field` | 上述两个私有文件的原始字节摘要。 |
| `local capacity field_actors` | [现场合同](ae-private-field.md#动作)的专属环境及最低容量。`local` 精确为 `{"runtime":"colima","name":"ae-private-<唯一后缀>","volume":"<name>-data","network":"<name>-net","data":"synthetic"}`。后缀 8 至 40 位小写字母、数字或连字符，首位为字母或数字。按全部现场动作固定各自真实主体的身份摘要，写入人与核验人分离。读取含预期套件的 `inspect-artifact` 与实测的 `measure` 也须由不同主体执行。受理和重开都核对[同一份互斥表](delivery/private_order.py)。 |
| `budget` | 本单批准的 `workflow by_job max_microusd additional_microusd`，详见下文。 |

### 首次写入前的隔离依据

设 `S` 为下列字段组成的对象。`order` 取 `FLOW_SHA`，`target` 取 `intent.target`。其余按同名取订单或 `control` 的值。

~~~text
order scm repository_id owner_id github_actor default branch integration protection budget main source target local
~~~

独立核查者将 `S` 的全部字段平铺在 `isolation.json`，另加 `version=1 inspector checked_at expires_at originals`。`inspector` 为独立于签发人的身份摘要。`originals` 按 `idle applications billing` 固定三份脱敏核查原件的字节摘要，文件名为 `isolation-<类型>.json`。必须实际覆盖本单仓库、分支和计费主体。权限不足、仅有历史样例或未查清应用影响时不能签发。

每份核查原件精确含 `version=1 source="github.com" kind scope inspector at reference original data`。`kind` 取对应类型，`scope=fingerprint(S)`。`reference` 是保管方的来源查询编号，8 至 128 位字母、数字、连字符或下划线。`original` 是该次实际来源原件的字节摘要。三次引用及原件各自唯一。不跟随输入地址。查询时间不晚于核查时间，原件有效期须覆盖授权窗口且距取证不超过 24 小时。所有时间都是 UTC Unix 整秒。

| 类型 | data 的精确字段及核查 |
| --- | --- |
| `idle` | `default` 同本单，`active_writers active_runs` 均为空数组，`exclusive_actor` 是批准的 GitHub 操作者，独占截止 `through` 覆盖核查有效期。 |
| `applications` | `complete=true`，`events="all"`。仓级和组织级实际生效的 `effective_apps repository_hooks organization_hooks other_workflows` 均为空数组，分别排除额外应用、钩子和工作流。无法读取时不能记为空。 |
| `billing` | `owner_id period_start period_end runner included used reserved by_job price_microusd paid_overage extra_cost`。实际结算主体和周期必须覆盖取证至有效期结束。`runner="ubuntu-latest"`，`paid_overage=false extra_cost=0`。其余金额统一为整数微美元。 |

### 费用原件

[费用检查](delivery/billing.py)读取本单实际批准工作流 `approved-ci.yml`，`budget.workflow` 固定其字节摘要。写入前再核真实基线中的同一路径和工具树。`by_job` 必须逐个等于该文件中四项私有作业的超时上限。两轮最坏计算用量按 `2 × sum(by_job) × price_microusd` 计算，不得超过本单核准的 `max_microusd`，且该额度不得超过 `included - used - reserved`。`additional_microusd` 必须为零。别单预留、未出账用量和可能的并发消耗均需先扣除。不得用样例费率、净支出或旧跑时长替代现行费率和可用量。

`isolation-billing.json` 的 `original` 固定 `billing-original.json`。后者含 `scope owner_id inspector reference at through usage_rows sources`。前五项核对本次取证，`through` 覆盖有效期，`usage_rows` 固定用量行数。`sources` 按下表固定各文件的独立字节摘要。

| 来源 | 必需原件 |
| --- | --- |
| `usage` | `billing-usage.csv` 为当期实际[用量报告](https://docs.github.com/en/billing/reference/billing-reports)的脱敏列，顺序为 `date,product,sku,gross_amount`。按 UTC 日期 YYYY-MM-DD 验证完整覆盖，按美元原值逐行向上取整到微美元并合计核对 `used`。 |
| `allowance` | 该主体当期 `included_microusd`，核对 `included`。 |
| `rate` | 对应标准 Linux 托管运行器的 `runner price_microusd`，后者为每分钟微美元。 |
| `limits` | `effective_since paid_limit_microusd stop_usage storage_overage registry_overage`。核实整个结算周期已有零额外付费上限、强制停止、存储和制品库不产生超额费。单纯预算预警无效。 |
| `reservations` | 独立预留记录的 `order scope through amount_microusd other_microusd`。核对订单、范围、期限、本单上限和已扣除的其他预留 `reserved`。 |

除用量报告外，各来源为 `billing-<来源>.json`，含 `source kind reference owner_id period_start period_end at capture values`。取证方把同一来源的脱敏原始取值放在 `billing-<来源>.evidence`，含 `reference owner_id period_start period_end facts`。引用各自唯一，`capture` 绑定该文件的实际字节，`values` 必须与对应 `facts` 逐项一致。来源类型分别是 `github.com` 和独立预留账本 `reservation-ledger`。这些是本单的脱敏保管格式。签发人须逐件核实真实来源、完整计费范围、余额及[限额生效条件](https://docs.github.com/en/billing/concepts/budgets-and-alerts)。仅有自报数值、缺原件、无法证明免费余量或已有强制限额时不受理。控制器不代开账户权限，不改保护或计费设置。

### 策略和首次核查

`grant.json` 平铺同一 `S`，另含 `version=1 mode="private-rehearsal" method="policy" issuer decision="authorize" isolation issued_at expires_at actions rounds post_merge`。`issuer` 等于 `authority`，`isolation` 固定隔离索引文件字节摘要，`post_merge="same-digest-verify-restore-close"`。核准时间不得早于核查，截止不得晚于核查失效，最长 24 小时。`rounds` 预先给出 `repairs+1` 个不同的随机轮次摘要。`actions` 必须覆盖[现场动作](ae-private-field.md#动作)和以下动作。`resume-read` 可禁用，返修预算为零时可省略 `repair`。未列动作均禁止。

~~~text
implement repair freeze review-first review-second share-reviews independent-check adjudicate
seed-integration push-branch open-pr pr-ci integrate read-main main-ci independent-site-check
~~~

逐件核验原件并持续核字节。原生工位和现场能力检查通过后，先在 GitHub 只读核对私有性、仓库及所有者 ID、账户、默认分支实际提交、新前缀空闲与两条分支无历史 PR 或活动。用相同凭据处理器和传输路径执行只读 `ls-remote`。上传前重核。仅本机核实容量、空闲及隔离后才可创建本单新环境。每个动作由批准方按本单策略签发新的短期 `policy` 原件。未获得 `human` 签收，也不能代签常规人工订单。

## 执行与停止边界

1. [控制器](delivery/controller.py)独占订单目录，建立两条独立 AF_UNIX 通道和两个本机对端。核准方查实际调度尾、调用者、权限及时间。执行方按请求摘要 `K` 持久受理。`perform` 仅返回 `request approval actor operation at`。实际操作前另同步一次 `issued`，中断后只查原操作。核准方不接收拟签摘要，另行重取提供方事实，重建并封印同一次结果。任何一侧都不能接收输入命令、可执行模块、回调、文件回包或外接描述符。
2. 受理后退出单次 `flow`。前台控制器在调用外等待 Orca 的 `check --peek --wait`、现场端事件或已定位运行的 `gh run watch` 退出。后者每 45 秒读 GitHub，未索引时按 15 秒窗口重查。每次等待最多 300 秒，醒来后核对权威原件。无常驻服务或定时任务。通知和退出码都不能作为结论。单次 `flow` 仍限 1 至 900 秒，启动批准最多 300 秒。所有原生派发和共享须在前序批准方独立封印之后的 UTC 秒才能开始。逐一复核封印对应的请求与原终态摘要。核对真实任务创建时间与 `worker-show` 的 `dispatchedAt`，满足独立封印秒 < 写入意图秒 ≤ 任务创建秒 ≤ 派发秒 < 本次批准到期秒。收据 `started_at` 使用真实派发秒。重查保留初次时钟，越界或改动即停。收件按 Orca `completedAt`、分支创建时间、PR 创建或合入时间、最后作业完成时间及现场真实完成时间核对。300 秒窗口不能从首次发现或恢复时重算。
3. [Orca 端](delivery/orca.py)以固定参数在获准工位新派任务。按请求唯一标题和逐字任务内容核对 Run、代次、角色、任务、分派、工位实例、实际进程会话及完成消息。实施、两名初审和独验的四种实际模型必须两两不同。`worker-show` 的[结构化映射](ae-assurance-v1.md#独立双审)与 `worker_done` 中 `source=admitted` 的模型和努力等级须一致。返修另开实施会话，按本次尝试重新核人和模型。缺运行时证据、仅有代理名、自述、同一会话或代签的结果不能准入。
4. 每次实施只允许一个严格延续的本机提交。按预先核定的 `oracle` 和真实起点、候选及树生成 `reviews-<轮次去前缀>/suite.json`。两名初审只取得同一候选和冻结输入，分别保管原消息、报告和映射字节。两份均经批准方独立封印后才执行 `share-reviews`，写入共同轮次目录，最后以 `shared.json` 持久记录交接，用实际落盘时间核对 `shared_at`。有发现时在预算内交新会话返修，再冻结新候选和两份新初审，旧原件保留。
5. **访问边界**。分离工位、通道与文件路径只能限制正常交接顺序。0700/0600 只隔离其他系统用户，同 UID 进程仍可越过提示读取文件。持有人须独立保管授权及封印锚，约束原件访问，核实互盲条件。不能证明无提前披露时不得按互盲签收。控制器不声称物理隔离或同 UID 下的不可见性。
6. 现场端一次构建、独立验物、真实本机运行检查与有序实测后，独验按原件核每项正反例及副作用。另开裁定会话，只接受无未决问题的结果。经独立 `assure --application --private-colima` 核同单证据后才可写 GitHub。[本机入口](delivery/local_acceptance.py)不生成 Kubernetes 凭证，不能用于普通 v1 的合后发布门禁。
7. [GitHub 端](delivery/github.py)先从批准基线新建隔离集成分支，再新建候选分支。每次只向固定 HTTPS 仓做一次显式非强制新建推送，临时空仓中的固定 `pre-push` 核远端旧值为零。推候选前另查两端当前引用、完整活动、两种方向的全部历史 PR 和集成分支唯一已确认的创建原件。可见冲突立即停止，禁止先写再核。仅开同仓候选到集成分支的普通 PR，正文绑定请求标记、候选提交和树、基线、应用套件及工具四值。按本次编号、作者、仓库和引用核对原件。
8. 两轮均只接自然触发、首次运行的 `.github/workflows/ci.yml`，核仓库、操作者、事件、分支、时间和四个唯一托管作业 `backend ae-cli frontend deploy-static`。`AE checkout` 核实实际 HEAD、事件、PR 编号或零及前后提交。PR 必须是本单 [pull_request 合并测试提交](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)，双亲依次为基线和候选，树等于候选。合入前再核原运行及保护。只允许按候选 SHA 调用[普通 squash 合入](https://docs.github.com/en/rest/pulls/pulls?apiVersion=2022-11-28#merge-a-pull-request)。`read-main` 读回真实**隔离集成分支**，核合入者、活动、请求标记、单亲基线及候选树。`main-ci` 必须来自这个精确提交的自然 `push`，另取新运行、检查套件和四个成功作业。创建分支、重跑、红灯、缺项或错树均不能替代。
9. `server` 要求集成分支已有严格的服务端保护，四项均来自 GitHub Actions，管理员同样受限，禁止强推和删除。`private-policy` 仅用于经独占核查、未启用服务端分支保护的全新私有分支。两者不自动互退。仓库不得启用合后自动删分支。GitHub 合入 API 的 `sha` 固定 PR 头，不能原子比较基线。历史读取和写入之间也可能出现新竞争。无法独占或发现竞争即停，保留已发生操作。
10. [合后现场动作](ae-private-field.md#合后授权和恢复)继续使用原单和同一不可变摘要。晋级前重读真实集成头与 push 原作业。另开新的独验会话查现场，核恢复前版、专属资源收口及旧资源不变。全部通过才返回 `result=private-restored-and-closed`、候选与合入提交、分支摘要、保护方式、镜像及收据摘要。所有输出均为 `deployment_authorized=false`。

### 原生原件和封印时点

仅由已绑定专属 Run 的真实协调会话调用。`run-current --from` 要从该会话自身读到 `result.run.id` 与 `consumer_generation`。控制器对照 `task-list --full` 中的任务代次、任务正文和派发，按 `worker-show --full` 核实名义角色、进程、端点、工位和实际准入。`check --peek --wait` 只唤醒，完成原件取自 `inbox --terminal run:<本单 Run> --full --json` 中唯一匹配的消息，保留原始字节。若工人只有自身派发，`run-current` 可能返回空。不得代协调会话查询、切换身份或改设置。

| 原件 | 时点及含义 |
| --- | --- |
| `worker-show` 和 `worker_done` | `dispatchedAt` 是真实派发，`completedAt` 是真实完成，分别进入终态的 `started_at` 和 `at`。任务完成、消息、报告、准入运行时和派发映射须互相一致。 |
| 执行端 `native/jobs/<K 去前缀>/source.json` | `received_at` 取本次 `角色.done.json` 首次持久收件事件的秒。任务先完成、邮件或报告稍后可读时，保留首次已见的时钟和字节。这里没有 `sealed_at`。 |
| 批准端 `native/authority` 的 `sealed` 事件 | 另行查原生来源并逐字比对终态后，记录实际封印秒 `at`。该事件绑定 `request anchor`，工人动作另含 `source`。其中 `sealed_at` 必须等于本事件秒。除将首次收件时刻替换为实际封印时刻外，任务、分派、会话、报告路径、打开时间和各原件锚都必须与执行端一致。 |
| 冻结、共用目录和评审索引 | `freeze`、`shared.json` 及 `index.json` 只采用批准端封印后的 `source`。终态摘要始终按原始执行端字节计算，不回写原件。重开日志按相同摘要和时间重建，丢失封印回包不能重签或改时。 |

满足 `opened_at ≤ 报告 at ≤ completedAt ≤ received_at ≤ sealed_at`。首次收件与独立封印可在同一秒，后继派发和共享必须严格晚于前序独立封印秒。控制器的 UTC 整秒、收件窗口和原有 v1 双审规则同时生效。

## 原地恢复

独立留存授权和订单锚、`controller head start v1_head` 及私有原目录。`initializing.json` 绑定本单、批准、检出和目录，`ready.json` 在首次受理前固定各目录身份与日志首头。只有同一批准下、未受理任何操作的初始化前缀可由 `--resume` 补齐。已运行目录缺失、损坏、半行、回退或身份变化时不重建。除 `state/{flow,stops,v1}` 外，`native/{driver,authority,executor}` 分别保存调度检查点、批准与封印、受理与执行链。`native/jobs/<K 去前缀>` 保存逐请求原件。单机日志不能证明同一保管人没有整体改写，仍需外置锚。

~~~sh
run_private_delivery --status
run_private_delivery --resume
~~~

`--status` 同样要求订单排他锁。输入核验通过后，若原进程在执行或等待且仍持锁，立即返回 `flow-busy`。原进程退出、锁已释放且初始化完成后才可只读回放，不推进日志、补件或查询外部服务。只有初始化前缀时返回 `missing-flow-state`。原进程中断后才在同一工位、协调会话、版本和有效授权内恢复。可附 `--head "$FLOW_HEAD"` 精确比对。

- 已有确定完成时刻、佐证索引暂缺时，仅按相同 `K` 重查。以 2、4、8、16 秒后每次至多 30 秒等待，不能超过原完成时刻加 300 秒或本单授权期限。任务与派发状态先后完成、完成消息或报告暂缺、已创建 PR 的关联列表暂缺及下述 CI 原件迟到都适用。先固定已见原件，补齐后仍须核对完整版本、全部作业、真实完成时间和原始字节。
- 已确认合入时在等待活动前保留 `merge.json` 的 PR 编号、ID、真实合入时间、操作者和提交。有 API 响应时还须与其提交一致。活动为空或仅见已核定的创建记录时，可在上述窗口等同一合入活动。须满足 `merged_at ≤ pr_merge.timestamp ≤ 读取时刻`，允许异秒。合入收件和首次独立封印最迟为 `merged_at + 300` 秒。活动时间、首次发现和重启都不延长窗口或授权。真实集成头、单亲、树、消息、完整创建与合入历史必须一致。额外活动、漂移、在已见原件上换 ID 或换时钟均停。后续读回须与原活动字节一致。
- 结果未明的写入只有原操作查询权。一般读失败或未确认效果短时只读重试最多三次，通道故障可重连。未取得原证据绝不重发、续签或另开请求。失败、冲突、并发、过期、超时断帧和 v1 不确定命令均停在原单。遇到账户鉴权或配额错误立即停止读取。恢复不接收人工结果，不更换角色、仓库或目标。

### 合入、读回和推送的时钟

自然 `push` 由合入触发。控制器依次执行 `integrate → read-main → main-ci`，三个请求各有自己的批准、受理和写入意图。`accepted.at` 记受理，`issued` 记首次发出意图。下面的完成时点决定执行端首次记入 `terminal`、批准端完成独立重读并首次 `sealed`、flow 首次记入 `received` 的上界。

| 动作 | 完成依据及截止 |
| --- | --- |
| `integrate` | GitHub 已合入 PR 的 `merged_at`。合入活动可以异秒，最迟在 `merged_at + 300` 秒收齐并核验。 |
| `read-main` 首次就有完整历史 | 按本次读回首次核完合入 PR、真实引用、单亲、树和原活动的 `main-activity.json` 留存事件秒。`ref.json.at` 固定为该秒，重开不重算。首次读回可以晚于合入半小时以上，收件上界为这次完成后 300 秒。 |
| `read-main` 任一端已等过合入活动 | 空列表或只有原创建活动时，该端在首次等候前持久记一条 `activity-wait`。绑定请求、操作 ID、批准摘要、原合入收据摘要和 `until = merged_at + 300`。执行端和批准端各写各的日志。即使下一次列表完整，仍取此上界和本次读回窗口的较早者。 |
| `pr-ci` 与 `main-ci` | 各自绑定独立运行，最终按该次最后一个作业的 `completed_at + 300` 核验。观察可能在实际完成后才启动，按下文保留运行和作业的原时钟。 |

每次动作的短期批准只约束受理和启动。已按时启动的长动作可以在该批准到期后完成。执行端首次登记 `terminal`、批准端首次 `sealed`、flow 首次 `received`，各自的实际日志事件秒 `T` 都须满足原订单 `issued_at ≤ T < expires_at` 和本动作收件上界。完成后第 300 秒可收齐，第 301 秒不可。若第 300 秒恰是订单到期秒，订单已经失效。

两次建分支、开 PR 和合入共用这一时序。执行端先准备命令和传输、核对程序，再在写命令入口复核本次批准和写前条件，持久记录唯一的 `issued`。回执的 `started_at` 取这个本地启动事件秒。写意图落盘后、调用子进程前再次核准，若已到短许可截止秒 `P` 则停止，不能发出写命令。仅有意图无法证明平台已收到请求。中断后只查同一请求的原件，不再发写命令。

完成秒分别取分支创建活动的 `timestamp`、PR 的 `created_at` 和已合入 PR 的 `merged_at`。例如在 `P−4` 启动的 squash 可在 `M = P` 或 `M = P+1` 完成。须核对原 PR、两条引用、操作者、单亲同树和完整活动，三次首次记账各自满足 `started_at ≤ M ≤ T ≤ M+300` 且 `T < E`，其中 `E` 为原订单截止秒。仅有写回包不足以确认合入。已有回包须与读回提交相同，若在途读回跨过截止，保留已核实的合入事实，不能以此补记逾期终态、封印或收件。

flow 在日志确定事件秒后、写入前同时核对这些条件和封印先后。原封印回包丢失时可在有效期内取回同一封印。封印时有效但收件时已过窗，保留已见的 `seen`、原件和封印，不追加 `received` 或后继请求。等待、中断、重开和活动索引刷新均不延期。

同一调度头在 `state/stops` 已记下 `stale-flow-receipt` 或 `expired-private-grant` 时，控制器重开直接返回该拒绝，不再打开通道或追加停点。回拨时钟也不能改判。已合法入账的记录按原事件秒回放，不重签。新请求和本机命令仍须在原订单有效期内启动。

在同一截止秒，先查到完整原件可以核验，仍缺原件且已无下一次等候时间则以 `stale-flow-receipt` 停止。执行端在 `blocked` 中保留首次决定。批准端在独立复查时和收到待补回包后安排下一次等候前，均在原批准和终态下核对剩余时间，耗尽时记 `refused`，保留执行终态。每轮等候还受策略截止、尚未使用的写入许可和本次等待累计睡眠上限约束。时钟停滞也不能无限续读。拒绝落盘后即使同一秒补齐、丢失回包或重启也不再查询或签收。尚有时间且没有确定拒绝的中断，仍可按原时钟查原件。

### 同一请求的停止与恢复

两种原生控制器共用[调度和独立批准](delivery/controller.py)与[执行日志](delivery/operations.py)。在同一订单、授权、目录和版本下，`K` 是完整动作请求的摘要。受理记录把 `K`、批准原件及其摘要和操作 ID 绑在一起。已认定的拒绝在本端持锁时先写日志，再向调用方返回。事件的 `at` 是该端首次记下拒绝的 UTC 整秒，不代替派发、提供方完成、收件或独立封印时间。

| 停点 | 原件与重开行为 |
| --- | --- |
| 首次核准或重读同一批准 | 先核订单和当前 flow 请求。批准端在 `native/authority` 记 `refused`，含 `phase=authorize`、`request`、`reason`、`approval` 和 `operation`。未发批准时后两项为空，复核已发批准时保留其原摘要。丢了批准回包只可取原有效批准，过期不重签。未核实归属的输入不能替订单写拒绝。 |
| 受理后、写入前、等待事件或写后读取 | 执行端在 `native/executor` 记 `blocked`，含 `request`、`operation` 和原因码 `value`。写前被拒时不得再取得执行资格。已受理而未发出意图的动作，重入时先核原许可，过期不再进执行端查询。已存在的 `issued.json`、合入事实、运行身份与时钟全部保留。监听遇拒也停，不转查详情。 |
| 受理后驱动换轮或恢复时发现订单已到期 | 驱动持有原单锁，先核身份、授权、调度头和已有停点。若本轮开始秒已达 `expires_at`，驱动从两端原件核对最近一次受理与批准，在 `native/driver` 写入 `stop` 后才返回 `expired-private-grant`。事件保留首次拒绝秒、各日志头 `tips` 和原受理记录 `last_accepted`。该记录标明订单停在哪里，执行终态、已有封印和合法收件保持原样。 |
| 首次独立复核终态 | 批准端记同一格式的 `refused`，`phase=seal` 并绑定原批准摘要、请求和操作 ID。执行终态可从本地原样读回，不增发 `sealed`，不记 flow 的 `received`。已成功封印后仅丢回包时，按原摘要和事件秒核对已有封印。 |
| 未知写、干净中断、短时缺项 | 写意图一经持久化，缺回包只查原件，须另有可核成功依据才能入账。未确认效果、断连或可辨的临时读错本身不产生确定拒绝。仍受原批准、完成时钟和下述读取规则限制。已得明确拒绝或无效原件（含坏 JSON、版本冲突）后，即使稍后可读也不能改判。 |

重开时先核日志连续性和各端停点。驱动自己的到期停点须与原受理、原批准、截止秒和日志头一致。尚无受理记录、授权不符或调度头不符的调用不能为原单写入该停点。拒绝已持久化而回包或后续调度记录丢失时，仍按原拒绝停，不连接动作通道、不补写成功或重复停止记录。`--status` 只显示原 flow 停留位置，`pending` 不代表可以继续。半写、断链、日志头冲突不自动修补。进程若在拒绝落盘前彻底退出，日志不能证明当时已看到哪条响应，已有写意图仍不允许重放。

不得通过更换授权文件、改时钟、删除拒绝或另造请求解锁本单。需要处置时，由授权方在单外先核实已有影响和未明写入。新工作须独立核准并另行受理，不能用新批准给旧动作补签或重发。普通 flow 和既有 v1 的恢复规则不变。

### GitHub 读取失败

执行端和批准方共用[进程结果检查](delivery/native_process.py)。失败时核对退出码、标准错误和标准输出，超时也检查已经收到的拒绝信息。`gh` 退出码 4、HTTP 401、403、407 和明确的认证、权限或授权范围不足均返回 `github-auth`。HTTP 429 或明确的限流说明优先返回 `github-quota`，包括伴随 403 的限流。两类错误当场停止，不等待、不重连、不改用其他接口补读、不续签。响应原文不进拒绝回包和控制器日志。

`gh api` 读取（含固定的保护规则查询）仅在无输出超时或能确认单一短时故障时按暂不可读处理。进程自行报错须退出 1。HTTP 404、500、502、503、504 须是完整且唯一的可识别诊断。API 如同时输出错误 JSON，只接受与该状态相符的 `message` 或 `status`，可带 GitHub 文档链接 `documentation_url`。同一行、跨行或分处两路输出都要一起核对。证书错误、取消、损坏的正文、重复或冲突诊断以及未知内容均停止，即使伴有临时状态码。未收到 HTTP 状态时只接受标准输出为空且标准错误仅有一条可识别的连接重置、连接超时、I/O 超时或 TLS 握手超时诊断。启动程序失败也不等同于原件迟到。

| 入口 | 缺件和拒绝的边界 |
| --- | --- |
| 身份、保护、活动、PR、引用及提交查询 | 先检查拒绝。已确认合入后，成功读到空活动或只有核定的创建记录才按上述活动窗口等待。写回执丢失只核原请求。 |
| 自然运行列表、详情、作业和 `gh run watch` | 已确认完成后，索引迟到和上述短时读取故障均按下节等待。执行端和批准方只读同一请求、同一运行 ID 的原件。监听进程明确拒绝时不继续读取运行详情。 |
| 红版构建和作业日志、Git 传输 | 拒绝优先于摘要比对、事件唤醒和普通传输重试。成功日志中的 HTTP 示例只作日志内容。 |

`gh run watch <运行 ID> --repo <仓库> --interval 45 --compact --exit-status=false` 使用无颜色的非交互管道。红灯和绿灯都能退出 0。仅在干净退出后重取已固定 ID 的详情。详情为红灯、重试、版本不符就停，成功还须重读列表、详情、四个作业及实际检出，并经独立批准方重核。监听输出和退出码均不能生成成功凭据。

仅执行端调用[监听命令](https://cli.github.com/manual/gh_run_watch)。批准方独立重读 API 原件，两端对干净成功的 API 正文和作业日志按各自内容合同核查。`gh 2.107.0` 在[构造并输出紧凑帧](https://github.com/cli/cli/blob/402901daf95f1035868ff9b3ca73ed4e5a9c9e5c/pkg/cmd/run/watch/watch.go#L181-L232)时把[注释正文原样放在级别符号与位置行之间](https://github.com/cli/cli/blob/402901daf95f1035868ff9b3ca73ed4e5a9c9e5c/pkg/cmd/run/shared/presentation.go#L92-L101)。[命令错误通常写到标准错误](https://github.com/cli/cli/blob/402901daf95f1035868ff9b3ca73ed4e5a9c9e5c/internal/ghcmd/cmd.go#L202-L248)，但[缺少读取注释的权限](https://github.com/cli/cli/blob/402901daf95f1035868ff9b3ca73ed4e5a9c9e5c/pkg/cmd/run/watch/watch.go#L261-L302)也能在标准输出出现并伴随退出 0。更换受信二进制前应复核两路输出。

执行端先按本次运行 ID 核对显示结构。允许重复刷新，注释可以包含多行、空行和普通诊断用语，必须以本帧作业的位置行结束。分支名、作业名或警告提到认证、限流、证书或某项 HTTP 测试，不能仅凭关键词判为命令出错。缺位置、跨帧拼接、损坏或未知格式立即停止。

完整 Go 请求错误、可辨的请求错误前缀、独立拒绝或传输诊断、明确的 HTTP 错误行等在注释首行、续行或分隔处出现也要停止。注释可逐字引用这些文本，管道本身无法证明来源，故按歧义处理。此规则不推断 CLI 会把自身错误写入注释。即使另一路仅报告可重读的短时故障，也不能用后备成功覆盖歧义。两端仍按原请求留存首次停止和已有事实。

| 监听进程结果 | 控制器处理 |
| --- | --- |
| 退出 0，标准错误为空，标准输出为空、正常进度或本次运行的已完成提示 | 只唤醒同一运行的原件核查。 |
| 退出 1，只有上述单一可辨的短时读错 | 按原上限只读对账。临时 HTTP 诊断可伴正常进度。单一连接重置等传输诊断仍要求标准输出为空。 |
| 超时，已收内容为空或仅有正常进度 | 本次监听间隔结束，仍按原请求核对。若超时前已出现可辨短时故障，则消耗原重试次数。 |
| 明确拒绝、限流、退出 0 却有标准错误、退出 1 无诊断、未知或混杂错误 | 当场停止，不改查后备成功。首行或后行出现无前缀的完整 Go 请求错误也须核对，证书错误不能按握手超时处理。两路输出在进程超时时同样受检。 |

### 自然 CI 原件迟到

`pr-ci` 和 `main-ci` 分别绑定本单 PR 与合后集成提交。两轮不得复用运行、检查套件或作业 ID。执行端每次核对原仓、事件、分支、提交、操作者、工作流、首次尝试及触发时序。

1. 列表中唯一匹配的运行仍在排队或执行时，`run.json` 只固定运行身份。若列表先报成功完成，在读[同 ID 详情](https://docs.github.com/en/rest/actions/workflow-runs#get-a-workflow-run)前，把身份、`created_at run_started_at updated_at` 和完成结论一起固定在本请求的 `completed.json`。若先从详情核实完成（包括监听唤醒后的首次详情），在下一次读取前固定详情中的同一组字段。唤醒或丢失的详情回包不能补造完成事实。后续列表和详情均须与原件相符，任一单份记录均不能出具终态。
2. 已固定完成事实后，运行索引暂缺、同 ID 详情或[作业索引](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run)暂不可读、四项作业分批出现时，前台自动在原请求下等候并只读核对，不需人工 `--resume`。进程中断后重开仍从首次固定的 `updated_at` 起算最多 300 秒。作业齐全后，收件、独立重读和首次封印都须在最后一项实际 `completed_at` 后 300 秒内。合入或晋级前的复查还受未使用的本次写入许可约束。不得重派、补签或重置时间。
3. 一般读取错误不授予延长等待的权利。仅在上述完成事实和同一请求下，才可等待对应读取的暂时不可用。明确的鉴权、权限、配额错误、无效响应及未知 HTTP 错误立即停止。[私有资源的 404](https://docs.github.com/en/rest/using-the-rest-api/troubleshooting-the-rest-api#404-not-found-for-an-existing-resource)也可能源于权限，单凭它无法证明索引延迟。每轮重核身份，缺件始终不能通过。已完成状态撤回、运行或时间变化、重跑、红灯、作业冲突和越期均停止。

[控制器检查](test/test_delivery_controller.py)、[进程结果矩阵](test/test_delivery_github_reads.py)和[原件对账反例](test/test_delivery_reconciliation.py)仅在隔离测试中替换外部提供方。它们不能作为真实演练、现场或审批原件。

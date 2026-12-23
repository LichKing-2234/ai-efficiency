# 私有演练的事件控制器

`deploy/ae-delivery flow --controller` 只接**一次性获准的私有新单**。它在前台运行到隔离集成分支完成合后 CI，或遇到明确停点。它会实际启动原生 Orca 工作会话、调用现场端、创建两条新分支、提交普通 PR 并按授权合入。没有具体执行授权时不要启动。默认分支始终只读。常规 [flow](ae-flow.md) 的两种通道、人工审批、[v1](ae-delivery.md) 与发布合同独立保留。

**实跑依赖**。控制器只加载同一受信工具树内的 [现场实现](ae-private-field.md)。缺少 `deploy/delivery/private_field.py` 或协议不符，首次外部预检前就停。测试进程里的合成提供方没有 CLI 入口。离线检查、测试和软件 PR 均不能证明真实无人值守或现场验收通过。

## 一次受理

持有人先独立确认版本、执行权限、隔离及额度。使用受信 macOS 或 Linux 本机会话和独立的应用 Git 检出。沿用 [flow 建单](ae-flow.md#从无新制品的起点下单) 的 `D APP R`、规范 JSON、摘要、权限及原件保管方式。`R` 必须是两棵树外独占的规范绝对路径。所有文件先行准备，禁止复制账号、token、未脱敏账单或环境配置。可执行文件由部署方在受信路径安装，凭据使用原有本机保管位置。

1. 在 `requirement.json` 固定 `description` 和 `oracle`。后者精确含 `executor requirements cases`，取[业务套件](ae-assurance-v1.md#开发前和构建后)中的三个原字段，逐项给出有序正反例及每步预期。开单前核对覆盖。另备 `previous.json` 和[现场配置](ae-private-field.md) `field.json`。
2. `flow.json` 沿用原订单，加下表的 `control`，固定 `lane=private`、`before=null`。`main` 是获准导入新集成分支的**基线提交**，与私有仓现有默认分支分别固定。直接起点或[接续提交](ae-flow.md#仅允许-squash-的应用主线)仍由 `intent.base` 固定。基线内工作流、工具和测试须与 `source` 指定的受信版本一致。`release` 只沿用原字段格式，本通道无发版动作。
3. 按下文用订单原始字节摘要 `FLOW_SHA` 绑定独立隔离原件和一次性 `grant.json`。从独立保管方取得其文件字节摘要 `GRANT_SHA`。输入文件不能为自己的真实性背书。签发人、原件出处、模型别名和隔离事实由独立持有人核实，输出保留 `issuer_authenticated=false`。
4. 在已绑定的本机 Orca 协调会话内，核实当前运行及代次后，首次只调用下列函数一次。它会自行取得真实起点观察并调用一次 `start`，不要手工推进 v1 或逐关喂入结果。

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
| `repository_id owner_id github_actor` | GitHub 私有仓、其所有者、实际操作账户的正整数 ID。仓库全名在 `scm`。 |
| `default` | 现有默认分支的 `ref`（短名）和 `commit`。不得位于演练前缀下。 |
| `branch integration` | 同一全新前缀下的 `ae-private/<唯一标识>/candidate` 与 `ae-private/<唯一标识>/integration`。标识 8 至 63 位小写字母、数字或连字符，首位为字母或数字。均须从未使用。 |
| `protection` | `server` 或明确批准的 `private-policy`，见下文。 |
| `paths repairs` | 逐文件相对路径白名单，仅限 `frontend/`、`backend/`、`ae-cli/`、`docs/` 下普通应用文件。返修预算为 0 至 2 次。 |
| `run generation coordinator` | 当前 `run_…`、其 `consumer_generation` 和绑定的 `orca_session_id:<UUID>`。 |
| `workers` | `implementation first second validator judge` 五项，各含 `worktree instance agent model effort`。使用五个预先隔离的本机已有工位，分别填真实 Orca 工位 ID、实例 UUID、`codex` 或 `claude`、明确的准入模型 ID 和努力等级。实施工位是 `APP`，其余工位共享同一 Git 对象库，独立检出。 |
| `binaries` | `orca git gh` 三个受信可执行文件的字节摘要。Orca 使用 `ORCA_CLI_COMMAND` 或 PATH，另两项使用 PATH。 |
| 可选 `proxy` | 默认使用直接传输。若本机已有获准回环代理，此处固定 `AE_DELIVERY_HTTPS_PROXY` 原始非凭据地址的字节摘要，格式只接受 `http://127.0.0.1:<端口>`。不改变系统或 Git 配置。 |
| `requirement field` | 上述两个私有文件的原始字节摘要。 |
| `local field_actors` | [本机一次性环境及现场动作](ae-private-field.md#动作)。`field_actors` 按表中九个动作分别固定真实执行主体的身份摘要。预检与创建、构建与核验、指派与测量必须独立。 |

### 首次写入前的隔离依据

设 `S` 为含以下字段的对象。值全部来自本单。`order` 取 `FLOW_SHA`，`target` 取 `intent.target`。其余按相同名称取订单或 `control` 的值。

~~~text
order scm repository_id owner_id github_actor default branch integration protection main source target local
~~~

独立核查者将 `S` 的全部字段平铺在 `isolation.json`，另加 `version=1 inspector checked_at expires_at originals`。`inspector` 为独立于签发人的身份摘要。`originals` 按 `idle applications billing` 固定三份脱敏核查原件的字节摘要，文件名为 `isolation-<类型>.json`。必须实际覆盖本单仓库、分支及计费主体。权限不足、仅有历史样例或未查清应用影响时不能签发。

每份核查原件精确含 `version=1 source="github.com" kind scope inspector at reference original data`。`kind` 取对应类型，`scope=fingerprint(S)`。`reference` 是独立保管的来源查询编号，8 至 128 位字母、数字、连字符或下划线。`original` 是该次实际来源原件的字节摘要。三次引用及原件各自唯一。不跟随任何输入地址。查询时间 `at` 不晚于核查时间，原件有效期须覆盖整个授权窗口且距取证不超过 24 小时。所有时间都是 UTC Unix 整秒。

| 类型 | data 的精确字段及核查 |
| --- | --- |
| `idle` | `default` 同本单，`active_writers active_runs` 均为空数组，`exclusive_actor` 是批准的 GitHub 操作者，独占截止 `through` 覆盖核查有效期。 |
| `applications` | `complete=true`，`events="all"`。仓级和组织级实际生效的 `effective_apps repository_hooks organization_hooks other_workflows` 均为空数组，分别排除额外应用、钩子与工作流。不能把无法读取记为空。 |
| `billing` | `owner_id` 是实际计费所有者，`period_start period_end` 覆盖取证至有效期结束，`runner="ubuntu-latest"`。四项作业分别在 `by_job` 给出经核实的正整数分钟预算，至少达到受信私有工作流上限（`backend` 60、`ae-cli` 20、`frontend` 30、`deploy-static` 90）。`included - used - reserved` 须覆盖两轮总额，至少 400 分钟。另核 `paid_overage=false extra_cost=0`。余量估算本身不能证明已限制费用。 |

`grant.json` 平铺同一 `S`，另含 `version=1 mode="private-rehearsal" method="policy" issuer decision="authorize" isolation issued_at expires_at actions rounds`。`issuer` 等于 `authority`。`isolation` 固定隔离索引文件的字节摘要。核准时间不得早于核查，截止不得晚于核查失效，最长 24 小时。`rounds` 预先给出 `repairs+1` 个不同的随机轮次摘要。按实际授权逐项列出 `actions`，必须覆盖[现场动作](ae-private-field.md#动作)和下列动作。`resume-read` 可单独禁用，返修预算为零时可省略 `repair`。未列出的动作均禁止。

~~~text
implement repair freeze review-first review-second independent-check adjudicate
seed-integration push-branch open-pr pr-ci integrate read-main main-ci
~~~

首次预检前逐件核验原件，工作中持续核字节。先在 GitHub 只读核对私有性、仓库及所有者 ID、账户、默认分支实际提交、新前缀空闲与两条分支无历史 PR 或写入。预检通过同一凭据处理器和传输路径执行只读 `ls-remote`，同时核实实际默认头和两条新引用空闲。上传前重核。只有本机核查确认容量、资源名空闲和隔离后才可创建全新 Colima 环境。卷、网络、数据均专属，旧实例和记录保留。审批方每次以本单策略产生独立的短期 `policy` 原件。它没有 `human` 签收能力，也不把普通订单中的人工要求移到策略下执行。

## 执行与停止边界

1. [控制器](delivery/controller.py)独占订单目录，建立两条独立 AF_UNIX 通道和两个本机对端。核准方查实际调度尾、调用者、权限和时序。执行方核准后按请求摘要 `K` 持久受理。`perform` 只返回 `request approval actor operation at`。发起实际作用前另同步一次 `issued`，中断后只查原操作。核准方不接收拟签摘要，它只读重取提供方事实，重建同一次结果并独立封印。沿用原流的 `sent receiving seen received` 和审批期限，另记 `accepted`。任一侧都不支持传入命令、可执行模块、回调、文件回包或外接描述符。
2. 受理使本次 `flow` 调用结束。前台控制器在调用之外等待 Orca 的 `check --peek --wait`、现场端事件或已定位运行的 `gh run watch` 退出。后者在客户端按 45 秒间隔读取 GitHub，未索引时按 15 秒窗口重查。每次等待最多 300 秒，醒来或窗口结束后重新查权威原件。无常驻服务、订阅、重跑或定时任务。通知与命令退出码均不能作为结论。单次 `flow` 仍限 1 至 900 秒，启动批准最多 300 秒。实际完成可晚于启动窗口，原件须在原时点后 300 秒内收取且不超过整单授权。
3. [Orca 端](delivery/orca.py)只以固定参数在已核准工位新派任务。按请求摘要唯一标题和逐字任务内容对账，核对 Run、代次、角色、任务、分派、工位实例、实际进程会话及原始完成消息。[结构化映射](ae-assurance-v1.md#独立双审)与消息中实际 `source=admitted` 的模型和努力等级必须一致。两位初审和独验需**三种不同的实际准入模型**。缺运行时证明、自述模型、同会话、实施者自验和代签均不能通过。保留原消息、报告和映射字节。启动回包丢失时只核原分派。
4. 每次实施只允许一个严格延续的本机提交。按预先核定的 `oracle` 和真实起点、候选及树生成 `reviews-<轮次去前缀>/suite.json`。初审只分别取得同一候选和冻结输入。两份初审封存后，发现问题才在预算内交新会话返修，再固定新候选、套件与两份初审。旧原件保留。构建和实测后，独验按实际测量原件核每项正反例及副作用。裁定另开会话，只能接受无未决问题的结果。通过原 `assure --application` 才进入 GitHub 写入。
5. [GitHub 端](delivery/github.py)先从批准的基线新建隔离集成分支，再新建候选分支。每次只向固定 HTTPS 仓做一次显式的非强制新建推送。一次性空仓里的固定 `pre-push` 检查实际远端旧值为零，只放行一个核准目标。按仓库活动核实操作者、时序、提交与完整分支历史。只创建普通、同仓、候选到集成分支的 PR。以该请求唯一标记、作者、仓库、编号和两端引用识别原件。旧 PR、歧义、同名历史或漂移均停。
6. 两轮均只接自然触发、首次运行的 `.github/workflows/ci.yml`。核仓库、操作者、事件、分支、时间、实际运行及四个唯一作业 `backend ae-cli frontend deploy-static`。工作流中的 `AE checkout` 步骤核实实际 HEAD，记录提交、事件、PR 编号或零、前后提交。PR 必须是本单 [pull_request 合并测试提交](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)，双亲依次为基线和候选，树等于候选。合入前再核原运行及保护。只允许按候选 SHA 调用 [普通 squash 合入](https://docs.github.com/en/rest/pulls/pulls?apiVersion=2022-11-28#merge-a-pull-request)。`read-main` 在本通道读回的是**隔离集成分支**。核实真实合入者、活动、请求标记、单亲基线和候选树。`main-ci` 必须来自这个精确提交在该分支上的自然 `push`，另取新运行、检查套件和四个成功作业。创建分支时的事件、重跑、红灯、缺项或错树均不能替代。
7. `server` 要求集成分支已有严格的服务端保护，四项均来自 GitHub Actions，管理员同样受限，禁止强推和删除。`private-policy` 仅允许经独占核查且实际未启用服务端分支保护的全新私有分支。它依赖独占写入、外部授权和以上逐项检查，回执如实注明策略。两种模式不自动互退。合入 API 的 `sha` 约束 PR 头部，无法原子比较基线。若无法独占或发现竞争，必须停止，保留已发生的操作。控制器不调整权限、保护、工作流开关或计费配置。
8. 终点为 `result=private-integration-verified`，含 `candidate integrated integration_ref protection image receipts`。`integration_ref` 是集成分支短名的 `fingerprint`。`receipts` 固定 `application main_receipt pr_ci main_ci`。只给后续经核准的独立端读取，未做制品晋级、标签、发布、生产或最终现场验收。所有输出仍为 `deployment_authorized=false`。

## 原地恢复

独立留存授权和订单锚、`controller`、`head`、`start`、`v1_head` 及私有原目录。除原 `state/{flow,stops,v1}` 外，`native/{driver,authority,executor}` 分别保存调度检查点、批准与封印、受理与执行链。`native/jobs/<K去前缀>` 保管逐请求原件。状态损坏、目录身份变化、历史回退、冲突帧或已归属的失败不能靠换目录、重签或补发解决。单机私有日志不能证明整套私有材料未被同一保管人一起改写。保管方仍须核对独立锚。

~~~sh
run_private_delivery --status
run_private_delivery --resume
~~~

`--status` 只回放原件，不能恢复缺失的授权。原进程中断后才在同一工位、同一协调会话、同一版本和有效授权内 `--resume`。若另有当前已核准的调度头，可附 `--head "$FLOW_HEAD"` 做精确比对。短时通道故障可重连，暂时无法读取最多重试三次，只查既有作用。已发未明、来源冲突、并发写入、超时断帧和 v1 不确定命令均停止。遇到账户鉴权或配额错误立即停止读取。恢复不接收人工结果，不更换角色、仓库或目标。

[定向合成检查](test/test_delivery_controller.py)在隔离子进程覆盖受理与封印丢失、中断恢复、返修、双审、独验、两次建分支、PR 与合入丢回复、两轮 CI。该检查只在临时测试检出中替换外部提供方，不使用真实环境、凭据或运行。

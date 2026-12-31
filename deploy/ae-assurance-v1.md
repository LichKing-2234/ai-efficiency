# AE 交付工具的软件质量检查 v1

`deploy/ae-delivery assure` 检查本机受信工具检出。它使用合成输入，始终返回 `deployment_authorized=false`。应用交付仍走[原 v1 订单流程](ae-delivery.md)。工具模式不接受业务订单。可选的 [业务候选核对](#下一单业务候选怎样使用) 只读本单 v1 验收记录。两种模式都不接受采集参数或历史工具测试结果，不签发 `start`、`merge` 或 `gate` 回执。

## 先固定版本和判据

1. 持有人在执行前核对完整候选提交、树、`deploy/ae-delivery version` 的 `tool` 和[判据原件](delivery/assurance-v1.json)的**文件字节**摘要。在受信记录中独立留存这四项。下文的 `C`、`T` 是 40 位小写 Git ID，`H…` 是 `sha256:` 加 64 位小写十六进制。核实的四项分别填入 `C`、`T`、`AE_TOOL`、`AE_CRITERIA`。不要用待验输出自填受信值。
2. 在经核对的工具仓库根目录运行。`assure` 对照本机 HEAD、树及相关文件，检查工具指纹、判据版本和合成夹具摘要。使用干净的受信 Python、Git、源码和隔离环境，不安装包。保留 `deploy/test/delivery_support.py` 及同级全部 `test_delivery*.py`。入口按受信树逐件核对这些文件的 Git 对象、可执行位和文件集合。仅合成输入构造器会被导入，测试脚本由 CI 另跑。旧订单继续用原受信版本的入口和整个 `delivery/` 目录，不能改订单指纹续跑。
   含现场依赖的版本还须按[受信交付文件](ae-public-controller.md#受信交付文件)保留同树的 `deploy/isolated`、依赖清单和 `test_delivery_isolated*.py`。运行副本按原相对路径保持 Python 与 SQL 字节。缺件、混版、链接或额外文件即停。
3. 在仓库外的本机私有目录保存原始输出和失败记录。先跑下列命令。退出码沿用原入口，非零即停。

```sh
umask 077
deploy/ae-delivery assure --offline --commit "$C" --tree "$T" \
  --tool "$AE_TOOL" --criteria "$AE_CRITERIA"
python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery*.py' -v
```

全量 CI 中，`deploy-static` 先打印运行测试的 Python 版本，执行交付工具测试，再以[独立固定的两个摘要](../.github/workflows/ci.yml)运行 `--offline`。结果是 `quality=offline-only`、`reviews.status=not-checked`。[纯文档检查](../docs/contracts/release-units.md#documentation-only-ci)跳过这些步骤，不产生工具质量检查结果。

测试中的模型、会话和原件全是合成数据。CI 不请求模型。提交中的固定值可以随提交一起被改动，不能替代持有人的独立批准。

## 判据和反证

| 要求 | 正例 | 反例及需要观察的行为 |
| --- | --- | --- |
| `probe-ratio` | 请求 10m/64Mi，比例上限 1.2，限制 12m/76Mi 合规 | 13m/76Mi 只拒 CPU，12m/77Mi 只拒内存，100m/256Mi 同时拒两项。逐项核 Container、索引、资源、ratio、6/5 边界和完整报告，输入不变，无状态写入。 |
| `probe-ratio` 的相交规则 | 两条 Container 规则共同约束，12m/76Mi 通过 | `bounds-a` 限 CPU 2、内存 1.2，`bounds-b` 限 CPU 1.2。13m/76Mi 仅拒 CPU，索引 0，ratio 为 6/5。交换两条规则的约束仍应拒绝。按来源名核完整快照，故意只用首条时必须检出漏报。 |
| `probe-ratio` 的后置键和重数 | CPU 与内存轮流受两条规则约束，另一键只出现在宽松规则中。20m/128Mi 恰好等于 2，只报两条 6/5 | 首条只限 CPU 1.2、后条限 CPU 2 和内存 1.2 时，12m/77Mi 仅拒内存 6/5。交换这两条，100m/256Mi 应依次报 CPU 2、CPU 6/5、内存 6/5。相同比例的两条规则同时超限时也要保留两项。 |
| `ordered-views` | 打开、筛选、清空，完成进度 1、2、3 | 相同终态，筛选时提前显示全部行。第二步持久化失败，进度保持 1，阻断再领和合并。另一个变异仅把进度提前到 2、2、3，终态正确仍应检出。 |

相交规则的四种排列各测 12m/76Mi、13m/76Mi、12m/77Mi、20m/128Mi 和 100m/256Mi，另测两条完全相同的规则。先用有理数从冻结输入复算比例与违规清单，再逐字段对照真实响应。按 CPU、内存以及每种资源里的来源名排序，保留每一项的作用域、索引、资源、规则和上限。只看首条有哪些键、按资源合并多次违规，都必须被识别。

每次都新建私有副本和独立进程，调用真实入口。页面样本是脱敏状态向量，检查观察顺序和交付判断，不访问页面。`expect` 和 `observed` 分列冻结。对照实际响应全文、逐次状态、领取编号、头指针及新增事件内容和顺序。`trials.controls` 和 `trials.killed` 保留输入摘要、实测值、调用顺序及返回码和原因、执行位置和证据摘要。顺序场景走 `plan --offline` 到合并，再确认 `gate` 拒绝。全套中的[综合用例](test/test_delivery_assurance.py)另走合成 Git 起点、正式计划、预演回执、失败续领和最终重检。

每次调用前后都核对工具副本和试验目录所在的两个私有根，包括目录、文件清单、身份、类型、权限、链接与文件字节。覆盖记录经单独的文件描述符传回。只允许指定步骤创建私有日志、在同一事件文件追加一条记录并原子替换头文件。校验完整前缀、头链、事件内容和 `at`，时间必须落在本次调用前后的 UTC 整秒内，且不早于前一事件，允许同秒。多出的文件、输入权限变化或日志偏差都会阻断计数。这是调用边界的文件检查，不能证明两次采样之间没有短暂写入，也不监控根目录外的行为。

先跑完全部未改对照。每个变异只跑绑定的场景，保持同组业务输入，按副本重算工具指纹并核对本次生成的动态编号。必须唯一定位并加载目标模块、命中指定函数和判断、只出现预先列出的精确差异。CPU 漏检时双错的顶层拒绝原因不变，仍须检出少报的一项。综合回归从正式合成起点走到 `start → consume → rejected`，确认未安装计划。存活、无变化、未执行、定位或装载错误、超时、错误断言和其他失败全部阻断。这里的覆盖只针对清单列出的场景和变异，临时目录和进程隔离不能防御恶意工具源码。

比例比较独占一行，前置条件短路时不会记为命中。只记录目标模块和函数在该行实际到达的 Container 判断。按容器索引、资源、规则在来源名排序后的序号和有理数上限逐项核对冻结输入。生成器在同一判断内反复触发行事件只计一次。即使两个规则值完全相同，也必须命中各自的位置。核对后，`coverage.by_resource` 列出各资源的命中数，`coverage.hits` 为总数。例如 `multi-cpu` 要命中两次 CPU、一次内存，`same-bound` 两种资源各命中两次。

## 独立双审

完整模式会重新执行全部确定性检查。由独立主责核验真实身份、准入模型及别名、原生任务分派与时间、上下文隔离、报告内容、裁定和证据。模型、原件和索引均不进 Git。工具只核对外部锚覆盖的内容和一致性，始终返回 `issuer_authenticated=false`。若提交方同时控制原件与受信锚，本机摘要无法证明签发人或评审独立性。

1. 主责独立生成并留存本轮唯一的 `ROUND`，例如 `python3 -IBS -c 'import secrets; print("sha256:" + secrets.token_hex(32))'`。固定下列 `subject`，核实实现者原件并封存。主责在两个不同新会话中分别给出同一目标、轮次和评审范围，双方初审封存前不分享彼此结论。每人使用实际准入的模型标识，努力等级不计入模型差异。
2. 由主责在工具树外创建独占目录 `B`（0700），文件 0600，无链接。将三个角色 `implementation`、`first`、`second` 的脱敏原生消息对象和报告原件分别按原字节保存为 `角色.done.json`、`角色.report.json`。不重排键、不改变换行。`payload.reportPath` 须保留原文，使用唯一且规范的 POSIX 绝对文件路径。相对路径、重复斜线、末尾斜线、`.` 或 `..` 路径段都不接受。只做词法核对，工具只打开固定文件名。不同拼法以外的别名、真实文件及保管关系由主责核实。
3. 索引、报告和裁定中的时间是正整数 UTC Unix 秒。每个角色满足 `opened_at ≤ 报告 at ≤ sealed_at`，两位评审的开始秒严格晚于实现封存秒。两份初审都封存后才可共享，`shared_at` 严格晚于封存秒。主责按真实时点记录，不能调时间迁就检查。

下例是字段模板。完整、可执行的合成形状见 [example、structured 和 seal 测试](test/test_delivery_peers.py)。测试签发逻辑仅用于反例，不能生成真实评审证据。

```json
{"version":1,"scope":"tool","commit":"C","tree":"T","tool":"Htool","criteria":"Hcriteria"}
```

将 `SUBJECT` 替换成上述对象。主责从本轮原生 `worker_done` 的 `result.messages[]` 按任务和分派唯一选取消息。保留该对象的全部原始字节和报告原件，不能用 `jq` 重排消息、改写 `from` 或把报告另存成不同的 JSON。按角色分别处理两种发件标识。

- `from` 为规范小写 UUID 或 `orca_session_id:<UUID>` 时，仍须与索引及报告的会话一致，不填 `mapping`。
- `from=structworker_<A>` 是终端句柄。索引与报告仍填真实会话 B（裸 UUID 或 `orca_session_id:<B>`）。该角色须再提交同一分派的 `角色.mapping.json`，在 `index.json` 的 `sources.角色.mapping` 固定其文件字节摘要。必须从下列投影验证 `structured:<B>`，不能用句柄尾部 A 推导 B。三个角色的句柄和会话分别唯一。

`inbox --terminal run:<run_id> --full --json` 的完整消息也可直接保留。该形状使用 `from_handle=structworker_<A>`、`to_handle=run:<run_id>`、`run_id` 和原始 `id`，仍需同一份映射。`payload` 可为原生对象或完整 JSON 字符串。无需转换文件或改发件人。下面的投影示例使用 `from` 形状。

以下示例中的 `first` 使用结构化句柄。原生消息可有其他字段。

```json
{"type":"worker_done","from":"structworker_10000000-0000-4000-8000-000000000002",
 "payload":{"taskId":"task_sample2","dispatchId":"ctx_sample2","outcome":"succeeded",
 "reportPath":"/private/sample/first.json",
 "workerSettings":{"runtime":{"source":"admitted","model":"model-a","effort":"high"}}}}
```

主责在原生分派完成后，按角色修改 `role`，在已保管原始消息的私有目录 `B` 使用下列只读查询。只把白名单投影写到新文件，无需保存完整 `worker-show` 输出。把输出的摘要加 `sha256:` 前缀后写入该角色的 `mapping`。核验时从独立记录取得索引锚，不能在待验包内自签。

```sh
(
  set -eu
  set -o pipefail
  umask 077
  role=first
  id=$(jq -er 'select(.type == "worker_done" and (.from | startswith("structworker_")))
      | .payload.dispatchId | strings | select(test("^ctx_[a-z0-9_-]+$"))' "$B/$role.done.json")
  projection=$("${ORCA_CLI_COMMAND:-orca}" orchestration worker-show \
    --environment local --dispatch "$id" --full --json | jq -ce --arg id "$id" '
    .result | select(.dispatch.id == $id and .dispatch.status == "completed")
    | {dispatch: (.dispatch | {id, taskId, assigneeHandle, processIncarnation,
                                status, dispatchedAt, completedAt}),
       worker: (.worker | {agentTerminalHandle, dispatchId,
                startOptions: {runtime: (.startOptions.runtime | {source, model, effort})}}),
       terminalResource: (.terminalResource | {terminalHandle, endpointIncarnation})}
    | select(all((.dispatch[], .worker.agentTerminalHandle, .worker.dispatchId,
                  .worker.startOptions.runtime[], .terminalResource[]);
                 type == "string" and length > 0))')
  ( set -C; printf '%s\n' "$projection" > "$B/$role.mapping.json" )
  shasum -a 256 < "$B/$role.mapping.json"
)
```

只接受上述投影字段。分派、任务、三个句柄、进程与端点标识必须分别吻合，`startOptions.runtime` 中的准入来源、模型及努力等级须与消息逐项相同。`dispatchedAt` 按 UTC 的 `YYYY-MM-DD HH:MM:SS` 解析，`completedAt` 为带 `Z` 或 `+00:00` 的 ISO UTC 时间。两者允许 1 至 9 位小数秒，先核先后，再按 UTC 整秒核对 `opened_at ≤ dispatchedAt ≤ 报告 at ≤ completedAt ≤ sealed_at`。可用原生分派起始秒作为 `opened_at`，`sealed_at` 记录独立核对原件并封存的实际时间。缺映射、错摘要或任一对应关系不明都停止。

控制器受理的应用单另有[执行端首次收件与独立封印原件](ae-private-controller.md#原生原件和封印时点)。仅封印后的来源可进入本索引。执行端 `received_at` 不能填作 `sealed_at`，也不是 v1 索引可选字段。

实现报告至少含下例前五个字段。初审必须提供完整结构。`AC1` 检查变异，`AC2` 检查判据与行为，`AC3` 检查双审约束，`AC4` 检查入口、兼容性与 CI。每项填写实际检查和观测的简短单行文本。`result` 只能为 `clear` 或 `finding`，并与该项问题清单吻合。第二位评审必须独立产出报告。原始字节始终直接核摘要。另在比较正文、发现、裁定与复核证据时，对检查内容、观察和问题详情做 Unicode NFC 归一、去两端空白、合并连续空白。整字段的 SHA-256 和 JSON 按下述[文本规则](#业务凭据与事实)比较。每份初审的 `checks` 都须至少有一项检查或观察，在对方整份初审的 `checks`、`findings[].evidence` 和 `detail` 中从未出现。两方可以执行相同的步骤，分别提供独立观察。仅一方有新内容、改编号和顺序、重复证据或在正文和问题间对调同一段文字都不能过关。同一初审中，两个问题也不能重复同一对检查与观察，调换字段仍视为重复。不同文本本身不能证明独立性。

同一条 JSON 响应只有一份内容。无论两位评审按什么顺序提交，完整正文、规范 JSON 摘要和末尾带一个 LF 的标准输出摘要都按下述规则比对。先核本轮原件中可还原的记录及当前版固定应答，运行对照和变异后再按实测响应复核。只给两个摘要时，如果本轮能还原同一响应，仍不能充当两份独立检查或新的复核观察。原件文件及其外部锚始终按原字节核验。

```json
{"session":"orca_session_id:00000000-0000-4000-8000-000000000002",
 "taskId":"task_sample2","dispatchId":"ctx_sample2","subject":"SUBJECT","at":1700000021,
 "phase":"independent","round":"Hround",
 "checks":{
   "AC1":{"check":"移除 CPU 拒绝","observed":"仅余内存违规","result":"clear"},
   "AC2":{"check":"第二步状态","observed":"进度仍为一","result":"finding"},
   "AC3":{"check":"复用同一会话","observed":"被拒绝","result":"clear"},
   "AC4":{"check":"离线入口","observed":"未核外部评审","result":"clear"}},
 "findings":[{"id":"F1","ac":"AC2","detail":"筛选场景停在第二步",
              "evidence":{"check":"读取状态","observed":"出现停止记录"}}]}
```

主责将裁定写为 `decision.json`，`reports` 绑定三个原始报告的文件摘要。每个问题按角色和编号恰好裁定一次。只有同版复核排除的问题可用 `dismissed`，列出原因、复核时间和新实证。两份初审的 `checks`、各项 `findings[].evidence`、顶层 `decision.evidence` 及每项 `resolutions[].evidence` 共用一条规则。归一后的任一 `check` 都不能在任何 `observed` 中原文重用。即便无问题或另有合法复核，裁定也不能把操作写成所见事实。允许重复执行同一操作，初审或裁定可以确认同一事实。每项复核的 `observed` 还须区别于两份初审的所有观察与问题详情、顶层裁定的观察及其他复核的观察。主责仍应核实原始证据是否足以排除该问题。无问题时 `resolutions` 为 `[]`。待修、未复核或证据不全均停。需改代码时保留旧记录，在新提交上重新固定四项、生成新轮次、重新双审并在报告中复核原问题，禁止携带旧结论放行。

```json
{"subject":"SUBJECT","round":"Hround","at":1700000090,"verdict":"accept",
 "reports":{"implementation":"Hi","first":"Hf","second":"Hs"},
 "evidence":{"check":"逐项核对两份报告","observed":"无待修项"},
 "resolutions":[{"role":"first","finding":"F1","decision":"dismissed",
   "reason":"该样本故意在第二步注入错态","rechecked_at":1700000085,
   "evidence":{"check":"独立重跑正反例","observed":"正例完成，反例只在第二步停止"}}]}
```

主责从已独立核准的原件计算每个文件的摘要，例如 `shasum -a 256 < "$B/first.done.json"`，取摘要并补 `sha256:` 前缀。索引 `index.json` 按以下形状固定。任务、分派、会话和原始报告路径须各自独立。原生模型标识使用已核实的小写标识符，两个评审模型必须不同，至少一种异于实现模型。

```json
{"version":1,"subject":"SUBJECT","round":"Hround","shared_at":1700000080,"decision":"Hdecision",
 "sources":{
  "implementation":{"session":"00000000-0000-4000-8000-000000000001",
   "taskId":"task_sample1","dispatchId":"ctx_sample1","reportPath":"/private/sample/implementation.json",
   "opened_at":1700000010,"sealed_at":1700000019,"receipt":"HiDone","report":"Hi"},
  "first":{"session":"00000000-0000-4000-8000-000000000002",
   "taskId":"task_sample2","dispatchId":"ctx_sample2","reportPath":"/private/sample/first.json",
   "opened_at":1700000020,"sealed_at":1700000052,"receipt":"HfDone","report":"Hf","mapping":"HfMapping"},
  "second":{"session":"00000000-0000-4000-8000-000000000003",
   "taskId":"task_sample3","dispatchId":"ctx_sample3","reportPath":"/private/sample/second.json",
   "opened_at":1700000030,"sealed_at":1700000053,"receipt":"HsDone","report":"Hs"}}}
```

主责复查索引后，在独立受信记录中保存 `shasum -a 256 < "$B/index.json"` 的带前缀摘要。验证时从该记录取得 `ANCHOR` 及事先固定的 `ROUND` 和四项目标参数。不要在验证命令中对收到的待验索引现算锚。相同轮次可复核原件，换版本或换目标必须重新取得独立原件和锚。

```sh
deploy/ae-delivery assure --commit "$C" --tree "$T" \
  --tool "$AE_TOOL" --criteria "$AE_CRITERIA" \
  --reviews "$B" --round "$ROUND" --anchor "$ANCHOR"
```

仅 `quality=evidence-consistent` 且 `reviews.status=originals-consistent` 表示本次三项软件检查一致。没有任何发布含义。

## 下一单业务候选怎样使用

单独运行 `assure --offline` 或核工具双审时，`subject.scope=tool`，`application_receipt=null`。固定工具版本的 `check_source`、合成场景和工具评审 AC1 至 AC4 只覆盖工具。即使它们全部通过，新业务仍需冻结自己的 AC、执行自己的用例、取得自己的异构双审与裁定。`--application` 复用 v1 日志和原件核对，不执行应用、不修改订单或日志。完整的[双检出合成回归](test/test_delivery_assurance.py)见 `test_separate_application_requires_its_own_frozen_cases_receipts_and_peers`。

入口按已核准来源排除工具材料，改名后仍核对相同内容。业务执行器由 `suite` 绑定，夹具、环境、套件、目标子镜像及跨平台实际验收子镜像、构建和索引由订单绑定。业务 AC 文字预期、每步预期、实测、实例、预演及复核证据按同一订单和日志头核查。两份业务初审各 AC、发现、顶层裁定及逐项复核的 `observed` 同样参与比对。比对完整摘要和可直接复算的整段原文，保留 `subject.tool`、`order.tool` 等必需绑定，不从操作说明、详情或其他自由文本中提取片段。这些业务证据位置都不能借用下列身份。

- 当前工具指纹，以及入口、模块、判据、合成输入构造器和受信树中 `deploy/test/test_delivery*.py` 的文件字节摘要。
- 冻结判据中工具专用结构的规范 JSON 摘要，包括整组 `cases`、单项样本和页面向量。
- 本次对照和变异的原始摘要字段，包括实载的 `coverage.source`，以及完整记录和序列摘要，如 `actual`、非空违规清单、`calls`、观察与事件序列。
- 固定应答。按入口最终输出的结构和序列化规则登记当前工具及试验副本的 `version`、通用输入失败、固定拒绝和 `invalid-fields` 的完整 `required` 清单。例如 `plan-required`，以及套件缺字段时按原顺序列出 `version start commit tree executor requirements cases` 的失败响应。字段清单来自校验声明，涵盖字面量、固定分支和拼接、平台和角色等枚举、预演与日志格式、变异的断言字段。只比对完整回包或其两种摘要。单独的原因、字段片段或未知的业务清单不据此认定来源。登记模板不表示实际调用过所有失败路径。
- 试验汇总前的材料。每次调用都在本轮内存中记录完整响应的规范 JSON 摘要和含换行的 stdout 原始字节摘要，还记录完整命令及命令序列、专用输入、实际采用的规则与资源报告、进度和日志等对象的摘要。单项身份与公开汇总一同参与核对，无需公开原始材料。只改变导出观察时间或整轮总摘要，仍会命中相同的完整资源响应。

例如，`start` 与 `compare` 在无法核实提交图时，完整拒绝包含 `commit_graph="unverified"` 和均为 `null` 的 `left`、`right`、`covered`。六种固定原因由 [GraphFailure](delivery/provenance.py) 同时供命令和检查使用。注解标签对象能解引用到另一个提交 ID，返回 `not-a-commit`。无法解引用时返回 `unavailable-commit-graph`。即使评审只交了同一回包的规范摘要和带 LF 摘要，也不能算独立检查或新复核。原有 v1 已登记的短响应仍保留。

固定拒绝也包括重复领取、重复挑战，以及仅附带连续性字段名、预演投影名、资源名或请求与上限类别的封闭格式。带实际提交计数、订单头、资源数值或历史数据的响应仅按本轮实际取得的完整材料核对。

输入中复用的普通事实不会逐个被标作工具证据。同名 AC 或用例、普通 HTTP 状态、单纯 CPU 和内存数值、进度计数或空序列都不足以认定挪用了工具结果。相似业务应冻结包含本单语义、步骤及副作用的独立向量。

摘要只匹配可直接复算的固定材料和本次取得的实物，不穷举任意命令参数或带动态详情的响应。其他版本独有的摘要、带随机编号的旧证据、任意片段、改写过的执行器和重新包装的观察，无法单靠新一轮输出判断来源。主责仍须独立查验执行器原件、实际调用、每步原始观测、精确原因、时序、副作用和证据归属。`application_executed=false` 始终表示本工具没有代跑业务。

### 开发前和构建后

`D` 指向上面已固定版本的工具，`APP` 指向独立应用检出。`assure --application` 要求两端根目录不同，且 `git rev-parse --absolute-git-dir` 返回的每工作树管理目录也须指向不同的目录实体。两个根通过相对路径或符号链接共用同一工作树管理目录会报 `wrong-application-repo`。可以使用共享对象库、各有管理目录的 linked worktree。应用版本按订单中的候选提交和冻结树核对，当前应用 `HEAD` 可以指向别处。

按[下单说明](ae-delivery.md)准备私有目录 `R`、起点意向和受管及全部运行观察。此时不需要候选、套件、镜像或评审。

```sh
D="$PWD/deploy/ae-delivery"
S="$R/state"
O="$R/order.json"
"$D" start --repo "$APP" --state "$S" --order "$R/intent.json" \
  --live "$R/before.json" >"$R/start.json"
```

保管首条 `head`。确定业务候选完整提交 `APP_C` 后，用下列方式核对其树。不要把工具 HEAD 或应用当前 HEAD 当作候选。

```sh
APP_T=$(git --no-lazy-fetch --no-replace-objects -c core.fsmonitor=false \
  -C "$APP" rev-parse --verify "$APP_C^{tree}")
```

**业务实测前**独立审定并封存 `$R/suite.json`。`start` 是首条 `head`，`commit/tree` 为 `APP_C/APP_T`，`executor` 是经核对的业务用例实现摘要。每项业务 AC 给出预期和正反例 ID，完整覆盖有序 `cases` 且没有交叉或重复。下例只检查 HTTP 状态。若须核中间状态、原因或副作用，应逐步冻结包含这些事实的状态向量摘要，由获准执行器从真实观察独立计算 `actual`，逐步留原件。

```json
{"version":1,"start":"Hstart","commit":"Capp","tree":"Tapp","executor":"Hexecutor",
 "requirements":{"visibility":{"expect":"仅所有者可读取私有内容",
   "positive":["allowed"],"negative":["denied"]}},
 "cases":[{"id":"allowed","steps":[{"id":"read","mode":"read","expect":200}]},
          {"id":"denied","steps":[{"id":"read","mode":"read","expect":403}]}]}
```

独立保存 `shasum -a 256 < "$R/suite.json"` 对应的带前缀摘要 `Hsuite`。构建完成后才填写完整 v1 订单。沿用 `Hstart`、`candidate=APP_C`、`suite=Hsuite` 和完全相同的 `cases`，另填实际制品、环境、夹具、原发布和探针等原有字段。用新观察计划、登记已获准的预演，再按[领取与记录](ae-delivery.md#领取记录和续跑)逐步完成本单所有实测。禁止用 `plan --offline` 或本工具的样本代替。

```sh
"$D" plan --order "$O" --state "$S" --repo "$APP" --live "$R/live.json" \
  --export "$R/export.json" >"$R/plan.json"
"$D" admission --order "$O" --state "$S" --receipt "$R/dry-run.json"
# 完成每步 claim、外部实测、finish，必要时按原合同核准 resume。停点和冲突不得跳过。
"$D" status --order "$O" --state "$S" >"$R/status.json"
```

### 业务双审和合并前核对

下文是普通 v1。独立授权的[私有控制器](ae-private-controller.md)和[公开演练](ae-public-controller.md)在本机另用 `assure --application --private-colima`，只接本机订单和 `colima-ready` 日志。该索引在原三份 `sources` 之外必须另含 `validator` 来源，独验的原生消息、进程映射和报告分别存为 `validator.done.json`、`validator.mapping.json`、`validator.report.json`。四方都必须给出原生准入映射，四个实际模型两两不同。核对原件、候选、轮次、合并前验收头、正反例覆盖和裁定时间后，结果为 `private-colima-evidence-consistent`。它不认证签发人或授予部署权限。

主责取本次业务实现者和两次全新独立评审的原件，按上节重新签发轮次及锚。三方 `subject` 改为 `{"version":1,"scope":"application","commit":"Capp","tree":"Tapp","tool":"Htool","criteria":"Hsuite"}`。实现报告时间不得早于本单起点。初审 `checks` 必须逐项覆盖业务 `requirements` 的全部键（例中为 `visibility`），问题的 `ac` 也用这些键。裁定须在本单实测完成后核对执行器、实际证据与副作用，在 `decision.json` 额外加入 `"acceptance":{"order":"Horder","head":"Hhead"}`。两值分别来自本单 `plan.json` 的 `order` 和合并前 `status.json` 的 `head`。从业务独立受信记录取得 `APP_ROUND`、`APP_ANCHOR`，`APP_REVIEWS` 为新原件目录。

```sh
"$D" assure --commit "$C" --tree "$T" --tool "$AE_TOOL" --criteria "$AE_CRITERIA" \
  --application "$R/suite.json" --order "$O" --state "$S" --repo "$APP" \
  --reviews "$APP_REVIEWS" --round "$APP_ROUND" --anchor "$APP_ANCHOR"
```

### 业务凭据与事实

`assure --application` 先区分事实与独立原件，再对两者核工具材料来源。套件里的 `executor` 是已冻结的实现身份。它和 AC 文字预期、步骤预期、实测、各评审环节的完整观察摘要都属于事实。它们可以相互印证，例如两位评审可以确认同一业务状态向量。但其中任何一项与留存原件或当前有效预演外证相同，都会报 `reused-evidence`。例如即使 `finish` 登记成功，执行器也不能充当该步的 `evidence`。单独运行 v1 `gate` 不读取套件或双审。

AC 文字预期与评审文本用相同的整字段规则。字段须为原格式允许的单行文本（至多 512 个字符）。

- 仅当全文是非空 JSON 对象或数组时，才按工具的严格 JSON 规则解析并比较规范字节摘要。外层空格、键顺序、分隔符空格及等价转义不改变身份，字符串值内部的空格保留。对能还原的完整记录，比较时也把规范字节末尾加一个 LF 的摘要归到同一内容。这适用于两份初审、问题证据和详情、裁定和各项复核，以及业务 AC 预期与原件冲突核对。出现完整业务记录只说明两种摘要属于同一内容，工具归属仍须命中已登记的工具材料。无法还原正文的两个不透明摘要不推定相同。例如把完整的 `offline-plan` 拒绝响应写入裁定观察，会与引用其摘要同样被拒绝。正文只提及这条响应、普通业务 JSON 和空序列不据此认定来源。
- 仅当归一后的全文是 64 位十六进制，可带 `sha256` 或 `sha-256` 前缀，才按摘要比较。前缀后用空格、冒号或等号分隔，分隔符两侧允许空格。识别时按 Unicode NFKC 处理兼容字符，忽略 ASCII 大小写。普通正文内提及摘要仍按正文处理。

套件、报告原件按原字节封存，步骤的 `expect`、`actual` 仍须为 HTTP 状态整数或严格的 `sha256:` 加 64 位小写十六进制。

合并前核对与 v1 `gate` 共用日志冲突检查。成功计划和历次 `verified` 采用的两侧原件、这些重检实际采用的预演外证都持续留存。被拒的预演若把先前的 `finish.evidence` 或已核通过的 `live.evidence` 用作安全投影 `actual`，后续换合规回执仍会报 `reused-evidence`。仅在失败或中断中消耗的输入、未用于成功重检就被替换的预演不列入留存原件。原证据仍被占用，可按 v1 规则用全新外证恢复。

验收方逐项比对 `subject.scope=application`、候选提交与树、`Hsuite`、`application_receipt` 和本单双审结论。`tool_source` 与 `trials.scope=tool` 始终只描述工具。离线模式、原工具双审、错检出、错树、缺少正反例、未完成或持有合并挑战的日志均不能通过这一步。本次结论仅适用于当前日志头和**下一次**合并，仍须按[发布前重新核对](ae-delivery.md#发布前重新核对)执行原 `merge`、取得两份新的独立证据并 `gate`。v1 的单项检查和 `gate` 不会反向证明已完成业务双审。目标平台实证、原件真实性和操作授权仍须另核。

### 已领取挑战或已完成重检

领取 `merge` 后不能补签该挑战，已 `verified` 也不能追认。若 v1 允许原单重新核对，按以下顺序开始下一轮，不重放既有业务操作。

1. 使用全新且独立的已获准预演回执运行 `admission`。其原始观察秒必须严格晚于此前的合并挑战及相应核验结果。新登记撤销未用挑战。重新取 `status`，保留新头，不覆盖旧记录。未结尝试、尚未恢复的预演拒绝或证据冲突仍按 v1 停止。
2. 主责重新核对本单全部冻结用例、原始实测及证据，另签新轮次。两位新评审均须在本次登记事件所在秒之后才开始。两份初审报告除上述字段外，各自增加与本轮裁定一致的 `"acceptance":{"order":"Horder","head":"Hnew"}`，绑定原订单和新头。主责须核独立会话、轮次及原件的实际新鲜性，工具不保存外部轮次历史。
3. 重新裁定并独立封存本轮索引和锚，带新记录完整重跑 `assure --application`。旧报告、仅更新裁定或沿用旧头都会被拒绝。通过后仍须重新 `merge` 并用两份新证据 `gate`。这些检查不改变 v1 订单和挑战语义。

## 增补工具检查要求

若增加新的固定失败格式，先在真实入口取得完整回包，补齐 `fixed_rejections` 能复用的字段声明，并回归原文、规范摘要和带换行摘要。图核验新增固定拒绝时扩展 `GraphFailure`，在 `test_fixed_graph_responses_match_start_and_compare` 同步验证两个命令的实际字节与登记集合完全一致。需要运行时数据才能确定的完整响应，在试验调用处登记。

先在判据中登记独立 ID、互斥的正反例、输入、精确预期和副作用。每个样本只归属一项，不能遗漏、重名或用同一输入给出冲突预期。比例样本的 CPU 和内存用正整数 `m`、`Mi` 表示，比例上限用不小于 1 的整数或十进制小数字符串。每条 `rules` 按来源名指定 CPU、内存或两者的比例，未提供 `rules` 时沿用 `maximum`。`violations` 中资源名沿用默认上限 6/5，也可写 `[资源名, 上限]`。例如 `[["cpu","2"],"cpu","memory"]` 表示三项违规，不能去重。新场景在 [trials.py](delivery/trials.py) 中补真实命令、逐步观察和完整断言，并在 [assurance.py](delivery/assurance.py) 校验覆盖。用 `Trial.put` 写入专用输入，用 `Trial.call` 调用命令。新构造的专用对象在改写或汇总前交给 `Copy.remember`，需要直接引用生成的规范摘要时用 `Copy.bind`。补上业务角色误用该材料的反例和独立业务正例。定点变异在 [experiments.py](delivery/experiments.py) 登记模块、函数、唯一表达式、替换和目标断言，在判据的 `mutations` 中只列关联样本和允许的差异。先验证已知错实现能被拒绝，再复核冻结原件、更新 CI 固定值并跑全套。不兼容的结构另起判据版本，保留旧工具与原单绑定。

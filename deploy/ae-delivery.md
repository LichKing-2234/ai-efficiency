# AE 平台交付门禁

[私有控制器](ae-private-controller.md)和[公开演练](ae-public-controller.md)共用单独的[本机现场证据](ae-private-field.md)。它复用起点、逐步认领与结果检查，本机计划、就绪和验收证据使用显式的 `--private-colima` 范围。普通 v1 不接收该范围，`merge` 和 `gate` 没有该选项。以下正式订单和 Kubernetes 预演要求保持不变。

新单可从 [`deploy/ae-delivery flow`](ae-flow.md) 下单。它自动调用本页的 v1 命令，将每次受控交接和独立原件绑定到同一目标、候选和收据。只选一个入口创建本单 `start`。旧单仍用原工具、原目录和原合同。

使用经评审的 `deploy/ae-delivery`。开发前用 `start` 固定起点，构建后将正式订单和 `plan` 绑定到同一条日志，用 `admission` 验证已有预演回执，验收后用 `merge` 和 `gate` 重检。v1 订单命令只检查证据、记录领取和结果，唯一可选的在线动作是按原范围读取两类资源规则。它不提交预演、不运行探针、不执行用例、不发布。

工具自身的行为回归、定点变异和独立评审使用 [`assure` 软件质量检查 v1](ae-assurance-v1.md)。单独检查工具只能覆盖工具本身。`--offline` 不核对真实评审。[业务候选核对](ae-assurance-v1.md#下一单业务候选怎样使用)在 `start` 之后冻结本单候选树、业务 AC 和用例，以 `suite` 绑定订单，完成实测后、下一次 `merge` 前用 `assure --application` 核该单记录和新双审。已领取挑战或完成重检时，按[下一轮核对要求](ae-assurance-v1.md#已领取挑战或已完成重检)重新登记并绑定新头，旧结论不能追认。任何质量检查均不能替代下述订单流程。

## 发布授权与协调

**AE 预发验收和生产发布无需另发申请邮件或等待回信。** 先核对当前任务已有的授权。按[发布单元合同](../docs/contracts/release-units.md)、目标环境手册和所用流程的明确要求完成审批、实测与取证。

- **已有授权时直接执行。** 例如，有权批准部署的人已在当前会话明确要求“把这个版本部署到预发”，执行人具备相应权限且规定的检查和审批已通过，就按手册部署到预发。该指令不覆盖生产。集群写权限、CI 通过或 `gate` 成功都不能单独授予发布权。
- **共享预发有冲突时再协调。** 如果切换镜像会打断他人验收，暂停切换并说明冲突。共享环境本身不要求预约独占窗口、指定值守人或另找管理员放行。
- **只提出实际缺项。** 在当前会话说明受阻步骤、依据和需要补充的条件。例如，“第二个获准的普通测试账号尚不可用，双账号隔离验收待完成。”不要从项目成员名单推定审批人。只有在用户明确授权对外联系后，才可代发邮件、消息或工单。

## 先在本地跑通

使用 macOS 或 Linux、Python 3.9 及以上标准库、支持 `--no-lazy-fetch` 和 `ls-tree --format` 的 Git。先在受信工具检出根目录执行以下命令。离线测试不需要安装包、容器运行时、集群或 kubectl。

```sh
deploy/ae-delivery version
python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery*.py' -v
```

[完整只读续跑示例](test/test_delivery.py) 中的 `test_full_suite_across_equivalent_instances` 逐次调用真实 CLI。合成仓库和假客户端的[输入构造](test/delivery_support.py)可直接复用。示例冻结 216 个 ID，其中 190 个带特殊字符。首实例完成 22 项和第 23 项的页面步骤，另一个等价实例仅补五个有未发证明的只读步骤和余下 193 项。合并按完整 ID 断言两批完成集大小为 22、194，交集为空。所有响应都是合成数据。

## 下单与信任边界

1. 在工具树外新建本机私有目录 `R`，只放脱敏输入、摘要及本次收据。应用仓库 `APP` 是另一个明确的本地检出根目录。工具不读取应用 HEAD 作为起点或候选。
2. 评审人核对受信工具来源，将 `version` 输出的 `tool` 与批准版本比对。独立安装普通 v1 时，按原相对位置保留入口、`delivery/` 和同版[受信清单](delivery/isolated-v1.json)中的整个 `isolated/` 运行目录，用安装后的绝对路径设置 `D`，再次核对指纹。[软件检查](ae-assurance-v1.md)及[公开现场](ae-isolated.md)另须完整受信检出和同版测试。旧单保留原入口与原版本。应用检出和状态目录在本单内均不可迁移。对照受控原件复核并独立留存首条收据、订单摘要和每次输出的 `head`。
3. 所有 `H…` 占位符换成 `sha256:` 加 64 位小写十六进制，`C…` 换成 40 位小写提交 ID，`T` 换成整数 UTC Unix 秒。JSON 键不得重复。`suite` 覆盖用例实现和预期语义，`environment` 与 `fixture` 分别覆盖经审定的环境约束和夹具版本。真实实例标识单独记录。`id` 原样比较，允许斜杠、加号、空格、逗号和等号，绝不作为文件名。
4. `evidence` 是外部可信原件的一次性摘要。观察者对来源、范围、时间、完整性和事实负责，审批人独立确认未发或失败重试证据。工具检查字段、交叉对应和状态转换，无法从摘要证明签发人身份或检测有权同时伪造全部原件和本地日志的人。没有可信原件时停止，不用自填摘要补证。
5. 同一日志的内部标识和事实摘要不能充当独立证据。这包括历次 `head`、挑战、领取编号、工具和订单指纹、制品摘要、探针内所有普通及 init 镜像、预期状态、准入投影和资源规则指纹（含拒绝时已算出的 `snapshot`）。旧发布原件 `previous_release.evidence` 和新构建映射原件 `mapping.evidence` 也受此限制。

同一事实可以反复观察。受理时按字段区分事实与外证，拒绝、中断、重放都保留这个区分。匹配目标与本轮挑战的观察登记受管、全部实跑和构建镜像，以及构建、索引和平台子摘要。匹配订单、计划和目标的预演登记探针、镜像和三个 `checks.*.actual` 摘要。只提取这些指定字段，不保存拒绝报文。若后来观察到的事实与已绑定的外证冲突，恢复旧值仍不能通过重检。须复核原件，保留原日志，按受影响的环节重新取证。

即使重复键的值相同，输入仍整份拒绝。拒绝时，只有范围必填键都能解析、每个键至少出现一次且每次都与冻结值相同，才将指定事实登记到本单。若 `target` 对象重复，每份都须独立包含与冻结目标完全相同的字段，内层重复值逐一核对。缺项、冲突、错目标或范围不明时不登记这些事实，也不拼合不同副本。可解析的顶层证据摘要仍会占用。

## 构建前核实起点

```sh
set -eu
umask 077
# PRIVATE 指向工具树和应用树之外、可长期保留的本机私有目录。
R=$(mktemp -d "${PRIVATE:?}/ae-delivery.XXXXXXXX")
S="$R/state"
D="$PWD/deploy/ae-delivery"
O="$R/order.json"
# APP 指向已确认的独立应用检出。把下面两份输入放进 R。
```

只需两份文件。`intent.json` 的 `base` 是拟用起点完整 SHA。此时不需要未来制品、套件、探针或构建记录。

```json
{
  "version": 1, "tool": "Htool", "base": "Cbase",
  "target": {
    "context": "sample", "namespace": "sandbox", "workload": "server",
    "container": "main", "repository": "example.org/app", "platform": "linux/arm64"
  }
}
```

`before.json` 来自现有受管记录与同一时点的全部实跑观察。`managed` 指部署系统记录的提交和镜像摘要，该字段不要求另建镜像转运通道。下面所有模板的 `TARGET` 都换成上面的完整目标对象。核实同仓库同平台的内容摘要，多架构索引要有对应平台镜像的独立证据。只有标签、短提交、期望配置或单个样本时停止。

旧版本的提交与镜像对应关系须另取已核实的受信发布原件。先查现有发布记录。`previous_release` 要求独立证明目标、提交和平台镜像摘要的对应关系，不指定邮件、工单或某个审计系统。仅有版本号或 Helm revision 不足以证明该关系。

若开发前已有原件，推荐将下方正式订单的 `previous_release` 整段也放入 `intent.json`，无需任何未来制品。工具会对照原件核查受管配置和每个实跑实例，矛盾即停。已在起点提供的旧原件不得改绑。暂时没有该原件时仍可用最小输入验图，此时 `comparison.source_checked=false`，只能说明受管与实跑自洽，无法证明旧版本来源。

```json
{
  "target": "TARGET", "observed_at": "T", "challenge": "initial", "evidence": "Hbefore",
  "managed": {"commit": "Cold", "image": "Hold"}, "replicas": 1,
  "running": [{"id": "one", "commit": "Cold", "image": "Hold"}]
}
```

```sh
"$D" start --order "$R/intent.json" --repo "$APP" --live "$R/before.json" \
  --state "$S" >"$R/start.json"
```

`stage=development-only` 表示起点检查通过。将 `start.json` 的 `head` 独立保管为 `Hstart`。它绑定原日志、工具、目标、检出、起点、受管提交与镜像、实跑提交与实例集合。起点和运行提交相同或起点包含运行提交才可继续。分叉或落后时停止并重新选择起点。不得拿本次结果替代构建、验收或发布前重检。

## 构建后提交正式订单

`order.json` 引用 `Hstart`，其余字段由实际构建、套件、环境和夹具证据给出。

```json
{
  "version": 1, "tool": "Htool", "start": "Hstart",
  "target": {
    "context": "sample", "namespace": "sandbox", "workload": "server",
    "container": "main", "repository": "example.org/app", "platform": "linux/arm64"
  },
  "previous_release": {"target": "TARGET", "commit": "Cold", "image": "Hold", "evidence": "Hprevious"},
  "candidate": "Cnew", "image": "Hnew",
  "suite": "Hsuite", "environment": "Henv", "fixture": "Hfixture",
  "admission": {"annotations": "Hannotations", "scheduling": "Hscheduling", "security": "Hsecurity"},
  "cases": [
    {"id": "sample/a+b x=1,ok", "steps": [
      {"id": "page", "mode": "read", "expect": "Hvisible"},
      {"id": "deny/1", "mode": "read", "expect": 403}
    ]}
  ],
  "probe": {
    "apiVersion": "v1", "kind": "Pod",
    "metadata": {"namespace": "sandbox", "name": "probe"},
    "spec": {"restartPolicy": "Never", "containers": [{
      "name": "main", "image": "example.org/app@Hnew",
      "resources": {
        "requests": {"cpu": "10m", "memory": "64Mi", "ephemeral-storage": "50Mi"},
        "limits": {"cpu": "12m", "memory": "76Mi", "ephemeral-storage": "100Mi"}
      }
    }]}
  },
  "reserve": {"pods": "1", "requests.cpu": "100m", "requests.memory": "128Mi"}
}
```

正式 `plan` 必须提供 `previous_release`。它绑定旧发布原件中的完整目标（含仓库和平台）、旧完整提交、旧目标平台子镜像摘要和独立原件摘要。`Hprevious` 不能复用 `Hbefore`、`Hlive`、制品摘要或其他证据。不得从同一次观察复制一份作为来源。`plan` 和 `gate` 都会将新鲜的受管与全部运行事实与该原件比对。`comparison.previous_release` 是这段绑定的指纹。原件本身的可信度仍须由人核实，工具不向外取数或签发证明。

`expect` 是 HTTP 状态码或按套件约定规范化的页面状态集合摘要。`reserve` 只记尚未包含在 `used` 中且必须先扣除的量，没有时显式写 `{}`。示例内数值仅供离线测试。

`probe` 只接受单个临时 Pod 对象。空数组报 `empty-probe`，多项数组报 `multiple-probes-unsupported`，单项数组仍报 `invalid-probe`。这些输入均在采集前拒绝。

正式复核前须在订单 `admission` 中冻结三个**预期**投影摘要。由已核准的目标策略分别定义预期注解与注入、调度约束、安全设置，独立复核方按相同字段集从受信预演响应提取实际投影。每项用 `sha256:` 加规范 JSON 的 SHA-256，规范 JSON 是包含分项名及其投影的单键对象，按键排序、紧凑 UTF-8 编码。例如调度项使用 `{"scheduling":{…}}`。保留字段缺失与空值的区别。原文不交给本工具。无法确定规则、字段集或实际注入结果时停止。单独使用静态检查和旧单平台验收格式时可以省略 `admission`，此时 `plan` 报 `projections_frozen=false`，无法完成 `gate`。

重新观察现有全部实例并核实制品来源，生成 `live.json`。它和 `export.json` 的 `challenge` 都取 `Hstart`，观察时间不得早于 `start`，每份证据都需要新的独立摘要。即使开发耗时很长，原始观察的时效也按首次冻结时判断，正式订单另验新鲜事实。

```json
{
  "target": "TARGET", "observed_at": "T", "challenge": "Hstart", "evidence": "Hlive",
  "managed": {"commit": "Cold", "image": "Hold"}, "replicas": 1,
  "running": [{"id": "one", "commit": "Cold", "image": "Hold"}],
  "build": {"commit": "Cnew", "image": "Hnew"}
}
```

### 验收与目标架构不同

同平台使用上面的格式。跨平台仅支持 `linux/amd64` 和 `linux/arm64` 这一对，在 `order.json` 顶层增加 `distribution`。下面沿用目标 arm64、验收 amd64 的合成例子，两端也可对调。

```json
{
  "distribution": {
    "acceptance_platform": "linux/amd64",
    "mapping": {
      "repository": "example.org/app", "commit": "Cnew",
      "build": "Hbuild", "index": "Hindex", "evidence": "Hmapping",
      "images": {"linux/arm64": "Hnew", "linux/amd64": "Haccept"}
    }
  }
}
```

`Hbuild` 标识同一次构建的不可变来源记录，`Hindex` 是该次构建的受管 OCI 索引，`Hmapping` 是独立核实索引、构建来源与两个平台子清单对应关系的原件摘要。两端各有唯一且不同的子摘要。正式计划和重检的 `live.json` 都要在 `build` 内另带与订单完全相同的 `mapping` 对象，同时保留 `commit` 和目标 `image`。每次独立复核来源，使用新的 `live.evidence`。探针、准入、订单 `image` 及 `build.image` 始终使用目标子摘要 `Hnew`。现有受管和实跑记录也须取目标平台子摘要。禁止用索引、标签或验收端子摘要代填。

工具核对这些对应关系，不拉取 OCI 清单，不从 SHA 推断构建来源或实际架构。原件、平台实测和同一构建的归属由受信取证流程保证。缺少映射时只能在已证实相同平台和相同子摘要的实例上验收。

### 资源检查和正式计划

从同一目标完整导出的 core/v1 列表生成 `export.json`。保留有效的 `metadata.resourceVersion` 和所有条目，拒绝分页残余。下面的空列表示意只适用于已经确认没有对象的情形。实际条目保留 `metadata.name`、`metadata.namespace`、`spec.limits` 或 `spec.hard`、作用域与 `status.hard/used`。导出及运行事实各自使用独立证据。

```json
{
  "target": "TARGET", "observed_at": "T", "challenge": "Hstart", "evidence": "Hexport",
  "limits": {"apiVersion": "v1", "kind": "LimitRangeList",
             "metadata": {"resourceVersion": "1"}, "items": []},
  "quotas": {"apiVersion": "v1", "kind": "ResourceQuotaList",
             "metadata": {"resourceVersion": "2"}, "items": []}
}
```

```sh
"$D" compare --order "$O" --repo "$APP" --live "$R/live.json" >"$R/compare.json"
"$D" resources --order "$O" --export "$R/export.json" >"$R/resources.json"
"$D" plan --order "$O" --state "$S" --repo "$APP" --live "$R/live.json" \
  --export "$R/export.json" >"$R/plan.json"
```

`plan` 只接受原 `start` 创建的日志。它重算单项检查，拒绝更换起点、客户端工具、目标、检出、受管或实跑基线，另核候选延续起点，要求 `base_left=0`。仅包含原运行提交仍可能漏掉起点独有的开发成果。只演练验收流程时，用不含 `start` 的脱敏完整订单和新目录执行 `"$D" plan --order "$O" --state "$R/practice" --offline`，这种日志永远不能通过 `gate`。无前置回执的单项 `compare` 或 `resources` 使用 `challenge=initial`，不会补写正式计划。

正式 `plan` 与 `gate` 在校验观察之前，先在锁内登记两份输入中可解析的证据摘要。即使一侧错误、另一侧重复或登记后进程中断，也不得重用或互换这些摘要。含重复键或非法数字的输入仍整份拒绝，按上述范围判据登记指定事实。首次受理即固定订单。若计划未通过且订单不变，保留原 `S`、`O` 和 `Hstart`，核实最新 `head` 后重新取得两份新证据，再执行同一条 `plan` 命令。后续计划回执的 `rejected_plans` 包含先前拒绝和中断的次数。变更候选、制品或探针等订单内容须另行复核起点和订单，不能覆盖原日志或借此跳过未决操作。

- `left` 是仅运行提交可达的提交数，`right` 是仅起点或候选可达的提交数。完整遍历提交图后计算对称差，左侧非零即阻断。浅仓、替换引用、grafts、缺提交不能证明覆盖，计数未知。禁用懒加载和协议传输，不 fetch。部分克隆可以使用。覆盖成立后只列两个端点的树，逐个流读去重后的本地 blob 并校验 Git 对象 ID，不打印或落盘内容。端点缺损时保留已知的图计数并阻断。不会遍历所有历史文件。
- `resources` 取适用 Container 和 Pod 约束的交集。按目标 v1.16.14 LimitRanger，`pod` 对应用默认值后的普通容器分别按请求和限制取共同资源键求和，再取常规 init 峰值。最低请求缺项即拒绝，overhead 不能补足。对有 Pod 上限的资源，另行保守核查所有普通容器。缺少任一限制或已知请求、限制合计超过上限时，即使共同键模拟只显示较小的 init 峰值，也会阻断。
- 对有 Pod 比例约束的 CPU、内存或临存，逐个核对普通容器的有效请求和限制。应用默认值后仍缺项时，`violations` 用 `missing_regular_request` 或 `missing_regular_limit` 标明缺口并阻断。即使 init 峰值使 `pod.ratios` 显示合规，也无法据此证明比例满足要求。这是静态检查的保守边界。
- `quota_usage` 独立核算普通容器用量、init 峰值和开销。每个适用配额分别计算 `hard − used − reserve − probe`。先检验计数资源名，再排除无关 PVC 或对象。CPU 精确到毫核，内存和临存精确到字节，比例用有理数。默认值歧义、未知适用性、缺监测值、未支持的探针字段或精度会阻断。仅支持上述临时 Pod 资源模型，不推断可调度性、真实准入、拉取或运行结果。
- 默认只读本地文件。仅在已有授权、已核对原上下文和命名空间时，才可在 `resources`、`plan` 或 `gate` 中将 `--export FILE` 整体换成 `--collect --context "$CTX" --namespace "$NS" --kubeconfig "$CONFIG"`。先在工具外核实 `PATH` 中的受信 kubectl、静态配置绝对路径和上下文到原集群的映射。禁止使用需要登录、执行凭据插件、隐式刷新或跨域代理的配置。工具校验范围参数和返回列表，不解析配置内容，无法证明客户端行为或服务端身份。它只向客户端传递原路径，以 `get --raw` 分别读取 `/api/v1/namespaces/<ns>/limitranges` 和 `resourcequotas`，不发现其他对象、切换上下文、获取凭据、修改权限或输出原文。任何读取不完整即停。

## 验证已获准的服务端预演

先取得正式计划的 `head` 和整秒界限 `admission_after`。等当前 UTC Unix 秒**严格大于**该界限，才可在已有授权下取证。最早可用的观察秒是 `admission_after + 1`。首份原件也须满足此条件，绑定正确的计划无法证明同秒的先后。保留真实的 `observed_at`，在 300 秒内登记。

只接收已有授权下、针对本计划的脱敏服务端 `dryRun=All` 回执。`plan.json` 中的 `order`、`head`、`probe` 和 `baseline.comparison.target` 分别提供下面的 `Horder`、`Hplan`、`Hprobe` 和 `Htarget`。`image` 取目标平台子摘要。独立复核人从受信原件确认实际请求、响应状态和三项投影，不能用订单的预期值回填 `actual`。`evidence` 绑定本次完整复核原件。

```json
{
  "source": "approved-server-dry-run",
  "order": "Horder", "plan": "Hplan", "target": "Htarget", "probe": "Hprobe", "image": "Hnew",
  "dryRun": "All", "status": 201, "observed_at": "T", "evidence": "Hreview",
  "checks": {
    "annotations": {"verified": true, "actual": "Hannotations"},
    "scheduling": {"verified": true, "actual": "Hscheduling"},
    "security": {"verified": true, "actual": "Hsecurity"}
  }
}
```

```sh
"$D" admission --order "$O" --state "$S" --receipt "$R/dry-run.json" >"$R/admission.json"
```

错计划、错目标、403、仅有 201、任一投影未核或与冻结预期不符都会拒绝。每次受理先占用可解析的摘要，撤销先前结论和未用的 `merge` 挑战。拒绝或登记中断后，查看 `status` 的最新 `admission_after`。新回执须有新的独立摘要，且 `observed_at` 必须严格晚于该本机时间界限。同秒或更早的 201 即使晚登记也不能恢复。时钟异常或缺少已授权的新原件时停止，不能自行改时间或重发预演。

`gate` 重放并核对已登记回执，按登记当时判断时效。它只说明预演时的结果，无法证明当前仍可准入。没有回执时不能通过汇总。`dry-run-only` 不证明已实拉、已就绪或业务可用，这些仍须另有实际运行证据和授权。`admission` 不调用客户端、不提交请求。

## 领取、记录和续跑

由独立实例观察生成 `first.json`，其中 `Horder` 来自 `plan.json` 的 `order`。用实际制品和等价性证据填写实例收据。替代实例用新的 `id` 和 `evidence`，其余约束必须相同。始终使用原机同一目录的串行日志。

```json
{"id":"first","order":"Horder","image":"Hnew","suite":"Hsuite",
 "environment":"Henv","fixture":"Hfixture","evidence":"Hfirst"}
```

跨平台时，每个实例收据，包括续领的接替实例，都改用验收平台的实际子摘要并显式提供平台、提交、构建来源和索引。

```json
{"id":"first","order":"Horder","platform":"linux/amd64","image":"Haccept",
 "commit":"Cnew","build":"Hbuild","index":"Hindex","suite":"Hsuite",
 "environment":"Henv","fixture":"Hfixture","evidence":"Hfirst"}
```

`status`、`merge` 和 `gate` 报告验收平台及子摘要。跨平台时**目标平台业务未在这次验收中实跑**。工具不替代现场验证，`target_business_verified` 始终为 `false`。可运行[跨平台与预演回执的正反例](test/test_delivery_admission.py)核实这些边界。

```sh
"$D" status --order "$O" --state "$S"
"$D" claim --order "$O" --state "$S" --instance "$R/first.json" >"$R/claim-1.json"
# 只在成功领取后让已获授权的验收执行器进行该步。用实际观察生成 result-1.json。
"$D" finish --order "$O" --state "$S" --result "$R/result-1.json"
```

例如，页面观察结果采用下面的形状。复制本次领取的 `token`、`case`、`step`、`instance`，从实际观察计算 `actual`，不得回填 `expect`。`token` 仅是本次领取的关联编号。对下一步权限检查分别使用新的领取和结果文件，`actual` 是实测的整数状态码。

```json
{"token":"Hclaim","case":"sample/a+b x=1,ok","step":"page","instance":"first",
 "outcome":"observed","actual":"HobservedState","evidence":"Hresult"}
```

- `observed` 不符合期望或 `failed` 会保留失败记录。`unknown` 记录未知。`withheld` 仅用于已明确停止发送、等待独立未发核准的只读步骤。后三种直接填报的结果令 `actual` 为 `null`。这些停止结果先持久化再非零退出。先看 `status`，不要重复 `finish` 或 `claim`。
- 完全相同的重复回执被拒绝，不改变原结论。同次领取出现不同回执时，日志保留两份事实并置 `conflict=true`，撤销已发挑战，冻结后续领取、完成、续跑、合并和验真。保留现场独立核查，不得改日志或换目录继续。
- 进行中只能核实原操作结果，未核实、结果不明或写入不重放。写步骤的首次领取还须精确指定 `--write-case ID --write-step ID` 并在工具外另行授权。只有确知失败的只读步骤可按下述格式使用 `retry-failed-read`，仅列本步及独立复核依据。
- 在完整用例边界，`resume --instance` 可切换到已证等价的新实例。若页面已经完成、下一笔只读检查为 `withheld`，另传独立核准的 `proof.json`。`checks` 必须按冻结顺序列明本例余下的每一个只读步骤和各自未发证明。缺一条、重复、错序或夹带已完成页面都会被拒绝。
- `not-sent` 和 `retry-failed-read` 均需完整核准声明。独立复核方应对照受控原件提供以下全部字段。`order` 是 `plan` 返回的订单摘要，覆盖候选、制品、套件与冻结顺序。`token` 来自本次 `status.stopped.token`，`instance` 是已核准接替实例的 `id`。顶层 `evidence` 是此次核准原件的独立摘要。工具只接受 `source=independent-review`，拒绝裸摘要、自批声明和错绑定。来源声明必须由外部流程核实，不能凭声明或摘要推断批准人。不要把人员信息放入收据。
- 每一步分别绑定核准的实例。若接替者首步失败，另一实例仅获准重试该步，成功后看 `status` 的 `next.approved_instance`。用 `resume --order "$O" --state "$S" --instance "$R/second.json"` 回到原核准实例，再领取剩余步骤。用例一旦写入成功，本例余下步骤必须在同一实例完成。

```json
{"source":"independent-review","order":"Horder","token":"Hheld",
 "instance":"second","decision":"not-sent","evidence":"Happroval",
 "checks":[{"case":"sample/a+b x=1,ok","step":"deny/1","evidence":"Hunsent"}]}
```

```sh
"$D" resume --order "$O" --state "$S" --instance "$R/second.json" --proof "$R/proof.json"
"$D" claim --order "$O" --state "$S" --instance "$R/second.json" >"$R/claim-2.json"
# 仅执行本次领到的只读检查并记录实际结果。
"$D" finish --order "$O" --state "$S" --result "$R/result-2.json"
```

每个动作都在独占锁内复核原始顺序和事件链。领取落盘并同步尾指针后才返回。日志与目录位置、订单及初始事实绑定。中断、锁冲突或落盘异常先保留现场并核实最新可信 `head`，禁止截尾、改名、复制拼接文件、重建计划绕过未决操作或将状态放在共享网络文件系统。

## 发布前重新核对

```sh
"$D" merge --order "$O" --state "$S" >"$R/merge.json"
# 用本次 challenge 重新取得运行、构建与规则证据。
"$D" gate --order "$O" --state "$S" --repo "$APP" --live "$R/current-live.json" \
  --export "$R/current-export.json" >"$R/review.json"
```

`merge` 从日志重新计算完成集，按完成该项最后一步的实例归属，检查全集、唯一性和顺序，保留历史失败次数。完成后签发一次性 `challenge`。两份新输入都必须带该值、新证据摘要和新观察时间。观察时间必须晚于正式计划的初始事实且不早于本次合并。观察和挑战有效期均为 300 秒，拒绝未来时间。再次合并会替换未用挑战。

`gate` 在锁内消耗挑战，同时占用两侧所有可解析的证据摘要，再核起点延续、Git、镜像、范围、探针和适用资源事实。即使挑战过期、另一份输入无效、事实漂移或配额不足，本次摘要也不能跨轮或交换角色复用。制品、受管镜像摘要不能充当独立证据。`status` 的 `rejected_reviews` 保留拒绝次数。失败后查明原因，保留历史，重新合并并重新取证。候选、制品、范围或初始事实已变时停止并重新评审。

只有通过核验的输入才支撑成功结论。正式计划和每次 `verified` 采用的 `live.evidence`、`export.evidence`，以及这些重检采用的预演外证，均在同一订单内持续参与后续事实冲突检查。更换预演或经过 300 秒不会抹去这段历史。失败、过期或中断的尝试只占用其提交的外证，已登记的事实仍保留。未用于成功重检的预演在被替换后也只保留占用。当前有效预演始终参与核对。

[业务质量检查](ae-assurance-v1.md#业务凭据与事实)还会读本单套件与双审，额外核对执行器、文字预期和观察。既有 v1 订单继续使用原来绑定的工具版本和日志，不改写历史或跨版续跑。

命令输出单个 JSON。退出码 `0` 表示本次命令完成，`1` 表示阻断、输入或存储错误，`2` 表示命令用法错误。只有 `gate` 输出 `review=evidence-consistent` 才表示起点与构建来源、资源与预演回执、验收记录本次一致。所有结果均为 `deployment_authorized=false`，表示工具本身不签发部署授权。按[发布授权与协调](#发布授权与协调)核对已有授权，无需因这个固定值重新申请。

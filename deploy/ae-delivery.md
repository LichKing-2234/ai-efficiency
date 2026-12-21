# AE 平台交付门禁

使用经评审的 `deploy/ae-delivery`，从下单到复核始终固定一份订单。命令只检查证据、记录领取和结果，唯一可选的在线动作是按原范围读取两类资源规则。它不运行探针、不执行用例、不发布。**祖先覆盖、预算足够、验收记录完整都不代表已经获得发布授权。** 保留原有[发布单元合同](../docs/contracts/release-units.md)、实测和人工审批流程。

## 先在本地跑通

使用 macOS 或 Linux、Python 3 标准库、支持 `--no-lazy-fetch` 和 `ls-tree --format` 的 Git。命令从受信工具检出根目录执行。离线测试不需要安装包、容器运行时、集群或 kubectl。

```sh
deploy/ae-delivery version
python3 -IBS -m unittest discover -s deploy/test -p 'test_delivery*.py' -v
```

[完整只读续跑示例](test/test_delivery.py) 中的 `test_full_suite_across_equivalent_instances` 逐次调用真实 CLI。合成仓库和假客户端的[输入构造](test/delivery_support.py)可直接复用。示例冻结 216 个 ID，其中 190 个带特殊字符。首实例完成 22 项和第 23 项的页面步骤，另一个等价实例仅补五个有未发证明的只读步骤和余下 193 项。合并按完整 ID 断言两批完成集大小为 22、194，交集为空。所有响应都是合成数据。

## 下单与信任边界

1. 在工具树外新建本机私有目录 `R`，用 `umask 077`。只放脱敏输入、摘要及本次收据。应用仓库 `APP` 是另一个明确的本地检出根目录。工具不读取应用 HEAD 作为候选。
2. 评审人核对受信工具来源，将 `version` 输出的 `tool` 与批准版本比对。指纹覆盖入口和实现模块。把工具、目标、完整候选提交、该平台实际镜像摘要、套件及顺序、等价环境和夹具一次写入 `order.json`。对照受控原件复核并独立留存订单摘要和每次输出的 `head`。
3. 所有 `H…` 占位符换成 `sha256:` 加 64 位小写十六进制，`C…` 换成 40 位小写提交 ID，`T` 换成整数 UTC Unix 秒。JSON 键不得重复。`suite` 覆盖用例实现和预期语义，`environment` 与 `fixture` 分别覆盖经审定的环境约束和夹具版本。真实实例标识单独记录。`id` 原样比较，允许斜杠、加号、空格、逗号和等号，绝不作为文件名。
4. `evidence` 和 `approval` 是外部可信原件的独立、一次性摘要。观察者对来源、范围、时间、完整性和事实负责，审批人独立确认未发或失败重试证据。工具检查字段、交叉对应和状态转换，无法从摘要证明签发人身份或检测有权同时伪造全部原件和本地日志的人。没有可信原件时停止，不用自填摘要补证。

```json
{
  "version": 1, "tool": "Htool",
  "target": {
    "context": "sample", "namespace": "sandbox", "workload": "server",
    "container": "main", "repository": "example.org/app", "platform": "linux/arm64"
  },
  "candidate": "Cnew", "image": "Hnew",
  "suite": "Hsuite", "environment": "Henv", "fixture": "Hfixture",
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

`expect` 是 HTTP 状态码或按套件约定规范化的页面状态集合摘要。`reserve` 只记尚未包含在 `used` 中且必须先扣除的量，没有时显式写 `{}`。示例内数值仅供离线测试。

## 开发时固定初始事实

由原有受信发布记录、制品来源记录和同一时点的全部运行实例观察生成 `live.json`。以下模板中 `TARGET` 要替换成订单中的完整目标对象。将受管镜像和每个实例的实际镜像核实到同仓库同平台的内容摘要。多架构索引必须先有可信的索引到平台镜像对应证据。标签、短提交、配置中的期望版本或单个样本不足以证明运行事实。

```json
{
  "target": "TARGET", "observed_at": "T", "challenge": "initial", "evidence": "Hlive",
  "managed": {"commit": "Cold", "image": "Hold"}, "replicas": 1,
  "running": [{"id": "one", "commit": "Cold", "image": "Hold"}],
  "build": {"commit": "Cnew", "image": "Hnew"}
}
```

从同一目标完整导出的 core/v1 列表生成 `export.json`。保留有效的 `metadata.resourceVersion` 和所有条目，拒绝分页残余。下面的空列表示意只适用于已经确认没有对象的情形。实际条目保留 `metadata.name`、`metadata.namespace`、`spec.limits` 或 `spec.hard`、作用域与 `status.hard/used`。导出及运行事实各自使用独立证据。

```json
{
  "target": "TARGET", "observed_at": "T", "challenge": "initial", "evidence": "Hexport",
  "limits": {"apiVersion": "v1", "kind": "LimitRangeList",
             "metadata": {"resourceVersion": "1"}, "items": []},
  "quotas": {"apiVersion": "v1", "kind": "ResourceQuotaList",
             "metadata": {"resourceVersion": "2"}, "items": []}
}
```

```sh
set -eu
umask 077
D=deploy/ae-delivery
O="$R/order.json"
S="$R/state"
"$D" compare --order "$O" --repo "$APP" --live "$R/live.json" >"$R/compare.json"
"$D" resources --order "$O" --export "$R/export.json" >"$R/resources.json"
"$D" plan --order "$O" --state "$S" --repo "$APP" --live "$R/live.json" \
  --export "$R/export.json" >"$R/plan.json"
```

`plan` 重算两项检查并创建全新的状态目录。只演练验收流程时改用 `"$D" plan --order "$O" --state "$R/practice" --offline`，这种日志永远不能通过 `gate`。可以单独开发工具、比较图或校验导出，不需要访问真实环境。

- `left` 是仅运行提交可达的提交数，`right` 是仅候选可达的提交数。完整遍历两端提交图后计算对称差，左侧非零即阻断。浅仓、替换引用、grafts、缺提交不能证明覆盖，计数未知。命令禁用懒加载和协议传输，不 fetch。部分克隆可以使用，覆盖成立后还检查两个端点的树和 blob 是否本地可读。缺树或缺 blob 保留已知的图计数并阻断。不会遍历或声称已验证所有历史文件。
- `resources` 逐项取适用 Container 和 Pod 约束的交集，按请求、限制、默认值、普通容器求和、常规 init 峰值和 overhead 计算。CPU 精确到毫核，内存和临存精确到字节，比例用有理数。每个适用配额独立计算 `hard − used − reserve − probe`。不相干的 PVC 或对象计数不计入。默认值歧义、未知适用性、缺监测值、未支持的探针字段或精度会阻断。仅支持上述临时 Pod 资源模型，不推断可调度性、真实准入、拉取或运行结果。
- 默认只读本地文件。仅在已有授权、已核对原上下文和命名空间时，才可在 `resources`、`plan` 或 `gate` 中将 `--export FILE` 整体换成 `--collect --context "$CTX" --namespace "$NS" --kubeconfig "$CONFIG"`。指定可信 kubectl 和已配置好的绝对路径，禁止使用需要登录、执行凭据插件、隐式刷新或跨域代理的配置。工具只向该客户端传递原路径，以 `get --raw` 分别读取 `/api/v1/namespaces/<ns>/limitranges` 和 `resourcequotas`，不发现其他对象、切换上下文、获取凭据、修改权限或输出原文。任何读取不完整即停。

## 领取、记录和续跑

由独立实例观察生成 `first.json`，其中 `Horder` 来自 `plan.json` 的 `order`。用实际制品和等价性证据填写实例收据。替代实例用新的 `id` 和 `evidence`，其余约束必须相同。始终使用原机同一目录的串行日志。

```json
{"id":"first","order":"Horder","image":"Hnew","suite":"Hsuite",
 "environment":"Henv","fixture":"Hfixture","evidence":"Hfirst"}
```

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
- 进行中只能核实原操作结果，未核实、结果不明或写入不重放。写步骤的首次领取还须精确指定 `--write-case ID --write-step ID` 并在工具外另行授权。只有确知失败的只读步骤可按下述格式使用 `retry-failed-read`，仅列本步及独立复核依据。
- 在完整用例边界，`resume --instance` 可切换到已证等价的新实例。若页面已经完成、下一笔只读检查为 `withheld`，另传独立的 `proof.json`。如下例，`token` 绑定被扣留的那次领取，`approval` 覆盖该次决定、接替实例和全部未发检查。`checks` 必须按冻结顺序逐条列明本项剩余的每一个只读步骤和各自未发证明。缺一条、重复、错序或夹带已完成页面都会被拒绝。

```json
{"token":"Hheld","instance":"second","decision":"not-sent","approval":"Happroval",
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

`merge` 从日志重新计算完成集，按完成该项最后一步的实例归属，检查全集、唯一性和顺序，保留历史失败次数。完成后签发一次性 `challenge`。两份新输入都必须带该值、新证据摘要和新观察时间。观察时间必须晚于初始事实且不早于本次合并。观察和挑战有效期均为 300 秒，拒绝未来时间。再次合并会替换未用挑战。`gate` 消耗挑战并重算 Git、镜像、范围、探针和适用资源事实。失败后查明原因，保留历史，重新合并并重新取证，不能重命名初始收据复用。候选、制品、范围或初始事实已变时停止并重新评审。

命令输出单个 JSON。退出码 `0` 表示本次命令完成，`1` 表示阻断、输入或存储错误，`2` 表示命令用法错误。只有 `gate` 输出 `review=evidence-consistent` 才表示三类证据本次一致。所有结果均为 `deployment_authorized=false`。

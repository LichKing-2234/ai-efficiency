# 私有现场适配合同 v1

[私有控制器](ae-private-controller.md)的[固定接口](delivery/field_port.py)只接同一受信工具树的 `deploy/delivery/private_field.py`。入口和模块必须一起核定提交、树、工具指纹与判据。模块常量 `PROTOCOL = "ae-private-field-v1"`。不接受命令行注入模块、回调地址、脚本、测试回包或替身。缺模块在外部预检前停。通用控制器到新隔离集成分支的实际合入提交 `push` 四项完成即停，后续隔离晋级和现场验收须另有受信入口和独立授权。它不会签发平台发布、标签、生产验收或收尾回执。

## 传入和返回

四个函数接收同一 `FieldJob`。它包含 `root`（本单仓外私有目录）、`repo`（应用检出）、`request`（原 flow 请求）、`approval`（本次短期批准）、`accepted`（持久受理）、`config`（`flow.json` 中 `control.field` 按原始字节固定的 `field.json` 对象）。使用 `root / "field"` 保存独立脱敏原件，目录 0700，文件 0600，拒绝链接。不得修改调度、业务、授权或执行日志。

- `perform(job)` 仅在授权范围内首次执行。执行前核时、核目标和实际隔离性，并在任何写入前同步自己的操作意图。按 `accepted.request` 去重。返回结果或 `None`。
- `original(job)` 只查原操作及其原件。丢回复、中断、已受理等待期间使用。没有可核事实时返回 `None`，不能重新实施。明确失败或结果未知应如实返回。
- `wait(job, seconds)` 在单次有界窗口内等待原操作事件，返回值不作证。唤醒后一律调用 `original`。禁止安装定时器或创建自动化。
- `verify(job)` 在授权方独立只读核对实际来源并返回同一结果，不接收拟封印的回包或其摘要。不能直接抄执行日志。

`K = fingerprint(request)`，`P = sha256(wire(approval))`。受理记录含 `request=K approval=P actor operation at`，其中 `operation` 唯一，时间使用 UTC Unix 整秒。审批与原操作须在有效期内开始。结果精确含 `outcome started_at at evidence data`，`outcome` 为 `done`、`failed` 或 `unknown`，`evidence` 是新的本次现场外证摘要。控制器填入 K、P、actor 后独立封印。字段内各项证明仍独立，不能以调度头、受理记录或外层回执代替。开始后长任务的原始完成时间不得重写。

## 动作

私有开单固定 `before=null`。此时先核准本机 Colima 一次性新环境。开单前两步的 `request.v1=null`，尚无 `scope.start`。订单的 `control.local` 和独立批准的 `local` 同为 `{"runtime":"colima","name":"ae-private-<唯一后缀>","volume":"<name>-data","network":"<name>-net","data":"synthetic"}`。外部仓和分支须独立核准。检查只读，核实本机引擎、容量、独占资源名均空闲、网络与卷隔离及旧实例保护。仅在原范围内创建一次，创建前复核状态。必须从新环境实取旧发布的 `before`，不得构造空清单或改写旧实例。两步的 `local` 和 `target` 都逐字核实。`observed_at` 为本次观察时间。

其余请求 `scope` 和 `arguments`、成功 `data` 沿用[原动作表](ae-flow.md#动作与原件)及 [v1](ae-delivery.md)。绑定 `scope.anchor`、`source`、`start`、`candidate`、`tree`、`suite`、`round` 和出现后的 `order`。本轮套件在 `root / ("reviews-" + scope["round"][7:]) / "suite.json"`。

| action | arguments | data |
| --- | --- | --- |
| preflight | local target previous_release | local target observed_at capacity=true isolated=true vacant=true |
| provision | local target previous_release preflight（上一步回执摘要） | local target observed_at before |
| build | implementation repository | repository commit tree build index images |
| inspect-artifact | build | artifact order |
| observe | challenge | live export |
| dry-run | plan probe after | 原服务端预演原件 |
| assign | case step mode | instance |
| measure | case step mode instance token executor assignment | 原 v1 result |
| resume-read | case step mode stopped | instance proof |

`measure` 只向实际测量端交本步，不交预期。写入只能按批准的精确范围执行一次。任何失败、未知、超界、跨环境或不可核实例须保留原件并停在原单。只读续领仍要逐步证明和独立审批。独验、裁定、GitHub 写和 CI 对账由控制器另行负责。

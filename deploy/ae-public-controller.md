# 公开仓隔离演练

本模式只接受 `LichKing-2234/ai-efficiency`（仓库 ID `1205014340`）内**一次独立签发的新单**。仅两条明确核准的新分支、本单普通 PR 和自然检查可公开。所有现场操作沿用[本机接口 v2](ae-private-field.md)，只能访问本单专属的临时 Colima、独立卷和网络、全新合成数据及批准的不可变制品。默认分支 `main` 只读。禁止修改保护、既有 PR 或其他引用，禁止发布、写共享目标和产生额外费用。

[私有策略](ae-private-controller.md)、普通 [flow](ae-flow.md) 和生产 v1 的入口、证据、状态及授权相互独立。不得拿这份合同当作具体执行授权。只有工具及现场端一并审定，真实隔离、计费、访问与可公开性均有依据后，才能受理实单。

## 先核真实起点

- 唯一红版为 [preview.225 构建作业](https://github.com/LichKing-2234/ai-efficiency/actions/runs/50019814678/job/154194865117) 的 `76a0d060a25c8e0ea2570de3b27f08a4ca49e94f`，树 `a192c037f813ae88d33923ce8c8d044b99742c6f`。执行端只读核原运行、作业、首次推送、版本、提交和构建步骤，从内存管道中只解析唯一的构建摘要段。缺原日志、归属错误或与签准索引不符即停。版本名仅核来源。拉取及恢复只准按摘要。
- `previous.json` 使用[原始发布记录](ae-flow.md)的格式。`tag=v0.1.0-preview.225`，`commit` 为红版，`image` 为该版目标平台子摘要，`configuration` 固定真实恢复配置。必须已有独立核验的制品来源和只读权限。用本机实际目标填写订单和前版记录，禁止拿历史现场冒充本次运行。
- `C` 是已经合入、经批准且与实际 `main` 一致的完整工具提交，含现场实现、工作流及测试。`source` 固定其 `commit tree tool criteria` 四值。`D` 位于该受信检出。另用独立、干净、专属的 `APP` 检出。两棵树本地所需对象必须完整，应用的四个核验工位与实施工位共享其 Git 对象库。只在本次允许的全新隔离检出准备起点，不得移动旧工位或改写历史。

以下是有权准备应用检出时的本地操作。`APP` 须已分离检出红版，本机 Git 配置和空钩子目录须经核查。以 Git 对象直接核对内容和模式。`C` 的业务树不会整体复制到演练。

~~~sh
set -eu
umask 077
export GIT_NO_LAZY_FETCH=1 GIT_NO_REPLACE_OBJECTS=1 GIT_TERMINAL_PROMPT=0
RED=76a0d060a25c8e0ea2570de3b27f08a4ca49e94f
test "$(git -C "$APP" rev-parse HEAD)" = "$RED"
test -z "$(git -C "$APP" status --porcelain --untracked-files=all)"
if git -C "$APP" symbolic-ref -q HEAD >/dev/null; then exit 1; fi
git -C "$APP" restore --source="$C" --staged --worktree -- \
  .github/workflows/ci.yml deploy/ae-delivery deploy/delivery \
  deploy/test/delivery_support.py ':(glob)deploy/test/test_delivery*.py'
SEED=$(
  export GIT_AUTHOR_NAME='AE Rehearsal' GIT_COMMITTER_NAME='AE Rehearsal'
  export GIT_AUTHOR_EMAIL=ae-rehearsal@example.org GIT_COMMITTER_EMAIL=ae-rehearsal@example.org
  export GIT_AUTHOR_DATE="$(date +%s) +0000"
  export GIT_COMMITTER_DATE="$GIT_AUTHOR_DATE"
  git -C "$APP" commit-tree "$(git -C "$APP" write-tree)" -p "$RED" \
    -m 'chore(deploy): pin reviewed rehearsal controls'
)
git -C "$APP" checkout --detach "$SEED"
~~~

`main` 订单字段和 `intent.base` 都填 `SEED`。它是红版的单亲后继，唯一变动为上述审定文件。其他工作流和部署测试也必须与批准版本一致。工具复查完整树差异和原始提交头，拒绝业务修复、额外祖先、自定义身份或尾注。实施及每次返修都在本机保留失败原件，只用最终独立核准树生成 `SEED` 的一个直接子提交，沿用上述合成身份和同一 UTC 秒，消息固定为 `fix(rehearsal): apply the reviewed change`。不得把返修前的历史推到公开仓。

## 订单范围与签发

沿用[一次受理](ae-private-controller.md#一次受理)的规范 JSON、仓外目录 `R`、文件权限、五个专属工位、现场主体和动作集合。`flow.json` 仍为 `version=1`，采用 `lane=public-rehearsal`、`before=null`。下表列出相对于[私有 control](ae-private-controller.md#订单的-control)的差异。其余字段和执行限制继续适用。

| 字段 | 取值与核对 |
| --- | --- |
| `version repository_id default` | `2`、上述仓库 ID、`{"ref":"main","commit":"<C>"}`。`scm` 固定为上述完整仓名。实际所有者和操作者 ID 也要签准并分别读回。 |
| `branch integration` | `ae-rehearsal/<随机公开名>/candidate` 和 `ae-rehearsal/<同名>/integration`。公开名 16 至 40 位小写字母、数字或连字符，首位为字母或数字。全新且与私有单号、会话、用户或制品均无关。 |
| `paths repairs` | 签准逐文件路径，限 `frontend/src/` 下非声明的 `.ts`、`.vue` 或 `backend/internal/` 下 `.go` 普通源文件。返修上限 0 至 2。禁止变更工作流、工具和元数据。完整改动另经双审和裁定核实可公开性。 |
| `protection` | 已有严格保护用 `server`。无适用保护时必须另获明确的 `public-exclusive` 授权并证明单一写入者。两者不能互退。 |
| `budget` | `workflow workflow_id runner additional_microusd`。分别取实际 `.github/workflows/ci.yml` 文件摘要、GitHub 工作流 ID、`ubuntu-latest`、整数零。 |
| `red` | `index case step defect`。红版 OCI 索引摘要及冻结 `oracle` 内唯一的只读用例和步骤。`defect` 为核准的原缺陷观测值，取 HTTP 状态码或判据定义的状态向量摘要，必须不同于该步的修复预期。不能用布尔值。 |

`R/requirement.json` 在开单前冻结包括原缺陷在内的全部正反例、测量器身份及逐步预期。初始红版和恢复复验都须实测原缺陷。原有验收及晋级现场均须证明修复。详见[三次现场对照](ae-private-field.md#公开模式的三次现场对照)。

独立授权方先确定受信的 OpenSSH `allowed_signers` 文件 `TRUSTED_SIGNERS`。使用订单、工具及应用目录外的已有规范绝对路径。文件为单行 `ae-rehearsal ssh-ed25519 <完整公钥的标准 Base64>` 加一个 LF，不含选项或注释，不允许组和其他用户写入。`flow.authority` 和 `grant.issuer` 都固定此文件原始字节摘要。不得从订单、实施者或事件取得信任文件。独立持有人在工具外核验签发资格、保管权和访问限制。

`isolation.json`、三份核查记录及 `grant.json` 沿用[同一 S 及时间约束](ae-private-controller.md#首次写入前的隔离依据)，版本均为 2。`grant.mode=public-rehearsal`，`method=policy`，`post_merge=same-digest-verify-restore-close`。一次签发覆盖本次核准动作、预算和每次尝试的独立轮次。授权方对**完整原始 `grant.json` 字节**签发 OpenSSH 签名 `R/grant.sig`，命名空间 `ae-public-rehearsal-v1`。工具只调用 `/usr/bin/ssh-keygen -Y verify`，不领取私钥或自行签发。签名绑定订单、隔离和目标，不能证明持钥人的实际授权资格，输出仍保留 `issuer_authenticated=false`。不能代签 `human`。

## 写入前核查

每份 `isolation-<类型>.json` 的 `original` 必须对应仓外 `isolation-<类型>.evidence` 的原始字节。该脱敏取证文件精确含 `scope inspector kind reference at facts`，前五项逐字对应核查记录，`facts` 等于其 `data`。`fingerprint` 对无尾换行的规范 JSON 计算 SHA-256。独立核查者须保留原始查询、实际授权、限额和应用行为依据。字段一致本身不能证明来源完整。

| 类型 | data 字段与依据 |
| --- | --- |
| `idle` | `refs` 依次是候选和集成短名，`exclusive_actor` 为本单 GitHub 写入者，`through` 覆盖整个有效期。两条引用的 `competing_writers competing_runs retargeters` 均为空数组。证明覆盖同账号并发、可重定向 PR 的协作者和后台操作。无关分支可以另有工作。 |
| `applications` | `workflows hooks external_apps reviewed_events shared_writes paid_reviews`。前两项固定下面两组实时投影的 `fingerprint`。第三项固定外部接收方取证文件的字节摘要。`reviewed_events` 顺序见[事件清单](delivery/public_order.py)中的 `EVENTS`。后两项均为 `false`，未经核实不得签发。 |
| `billing` | `repository_id visibility runner storage_microusd compute_microusd other_microusd`。本公共仓、`public`、上述标准托管运行器，三个金额都必须是整数零。实际存储、第三方审查、网络及制品存取均须核实不增费。 |

`isolation-external-apps.evidence` 精确含 `scope inspector at through workflows hooks effects`。前三项与 applications 核查一致，`through` 覆盖核查有效期。工作流按 ID 升序取 `id path state`，包括动态工作流。仓库钩子按 ID 升序取 `id updated_at active events`，事件名排序，禁止采集 URL 或配置。`effects` 按 `workflows hooks applications organization_hooks` 分组，以十进制 ID 字符串映射到 `not-applicable` 或 `read-only`。覆盖除获准 CI 外的全部工作流、每个仓库钩子及全部实际生效的应用和组织钩子。核实接收端对本单的作用，包括后续事件和隐式自动审查。没有读取权限、清单截断、用途未明、共享写入、泄漏或付费风险均须停。控制器在写前重读可查的工作流与仓库钩子清单，无法从 GitHub 元数据推知外部接收端的实现。

[GitHub 公开仓标准托管计算](https://docs.github.com/en/billing/concepts/product-billing/github-actions)与私有仓余额分别核算。公开模式禁用包缓存、[自动 npm 缓存](https://github.com/actions/setup-node)和检出凭据持久化。四个作业均固定标准 Linux 标签，检出步骤另核[实际托管环境](https://docs.github.com/en/actions/reference/workflows-and-actions/variables)。工作流全文及工具、判据两项版本值都要核对。未获准增加上传、制品、付费运行器或其他输出。

## 启动、恢复与边界

必须由独立 Orca 协调会话在其本人已绑定的专属 Run 内运行。`ORCA_AGENT_SESSION_ID`、`control.coordinator` 和 `run-current --from` 要相符，核返回的 `result.run.id` 与 `consumer_generation`。仅获工人派发、`result.run=null`、代次不符或无权读取均停，不改会话、不查别人的 Run。五个工位须可在该协调身份下正常使用。模型目录只作可用性预检，按[原生派发及时序](ae-private-controller.md#执行与停止边界)另验每一轮实际准入、消息和独立封印。同 UID 仍需独立保管及访问核查。

~~~sh
run_public_rehearsal() {
  "$D" flow --controller --public-rehearsal "$TRUSTED_SIGNERS" \
    --order "$R/flow.json" --anchor "$FLOW_SHA" --grant "$GRANT_SHA" \
    --state "$R/state" --repo "$APP" "$@"
}
~~~

首次授权后只调用一次 `run_public_rehearsal`。前台等待真实事件。查询用 `run_public_rehearsal --status`。仅原进程已中断时才在原有效授权内调用 `run_public_rehearsal --resume`，沿用[原地恢复](ae-private-controller.md#原地恢复)的全部原件和检查点。公开模式回包省略订单、制品和内部摘要，保管方从原私有日志独立保存锚。不得粘贴私有命令输出到 PR 或 CI。

1. 先核[新引用适用规则](https://docs.github.com/en/rest/repos/rules#get-rules-for-a-branch)、经典保护、真实默认头和两条引用的活动、双向历史 PR 与运行。`main` 必须保留管理员约束、四项 Actions 检查和禁止强推、删除。现有主线保护不能推定适用于新分支。候选必须无适用保护。`server` 要求集成分支已有精确的经典严格保护及四项 Actions 检查。歧义模式、额外有效规则集或保护漂移即停。不更改任何规则。
2. 实跑前核独占、工作流、费用、制品和现场。先按签准摘要实测红版。经原生实施、独立评审、一次构建、独立验物、验收与裁定后，才可把控制起点推到集成分支和最终候选推到候选分支。两名初审分别检查全部公开差异，裁定人另在本机报告绑定 `publication={commit,tree,base,paths,diff}`，每次 GitHub 写前重取。路径、提交和新增内容检查只能辅助审查，不能自动证明没有泄密。PR 与合入消息只使用固定文本及公开版本信息。
3. 创建集成分支的初始化推送单独按创建活动核对，作业会跳过，绝不能当作合后检查。仅本单普通 PR 的[测试合并提交](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)可用于首轮。须双亲为控制起点和候选、树与候选相同。合入前复核两条引用、PR、运行、检查套件和真实检出。只调用[锁定头提交的普通 squash](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request)。GitHub 不提供基线原子比较，最后一次读取和写入仍有竞争窗口。不能独立排除其他写入者或重定向 PR 时不得签发或执行。
4. `read-main` 在本模式读真实演练集成头，核 PR、操作者、候选未动、完整活动、唯一父提交为控制起点且树与候选相同。`main-ci` 只接此次 squash 后的独立自然 push。两轮各自核首次运行、工作流 ID、版本、顺序、操作者、四个标准作业及其必需步骤。`backend ae-cli frontend deploy-static` 缺失、跳过、重跑、红灯或复用即停。
5. 仅两轮都通过后，才在原单内晋级同一候选摘要、按原探针实测、另派独验、恢复同一红版摘要和配置并复验，最后核收口及其他资源不变。成功结果为 `public-rehearsal-restored-and-closed`。失败、拒签或写入结果未知时保留现场，只查原操作，不重放、不自动删除公开引用，不代表已恢复或取得部署权限。

[定向合成样本](test/test_delivery_public.py)在临时测试库内替换外部来源，可验证控制链和反例。它不产生任何实跑授权或现场证据。

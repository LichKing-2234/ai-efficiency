# 公开仓隔离演练

本模式只接受 `LichKing-2234/ai-efficiency`（仓库 ID `1205014340`）内**一次独立签发的新单**。仅两条明确核准的新分支、本单普通 PR 和自然检查可公开。所有现场操作沿用[本机接口 v2](ae-private-field.md)，只能访问本单专属的临时 Colima、独立卷和网络、全新合成数据及批准的不可变制品。默认分支 `main` 只读。禁止修改保护、既有 PR 或其他引用，禁止发布、写共享目标和产生额外费用。

[私有策略](ae-private-controller.md)、普通 [flow](ae-flow.md) 和生产 v1 的入口、证据、状态及授权相互独立。不得拿这份合同当作具体执行授权。只有工具及现场端一并审定，真实隔离、计费、访问与可公开性均有依据后，才能受理实单。

## 同一单的输入顺序

| 时点 | 责任与交接 |
| --- | --- |
| 受理前准备 | 准备端在仓外组装本单 `requirement.json previous.json field.json`、两条精确新引用、已审定工具四值、干净 `SEED`、专属工位与 `flow.json`。原始字节摘要为 `FLOW_SHA`。这一步不写 GitHub 或现场，不需要候选提交、候选制品、PR 编号、未来 CI 或恢复结果。 |
| 范围核验 | 独立核查者按 `FLOW_SHA`、默认头、两条引用、版本、预算和本机目标组成的 `S` 取证，交付下述隔离索引、核查记录和原件。仅有准备端自报或无权查明接收端用途时停止。 |
| 一次签发 | 独立授权方核验原件和资格，在工具外签发 `grant.json grant.sig`。保管方独立交付 `GRANT_SHA` 和信任文件位置。准备端、实施者和控制器均无代签权。 |
| 受理和执行 | 由本单真实协调会话调用下述入口一次。控制器核对已知执行主体与签发、核查身份不重叠。原生工人的真实身份在每次派发后再验。策略对端按请求逐项限时核准，执行对端只认原受理。实际原件随动作产生，核准对端重读后封印。正常路径不接收人工逐步回填。 |
| 合后和恢复 | 只在同单 PR、单亲同树的集成头及该头自然 push 全数核实后进入[现场接口](ae-private-field.md)。原授权同时覆盖验物、晋级、独验、原红版恢复与收口。只凭原目录和相同授权续接。 |

## 先核真实起点

- 唯一红版为 [preview.225 构建作业](https://github.com/LichKing-2234/ai-efficiency/actions/runs/50019814678/job/154194865117) 的 `76a0d060a25c8e0ea2570de3b27f08a4ca49e94f`，树 `a192c037f813ae88d33923ce8c8d044b99742c6f`。执行端只读核原运行、作业、首次推送、版本、提交和构建步骤，从内存管道中只解析唯一的构建摘要段。缺原日志、归属错误或与签准索引不符即停。版本名仅核来源。拉取及恢复只准按摘要。
- `previous.json` 使用[原始发布记录](ae-flow.md)的格式。`tag=v0.1.0-preview.225`，`commit` 为红版，`image` 为该版目标平台子摘要，`configuration` 固定真实恢复配置。必须已有独立核验的制品来源和只读权限。用本机实际目标填写订单和前版记录，禁止拿历史现场冒充本次运行。
- `C` 是已经合入、经批准且与实际 `main` 一致的完整工具提交，含现场实现、工作流及测试。`source` 固定其 `commit tree tool criteria` 四值。`D` 位于该受信检出。另用独立、干净、专属的 `APP` 检出。两棵树本地所需对象必须完整，应用的四个核验工位与实施工位共享其 Git 对象库。只在本次允许的全新隔离检出准备起点，不得移动旧工位或改写历史。

### 受信交付文件

批准版本必须包含以下完整集合。工具按 [Git 对象、路径和模式](delivery/assurance.py)核对受信检出，再按[精确覆盖差异](delivery/public_order.py)核对应用起点。清单由已审定的 `C` 提供，订单、候选或通知不得提供路径扩展。

- `.github/workflows/ci.yml`、`deploy/ae-delivery`、`deploy/delivery`、`deploy/test/delivery_support.py` 及同级全部 `test_delivery*.py`。其余工作流和部署测试必须已经与 `C` 一致。
- 当同树现场端或其测试使用 `deploy/isolated` 时，受信提交还须包含 `deploy/delivery/isolated-v1.json`。这个对象只有 `version=1`、`runtime` 和 `tests`。后两项均为非空对象，键为**直接子文件名**，值为原文件字节的 `sha256:` 摘要。`runtime` 精确列出 `deploy/isolated` 中的 Python 模块与 SQL 文件，至少一个 Python 模块。只允许 `__init__.py` 或以小写字母开头、主体为小写字母数字和下划线、后缀为 `.py` 或 `.sql` 的文件。`tests` 精确列出 `deploy/test/test_delivery_isolated*.py`，星号只取小写字母、数字和下划线。
- 两组文件必须为普通非可执行 UTF-8 文本。拒绝缺件、混版、额外文件或目录、链接、二进制及越界路径。`AE_TOOL` 绑定清单字节和每份运行文件，`isolated/` 前缀防止同名模块相互覆盖。清单也固定对应测试字节。受信人要逐件查明实现和数据均可公开，不得夹带现场记录、私有配置或业务修复。
- [一次受理入口](ae-intake.md)只运行于工具检出 `C`。其中 `deploy/delivery/intake-v1.json` 是纳入 `AE_TOOL` 的字节清单，`runtime` 和 `tests` 的键相对 `deploy`，值为 SHA-256。仅该清单随既有控制目录进入应用树。禁止把 `ae-intake`、`ae-intake-peer`、`intake/` 或受理说明叠入应用。普通工具 CI 核清单并走合成前台链，公开演练 CI 核应用侧排除边界。
- [本机现场实现](ae-isolated.md)随 `deploy/delivery/private_field.py`、[精确清单](delivery/isolated-v1.json)和对应测试在同一工具树内核定。任一依赖变化均需重新核清单、工具与 CI 固定值。仅按实际合入的同版主线重新审批。

已由[受理端](ae-intake.md)登记的单由程序完成下列操作，不要另建应用或重复检出。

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
if test -f "$APP/deploy/delivery/isolated-v1.json"; then
  git -C "$APP" restore --source="$C" --staged --worktree -- deploy/isolated
fi
SEED=$(
  export GIT_AUTHOR_NAME='AE Rehearsal' GIT_COMMITTER_NAME='AE Rehearsal'
  export GIT_AUTHOR_EMAIL=ae-rehearsal@example.org GIT_COMMITTER_EMAIL=ae-rehearsal@example.org
  export GIT_AUTHOR_DATE="$(date +%s) +0000"
  export GIT_COMMITTER_DATE="$GIT_AUTHOR_DATE"
  git -C "$APP" commit-tree "$(git -C "$APP" write-tree)" -p "$RED" \
    -m 'chore(deploy): pin reviewed rehearsal controls'
)
git -C "$APP" checkout --detach "$SEED"
test -z "$(git -C "$APP" status --porcelain --untracked-files=all)"
git -C "$APP" diff --exit-code --quiet "$RED" "$SEED" -- . \
  ':(exclude).github/workflows/ci.yml' ':(exclude)deploy/ae-delivery' \
  ':(exclude)deploy/delivery' ':(exclude)deploy/isolated' \
  ':(exclude)deploy/test/delivery_support.py' ':(exclude,glob)deploy/test/test_delivery*.py'
~~~

在只含受信 Python、Git 和本次检出的隔离验证环境中，以下只读命令检查导入和工具来源，不启动控制器或现场端。`AE_TOOL` 取独立审定的值。测试模块必须能从起点自身导入，禁止使用源工位、用户包或 `PYTHONPATH` 补件。

~~~sh
python3 -IBS -c '
import importlib, pathlib, sys, sysconfig
root = pathlib.Path(sys.argv[1]).resolve()
tests = root / "deploy/test"
sys.path.insert(0, str(tests))
for path in sorted(tests.glob("test_delivery*.py")):
    assert pathlib.Path(importlib.import_module(path.stem).__file__).resolve() == path
from delivery.assurance import check_source
from delivery.common import tool_version
assert tool_version() == sys.argv[2]
check_source(dict(commit=sys.argv[3], tree=sys.argv[4]))
stdlib = pathlib.Path(sysconfig.get_path("stdlib")).resolve()
for module in tuple(sys.modules.values()):
    if getattr(module, "__file__", None):
        path = pathlib.Path(module.__file__).resolve()
        assert path.is_relative_to(root) or path.is_relative_to(stdlib)
' "$APP" "$AE_TOOL" "$SEED" "$(git -C "$APP" rev-parse 'HEAD^{tree}')"
~~~

`main` 订单字段和 `intent.base` 都填 `SEED`。它是红版的单亲后继，唯一变动为上述审定文件。其他工作流和部署测试也必须与批准版本一致。工具复查完整树差异和原始提交头，拒绝业务修复、额外祖先、自定义身份或尾注。实施及每次返修都在本机保留失败原件，只用最终独立核准树生成 `SEED` 的一个直接子提交，沿用上述合成身份和同一 UTC 秒，消息固定为 `fix(rehearsal): apply the reviewed change`。不得把返修前的历史推到公开仓。

首次 `flow --controller` 时，`APP` 仍须干净分离在上述 `SEED`。在授权和受理之前由外层执行[只读编译](ae-isolated.md#外层一次受理的只读编译)，核验 `APP HEAD = main = intent.base = SEED`，保留工具和应用各自的身份。编译不产生批准或候选。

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
| `applications` | `workflows hooks external_apps reviewed_events shared_writes paid_reviews`。前两项固定下面两组实时投影的 `fingerprint`。第三项固定外部接收方取证文件的字节摘要。`reviewed_events` 顺序见[事件清单](delivery/public_order.py)中的 `EVENTS`。`shared_writes` 按字典序列出每个实际写记录的 `组/ID`，包括 `platform/notifications`，不重复，逐项对应下表。`paid_reviews=false`。 |
| `billing` | `repository_id visibility runner storage_microusd compute_microusd other_microusd`。本公共仓、`public`、上述标准托管运行器，三个金额都必须是整数零。实际存储、第三方审查、网络及制品存取均须核实不增费。 |

`isolation-external-apps.evidence` 精确含 `scope inspector at through workflows hooks effects`。前三项与 applications 核查一致，`through` 覆盖核查有效期。工作流按 ID 升序取 `id path state`，包括动态工作流。仓库钩子按 ID 升序取 `id updated_at active events`，事件名排序，禁止采集 URL 或配置。`effects` 必须有 `workflows hooks applications organization_hooks platform` 五组。前四组使用十进制 ID 字符串，逐项覆盖除获准 CI 外的工作流、仓库钩子及实际生效的应用和组织钩子。只有无关或纯读取的项可分别填 `not-applicable` 或 `read-only`。平台组只含 `notifications`。

### 公开事件的有限写入

通知与既有服务留存均产生记录。每个这样的条目分别含 `mode receiver purpose events behavior cost`，独立登记在 `shared_writes`。不得把留存归入只读。`events` 只准按顺序选取 `pull_request.opened`、`pull_request.closed-merged` 的非空子集，指签准两条精确引用之间本单唯一 PR 的开启及合入关闭。预先核的是事件范围，实际编号由执行端在开 PR 后固定。其他公开事件即使可见，也未获留存授权。

| 组和模式 | 接收者与唯一用途 | 允许产生的记录 |
| --- | --- | --- |
| `platform/notifications`，`platform-notification` | `receiver=github.com`，`purpose=notify-subscribers` | `notification` |
| `hooks`、`applications` 或 `organization_hooks`，`passive-retention` | `receiver` 为既有接收者身份的独立摘要，`purpose=public-pr-statistics`。仓库钩子还必须已启用且订阅 PR 事件。 | `public-event-record` |

`behavior` 与 `cost` 分别固定 `isolation-<组>-<ID>-behavior.evidence` 和 `isolation-<组>-<ID>-cost.evidence` 原始字节摘要。两份都含 `scope inspector at through group id mode receiver purpose events source reference facts`。前四项与外部取证文件相同，中间六项与分组及接收方条目相同。`reference` 为独立、唯一且可追溯的来源编号，8 至 128 个 ASCII 字母、数字、下划线或连字符。

- 行为原件来自 `github.com` 或对应的 `receiver-policy`。`facts` 含 `effective_since configuration payload writes business_writes follow_ups other_events`。已生效时间严格早于本次核查，`configuration` 固定实际通知规则或已部署接收规则的摘要。`payload=public-pr-metadata`，`writes` 是表中唯一记录名组成的单元素数组。后三项均为空数组。
- 费用原件来自 `billing`，`facts` 含 `account tariff additional_microusd paid_actions`。计费主体及生效费率分别用独立摘要固定，本单所有增量费用为整数零，付费动作列表为空。

独立核查者须能复查生效配置、实际接收者、授权、计费来源和作用范围，签发方核查后才签字节锚。控制器在写前重读实时工作流和仓库钩子清单，无法从 GitHub 元数据或本机声明推知外部实现。缺访问权、原件、授权或完整清单，存在主动同步、业务写入、后续任务、隐式评审、泄漏或额外费用风险时，一律在写入前停。不得新建或调整订阅。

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

首次授权后只调用一次 `run_public_rehearsal`。前台在等待事件和只读对账期间仍持有订单排他锁。`run_public_rehearsal --status` 同样须先通过本机输入核验并取得锁。已有持锁者时立即返回 `flow-busy`，不能查看实时进度或接管。原进程已退出且初始化完成后，`--status` 只回放已保存状态，不重连远端、不领取动作。只有初始化前缀时返回 `missing-flow-state`，缺少初始化绑定时返回 `missing-native-history`。仅原进程中断且原授权仍有效时才调用 `run_public_rehearsal --resume`，沿用[原地恢复](ae-private-controller.md#原地恢复)的全部原件和检查点。公开模式回包省略订单、制品和内部摘要，保管方从原私有日志独立保存锚。不得粘贴私有命令输出到 PR 或 CI。

1. 先核[新引用适用规则](https://docs.github.com/en/rest/repos/rules#get-rules-for-a-branch)、经典保护、真实默认头和两条引用的活动、双向历史 PR 与运行。`main` 必须保留管理员约束、四项 Actions 检查和禁止强推、删除。现有主线保护不能推定适用于新分支。候选必须无适用保护。`server` 要求集成分支已有精确的经典严格保护及四项 Actions 检查。歧义模式、额外有效规则集或保护漂移即停。不更改任何规则。
2. 实跑前核独占、工作流、费用、制品和现场。先按签准摘要实测红版。经原生实施、独立评审、一次构建、独立验物、验收与裁定后，才可把控制起点推到集成分支和最终候选推到候选分支。两名初审分别检查全部公开差异，裁定人另在本机报告绑定 `publication={commit,tree,base,paths,diff}`，每次 GitHub 写前重取。路径、提交和新增内容检查只能辅助审查，不能自动证明没有泄密。PR 与合入消息只使用固定文本及公开版本信息。
3. 创建集成分支的初始化推送单独按创建活动核对，作业会跳过，绝不能当作合后检查。仅本单普通 PR 的[测试合并提交](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request)可用于首轮。须双亲为控制起点和候选、树与候选相同。合入前复核两条引用、PR、运行、检查套件和真实检出。只调用[锁定头提交的普通 squash](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request)。GitHub 不提供基线原子比较，最后一次读取和写入仍有竞争窗口。不能独立排除其他写入者或重定向 PR 时不得签发或执行。
4. `read-main` 在本模式读真实演练集成头，核 PR、操作者、候选未动、完整活动、唯一父提交为控制起点且树与候选相同。已确认合入但[活动索引](https://docs.github.com/en/rest/repos/repos#list-repository-activities)暂缺时，只在原收件窗口内按同一请求只读对账。必须等到原创建记录和唯一不同 ID 的 `pr_merge` 同时匹配。`main-ci` 只接此次 squash 后的独立自然 push。两轮各自核首次运行、工作流 ID、版本、顺序、操作者、四个标准作业及其必需步骤。按[自然 CI 原件迟到](ae-private-controller.md#自然-ci-原件迟到)规则，在下一次读取前固定列表或详情中最先核实的完成记录。排队和监听唤醒本身都不能证明完成。运行索引、详情或 `backend ae-cli frontend deploy-static` 暂缺时仅在原时窗内自动重查。四项齐全后以最后作业完成时间核收件和独立封印。逾期、跳过、重跑、红灯、漂移或复用即停。
5. 仅两轮都通过后，才在原单内晋级同一候选摘要、按原探针实测、另派独验、恢复同一红版摘要和配置并复验，最后核收口及其他资源不变。成功结果为 `public-rehearsal-restored-and-closed`。失败、拒签或写入结果未知时保留现场，只查原操作，不重放、不自动删除公开引用，不代表已恢复或取得部署权限。

公开模式沿用[合入、读回和推送的时钟](ae-private-controller.md#合入读回和推送的时钟)。两次建分支、开 PR 和合入都在本地启动写命令前核短期批准。平台可在短许可到期时或之后完成已按时启动的写入。合入以原 `issued` 记启动，以匹配的 `merged_at` 记完成，仍须满足本单独占、公开范围、版本和保护要求。丢失回包只能按原意图查证。

活动秒可晚于 `merged_at`。同一 `read-main` 任一端等过活动，原合入时间加 300 秒的上界即固定，补齐、重启和重取封印均不能延期。首次即读到完整历史的独立读回按本次核完原件的时刻起算。运行很久的自然 push 仍按本轮最后作业完成时间核验。收件截止秒可收齐，前提是该秒仍早于原订单到期秒。即使前一秒已独立封印，flow 在订单到期秒也不能首次记入 `received` 或创建后继请求。缺件且等待已耗尽时由该端持久记下拒绝，同秒重开也不能改判。

两端共用[GitHub 读取失败规则](ae-private-controller.md#github-读取失败)。权限拒绝、认证失败、限流或无法分类的错误立即停止。`gh run watch` 即使退出 0 或超时也要核对两路输出。仅识别本次运行的正常紧凑进度及完成提示，无前缀的证书错误或混杂诊断不得触发后备读取。干净唤醒须重核同一运行的真实结论。已固定完成事实的运行遇到单一可辨的短时读取故障时，两端仅能在原窗口内核对同一 ID。

执行端按本帧的作业位置核对多行注释。显示的分支名或注释中提到认证、限流和 HTTP 测试本身不构成拒绝。完整请求错误出现在注释中时，无法分辨引用与命令诊断，仍须停止。截断、混杂或权限不足也不得唤醒。批准方独立核原件，同一请求重开不得消除任一端已记录的拒绝。

驱动、执行和独立批准都遵守[同一请求的停止与恢复](ae-private-controller.md#同一请求的停止与恢复)。原单已受理后，驱动换轮或重开时首次判定订单到期，也须在持锁期间先记下停点再返回。已记录拒绝或无效原件后，`--resume` 不能再次查询以改判、继续写入或补签。合入事实、原始终态和拒绝时刻分别留在私有日志。仅丢回包或干净中断时，按原身份、版本、时窗和写意图核对原件。不得把日志、订单或授权信息放入公开材料。

[定向合成样本](test/test_delivery_public.py)在临时测试库内替换外部来源，可验证控制链和反例。它不产生任何实跑授权或现场证据。

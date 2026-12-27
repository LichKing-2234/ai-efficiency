# 隔离演练现场接口

[固定桥接模块](delivery/private_field.py)给 [AE flow](ae-flow.md) 的原生控制器提供 `ae-private-field-v2`。每次只处理一个已受理的 `FieldJob`，不提供独立运行入口、后台任务、任意命令或审批服务。导入不会访问 Docker、浏览器或 GitHub。原有 `test`、`handoff`、[生产 v1 门禁](ae-delivery.md)和[软件质量检查](ae-assurance-v1.md)各自保留原语义。

公开演练使用同一提交中的[公开控制器](ae-public-controller.md)、[现场合同](ae-private-field.md)和[受信清单](delivery/isolated-v1.json)。只有经独立审定、已合入且仍对应真实主线的工具才能用于受理。软件离线检查不产生现场授权。

- `lane=public-rehearsal`、`control.version=2`、`grant.mode=public-rehearsal`。仓库固定为公开主仓，两条新引用共用与订单无关的随机公开名，分别为 `ae-rehearsal/<name>/candidate` 和 `ae-rehearsal/<name>/integration`。只允许前者向后者 squash。`main` 只读，固定于受信工具提交 `C`。旧 `lane=private` 的线格式与授权不互通。
- `flow.main=intent.base=SEED`，它是未修版的单亲后继，只含控制器核准的工具、工作流和测试。候选直接接在 `SEED` 后。合后提交必须与候选同树、同一父提交，禁止将已修主线当作未修起点。
- 控制器核验公开引用、独占权、授权与零额外费用。仅获准代码、演练 PR 和脱敏检查日志可公开。全部现场输入、镜像、数据、临时身份和原件都在本机。现场模块没有 GitHub 写入或发布能力。

## 控制器交接

`FieldJob(root, repo, request, approval, accepted, config)` 沿用控制器原类型。`root` 是本单仓外私有目录的规范绝对路径，`repo` 是独立应用检出。实际角色认证、流程顺序、两条通道、签发与封印、GitHub 和 Orca 动作均由受信控制器负责。现场端只读本单核准输入、当前请求的首次执行标记和必要的现场原件。验物方核对已冻结的套件，实测方不读其他角色的评审材料或套件预期。

| 接口 | 实际行为 |
|---|---|
| `validate(config, site, actors)` | 只读核对本地受信树、角色分离、配置、目录身份、公开制品坐标与计划容量。新环境的磁盘与引擎在创建后核实。只以 `True` 放行，不创建资源。 |
| `perform(job)` | 核对 `grant.json`、完整批准、受理、`native/jobs/<K>/issued.json` 所属操作和时限。持久化意图与唯一占用后才可执行。 |
| `original(job)` | 只按原请求、原操作和原件重建同一结果，保留原时间。无终态原件返回 `None`，有冲突就停。 |
| `wait(job, seconds)` | 在 1 至 300 秒内等待原件目录事件，返回后由控制器再查 `original`。无可等待的来源即停。 |
| `verify(job)` | 核准方重开来源并独立推导结果。对照存储、已退出的构建器、当前容器或探针原始事件，不重放业务动作。 |

`K` 为请求规范 JSON 的 `fingerprint` 去掉 `sha256:`。原件锚直接对原始字节取 SHA-256。模块写入的 JSON 帧末尾有 LF，事件逐行保留 LF。返回值精确含 `request approval actor operation outcome started_at at evidence data`。`operation` 只随现场原件回填，控制器将其核对后移除，再取正式终态帧摘要。`evidence` 指向 `root/field/<K>/original`，该索引按文件分别固定原始观测、开始意图和失败材料，最大 4 MiB。目录 0700、文件 0600，拒绝链接。原件与占用均只追加，临时合成凭据不入回执。

### 冻结输入

#### 外层一次受理的只读编译

批准方在第一次 `flow --controller` 之前调用 [read_intake](delivery/private_field.py)。它只读取固定字节、目录身份和 Git，返回内存中的待核材料。不写文件、不取物、不访问代理、不测宿主、不签发。库不寻找调用方的配置或真实身份。用 `python3 -IBS`，仅把独立核定的 `C` 检出的 `deploy` 绝对路径置于 `sys.path[0]`。

~~~python
from delivery.private_field import read_intake
result = read_intake(root=R, repo=APP, source=source, references=references, originals=originals)
~~~

[一次受理端](ae-intake.md)在登记前先通过 `intake_inventory` 和 `check_intake_materials` 核九件既有原件与已冻结的设置。待实际专属工位及预算可用后自动补入计划并调用上面的五参数接口。四件输入安装后、签发前，独立策略端以相同五个关键字调用 `delivery.private_field.verify_intake`，只读复编并逐字节比对这四件，另核恢复摘要。只有复编可使用只读目录。首次编译和现场动作仍核原写能力。

- `R` 与 `APP` 均为规范绝对 `pathlib.Path`。`R` 是本单已保留的仓外私有目录，属当前受托人，权限 0700，须足够短以容纳本单 Unix 套接字。已有 `grant.json`、现场、执行链或状态目录即停。已受理的单只能由控制器按原件恢复。
- `source` 恰含 `commit tree tool criteria`。先从外部审定记录取得这四项，核对真实主线、工具检出和 CI 两个固定值。按[受信起点](ae-public-controller.md#受信交付文件)先核干净分离的历史红版，覆盖获准路径后生成唯一单亲 `SEED`。`APP` 和工具检出分离。调用及首次进控制器时 `APP HEAD = plan.seed = flow.main = intent.base = SEED`，`control.default.commit = source.commit = C`。
- `references` 与 `originals` 是相同十个键的字典。前者由独立保管人提供各份原件的 SHA-256，后者为逐份未改写的 `bytes`，每件大于零且不超过 4 MiB。七个公开发行键为 [PROBE_INDEX 和六个 PYPI 值](isolated/public_inputs.py)，保留上游原始字节。另三件如下，均为 `delivery.flow.wire` 规范 JSON 字节，含末尾单个 LF，各含 `version=1` 和上述同版 `source`。缺失判据、版本冲突、摘要不符或发件人未核实时不得继续。

| 其余键 | 除 `version source` 外的完整字段 |
|---|---|
| `plan.json` | `seed order control clients limits vm bounds operations`，可选 `egress`。`order` 恰含 `id node release authority`，`authority` 取外部可信签发人文件的字节摘要。`control` 遵循[私有字段](ae-private-controller.md#订单的-control)和[公开差异](ae-public-controller.md#订单范围与签发)，去掉由库计算的 `version repository_id default requirement field red`。两条公开引用、人员和主体、工作流摘要与 ID、费用零增量、资源与能力由授权方先查实。`clients limits vm bounds operations` 见下文。 |
| `previous-source.json` | `origin platform index child revision`。`origin` 精确等于 [policy.RED](isolated/policy.py)，`platform=linux/arm64`。独立保管方从原构建记录及受核发行元数据取得不可变索引、该平台子摘要和前版标识。配置、实际程序和运行事实不得预填。 |
| `oracle.json` | `inspector description requirements cases bindings red directory selection`。`inspector` 是独立判据保管主体的摘要。`description requirements cases` 用[实测与独立判定](#实测与独立判定)定义的完整格式。`bindings` 恰含 `candidate promoted`。`red` 恰含 `case step defect`，由库从候选映射选出同一条只读步骤。`selection` 来自[编号动作的业务谓词](#编号动作的业务谓词)的同版预编译。独立判据须给出全部应判关系的预期，包括与修复预期不同的红版观测。不给默认阈值。 |

只核冻结键时用 [frozen.read_keys](isolated/frozen.py) 的关键字参数 `originals`、`references`。分别给出 `keys.json`、`race-steps-702.jsonl` 和 `aux-6.json` 的原始字节及独立摘要。检查有序键摘要、连续组和步号、到达代次排列、附测顺序与零写入约束。没有动作表时 `items` 和 `observed` 都为空值，不产生验收计数。

完整编译还需要 `inputs-210.jsonl roles-inputs.json constraints-inputs.json cold-entry-inputs.json red-recovery-inputs.json fault-operations.json` 六份同版数据。独立保管方先核每份来源和原始字节。用于核查的外部脚本不传给模块，也不执行。九份数据只进入 `oracle.json.directory`，外层仍为上述十件。以下片段只在内存中核结构，不接受路径或命令。

~~~python
from isolated.directory import read_actions
compiled = read_actions(originals=raw_by_name, references_by_name=independent_pins)
~~~

`raw_by_name` 是上述九个文件名到 `bytes` 的字典，`independent_pins` 是同键的独立 SHA-256 引用。返回的 `definitions` 逐条列出 `stable_id logical_key probe parameters`。候选按常规项 1 至 209、六项独立附测、最后一次显式保存排列。`listing` 的每组状态紧跟所在主项，步号从 0 开始。共 210 项、180 组的 702 态和另列 6 附测，`observed=None`。`program` 固定定义和九份摘要，`pins` 固定各有序键和到达代次。软件按有限动作、数字参数、角色、顺序和权限校验，独立方仍须核实完整文字与来源。

`oracle.json.directory={references,originals,mapping}`，前两项为同一摘要表和能逐字节还原的 UTF-8 原文字符串表。`mapping` 依 `definitions` 的顺序给出 216 条 `{case,step,stable_id}`。每项将自己的 `case step` 与对应定义的 `probe parameters` 合成 `bindings.candidate` 的一条映射。组中各态属于一次动作，不拆成独立请求。独立方另外提供判据、红版和晋级映射。脱敏动作及其摘要没有验收结论或写权限。

签发人单独核准 `plan.json.operations={program,controls,switch,restore,save}`。`program` 必须对应同一份编译结果，`controls` 按 [ALTER](isolated/directory.py) 顺序列出允许的五种受控操作。三个整数上限均为 1，只适用于候选的对应步骤。任何缺项或冲突都在受理前停止。受理后各项仍需控制器的有效短时批准。重开根据冻结的键、操作及原件逐项复核，不能凭总数或新传入的操作补齐。

`result["files"]` 只有 `flow.json requirement.json field.json previous.json` 四个文件名及对应原始字节。`anchors` 是同键摘要表。`recovery` 是拟恢复配置字节，摘要等于前版记录的 `configuration`。`matrix` 分列计划检查点、乱序组、状态、附测及故障注入计数，`budget` 是三处容量的峰值估算。`deployment_authorized` 始终为 `False`。控制器持有人独立核查来源、身份、保管权限、判据和摘要，独占落盘后再按原流程取证、签名和受理。库不生成 `grant`、隔离证明、批准、候选、验收收据或裁定。

`delivery.common.Blocked.reason` 只报告停因。例如 `unanchored-intake-original` 表示原件缺失或摘要不合，`mixed-intake-version` 表示批次混版，`unclean-intake-seed` 表示应用起点不符，`incomplete-directory-matrix` 表示分母不全，`wrong-application-suite` 表示次序或读写类型不合。独立角色必须先提供完整原件，调用方不能用成功布尔值代替。[sample](test/test_delivery_isolated_intake.py) 只在离线测试中展示参数形状，不能作为实单来源。

工具签入的 `private_field.py` 在加载实现前按受信 Git 树逐字节核对 `deploy/isolated` 下全部 Python 和 SQL。`policy.software()` 对同一组文件名及其字节摘要的映射取 `fingerprint`。控制器、桥接、实现和测试必须在同一受信版本上重新核定。配置不能选择代码、镜像标签、用户、命令、测试页面、端点或外部注册表。

`site` 取控制器中原样的 `local field capacity`。`local.name` 为本单独有的 `ae-private-<后缀>`，后缀 8 至 40 位小写字母、数字或连字符，首位为字母或数字。`runtime=colima`，`data=synthetic`，卷名和网络名分别加 `-data`、`-net`。`target.context`、`target.namespace` 均为该名称，工作负载 `ae`，容器 `app`，仓库字段 `ae-p1.invalid/<name>` 只作本地制品标识。`target.platform` 与原生平台一致。这些是预先固定的逻辑目标，受理前无需任何演练实例。

`field` 固定 `field.json` 的实际字节摘要。其字段如下。

| 字段 | 限定 |
|---|---|
| `version adapter` | 整数 2 和上述现场软件指纹。 |
| `custody` | `root`、`location=delivery.flow.directory(root)`、`actors=fingerprint(field_actors)`。控制器和现场端共用 [FIELD_SEPARATIONS](delivery/private_order.py) 核对各动作的独立主体。 |
| `clients` | 键恰为 `docker colima limactl buildx compose`，逐项固定本机受信工具文件的 SHA-256。Lima 随 Colima 依赖提供。 |
| `limits` | 容量参数，单位为字节。每类镜像都需要独立的传输、展开上界，另见下节。 |
| `inputs` | 只有 `previous={index,child,reproduce}`。`index`、`child` 分别固定公开原索引与唯一 `linux/arm64` 子摘要。`reproduce={origin:policy.RED,storage:"local-oci"}`。 |
| `prepare` | 本单冻结的准备策略和公开来源，仅允许下表字段。 |
| `bindings` | `red candidate promoted` 各自有序的冻结步骤映射，具体格式见“实测与独立判定”。 |

这里的摘要均形如 `sha256:` 加 64 位小写十六进制。准备使用 `isolated.preparation.validate_plan(config, site["capacity"])` 做纯输入检查，`preparation.recovery(config, local)` 产生恢复配置的确切字节。以上函数不发起现场动作。旧版已有引擎的配置另用 `engine backing helpers`，仅用于兼容既有记录和原私有路径。公开演练不能据此访问默认引擎。新单拒绝混入这些字段、预填程序摘要、凭据、任意 URL、脚本或未来回执。

#### 开单前由独立来源固定

| `prepare` 字段 | 精确来源及约束 |
|---|---|
| `version authority` | 整数 `1` 和字符串 `anonymous-public-read-create-private-vz-retire-owned`。这两个字段描述被审定的动作范围，不能单独授权。 |
| `vm` | `{cpu,memory,root,data}` 四个整数，分别表示 vCPU 数和内存、系统盘、数据盘的 GiB 数。至少 2 核。四项最大值分别为 128、512、1024、4096，且必须通过计划和实测预算。 |
| `freeze` | 编译时生成的 `references inspector binding directory bounds operations retention`。`binding` 固定本单、位置、版本、两条分支、角色、判据引用和逐键的仅留证范围。直连和代理均强制核对，重开时按原单复算。公开模式首次及重开都拒绝已有引擎路径。 |
| `bounds` | 逐项核准的原材料与容量分项，原样保留。其规范摘要等于 `freeze.bounds`。 |
| `sources.probe_index` | 唯一 MCR 父索引的原始 UTF-8 文本，摘要必须与冻结引用相同。准备前、首次取物、只读验物均核唯一平台、子摘要、长度和媒体类型。 |
| 可选 `egress` | 仅限带 `freeze` 的本单 Docker Hub 取物。默认直连，精确格式见下文。 |
| `sources.images` | 恰含 `builder postgres redis probe`，值是四个不同的 `linux/arm64` 单平台子清单摘要。前面三项和对应配置固定于 [IMAGE_PINS](isolated/public_inputs.py)，最后一项从独立核实的 MCR 原索引唯一选出。 |
| `sources.go` | `{version,digest}` 对应 [Go 1.24.3 的 arm64 发行记录](https://github.com/docker-library/golang/blob/96f7058a054cc34157a97d877ecd65c574f500b8/versions.json)。仅允许 `https://go.dev/dl/go1.24.3.linux-arm64.tar.gz` 和官方 `dl.google.com` 跳转，SHA-256 为 `a463cb59382bd7ae7d8f4c68846e73c4d589f223c589ac76871b66811ded7836`。 |
| `sources.wheels` | 下表六个键，每项 `{path,digest,size}`。`path` 取官方 URL 去掉 `https://files.pythonhosted.org/packages/`，`digest` 取 `sha256:` 加 `digests.sha256`，`size` 为该文件精确字节数。缺一项即拒绝。 |

#### 公开依赖如何核定

只读编译器在签发前调用 [public_inputs.release_sources(originals)](isolated/public_inputs.py)。`originals` 是七个 URL 到对应原始 JSON 字节的映射，键恰为 `PROBE_INDEX` 和 `PYPI.values()`。函数只做离线解析，结果完整写入 `prepare.sources`，随 `field.json` 受独立核准。签发端须按固定来源取得并保管原始响应，核对所得映射，不能用手填摘要、测试输入或标签代替。缺原件时停在签发前。实际预检只按冻结摘要取镜像，按冻结的路径、精确长度和摘要取 wheel。发行记录能确定选型，取物时仍须实测匿名可读性和内容。

| 角色 | 发行元数据与用途 | `linux/arm64` 子清单 SHA-256 |
|---|---|---|
| `builder` | [Docker Hub library/node 20.20.2-bookworm 历史记录](https://github.com/docker-library/repo-info/blob/73da8531250f2044378390452846f6b80976daf2/repos/node/remote/20.20.2-bookworm.md)，用 [npm 10.8.2](https://github.com/nodejs/node/blob/v20.20.2/deps/npm/package.json) 和 tar 组装离线编译器 | `f5b23dfa20dc91f65416e7d8dbee9f7a728a5677a53f711a1047f0eaac77d8f0` |
| `postgres` | [library/postgres 16.16-bookworm](https://github.com/docker-library/repo-info/blob/ae2f89cb1c82555ab11f2f9b84aef2db644bbf76/repos/postgres/remote/16.16-bookworm.md)，UID 999，独占卷 `/var/lib/postgresql/data` | `5ed4c76b6cf3d3e56b8f2472a25d1313f73cf4465ec22ddb0cc1033264cadacd` |
| `redis` | [library/redis 7.4.12-bookworm](https://github.com/docker-library/repo-info/blob/ae2f89cb1c82555ab11f2f9b84aef2db644bbf76/repos/redis/remote/7.4.12-bookworm.md)，UID 999，独占卷 `/data` | `4e3fa216a8e0cfd0d336f3057ad3c90e2bf513acd67933da17fd3f7f4e412b15` |
| `probe` | [Playwright Python 1.55.0 Noble](https://github.com/microsoft/playwright-python/blob/4a03d717fa82f1daed6d5f1dab505e8cd06aa8f2/utils/docker/Dockerfile.noble)，含 `/ms-playwright` 下配套的 Chromium | 从 `https://mcr.microsoft.com/v2/playwright/python/manifests/v1.55.0-noble` 原始 OCI 索引或 Docker v2 清单列表选唯一 `linux/arm64`，variant 省略或 `v8`。零个、多个或格式不符均停止。 |

[未修版 .nvmrc](https://github.com/LichKing-2234/ai-efficiency/blob/76a0d060a25c8e0ea2570de3b27f08a4ca49e94f/.nvmrc) 固定 Node 20.20.2，[go.mod](https://github.com/LichKing-2234/ai-efficiency/blob/76a0d060a25c8e0ea2570de3b27f08a4ca49e94f/backend/go.mod) 声明 Go 1.24.0、工具链 1.24.3。[原 Dockerfile](https://github.com/LichKing-2234/ai-efficiency/blob/76a0d060a25c8e0ea2570de3b27f08a4ca49e94f/deploy/Dockerfile) 用 `node:20-alpine`、`golang:1.24-alpine`、`alpine:3.20`，这些浮动构建引用无法证明原程序的补丁版本。红版只用原实物。隔离候选的工具层使用 Debian glibc，按[应用锁](https://github.com/LichKing-2234/ai-efficiency/blob/76a0d060a25c8e0ea2570de3b27f08a4ca49e94f/frontend/package-lock.json)选择 ARM64 的 esbuild 0.25.12 和 Rollup 4.59.0 GNU 包，保留锁内 musl 包但不混用。唯一候选用 `CGO_ENABLED=0` 生成嵌入前端的服务器。该链与原 Dockerfile 的环境和产物范围有别。

每件取 `https://pypi.org/pypi/<项目>/<版本>/json` 的 `urls`，只接受未撤回且唯一匹配的 `bdist_wheel`。项目名将键内下划线换为连字符。目标是 Ubuntu 24.04、CPython 3.12、glibc 2.39、aarch64。下表原生平台仅接受 `manylinux2014_aarch64` 或 `manylinux_2_17_aarch64` 到 `manylinux_2_39_aarch64`，组合标记逐一检查。拒绝 musllinux、其他架构或 ABI。

| 键和发行依据 | 版本 | 标记 | 环节 |
|---|---|---|---|
| [playwright](https://github.com/microsoft/playwright-python/blob/4a03d717fa82f1daed6d5f1dab505e8cd06aa8f2/pyproject.toml) | 1.55.0 | `py3-none` 原生平台 | 浏览器 API 和随包 Node 驱动，检查 [Chromium 与 headless shell 1187、140.0.7339.16](https://github.com/microsoft/playwright/blob/v1.55.0/packages/playwright-core/browsers.json) |
| [greenlet](https://github.com/python-greenlet/greenlet/tree/65f8da82b13a1273e55a6bfcbd1f9da09fc4eb7a) | 3.2.4 | `cp312-cp312` 原生平台 | Playwright 的 greenlet 依赖 |
| [pyee](https://github.com/jfhbrook/pyee/blob/d0aa115d726bbd0a6d689ce828a2f0884183d43d/pyproject.toml) | 13.0.0 | `py3-none-any` | Playwright 事件分发 |
| [typing_extensions](https://github.com/python/typing_extensions/tree/9d1637e264b5c1a6b7acee3e907015f89b20c2c9) | 4.15.0 | `py3-none-any` | pyee 和 psycopg 的类型依赖 |
| [psycopg](https://github.com/psycopg/psycopg/blob/6cc2adfb45464f201bb7a15dd95189a7af16c26e/psycopg/setup.cfg) | 3.2.10 | `py3-none-any` | 独立数据库回读 |
| [psycopg_binary](https://github.com/psycopg/psycopg/blob/6cc2adfb45464f201bb7a15dd95189a7af16c26e/psycopg/setup.cfg#L67-L68) | 3.2.10 | `cp312-cp312` 原生平台 | 同版二进制 libpq 驱动 |

派生探针层逐件读 `.dist-info/METADATA` 的名称和版本。启动后由 [probe.network](isolated/probe.py) 校验运行平台、解释器、glibc、配套浏览器目录和实载的二进制驱动，失败即禁止业务实测。上游缺少旧摘要、原件无法取得、许可不足或实测不符时保留首错，不回落到其他发行包。

独立来源先核 [preview.225 的原作业](https://github.com/LichKing-2234/ai-efficiency/actions/runs/50019814678/job/154194865117) 和 [红版发布路径](https://github.com/LichKing-2234/ai-efficiency/blob/76a0d060a25c8e0ea2570de3b27f08a4ca49e94f/.github/workflows/release.yml)，再冻结 `control.red.index=inputs.previous.index`。`root/previous.json` 精确为 `{version:1,target,commit,image,revision,tag,configuration}`。其中 `commit=76a0d060a25c8e0ea2570de3b27f08a4ca49e94f`，`image=inputs.previous.child`，`tag=v0.1.0-preview.225`，`revision` 为独立前版来源标识，`configuration=sha256(preparation.recovery(config, local))`。恢复配置冻结站点、版本、镜像坐标、准备策略、客户端、限额、启动命令和应用环境。临时密钥只列变量名。`flow.intent.previous_release.evidence` 锚定根目录前版文件的完整原始字节。

`root/field.json` 只包含上表八项。`control.field` 锚定它的完整原始字节。先冻结逻辑站点与业务判据，再由 P0 按[一次签发与独立隔离取证顺序](ae-public-controller.md#订单范围与签发)固定工具、SEED、两条分支、计费、审批、身份、预算及期限。签名、授权及独立原件由上层核实。`deploy/delivery/isolated-v1.json` 必须逐件核定同树 `deploy/isolated` 下所有 Python 和 SQL 以及 `deploy/test/test_delivery_isolated*.py`。文档置于运行目录外，额外文件一律拒绝。

#### Docker Hub 取物出口

`plan.json` 不带 `egress` 时只直连。独立受托域若已核明本机现有代理的归属、运行身份、匿名可用性、保密与目的地限制，可在本单签发前明确给出以下全部字段。不得通过探测端口、读取 PAC、代理配置或用户凭据来补字段。

| `egress` 字段 | 限制 |
|---|---|
| `kind actor` | `docker-hub-connect` 和 `control.field_actors.preflight` 的同一主体摘要。 |
| `port endpoint` | 端口是 1 至 65535 的整数。`endpoint` 是 `http://127.0.0.1:<十进制端口>` 的 ASCII 原始字节摘要，末尾无斜线或换行。 |
| `pid uid executable` | 现有监听进程的正整数 PID、非负整数 UID、对应可执行文件的 SHA-256。只在受理后的真实预检中按已核定 PID 核实。本机无权读取归属时停止。 |
| `origins` | 字典序、无重复的裸主机名数组，必含 `auth.docker.io` 和 `registry-1.docker.io`。最多再签准两个精确 CDN 名，限 `production.cloudflare.docker.com` 及符合 [CDN](isolated/egress.py) 的 Docker 官方 R2 主机。不得填通配符。 |

`deploy/ae-delivery flow --controller` 的现场动作直接使用上述冻结策略。取物无需另一个 CLI、守护进程或手工预取。控制器的 `control.proxy` 只批准其 GitHub CLI 传输，不能代替 `egress`。若两者同时存在，端点摘要必须相同。取物端不读取 `AE_DELIVERY_HTTPS_PROXY`，不把出口带入 VM、Docker、构建器、应用、数据库、缓存、浏览器或验收网络。

只有已受理的 `preflight` 可把 Docker Hub 请求交给此出口。`materials.capture` 先把策略摘要写入本单唯一取物意图。仅准 `library/node`、`library/postgres`、`library/redis` 的匿名只读令牌、三个固定平台子清单及其逐层摘要。宿主检查监听归属后向回环发送 `CONNECT <签准主机>:443`，按原公有主机校验 TLS 证书链和主机名。再核该连接反向 TCP 对、PID、UID 和程序摘要，才发送 HTTPS GET。拒绝环境注入的证书路径和 TLS 密钥日志。令牌只存于进程内，只交原注册表。仅接受来自该注册表的单次、已签准 CDN 跳转，剥离认证头。其他来源仍按原始 HTTPS 白名单直连。身份变化、未知跳转、超时或限流都停止，不重试其他路线，恢复仅按本单索引校验既有字节。

#### 受理后如何准备

1. **只读预检。** `field.perform → field.execute → preparation.preflight` 在已核准 `preflight` 内先检查目标空位、工具及宿主物理余量。`materials.capture` 使用 `field/once-…` 保留唯一取物意图，将来源原件和派生字节保管在 `root/field/public-<本单锚十六进制>/`。只进行匿名 HTTPS GET，不使用用户 Docker 配置、Cookie 或环境代理。可选本单明确核准的回环出口。限定[来源表](isolated/public_inputs.py)和各来源至多一次的受限 CDN 跳转。GHCR 与 Docker Hub 只申请匿名、单仓 pull 的临时票据，跳转不携带请求头。授权不足、配额、超时、越界地址、大小或摘要不符一律停止。真实动作不重新取得未知结果的文件。
2. **前版。** 只向 `ghcr.io/lichking-2234/ai-efficiency` 请求已批准的索引和子摘要，按描述符取配置与所有层。留存 `field-inputs/previous.index`、`previous.manifest`、`blobs/sha256/<摘要>`、`previous.configuration`，验证压缩字节、展开层 diff ID 与平台。顺序应用删除语义，在内存中读取 `/app/ai-efficiency-server` 的 ARM64 ELF。此时才生成 `previous.json` 来源记录及 `config binary source` 三项实测。原配置 ID、索引、导入封装摘要和实际程序摘要分别记录。
3. **工具原件。** 从本单应用检出中核红版已验树的 `.nvmrc` 和 Go 工具链，读取 `backend/go.mod go.sum`、`frontend/package.json package-lock.json`。只按锁定的公开路径从 `registry.npmjs.org` 验 SHA-512，从 `proxy.golang.org` 验 Go mod 和 zip 的 h1 内容。本机离线代理的版本信息只从锁定版本生成。从这棵树解析出 373 个不同的 npm 包归档、136 份 Go 模块定义与 83 个模块 zip。Go 工具和六项 wheel 逐一核对已批准的摘要。候选四个依赖文件任何变化都在候选构建前停止。
4. **派生辅助材料。** [materials.py](isolated/materials.py) 验四个原始子清单、配置与所有层。数据库、缓存保持上游子清单字节。Node 和 Playwright 仅分别追加锁文件依赖与浏览器驱动包层，不运行安装器，不导入宿主。桩随受信 `relay.py` 注入探针。每个 `<角色>/helper.oci` 只封装一个未命名子镜像。`materials` 索引分列源、派生子清单、配置、传输和归档。独立 `verify` 从冻结 Git 树和原始文件逐项重算，派生内容只流入摘要计算，既不联网也不写第二份。这里不编译业务候选。
5. **独立开机授权。** `provision` 先核原预检回执、原件和 300 秒启动窗口，重测宿主与空位。新建本单 profile 后取回真实引擎、磁盘、负控和插件证据。只有检查空引擎、虚机容量与隔离全部通过，才按本单已验字节逐项导入四个辅助镜像。读取 Docker 的真实目标子摘要，再用既有 `Station.launch` 导入前版、创建独占卷和仅回环的组，执行数据库夹具、合成登录及只读缺陷复现。无需预置本单引擎、站点、镜像、缓存、浏览器或脚本进程。

### 动作与外证

- `preflight` 在任何环境创建前核对空闲、容量、隔离、客户端、制品源和其他资源清单。公开模式保留 `previous-index.oci previous-manifest.oci previous-configuration` 三份原始字节并回填 `baseline`。`provision` 重核预检、清单及 300 秒启动窗口，仅创建本单前版组，按已核子摘要启动。`local-oci` 只在此导入一次。先核容器内 `/app/ai-efficiency-server` 的 ELF、运行版本、回环和服务健康，再向空库初始化并登录。`environment fixture` 绑定本次真实实例、站点和新数据。核实未修缺陷和零保存后，控制器才可继续。
- `build` 只在控制器核准的最终候选上执行一次。按提交树读取 `backend frontend` 的受管 blob，核对归档，拒绝本机配置和非普通文件。使用授权的本机离线构建镜像编译，前端静态文件随服务二进制嵌入。候选版本固定为 `p1-<订单锚十六进制>-<候选提交>`。不使用正式标签。
- `inspect-artifact` 独立重读原提交、已退出构建器的 ELF 和 `root/field/isolated-oci/<归档摘要十六进制>` 及大小封印。逐项核对 OCI 索引、唯一平台子清单、配置、层、二进制、版本及构建标识。验物返回 `artifact order`，其中 `colima=site`，不生成 Pod 或服务端预演回执。验物方读取含预期的完整套件以核对映射、正反例、步骤和读写顺序，不能兼任 `measure`。`read_intake` 及控制器遇两者身份摘要相同即报 `non-independent-actor`，现场端在 `validate` 和每次打开 `FieldJob` 时另核，冲突报 `isolated-role-conflict`。身份摘要不同仍须独立查证真实主体和材料访问边界。
- `observe` 回读上版运行状态和实际容量，绑定 `challenge=start`。`verify-local` 按本机计划安装候选，原归档只导入一次。在另一组新卷和合成数据上复核运行子摘要、程序字节、健康、提交及隔离，产生 `colima-inspect`。只有专用的 `colima-ready` 可消费。普通 `merge`、`gate` 不接受。
- `assign measure resume-read` 沿用同一个已核验的候选实例。每一步只接受本单的指派锚、认领令牌、冻结映射和执行器指纹。`measure` 执行本步骤冻结的读取或获准的受控写入，回传观测。独立角色对照预期裁定。
- `prepare-promotion` 及以后要求同一授权明确列出 `post_merge=same-digest-verify-restore-close` 和逐项动作。P0 先核自然 PR 四项、实际 squash、专用集成分支读回和对应 push 四项。每步重查同一 `subject`，现场端核实本地合入提交的单亲基线、候选树、原验物结果和其他资源未变。`promote` 限准备观察后 300 秒内启动，只使用原候选平台子摘要，重新读取同一制品，不再构建或导入。在专属晋级组启动，核实后仅停本单上版应用，保留其原数据库、缓存和网络。
- `inspect-promotion` 为每个需求执行当次只读的 `positive negative side_effects`，分别保存事件、服务响应、计量和数据库前后读数。控制器另行核准全新的 `independent-site-check`。P0 的 `check_handoff` 核对前手和制品，独判须另外核对下述整项原证。本模块不能签发控制器回执。
- `restore` 仅停晋级应用并启动原上版应用 ID。`inspect-restore` 独立实查原组、启动时间、旧版及子摘要。`close` 逐个复核归属，停止并移除本次创建的容器和独占卷，保留本地制品与原件。先核同一空引擎基线、六个已批准无标签子镜像和磁盘归属，再正常停本单 profile。只在已确认停止后用限定本单的 `delete --data --force` 免交互移除其磁盘。`inspect-close` 独立核原清单、所有权和专属 profile、套接字、磁盘确已消失。未核实就不能宣布已恢复、已收口。

### 公开模式的同单对照

`preflight provision inspect-promotion restore inspect-restore` 均须携带同一 `baseline`。其中 `provision inspect-promotion inspect-restore` 各自动产生三份独立新原件。`readback.baseline` 仅运行同一冻结只读步骤，依次观察原前版、晋级候选、按同一配置和容器 ID 重启的前版。候选验收的普通 `measure` 另计。任何阶段不得拿其他阶段的样本代替。

| 本动作仓外文件 | 实际来源 |
|---|---|
| `runtime.json` | 容器 ID、启动时刻、运行子清单、程序实物和健康回读。两次前版附同一恢复配置摘要。 |
| `probe.json` | 本次只读事件、服务原始响应及观测向量摘要。只返回 `actual`，由控制器与冻结值比较。 |
| `saves.json` | 从观测前开始的独立回环请求日志及 PostgreSQL 语句触发器提交记录。核两项计数均为零，且同范围业务行前后相同。提交后撤销仍能看见。 |

三个投影按同一请求、受理操作、环境、夹具、实际实例和时间顺序关联。`original` 同时锚定探针侧的前后审计、运行读数和原始事件。`verify` 重读原事件文件、真实运行实例和实际审计状态。每次现场批准和最终独立裁定由控制器及独立角色提供，缺失时停在原操作。

### 晋级的逐需求独判

以下接口只供同版独立保管和核验使用。事前由独立判据方逐需求、逐栏选择判点，受托方核实委托、身份和时序，分别外持原文与两次绑定。没有可认证的原件、登记后同单回读、执行前外锚或独判接入时停止。单独调用这些函数不构成签发、受理、操作批准、验收或恢复授权。

#### 先后与绑定

用 [site_check](isolated/site_check.py) 的关键字接口。下文 `wire` 为规范 JSON 加一个 LF，`fingerprint` 对规范 JSON 本身计算，文件和收据摘要对原字节计算。所有摘要都带 `sha256:` 前缀。

1. 登记前用 `precheck(*, source, commission, inspector, oracle, packet, anchor)`。四值 `source` 固定工具版，`commission` 是受保护原委托决定的摘要，不能取登记键或事后订单号。`inspector` 绑定独立判据保管人，`oracle` 是原 `oracle.json` 字节。`packet` 为 `wire({version:1,source,commission,inspector,oracle:sha256(oracle),nonce,checks})`，`anchor=sha256(packet)`。`nonce` 由受托方独立生成并保密，为新鲜的 32 字节随机量，以 64 位小写十六进制表示。格式检查不能证明熵、独立性或先后。保密包、判点及逐点承诺都不得写入开发、执行或量测可见的资料。
2. `checks` 的键精确覆盖原需求。每项恰含 `positive negative side_effects` 三栏。各栏为 `{action,predicates,effects}`，`action=fingerprint(对应完整 promoted 行)`，含需求、栏名、探针及参数。以同版 [definition_for](isolated/business.py) 取得该编号的冻结动作，`predicates` 用原 `predicates_for` 和 `expectation` 的封闭比较域。`record_only` 必须同原动作的候选留证范围一致。`effects` 对 [effects_for(*, definition)](isolated/site_effects.py) 所列适用关系逐名取一个合法值，不能省略。正反及副作用分别取证，不能据一栏推定另一栏。
3. `precheck` 只返回 `{version:1,source,commission,inspector,oracle:sha256(oracle),anchor,promoted:fingerprint(oracle解码后的bindings.promoted)}`。此时无需订单或回执。登记后受理程序按原输入生成四件，独立保管方调用 `bind(*, files, commission, inspector, packet, anchor)`。传原 `flow.json field.json requirement.json previous.json` 四个文件名到字节的映射。返回上述七项加 `order field requirement previous`，分别为四件的原字节摘要。受托方须与原预核七项逐一核对，并从原输入核受理重编和登记顺序，执行前独立固定 `binding=sha256(wire(返回对象))`。不把后锚回填四件，不能改用另一份包、补办或看过结果再绑定。

#### 三次读取的来源

- [promotion.checks](isolated/promotion.py) 按原映射顺序各取一次新读。允许复用已准的只读定义。执行键由本次请求、用途、阶段、需求和栏名派生，各有原操作下的独占登记。证明还绑定订单、实例、动作参数、原始事件、响应、计量、业务投影及两次边界读数。原合前测量、候选的真实单次保存和三阶段红绿对照各自保留。晋级的独立绿版对照须在所有栏之后，沿用同一实例的入口和审批审计。
- [site_probe](isolated/site_probe.py) 复用原前后两次只读 SQL 的连接及各自同一快照，保留目录来源及取样、审批配置的行与语句审计、通知设置的非敏感字段和行版本。审批写尝试另查原回环入口，不靠事务成功数推断。版本和投影可证两次实读的差异，不能证明未采集字段或未观察瞬间的全部历史。禁止借此增加任何应用请求。
- [site_window](isolated/site_window.py) 将晋级组被动记录的入口收发按字节游标接续。每次接收与自己的结束记录配对，核方法、路径、查询键、状态及受跟踪路由的查询与响应字节摘要。独立健康探针、登录、页面及直接 API 分列。缺件、多出未归属请求、截断、在途未结、编码无法对应、原件冲突或写尝试都不得产生有效整项证明。持有端复核既有日志前缀与原采样，不能续写缺段。
- 各动作分别核真实输入和收发。按适用范围核 20 条有界页、旧全量接口、等待期及主动动作内的请求。编号 24 的五类直接读取各自须为 403。页面在这五类路径上的每笔响应另核状态不得小于 400。页面可以不发通知 GET，若发出须逐笔保留响应和应有的 HTTP 错误。页面通知 500 与 403 在这一项上等效，500 不能证明权限拒绝或没有数据，也不补采通知正文。起始页配置 GET 的来源逐个同该次直接核源比较。多一次配置 GET 本身不能证明预取、写入或页面采用了该来源。冷恢复独立核 `selected_id` 和对应回包、解析与零候选请求，主动选择的候选读和核源分列。只比较原冻结动作适用的关系。

#### 晋级入口与探针时钟

本版仅在晋级实例的编号探针原事件中给 `service`、`response`、`upstream`、`source-read`、`source-upstream` 留取 `at_ns`，包括独立绿版对照。该值与回环入口均取同一客体的 `time.time_ns()`，须在本次 `begin` 至 `end` 间非降。原 `us` 仍为单调钟相对偏移，不作墙钟换算。首次收件和重开均按实例和阶段核格式。候选、红版和登录保留原格式，旧工具原件只按旧版读，不补写时间。中性业务投影可读两种完整格式，不能单独证明入口归属。

逐栏使用原有前后两界。前界落点不晚于 `begin`。每笔 `receive` 须在该笔 `service` 与对应 `response` 之间，受控请求止于原 `upstream`，核源转发取同请求的 `source-read` 至 `source-upstream`。回环入口在发送后记 `complete`，它须引用该次接收的字节位置，从接收起至后界采样开始前结清。允许记账晚于响应头、下一笔发起或 `end`，但 `end` 也不得晚于后界采样开始。各边界允许相等。直接调用有原始字节数时核其相等。文档和 JS 的入口正文字节数与浏览器资源字节数都须为正，编码后的长度可不同。

首栏前按两组登录和核身顺序核入口转发的原始正文字节数。登录须容纳 `data.tokens.access_token`，随后核身须容纳该角色和本次合成邮箱。栏内同步核身还须容纳 `principal` 对应的角色、整数 ID、合成用户名和邮箱。用这些必需字段的最短 JSON 和直读上限限定可配对的收件，不假定字段顺序、附加字段、令牌值或固定长度。逐笔按此范围配对，不能先认领同路径的页面响应再核长度。独立健康轮询不代证登录。未留正文时，这些约束只能排除矛盾，不能恢复内容或单独证明身份。

全栏一次配对。相同钟值仍按探针序号和入口字节次序交叉核对，不能跨过尚未匹配的响应去认领后来发起的请求。正向依次取已发起且最早到期的兼容请求，反向对称核对。浏览器可并发，等价请求不强求唯一排列。若同一同步直读在两次匹配中可归属不同收件，保留未证并停止。若找不到覆盖全部请求和收件的配对，按原件矛盾阻断。整栏总数相同不能代替逐笔归属。该检查不增加请求、业务判点或时间窗。

#### 封存和只读重开

控制器须先核独判请求的 `measurements=[A]`，其中 `A=sha256(wire(T))`，`T` 为唯一完成的 `inspect-promotion` 终态，现场回执去掉 `operation` 后得到它。核原请求、操作者、独立身份、许可、制品、合入与先后，再由受托独判调用以下接口。外部须唯一固定原保管目录和原独判动作。

```python
seal(*, job, terminal, validator_request, commission, inspector, custody, packet, anchor, binding)
locate(*, job, terminal, validator_request, commission, inspector, custody, packet, anchor, binding)
reopen(*, job, terminal, validator_request, commission, inspector, custody, packet, anchor, binding, receipt)
```

`job` 是原现场检查的 `FieldJob`，`terminal=A`。`validator_request` 是另一次独判请求摘要，和 `T.request T.evidence A` 分开。`custody` 是独立私有绝对目录，与仓库、现场原件目录分离。首次仅 `seal` 可在 `custody/site-<T.request 的十六进制部分>/` 排他写入每项 `item-<fingerprint(需求键)的十六进制部分>.json`，最后写 `receipt.json`。回包失联只可按原绑定调用 `locate` 找回原件。已有独立收据时用 `reopen`。两者都只读重算，缺失、冲突或写入结局未知即停查原操作，不补封、不续领、不重测。

返回 `{receipt,record,validator_checks,checks}`。`receipt=sha256(wire(record))`，整项原件和收据共同绑定两锚、同单主体、晋级、实例、请求、操作、终态、原证、独判请求、保管位置以及各栏唯一证明。逐点保留 `confirmed_differences` 和 `unproven`，可以并存。任一不空时 `record.must_stop=true`，两个成功投影均为空。只有完整通过时，`validator_checks[需求键]` 才提供原生 `positive negative check observed side_effects` 五字段，依次为原正反覆盖、整项原件摘要、正反两份证明的规范 JSON 字符串及副作用证明摘要。`checks[需求键]` 为原正反覆盖和 `evidence=sha256(wire({ac:需求键,**五字段}))`。该值对应原生 `op.proof`，与独判收据分开。控制器仍须核两份投影、外部原锚和真实独判回执。

离线匿名入口为 `test_delivery_isolated_site.Site` 和 `test_delivery_isolated_site.Ingress`。只替换授权、部署、客体和外部原件等边界，不运行真实浏览器、服务或控制器。

## 容量与隔离

按[本机执行模块](isolated/profile.py)使用原生 macOS ARM64、VZ 和 `linux/arm64`。运行期工具位于 `/opt/homebrew/bin`，插件位于 `/opt/homebrew/lib/docker/cli-plugins`。独立固定五项本机文件摘要，受理后先在空配置中核 `colima --version` 为 [0.9.1](https://github.com/abiosoft/colima/releases/tag/v0.9.1)、`limactl --version` 为 [2.2.1](https://github.com/lima-vm/lima/releases/tag/v2.2.1)、Docker CLI 为 `29.2.1` 构建 `a5c7197d72`。客户端校验不要求预先存在运行中的引擎。

[Colima 0.9.1 内置清单](https://github.com/abiosoft/colima/blob/0cbf719f5409ce04b9f0607b681c005d2ff7d94a/embedded/images/images.txt)指定 [core v0.9.0-2](https://github.com/abiosoft/colima-core/releases/tag/v0.9.0-2) 的 `ubuntu-24.04-minimal-cloudimg-arm64-docker.qcow2`，发行附件编号 `293870995`，长度 `363724800` 字节。按[固定来源](isolated/public_inputs.py)核 GitHub 发行 SHA-256 `a770314a1e35d03cd74183f577b72e1f6049ed86da6e28e1e7f10f4cdff7a968` 和内置 SHA-512 `6c0dd36483e111a0f146d28875c3a595c75caf5b5f244ccb55c1320acab1df03ba48194a9379749187863504710a5109658b91eeed228882dd4cc4a5f4c904bc`。还要核 qcow2 头、无外部数据和后备文件、虚拟容量不超过系统盘。建机前再验原件，以 `--disk-image` 显式传入。拒绝[另一版清单](https://github.com/abiosoft/colima/blob/00f6c297e92a82c04a4ab507db0a61435650d7e8/embedded/images/images.txt)的 core v0.10.4 `raw.gz`，也不使用 [0.10.0 才加入的两个 none 选项](https://github.com/abiosoft/colima/releases/tag/v0.10.0)。

- `root/field/vm` 必须原先不存在。排他创建所有权文件，独立设置 `HOME COLIMA_HOME LIMA_HOME DOCKER_CONFIG`、缓存与临时路径。profile 为 `p1-<本单锚前16位十六进制>`，Docker context 为 `colima-<profile>`。宿主路径须无空白，`field/vm/c/_lima/<context>/ssh.sock` 全路径少于 103 字节。重名、路径过长、无权限、运行时更换或链接越界都停。
- 仅在本单新建的 `COLIMA_HOME` 内生成[专属模板](https://github.com/abiosoft/colima/blob/0cbf719f5409ce04b9f0607b681c005d2ff7d94a/docs/FAQ.md)，以 `--template=true` 启用 Docker 的 `containerd-snapshotter`。在其 `_lima/_config/override.yaml` 写入 [Lima plain 模式](https://github.com/lima-vm/lima/blob/27bc4c4b101e27994e01e36566a0f2091bbca507/website/content/en/docs/config/plain.md)，关闭宿主挂载、动态转发、客体代理及宿主密钥加载。`--port-forwarder=ssh` 配合固定 Unix 套接字，从客体 `/var/run/docker.sock` 接到订单 `field/vm/engine.sock`。不发布 TCP 端口。保留 `profile-settings` 与 `profile-created`，复开时校验初次记录，使用引擎时复核实际文件、套接字及磁盘身份。
- 不改宿主默认选择或 SSH 配置，禁止 Rosetta、旧模板或代理注入。先查客体架构、挂载表及客体代理套接字。要求[独立数据盘](https://github.com/lima-vm/lima/blob/27bc4c4b101e27994e01e36566a0f2091bbca507/website/content/en/docs/dev/internals.md)的 `in_use_by` 指向本单实例，`/mnt/lima-<context>` 与根盘设备不同，`docker` 和 `containerd` 子目录与各自 `/var/lib` 对应目录设备号和 inode 一致。只在此空客体内阻断 IPv4/IPv6 桥接与新建非回环出站，保留 SSH 控制连接的回复。再查规则和保留地址的丢弃计数，保存负控前后读数。负控在启动盘引导后、载入工作负载前执行，不证明虚机固件或引导期从未发包。
- 授权执行端在 `field/docker-<订单锚十六进制>` 另建无凭据客户端。`HOME DOCKER_CONFIG --config` 指向该目录，逐次核对专属 context 的实际 Unix 套接字和引擎 ID，以 `--host` 限定同一端点。按已签准文件摘要、Docker 的真实解析路径和版本核 `buildx compose`。空白配置不能解析即停，客户端不回落到用户配置。
- 受管客体须回读[该版 core 内置的 Docker Engine 28.4.0](https://github.com/abiosoft/colima-core/blob/572a95aada3168294303ef58fe34ba29e65aa524/.github/workflows/release.yml)、本单主机名、引擎 ID 和 `driver-type=io.containerd.snapshotter.v1`，只有标准 `bridge host none` 三个空网络，无容器、卷、旧镜像。配置、磁盘、网络、负控、实际引擎或插件不能核实时，在任何镜像导入前停。不会改共享设置、升级工具或重启另一实例。
- 按 [Docker Engine 1.51 API](https://github.com/moby/moby/blob/v28.4.0/docs/api/v1.51.yaml) 分别核实本地 ID 与清单。每个获准清单和配置只准匹配一条无标签清单行。以该本地 ID 查 `Descriptor`，须指向原平台子摘要。只有此时才能用该 ID 和 `--pull=never` 创建容器。再验运行容器的 `Image`、`ImageManifestDescriptor`、实际应用程序和运行版本。单给配置 ID、导入时改写清单或混入额外标签都会停。 `helper-images` 与 `owned-images` 分别保留实际 `rows` 和按本地 ID 索引的 `descriptors`。删除前重新读取清单，收口复验时按原始前版和候选验物记录逐对核对。
- 离线构建器以 UID 1000 运行，`/src /work` 在专属层内。只对依赖副本将 npm 解析路径改为已验本地包，执行 `npm ci --offline`。Go 只从专属 `file://` 代理填充本次模块缓存，验和后关闭代理构建。业务构建只在 `build` 中执行一次。探针从只读层装入 Playwright 和 psycopg 二进制驱动，直接通过本组回环读取 PostgreSQL 原始 JSON。真实登录、服务和浏览器仍在本单容器内执行。
- `limits` 按字节给出七组 `images` 的 `packed unpacked` 上界，顺序为 `builder postgres redis probe previous red candidate`。其余字段 `source build database cache browser evidence scratch reserve` 最低为 32、2048、256、64、512、128、256、1024 MiB。预算保守按四组并存预留，不抵扣缓存命中。公开模式实际共三组，前版与红版是同一个实例，两槽限额强制相等、分别计入。若没有可信上界则停。

签前由保管人提供 [bounds](isolated/bounds.py)，恰含整数 `version=1`、`previous_index`、`manifests`、`ceilings`。前版索引和五份子清单均为原始 UTF-8 文本，键为 `previous builder probe postgres redis`。按前版与四个公开来源逐份核摘要和描述符，逐层加总原始传输字节，不能用传输总量推算展开空间。

`ceilings` 的每项均为 `{origin,bytes}`。前者为独立核准依据的 SHA-256，后者为正整数字节上界。键恰含上述八个非镜像限额（逐项相等）、五份基础镜像展开量、`builder_overlay probe_overlay` 两份派生层、`packages` 所有工具及离线包（含 wheel 和生成的模块信息）、`candidate` 单次构建可执行文件上界、`root_used data_used` 客体各卷基础占用上界。候选另留 1 MiB 归档空间。两份辅助层同时占用传输槽和展开槽。取物时独立扣减软件包、基础层、派生层额度。按序执行时在每个动作前后和复核时用本单原件文件元数据检查累计证据占用，失败原件仍保留。虚机规划需分别容纳客体基础占用、需求与预留，启动后以实际可用块复核。

独立签发人须先核每项依据的原字节、所属版本和适用范围，连同上界冻结 `references["plan.json"]`。缺依据、不能证明数据库卷或构建临时峰值、无法保证留存与恢复时均停。实现方自填摘要不能建立信任。纯计算 `preparation.budget` 仅用于算术核对，正式 `validate_plan` 和 `read_intake` 还校验原文、分项和客体占用。软件不把文件计量解释为卷级强制配额或未来实测。

~~~text
P = 七个 packed 之和
U = 七个 unpacked 之和
A = 上版、红版及候选 unpacked 之和 + 3 MiB
W = source + build
R = 4 × (database + cache + browser + 4 × scratch + 16 MiB + evidence)
宿主本地 = source + A + 4 × evidence + scratch
虚机根盘 = P + A + scratch
虚机数据盘 = P + 2 × U + A + W + R
~~~

准备预算由 [preparation.budget](isolated/preparation.py) 逐项计算。设 `H` 为四个辅助镜像 `packed` 之和，`B` 为构建器和探针 `unpacked` 之和，`rootGiB dataGiB` 为本单计划盘容量。

~~~text
读取总上限 = 2 GiB + 4 MiB + previous.packed + H + B
准备材料 = 读取总上限 + B + H + scratch
建机余量 = 2 × (rootGiB + dataGiB) × GiB + 宿主本地 + reserve
宿主起始峰值 = 准备材料 + 建机余量
~~~

第一项含引导盘和原始索引。另留依赖层、辅助归档、VZ 转换系统盘及附加数据盘时的临时副本和故障恢复余量。例取七组 `(3072,8192) (256,768) (96,256) (3072,8192) (180,180) (180,180) (180,180)`，其余依次 `128 4096 512 128 1024 512 512 2048`，单位 MiB。若规划根盘 24 GiB、数据盘 96 GiB，宿主起始至少 299543 MiB，材料完成后仍需 251039 MiB，客体根盘、数据盘分别需 10139、66707 MiB 可用量。这只是可复算样例，真实计划须逐件核实传输、展开和派生层上界。

预检先取订单卷真实可用块及宿主可用 CPU、内存，要求能容纳计划 CPU、内存和暂存余量。取物完成、建机前再核尚需余量。`preflight` 的 `vacant isolated` 表示空白专属目标和固定策略已核，`available` 为宿主读数。此时不存在虚机，不填客体观察。建机后、导入前及每个使用引擎的动作都重查实际磁盘设备、可用块与真实 CPU、内存。对 `/ /var/lib/docker /var/lib/containerd` 按设备合并容量需求。同一数据盘上的 Docker 和 containerd 只计算一次数据峰值。订单和两份磁盘后备文件所在宿主卷都需覆盖宿主本地加客体增长与预留，禁止重复支用同一 APFS 空间。按 `site.capacity` 再核三个正整数，CPU 和内存取宿主与客体当前可用量的较小值，磁盘取最小可用量扣预留。不足时保存 `shortfall`，不清缓存、不改共享配置、不删除资源。

各组探针用 `--network none` 建立独立的仅回环网络命名空间，应用、数据库和缓存仅加入本组探针。无宿主端口、宿主路径、Docker 套接字、继承卷或旧网络。启动前后核对完整 ID、子清单、命令、非 root 身份、挂载、IPC/PID、能力及限制。仅构建器根层可写。探针实查仅有 `lo`，本地模拟 Relay 健康，保留地址连接无路由。每组卷明确绑定本单和角色。宿主与守护进程仍是信任边界，项目名或内部网络不能证明独占，现场端无法独立约束其他守护进程管理员。

## 实测与独立判定

公开准备路径使用 [directory.sql](isolated/directory.sql) 和 `probe.Directory(local.name)`。空库按降序插入 1000 个合成部门，名称排序以外部 ID 打破平局。第 3 与 4 名同名异父，第 5 名仅有未匹配代表，第 101 和 999 名有各自独立的名称和外部 ID。第二来源复用根及目标外部 ID，名称不同。主来源有两行已启用和未启用的配置，第二来源有一行。核回来源时间、成员、用户、代表、内容摘要、配置行与写入审计，禁止启用通知、同步和调度。三组使用等价数据和不同的全新卷。合成 Relay 仅在本组回环 `8181` 服务，应用监听组内 `8082`。浏览器和直接 API 只访问组内 `127.0.0.1:8081` 的固定转发入口。该入口记录写入意图并转发同一镜像的正式服务，不提供自制页面。随机生成的管理员和普通用户通过应用正式 `/api/v1/auth/login`、`/api/v1/auth/me` 登录和核验，使用该服务真实签发的会话。不会直签令牌、复用浏览器配置、请求开发路由或在宿主端监听。

每组初始化前固化 `fixture-intent` 和 `login-intent`。登录只尝试一次，按角色先记录意图，再由 `setup-login` 先后实发两组登录 POST 和身份核对 GET。`login-events` 保留顺序、状态码、角色及首次错误，`login-counts` 单列四次已确认请求，缺失或失败即停。登录请求体、响应体、临时密码、会话和个人标识不进入原件。该步骤不计入业务检查点。验物时复读原始登录事件，不重复登录。

独立角色按以下格式冻结业务输入，测量端不读取判据文件。

1. `requirement.json={description,oracle}`。`description` 去掉两端空白后为 1 至 32768 个字符。各 ID 和需求的 `expect` 为 1 至 512 个可打印字符，不能全是空白。`oracle={executor,requirements,cases}`，`executor=policy.executor(adapter,"candidate",bindings.candidate)`，即 `fingerprint({adapter,slot:"candidate",bindings:bindings.candidate})`。`requirements` 以需求 ID 为键，每项 `{expect,positive,negative}` 为判据文字、非空正例 ID 数组、非空反例 ID 数组。全部 case 恰好归属一次。`cases` 是 `{id,steps}` 的有序数组，`steps` 为 `{id,mode,expect}` 的有序数组。`mode` 取 `read` 或 `write`。编号步骤及红版缺陷值须使用下述业务摘要。只有历史无编号探针沿用 `fingerprint(result.vector)`。
2. `field.json.bindings={red,candidate,promoted}`。`candidate` 顺序与上面的 case/step 展开序列逐条对应。只有 `browser.save browser.source` 是写步骤，分别只允许一次。`red` 必须恰含候选中同一条只读映射。公开准备路径仅允许序号 2 的 `browser.entry`，历史路径仅限 `policy.BASELINE_READS` 无参数项。`control.red={index,case,step,defect}` 的缺陷值与修复预期分别冻结。`promoted` 对每个需求 ID 以其为 case，提供 `positive negative side_effects` 各一条只读映射，不带故障注入。判据和用例私下由独立方保管。
3. 在候选形成后，控制器把已冻结内容与 `version=1 start commit tree` 一并锚定在 `reviews-<round 十六进制>/suite.json`。只有独立验物端核 `formal.inspected` 的套件对应关系。`matrix.directory_contract(bindings.candidate)` 是 210 个常规检查点、180 组 702 态及 6 个附测的精确清单入口。它不能补出具体分组、放行顺序、控件、状态、红版和修复预期。缺任一独立判据时不得推定已判定。

每条当前映射恰含 `case step probe parameters`，参数由 [scenarios.recipe](isolated/scenarios.py) 导出，实测只接受已核准的同版参数。[Session](isolated/interaction.py) 驱动正式页面，[check_capture](isolated/evidence.py) 与 [observation](isolated/observations.py) 从单份原流重算。每步先核同一实例的直接前项，保存前重核全部 215 条前序证据。首次失败、未知或缺件不能跳过。

| 顺序 | 当前动作 |
|---|---|
| 1、2 | 直接 API 读三页及五种带选中值的查找。入口对照先核回环负控、版本和就绪，导航审批设置，等待配置 GET 及挂载，静置 700 毫秒，只点击一次入口。保留请求路径与查询键、末页路径、来源 ID、驱动和脱敏进程退出状态。未修版、晋级对照和同摘要恢复共用这一条入口，不计入候选分母。 |
| 3 至 11 | 暂停浏览器时钟核两种防抖时序，按原步骤推进。第六页、名称、外部 ID、完整路径、原始路径、跨页和冷启动分别取证。冷启动只在新上下文访问管理用户页，携带目标部门参数，省略视图参数。查询缺失或查错对象按完整观察与预期的差异判定。 |
| 12 | 在候选合成库中仅更改第二来源完成时间。两次离开、重入、选取并直接查回。确认切换后异常退出时仍尝试一次获准还原。若已发出还原或结果未知，不重发。核对原时间和全库配置，保留两条独占标记。 |
| 13 至 29 | 两代搜索和翻页、未匹配代表、同名部门、第三页受控失败及取消扣留后的真实重试、普通用户权限、只选择不保存、移动端、键盘与预加载分别观察。 |
| 30 至 209 | 正式页面依次选择两个或三个部门，逐代取得实际候选 GET。按冻结顺序放行，记录放行前和每次收件渲染后的状态。合计 180 组 702 态。 |
| 211 至 216 | 两种触屏宽度、桌面及移动键盘、真实时钟下的焦点对照和点击附测。分开保留实际上下文、输入、焦点、可见文本和盒尺寸，不增判定阈值。 |
| 210 | 最后从真实候选选择本单代表，核通知关闭。可信点击后重新核源，单次 PUT 的真实回包、独立 GET、库读和页面刷新须可重查。前后通知设置须保持不变。 |

每次受控改动均先保留状态为 200 的实际上游及其正文。仅按核准操作逐代放行原文、给实际候选的显示名加本单代号、读取同一来源真实未匹配代表并标记，或返回单独记录的本地 503。保留 `alter` 和最终正文、HTTP 状态及 `delivery`，逐个重算来源、标记、顺序和摘要。受控 503 是指定观察的一部分。意外断网不算成功收件，独立中断注入不能补入原分母。每个动作的等待上限为 6 秒，冻结时钟响应等待上限为 2500 毫秒，跨页缺席核对上限为 1200 毫秒。未知结果不能重试。

### 编号动作的业务谓词

保管方在受理前依据合同独立准备每键的业务谓词，连同红版缺陷、版本和形成依据一并保管。外层十件、`directory` 的九份原文和原有步骤格式不变。只把编译出的摘要写进相应步骤和红版字段。不得从一次实测、此前结果或测量端的意见反推预期。

```python
from isolated.business import predicates_for, expectation, compile_predicates

d = compiled["definitions"][1]  # 由同版 read_actions 校验过的入口
schema = predicates_for(definition=d)
expected = expectation(definition=d, predicates=independent_green)
defect = expectation(definition=d, predicates=independent_red)
bound = compile_predicates(originals=raw_by_name, references_by_name=independent_pins,
                           candidate=independent_packets, red=independent_red)
oracle["selection"] = bound["selection"]
```

[synthetic_entry](test/test_delivery_isolated_business.py) 和 `definition(2)` 是不依赖运行结果的合成示例。`predicates_for` 返回 `{schema:"directory-predicates-v2",binding:fingerprint(d),checks:{关系名:允许值列表},recordable:[关系名],coverage:[[关系名]]}`。定义绑定稳定键、逻辑键、探针、编号、动作参数和到达顺序。目录中没有默认答案。独立保管方在受理前逐键决定以下四类事实。

| 处理方式 | 边界 |
|---|---|
| 必须比较 | `checks` 中不在 `recordable` 的全部关系，以及未获明确仅留证签准的关系。每个 `coverage` 组至少保留一项比较。代次、交付与编号组放行前及各次放行后的核心关系、权限、单写和读回不能删减。 |
| 执行前提 | 角色、授权、实际动作、请求归属和同源、真实时序、原件完整性和一致性总要核查。缺证或冲突停在未知，不按业务偏差给分。 |
| 仅留证 | 只可在 `recordable` 中逐名选择合同要求留原件而不判值的关系。例如额外中间快照中的界面细节或未规定的普通 GET 总数。相同动作内的重复读取保留各自独立的完整收发，逐份核来源、查询、通道和业务结果。核源、受控代次、防抖、切源、保存和恢复的原约束不受影响。 |
| 尚未决定 | 缺原文、签准或业务预期时，独立方停止编译。未决不能填入仅留证、默认值或任意通过条件。编译和静态列举都不产生实测或通过计数。 |

每项只提交 `{schema,binding,checks,record_only}`。前两项取自目录。`record_only=null` 表示全部比较。否则它恰为 `{binding,inspector,basis,relations}`，分别是本项定义摘要、与 `oracle.inspector` 相同的独立主体摘要、该主体在首动作前对本键及这些关系作出的非空签准原件 SHA-256、按名称排序且无重复的非空明细。签准方须事先确认该范围符合业务合同，独立核实原件、身份、签准权限和时间，再固定引用。摘要本身不能证明签准。不得提交私下依据或凭据。禁止通配、全忽略、移用其他键、跳过原件检验或事后选择。每一项 `checks` 恰含其余全部关系，每个值必须是目录对应列表中同类型的标量，整数不能代替布尔值。没有表达式、回调、选择器或通过标志。

~~~python
packet = dict(schema=schema["schema"], binding=schema["binding"],
              checks=independent_comparisons, record_only=approved_scope)
step_digest = expectation(definition=d, predicates=packet)
~~~

`expectation` 给出 `fingerprint({schema,binding,checks:committed,record_only})`。一般项的 `committed` 为 `fingerprint(checks)`。第 2 项及其红版对照用逐关系映射 `{k: fingerprint([binding,k,v]) for k,v in checks.items()}`。这两个包的定义与独立主体相同，可分别签准不同的仅留证关系和依据。每边均须完整比较其余关系，两边实际比较的交集中至少有一个关系值不同。仅变更依据或移除比较不能制造差异。小值域的摘要不能保密，判据及选择文件都由保管方私存。

`compile_predicates` 的前两项与 `read_actions` 相同。它重核原文和 216 个定义，编译同序的包及独立的红版入口包，返回 `{program,steps:[{stable_id,expect}],defect,selection}`。保管方逐项核对映射，把摘要分别写入 `cases[].steps[].expect` 和 `red.defect`，同时原样写入 `selection={schema,program,steps,red}`。这里的 `steps` 是 216 个取指纹前的对象，`red` 是同结构的单个红版对象。输入、不同调用的输出和每项的关系清单各自独立。修改已发选择文件仍须被拒绝。旧版文件不得混用。

冻结十件原文与独立引用后，`read_intake` 逐键核程序、主体、范围、入口关系的值域及其与步骤和红版摘要的对应。`bind_selection` 复核双方并按原顺序返回候选范围。`freeze_selection` 为 `field.json` 的 `prepare.freeze.retention` 固定 216 个同序范围，其中下标 1 为 `{candidate,red}`，两个值各自为签准范围或 null。候选实测与晋级使用前者，初次红版与恢复复验使用后者。服务端由已核行动确定使用哪侧。实测端不接收关系预期或承诺表。每个阶段有自己的完整原件，重开仍按原绑定和原流复算。

[固定关系目录](isolated/predicates.py) 只从动作定义选关系，观测结果不能增删关系。单值域用于强制约束，多值域供独立方表达具体预期。行为相同的页面可以有不同的 DOM、请求交错、像素、无关文字和错误条数。

- 请求按用途区分直接 API、页面、核源、扣留和放行。逐项计算查询词及页次、选中回读、外部 ID 对应的完整路径、同名区别、来源和成员归属。选中项已缓存时允许保留回显而不额外发选中查询。权限另核原始状态。
- 每次动作有独立原件。`generation/g` 核上游、变体和到达位置。`state/pending-i`、`issued`、`release-i` 和 `settled` 关联最新已发代次和实际放行次序。旧代即使部门相同也不能代替新代，网络中断不能充当已送达的受控业务错误。
- 13 至 20 项浏览，首次放行和最终观察各有一个 `coverage` 组。组内可直接比较对应 `state` 或 `change`，也可在执行前选定 `window/latest.applied` 覆盖两组，把没有单独业务断言的瞬时关系逐名签准仅留证。此关系从最新请求的 pending、该动作回读、issued、按实收次序的两次放行、settled 一直核到 deliver 动作回读。未收件不能出现最新结果的标识或路径。收件后展示了完整目标就不能撤回，前后可见选项内容必须有变化。每一帧和请求的归属仍须从原流重算。
- 两种选择都必须核 `window/obsolete.unaffected` 和 `window/latest.visible`。前者按实收顺序、双份上游、送达正文、查询和观察窗口排查旧结果、撤回、过期查询和错误。后者核 deliver 最后一帧真实露出的完整路径与外部 ID。收件不等于渲染完成。各帧位置可以变化，不能用相邻两帧相同或最后一帧恢复替代整个窗口的证据。
- 23 项重试须比较放行后到重试前的错误状态，另核受控失败、未扣留的重试和实回。30 至 209 项逐个 `issued` 和 `release-i` 比较目标、选择控件显示与启用、未选中、错误、诊断、候选归属和代次标记。额外阶段和整段比较不能更改 180 组 702 态分母。
- `change/issue-i` 比较扣留开始或上次 pending 到本次 pending。`change/release-i` 从 issued 或上一个实际收件后的帧比到本次收件后的帧，按放行次序定位，`i` 仍是从 0 起的发出序号。`change/settled` 对照末次放行，`change/retry` 对照重试前后。`.same-*` 逐项比较查询、选项、分页、禁用、错误或成员与选择变化。浏览的 `.loading` 按前后组合为 `off-off off-on on-on on-off`。`signals.loading` 是本帧选择器列表内无测试标识的直接段落在 `signals.messages` 的索引，依据其实际可见性取值。其他页面提示、控件禁用或请求未完均不能代替加载提示。
- `window/loading`、`window/error` 汇总从扣留开始到末动作的所有具名状态和动作回读中是否曾出现对应提示。`all-frames/` 下的同名关系还包括扣留前的动作回读。浏览和重试有加载提示观测，审批竞态另核审批控件和错误。`window/held-i.loading` 和 `window/held-i.throughout-loading` 分别核该代已发未送达期间是否有一帧或每帧显示加载，错误同理。每代必须有对应采样。`observations_for` 返回的 `timeline` 将每帧序号与当时的 `[请求序号,从 1 起算的代次]` 对应，投影的 `held` 保留代次。整段关系只描述实际采样点，不推断采样间隙。每次受控上游、放行、收件与原始帧仍全部必需。
- 浏览和重试用 `.next-present`、`.query-present` 区分分页和搜索控件缺席与禁用、空值。`same-query`、`same-options`、`same-pager` 等内容变化由 `content` 中该字段的原文摘要重算，包括各选项的标识和文本。比较的是指定字段前后一致性，无需预知整个页面。两个不同的未识别文本不会因为都映射成 `other` 而被认作相同。是否存在与内容是否变化分别签准。
- 审批候选的 `signals.members` 逐个保存 DOM 顺序、控件名、可见标志、原文及对应的零基布局下标。无框隐藏节点的下标为 null。与 `fullChoices`、有布局的 `choices`、框及表面同帧对账。投影 `members` 逐行列出控件、符号文本、下标、视口内露出、可用、行启用和行中心命中标志。`candidates` 为完整 DOM 列表，`choices` 为有正面积且经视口、祖先裁切和实际命中核实的露出列表。`available` 要求行与选择控件各自可见、启用且各自中心命中自身或子节点。选择控件按唯一名称定位，行按对应下标和名称定位。两处 `surfaces` 命中单独保留，遮挡产生可用性差异，错绑、缺测或歧义导致证据不足。打开审批人选择框后按 `view/i:approver.choices` 及 `.available` 核展示和可用成员。
- 移动端 `view/1:geometry/first-option` 与触屏或移动键盘对应动作中的 `first-option` 使用列表首个部门节点，排除“全部”，不因隐藏、禁用、越界或遮挡改取下一条。与其他具名控件同样提供 `.inside-x .inside-y .visible .enabled .hit`。按实测矩形向外取整数边界，零宽高仍为零。
- 六个附测分开记录。编号键盘路径从真实页面用 Tab 导航，先取得可信键事件和触发器焦点变更，再按定义用按键或逐键输入。禁用快捷聚焦、脚本派发和鼠标代键盘。Enter 不一定触发点击。若产生点击，同一动作内须恰有一对先后可信的 Enter 与零计数无指针点击。`node` 是观察器按文档用 WeakMap 分配给实际目标元素的正整数。同一对的节点、非空目标名、非空标签、角色和下一页标识均须一致，不能只凭共享的分页容器名或缺失字段推定同一。触屏两项使用真实触摸输入，点击对照只在指定动作允许鼠标。
- `.inside-x`、`.inside-y` 各自核控件边缘是否在该轴的实测视口内。选定横向关系不会替纵向指定预期。原流保留控件盒、标题、截断、列表滚动和输入焦点，不加尺寸容差。`.focus=listbox` 须有同帧列表、实际活动元素等于列表的 `signals.list_focus`，以及与焦点一致的 `signals.list_owner` 控件名和标签。列表存在、选项高亮和搜索框聚焦分别记录，不能代替实际列表焦点。
- 同帧按文档顺序核选项名称、显示、盒、表面、文字和控件明细。隐藏节点可没有布局盒，可见节点缺盒、配对属性冲突或同一触发器展开属性不符均阻断。完整但显示错误、被遮挡或禁用的控件仍可产生业务差异。末次保存分开复核 PUT、直接 GET、数据库和刷新读回。

- 编号浏览器步骤在每次已核导航完成后安装一次原生事件监听。同一文档内，`dom.node` 是正整数，来自按元素分配的 `WeakMap`。`tag` 必须非空且随该编号保持不变。记录批次、动作、收件、滚动和收起都不重置编号。相同标签的新元素可以领取新编号。离页或关闭后不接收该文档的输入，重入须有各自的导航、文档请求、响应和完成记录，才允许重用编号。采集先留整批，首次和重开均按 [input_documents](isolated/observations.py) 从原流核对，失败前缀也不允许身份冲突。

#### 同一快照的焦点与控件

[采集器](isolated/browser.py) 在每份快照中只读取一次 `document.activeElement`。`focused_tag` 是该节点的标签，`focused` 是最近的具名祖先或节点本身的标识，`focused_next` 来自同一节点到 `.btn-next` 的查找。部门列表的 `signals.list_focus` 和审批选择框的 `signals.panel.focus` 也使用该节点。焦点在文档主体时不能同时落在内部控件。审批选择框的焦点不能同时落在独立的翻页按钮或保存控件上。若首列表位于选择框内，焦点在列表自身时记录 `inside` 和 `list_focus=true`。列表有活动选项不代表列表获得焦点，同一具名祖先也不能证明焦点一定在它的输入框上。

`panel.focus=input` 表示焦点就是外框内唯一的 `input[role=combobox]`，此时 `panel.filter` 有读数，允许空串。按同一提示的 `message_nodes` 标签、`hints` 盒号、`details` 角色以及本帧可证的后代关系识别该输入。`closest('[data-testid]')` 从自身查起，输入有该属性时 `focused` 必须取它的原值，包括空串。没有该属性时才向上查找，已知为列表直接子节点时可核列表的最近标识。盒的合成标签不充当属性值。外框已具名，因此输入的最近标识不能缺失，但中间仍可有更近的具名节点。仅知标签、角色、相同名字或外部另有同类输入，都不足以断定对象相同。`inside` 可以是另一个输入或子孙。

`focused` 以及搜索框经 `aria-activedescendant` 和 `getElementById` 实际解析到的 `signals.active` 分别核对。凡指向审批候选，其完整标识须在本帧 `signals.members` 内。部门选项和“全部”须在 `signals.options` 内。两份清单按当前文档采集，包括无布局盒的节点，不能用可见子集、前 25 条文本、另一控件的同尾号或上一帧的行代替。存在本身不证明可见、可点、已选或属于当前弹层。焦点引用完整查询中的行时，至少要有一个同名节点能放在该焦点所在的位置。判断时合并命中、子树顺序和完整文本范围。若所有同名候选都必在框内，指向其中一行或其后代的焦点不能同时在框外。同名行归属不明时仍按原有观察步骤核定，缺少必需的展示归属保留未证。

若 `panel.fallback=popup`，弹层没有元素子项。此时归属成员只能是弹层自身。若这个节点提供了 `focused` 的最近标识，焦点也只能在它自身。它的角色是 `listbox`，与唯一输入的 `combobox` 角色互斥，即使标签同为 `INPUT`。有同节点菜单提示时核回 `focused_tag`，有列表引用时 `list_focus` 须与该节点是否为首列表一致。没有盒也保留这些关系。其他同名节点仍可独立解释焦点，但须满足同一帧的内外位置及顺序。仅有一个归属成员、未触发补读或从子项补读，都不能单独证明该成员没有后代。

选择框由文档中第一个匹配取得。`panel.focus` 按这个元素与活动元素的身份、包含关系计算。框内的匿名子孙可从更近的菜单、入口、审批区或成员取得名称。框外的另一个同名元素可以是首框的后继。仅一个布局盒不能确定全页同名节点的个数。独立翻页与保存控件的限制不变。

非空 `signals.panel` 必有 `copies`。采集器从同次已读的 `named` 按文档顺序取出首框以外的全部同名元素，含隐藏及无盒元素。每个元素仅占一行 `[inside, nearest, box, ...hints]`，没有其他同名元素时为 `[]`。同帧按以下来源复核，旧工具原件只按原版核对，不补字段。

- `inside` 取首框对该元素的 `contains`，为真的行只能构成前缀。`nearest` 取该元素与活动元素从自身起查到的最近具名节点是否为同一对象。至多一行为真，且须与 `focused` 及焦点内外一致。若最近标识为选择框名而各行均为假，最近节点就是首框。已确定的首列表焦点还须使用同一个最近节点。
- `box` 是 `positions` 中的零基下标或 null。后面的每个整数是该对象在拼接后的提示查询中的零基位置，按序逐次列出。各行不能复用同一盒或提示位置。其余同名盒和同名提示归首框。每次引用都要与原始提示、盒、前序和同帧列表引用相符。框内同名节点仍受首框完整文本、裁切、命中及后继边界约束。
- 同名布局盒仍只允许至多一个。只有后续元素出盒时，保留该盒的原始量测，不能将它的可见、启用、中心命中或开启点转给首框。首框无盒时仍保留首框的实际样式与启用读数。无盒不等于无节点。同一帧缺少这些必要引用或记录互相矛盾时停止，不能凭名称重建。引用不跨帧，也不参与业务比较。

`entry` 和 `section` 给出各自标识在全页出现的次数。每个已知节点占一个位置。已知框内节点耗尽全部次数时，框外焦点不能以该名为最近标识。反向也要核对，若所有位置都在框外或是与该焦点互斥的叶节点，框内焦点同样不能使用该名。未分配的位置仍可在任一侧。只读到首个匹配或局部提示时，不能断言全页唯一，也不能由可行位置推定未读的层级。

若已识别出获焦输入，且它自身没有标识，[复核器](isolated/interaction.py) 对完整查询中每个可能的同名节点分别核对。要成为最近具名祖先，同一个节点须在外框内、包含该输入，且位于该输入的其他具名祖先之下。同点命中、各查询的实际顺序、连续子树、裁切和文本位置必须同时允许这个排列。不能从两个同名节点各取一部分条件。无盒同名节点也能成为最近祖先。仅有分点命中、重名或提示追加顺序时，保留仍然可能的排列。查找范围不完整时不据此确认某个具体节点。

部门菜单自身有 `data-testid`。若菜单提示查询读到了这个获焦输入，而最近标识指向一行，该行必须在菜单内。行若在菜单外，向上查找会先遇到菜单。凡是此处有盒且角色并非 `option` 的具名行，菜单提示中都须有同一盒的读数，次序在输入之前。无盒行未测角色时仍可因 `role=option` 而未列入提示。仅知输入标签或焦点在框内，无法断定是哪一个输入。

原控件查询排在追加提示之前。在能确定属于原查询的盒中，标签 `next` 能证明存在 `.btn-next` 类，若该盒包含获焦输入，`focused_next` 也须为真。仅凭追加提示的同名标识无法推出该类存在。这些核对限于同一份快照，不改变业务比较项。

[部门控件](../frontend/src/components/admin/AdminDepartmentPicker.vue) 展开后可由搜索输入框持有焦点，同时高亮另一行。列表即使未获焦点也在菜单内。若菜单内还嵌有[审批选择框](../frontend/src/components/settings/QuotaResetApprovalSettings.vue)，列表最近的名称可以来自中间层。只有 `list_focus` 为真时才按这个列表核当前焦点的标签和最近名称。此时列表在选择框内与 `panel.focus=inside` 必须相符，列表自身不能同时是组合输入。命中分页容器名时须有同帧分页文本读数，另有下一页祖先时须有下一页按钮的禁用状态读数。空文本、禁用、未命中中心与节点缺失分开处理。控件缺少某个属性也不能据此推断控件不存在。

[身份核对](isolated/interaction.py) 按各次读取分别执行，包含动作视图、收件原态、展开、滚动、返回、收起和被动采到的变化。原生事件的目标与关联元素各自核对标签和祖先。不同读取间可发生焦点转移或控件重建，不用先前事件或后续快照补写当前状态。采集先保留原帧再停止有冲突的操作。重开和独立复算同样核对原帧，失败前缀只核已留下的快照，不要求补采后续动作。

#### 同步读取的来源与子集

编号探针在 [SNAPSHOT](isolated/browser.py) 的一次同步读取内取得下列原件。采集端在记下原帧后、下一次输入前执行 [check_readings 和 scroll_owners](isolated/interaction.py)。[原流检查](isolated/observations.py) 还核字段类型、边界和几何量，由原流重算、独判和重开共用。每个动作、收件、展开、滚动、收回和被动变化分别核对，不能跨帧借值。

| 读取来源 | 必须能从同帧复核的关系 | 单凭这些读数无法推出的事实 |
| --- | --- | --- |
| 审批选择框 | `signals.approver`、`signals.panel` 与外层 `selected` 文本同时存在或同时缺席。可见性与启用性各对该框自己的表面和禁用读数。已归属弹层的成员原文按文档顺序出现在外层文本中，嵌套节点可以共享文本。 | 外层文本还可含占位、内层选择区及隐藏内容。它无需与 `panel.selection` 相等。不能从文本推断已选成员。 |
| 框内唯一的 `input[role=combobox]` | `panel.filter` 为字符串，空串也是读数。没有唯一输入时它为 null，同时没有该输入的 `id`、`expanded`、输入焦点或由它定位的弹层归属。`id` 取非空 `aria-controls`，定位的是 DOM id。 | 输入存在时属性仍可缺失。输入值和选择区文本独立读取，外框的展开属性也不代替输入属性。单有 id 不能证明弹层存在、可见或属于当前框。 |
| 审批成员 | `members` 和 `fullChoices` 覆盖全体。按布局下标逐个核名称、样式和顺序。`panel.rows` 每个节点一项，同一弹层的子树在全体成员中占连续一段，也可能为空。已显示的外框在有盒的所属成员之前。`panel.selected` 是按原始测试标识、按文档顺序过滤的结果，每次出现最多使用一次。有盒节点按 `aria-selected` 原值是否为 `true` 决定是否入列。无盒节点可以入列，也可以不入列。 | 相同标识的多个节点可各出现一次。若无盒同名节点存在多种可行对应，不指定其中某个写者或节点。业务符号、显示文字与测试标识不可互换。选中不要求全部同时在屏内。 |
| 部门选项与翻页 | `signals.options` 含“全部”和无盒节点。盒的序号与完整列表对应。`options` 文本排除“全部”，它和审批 `choices`、警告 `errors` 各自只取有盒的前 25 条，仍保留样式隐藏项。下一页禁用读数要求有分页容器文本，空文本有效。 | 高亮不证明选中。分页容器可没有下一页按钮。搜索词、标题、触发器标签和按钮禁用属性有各自来源。 |
| 提示、警告、诊断 | `hints` 按菜单提示、警告、诊断、后继节点的次序关联同一批盒。单次查询不能重复引用同一盒。跨查询可复用同一节点，须核对原文、名称、样式、角色和共有次序。若也是选项，按各自完整查询核回。具名和无盒节点给出控件计数的下界。 | 无盒处的 null 下标不标识节点。警告、非警告后继文本、加载与空提示不互相代替。没有可证的节点对应时不凭同名强行配对。 |
| 列表与弹层 | 同一帧内的列表裁切须与列表尺寸和滚动位置相符，弹层裁切须与其原滚动容器相符。滚动容器须来自采集器支持的纵向滚动模式。 | 页面滚动、部门列表滚动和审批弹层滚动分别记录。滚轮输入点不能证明行中心命中。 |

#### 同步读取中的节点关系

[SNAPSHOT](isolated/browser.py) 与 [ListRead、query_nodes、directory_tree](isolated/interaction.py) 只使用当帧对象。一个非空盒下标对应采集器 `positions` 中的同一元素。当次读取只在菜单内查询全部 `[role=listbox]` 后代，范围不含菜单自身，取文档序首项。新工具的 `signals.list_refs` 为必有字段。在下列任一条件成立时记录三个数组 `[refs, rows, matches]`，其余情况须为 null。原版证据沿原工具保管，不能补字段或借用另一帧的引用。

1. 菜单后代中查到列表框。
2. 同一全页计数标识（部门入口或审批区）出现在菜单提示和全局警告或非警告后继中，双方各有至少一个对应的 `hints` 下标为 null。按各查询及其空下标重算该条件，隐藏但有盒仍按盒号处理。此处只复用原同步读取的对象。无列表时首列表与最近名称引用均为 0，`matches` 为空数组，`list` 与 `list_owner` 仍为 null。

两次查询共享的位置要按同一前序核回原读数。若两次枚举各自用尽全页该名称的全部位置，它们必须逐一对应。若只共用部分位置，允许其余同名节点在菜单外。首框内两处读数之间的节点仍在该框内，不能借给框外的紧邻后继。无表时计数标识的不同盒、无盒提示、无盒警告和无盒后继各按可证的不同位置计数。文字相同不能合并位置，文字相异也不能让同一引用读到两个值。

- `refs` 先列菜单、首个列表、从列表自身起最近的带 `data-testid` 的元素、首个选择框、已归属的弹层。后两者缺席时各用 0。再按 `boxes`、`signals.panel.copies`（无框时为空段）、`signals.options`、`signals.members`、`hints` 的完整顺序逐项引用，包括未出盒的同名框、选项、成员和提示。相同元素跨查询复用同一引用。名称、文本和位置均不作身份键。
- `rows` 按文档前序从 1 编号。每项为 `[parent, mask]`。正数是实际父元素的编号，负数的绝对值是向上跳过未列元素后最近的表内祖先，0 表示表内没有祖先。掩码按位记录是否有 `data-testid` 属性（1）、是否匹配列表框角色（2）、是否在当次菜单提示查询中（4）、是否在全局警告查询中（8）。后两组从原查询的元素集合取得，分别按表内顺序核回提示与警告引用。所有引用共用一个前序，子树连续，已闭合的子树不能重新进入。表中另含同次菜单查询的所有列表框和列表到最近名称之间的每一级匿名节点。编号仅在本次同步读取中有效。
- `matches` 是菜单内全部匹配列表框的引用序列，包括匿名或无盒节点，须与前序、菜单范围和角色位完全相符。首项须为实取列表。从它起沿直接父元素连续回溯到第一个有名称属性的节点，核 `list_owner[0]`。列表自己有该属性时就取自身。若列表也是提示，`list_owner[1]` 须与该提示的标签相同。若它有盒，`list[2:6]` 与该盒的 `details[5:9]` 同源。两者依次为客户区宽、滚动宽、客户区高、滚动高，不能用边框尺寸替代。
- 最近名称、盒与提示所指的节点共用全页查询。按前序取出所有已知名称匹配部门选项（含全选）或审批候选的引用，须与各自完整枚举逐个相符。即使节点无盒或因角色而不进菜单提示，也不能拿别处同名的元素补位。部门入口与审批区只记录全页数量。同一引用在多处出现只计一次，不同引用分别计数，已知数不能超过实录数。未列节点仍可占用余数。
- 列表直属标记、弹层内成员、菜单提示、列表裁切和各盒祖先关系须同时对应这组引用。即使两轴均为 visible，列表的每个有盒后代仍有该层裁切，列表自身没有。直属子项的首层就是列表，跨过未列元素时可以另有内层裁切。列表和弹层可以同一、嵌套或分离，归属根据原读数复核。只有部门列表裁切的审批行不能借它的滚动余量证明可达。
- [滚动归属](isolated/interaction.py) 从已归属的弹层自身向上，止于选择框之前，取第一个纵向模式为 `auto`、`scroll` 或 `overlay` 的元素。即使滚动余量为零也须核对。直属子盒共用裁切链。与父盒相比，只能在链首多出父元素自身的裁切。若有未列层，行的内部裁切未必来自弹层。一个未列祖先只能包住连续的一段间接子树，不能跨过表内直属节点。各盒的同一容器及其向外的链须一致，客户区起点须符合原始边界加上各自的客户区内缩量。
- [clip_paths](isolated/interaction.py) 从子树向外核对各分支共同允许的裁切链后缀。没有单独出盒的表内节点仍只占一层，普通节点可不产生裁切。定位到首列表或滚动容器时须保留该层和完整外侧链。未列出的中间层可以贡献多层裁切，但不能跨过查找范围内已证的首个纵向容器。各分支必须能在同一个父节点接上同一段后缀。不能从名称或相同的裁切数值反推节点相同。
- [scroll_targets](isolated/interaction.py) 沿同一条查找路径从内向外核对可能的来源。每种解释须同时符合补读起点、查询覆盖和全部出盒后代。未列容器若跨多个分支，所有相关分支都须能在跳过的区间内接上该层，再以同一条外链到达共同的表内父节点。已知有盒的来源至多一个。若还有更外的来源，它的有盒后代就要多出这个盒，与记录的后代集合不符。
- 当该容器正是首个列表时，采集器优先记为 `list`，`panel.port` 保留该层原值。分离的容器记为 `panel`，可与 `list` 嵌套。两层均参与裁切，但部门行只计列表余量，审批行只计独立弹层余量。容器的裁切只会出现在严格后代的链上，容器自身不借用这段余量。

#### 同帧裁切补读

非空的 `signals.panel` 必有 `fallback`。它记录 [SNAPSHOT](isolated/browser.py) 在同一次读取中实际传给 `clips` 的补读起点。先从每个出盒元素的父元素向外读裁切，选中的滚动容器已经入缓存时就不补读。此后仅沿原路径使用一次 `popup.firstElementChild ?? popup`。不另查时点或触发操作。旧工具原件仍按旧版核对，不填补该字段。

| `fallback` | 原采集路径与核对条件 |
| --- | --- |
| `null` | 没有补读。若有容器，至少一条盒链已读到它且 `port` 与之相符。若没有容器，`port` 和 `wheel` 均空，查找范围内不得漏掉已证纵向滚动层。选择框自身在查找范围外。 |
| `child` | 从首个元素子项补读，首个检查对象是弹层自身。原盒链未经过选中的容器，补读一定取得它的 `port`。该子项可以没有名称或独立盒。 |
| `popup` | 弹层没有元素子项。补读从弹层的父元素向外检查，若取得 `port`，容器必在弹层之外。若未取得，容器只能是弹层自身，已证的外层可同时有纵向滚动样式。 |

补读要求弹层归属已证。按同帧引用、成员顺序、角色、标题来源、裁切及实测盒交叉核对。无元素子项的弹层可以有文本或自身标题，不能有来自后代的标题。成员归属使用包含自身的 `contains`。即使没有部门列表，无元素子项的弹层若有归属成员，该成员只能是弹层自身。若独立容器已记录且有盒的归属成员缺少该层裁切，只有弹层自身兼作滚动容器和首个归属成员才可成立，仍核客户区、向外裁切与实际命中。

滚轮采样独立取自选中的容器。非空轮点要求该元素满足 `shown`。在具名盒或提示查询内却没有盒的元素不能提供该轮点。同名的不同引用各自核对。查询外的元素仍可能有盒并命中。若间接边或查询范围仍允许这种解释，不能借邻近盒的中心断定轮点。

[tree_hits](isolated/interaction.py) 把轮点与每个盒的原始中心、裁切后四个象限采样点和非空打开点放在同一帧核对。只有实际传给 `elementFromPoint` 的坐标相同才共用这次命中。若某盒同点命中或已知包含该容器内的节点，且自己的链不含容器，它只能是容器自身或其祖先。这样的盒须同时包含弹层、所有归属成员及所有带该层裁切的盒。按同一条祖先链核对次序、区间、提示覆盖、标题和文字。已知祖先也继承该轮点的命中。不同采样点、相同名称或相同边框不能单独确定关系。

有当帧引用时直接核弹层所在子树。无部门列表时，菜单的严格后代中不能有该弹层或包含它的节点，否则完整的列表框查询不会为空。若菜单已经读到容器内的成员，且另有菜单后代盒缺少该层裁切，菜单就只能包住整个容器，同样不能漏掉列表框。即使补读前没有任何盒读到容器，仍核这一范围和归属成员的 `textContent.trim()`，包括隐藏及无盒成员。弹层自身也可兼作成员。带该层裁切的命中盒是容器的严格后代，它可以只包含部分成员或与成员并列。菜单也可位于弹层内部。空轮点本身不能确定遮挡者或推断弹层不存在。

若只能由某一实测盒提供滚动读数，客户区、滚动尺寸、原四边的中心取整点和同坐标命中均核该盒。从每个有盒后代的裁切链中去掉容器及更内层的裁切，余下部分须与容器自己的完整链按序相等。空链、重复层和隐藏但出盒的成员同样适用。无部门列表时也按已证的成员身份核这条关系。外层滚动样式、未取整中心命中或空轮点均不能独立证明归属。轮点和 `port` 可同时为空，不能据此推算滚动距离。补读起点只参与原件一致性复核，不增加判点或授予滚动操作。

没有局部编号时沿用 [bind_queries](isolated/interaction.py) 复核各片段。对同时出现在部门选项或审批成员完整查询中的提示，按各查询的原始顺序正反扫描，求每次出现的最早和最晚位置。两端相同就能确定节点。无盒且仍有多个位置时，只尝试同名、同样式读数、同文本且无盒的实际成员。每个查询内按严格递增的位置逐一对应，不同查询可指向同一节点。

若 `fallback=popup` 且存在归属成员，该位置已由 `contains` 和补读起点确定为弹层自身。它的角色是 `listbox`，不能同时是全页查询中的 `alert`。无部门列表时它也不能出现在菜单后代查询中，否则菜单已含列表框。它仍保留在完整成员序列中。正反扫描与区间内尝试均排除这一位置，其他同名同文的位置逐次独立核对。隐藏但有盒的警告仍按实际盒号核对。若补读从子项开始或根本没有补读，单凭归属成员只有一个，不能断定它就是弹层。

每次尝试沿用同一组节点核对文档顺序、菜单范围、弹层归属、最近名称、命中、标题和文本。若已有位置互相矛盾，无须继续展开其余组合。提示还没配齐时，暂不据此判定警告漏列。至少要找到一个同时满足全部约束的完整排列才可继续，仍有多解时不把某一排列记作实测身份。无盒警告与非警告后继至少占用两个不同的节点，菜单提示可与其中之一重合。

- 具名盒按文档顺序出现。其后追加的盒按第一次引用顺序出现。`hints` 是四个查询的拼接。对每个查询内的顺序、已确认的同一节点和祖先先于后代这些关系合并检查，任何自指或环都冲突。菜单、选择框和诊断都由文档首个匹配取得。若同帧表中已有更早的同名元素，即使均无盒、同文、又兼警告，也不能改指较晚的元素。后面同名的另一个节点可以有不同样式。表内未见更早节点不能证明未读范围内没有其他匹配。
- `following` 和 `candidate_alert` 指向选择框的 `nextElementSibling` 的两种互斥读数。它与选择框同父，不能是该框、该框拥有的弹层成员、弹层滚动容器的后代或首个诊断节点。后继及其之后的成员仍须能在完整成员表的弹层区段之后找到。若非警告后继只剩一个可用位置，全局警告不能再用同一位置。若文档顺序证明某节点位于框与紧邻兄弟之间，它一定在框内，其文本也须能在框内原文中找到。
- 同父意味着两者裁切祖先链一致，若同在菜单查询中，`message_nodes` 的列表直属标记也须一致。内层节点可以有额外裁切，外层祖先链须保留。同一滚动容器向外的链必须相同。部门列表包住选择框时，其裁切仍生效。若已证属于该框的行没有自己的滚动容器，不能借外层部门列表的滚动量声称候选可达。
- 同一子树在文档顺序中连续。已证在菜单内的具名节点、状态和警告必须符合菜单查询的收录顺序和范围，菜单查询排除 `role=option`。已证在菜单内的选择框若拥有弹层，菜单内就必须有 `listbox`。若菜单同时含有弹层内的节点和弹层外的成员，两个子树相交且菜单不能在弹层内，因此整个弹层都在菜单下。此时要核全部成员的收录条件，仍不推断菜单查到的第一个 `listbox` 就是这个弹层。
- 菜单查所有后代，范围不含菜单自身。样式隐藏仍会入列，排除一个选项也不排除它的后代。无盒成员若未记录角色，不能单凭具名判定它必须入列。全局警告若两个可选端点都在菜单内，就一定在菜单内。首尾已证在菜单内的警告和夹在其间的警告，须按顺序逐次在菜单提示中找到兼容的节点。
- 每个有盒元素的 `details[2]` 是自身标题，`details[3]` 优先取自身，否则取第一个带 `title` 的后代。空串表示属性存在。后者为 null 时自身及所有后代都不能带标题。它有值时，未单独量测的更早节点也可提供该值，不要求与任一已记录后代的标题相等。
- [tree_hits](isolated/interaction.py) 按浏览器运算顺序从原始边界和裁切链重建中心及象限采样点。一次读取在同一坐标上只有一个 `elementFromPoint` 结果，所有声称包含它的不同元素必须能沿同一条祖先链排列。文档顺序已知时，靠前者包含靠后者，二者之间的节点也在该子树内。没有相对顺序时，分别核对可能的包含方向。已证祖先继承后代在其他点的命中，不能在该点记为未命中。两个已证兄弟不能同时命中。坐标、样式或名称相同均不证明是同一元素。
- 展开安全点另有 `closest` 排除条件，命中元素不能在选项、按钮或清除目标内。只用已记录的角色和标签核对。滚轮点证明命中滚动容器或其后代。此时若另一盒也命中且其祖先链不含这个滚动容器，它只能是该容器或其祖先。没有命中不排除其他点命中，也不能由容器命中反推某一指定行命中。
- [text_ranges](isolated/interaction.py) 复核有文本原件的祖先和后代，包括无盒成员及框内选择区。采集器取 `textContent.trim()`，按 DOM 顺序拼接，去掉两端的 ECMAScript 空白和行终止符，保留内部换行、空白和重复文字，不自行插入分隔符。前 25 条限制作用于部分查询的条数，不截短每条文本。每个非空片段都须在祖先原文中有位置。不同子树的片段不重叠，嵌套节点可完整包含或共享同一段，只有局部交叉无法成立。保留后续重复位置供匹配，空文本不占字符。没有先后证据时不按查询拼接顺序强排，也不从相同文字反推同一节点。
- 每个需要嵌套的文字位置都复用命中检查的子树范围。按已证文档顺序夹在祖先与后代之间的所有节点也在该子树内，包括空文本节点和未读文本的具名盒。有盒的中间节点必须保留该祖先的裁切链后缀，可以另有内层裁切。无盒时不能把缺少量测当作空链。每次尝试的位置都要同时符合已证祖先的限制、菜单及列表的查询范围、警告顺序和标题读数。一次尝试冲突时仍检查其他位置，不得分别挑选互不相容的位置来满足不同查询。

这些关系不跨帧继承。未记录的父节点、缺少引用时空下标间的同一性、未被查询覆盖的中间元素、不同采样点的遮挡或某次应用写入来源均不能凭空补齐。一次被动读取中的冲突也不能用后来的正常读数覆盖。引用随原始向量复核，不加入事前业务比较域。无法确认必需结论时保留未证，不能靠某一种可能排列补证。

原流矛盾保留原件并阻断，不产生成功证明。原流自洽而必核归属未证时仍按原停点处理。独立结算保留能确定的差异及未证项。可见、可用及各代次的业务判定继续使用事前冻结的关系。

[探针装配](isolated/actions.py) 保持单个 `python3 -c` 参数连同末尾 NUL 不超过 131072 字节。编号浏览器只走 `Session`，由 `execute` 接收浏览器驱动。装配时从传入副本中留空非编号浏览器专用的 `race`、`focus`、`exercise`，以及仅用于独立准备、API、见证和回读命令的指定顶层函数。对三个模块的传入副本缩短前导缩进、去掉隐式续行的多余缩进，按 Python 词法删除字符串外的整行及行尾注释，压缩运算符和分隔符两侧的空格，保留点号、省略号及格式化字符串表达式所需空格。保留行号、字符串和原始 DOM 查询。装配时分别核对保留部分压缩前后的语法树，按实际传入字节计算摘要。非编号浏览器和纯 API 路径使用原模块字节。

#### 显示、滚动与实际命中

[同帧读取](isolated/browser.py) 依次记录 DOM 成员、样式、原始边界、裁切链和命中。`signals.details[i][9]` 对应 `boxes[i]` 和 `surfaces[i]`，含部门节点顺序号或 null、由内到外的裁切祖先、裁切后四个象限中心是否命中自身或后代、`getBoundingClientRect()` 的 left、top、right、bottom 十进制原值字符串。保留原控件中心的独立命中。无正面积交集时没有象限读数。相矛盾的命中、测量缺项、裁切所属列表或向外取整框不符均拒绝。重算按原值交叉核对整数边界和视口，`edge_offsets` 依左上右下保留向外为正的差值。横纵分别严格判定，亚像素越界也不舍入放过。

选择框的 `panel.point` 是控件中心向下取整后、命中自身或后代且符合展开条件的指针坐标。同一帧同一元素在相同坐标的重复命中读数必须一致，不同元素共同命中时再核上述祖先关系。非空安全点若恰好等于未取整中心，`surfaces` 的该控件中心必须命中。裁切后的象限采样与其他采样重合时也须一致。非整数中心和取整点可能不同，安全点缺失也不能反推中心未命中。`panel.wheel` 属于滚动容器，不替代候选行或选择框的命中。各帧的真实未命中照常交给事前冻结的比较。

若同帧能定位滚动容器的盒，`panel.wheel` 使用该盒未取整四边求中心，再分别向下取整。滚轮没有展开点的附加排除条件。样式可见且正面积时，轮点为空就表示该坐标未命中，须与同一位置的中心、象限及已证后代命中相容。边框不对称时，实测轮点可能落在客户区外。容器未被盒查询覆盖时仍核视口、已知客户区和命中归属，不能用客户区推算外框中心。静止时如实保留边框命中，零余量本身不能证明候选完整、可见或可选。分段滚动只允许独立弹层的客户区内轮点，另核方向、余量和操作前后实效。确需滚动却缺少这些条件时按原路径记未证，已有操作后前提不成立则停查。不得改点、改层或补滚。

[布局复核](isolated/observations.py) 从实测视口逐层扣除各轴裁切。`exposure` 依次区分样式隐藏、零面积、被裁掉、列表内可滚动到、相交但尚未证实露出和实际露出。中心未命中时，仍可由同帧局部命中证明露出。所有采样点未命中不能证明完全不可见。只有所属列表的真实可滚动轴和实测余量能提供滚动范围，不能跨越另一层固定裁切。

[options](isolated/predicates.py) 的 `dom styled visible reachable usable` 分别返回全部、样式显示、有露出证据、露出或按列表尺寸可达、启用且中心命中的部门行。`option_layout` 保留对应下标和各项布尔值。单一目标须在本帧露出，整页还核至少有实际展示、其余行有对应可达范围及全部有序身份和路径。可达范围不证明实际滚到过，也不要求所有行同时在屏。移动端仍按首个部门节点取证。样式显示、DOM 存在、命中、启用分别留存。

`signals.hints` 将提示与同帧几何读数绑定。部门空结果读列表内独立具名段落，审批候选空结果读选择框紧邻的非告警文案。`.empty-hint`、加载、错误和诊断分别核准。提示未能确证露出时，不能据此证明相应提示从未出现，也不能把两次未证比较为相同。

#### 浏览窗口的时序证据

[watch_directory](isolated/browser.py) 从最新请求已扣留到 deliver 末帧被动记录部门菜单的 DOM 变化批次和相关滚动。没有新业务动作、等待时长或固定帧数。原 `signals.watch` 含观察点、连续游标、单调时刻、截断标志和各批原态。每次放行前只清点已观察到的变化，`cut` 为发出下标、此前最后批次号和浏览器时刻。重算核游标顺序、时刻和放行代次，丢批、截断或无法对账即阻断。`trail` 记录批次、时刻、来源、被移除的选项、该批投影和是否在此次放行前。`received` 按实收顺序列出请求号、代次、放行和收件事件号。批次本身不冒充独立收件。

- `window/obsolete.condition` 区分新请求仍被扣留（`held`）、已送达并展示（`presented`）和已送达但展示待证（`awaiting-paint`）。`window/obsolete.effect` 可分别预先比较原有展示受到保护（`preserved`）和新代有独立来源的延迟呈现（`deferred`）。仅后者可解释与新代完整结果相符、没有独立冲突的加载收尾和分页消失。两项可事前单列留证，不能代替两个必判关系。
- 目击已展示的新结果撤回时记 `regressed`，即使随后恢复也保留差异。旧结果或提前出现的新结果等冲突记 `conflict`。只有相同外观却缺乏对应来源、同批移除后恢复未见中间画面、无法解释的变化或未证露出，均不得推出无影响。`unproven` 和 null 不能编译为合格预期。结论只及实际收件和记录到的现象，不证明具体 JavaScript 写入者、不可见的同值写入或未采到的瞬间。

- `window/obsolete.waiting` 在旧代先收时，从旧代放行前末次读数核到新代放行前，包括下次放行前已排空的变化批次。已经露出且持续可见记 `retained`，中途才出现记 `late`，明确提前消失记 `withdrawn`，从未确认或证据不足记 `unproven`。新代先收时记 `released`。有证撤回使 `.effect=regressed` 且 `.unaffected=false`。始终未见不能证明未受影响，迟显本身也不能证明旧代写入。等待关系可事前单列留证，整窗影响和末帧展示仍必判。

#### 审批失败和应用自主核源

[candidate_errors](isolated/predicates.py) 从末次发出前后的状态起，按实收顺序检查候选失败。原态 `signals.candidate_alert` 是选择框紧邻告警在 `signals.alerts` 中的下标或 null，和空提示、诊断、全页错误分开。重算核同帧位置、实际露出、文本、目标、控件状态、上游成员与受控失败正文。每个 issued、release-i、settled 和 deliver 点可事前分别绑定 `error/<点>.effect` 与 `.origin`。前者记录未见、出现、保持、变化或消失，后者只在当代是唯一可归的失败时记 `current`。多代同形失败无法由相邻文本或最后一次送达认定写者。目标尚未失败却出现可核的候选错误、已见错误跨过旧代送达后消失，均保留冲突。无法区分的变化保留未证。`window/candidate-error.consistent` 和逐次目标、资格、诊断等原比较仍为必核项。

同版 [read_actions](isolated/directory.py) 返回按稳定键列出的 `source_recheck_limits`。180 组中只有最后发出的候选代受控为错误的组有一次可选当代核源额度，其余为零。事前按此上界核预算，不增原总限额，也不要求应用一定发出。`generation/g.source-reads` 的 g 是最后发出代次，可单列留证。首次和重开均按 [recheck_origin](isolated/interaction.py) 及 [source_recheck](isolated/observations.py) 核对。

1. 只接收应用自身在同一审批文档、原来源和部门的当代受控 503 释放后、相应状态取样前发出的既有无参数配置 GET。核对主帧、原请求、所有扣留、放行前缀和游标，不用部门相同或时间重叠证明代次。观察端不发 GET。没有受控失败收件依据、已做面板输入、跨代、重试、越界或超额即停。
2. 原 `service` 保留实际时序。`source-read` 绑定文档、父请求、放行事件、发出下标、放行位次、来源、部门和请求类型。若回调交错，仅等已在读的父响应关联收件。`source-upstream` 与浏览器 `response/body` 分别留证，核同一正文、来源及未变配置行。许可窗口约束请求与关联，不禁止已经发出的正文在关闭前正常收齐。
3. `counts` 分列 `source_recheck_limit source_rechecks source_recheck_bytes source_received_bytes browser_candidates extra_candidate_attempts`。核源仍计入原浏览器 API 和配置读取总数。候选请求须有逐次发出许可。额外候选尝试单列并停止转发，不能替代原定收件，也不按多一次尝试推定产品失败。展开、分段滚动或收回引入流量仍停止。

#### 同次收件内的候选观察

[inspection_step](isolated/interaction.py) 在 30 至 209 的原放行观察点先留原态。只有当前目标代的成功响应已送达、控件显示且启用，才考虑查看。尚被扣留、失败、诊断或禁用时不点击。已展开且无滚动需要时直接读取。其他情形先核菜单归属、实际目标、空筛选、无选择或前缀、焦点和前置状态，收起时还须有控件自身安全命中。不能确认时记未证，不用网络正文代替候选。

需要展开时，在原六秒动作边界内经真实指针打开一次。只对同一滚动容器按实际高度和剩余距离用滚轮分段查看并返回原滚动位置。仅本次打开的菜单用 Escape 收起。每次 `panel` 绑定原 `state/release-i` 的事件号、代次下标、操作、位移、可信原生输入及操作后完整快照。原已展开列表保持展开。允许原焦点由文档进入本选择器输入框，焦点事件与实际目标分别留证。禁止直接设焦点、清空已有筛选、键入、选择或强写滚动位置。核对部门、已有选择、筛选、视口、滚动归属、列表顺序及下次放行前提。副作用、超时、失联或新增请求均保留现状并停止，不能通过还原应用状态、重发、补段或另取一轮修补。

[inspections](isolated/observations.py) 重开仍核同一操作链。[presentation](isolated/business.py) 只汇合同一次收件、同一展开列表、相同身份和顺序各行有实证的展示。行与选择框的联合可用性必须在同一个视图成立，不拼接不同帧的命中。`presentation/<点>.enabled` 与 `.hit` 分别核展示行的启用与中心命中，普通打开动作有 `.row-enabled`、`.row-hit`。`.inspection` 区分不需操作、原态已足够和有分段证据的情况。子操作既不增加检查点也不替代原 180 组 702 态和 6 项附测。保存仍仅限绿色末次唯一显式提交和四处回读。

#### 审批候选的比较范围

每个固定点分别有一个覆盖组 `[dom/<点>.choices, presentation/<点>.choices]`。前者比较全部 DOM 成员及其代次，后者比较可见成员。二者可同时比较，也可经独立事前签准将其中一个仅留证。每组须至少比较一个。`presentation/<点>.available` 单列可用集合，不能单独替代该组。DOM 按原态计算，展示与可用按同一观察点的有序原件重算。各点可选值以 `predicates_for` 为准。

| 比较项 | 重算依据 |
|---|---|
| `dom/<点>.choices` | 全部节点按序与该点的成员集合比对。保留已送达旧代的隐藏节点时，整表比较可以不同于展示比较。 |
| `presentation/<点>.choices` 和 `.available` | `empty` 表示该集合实测为空，`current` 表示本代完整有序集合。两人集合还可分别绑定仅有 `rep` 或仅有 `peer`。错人、错序、错代的 `other` 不可编作预期。 |
| `state/<点>.choices` 和 `.marker` | 两项始终比较。带代次的行须属于该点已经交付的对应成功代次和成员。显示行即使被挡或禁用也须核对本代角色、标识、展示名、邮箱及代表位。标记从选中内容、可见诊断和可见行重算。正常收件后可事前区分展示了本代标记与无展示标记，隐藏行不证明已展示。上游和送达正文中的代次与成员仍另行必核。 |

例如某点仅要求展示及控件启用时，可将 `dom/<点>.choices`、`presentation/<点>.available` 同时逐名列入已签准的 `record_only.relations`，保留 `presentation/<点>.choices` 和必判关系。是否比较每段的 `.same-members`、`.same-visible`、`.same-available` 也分别事前绑定。未比较的值仍在 `recorded` 中，原件及投影有独立摘要。缺失的几何证据不能以签准范围豁免。两种浏览路径的匿名例见 `browse_packet`，分段观察见 `inspection_stream`。合成示例见 [controlled_packet 和比较测试](test/test_delivery_isolated_business.py) 及[重开复算](test/test_delivery_isolated_session.py)。

#### 观测投影与复核

下表列出 `fields_for` 描述的完整观测投影，供核验追溯。它不作为预期输入。

| 字段 | 保留和重算的单位 |
|---|---|
| `role database` | 核实主体。逐次记录操作、来源、配置行数、与初始行版本戳是否相等。原始 DB 保留两个完成时间、全来源配置、成员与部门、配置表条数和按 id 与 xmin 算出的戳。执行前不用猜 ID、时间或戳。 |
| `api browser` | 直接 API 依次记录端点、查询多值、状态、业务正文。正式浏览器业务请求另列动作位置、方法、端点、查询、收件通道、状态及正文。端点映射见 [ENDPOINTS](isolated/business.py)。选项正文按业务码、页、页长、总数、顺序条目及选中项记录，条目为外部 ID、名称和完整路径。候选正文区分成员与未匹配代表，记录成员 ID、用户角色、代表位、展示名和邮箱。 |
| `view/i:action state/point` | 每次动作及命名中间态分别记录路径下的入口和审批区计数、展开、焦点、查询、选项、回显、分页、禁用、候选、诊断、错误、列表和已保存行。具名控件依 DOM 顺序记录名称、启用、显示、框在视口内、中心命中自身或子元素、选中属性、角色、标题、内层标题和展开属性。横向溢出按滚动宽度与视口比较。触屏与键盘另留原始尺寸、截断、列表滚动位置，不添加容差或通过阈值。 |
| `inputs clock location page_errors` | 动作位置、输入种类、目标、键、可信标志和合成词。仅暂停时钟的动作把相对毫秒纳入比较。真实时钟、焦点转移来源和指针坐标保留在原流。另计最终路径与页面错误。 |
| `generation/g` | 每代单列到达次序、授权变体、真实上游内容和浏览器收件内容。1 起算的代次对应 0 起算的 `release-i`。每组 `issued` 与各次放行状态单独绑定。故障、正常与意外网络中断按各自证据处理。 |
| `replace_all stored` | 仅末次保存列出单次载荷和数据库目标行集。PUT 正文、独立 API 读取、数据库、刷新后同源 GET 与视图各自取值。刷新动作、导航、文档参数、挂载、回读和最终路径须贯通。同源回读内容偏差保留作业务差异。跨来源、越权写、缺少收件或写审计冲突立即停止。 |

角色和标识按 [Symbols](isolated/business.py) 映射。来源是 `A B`，用户是 `rep peer second other admin`，部门按排序位生成 `D`、`P`、`N`、`raw` 和 `altP`、`altN`。同名保留不同外部 ID 和完整路径。根名与自身路径相同，归入路径。成员、邮箱与生成标记有独立标识。对照公开语言资源区分占位、空态、加载、候选失败、受控错误与代表标记。原文另存，无法识别的文本只归为 `other`，不能据此证明某个指定文案或未绑定控件符合要求。

核验方在同版受信加载后调用 `recompute(definition=d, raw=events_bytes, key=request_key, result=response, site=local_name, record_only=approved_scope)`。先校验单份完整事件、实际动作和回包，再重算全体关系。返回 `actual checks record_only recorded unproven incompatible vector events projection values`。`unproven` 单列所选比较中缺归属或无法确证的关系。`incompatible` 单列已确认且与公开允许值均不符的关系。这两个列表可以同时非空。`actual` 是实际比较包的诊断摘要，`recorded` 另存只留证关系的实际值。`vector`、`events` 和 `projection` 分别是完整向量、逐行原流字节和诊断投影 `values` 的摘要。首次封存在 `business` 原件。重开、前序核查、红绿与恢复对照均按本项原先冻结的范围从原流再算。手工传给复算函数的范围不能变更已受理的绑定。

独立核验方可调用 `judge(definition=d, predicates=packet, frozen=anchored_digest, raw=events_bytes, key=request_key, result=response, site=local_name)`。它先核判据包与先前摘要一致，从原流重算上述各项，另给出 `frozen matched differences confirmed_differences verdict`。`differences` 包含未证差异，只有剔除未证后的 `confirmed_differences` 能证明业务失配。若有已证失配，独判为 `failed` 并列保留未证。其余依次为未证 `unknown` 和全部匹配 `passed`。该纯函数不证明调用者所给摘要来自原套件，同单核销还须以下绑定。

同参数的 `observations_for` 只读展开动作、DOM、状态、请求索引、响应正文、受控收发和 DB 原件。附加同一候选请求已核封的 `facts` 才从前后见证重核服务端写入，否则 `writes=None`。完整绑定仍须经过 `verify` 的原持有端复核。普通输入不能签发权限、充当服务端见证或为测量评分。

独立方先核角色和生成规则、控件定位、旧镜像索引与平台子摘要、恢复配置、当单授权、目标版本及就绪格式。实际 ID、代次标记、响应和 DB 变化在本单产生后对照原件。已知页面的加载段位于列表内的段落，错误段有命名控件。原流保留列表消息、可见性、警告和候选选择器后继文本。缺少稳定标识时保留原读数，不能推定某个未知加载控件存在或不存在。入口两个版本响应须同源并匹配该阶段运行记录。上述原件不替代授权、独验或真实部署。

#### 首次结算与同单独立复核

编号候选实测只读操作和已冻结的比较范围。看不到预期不影响正常观察。原流完整、所有必核关系可判时，`field.measurement` 交 `observed` 和实际指纹，由 v1 对照原预期。若原流自洽但必核关系未证，或仅收到自洽的失败前缀，封存 `measurement-incomplete`，交 `unknown`、`actual=null`。保留原件与实际计数，禁止拿局部摘要结算。原件冲突或操作结局不明仍按原操作对账，不能补成一次完成的测量。

独立保管方在原 v1 唯一一次 `finish` 落盘且锁已释放后，使用同版 [settlement](isolated/settlement.py) 接口。公开准备模式的输入为原 `measure` 的 `FieldJob`、预先冻结的独立主体摘要、保管方已有的仓外专属绝对目录（0700，与订单分离）、该步事前判据包和此次 `finish` 头。受托宿主须先认证独立身份并独立保存头与回执，摘要不能替代授权。

~~~python
from isolated import settlement

inputs = dict(job=original_job, inspector=inspector_digest, custody=private_directory,
              predicates=original_packet, finish=finish_head)
first = settlement.seal(**inputs)  # 仅首次，另存 first["anchor"]
checked = settlement.reopen(**inputs, anchor=held_anchor)  # 重开只读
~~~

两条路径都核工具四值、原单、验物链接、套件、实例、请求、原流、各项摘要和 v1 中连续的 claim 与 finish。判据必须与该步 `expect` 相符。首次按请求排他写一份私有 0600 原件。重开从所有原件重新计算，核对独立保管的摘要和逐字节内容。返回 `{anchor, record}`，`record` 不含预期值。原件缺失、判据改动、实例错配或停因冲突均阻断，不补写、不二次 finish。

| 同单读取 | 机器可判内容 |
| --- | --- |
| `status v1` | v1 的结算和原回执。必核未证时 v1 维持 unknown，即使别的关系确证失败。 |
| `verdict confirmed_differences unproven unobserved` | 独立结论及逐关系差异。自洽的失败前缀仅列未采完整、首错及原证，不替缺失操作数打分。 |
| `request operation original claim finish step instance frozen scope originals` | 同单身份、原请求、原证索引和原摘要。另列 `counts` 与 `denominators`，不从已有观测改分母。 |
| `write reasons must_stop replay` | 写入另核原见证。未决写与采集缺口分列。已证失败或未证均须停，混合时并列停因。此接口永不授权重放或后继动作。 |

现有 [工作流](delivery/workflow.py) 在 v1 记 unknown 后以 `non-replayable` 停止，不能等到后续独验动作才取证。停止分支没有自动调用独立保管方的回调。受托方须在首次停止和重开时分别执行上述独立核对。未取得独立结算、锚或任一对应原件时保持未齐、禁止继续。没有原操作终态或没有对应 finish 时只查原操作，不能据此推断是否写入。实测、实施和控制器均不取得独立判据包。

### 历史探针

以下表格仅说明历史探针的词汇和兼容读取。新的公开受理禁止用它们替换上述映射。

| 观察 | 实际操作 |
|---|---|
| `api.open/name/external/path/page/restore` | 走正式部门选项 API，保留名称、外部 ID、完整路径查询、每页 20 条的第六页及跨页 `selected_id` 回显。 |
| `api.candidates/unmatched/deny` | 读取实际审批候选、未匹配代表及普通用户的权限响应。 |
| `browser.cold` | 临时 Chromium 冷启动同一镜像的 `/admin/users?department_id=<本单目标外部ID>`，保留挂载查询及回显。 |
| `browser.open/search/page/restore/mobile/keyboard/deny/reorder/aba` | 打开实际 `/settings?section=organization-login`，记录初始列表、输入和防抖、逐页导航、路径、回显、移动布局、焦点、普通用户页面与迟到请求。旧控件只支持真实打开、搜索和分页缺陷观察。 |
| `browser.race` | `surface` 为 `users` 或 `approval`，`width` 为 320 至 1920，`group` 唯一。`race` 可选 `search page cold candidate source`。`order` 是从 0 开始的两个或三个请求索引的排列。依次取真实响应并按冻结顺序原样放行，分别保留等待、上游、放行、浏览器收件和渲染后的状态。`states` 从 `open issued release-0 release-1 release-2 settled` 选取实际存在的状态。`abort=null` 为常规观察，指定索引则只在取得原响应后注入一次中断，单列故障。 |
| `browser.focus` | 公开模式另列 `touch-390 touch-360 tab-desktop focus-control tab-mobile focus-click`，各传 `supplement device surface width control`。设备为 `touch` 或 `desktop`。实际执行触屏、Tab、按钮聚焦或聚焦后点击，保留可信输入及操作前、即时和稳定状态。控制方式和宽度由独立映射固定，见 `matrix.parameters`。 |
| `browser.source` | 候选独有的写步骤。仅在受核准的合成库切换当前成功快照，读取正式 API 和真实页面，按原条件恢复，再核对库、刷新及 API。乱序控制不能代替这项操作。 |
| `browser.save` | 候选独有的写步骤。全单只允许一次真实保存按钮可信点击和至多一次 `replace_all` PUT，保留已有合成行，只能新增本次目标和同一合成人员。禁重试和重定向。校对原始上游响应、浏览器收到的正文、后续独立 GET、数据库和刷新后的真实页面。可在冻结时指定 `parameters.sequence=late-source`，先取得真实旧核源回复，待保存回读后原样放行并记录前后界面。该顺序使用同一次保存。 |

红版与晋级后的映射不得含写。候选的其他步骤只准 GET。切源和保存还各自占用容器内独占标记。保存点击后须收到一次来自正式应用的最新核源 GET，核对当前来源及已有行与点击前一致。只有已触发可信保存点击并完成核源的候选请求可登记单次载荷摘要，回环入口以排他创建再次防重。公开模式每个候选步骤均复核入口日志和数据库前后审计。切源只准实际切换本组两个合成快照并恢复，不得改变审批行。`matrix.inventory` 分列常规检查点、乱序组、状态、触屏键盘附测和故障注入。`directory_contract` 对公开模式核冻结清单中的 210 个检查点、其中 180 组 702 态，以及另 6 项附测。这只是清单数量。每个步骤的 `counts` 只在核到完整原件后才按实际状态计数，故障、附测和未完成尝试均不计入常规分母。实际映射、判据、红版缺陷是否成立和绿版是否符合要求均须独立核对。

原件按步骤保留请求顺序、微秒偏移、首次错误，以及该步涉及的等待、恢复、中间状态、业务请求及原始响应正文、直接 API 和数据库读数。直接 API 的观测值和浏览器刷新前后的业务响应列表从实际请求和原文重算。浏览器另外核对真实导航、HTML 及同源 JS 资源摘要。旧镜像可能抽样发送的性能上报 POST 在浏览器端阻断，单列 `filtered`，不计作到达服务的请求。其他响应只保留必要状态和摘要，凭据、头和会话不进入原件。`evidence.check_capture` 校对原件顺序和摘要，区分直接 API、浏览器、Relay、源核对、已确认与未确认、受控放行和故障。`measurement-proof` 固定实例读数、步骤、实测向量、事件原件与计量。`measure` 的 `data` 只返回 `case step token instance outcome actual evidence`。完整观察产生 `observed` 和该动作的业务摘要。未确认操作、超时或不完整证据保留 `unknown`、`actual=null` 或阻断。实测动作不接收 `expect` 或“通过”标志，也不做业务裁定。

`browser.cold` 在管理用户页响应后依序记录唯一的 `state/cold-entry`、`wait/cold-readback`、`resume/cold-readback`、`state/cold-resolved`。两张 DOM 快照均保留 `label`，元素缺失时记为 `null`。最后一张完整快照须与 `vector.cold` 一致，包括页面当时显示的外部 ID 或完整路径。按浏览器向部门选项接口发出 GET 的顺序逐条解析原始查询串，保留空值、重复值及其顺序，重算 `vector.lookups`。响应先后、直接 API、等待事件和汇总记录均不能代替请求。没有查询时记录空列表。若一致记录了错误回显或缺少业务请求，由独立验收方按冻结预期判定。

候选实测、红版复现、晋级和恢复对照都通过 [check_capture](isolated/evidence.py) 核对原件。快照漏记、重复、错序或与向量冲突均不计检查点。首次采集冲突保留失败和已有原件，重开时 `original`、`verify` 不能从索引或旧计数补成成功。`wait` 只等待原件出现，不返回测量结果。

每份取证原件只允许一个请求。首行 `begin` 绑定请求键、探针和数据集，末行 `end` 绑定结果摘要和首次错误序号。中间不能重新声明请求身份、提前结束或拼接其他段，即便请求键相同、序号连续、摘要仍相符也须拒绝。浏览器的 `dom.key` 只表示页面按键。登录、直接 API 和浏览器共用这一边界，浏览器导航后才允许页面事件，保存、受控放行和故障事件还须匹配探针类型。失败流同样先核边界，再保留不计检查点的诊断计量。重开时只核原件，不拆段、不拼补、不重发。

同一步可以有多个并发的 HTTP 请求。浏览器端在读取正文前核对响应来自已登记的请求，核对固定回环来源、路径和查询串。受控 GET 和单次 PUT 的上游读取也要核对同一目标，禁止重试和跟随重定向。浏览器只准读取认证路径下的 `/api/v1/auth/me` 和 `/api/v1/auth/options`，登录由独立的 `setup-login` 完成。

每个完整浏览器步骤在 `begin` 后先执行一次回环 Relay 的 `GET /health`。响应必须紧跟请求并引用同一序号，状态为 200，内联字节数和摘要按同版 [Relay 响应](isolated/relay.py) 重算，不记录明文。随后才核对身份。登录和纯 API 步骤没有这组事件，也没有浏览器网络回调。Relay 计量单列，不能证明真实出站。

[同步调用](isolated/probe.py) 在记录 `response` 前最多接纳 4194304 字节，等于上限可读，超限只能在响应事件前中断。它先记响应及应有的 HTTP 错误，再按原始字节解析 JSON。已继续执行的直读必须有非空正文，留有正文时还须能按同一方式解析，允许合法空白。直接通知只留长度、摘要及适用的设置投影，200 时须容纳产生该投影的 JSON。解析处中断可以留下空体或坏 JSON，错误处理和页面收尾回调单独出现不能证明已解析。页面响应没有这项直读取文要求，不能用页面通知的空体或编码后长度推断直读结果。

留体事件必须能按 UTF-8 逐字节还原，长度和摘要均核原值。版本、就绪和直接矩阵按调用时的 JSON 字节输入复算，仍核原有键、数值和业务字段。含 UTF-8 BOM 或含零字节的正文须同时满足留体和原字节解析条件。编号页面另按 `project_capture` 实际使用的字符串复算，包括直读部门选项的所有状态、200 的直读配置和有取文要求的页面 200 响应。字节解析成功不能替代后续字符串解析。不得剥头、换编码或改写事件。

权限页五笔直读逐笔核 403。其余可返回的状态均按实判差异，包括 200、202 和不跟随的 3xx。仅按状态比较的直读不因状态为 200 而要求成功数据对象，仍核实际消费的配置、通知和部门选项。204 和 304 没有可供直读继续解析的正文。直接矩阵和切源查询也保留实际返回状态，原有的成功数据检查和判点不变。额外页面请求逐笔核状态是否小于 400，500 不能证明权限拒绝。页面四类跟踪接口的非 200 响应仍须保留同请求 `body`，允许空体或非 JSON。页面通知只留状态。仅 400 及以上响应紧跟同号 HTTP 错误，受控响应仍核原始和变换后的字节。

编号 2 在首次库读后依次读完版本与就绪状态，编号 210 在首次库读后读完通知设置，随后才有页面 `context`。编号 24 等待页面空闲后连续执行五笔同步直读。编号 210 先记录同一 PUT 的 `put-response`，再连续核身、读配置和数据库。页面请求可以跨越同步调用，页面回调须在同步段外记录。只核原流中的实际次序，不要求相邻事件隔开一毫秒。

复核端按每条 `service.seq` 关联后续事件的 `request`，允许不同请求交错完成。浏览器 `response` 必须明确记录原路径和通道。正式页面及每个同源 `/assets/*.js` 都要有 GET、同路径的 `browser` 通道 200 响应和随后唯一的 `asset`，保留正数字节数和摘要。业务接口的浏览器响应另有同请求的原始 `body`。仅冻结探针允许暂缓的 GET 可以使用 `controlled` 通道，须先按同一请求和序号取得 `upstream` ，再按核准操作核对 `release`，再核对浏览器状态码及正文摘要。注入中断单独记录。直接 API 和 Relay 的响应沿用原有内联格式。缺件、重复、错序或串用其他请求的证明均不计检查点。首次冲突保留原始事件和失败，不生成成功证明。重开重算关联，`verify` 另核持有端同一原件的字节。

页面四类跟踪接口（含配置 PUT）、文档及同源脚本在记录 `response` 时登记异步任务。每次 `finish_bodies` 只取走当时的一批，等待全部成功。按事件序号和原请求核已能确定入队的任务。只发出请求或取得受控上游，不证明已经入队。排空中才登记的任务可能留到下一批，不能按同名、毫秒差或某笔正文出现的位置猜测分批。

编号流每次进入或刷新到 `attached` 时，至少须收齐导航恢复和本次首个配置 GET 响应二者较晚一步之前及当步已登记的任务。浏览操作先等选项响应并排空，再等页面条件并排空，因此第一批最后一项收齐前新登记的任务也须在本次操作返回前收齐。普通选择、适用的回车、命中搜索、冷启动回读、离页及保存各核实际执行的排空。扣留候选的点击本身不等放行，触发点击和权限页等待空闲本身不排空。已到达的步骤在中断流上同样复核，异常收尾不能证明新一批成功。

页面监听器保留输入发生时的 `at_us` 和适用的 `page_ms`。Python 端一次读取取走当时积存的全部输入，依序连续写入 `dom`，包括焦点变化。取批等待和后续快照期间可有回调，批内不可穿插其他事件。请求可以先于触发它的输入落流。复核按同一文档和实际可达的读点归属各批，不把页面时钟与落流 `us` 混排，也不从空读或相邻行猜测分批。

编号动作通常在执行返回后读一批，再异步取 `view`。已经写出该批首行，就应完成此前必经的排空。受控发起在 `pending-i` 后读，交付在 `settled` 后读。候选窗口每次 `render` 恢复后、`release-i` 快照前另读一批，弹层各次实际操作在 `finally` 中读一批再记录 `panel`。终止时最后一段可能未成功，已进入下一段或下一等待则须通过前段输入核对。离页在排空前读旧文档，刷新在 `refresh` 后、等待重新导航前读旧文档。清除句柄后不得借用旧页记录。编号和无编号的 `results` 都先读输入再排空，异常收尾可凭仍在的句柄另读一次，不证明先前动作成功。

按程序实际让出执行的位置核对回调。末次 `view`、`location` 和进入 `complete` 等待之间不能插入回调。冷启动入口快照后即记回读等待。乱序组在发放前若须等待页面历史标记，可有交叉。未经过异步调用则直接记等待。进入等待后可接收在途响应。仅在已有事件能确定的范围核对，截断不要求未来的快照、恢复或成功收件。

即使在进入等待前同步抛错，也要核到实际接错处。编号和无编号窗口的 `resume done` 到 `wait render` 之间、直接核身和配置读回等同步段都不能穿插页面回调。限时动作按驱动版本实际进入协程的位置核。等待、页面历史求值、下一段面板操作和内层接错后的清理各自可能让出执行。按原序号分清回调错误、内层错误和最终错误，不用时钟差或首错位置推算任务切换。

已写出的行按各自来源复核。普通和详细监听在正常批及清理批都须保留输入种类、目标、按键、可信标记、指针种类、翻页标记、原时钟和适用的坐标。编号流另核节点、页面时钟等详细字段。登记文档请求时，`document` 的查询名须在导航允许范围内并与去重排序的 `query_keys` 相符，其他请求只核实际保留的信息。入口脱敏依据同一批请求、位置和挂接配置的原正文重算，退出码为零时核实输出，非零时 `data` 必为空值。

[监听器](isolated/browser.py)从目标和关联元素各自最近的 `data-testid` 取值，仅保留以 `admin-department-picker`、`quota-reset-department`、`quota-reset-approver` 或 `quota-reset-save` 开头的原串。按键只保留 Enter、Tab、Escape、ArrowDown、ArrowUp、Home 和 End。过滤后目标和按键都为 `null` 时，普通监听只记录 `pointerdown`，详细监听还记录 `focusin`、`focusout`、`touchstart` 和 `click`。`wheel` 只由详细监听记录，仍须有目标或按键。两种监听都将空指针类型写为 `null`，非空原串按原样保留。首次和重开均核对已写行，包括异常清理读到的输入。

浏览器事件原行只在 `pointer` 的 `box.x/y/width/height` 和 `x/y`、以及 `dom` 的 `pointerdown` 或 `wheel` 的 `x/y` 接受有限浮点数。各次读取都复核原字节和原摘要，不改写整数或小数。编号 4、216 在等待鼠标前已记录盒与未取整中心，须逐轴精确等于起点加尺寸的一半。读到该步的 `view` 才另核可信鼠标按下与该点的两轴差均小于 1。弹层点击和滚轮仍对齐原取整点，滚动量仍为规定整数。快照、正文、业务帧及通用解码规则不变。

`requestfailed` 产生的 `network` 错误必须归属唯一请求。同一请求不能同时有失败和成功交付。完整注入须先有 `injection`，再有一次该请求的网络失败，紧随同一请求和索引的 `delivery(failed=true)`。页面脚本错误单列为 `page-error`。性能上报或其他请求在转发前被拦截时，失败回调引用本次 `filtered` 或拦截错误的序号，不能借用业务请求。只有性能上报允许按过滤处理。

`resume complete` 后仍可收齐异步正文、资源和页面事件。浏览器关闭后，最后一次同步核源 GET 和数据库读数连续记录至结束，权限页仅有数据库回读。这段期间不再接收浏览器事件。若采集提前中断，保留已有原件、首错和终止错误。自洽的失败前缀在 `measure` 中写入 `measurement-incomplete`，返回 `unknown` 和 `actual=null`，检查点为零。原件冲突则阻断。两者都不生成 `measurement-proof`，重开不补段或重发。

同步中断按实际调用段核对。页面处理器外的直读由 `execute` 记录一次终止错误。页面动作内中断时，`browser` 先记错并保留当次请求轨迹和部分向量，`execute` 再记同类错误。允许原在途回调收尾，以及切源后在内层记错前的原恢复。无响应的请求不得带本笔 HTTP 错误。已见响应后解析失败须保留状态及应有的 HTTP 错误，不能据此继续下一笔同步调用。首错可以来自前一笔，末错须与结果的 `failure` 一致。

完整与中断的编号流都沿本次程序的原序核对。以已经到达的主流程事件确定必经步骤。例如首库读前须已核身并记下 `principal`，进入 `permissions` 后可以中断在任一笔，已记该动作的 `view` 就必须读完五笔。末库读本身不证明最终投影已完成。内层失败的 `trace` 逐项对应四类已登记页面请求，`blocked` 依实际拦截顺序，外层异常返回空轨迹和空对象。页面取文失败后不能再为同一回调补正文，已留正文后解析抛错则保留正文和同请求异常。其他回调可交错收尾，`closed` 前须已收齐并通过原有检查。

编号 210 的 `put` 在等待保存核源前即已预留。点击和意图本身不能证明预留，预留也不能证明已发出或已保存。已有预留须与本次意图、前值及适用的原请求体相符。保存路由记录可信点击后即登记同一次核源 GET。核源回调失败也能唤醒等待，放行仍须原配置一致。恢复后同步登记写请求或拒绝原因。即使采集随后中断，已记录的 PUT 页面响应也须先有同号、同状态的上游记录。异步 PUT 正文和 `put-response` 都依赖同一次响应，先后可互换，但不能拆开同步读回段，且已到 `after-save` 时二者须齐全。

乱序组按 [browser.race](isolated/browser.py) 的实际等待顺序复核。常规窗口在 `open` 后启用。只有冷启动深链可在 `open` 前发出首个受控请求。每个索引对应窗口内依请求顺序登记的同路径 GET。操作可以在 `wait ready` 之前就触发请求，甚至取得上游原文，但 `resume ready` 必须晚于本次 `service` 和 `upstream`。记录 `pending-i` 后才进入下一次操作。全部请求均已取得并扣留，才能记录 `issued`。

编号组的诊断直读发生在受控回调中。`wait ready` 可以先于直读，也可在直读抛错后才出现，不能插入同步收发之间。`resume ready` 证明本代已取得 200 诊断响应并按原字节解析、编码和变换成功，尚未放行也须可复算。若有 `alter`，须同时关联原受控请求和本代诊断请求。等待中断不要求未来的回复或放行。

每次放行依冻结排列进入该索引的 `wait done`，核对放行、同请求的浏览器响应、原文和 `delivery`。注入中断只接受已取得上游响应的请求，须有同请求的网络失败和失败收件。随后依次核对 `resume done`、`render` 等待与恢复、`release-i` 快照。上一次渲染完成后才可放行下一条。最后核对 `settle` 等待与恢复和 `settled`。即使只选取部分状态计入向量，也要保留整段时序。串行请求、错配等待、缺少收件或提前取样均不能计入乱序组。

仍在窗口内待收的请求可以在取体前中断。记下 `body` 后，若本次消费成功，下一条必须是同请求同索引的成功收件，即使紧接着就超时。解析失败须紧跟该请求的异常。网络失败在占位后、上游返回前也可能触发失败收件，但只有符合该项注入预期的结果才能恢复等待。收件不证明业务成功，也不要求立即恢复。已进入 `wait render` 时，前一条必须是对应的 `resume done`。普通延迟请求独立核上游紧接 `wait before-delivery`、恢复紧接放行，不使用窗口收件。

候选请求在取上游前就占用本次选择预留的查询。若同代失败核源在父请求收件前已发起，须先完成父收件并记下 `source-read` 才能恢复该项 `done`。若父请求已成功收件，再发起核源时可以直接取得已完成的取体任务结果，须紧接关联。已在途的关联可在中断收尾时完成。未发起的核源不预留等待，核源回包可以晚到，已向页面交付则须能核回原配置。

同版现场原件另按实际导航和完成时点核对身份、核源、数据库读写对与浏览器请求轨迹。同步 API 的响应紧随原请求，HTTP 错误紧随对应响应，权限结果按实保留。权限页的 `permission` 和跨页回显的 `restored` 记录已有页面读数，不增发请求。迟到搜索、候选往返及迟到核源按请求关联 `before-delivery` 的等待与恢复。保存须先完成点击后的核源，再核同一 PUT 的回包、独立读取、数据库和页面刷新。切源和还原的读数分别绑定相应的页面状态。原件一致性检查不代替独立角色判断业务预期。

## 中断与只读对账

每个请求的原始意图包含本单锚、受理操作、批准、角色、范围、语义键及开始时间。`field/once-<摘要>` 使用排他创建，换随机数、批准或令牌不能重置构建、创建、保存、切源和收尾占用。容器内另有独立的单次写标记。请求被接受后失去回包，只走同一请求的 `original` 和 `wait`。已知失败、空间缺口、未知写入和部分事件保留在原目录。索引撕裂、占用存在而终态缺失、来源不可重查或时间冲突时，禁止补造成功、点击、重建、重发或自动清理。

当前公开准备路径禁止续领或拼接中断观察。以下限制只用于历史版本。仅限已知失败、原事件完整、确认无写入且与预期不符的直接 API 读，才能由不同角色另行核准一次 `resume-read`。原步骤和续领步骤分别保管，不改变原结果。未知、超时、原件缺失、未派发、浏览器或任何写均不能续领。未经授权的操作标为未执行，缺原件或独立结论标为未判定。本机准入和现场观测均不能证明生产实拉、人工批准、业务通过或发布授权。

## 定向离线复现

以下命名样本按合成原流核输入身份、应用核源、逐点差异、v1 停止、独立绑定和重开。订单、授权及设备边界用测试替身，单独的验物测试核原套件链接。离线样本不签发或消费现场许可。

~~~sh
python3 -IBS -c 'import sys,unittest; sys.path.insert(0,"deploy/test"); unittest.main(module=None,verbosity=2)' \
  test_delivery_isolated_session.Reopen.test_precommitted_cross_frame_and_usable_sets_match_the_same_original_on_reopen \
  test_delivery_isolated_session.Reopen.test_wait_error_and_app_source_under_the_same_frozen_scope_on_reopen \
  test_delivery_isolated_session.Reopen.test_settlement_does_not_infer_a_failed_capture_from_a_missing_write \
  test_delivery_isolated_field.V2Lineage.test_independent_reader_reopens_the_original_inspection_and_suite
~~~

从仓库根运行以下两个测试类，只核发行依赖、启动参数、空白环境和恢复收口。它们使用临时合成输入与进程替身，阻断子进程和网络套接字，不接触真实引擎。

~~~sh
python3 -IBS -c 'import sys,unittest; sys.path.insert(0,"deploy/test"); unittest.main(module=None,verbosity=2)' test_delivery_isolated_prepare.ReleaseCompatibility test_delivery_isolated_prepare.NativeProfile
~~~

完整准备模块的测试名为 `test_delivery_isolated_prepare`。其中 `Port` 另外使用真实 `FieldJob`、`field_result`、授权语法、首次执行标记和 `public_baseline` 原件核对。缺少对应控制器或接口时导入失败。测试请求、角色和观测值均不能用于现场。

逐键适配的定向合成检查使用下列命令。网络与外部进程由测试阻断。通过只说明软件可处理相应合成输入和冲突，正式判据、现场原件及业务结论仍由各自独立角色提供。

~~~sh
python3 -IBS -c 'import sys,unittest; sys.path.insert(0,"deploy/test"); unittest.main(module=None,verbosity=2)' \
  test_delivery_isolated_directory.Program test_delivery_isolated_catalog.Layout \
  test_delivery_isolated_drivers.Drivers test_delivery_isolated_observations.Observed \
  test_delivery_isolated_session.Reopen test_delivery_isolated_business.Business \
  test_delivery_isolated_intake.Connect.test_preflight_binds_the_approved_reader_before_any_public_read
~~~

在全新独立工位用外部审定的 `C T AE_TOOL AE_CRITERIA` 固定同一版本。本地须已有 `C` 和历史红版两个完整快照，以及红版直接父提交和该父树的目录对象。Git 在控制器读取红版版本时仍会解析这些目录，不复制该父提交的额外业务文件。以下命令拒绝懒取或替换，不找远程。第一条使用离线输入覆盖只读编译、现场接口与代理拒绝例。第二条[历史起点检查](test/test_delivery_isolated_seed.py)仅在没有远端、替换对象或共享对象库的临时 Git 库中生成合成测试起点，先配置专属空钩子，再分离检出红版、精确覆盖受信路径、验证唯一父和业务树、执行同版编译与隔离导入，并在独立测试索引拒绝缺件、混版、额外文件、越界或链接。退出即销毁该测试库。最后一条核原工具门禁。三条命令均不启动控制器或实际现场。

~~~sh
set -eu
export GIT_NO_LAZY_FETCH=1 GIT_NO_REPLACE_OBJECTS=1 GIT_TERMINAL_PROMPT=0 GIT_ALLOW_PROTOCOL=''
test "$(git rev-parse HEAD)" = "$C"
test "$(git rev-parse 'HEAD^{tree}')" = "$T"
test -z "$(git status --porcelain --untracked-files=all)"
python3 -IBS -c 'import sys,unittest; sys.path.insert(0,"deploy/test"); unittest.main(module=None,verbosity=2)' \
  test_delivery_isolated_intake test_delivery_isolated_prepare.Port test_delivery_isolated_cold \
  test_delivery_isolated_field.V2Port.test_reanchored_inspector_conflict_blocks_every_v2_entry_before_effect \
  test_delivery_isolated_execution.RacePort \
  test_delivery_isolated.Receipts.test_direct_api_cannot_borrow_a_browser_health_check_or_failure \
  test_delivery_isolated_execution.SupplementalDriver.test_network_failure_is_exclusive_and_belongs_to_the_injected_exchange \
  test_delivery_isolated_execution.SupplementalDriver.test_race_requires_the_whole_window_to_be_ready_before_issuing \
  test_delivery_isolated_execution.SupplementalDriver.test_formal_cold_legacy_and_paged_controls_do_not_save
python3 -IBS -c '
import sys
sys.path.insert(0, "deploy/test")
from test_delivery_isolated_seed import audit
commit, tree, tool, criteria = sys.argv[1:]
audit(dict(commit=commit, tree=tree, tool=tool, criteria=criteria))
' "$C" "$T" "$AE_TOOL" "$AE_CRITERIA"
deploy/ae-delivery assure --offline --commit "$C" --tree "$T" --tool "$AE_TOOL" --criteria "$AE_CRITERIA"
~~~

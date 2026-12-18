# 从规范到项目采用合同

本指南说明如何选择规范、填写项目采用记录并执行验收。项目记录包含适用条款、实施配置、责任人、必要操作权限和实际结果。完整接口见[L6规范](../standards/L6/001-项目采用与实现验收接口规范--v0.1.0.md)，决定与结果按[L1 GG-05四轴](../standards/L1/001-全局治理补充规范--v0.1.0.md#gg-05-核验合同)分别记录。

## 1. 描述真实对象，不从技术栈反推业务

先列用户任务、组件、部署/分发环境、持久数据、外部副作用、接口消费者及已有兼容承诺。无账号离线工具不必引入会话系统；已有登录、交易或同步的产品不能为了缺少测试而把它们标成不适用。未知事实保留“未确定”。

从[目录](../INDEX.md)选择L0–L3、必要L4专题与实际L5适配。基线不自动覆盖独立专题，语言适配也不替代领域合同。固定每文ID、版本、路径和SHA-256；不可变快照可保留旧版，不用`latest`替换已决定对象。

### 先用项目事实缩小范围

在仓库根目录或 Source 包的 `source/` 中运行下列示例。Agent Skill 的命令入口是 `references/tools/analyze_adoption.py`，示例记录也在 `references/` 下。脚本使用 Python 3.12 标准库，输出 UTF-8 JSON。它只读取项目根目录的文件名、指定记录和规范数据，不写入项目，也不执行记录里的检查命令。

```sh
python -X utf8 -B tools/analyze_adoption.py --stack python --task "子进程实际退出码" --limit 3
python -X utf8 -B tools/analyze_adoption.py --record examples/adoption-contracts/commerce-ledger.json
python -X utf8 -B tools/analyze_adoption.py --record examples/project-governance/project-record.json
```

分析实际项目时用 `--project 项目根目录`。如存在 `adoption.json`，命令自动读取它。`--record 文件路径` 优先于自动发现，所有相对输入路径都从调用时的工作目录解析。没有记录也可以查询候选。

- `--stack` 补充实际使用的技术栈，可重复。支持 `c-cpp`、`dotnet`、`godot`、`go`、`jvm`、`javascript`、`python`、`rust`、`sql`、`shell`。例如根目录有 `pyproject.toml` 时，`recommendations.technologies` 推荐 `STD-L5-007`，`signals` 标出文件名或显式输入。多模块项目可分别指定子项目目录。工具不递归扫描，也不从语言推断业务。
- `--task` 描述一项真实需求，可重复。`recommendations.tasks` 按[任务检索](SKILL-CONSUMPTION.md)排序，每项默认返回 5 个候选，`--limit` 可设为 1 到 100。查子进程实际退出码时，可从 `STD-L4-CLI-SDK-001::M09` 的命中行核对。候选不会自动加入已选条款。
- `--scope ID` 限定任务候选范围，需要同时使用 `--task`。ID 可以是文档 ID 或 `文档ID::条款ID`，重复传入取并集，作用于本次所有任务。省略时检索完整目录。筛选仅改变任务候选及从候选出发的依赖提示；已有采用记录的条款、依赖与升级影响仍按完整记录分析。

在配套分析器的 `--help` 列出 `--scope` 时，可以把范围限定和项目采用分析合在同一条命令中。例如，将子进程与标准流任务限定到 CLI 基线文档和一条标准流条款：

```sh
python -X utf8 -B tools/analyze_adoption.py --task "子进程实际退出码与标准流" --scope STD-L4-CLI-SDK-001 --scope STD-L4-CLI-SDK-003::CLI-PROC-03
```

使用 v0.4.0 Source 包时，在 `source/` 中先用检索工具限定任务候选，再单独分析项目：

```sh
python -X utf8 -B tools/skill_lookup.py --task "子进程实际退出码与标准流" --scope STD-L4-CLI-SDK-001 --scope STD-L4-CLI-SDK-003::CLI-PROC-03
python -X utf8 -B tools/analyze_adoption.py --project ../my-project --task "子进程实际退出码与标准流"
```

将 `../my-project` 换成项目根目录；两种入口的参数以当前工具的 `--help` 为准。

### 复用已有记录

| 输入 | 读取的项目事实 |
| --- | --- |
| [采用合同示例](../examples/adoption-contracts/README.md)的 `schema_version: "1.0"` | 决定状态、文档选择、条款适用性、检查命令与期望是否填写、必要消费和技术参考 |
| [治理项目记录](../examples/project-governance/project-record.json)的 `standards-governance-project/1` | 采用与决定状态、条款选择、检查或人工判据是否填写、`dependency_bindings` 中的接口、条件和触发判断 |
| 旧记录 `"1"` 或 [`"2"`](../examples/adoption.json) | 单文档或多文档选择、要求和检查定义，`unknown` 保留为待判断 |
| 简明清单 `{"documents":[{"id":"STD-L4-CLI-SDK-001","version":"0.1.0","clauses":["M09"]}]}` | 文档与局部条款 ID。未提供的路径、摘要及适用性留待核对 |

结果格式为 `standards-adoption-analysis/1`。`record` 汇总原记录的格式、决定状态和选择数量。`documents` 对照固定身份与当前登记，`clauses` 给出完整条款标识、适用状态、正文行段和可用的前置条件。返回的文档路径相对于数据根目录，默认为脚本所在 `tools/` 的上级目录，可通过 `--root` 指定。

`dependencies` 中的 `from` 消费 `to` 提供的接口。`depth` 是从任一选定条款或任务候选到该接口的最短层数。`required` 表示接口的必要性，是否触发看 `trigger`。触发的必要消费（`applies`）要求提供方适用。明确不触发（`not-triggered`）和纯技术参考（`reference`）停止向下展开。条件未确定（`undetermined`）时展示可能的下游依赖，先核对已选使用方的条件。治理记录需逐项匹配登记接口和条件。普通合同可声明项目自己的必要接口。适用的模型研究条款还需绑定 L0 术语定义。

例如，交易账示例明确消费 3 项项目接口。`COM-Q03` 到 `BE-018` 的登记条件还未确定，结果保留 `BE-018` 到数据库 `§04` 的第二层关系。先核对第一层触发事实，再决定是否需要选择提供方。

`record.decision` 反映输入的决定状态。若示例声明实际决定，或治理记录的 `adoption.state` 为 `adopted` 而 `adoption.decision.state` 未批准，`gaps` 会列出 `decision-conflict`。采用合同中同一条款指向自身会产生 `self-dependency`，不同条款之间的双向技术参考仍然允许。

`gaps` 列出缺失或冲突，如 `missing-provider`、`document-drift`、`required-cycle`。`review` 列出待核事项，如 `review-condition`、`incomplete-pin` 和[升级影响](MIGRATION.md)。正常分析返回 0。使用 `--strict` 需要项目记录，存在缺口或待核事项时返回 1，并保留完整结果。无效输入、读取或完整性错误返回 2。分析覆盖上表字段，完整记录仍按第 4 节和[治理检查](../checks/project_governance.py)核验。退出码不代表项目决定或实施验收结果。

## 2. 写出逐条选择和必要依赖

使用[采用模板](../templates/ADOPTION.md)，逐条记录触发事实、适用/不适用/未确定、理由与验证责任。引用关系分两类：

- 必要消费：没有提供方保证，当前实现无法成立。例如客户端的未知提交展示消费服务的原意图查询/防重合同。
- 技术参考：用于解释或比较，不构成执行或批准前提。两个参考互相链接不等于必要依赖环。

必要接口至少有准确两端条款、提供保证、消费条件、提供方版本/hash与验证责任。批准互相等待不能证明依赖闭包；可提取共同接口和分别可完成的职责，不能通过改成“可选”隐藏真实依赖。

## 3. 将条款落到可执行检查

对每个选定适用条款固定：实施源/制品/配置/数据身份、实际工具与目标版本、初始状态、输入、故障点、命令或工具步骤、独立期望、观察点、终止/超时和恢复条件。数字阈值来自业务/协议/目标测量依据，不随实现结果临时放宽。

同一重要机制至少验证正常路径、直接破坏不变量的失败路径和相邻合法路径。HTTP提交后断响应、旧attempt迟到、账号切换、重复事件、版本并存等复合情形按实际风险增加。模型、替身、隔离真实组件与真实业务结果分别登记；文件存在、日志含`pass`或测试总数都不是业务证明。

## 4. 先核记录，再执行被授权目标

本仓提供[六份合成接口示例](../examples/adoption-contracts/README.md)。示例选择演示所需的条款，决定和运行状态均未设置。项目应按实际范围建立自己的适用条款清单。以下命令检查记录、身份与有限状态规则：

```bash
python checks/project_adoption.py
```

记录中的命令和工具步骤在获准环境执行。命令不可用时记录受阻，未运行时保留 `actual=null` 和空证据。产品验收关联准确对象、起止时间、原始输出、退出码及可复核观察。

## 5. 决定、试用与维护

实际决定由具备相应项目权利的主体记录，不由JSON字段认证。已有有效决定覆盖该项目范围时，直接复用原主体、授权范围、生效时间及依据，记录项目的适用条款和配置，不为相同采用意图另造确认门槛。项目采用规则见[采用政策](../governance/ADOPTION.md#项目采用)，具体符合性以项目实际结果为准。草案试用不改变体系文档状态；作者自审不成为独审；正式选择也不证明实现达标。记录例外的准确范围、风险、补偿控制、复查触发及结束条件，不能靠例外掩盖永久缺失的核心义务。

正文、依赖、目标平台、权限或需求变化触发影响分析。保留旧决定与旧证据，按[迁移指南](MIGRATION.md)比较义务和接口，重验受影响对象。撤回采用、结束试用或退役时仍处理残留数据、凭据、消费者及不可逆外部效果。

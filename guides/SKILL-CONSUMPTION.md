# Skill 任务选读与应用

本页属于现有 Agent Skill 的可选参考资源。任务只加载必要部分，不把检索命中、模板或行为示例自动转成新的项目采用义务。

## 选取入口

| 实际任务 | 优先搜索 | 必须核实 |
| --- | --- | --- |
| 新项目治理、职责和版本决策 | `--query "项目治理"`、`--document-id STD-L0-001` | 项目阶段、责任与既有决定 |
| 软件仓库审查、质量门禁和发布 | `--query "仓库"`、`--query "质量"` | 目标产物、版本、权限和验证环境；按实际 GitLab、Gitea、本地 Git 或其他平台规则执行 |
| GitHub 仓库审查、保护规则、CI、合并或发布 | 先读 [GitHub PR 自审与 CI](GITHUB-STRICT-GOVERNANCE.md)；再查 `STD-PG-009`、`STD-PG-011`、`STD-PG-015` | 实际 Ruleset、PR 审查、必需 CI、集成提交和发布结果 |
| Agent 系统、工具或评测 | `--query "Agent"`、`--document-id STD-L4-AI-AGENT-002` | 宿主限制、实际工具权限与运行观察 |
| Web、数据库、游戏等领域 | `--domain web`、`--query "数据库"`、`--query "游戏"` | 项目确实使用的领域和功能 |
| 安全、凭据和隔离 | `--query "安全"`、`--query "身份"` | 信任边界、数据来源和真实授权 |
| 具体条款或未知领域用语 | `--clause-id <准确ID>`、`--text-query "<原文片段>"` | 条款段落、适用条件、依赖和唯一身份 |

`--query` 仅检索 ID、标题、路径和领域，不检查正文；`--text-query` 是条款文本的大小写不敏感精确子串匹配，不是语义搜索。没有命中的结果不能被解释为规范不适用。避免根据猜测的文件名、编号或旧记忆直接执行。

## 从任务查找候选条款

以下命令从 Agent Skill 根目录运行。使用 Source 包时，在 `source/` 目录将 `scripts/lookup.py` 换成 `tools/skill_lookup.py`。

```sh
python -X utf8 -B scripts/lookup.py --task "检查这个 GitHub PR 是否可以合并，并判断合并后能否正式发行" --limit 5
python -X utf8 -B scripts/lookup.py --task "PR 合并条件与发行准备" --scope STD-PG-009 --scope STD-PG-015::PGV-02
```

第一条会找到 `STD-PG-009::PGC-05`（合并前置和并发保护）和 `STD-PG-015::PGV-02`（发行清单和准备门禁）等候选。分别读取两处原文，核实集成对象和检查状态，再核对本次拟分发的文件、许可和发行决定。

第二条只在一个文档和一个指定条款中查找。多次 `--scope` 取并集，再与 `--domain`、`--query`、`--document-id`、`--clause-id` 和 `--text-query` 的过滤结果取交集。范围只用于本次任务检索。它不会读取或改写项目采用决定。

`--task` 接受一行最多 256 个字符的任务描述。脚本在本地拆分中文词组和英文单词，识别 PR / pull request / 变更提案、release / 发行 / 发布等常用别名。条款标题、所属章节标题、正文命中行数和文档标题影响排序。按 `score` 降序返回，同分保持登记顺序。分数只用于本次查询内排序。

- `id` 给出完整的 `文档ID::条款ID`。`clause_title` 为登记标题。核验合同覆盖前面的章节正文时，`section_heading` 给出章节起始行。
- `task_matches` 列出检索词、实际命中文字和文件行号。`matched_excerpt` 展示主要命中附近的原文。与 `--text-query` 组合时，`matched_line` 和 `matched_excerpt` 仍对应第一个字面条件。
- `preconditions` 保留条款中明确标注适用、前置、前提或触发的字段名和内容，包括 `触发/前置`、`主体、前置与输入` 等复合字段。未列出此项时仍需阅读原文。结合 `normative_start_line` 到 `normative_end_line` 的完整原文判断项目是否适用。

### 审查子进程的退出码

例如，项目已选择 CLI 基线的 M06、M09 和质量门禁的 PGQ-04。按实际采用记录逐项限定检索范围。

```sh
python -X utf8 -B scripts/lookup.py --task "子进程实际退出码" --scope STD-L4-CLI-SDK-001::M06 --scope STD-L4-CLI-SDK-001::M09 --scope STD-PG-011::PGQ-04
```

`--scope` 需要同时给出 `--task`。M06 说明成功与错误的区分，M09 涉及子进程退出传播，PGQ-04 要求结合实际结果判断是否通过。也可用 `child process exit status` 查找相关候选。检索会识别 `退出码`、`返回码`、`exit code` 等表达，在命令行或子进程文档中还会查找标题里的退出语义。需要核对原文字面用词时改用 `--text-query`。

## 查询依赖和使用方

```sh
python -X utf8 -B scripts/lookup.py --dependencies STD-PG-015::PGV-02
python -X utf8 -B scripts/lookup.py --dependents STD-PG-011::PGQ-04 --depth 2
python -X utf8 -B scripts/lookup.py --dependencies STD-PG-009 --depth all
```

第一条列出发行准备所需的两个接口。向指定受众授予材料使用范围时，查看 `STD-PG-014::PGL-03`。根据必要检查决定发行准备状态时，查看 `STD-PG-011::PGQ-04`。第二条反查哪些条款使用这些检查结果，第二层包含经由发行准备条款关联的 `STD-PG-017::PGM-03`。第三条从整份文档的所有条款出发，展开可达的技术依赖。

| 参数或结果 | 读法 |
| --- | --- |
| `--dependencies` / `--dependents` | 二选一，接受准确文档 ID 或完整条款 ID。相同的局部编号可能见于多份文档。依赖查询独立使用，可加深度和分页参数。 |
| `--depth` | 默认 1 层。正整数限制层数，`all` 展开全部可达关系。按层返回，同层按依赖登记顺序。 |
| `from` / `to` | 始终从使用方指向提供方。两端都包含完整条款 ID、文档版本、路径、行段及摘要。条款自身的 `preconditions` 与接口的 `condition` 分开列出。 |
| `condition` / `required` / `verification_owner` | 按实际项目判断触发条件，再核对该接口的必要性和核验责任。 |
| `depth` / `total` | 到达该关系的最少层数与命中的关系总数。各条款只展开一次，汇合和回环的不同关系分别保留。 |

查询只遍历 `registry/technical-dependencies.json` 中的关系，并与 `registry/interface-requirements.json` 核对。普通文内链接不参与遍历。合法起点没有已登记关系时返回空结果。起点无法识别、登记文件缺失或两端身份不一致时查询失败，可用 `--error-json` 查看分类。

## 对照项目已有选择

在 Skill 根目录运行 `python -X utf8 -B references/tools/analyze_adoption.py --project ../my-project --task "子进程实际退出码"`，将项目路径换成实际目录。根目录没有 `adoption.json` 时，可用 `--record` 指明记录。`recommendations` 展示技术文档与任务候选。与 `--task` 一起传入可重复的 `--scope ID` 可限定任务候选，采用记录仍按完整范围分析。`gaps` 列出记录缺口，`review` 列出需要结合项目事实判断的事项。文档路径相对于 `references/`。比较旧版、解释结果和退出码见[项目采用分析](ADOPTION.md)。

## 连续读取检索结果

先限定领域或文档，再搜索正文。例如：

```sh
python -X utf8 -B scripts/lookup.py --document-id STD-L4-AI-AGENT-002 --text-query "授权" --limit 5
python -X utf8 -B scripts/lookup.py --document-id STD-L4-AI-AGENT-002 --text-query "授权" --limit 5 --offset 5
```

同一条款需要同时包含多处字面条件时，可重复提供 `--text-query`：

```sh
python -X utf8 -B scripts/lookup.py --document-id STD-L4-AI-AGENT-002 --text-query "授权" --text-query "评测" --limit 10
```

重复条件在同一个经校验的条款规范段内按 AND 匹配，可以位于不同行；多条件结果增加 `term_matches`，分别给出各词的原文行号和片段，原有 `matched_line`、`matched_excerpt` 对应第一个条件。最多 8 个条件，单条件输出保持不变。精确子串条件不执行语义补全。

输出保持 `version`、`total`、`results` 三个字段。`total` 不受分页影响。`--offset` 是非负整数，默认 0。`--limit` 仍为 1–100。目录、条款和字面查询按登记顺序返回。所有模式都在校验、过滤和排序后应用偏移，超过总数返回空数组。继续读取时将偏移增加实际返回条数，直到达到 `total` 或返回空数组。翻页时保持相同发行包与查询条件，版本更新后从第一页开始。

在项目目录工作时，用宿主实际加载的 `SKILL.md` 路径定位 Skill 根目录，并使用脚本绝对路径；返回的 `references/...` 路径相对于 Skill 根目录，不相对于项目工作目录。安装与首个任务见 [宿主使用说明](SKILL-INSTALLATION.md)。

## 执行顺序

1. 从项目已有记录与本次授权确认任务边界。没有现成采用决定时，检索只产生候选要求，按项目正常流程选择。
2. 先限定领域、标题或已知文档 ID；再按条款 ID 或原文搜索缩小候选。命中多个条款时逐个核对，不采用“第一条即正确”的规则。
3. 读取对应 `references/standards/` 下准确原文，并与检索结果中的版本、摘要和行段匹配；若无法读取，停止使用该条候选。
4. 按适用范围筛选，记录确有意义的参数、例外、必要依赖和验收判据。项目无对应能力时不强制新增无关功能。
5. 执行已授权任务，依照所选条款检查结果。可直接调用 Skill 内携带的既有有限检查器，但仅在其明确支持的输入与环境下使用。
6. 采用现有项目 PR、Issue 或记录承载问题和实际复验，不要求额外平台或循环状态服务。

## 检查与恢复

- `scripts/verify_bundle.py` 只确认本地发行包身份与文件完整性。
- `scripts/lookup.py` 核对登记的规范正文与已匹配条款摘要；结果中的行号是定位依据，不是已经执行过目标行为的证据。
- 实际任务是否完成，以真实产物、命令结果、目标环境和必要的独立审查判定；已有行为案例只提供安全试验输入。
- 找不到文档、匹配为空、摘要冲突或包遭修改时，不生成伪造的后备条款。按准确发行身份恢复文件并重试只读检索。
- 规范升级时比较发行集合、所用文档及条款的准确版本和摘要；旧项目既有有效采用不被新版 Skill 自动修改。

## 测试边界

Skill 格式校验、脚本单元测试、离线解包检查、真实宿主任务分别记录。即便全部静态检查通过，也不能由此推定某个 Agent 宿主已加载或遵循条款。实际宿主测试需保留可见工具记录与最终产物，并按原定判据评审。 

## GitHub 治理任务的检索与执行

GitHub PR 审查、治理设置、合并、CI、Release 及事故恢复按 [GitHub PR 自审与 CI](GITHUB-STRICT-GOVERNANCE.md) 执行。先读取远端最新事实与已采用的治理决定，再按准确文档 ID 查条款；不能把 `--query "仓库"` 的第一项命中当成覆盖完整治理范围，也不能因为单个检查为绿色而报告合并或发布完成。

正文精确文本零命中表示本次字面查询无结果，不表示不存在适用规范。依次检查过滤条件、文档身份、同义表达，必要时通过目录和条款索引阅读完整相关文档；损坏的索引属于错误，不能当成合法零命中。当前 JSON 查询结果结构保持不变，错误详情只写入标准错误流。调用程序可附加 `--error-json`，以失败返回码 `1` 从标准错误流获取 `code`、`message`、`next_action`。运行阶段错误区分 `INVALID_QUERY`（过滤参数/未知文档 ID）、`SOURCE_MISSING`（发行文件缺失）、`INTEGRITY_ERROR`（校验或索引不一致）与 `IO_ERROR`（文件系统访问异常）。合法零命中仍是退出码 `0` 的空 `results`。`--root` 指向普通文件、缺失目录或根目录符号链接属于 `INVALID_QUERY`。`--error-json` 下，已解析的 `--limit`、`--offset` 越界值返回 `INVALID_QUERY`（退出码 `1`）；不使用该参数时，这两类值域错误保持原有的 `argparse` 文本格式和退出码 `2`。参数语法错误（如输入非整数）仍由 `argparse` 以退出码 `2` 处理。

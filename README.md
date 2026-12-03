# Service Grant Map

本地的虚构服务权限清单。程序解析一份 JSON 快照，列出服务及负责组，或查询一个服务从直接角色和角色引用取得的权限。程序不接触任何外部服务。

运行需 Python 3.10 或更新版本，仅用标准库。

```sh
python3 -m grantmap examples/grants.json services
python3 -m grantmap examples/grants.json effective notifier
```

`revision` 是这份清单的版本标记。服务记录有 `name`、`owner` 和角色数组；角色的 `includes` 指向其它角色，`permissions` 列出 `scope`、`operation`。作用域名称和操作均是字面标识，程序不会调用这些操作。两条角色路径带来同一个权限时，查询只输出一个权限，列出所有直接定义它的角色。重复名称、缺少引用及具体查询可达的角色环都报错。

---

# Plate Workshop（许可板审版 / 制板 / 工坊模拟）

在 `grantmap` 角色目录之上新增的一套本地模拟业务，包名 `platework`，同样只用 Python 标准库，不连接真实门禁。

## 领域规则

- 制卡机有两个可替换许可板槽位。每张板左边刻若干**服务标记**，右边刻若干**“柜区 + 动作”组合**（对应目录权限的 `scope=柜区`、`operation=动作`）。
- 一次请求 `(服务, 柜区, 动作)` 被某张板放行，当且仅当该服务标记与该柜区动作组合刻在**同一张板**上；两张板都不放行，机器不动。
- 一块板实际放行的具体搭配 = 左标记 × 右组合的笛卡尔展开。未作为送审目标、却因同板交叉而被放行的搭配记为“跟放”；任何展开搭配不在角色目录解析出的实权内，审版一律驳回（不越权是硬规则）。
- 工坊办理时只认**当下真正装入**的板；另有独立闸门：服务牌/作业票识别、当班合格票、收件资格、当前封停柜、角色目录当前实权（签出复核）、紧急断电。

## 起步数据与两个委托

`examples/workshop-grants.json`（revision `plate-workshop-base-v1`）经角色引用给出三项起步许可：

- 甲：西柜·取样、西柜·封存（`jia-duty → crew-duty-base → west-sample` 与 `jia-extra-seal → west-seal`）
- 乙：西柜·取样（`yi-duty → crew-duty-base → west-sample`）

把 `{甲,乙}` 与 `{西柜·取样, 西柜·封存}` 混刻在一张板上，交叉展开会多出 **乙·西柜·封存**——审版 `PL-BAD-MIX-01` 会拦下（见 `examples/plate-bad-base.json`）。

两份运营委托都从这三项许可起步，馆方（本实现）决定两种分板与可预先许诺的中断：

1. **委托一 · 班组快撤保证（按服务集中）**：`PL-M1-JIA = {甲} × {西取样,西封存}`、`PL-M1-YI = {乙} × {西取样}`。任一服务班组退约，当拍只拔下该服务一块板，其全部搭配全停，另一服务已约工单照常。演练 D1：甲退约后拔 `PL-M1-JIA`，乙的预约取样真出样片。
2. **委托二 · 工序即时停用保证（按工序集中）**：`PL-M2-SAMPLE = {甲,乙} × {西取样}`、`PL-M2-SEAL = {甲} × {西封存}`。取样工序被主管停用，当拍只拔取样板，甲乙取样全停，封存板保留，甲同拍已购封存真出实封结果（演练 D2）。

`platework/layout.py` 的求解器枚举“作业→板”的安全分配（每块板的交叉展开必须是目录实权的子集），提供 `by-service`、`by-process`、`auto` 三种策略；两块板确实装不下时返回最优覆盖并点名不能一起保证的已接作业、给出最少板数（`examples/overflow-grants.json` 演示三条互不交叉的许可需要 3 板）。

承诺边界是算出来的，不是拍脑袋：`assess_pull_options` 对每套开班板枚举“不拔 / 拔每个槽位”，检查应撤范围是否全停、受保护工单是否仍有板可办。L 形权限矩阵（公共角 `甲·西柜·取样`）决定了同一套板不可能用一次拔换同时满足两种全撤，因此报告用 X1/X2 对照演练如实展示另一种 split 的残留搭配与欠单，而不是伪造成功。

其余演练：乙取样权从目录撤掉（`examples/workshop-grants-b-revoked.json`）后，旧板重审即驳回、现场签出被 `authority_revoked` 拦下且不出样片；西柜封检时乙的合格票被 `cabinet_sealed` 拦下，解封重试成功；紧急断电（D3）使全部未办工单 `power_off` 等待、产物目录为空，绝不记成其他客户照常开工。泛化场景 `examples/cross-grants.json` 换用丙/丁/戊与东/北/南柜、取样/封存/复检和新的交叉权限（丁·东柜·封存、丁·北柜·封存均为真权重叠），求解器配出 2 板并完成审版→装板→6 单领件；`examples/overflow-grants.json` 演示装不下的点名与欠单。

## 命令

```sh
# 审一张拟刻板（退出码 0 通过 / 3 驳回 / 2 用法或数据错误）
python3 -m platework review examples/workshop-grants.json \
    examples/plate-bad-base.json --targets examples/base-jobs.json

# 为一组必开作业配版（退出码 0 可行 / 4 装不下或越权）
python3 -m platework design examples/workshop-grants.json \
    examples/base-jobs.json --strategy by-service
python3 -m platework design examples/cross-grants.json \
    examples/cross-jobs.json --strategy auto

# 跑完整叙事模拟（43 项断言；退出码 0 全过 / 5 有断言失败）
python3 -m platework demo --out out

# 测试（15 个用例，标准库 unittest）
python3 -m unittest discover -s tests -v
```

## 产物（`out/`，每次 demo 先清空重建）

- `报告.md`：中文完整叙事（实权解析、逐板审版解释、两套版式、试用、反例、D1/D2/D3 与 X1/X2 演练、承诺矩阵、泛化与装不下、检查清单）。
- `run-summary.json`：全部检查结果与各节结构化数据。
- `logs/input-log.jsonl`：只追加输入日志，含每次 `plate_swap` 的槽位、动作、**实际旧板/新板 id 与完整板 spec**、断电、收件、办理结果。
- `authority/`：各目录经角色引用解析出的实权表（含定义角色）。
- `reviews/`：每张板的审版 JSON 与可读文本（实际放行搭配、跟放、越权、结论）。
- `layouts/`：四种配版方案 JSON。
- `drills/`：D1/D2/D3、X1/X2 演练记录与 `promise-matrix.json`。
- `reports/`：试用、撤权、封柜、交叉、容量各批办理结果。
- `artifacts/`：每张工单的可读结果（`*.sample.txt` / `*.seal.txt` / `*.recheck.txt`）、持单人回执 `*.receipt.json` 与 `*.receipt.md`；写入后会回读校验结果编号与持单人姓名。

## 代码结构

```
grantmap/            原有角色目录加载与角色引用解析（未改动）
platework/
  model.py           Grant/PlateSpec/Ticket/WorkOrder/Artifact/SwapRecord 等类型
  authority.py       适配 grantmap：服务 → 角色引用展开后的实权集合
  review.py          审版：交叉展开、跟放、越权判定与中文解释
  layout.py          ≤2 板配版求解器、按服务/按工序策略、装不下报告、单拔换承诺评估
  lab.py             本地取样/封存/复检实验与可读产物落盘、回读校验
  workshop.py        CardMachine（纯板匹配）、InputLog、Workshop 六道闸门与换板
  drill.py           应撤全停核验、欠单台账、办成核对
  demo.py            完整叙事编排与 43 项检查、报告生成
  __main__.py        review / design / demo CLI
tests/test_platework.py
examples/            角色目录、拟刻板与作业单 JSON
```

# 维护分支修正移植与复核台

这是一个完全虚构、离线运行的校词软件演练场。它用真实 Git 分支、可解压交付包、虚构教室、本地模拟接收柜和签名背书，回答一个问题：

> 主线已审过的修正，维护分支能沿用哪一张发布背书？

答案不是“同名补丁即可沿用”，而是：

1. **只有背书明确覆盖、且实际调用入口的模块/词表/契约哈希完全一致的对象，才能沿用原背书。**
2. 原生重写即使本地输出相同，也不能照签主线背书；必须按该分支的真实入口、依赖和观察行为重验，并签发只覆盖该分支/提交的声明。
3. 原样封存主线组件和词表时，原背书只覆盖哈希一致的原样部分；旧词号兼容层、打包组合和教室行为必须单独复核。兼容层或词表一改版，组合背书须重审。
4. 来源真实只证明包的来历，不证明目标教室所需词表仍在、离线零外传或承诺覆盖完整。

## 一条命令重建全部演练

```sh
python3 -m reviewdesk.cli demo
```

该命令会：

- 从 `main` 创建两个真实维护分支及同名修正/合并记录：
  - `maint/qianzi-native`：千字社，原生实现 + 四位旧词号；
  - `maint/bihe-sealed-component`：碧荷社，原样封存主线 resolver/词表 + 旧词号边界；
  - `trial/swapped-called-impl`：反向演练分支，补丁/合并名相同，但实际入口是未背书的 `mojiao.other_native:resolve`。
- 记录实际入口、函数/模块哈希、全部 `mojiao/**/*.py` 哈希、词表 `list_id/version/hash`、调用方契约和观察行为到哈希链账本 `review-desk/ledger.jsonl`。
- 签发 Ed25519 虚构发布背书到 `review-desk/endorsements/`。
- 构建并签名学校包 `dist/qianzi-school-1.0.0.tar.gz`，安装到 `classrooms/xian-ge-room-01/`。
- 独立把新版词表 `school-promised-modern-2.2.0.json` 加入已安装教室。
- 启动又断开模拟接收柜，完成旧词号离线验收。
- 演练三个反向案例：偷换实际入口、恢复实现后撤走目标词表、本地答案正确但兼容层外传待查词。
- 输出机器报告 `review-desk/reports/final-report.json` 和人读报告 `review-desk/reports/final-report.md`。

学校实际安装的是千字社包；碧荷社路线也会生成 `dist/bihe-sealed-review-1.0.0.tar.gz`，供复核“原样组件背书可继承到哪一个哈希边界”。

## 复核者怎么用发到手里的包

```sh
tar -xzf dist/qianzi-school-1.0.0.tar.gz -C /tmp/review
cd /tmp/review/qianzi-school-1.0.0

python3 verify.py --human
./ww lookup 1001 --human
./ww lookup 1002 --human
```

`verify.py` 会校验：

- `MANIFEST.json` 的 Ed25519 签名；
- 清单内全部文件哈希；
- 包内背书签名。

独立词表更新后，在已安装教室可看到：

```sh
cd classrooms/xian-ge-room-01
./ww wordlists
./ww lookup 1001 --human       # 旧承诺词号仍离线可用
./ww lookup 1004 --human       # 2.2.0 新增且带旧词号
./ww lookup W-NEW-017 --mode old-id
# status=contract_error：新版专用号不在旧词号调用契约内
```

## 查询模拟接收柜

```sh
# 查询登记在内的所有柜
python3 -m reviewdesk.cli cabinet query --all

# 只查某个词是否曾被任何柜收到；有命中时配合 --exit-code-on-hit 返回 1
python3 -m reviewdesk.cli cabinet query --all --word 1002 --exit-code-on-hit

# 直接查询单个柜文件
python3 -m reviewdesk.cli cabinet query --state review-desk/cabinets/leaky-drill.jsonl

# 手动启动一个 HTTP 接收柜
python3 -m reviewdesk.cli cabinet serve \
  --state review-desk/cabinets/manual.jsonl \
  --cabinet-id manual \
  --port 8765
```

## 关键背书

- `END-MAIN-1396`：主线已审 resolver + 指定 2.1.0 词表/契约。
- `CARRY-BIHE-VERBATIM-1396`：仅确认碧荷分支中哈希一致的原样组件/词表可继承主线背书。
- `END-BIHE-COMPOSITION-1396`：只覆盖碧荷分支指定提交上的旧词号边界与组合；`compat_oldid.py`、契约或词表哈希变化即须重审。
- `END-QIANZI-BRANCH-1396`：只覆盖千字社原生分支指定提交、旧词号契约和记录的依赖树；不覆盖其他分支，也不自动覆盖未来词表内容。
- `DELIVERY-XIANGE-1396`：弦歌小学教室的离线覆盖/零接收柜事件验收收据。

## 目录

```text
mojiao/                     主线新版运行时与已审 resolver
wordlists/                  初始本地词表（旧表 + 新版 2.1.0）
updates/                    交付后才独立发布的新版词表 2.2.0
contracts/                  调用方约定
lab/overlays/               两个维护分支和反向演练的覆盖件
scripts/bootstrap_branches.py
reviewdesk/                 复核台、账本、签名、探针、模拟柜和编排
bundle-assets/              随包发布的 ww 与 verify.py
classrooms/                 demo 后生成的虚构教室安装
dist/                       demo 后生成的交付包
review-desk/                账本、背书、报告、柜状态和公钥
```

私钥 `review-desk/publisher-ed25519.key.pem` 仅为本地演练生成，已被 `.gitignore` 忽略；这不是真实发布 CA。

## 资助席：同一张实测回单能不能报掉两笔复验成本

`funddesk/` 回答题面的核心问题：**同一场合规实测只能成立一次费用；补送的副联只是对先前实测的引用，不能自己变成第二场。**

### 隐喻到系统对象的对应

| 题面用语 | 系统对象 |
| --- | --- |
| 校室 / 课组 | `school` / `course_group`，券按 `project_id` 保管 |
| 合规实测 | 一次带真实入口探针、词表哈希、契约哈希和覆盖词号的密封收据 |
| 回单（首报） | `test_receipt_original`：一个 `run_fingerprint` 只能有一张原始收据 |
| 补送的副联 | `test_receipt_citation`：`chargeable=false`，幂等存档，永不成为第二场 |
| 拨款许可 / 券 / 核销岗 | `grantor` / `custodian` / `writeoff` 三个互斥角色（另有 `review`、`viewer`） |
| 按项目保管的券、可查余券 | `state/vouchers.json`，`funddesk summary --project` 查余额与冻结额 |
| 异议复查待办 | `objection open|resolve`：只记录纠纷与结论，本身不动任何券 |
| 早兑工坊资格 | `workshop`：凭原始实测或持有的可分份额，引用不能兑资格 |
| 冲调前后两本账 | `query` 输出的 `pre_correction_book` 与 `post_correction_book` |

### “真的能扣券”的证据边界

一笔真实扣券（`voucher_redeem`）必须同时满足，否则只产生 `redeem_refused` 留痕、券不动：

1. 券存在且为 `active`（冻结券拒绝，冻结期间实测覆盖证据原样保留）；
2. 余额足够；
3. 核销方对该场实测有**证据资格**：持有该指纹的原始收据，或预记了该场的可分份额——仅凭副联引用他人实测直接拒绝；
4. 申报的每个词号都在实测覆盖词号内，且调用契约 ID 与收据记录完全一致（只换实测实际覆盖的词号合同；业务凭据只证明另一项时冻结，扣券不成立）。

实测指纹由“实际入口 + 词表 ID/版本/哈希 + 契约 ID/哈希 + 覆盖词号集合”规范化哈希得到，词号顺序变化不产生新指纹，任一哈希变化即为另一场。

### 一次演练跑完全部情形

```sh
python3 -m funddesk.cli drill
```

演练顺序对应题面：甲上午首报并合法核销 6 单位 → 乙午后同指纹副联被记为不可计费引用 → 引用单独扣券被拒并留痕 → 异议开案/结案且不动券 → 乙预记 2 单位可分份额（不扣券）→ 甲乙早兑工坊 → 乙券因“凭据只证明另一项”冻结、扣券被拒 → 解冻后乙只核销其覆盖段 2 单位 → 费用纠错把归属更正到子项目（旧记录标记 superseded 不删除，单位守恒）→ 份额归并成整场单一成本 6 单位的完整归属。

### 办理入口（全部经 CLI，带角色校验）

```sh
python3 -m funddesk.cli roles
python3 -m funddesk.cli grant   --as grantor:g1 --project P-JIA --course-group 课组甲 --school 弦歌小学 --units 10
python3 -m funddesk.cli freeze  --as custodian:c1 --voucher V-P-YI-001 --reason "凭据只证明另一项"
python3 -m funddesk.cli register-receipt --as writeoff:w1 --receipt-file <密封收据.json>
python3 -m funddesk.cli cite    --as writeoff:w1 --fingerprint <fp> --citing-receipt-id R2 ...
python3 -m funddesk.cli writeoff --as writeoff:w1 --voucher V-P-JIA-001 --fingerprint <fp> --words W-1001,W-1002 --units 4 --case-id P-JIA
python3 -m funddesk.cli allot   --as writeoff:w1 ...      # 预记可分份额，不扣券
python3 -m funddesk.cli merge   --as writeoff:w1 ...      # 权属齐全后归并
python3 -m funddesk.cli correct --as writeoff:w1 ...      # 纠错重述归属，旧账保留
python3 -m funddesk.cli workshop --as writeoff:w1 ...     # 早兑工坊资格
python3 -m funddesk.cli objection open|resolve --as review:r1 ...
# 按收据及课组号查询冲调前后两本账：
python3 -m funddesk.cli query --receipt-id R-JIA-MORNING-001
python3 -m funddesk.cli query --course-group 课组乙
python3 -m funddesk.cli summary --project P-JIA
python3 -m funddesk.cli trail
```

### 起始版工作树与独立核验

- 基线分支 `baseline/initial-state` 被冻结在工作树 `.worktrees/baseline-initial/`，其中的 `verify-ledger` 增加了通用 `--ledger` 参数，可核任意同格式哈希链。
- 资助账本 `review-desk/fund-desk/fund-ledger.jsonl` 与复核账本采用完全相同的记录格式和哈希链，因此**起始版工作树里的核验器能直接核后来补送的副联和第一次运行记录**：

```sh
python3 -m reviewdesk.cli verify-ledger --ledger review-desk/ledger.jsonl
python3 -m reviewdesk.cli verify-ledger --ledger review-desk/fund-desk/fund-ledger.jsonl
(cd .worktrees/baseline-initial && python3 -m reviewdesk.cli verify-ledger --ledger /workspace/review-desk/fund-desk/fund-ledger.jsonl)
```

- 旧复核账本与旧收据核验能力保持不变；篡改资助账本任意记录，基线核验器在对应 seq 报 `record hash mismatch`。
- 资助席使用独立虚构印章 `review-desk/fund-desk/seal/`（私钥同样 git-ignored），与交付包发布者密钥分开；运行态账本/状态可由 `drill` 重建，已在 `.gitignore` 忽略。

# Digital IC Suite

[English README](README.md)

面向 AI Coding Agent（Codex、Claude Code、Antigravity、Cursor）的**纯数字 IC 前端工程套件**。核心思路是把“放行权”交给机器脚本，而不是靠长篇文档教 AI 装资深：**反平庸宏观架构 DSE → 按边界切片 RTL 与独立验证 → ≤1 秒本地硬件账本 → 商业前端 DC/VCS-SAIF/LEC 离线裁判**。

## 覆盖范围（严格聚焦纯前端）

- **宏观架构设计（[`references/system-architecture.md`](references/system-architecture.md)）**：
  先用最小可复算解析模型算清教科书基线的成本构成，揪出决定取舍的物理瓶颈（数据搬运 / 宽浅 SRAM 外围 / 冗余计算 / 带宽）；用 5 把正交架构手术刀构造结构正交的可行方案并跑同模型定量对比（有可行第三极值时纳入帕累托对比，仅两套可行时写清被排除路线），过红队隐性税与比特级精度反证后再进 RTL。
- **微架构、RTL、验证、Formal 与基础 CDC（[`references/rtl-and-verification.md`](references/rtl-and-verification.md)）**：
  显式变化契约（位精确 / 周期重排 / 算法近似）、仅在拍语义变化时写最短两笔重叠逐拍表、按可验收硬件边界切分与 OOC 早综合、权威数据小脚本生成重复 RTL、复用规格黄金模型并交叉校验高风险数值规则（新 checker 先证明会红）、ZipCPU 触发前件 `cover` 的控制面 Formal、精简跨工具 SV 真陷阱与“只写硬件约束”的注释规则。
- **本地硬件透视镜（`rtl_check/scripts/pre_synth_check.py`）**：
  - `--static-only`（纯源码快检，不做宏展开）：每次改 RTL 零负担拦截跨工具坑（IEEE 1800 §10.3 连续赋值 impure 函数、RTL 内联初值 `logic x = expr`、`casex`/`full_case`）。
  - 完整展开模式（支持 `-f rtl.f` 或直接传源文件，无需先写预算 YAML）：Verilator/iverilog lint + Yosys 展开，**即使不传 `--budget` 也默认阻断**组合环（SCC）、Yosys check 报错（多驱动/常量冲突/内部未驱动）、未驱动顶层输出、未豁免 latch 及缺失子报告（标 `NOT_RUN`，绝不静默填 `0`），并输出**按模块实例的硬件账本**（`FF (Reset)`、`Latch`、`MemBits`、`Mul`、`Shift`、`MuxBits`）、逻辑存储读写端口、黑盒与宽算子/mux 热点。
- **商业前端离线裁判（`eda_runner/scripts/audit_eda.py`）与按需远端调度（[`references/commercial-eda.md`](references/commercial-eda.md)）**：
  支持 `dc` / `vcs` / `saif` / `lec` 离线审计，统一遵循 `FAIL > NOT_RUN > INCOMPARABLE > PASS` 裁决优先级，专门拦截 `PWR-191`/`PWR-132`（即使 ICG 报 99%）、`TIM-134`、Foundry SRAM macro 漏链、阶段证据缺失、VCS `rc=0 + $fatal` 或陈旧 SAIF、覆盖率/口径不匹配的功耗对比以及 Formality 计数缺失/未比对/意外黑盒。

> 明确不做：DFT 扫描链/ATPG/MBIST、UPF 多电压域、PrimeTime 多 Corner 物理签收、移交后端 Handoff 包。

## 快速上手

### 1. 本地秒级静态守卫与展开硬件账本

```bash
# 每次改 RTL 跑纯源码静态拦截
python3 -B rtl_check/scripts/pre_synth_check.py \
  --static-only --top tiny_alu_pipe -f examples/tiny_alu_pipe/rtl.f \
  --out-dir /tmp/tiny_alu_static

# 完整 lint + Yosys 展开 + 按实例硬件账本 + 预算门禁（也支持直接传 .sv 文件免写 .f）
python3 -B rtl_check/scripts/pre_synth_check.py \
  --top tiny_alu_pipe -f examples/tiny_alu_pipe/rtl.f \
  --budget examples/tiny_alu_pipe/qor_budget.yaml \
  --out-dir /tmp/tiny_alu_check
```

### 2. 纯前端商业日志离线审计

```bash
# DC 预检或完整综合审计
python3 -B eda_runner/scripts/audit_eda.py dc \
  --log dc.log --reports-dir reports --expect-icg --expect-macro "SRAM_*=6"

# VCS 仿真与活动文件新鲜度审计（绝不盲信 rc=0）
python3 -B eda_runner/scripts/audit_eda.py vcs \
  --log sim.log --case CASE0 --saif out/activity.saif --exit-code 0

# SAIF 反标覆盖率、单次操作能耗与 A/B 可比性审计
python3 -B eda_runner/scripts/audit_eda.py saif \
  --report reports_power/report_saif.rpt --power-report reports_power/power.rpt \
  --case CASE0 --instance tb/dut --window full --cycles 100000 --period-ns 10.0

# Formality LEC 审计
python3 -B eda_runner/scripts/audit_eda.py lec \
  --log reports/lec_status.rpt --allow-blackbox "SRAM_*"
```

### 3. 按需绑定远端 EDA 服务器（可选）

私网地址与环境配置完全外置在 `~/.config/digital-ic-suite/tools.yaml`（或 `tools.d/*.yaml`，权限 `0600`），仓库零私密残留：

```bash
python3 -B eda_runner/scripts/eda_setup.py status
python3 -B eda_runner/scripts/eda_setup.py init --target eda-main --host eda-host
# 纯本地模式：
python3 -B eda_runner/scripts/eda_setup.py skip --reason "local-only"
```

## 目录结构

```text
digital-ic-suite/
├── SKILL.md                           # 极简纯前端入口路由与门禁协议
├── agents/openai.yaml                 # Agent 元信息
├── references/
│   ├── system-architecture.md         # 宏观架构反平庸 5 步法与 5 把正交手术刀
│   ├── rtl-and-verification.md        # 微架构、SV 陷阱、验证/Formal、基础 CDC 与账本
│   └── commercial-eda.md              # 纯前端 DC/VCS-SAIF/LEC 与按需服务器接入
├── rtl_check/scripts/
│   ├── pre_synth_check.py             # --static-only + 默认阻断结构门禁与账本
│   ├── sv_static_guards.py            # 跨工具 SV 反模式静态扫描
│   ├── netlist_qor.py                 # 按实例提取 FF/复位位/latch/算子/逻辑内存
│   ├── qor_budget.py                  # 结构预算与基线回归判定
│   └── flist_parser.py                # VCS 风格 filelist 解析
├── eda_runner/scripts/
│   ├── audit_eda.py                   # 离线商业审计：dc | vcs | saif | lec
│   ├── eda_env.py                     # 外置配置解析与远端命令封装
│   ├── eda_preflight.py               # 远端工具与 license 预检
│   ├── eda_setup.py                   # 按需服务器探测与接入向导
│   ├── eda_exec.sh                    # 单命令远端执行
│   └── eda_job.sh                     # 原子作业目录 init/sync/run/fetch
├── templates/
│   ├── prim_cells.sv                  # 真 2-slot 零气泡 skid buf、单比特同步器、SRAM 壳
│   ├── syn_dc.tcl                     # 两段式 DC preflight + compile_ultra 模板
│   ├── power_saif_dc.tcl              # RTL-SAIF 与 VCD->SAIF 双流功耗模板
│   ├── lec_fm.tcl                     # Formality RTL-vs-网表 LEC 模板
│   └── eda_tools.example.yaml         # 外置 EDA 配置示例
├── examples/tiny_alu_pipe/            # CI 实跑示例与预算格式参考
└── tests/                             # 单测、集成、假绿灯回放与脱敏净度测试
```

## 运行测试

```bash
python3 -B -m unittest discover -s tests -v
```

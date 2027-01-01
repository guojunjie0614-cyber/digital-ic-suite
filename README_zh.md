# Digital IC Suite

[English README](README.md)

沿用项目的 RTL、文件清单和测试入口。写代码时明确接口、时序、数值和存储约束，改完优先运行能覆盖变化的最小自检用例。完整结构分析、形式验证和商业 EDA 按任务需要启用。项目明确要求的检查照常执行。具体判断见 [SKILL.md](SKILL.md)。

## 覆盖范围（严格聚焦纯前端）

- **宏观架构设计（[`references/system-architecture.md`](references/system-architecture.md)）**：
  仅在架构设计和重大重构时建模。围绕吞吐、存储带宽、数据搬运和面积比较可行方案，按同一组输入与约束验证数值精度。
- **微架构、RTL、验证、Formal 与基础 CDC（[`references/rtl-and-verification.md`](references/rtl-and-verification.md)）**：
  明确状态归属、位宽、延迟和存储器端口，按变化选择独立参考值和边界用例。时序有歧义时再画逐拍表，关键控制条件仍未验证时再补局部形式验证。
- **可选结构分析（`rtl_check/scripts/pre_synth_check.py`）**：
  - `--static-only`（纯源码快检，不做宏展开）：针对跨工具兼容性问题检查源码（IEEE 1800 §10.3 连续赋值 impure 函数、RTL 内联初值 `logic x = expr`、`casex`/`full_case`）。
  - 完整展开模式（支持 `-f rtl.f` 或直接传源文件，无需先写预算 YAML）：Verilator/iverilog lint + Yosys 展开，**即使不传 `--budget` 也默认阻断**组合环（SCC）、Yosys check 报错（多驱动/常量冲突/内部未驱动）、未驱动顶层输出、未豁免 latch 及缺失子报告（标 `NOT_RUN`，绝不静默填 `0`），并输出**按模块实例的硬件账本**（`FF (Reset)`、`Latch`、`MemBits`、`Mul`、`Shift`、`MuxBits`）、逻辑存储读写端口、黑盒与宽算子/mux 热点。
- **商业前端结果审计（`eda_runner/scripts/audit_eda.py`）与按需远端调度（[`references/commercial-eda.md`](references/commercial-eda.md)）**：
  支持 `dc` / `vcs` / `saif` / `lec` 离线审计，统一遵循 `FAIL > NOT_RUN > INCOMPARABLE > PASS` 裁决优先级，专门拦截 `PWR-191`/`PWR-132`（即使 ICG 报 99%）、`TIM-134`、Foundry SRAM macro 漏链、阶段证据缺失、VCS `rc=0 + $fatal` 或陈旧 SAIF、覆盖率/口径不匹配的功耗对比以及 Formality 计数缺失/未比对/意外黑盒。

> 明确不做：DFT 扫描链/ATPG/MBIST、UPF 多电压域、PrimeTime 多 Corner 物理签收、移交后端 Handoff 包。

## 快速上手

### 1. 先运行一个能检查结果的 RTL 用例

在仓库根目录执行。这个示例检查两笔连续请求、进位、停顿恢复和流水线排空。常规开发无须启动 Yosys 或商业工具。

```bash
(
  set -eu
  cd examples/tiny_alu_pipe
  build=$(mktemp -d "${TMPDIR:-/tmp}/alu.XXXXXXXX")
  verilator --binary --timing --assert --top-module tb_alu -f rtl.f tb_alu.sv --Mdir "$build"
  "$build/Vtb_alu"
)
```

成功标记为 `PASS: aligned addends`。只有交付目标需要综合或功耗时才进入[商业流程](references/commercial-eda.md)。

### 2. 按需选择源码检查或结构分析

```bash
# 怀疑源码兼容性问题时使用
python3 -B rtl_check/scripts/pre_synth_check.py \
  --static-only --top tiny_alu_pipe -f examples/tiny_alu_pipe/rtl.f \
  --out-dir /tmp/tiny_alu_static

# 检查硬件结构或资源预算时单独运行此命令
python3 -B rtl_check/scripts/pre_synth_check.py \
  --top tiny_alu_pipe -f examples/tiny_alu_pipe/rtl.f \
  --budget examples/tiny_alu_pipe/qor_budget.yaml \
  --out-dir /tmp/tiny_alu_check
```

### 3. 纯前端商业日志离线审计

若正式 DC 流程能在优化前拦截配置错误，直接在该流程中检查。功耗模板默认读取门级 SAIF，已有 RTL-SAIF 脚本需显式设置 `POWER_ACTIVITY=rtl`。独立预检的适用条件和原生 GLS-SAIF 采集示例见[商业 EDA 流程](references/commercial-eda.md)。

```bash
# DC 预检或完整综合审计
python3 -B eda_runner/scripts/audit_eda.py dc \
  --log dc.log --reports-dir reports --expect-icg --expect-macro "SRAM_*=6"

# VCS 仿真与活动文件新鲜度审计（绝不盲信 rc=0）
python3 -B eda_runner/scripts/audit_eda.py vcs \
  --log sim.log --case CASE0 --saif out/activity.saif --exit-code 0

# SAIF 反标覆盖率、单次操作能耗与 A/B 可比性审计
python3 -B eda_runner/scripts/audit_eda.py saif \
  --report reports_power/report_saif_CASE0.rpt --power-report reports_power/power_CASE0.rpt \
  --min-port-pct 100 --min-pin-pct 100 --min-net-pct 100 \
  --case CASE0 --instance tb/dut --window full --cycles 100000 --period-ns 10.0

# Formality LEC 审计
python3 -B eda_runner/scripts/audit_eda.py lec \
  --log reports/lec_status.rpt --allow-blackbox "SRAM_*"
```

### 4. 按需绑定远端 EDA 服务器（可选）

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
│   ├── syn_dc.tcl                     # DC 内置检查与可选独立预检
│   ├── power_saif_dc.tcl              # 门级 GLS-SAIF 与 RTL 活动率读取模板
│   ├── lec_fm.tcl                     # Formality RTL-vs-网表 LEC 模板
│   └── eda_tools.example.yaml         # 外置 EDA 配置示例
├── examples/tiny_alu_pipe/            # CI 实跑示例与预算格式参考
└── tests/                             # 单测、集成、假绿灯回放与脱敏净度测试
```

## 运行测试

```bash
python3 -B -m unittest discover -s tests -v
```

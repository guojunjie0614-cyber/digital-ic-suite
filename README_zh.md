# Digital IC Suite

[English](README.md) · [Skill 入口](SKILL.md)

先按项目的接口、数值、时序和存储约束写 RTL，用最小自检尽早发现错误。项目已有的必需检查继续执行。新做面积与时序只跑到综合，需要能耗时再做原生 GLS-SAIF。

## 如何选入口

| 目标 | 建议入口 |
| --- | --- |
| 改一段 RTL 或修一个错误 | 优先跑已有自检。没有合适用例时参考 [两级流水测试](examples/tiny_alu_pipe/tb_alu.sv) |
| 实现定点、MAC、1RW 存储、停顿和低功耗 | [四路 int8 点积小工程](examples/dot4_accel/README.md)，带独立 Python 参考模型 |
| 确认位宽、握手、AXI、时钟域和复位 | [RTL 与验证](references/rtl-and-verification.md) |
| 有明确的架构取舍 | [架构决策](references/system-architecture.md)，只比较真正可行的候选 |
| 排查组合环、锁存器、资源热点 | [可选结构检查](rtl_check/scripts/pre_synth_check.py)，先查受影响模块 |
| 要正式的综合后能耗估算 | [商业流程](references/commercial-eda.md) 与 [冷启动脚本](eda_runner/scripts/run_ppa.py) |
| 已有仿真或综合报告 | [离线验收脚本](eda_runner/scripts/audit_eda.py)，无需重跑商业工具 |

本机小例子见 [Verilator 快速测试](README.md)。常规改动无需重复启动 Yosys、独立 DC 预检或整芯片多轮扫描。

## 在 EDA 服务器测能耗

在仓库根目录设置好配套的 `DC_LIB_DB`、`CELL_V` 和本次新建目录的路径 `RUN`。先看剩余资源，再按实际许可数选择并发。

```bash
python3 -B eda_runner/scripts/run_ppa.py examples/dot4_accel/ppa.json --plan --jobs 2
python3 -B eda_runner/scripts/run_ppa.py examples/dot4_accel/ppa.json --out "$RUN" --jobs 2
```

`--stage rtl` 只跑功能，`--stage dc` 到综合为止，默认能耗流程包含前两步。按需要选择一次入口。检查 `PPA_PASS`、`results.json` 和各阶段告警。

每次从当前 RTL 构建。同一配置在本次运行内只编译一次门级仿真器，独立工况分目录运行。默认直接生成 SAIF，不自动转 VCD。核对有效结果、实测周期、主时钟翻转、三类直接反标覆盖率和 SRAM 统计。RTL 活动率估算、综合后门级估算和物理签核结果分开报告。

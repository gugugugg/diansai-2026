# diansai-2026 — 电赛控制题全流程作战 Skill

面向全国大学生电子设计竞赛**控制类赛题**的 Claude Code skill：从拿到题目到交付作品全程作战。
具体题目运行时由你提供，本 skill 不绑定任何一年的赛题。

```
赛题拆解 → 硬件盘点 → 三方案对抗评审 → 资料整合入库 → 接地编码
        → PID 人在环自动调参 / 设备无关视觉联调 → 测试记录 → 设计报告
```

## 特点

- **资料接地**：寄存器/引脚代码必须溯源到你提供的 datasheet/例程，AI 不许凭记忆编。
- **方案对抗**：稳妥派/性能派/取巧派三个独立 AI 方案互相攻击，裁判按评分矩阵裁决，禁止"各有千秋"。
- **PID 调参工具链**：串口协议（P/S/T/E）+ 采集/分析/建议三脚本 + 规则表 R1–R7，脚本算参数、人下发确认；附虚拟对象仿真器，无实机也能练流程。
- **场地调参（循迹专属）**：蓝牙遥测日志 + 手机拍摄视频，LED 双闪对时，脚本从日志定位事件并生成对应时刻的抽帧命令，AI 按"症状→日志证据+视频证据→分层动作"判读表调参改算法，每轮只动一层。
- **视觉设备无关**：K230/OpenMV/树莓派/Jetson 通过统一串口契约接入，换设备不动主控代码。
- **赛场纪律**：4 天 3 夜倒排检查点、降级路径、禁大重构——写进规则而不是靠自觉。

## 安装

```bash
git clone https://github.com/gugugugg/diansai-2026.git
# 全局安装（所有项目可用）：
cp -r diansai-2026 ~/.claude/skills/
# 或仅当前项目：
cp -r diansai-2026 <你的项目>/.claude/skills/
```

脚本依赖（只在用 PID 工具链时需要）：`pip install pyserial`（`--plot` 另需 matplotlib；场地调参抽帧另需系统安装 [ffmpeg](https://ffmpeg.org)）。

## 快速开始

对 Claude Code 说「电赛拆题」「方案对抗」「PID 调参」等即可触发对应模式；拿到赛题原文直接粘贴并说「全流程」。
各模式做什么见 [SKILL.md](SKILL.md) 的模式路由表。

**无实机试跑 PID 工具链**（两个终端）：

```bash
# 终端 1：起虚拟被控对象
python scripts/pid_sim.py --serve --tcp-port 5556
# 终端 2：初值 → 采集 → 分析 → 建议，循环至连续两轮达标
python scripts/pid_suggest.py --init --type speed --k 2.0 --tau 0.5
python scripts/pid_capture.py --port socket://127.0.0.1:5556 --params "0.5 1.0 0" --step 500 --seconds 5 --out r1.csv
python scripts/pid_analyze.py r1.csv
python scripts/pid_suggest.py --metrics r1.csv.metrics.json --params "0.5 1.0 0" --targets "rise=0.5,overshoot=10,settle=1.5,sserr=5"
```

实机使用把 `--port` 换成 `COMx`，固件需实现 [references/pid-autotune.md](references/pid-autotune.md) 的串口协议（生成代码时 skill 会内置）。

## 安全须知

- 参数下发、电机上电、机械实验永远由**人**确认执行；固件必须内置输出限幅与急停（`E` 命令）。
- 带机械负载实验须有人守在断电开关旁。急停：`python scripts/pid_capture.py --port COMx --estop`。
- 自动建议的适用边界（强非线性/时变对象会失效）见 pid-autotune.md「适用边界」。

## 目录

```
SKILL.md            入口：铁律 + 模式路由
references/         九份流程文件（拆解/对抗/硬件/编码/台架调参/场地调参/视觉/测试报告/赛场纪律）
templates/          七份成品表格（复制到你的项目目录再填写）
scripts/            五个脚本（PID: capture/analyze/suggest/sim；场地: track_events）
```

## 贡献

改串口协议或规则表时必须同步三处：references 文档、scripts 实现、你的固件——协议是冻结接口，单方面改=联调事故。

MIT License，详见 [LICENSE](LICENSE)。

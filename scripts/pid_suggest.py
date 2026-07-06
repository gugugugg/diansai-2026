#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""电赛 PID 调参工具·参数建议（规则表 R1–R7 与初值经验表见 references/pid-autotune.md，
本脚本逐条实现，不得私改倍率；LLM/使用者只解释输出，不另算参数）

依赖: 仅标准库

初值模式（先不带测量值运行，会打印该类型的实验步骤）:
  python pid_suggest.py --init --type speed    --k 2.0 --tau 0.5
  python pid_suggest.py --init --type position --umax 1000 --emax 200
  python pid_suggest.py --init --type attitude --kpc 8.0 --tc 0.6
  python pid_suggest.py --init --type temp     --k 3.0 --l 5 --tau 60

迭代模式（metrics.json 来自 pid_analyze.py）:
  python pid_suggest.py --metrics capture_001.csv.metrics.json \
      --params "1.2 0.4 0" --targets "rise=0.5,overshoot=10,settle=1.0,sserr=5" \
      [--log 调参日志.md]   # 提供日志可做"连续4轮无改善即停"检查
"""
import argparse
import json
import re
import sys

INIT_STEPS = {
    "speed": ("速度环开环实验步骤:\n"
              "  1. 开环（无 PID）给 50% 输出的阶跃，记录 pv 稳态值与曲线;\n"
              "  2. K = Δpv/Δu（稳态增益）; τ = pv 到达 63.2% 稳态的时间(s);\n"
              "  3. 回填: --k <K> --tau <τ>"),
    "position": ("位置环（串级外环）前提: 速度环已锁参。回填:\n"
                 "  --umax <速度环输出量程> --emax <预期最大位置偏差>"),
    "attitude": ("姿态/平衡临界增益实验步骤（有人守断电开关！）:\n"
                 "  1. Ki=Kd=0，Kp 从小递增，直至出现持续等幅小振荡;\n"
                 "  2. 记录临界 Kp_c 和振荡周期 T_c(s);\n"
                 "  3. 回填: --kpc <Kp_c> --tc <T_c>"),
    "temp": ("温度类开环阶跃实验步骤:\n"
             "  1. 固定输出阶跃，记录反应曲线;\n"
             "  2. K=稳态增益, L=纯滞后(s), τ=时间常数(s);\n"
             "  3. 回填: --k <K> --l <L> --tau <τ>"),
}

def init_mode(a):
    t = a.type
    if t == "speed" and a.k and a.tau:
        kp = 1.0 / a.k
        return kp, kp / a.tau, 0.0, "速度环: Kp=1/K, Ki=Kp/τ, Kd=0"
    if t == "position" and a.umax and a.emax:
        return 0.3 * a.umax / a.emax, 0.0, 0.0, "位置环: Kp=0.3×U_max/e_max, Ki=Kd=0"
    if t == "attitude" and a.kpc and a.tc:
        kp = 0.6 * a.kpc
        return kp, 2 * kp / a.tc, kp * a.tc / 8, "姿态: Z-N 闭环法 0.6Kp_c / 2Kp/T_c / Kp·T_c/8"
    if t == "temp" and a.k and a.l and a.tau:
        kp = 1.2 * a.tau / (a.k * a.l)
        return kp, kp / (2 * a.l), kp * 0.5 * a.l, "温度: Z-N 开环法"
    print(INIT_STEPS[t])
    sys.exit(0)

def parse_targets(s):
    out = {}
    for kv in s.split(","):
        k, v = kv.split("=")
        out[k.strip()] = float(v)
    for need in ("rise", "overshoot", "settle", "sserr"):
        if need not in out:
            sys.exit(f"--targets 缺少 {need}=<数值>（判据抄拆解表对应条款）")
    return out

def parse_log_history(path):
    """从调参日志 markdown 表提取各轮 (上升时间, 超调%, 整定时间, 稳态误差)；解析失败的行跳过。"""
    hist = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if len(cells) >= 9 and re.match(r"^\d+", cells[0] or ""):
                    try:
                        hist.append(tuple(float(re.sub(r"[^\d.eE+-]", "", cells[i]) or "nan")
                                          for i in (4, 5, 6, 7)))
                    except ValueError:
                        continue
    except OSError as e:
        print(f"（日志读取失败，跳过停机检查: {e}）")
    return hist

def stagnated(hist, rounds=4):
    """连续 rounds 轮没有任何一项指标优于其历史最好值 -> True。指标均为越小越好。"""
    if len(hist) < rounds + 1:
        return False
    n_metrics = 4
    best = []
    for i in range(n_metrics):
        vals = [h[i] for h in hist[:-rounds] if h[i] == h[i]]  # 剔除 NaN
        best.append(min(vals) if vals else float("inf"))
    for h in hist[-rounds:]:
        for i in range(n_metrics):
            if h[i] == h[i] and h[i] < best[i]:
                return False
            best[i] = min(best[i], h[i]) if h[i] == h[i] else best[i]
    return True

def apply_rules(m, tg, kp, ki, kd):
    """返回 (规则号, 说明, new_kp, new_ki, new_kd)。settle=None 视为超判据。"""
    over = m["overshoot_pct"]
    rise = m["rise_time_s"]
    settle = m["settle_time_s"]
    settle_bad = settle is None or settle > tg["settle"]
    rise_bad = rise is None or rise > tg["rise"]

    if m["diverging"]:
        return ("R1", "发散：急停，本轮作废，停止自动建议；人工确认恢复后下一轮以 Kp×0.5 起点",
                kp * 0.5, ki, kd)
    if over > 30:
        return ("R2", "超调 >30% -> Kp×0.7", kp * 0.7, ki, kd)
    if 10 <= over <= 30 and m["osc_count"] >= 3:
        nkd = kd * 1.3 if kd > 0 else 0.05 * kp
        return ("R3", "超调 10–30% 且振荡 ≥3 -> Kd×1.3（零起步取 0.05Kp），Kp×0.9", kp * 0.9, ki, nkd)
    if over == 0 and rise_bad:
        return ("R4", "无超调但上升时间超判据 -> Kp×1.4", kp * 1.4, ki, kd)
    if m["ss_err"] > tg["sserr"]:
        nki = ki * 1.5 if ki > 0 else 0.1 * kp
        return ("R5", "稳态误差超判据 -> Ki×1.5（零起步取 0.1Kp）", kp, nki, kd)
    if settle_bad:
        nkd = kd * 1.2 if kd > 0 else 0.05 * kp
        return ("R6", "整定时间超判据、其余达标 -> Kd×1.2（零起步取 0.05Kp）", kp, ki, nkd)
    all_ok = (not rise_bad) and over <= tg["overshoot"] and m["ss_err"] <= tg["sserr"] and not settle_bad
    if all_ok:
        return ("R7", "全指标达标 -> 参数不动，再测一轮验证（收敛=连续两轮达标）", kp, ki, kd)
    return ("R0", "有指标未达标但 R1–R6 均不命中（如轻微超调+上升慢）——规则表未覆盖，"
                  "人工决策，不硬套倍率", kp, ki, kd)

def main():
    ap = argparse.ArgumentParser(description="PID 参数建议（规则表见 pid-autotune.md）")
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--type", choices=["speed", "position", "attitude", "temp"])
    for f in ("k", "tau", "umax", "emax", "kpc", "tc", "l"):
        ap.add_argument(f"--{f}", type=float)
    ap.add_argument("--metrics", help="pid_analyze 输出的 metrics.json")
    ap.add_argument("--params", help='当前参数 "kp ki kd"')
    ap.add_argument("--targets", help='判据: "rise=0.5,overshoot=10,settle=1.0,sserr=5"')
    ap.add_argument("--log", help="调参日志.md（供停机检查）")
    a = ap.parse_args()

    if a.init:
        if not a.type:
            sys.exit("--init 需要 --type speed|position|attitude|temp")
        kp, ki, kd, why = init_mode(a)
        print(f"初值（{why}）:\n  下发命令: P {kp:.4g} {ki:.4g} {kd:.4g}")
        return

    if not (a.metrics and a.params and a.targets):
        sys.exit("迭代模式需要 --metrics --params --targets（或用 --init 出初值）")
    with open(a.metrics, encoding="utf-8") as f:
        m = json.load(f)
    kp, ki, kd = (float(x) for x in a.params.split())
    tg = parse_targets(a.targets)

    if a.log and stagnated(parse_log_history(a.log)):
        print("停机建议: 连续 4 轮没有任何指标优于历史最好值——自动建议已失效，"
              "转手动整定（见 pid-autotune.md 适用边界）。")
        return

    rule, why, nkp, nki, nkd = apply_rules(m, tg, kp, ki, kd)
    print(f"[{rule}] {why}")
    print(f"  当前: P {kp:.4g} {ki:.4g} {kd:.4g}")
    print(f"  建议: P {nkp:.4g} {nki:.4g} {nkd:.4g}")
    if rule == "R1":
        print("  【警告】先急停并人工检查，未确认前不得下发新参数。")
    elif rule != "R7":
        print("  由开发者确认后下发（每轮只改一个环）。")

if __name__ == "__main__":
    main()

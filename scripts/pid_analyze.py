#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""电赛 PID 调参工具·阶跃响应分析（指标定义见本文件 docstring，与 pid-autotune.md 一致）

依赖: 仅标准库；--plot 需 pip install matplotlib

用法: python pid_analyze.py capture_001.csv [--json out.json] [--plot]
输出五指标 + 发散标志；默认同时写 <csv>.metrics.json 供 pid_suggest.py 读取。

指标定义（Δ = 目标值 - 阶跃前基线，基线 = 阶跃前 200ms 内 pv 中位数）:
  rise_time_s   上升时间: pv 从 10%Δ 到 90%Δ 的耗时
  overshoot_pct 超调%: max(越过目标的幅度)/|Δ| ×100，未越过为 0
  settle_time_s 整定时间: 最后一次离开 ±5%|Δ| 带的时刻 - 阶跃时刻；采集窗内未进带则为 null
  ss_err        稳态误差: |采集末段 20% 数据的 pv 均值 − 目标|
  osc_count     振荡次数: 首次到达目标后 (pv−目标) 的符号翻转次数 // 2
  diverging     发散: 超调 >200%，或阶跃后按 0.5s 分窗的误差 RMS 连续 3 窗递增
"""
import argparse
import csv
import json
import statistics
import sys

def load(path):
    with open(path, encoding="utf-8") as f:
        r = csv.reader(f)
        header = next(r)
        rows = [[float(x) for x in row] for row in r if len(row) == 4]
    if len(rows) < 10:
        sys.exit(f"数据太少（{len(rows)} 行），无法分析。")
    return rows

def find_step(rows):
    """最后一次 setpoint 变化的下标；没有变化返回 None。"""
    idx = None
    for i in range(1, len(rows)):
        if rows[i][1] != rows[i - 1][1]:
            idx = i
    return idx

def analyze(rows):
    i0 = find_step(rows)
    if i0 is None:
        sys.exit("数据里 setpoint 没有变化——请用 pid_capture.py 的 --step 采集一次阶跃响应。")
    t = [r[0] / 1000.0 for r in rows]  # s
    pv = [r[2] for r in rows]
    target = rows[i0][1]
    t_step = t[i0]

    pre = [pv[i] for i in range(i0) if t[i] >= t_step - 0.2] or [pv[max(0, i0 - 1)]]
    base = statistics.median(pre)
    delta = target - base
    if abs(delta) < 1e-9:
        sys.exit("阶跃幅度为 0（目标值 == 基线），无法分析。")

    post_t = t[i0:]
    post_pv = pv[i0:]
    frac = [(v - base) / delta for v in post_pv]  # 归一化响应，1.0=到达目标

    def first_time(threshold):
        for tt, fr in zip(post_t, frac):
            if fr >= threshold:
                return tt
        return None

    t10, t90 = first_time(0.10), first_time(0.90)
    rise = (t90 - t10) if (t10 is not None and t90 is not None) else None

    over_frac = max(frac) - 1.0
    overshoot = max(0.0, over_frac * 100.0)

    band = 0.05
    settle = None
    outside = [abs(fr - 1.0) > band for fr in frac]
    if not outside[-1]:
        last_out = None
        for i, o in enumerate(outside):
            if o:
                last_out = i
        settle = 0.0 if last_out is None else post_t[min(last_out + 1, len(post_t) - 1)] - t_step

    tail = post_pv[int(len(post_pv) * 0.8):]
    ss_err = abs(statistics.fmean(tail) - target)

    reach = next((i for i, fr in enumerate(frac) if fr >= 1.0), None)
    osc = 0
    if reach is not None:
        signs = [1 if fr > 1.0 else -1 for fr in frac[reach:] if abs(fr - 1.0) > 0.01]
        flips = sum(1 for a, b in zip(signs, signs[1:]) if a != b)
        osc = flips // 2

    diverging = over_frac > 2.0
    if not diverging:
        win, rms = 0.5, []
        w_start, err2, n = t_step, 0.0, 0
        for tt, fr in zip(post_t, frac):
            if tt - w_start >= win and n:
                rms.append((err2 / n) ** 0.5)
                w_start, err2, n = tt, 0.0, 0
            err2 += (fr - 1.0) ** 2
            n += 1
        inc = 0
        for a, b in zip(rms, rms[1:]):
            inc = inc + 1 if b > a else 0
            if inc >= 3:
                diverging = True
                break

    return {
        "target": target, "baseline": base, "t_step_s": t_step,
        "rise_time_s": rise, "overshoot_pct": round(overshoot, 2),
        "settle_time_s": settle, "ss_err": round(ss_err, 4),
        "osc_count": osc, "diverging": diverging,
        "capture_window_s": round(post_t[-1] - t_step, 2),
    }

def main():
    ap = argparse.ArgumentParser(description="PID 阶跃响应五指标分析")
    ap.add_argument("csv_path")
    ap.add_argument("--json", help="指标 json 输出路径（默认 <csv>.metrics.json）")
    ap.add_argument("--plot", action="store_true", help="显示响应曲线（需 matplotlib）")
    args = ap.parse_args()

    rows = load(args.csv_path)
    m = analyze(rows)

    # 先落盘再打印——控制台编码问题不应影响数据产出
    out = args.json or (args.csv_path + ".metrics.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=1)

    def fmt(v, unit=""):
        return "未达（超采集窗）" if v is None else f"{v:.3f}{unit}" if isinstance(v, float) else f"{v}{unit}"

    print(f"阶跃: {m['baseline']:.1f} -> {m['target']:.1f} （t={m['t_step_s']:.2f}s，窗 {m['capture_window_s']}s）")
    print(f"  上升时间: {fmt(m['rise_time_s'], 's')}")
    print(f"  超调:     {m['overshoot_pct']}%")
    print(f"  整定时间: {fmt(m['settle_time_s'], 's')}  (±5% 带)")
    print(f"  稳态误差: {m['ss_err']}")
    print(f"  振荡次数: {m['osc_count']}")
    if m["diverging"]:
        print("  【警告】发散！立即急停: python pid_capture.py --port <口> --estop（对应规则 R1）")
    print(f"指标已写入 {out}")

    if args.plot:
        import matplotlib.pyplot as plt
        t = [r[0] / 1000.0 for r in rows]
        plt.plot(t, [r[2] for r in rows], label="pv")
        plt.plot(t, [r[1] for r in rows], "--", label="setpoint")
        plt.plot(t, [r[3] for r in rows], ":", label="u")
        plt.xlabel("t/s"); plt.legend(); plt.title(args.csv_path)
        plt.show()

if __name__ == "__main__":
    main()

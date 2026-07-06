#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""电赛场地调参·日志事件定位与抽帧命令生成（用法见 references/track-tuning.md）

依赖: 仅标准库；抽帧需系统装有 ffmpeg

用法:
  python track_events.py run01.csv --err-limit 300 --video-t0 3.2 [--video run01.mp4] [--out events.md]

输入 csv 为 pid_capture.py --format track 的产物（列: ms,line_err,u_steer,spd_l,spd_r,state）。
事件判据（与 track-tuning.md 判读表一致）:
  overerr  |line_err| > err-limit 持续 ≥0.2s
  lost     state==1 持续 ≥0.1s
  osc      滑动 1s 窗内 line_err 符号翻转 ≥6 次且平均|err| > 0.3×err-limit
视频时刻 = 日志秒 + video-t0（video-t0 = LED 双闪第一闪在视频里的秒数）。
"""
import argparse
import csv
import sys

def load(path):
    with open(path, encoding="utf-8") as f:
        r = csv.reader(f)
        if next(r, None) is None:
            sys.exit(f"{path} 是空文件。确认采集是否成功。")
        rows = []
        for row in r:
            if len(row) != 6:
                continue
            try:
                rows.append([float(x) for x in row])
            except ValueError:
                continue
    if len(rows) < 20:
        sys.exit(f"数据太少（{len(rows)} 行）。确认用了 pid_capture.py --format track。")
    # ms 归零兜底：固件若用开机 millis()，不归零会让视频对时整体错位
    t0 = rows[0][0]
    for row in rows:
        row[0] -= t0
    return rows

def spans(flags, t, min_dur):
    """把布尔序列合并成时间段 [(t0,t1), ...]，短于 min_dur 的丢弃。"""
    out, start = [], None
    for i, f in enumerate(flags):
        if f and start is None:
            start = t[i]
        elif not f and start is not None:
            if t[i] - start >= min_dur:
                out.append((start, t[i]))
            start = None
    if start is not None and t[-1] - start >= min_dur:
        out.append((start, t[-1]))
    return out

def detect(rows, limit):
    t = [r[0] / 1000.0 for r in rows]
    err = [r[1] for r in rows]
    state = [int(r[5]) for r in rows]
    events = []

    for t0, t1 in spans([abs(e) > limit for e in err], t, 0.2):
        peak = max(abs(r[1]) for r in rows if t0 <= r[0] / 1000.0 <= t1)
        events.append(("overerr", t0, t1, f"峰值|err|={peak:.0f}"))
    for t0, t1 in spans([s == 1 for s in state], t, 0.1):
        events.append(("lost", t0, t1, "丢线"))

    # 振荡：滑动 1s 窗
    osc_flags = [False] * len(rows)
    j = 0
    for i in range(len(rows)):
        while t[i] - t[j] > 1.0:
            j += 1
        seg = err[j:i + 1]
        if len(seg) < 10:
            continue
        signs = [1 if e > 0 else -1 for e in seg if abs(e) > limit * 0.05]
        flips = sum(1 for a, b in zip(signs, signs[1:]) if a != b)
        mean_abs = sum(abs(e) for e in seg) / len(seg)
        if flips >= 6 and mean_abs > 0.3 * limit:
            osc_flags[i] = True
    for t0, t1 in spans(osc_flags, t, 0.3):
        events.append(("osc", max(0.0, t0 - 1.0), t1, "持续振荡"))

    events.sort(key=lambda e: e[1])
    return events

def main():
    ap = argparse.ArgumentParser(description="循迹日志事件定位")
    ap.add_argument("csv_path")
    ap.add_argument("--err-limit", type=float, required=True, help="大误差阈值（与判读表同单位）")
    ap.add_argument("--video-t0", type=float, default=None, help="LED 双闪第一闪在视频中的秒数")
    ap.add_argument("--video", default="run.mp4", help="视频文件名（用于生成 ffmpeg 命令）")
    ap.add_argument("--out", help="事件表另存为 markdown")
    ap.add_argument("--max-events", type=int, default=20)
    args = ap.parse_args()

    rows = load(args.csv_path)
    events = detect(rows, args.err_limit)
    if len(events) > args.max_events:
        print(f"（事件 {len(events)} 个，只列前 {args.max_events} 个；跑一圈就这么多事件，通常先修最严重的一类）")
        events = events[:args.max_events]

    lines = ["| # | 类型 | 日志(s) | 视频(s) | 说明 |", "|---|---|---|---|---|"]
    cmds = []
    for i, (typ, t0, t1, note) in enumerate(events, 1):
        if args.video_t0 is not None:
            v0, v1 = t0 + args.video_t0, t1 + args.video_t0
            vcol = f"{v0:.1f}–{v1:.1f}"
            cmds.append(f'ffmpeg -ss {max(0, v0 - 0.5):.1f} -i "{args.video}" '
                        f"-t {min(t1 - t0 + 1.0, 4.0):.1f} -vf fps=5 ev{i:02d}_%02d.jpg")
        else:
            vcol = "（缺 --video-t0）"
        lines.append(f"| {i} | {typ} | {t0:.1f}–{t1:.1f} | {vcol} | {note} |")

    print("\n".join(lines))
    if not events:
        print("没有检出事件：要么这圈跑得很干净，要么 --err-limit 设得太大。")
    if cmds:
        print("\n抽帧命令（逐条执行，把生成的 jpg 连同上面事件表交给模型判读）:")
        print("\n".join(cmds))
        if args.video == "run.mp4":
            print('（--video 未指定，命令里的 "run.mp4" 请替换成实际视频文件名）')
    elif events and args.video_t0 is None:
        print("\n提示: 传入 --video-t0 <双闪秒数> 才能生成抽帧命令。")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"\n事件表已写入 {args.out}")

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""电赛 PID 调参工具·遥测采集（协议见 references/pid-autotune.md）

依赖: pip install pyserial

用法示例:
  实机:  python pid_capture.py --port COM5 --out capture_001.csv --seconds 5
  含下发: python pid_capture.py --port COM5 --params "1.2 0.4 0" --step 500 \
            --out capture_001.csv --seconds 5
  仿真:  python pid_capture.py --port socket://127.0.0.1:5556 ...（配合 pid_sim.py --serve）
  急停:  python pid_capture.py --port COM5 --estop

执行顺序（对应 pid-autotune.md 调参循环第 2-3 步，--params/--step 即"人下发"，
运行本命令前开发者已确认参数）: P 设参 -> T 1 开遥测 -> 采 0.3s 基线 -> S 阶跃 -> 采集。
"""
import argparse
import csv
import sys
import time

def open_port(url: str, baud: int):
    try:
        import serial  # noqa: F401
        from serial import serial_for_url
    except ImportError:
        sys.exit("缺少 pyserial，请先执行: pip install pyserial")
    try:
        return serial_for_url(url, baudrate=baud, timeout=1)
    except Exception as e:
        sys.exit(f"打开端口失败 {url}: {e}")

def send(ser, text: str):
    ser.write((text + "\n").encode("ascii"))
    ser.flush()

FORMATS = {
    # 名称: (帧前缀或 None, 数据字段数, csv 表头)
    "step": (None, 4, ["ms", "setpoint", "pv", "u"]),
    "track": ("$L", 6, ["ms", "line_err", "u_steer", "spd_l", "spd_r", "state"]),
}

def parse_line(raw: bytes, fmt: str):
    """按格式解析一行遥测；解析失败返回 None（按丢帧处理）。"""
    prefix, nfields, _ = FORMATS[fmt]
    try:
        parts = raw.decode("ascii", errors="strict").strip().split(",")
        if prefix is not None:
            if parts[0] != prefix:
                return None
            parts = parts[1:]
        if len(parts) != nfields:
            return None
        return [float(x) for x in parts]
    except (UnicodeDecodeError, ValueError):
        return None

def main():
    ap = argparse.ArgumentParser(description="PID 遥测采集")
    ap.add_argument("--port", required=True, help="COMx 或 pyserial URL（如 socket://127.0.0.1:5556）")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--out", help="输出 csv 路径（--estop 时可省）")
    ap.add_argument("--seconds", type=float, default=5.0, help="阶跃后采集时长")
    ap.add_argument("--params", help='先下发 PID 参数，如 "1.2 0.4 0"')
    ap.add_argument("--step", type=float, help="随后触发阶跃的 setpoint 值")
    ap.add_argument("--baseline", type=float, default=0.3, help="阶跃前基线采集时长(s)")
    ap.add_argument("--format", choices=list(FORMATS), default="step",
                    help="step=台架阶跃(ms,setpoint,pv,u)；track=循迹 $L 帧（见 track-tuning.md）")
    ap.add_argument("--estop", action="store_true", help="只发送急停命令 E 后退出")
    args = ap.parse_args()

    ser = open_port(args.port, args.baud)

    if args.estop:
        send(ser, "E")
        print("已发送急停命令 E（固件输出清零并锁定，需重新上电解除）。")
        return

    if not args.out:
        sys.exit("需要 --out 指定输出 csv 路径")
    if args.params:
        kp, ki, kd = (float(x) for x in args.params.split())
        send(ser, f"P {kp} {ki} {kd}")
        print(f"已下发参数: P {kp} {ki} {kd}")
        time.sleep(0.1)

    rows, bad = [], 0
    try:
        ser.reset_input_buffer()
        send(ser, "T 1")
        t0 = time.monotonic()
        step_sent = args.step is None  # 不阶跃（如 track 模式）则直接采满 seconds
        deadline = t0 + (args.seconds if step_sent else args.baseline + args.seconds)
        while time.monotonic() < deadline:
            if not step_sent and time.monotonic() - t0 >= args.baseline:
                send(ser, f"S {args.step}")
                print(f"已触发阶跃: S {args.step}")
                step_sent = True
                deadline = time.monotonic() + args.seconds
            line = ser.readline()
            if not line:
                continue
            rec = parse_line(line, args.format)
            if rec is None:
                bad += 1
            else:
                rows.append(rec)
    except KeyboardInterrupt:
        print("\n采集被中断。注意：系统仍在运行；需要停机请执行 --estop。")
    finally:
        try:
            send(ser, "T 0")
        except Exception:
            pass
        ser.close()

    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(FORMATS[args.format][2])
        w.writerows(rows)

    dur = (rows[-1][0] - rows[0][0]) / 1000.0 if len(rows) > 1 else 0.0
    rate = len(rows) / dur if dur > 0 else 0.0
    print(f"写入 {args.out}: {len(rows)} 行（丢弃坏帧 {bad}），有效时长 {dur:.2f}s，速率 {rate:.0f}Hz")
    if not rows:
        print("警告: 没有收到任何遥测。检查: 波特率 / 接线 / 固件是否实现 T 命令。")
    elif rate < 30:
        print("警告: 遥测速率 <30Hz，pid_analyze 的指标可信度会下降（协议要求 ≥50Hz）。")

if __name__ == "__main__":
    main()

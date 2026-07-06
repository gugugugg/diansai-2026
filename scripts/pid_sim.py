#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""电赛 PID 调参工具·虚拟被控对象（无实机时验证工具链；仿真收敛≠实机收敛）

依赖: 仅标准库（客户端侧 pid_capture 连接时用 pyserial 的 socket:// URL）

起服务:  python pid_sim.py --serve [--tcp-port 5556] [--plant first|second] \
             [--k 2.0] [--tau 0.5] [--wn 6.0] [--zeta 0.3] [--noise 0.0]
另开终端: python pid_capture.py --port socket://127.0.0.1:5556 \
             --params "0.5 1.0 0" --step 500 --seconds 4 --out sim.csv

实现协议: P/S/T/E 命令 + 100Hz 遥测 "ms,setpoint,pv,u"。
固件侧约定同 pid-autotune.md: 并联型 PID、Ki 单位 1/s、Kd 单位 s、输出限幅 ±1000（内置）。
被控对象: first  一阶 dpv/dt = (K·u - pv)/tau   （电机速度类）
          second 二阶 pv'' = wn^2(K·u - pv) - 2·zeta·wn·pv'（位置/云台类）
"""
import argparse
import random
import socket
import threading
import time

U_LIMIT = 1000.0
DT = 0.01  # 100Hz

class Sim:
    def __init__(self, a):
        self.kp = self.ki = self.kd = 0.0
        self.sp = 0.0
        self.pv = 0.0
        self.dpv = 0.0
        self.integ = 0.0
        self.prev_err = 0.0
        self.telemetry = False
        self.estop = False
        self.epoch = time.monotonic()
        self.a = a
        self.lock = threading.Lock()

    def command(self, line: str):
        parts = line.strip().split()
        if not parts:
            return
        with self.lock:
            try:
                if parts[0] == "P" and len(parts) == 4 and not self.estop:
                    # 换参不清积分（与真实固件一致，避免每轮人为扰动）
                    self.kp, self.ki, self.kd = map(float, parts[1:])
                elif parts[0] == "S" and len(parts) == 2 and not self.estop:
                    self.sp = float(parts[1])
                elif parts[0] == "T" and len(parts) == 2:
                    self.telemetry = parts[1] == "1"
                    if self.telemetry:
                        self.epoch = time.monotonic()  # ms 自 T 1 起从 0 计（协议约定）
                elif parts[0] == "E":
                    self.estop = True
                    print("[sim] 急停：输出锁 0（重启进程解除）")
            except ValueError:
                pass  # 坏命令按丢弃处理

    def step(self):
        with self.lock:
            err = self.sp - self.pv
            self.integ += err * DT
            self.integ = max(-U_LIMIT, min(U_LIMIT, self.integ))  # 抗积分饱和
            d = (err - self.prev_err) / DT
            self.prev_err = err
            u = self.kp * err + self.ki * self.integ + self.kd * d
            u = max(-U_LIMIT, min(U_LIMIT, u))
            if self.estop:
                u = 0.0
            a = self.a
            if a.plant == "first":
                self.pv += DT * (a.k * u - self.pv) / a.tau
            else:
                acc = a.wn ** 2 * (a.k * u - self.pv) - 2 * a.zeta * a.wn * self.dpv
                self.dpv += acc * DT
                self.pv += self.dpv * DT
            pv_out = self.pv + (random.gauss(0, a.noise) if a.noise > 0 else 0.0)
            return self.telemetry, pv_out, u, self.sp

def serve(a):
    sim = Sim(a)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", a.tcp_port))
    srv.listen(1)
    print(f"[sim] {a.plant} 对象已就绪，等待连接 socket://127.0.0.1:{a.tcp_port}")
    while True:
        conn, addr = srv.accept()
        print(f"[sim] 客户端已连接 {addr}")
        conn.settimeout(0.0)

        def reader():
            buf = b""
            while True:
                try:
                    data = conn.recv(4096)
                    if not data:
                        return
                    buf += data
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        sim.command(line.decode("ascii", errors="ignore"))
                except BlockingIOError:
                    time.sleep(0.005)
                except OSError:
                    return

        th = threading.Thread(target=reader, daemon=True)
        th.start()
        t0 = time.monotonic()
        n = 0
        try:
            while th.is_alive():
                tel, pv, u, sp = sim.step()
                n += 1
                if tel:
                    ms = int((time.monotonic() - sim.epoch) * 1000)
                    conn.sendall(f"{ms},{sp:.3f},{pv:.3f},{u:.3f}\n".encode("ascii"))
                # 实时步调：按 DT 推进
                next_t = t0 + n * DT
                delay = next_t - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
        except OSError:
            pass
        finally:
            conn.close()
            print("[sim] 客户端断开，等待下一个连接（对象状态保留）")

def main():
    ap = argparse.ArgumentParser(description="PID 虚拟被控对象")
    ap.add_argument("--serve", action="store_true", required=True)
    ap.add_argument("--tcp-port", type=int, default=5556)
    ap.add_argument("--plant", choices=["first", "second"], default="first")
    ap.add_argument("--k", type=float, default=2.0, help="稳态增益（pv/u）")
    ap.add_argument("--tau", type=float, default=0.5, help="一阶时间常数 s")
    ap.add_argument("--wn", type=float, default=6.0, help="二阶自然频率 rad/s")
    ap.add_argument("--zeta", type=float, default=0.3, help="二阶阻尼比")
    ap.add_argument("--noise", type=float, default=0.0, help="pv 高斯噪声 σ")
    serve(ap.parse_args())

if __name__ == "__main__":
    main()

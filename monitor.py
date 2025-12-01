#!/usr/bin/env python3
"""
Ghost Layers — Master Stack without WiFi (700x500)
- Backend:
    - ARP: arp -a (Windows) or ip neigh / arp -n (Linux)
    - Interfaces: psutil.net_if_addrs() + net_if_stats()
    - Traffic: psutil.net_io_counters()
    - System stats: psutil
- UI: Tkinter (scalable grid), Matplotlib canvas, event log
- Background workers run in threads; UI updates via .after()
"""

import platform
import subprocess
import threading
import time
import queue
import psutil
import tkinter as tk
from tkinter import ttk, scrolledtext
from datetime import datetime

# Matplotlib imports
try:
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
except Exception as e:
    raise RuntimeError("matplotlib is required. Install with: pip install matplotlib") from e

# -------------------- CONFIG & THEME --------------------
WINDOW_W = 700
WINDOW_H = 500
BG = "#000000"
FG = "#00FF66"
ACCENT = "#00AA33"
FONT = ("Consolas", 10)

REFRESH_INTERVAL = 3
TRAFFIC_INTERVAL = 1
GRAPH_HISTORY = 120
MAX_LOG_LINES = 1200

# -------------------- UTILITIES -------------------------
def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def run_cmd(cmd_list, shell=False, text=True):
    try:
        out = subprocess.check_output(cmd_list, shell=shell, stderr=subprocess.DEVNULL, text=text)
        return out
    except Exception:
        return ""

# -------------------- SCANNERS --------------------------
class Scanners:
    def __init__(self):
        self.os = platform.system().lower()

    # ARP / local devices
    def arp_table(self):
        res = []
        if "windows" in self.os:
            text = run_cmd(["arp", "-a"])
            for line in text.splitlines():
                line = line.strip()
                if not line or not line[0].isdigit():
                    continue
                parts = line.split()
                if len(parts) >= 2:
                    ip = parts[0]
                    mac = parts[1].replace('-', ':')
                    res.append({'ip': ip, 'mac': mac})
            return res
        else:
            text = run_cmd(["ip", "-br", "neigh"])
            if text:
                for line in text.splitlines():
                    parts = line.split()
                    if len(parts) >= 5:
                        ip = parts[0]
                        mac = parts[4]
                        res.append({'ip': ip, 'mac': mac})
                if res:
                    return res
            text = run_cmd(["arp", "-n"])
            for line in text.splitlines():
                line = line.strip()
                if not line or not line[0].isdigit():
                    continue
                parts = line.split()
                if len(parts) >= 3:
                    ip = parts[0]
                    mac = parts[2]
                    res.append({'ip': ip, 'mac': mac})
            return res

    # Interfaces
    def interfaces(self):
        out = []
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()
        for name, addr_list in addrs.items():
            entry = {'name': name, 'mac': '', 'ips': [], 'speed': 0, 'isup': False}
            for a in addr_list:
                fam = getattr(a.family, "name", str(a.family))
                if fam in ('AF_LINK', 'AF_PACKET') or 'link' in fam.lower():
                    entry['mac'] = a.address
                else:
                    entry['ips'].append(a.address)
            s = stats.get(name)
            if s:
                entry['speed'] = s.speed or 0
                entry['isup'] = s.isup
            out.append(entry)
        return out

# -------------------- APP / UI ---------------------------
class GhostLayersApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("---[GHOST LAYERS — Ghost Monitor]--- coded by sacred G")
        self.geometry(f"{WINDOW_W}x{WINDOW_H}+50+50")
        self.minsize(480, 400)
        self.configure(bg=BG)

        # backend & state
        self.scanners = Scanners()
        self.event_q = queue.Queue()
        self.latest_arp = []
        self.latest_if = []
        self.latest_stats = {}
        self.traffic_history = {'times': [], 'sent': [], 'recv': []}
        self.last_net = psutil.net_io_counters()
        self.log_lines = []

        # style
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=FG, font=FONT)
        style.configure("TLabelframe", background=BG, foreground=FG)
        style.configure("TLabelframe.Label", background=BG, foreground=FG, font=FONT)

        # build UI
        self._build_ui()

        # start background workers
        self._start_workers()

        # start UI update loop
        self._ui_update_loop()

    def _build_ui(self):
        header = ttk.Label(self, text="GHOST LAYERS", font=("Consolas", 18, "bold"))
        header.pack(pady=6)

        main = ttk.Frame(self)
        main.pack(fill="both", expand=True, padx=8, pady=6)
        main.rowconfigure(0, weight=1)
        main.rowconfigure(1, weight=2)
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=1)

        # Top left: ARP
        af = ttk.LabelFrame(main, text=" Local Devices (ARP) ")
        af.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        af.rowconfigure(0, weight=1)
        af.columnconfigure(0, weight=1)
        self.arp_list = tk.Listbox(af, bg=BG, fg=FG, bd=0, highlightthickness=0, selectbackground=ACCENT)
        self.arp_list.pack(fill="both", expand=True, padx=4, pady=4)

        # Top right: Interfaces
        inf = ttk.LabelFrame(main, text=" Network Interfaces ")
        inf.grid(row=0, column=1, sticky="nsew", padx=6, pady=6)
        inf.rowconfigure(0, weight=1)
        inf.columnconfigure(0, weight=1)
        self.if_list = tk.Listbox(inf, bg=BG, fg=FG, bd=0, highlightthickness=0, selectbackground=ACCENT)
        self.if_list.pack(fill="both", expand=True, padx=4, pady=4)

        # Bottom left: Traffic Graph
        graph_frame = ttk.LabelFrame(main, text=f" Traffic (last {GRAPH_HISTORY} samples) ")
        graph_frame.grid(row=1, column=0, sticky="nsew", padx=6, pady=6)
        graph_frame.rowconfigure(0, weight=1)
        graph_frame.columnconfigure(0, weight=1)
        fig = Figure(figsize=(5,3), dpi=100)
        ax = fig.add_subplot(111)
        fig.patch.set_facecolor(BG)
        ax.set_facecolor(BG)
        ax.tick_params(colors=FG)
        for spine in ax.spines.values():
            spine.set_color(FG)
        ax.set_ylabel("bytes / sec", color=FG)
        ax.set_xlabel("samples", color=FG)
        self.ax = ax
        self.fig = fig
        self.line_sent, = ax.plot([], [], linewidth=1.5, label="sent")
        self.line_recv, = ax.plot([], [], linewidth=1.5, label="recv")
        ax.legend(facecolor=BG, framealpha=0.2)
        self.canvas = FigureCanvasTkAgg(fig, master=graph_frame)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

        # Bottom right: Event log + Stats
        right_panel = ttk.Frame(main)
        right_panel.grid(row=1, column=1, sticky="nsew", padx=6, pady=6)
        right_panel.rowconfigure(0, weight=3)
        right_panel.rowconfigure(1, weight=0)
        right_panel.columnconfigure(0, weight=1)

        log_frame = ttk.LabelFrame(right_panel, text=" Event Log ")
        log_frame.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        self.log_box = scrolledtext.ScrolledText(log_frame, bg=BG, fg=FG, font=FONT, bd=0, insertbackground=FG)
        self.log_box.pack(fill="both", expand=True, padx=4, pady=4)
        self.log_box.config(state="disabled")

        stats_frame = ttk.LabelFrame(right_panel, text=" System Stats ")
        stats_frame.grid(row=1, column=0, sticky="ew", padx=4, pady=4)
        self.stats_label = ttk.Label(stats_frame, text="CPU: --   RAM: --   DISK: --   UPTIME: --", background=BG, foreground=FG, font=FONT)
        self.stats_label.pack(anchor="w", padx=6, pady=6)

    # ---------------- Workers ----------------
    def _start_workers(self):
        threading.Thread(target=self._arp_worker, daemon=True).start()
        threading.Thread(target=self._if_worker, daemon=True).start()
        threading.Thread(target=self._traffic_worker, daemon=True).start()
        threading.Thread(target=self._stats_worker, daemon=True).start()

    def _arp_worker(self):
        prev = set()
        while True:
            try:
                arp = self.scanners.arp_table()
                keys = set(a.get('mac','') for a in arp if a.get('mac'))
                added = keys - prev
                removed = prev - keys
                for m in added:
                    ip = next((x['ip'] for x in arp if x.get('mac')==m), '')
                    self.event_q.put(f"[+] New device: {ip} ({m})")
                for m in removed:
                    self.event_q.put(f"[-] Device left: {m}")
                prev = keys
                self.latest_arp = arp
            except Exception:
                self.event_q.put("[!] ARP scan error")
            time.sleep(REFRESH_INTERVAL)

    def _if_worker(self):
        while True:
            try:
                self.latest_if = self.scanners.interfaces()
            except Exception:
                self.event_q.put("[!] Interface scan error")
            time.sleep(REFRESH_INTERVAL * 2)

    def _traffic_worker(self):
        last = psutil.net_io_counters()
        while True:
            try:
                time.sleep(TRAFFIC_INTERVAL)
                cur = psutil.net_io_counters()
                sent = cur.bytes_sent - last.bytes_sent
                recv = cur.bytes_recv - last.bytes_recv
                last = cur
                tlist = self.traffic_history['times']
                slist = self.traffic_history['sent']
                rlist = self.traffic_history['recv']
                tlist.append(time.time())
                slist.append(sent)
                rlist.append(recv)
                if len(tlist) > GRAPH_HISTORY:
                    excess = len(tlist) - GRAPH_HISTORY
                    self.traffic_history['times'] = tlist[excess:]
                    self.traffic_history['sent'] = slist[excess:]
                    self.traffic_history['recv'] = rlist[excess:]
            except Exception:
                self.event_q.put("[!] Traffic worker error")

    def _stats_worker(self):
        while True:
            try:
                cpu = psutil.cpu_percent(interval=None)
                mem = psutil.virtual_memory().percent
                try:
                    disk = psutil.disk_usage('/').percent
                except Exception:
                    try:
                        disk = psutil.disk_usage('C:/').percent
                    except Exception:
                        disk = 0
                uptime = int(time.time() - psutil.boot_time()) if hasattr(psutil, 'boot_time') else 0
                self.latest_stats = {'cpu': cpu, 'mem': mem, 'disk': disk, 'uptime': uptime}
            except Exception:
                self.event_q.put("[!] Stats worker error")
            time.sleep(REFRESH_INTERVAL)

    # --------------- UI Update Loop ----------------
    def _ui_update_loop(self):
        while not self.event_q.empty():
            try:
                msg = self.event_q.get_nowait()
            except Exception:
                break
            self._log(msg)

        # update arp
        try:
            self.arp_list.delete(0, tk.END)
            for a in getattr(self, 'latest_arp', []):
                self.arp_list.insert(tk.END, f"{a.get('ip','')}    {a.get('mac','')}")
        except Exception:
            pass

        # update interfaces
        try:
            self.if_list.delete(0, tk.END)
            for i in getattr(self, 'latest_if', []):
                ips = ",".join(i.get('ips') or [])
                mac = i.get('mac') or ""
                up = "up" if i.get('isup') else "down"
                speed = f"{i.get('speed')}" if i.get('speed') else ""
                self.if_list.insert(tk.END, f"{i.get('name')}  {mac}  {ips}  {speed} {up}")
        except Exception:
            pass

        # update stats
        try:
            s = getattr(self, 'latest_stats', {})
            if s:
                upt = self._format_uptime(s.get('uptime', 0))
                self.stats_label.config(text=f"CPU: {s.get('cpu',0)}%   RAM: {s.get('mem',0)}%   DISK: {s.get('disk',0)}%   UPTIME: {upt}")
        except Exception:
            pass

        # update graph
        try:
            times = self.traffic_history['times']
            sent = self.traffic_history['sent']
            recv = self.traffic_history['recv']
            if times:
                x = list(range(len(times)))
                self.line_sent.set_data(x, sent)
                self.line_recv.set_data(x, recv)
                self.ax.relim()
                self.ax.autoscale_view()
                try:
                    self.canvas.draw_idle()
                except Exception:
                    self.canvas.draw()
        except Exception:
            pass

        self.after(1000, self._ui_update_loop)

    # --------------- Logging -------------------------
    def _log(self, msg):
        ts = now_str()
        line = f"[{ts}] {msg}"
        self.log_lines.append(line)
        if len(self.log_lines) > MAX_LOG_LINES:
            self.log_lines = self.log_lines[-MAX_LOG_LINES:]
        try:
            self.log_box.config(state="normal")
            self.log_box.delete("1.0", tk.END)
            self.log_box.insert(tk.END, "\n".join(self.log_lines) + "\n")
            self.log_box.see(tk.END)
            self.log_box.config(state="disabled")
        except Exception:
            pass

    def _format_uptime(self, secs):
        try:
            m, s = divmod(int(secs), 60)
            h, m = divmod(m, 60)
            d, h = divmod(h, 24)
            if d:
                return f"{d}d {h}h {m}m"
            if h:
                return f"{h}h {m}m"
            return f"{m}m {s}s"
        except Exception:
            return "--"

# -------------------- Run ------------------------------
if __name__ == "__main__":
    try:
        app = GhostLayersApp()
        app.mainloop()
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print("Fatal error:", e)
        raise

"""Read-only Linux host/container sampling. Run with host Python 3.8 or later."""
# ruff: noqa: UP017 -- the host runs Python 3.8, which has no datetime.UTC.

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path


def contents(path):
    try:
        return Path(path).read_text()
    except (OSError, PermissionError):
        return ""


def process(pid):
    value = contents(f"/proc/{pid}/stat")
    if not value:
        return None
    fields = value[value.rfind(")") + 2 :].split()
    return {
        "ticks": int(fields[11]) + int(fields[12]),
        "threads": int(fields[17]),
        "rss_bytes": int(fields[21]) * os.sysconf("SC_PAGE_SIZE"),
    }


def pressure(name):
    return contents("/proc/pressure/" + name).strip()


def tcp_counters():
    lines = contents("/proc/net/netstat").splitlines()
    result = {}
    for i in range(0, len(lines) - 1, 2):
        keys, values = lines[i].split(), lines[i + 1].split()
        for key, value in zip(keys[1:], values[1:]):
            if key in ("ListenOverflows", "ListenDrops", "TCPReqQFullDrop"):
                result[key] = int(value)
    return result


def sample(pid):
    stat = contents("/proc/stat").splitlines()
    cpu = [int(x) for x in stat[0].split()[1:9]]
    memory = {
        line.split(":")[0]: int(line.split()[1]) * 1024
        for line in contents("/proc/meminfo").splitlines()
    }
    ssh_ticks = 0
    for path in Path("/proc").glob("[0-9]*/comm"):
        if contents(path).strip() == "sshd":
            p = process(path.parent.name)
            if p:
                ssh_ticks += p["ticks"]
    return {
        "at": datetime.now(timezone.utc).isoformat(),
        "monotonic": time.monotonic(),
        "cpu_ticks": cpu,
        "api": process(pid),
        "sshd_ticks": ssh_ticks,
        "mem_available_bytes": memory.get("MemAvailable"),
        "swap_free_bytes": memory.get("SwapFree"),
        "cpu_pressure": pressure("cpu"),
        "memory_pressure": pressure("memory"),
        "io_pressure": pressure("io"),
        "loadavg": contents("/proc/loadavg").strip(),
        "api_io": contents(f"/proc/{pid}/io").strip(),
        "network": contents("/proc/net/dev").strip(),
        "tcp": tcp_counters(),
        "cpu_cgroup_stat": contents("/sys/fs/cgroup/cpu/cpu.stat").strip(),
        "vmstat": {
            k: int(v)
            for k, v in (line.split() for line in contents("/proc/vmstat").splitlines())
            if k in ("pgmajfault", "pswpin", "pswpout", "oom_kill")
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--seconds", type=float, default=100)
    parser.add_argument("--interval", type=float, default=0.5)
    args = parser.parse_args()
    previous = None
    started = time.monotonic()
    hz = os.sysconf("SC_CLK_TCK")
    while time.monotonic() - started < args.seconds:
        current = sample(args.pid)
        if previous:
            delta = [b - a for a, b in zip(previous["cpu_ticks"], current["cpu_ticks"])]
            total = sum(delta)
            elapsed = current["monotonic"] - previous["monotonic"]
            current["cpu_pct"] = {
                k: round(v * 100 / max(1, total), 3)
                for k, v in zip(
                    (
                        "user",
                        "nice",
                        "system",
                        "idle",
                        "iowait",
                        "irq",
                        "softirq",
                        "steal",
                    ),
                    delta,
                )
            }
            if current["api"] and previous["api"]:
                current["api_cpu_pct_one_core"] = (
                    (current["api"]["ticks"] - previous["api"]["ticks"])
                    / hz
                    / elapsed
                    * 100
                )
            current["sshd_cpu_pct_one_core"] = (
                (current["sshd_ticks"] - previous["sshd_ticks"]) / hz / elapsed * 100
            )
        print(json.dumps(current), flush=True)
        previous = current
        time.sleep(args.interval)


if __name__ == "__main__":
    main()

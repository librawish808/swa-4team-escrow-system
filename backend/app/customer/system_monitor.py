"""Zero-dependency host hardware telemetry and in-memory request latency tracker."""
from __future__ import annotations

import math
import os
import platform
import re
import shutil
import socket
import subprocess
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

_PROCESS_START_MONOTONIC = time.monotonic()
_CPU_SAMPLE_LOCK = threading.Lock()
_PREV_CPU_SAMPLE: tuple[int, int] | None = None


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil((p / 100.0) * len(ordered)) - 1))
    return ordered[index]


def _summarize_samples(samples: list[dict], *, include_error_rate: bool = True) -> dict:
    count = len(samples)
    if count == 0:
        summary = {
            "count": 0,
            "error_count": 0,
            "avg_ms": 0.0,
            "p50_ms": 0.0,
            "p95_ms": 0.0,
            "max_ms": 0.0,
        }
        if include_error_rate:
            summary["error_rate_pct"] = 0.0
        return summary

    durations = [item["duration_ms"] for item in samples]
    error_count = sum(1 for item in samples if item["status"] >= 500)
    summary = {
        "count": count,
        "error_count": error_count,
        "avg_ms": round(sum(durations) / count, 2),
        "p50_ms": round(_percentile(durations, 50), 2),
        "p95_ms": round(_percentile(durations, 95), 2),
        "max_ms": round(max(durations), 2),
    }
    if include_error_rate:
        summary["error_rate_pct"] = round((error_count / count) * 100.0, 2)
    return summary


class RequestMetrics:
    """Thread-safe ring buffer tracking API and transaction operation latencies."""

    def __init__(self, maxlen: int = 500) -> None:
        self._lock = threading.Lock()
        self._api_samples: deque[dict] = deque(maxlen=maxlen)
        self._tx_samples: deque[dict] = deque(maxlen=maxlen)

    def record(self, path: str, method: str, status_code: int, duration_ms: float) -> None:
        entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            "method": method,
            "path": path,
            "status": int(status_code),
            "duration_ms": round(float(duration_ms), 2),
        }
        is_tx_op = path.startswith("/api/customer/transactions") or path.startswith(
            "/api/customer/invitations"
        )
        with self._lock:
            self._api_samples.append(entry)
            if is_tx_op:
                self._tx_samples.append(entry)

    def snapshot(self) -> dict:
        with self._lock:
            api_list = list(self._api_samples)
            tx_list = list(self._tx_samples)
        return {
            "api": _summarize_samples(api_list, include_error_rate=True),
            "transactions": _summarize_samples(tx_list, include_error_rate=False),
            "recent_samples": list(reversed(api_list[-20:])),
        }


def _run_cmd(args: list[str], timeout: float = 2.0) -> str | None:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONHOME"}
    }
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _read_proc_file(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _get_uptime_seconds() -> float:
    proc_uptime = _read_proc_file("/proc/uptime")
    if proc_uptime:
        try:
            return round(float(proc_uptime.split()[0]), 1)
        except (ValueError, IndexError):
            pass

    if platform.system() == "Darwin":
        boottime = _run_cmd(["sysctl", "-n", "kern.boottime"])
        if boottime:
            match = re.search(r"sec\s*=\s*(\d+)", boottime)
            if match:
                return round(max(0.0, time.time() - int(match.group(1))), 1)

    return round(max(0.0, time.monotonic() - _PROCESS_START_MONOTONIC), 1)


def _get_load_average() -> list[float]:
    try:
        return [round(val, 2) for val in os.getloadavg()]
    except (OSError, AttributeError):
        return [0.0, 0.0, 0.0]


def _read_proc_stat_sample() -> tuple[int, int] | None:
    content = _read_proc_file("/proc/stat")
    if not content:
        return None
    for line in content.splitlines():
        if line.startswith("cpu "):
            parts = line.split()[1:]
            if len(parts) < 4:
                return None
            values = [int(p) for p in parts]
            idle = values[3] + (values[4] if len(values) > 4 else 0)
            total = sum(values)
            return total, idle
    return None


def _collect_cpu(logical_cores: int, load_average: list[float]) -> dict:
    global _PREV_CPU_SAMPLE
    system = platform.system()
    model = None
    physical_cores = None

    cpuinfo = _read_proc_file("/proc/cpuinfo")
    if cpuinfo:
        pairs: set[tuple[str, str]] = set()
        physical_id = "0"
        core_id = None
        for line in cpuinfo.splitlines():
            if not line.strip():
                if core_id is not None:
                    pairs.add((physical_id, core_id))
                physical_id = "0"
                core_id = None
                continue
            if ":" not in line:
                continue
            key, _, val = line.partition(":")
            key = key.strip().lower()
            val = val.strip()
            if model is None and key in {"model name", "hardware", "processor"} and val:
                if key == "model name" or not val.isdigit():
                    model = val
            elif key == "physical id":
                physical_id = val
            elif key == "core id":
                core_id = val
        if core_id is not None:
            pairs.add((physical_id, core_id))
        if pairs:
            physical_cores = len(pairs)

    if system == "Darwin":
        if not model:
            model = _run_cmd(["sysctl", "-n", "machdep.cpu.brand_string"])
        if physical_cores is None:
            raw_phys = _run_cmd(["sysctl", "-n", "hw.physicalcpu"])
            if raw_phys and raw_phys.isdigit():
                physical_cores = int(raw_phys)

    if not model:
        model = platform.processor() or "Unknown CPU"
    if not physical_cores or physical_cores < 1:
        physical_cores = logical_cores

    usage_pct: float | None = None
    if Path("/proc/stat").exists():
        with _CPU_SAMPLE_LOCK:
            first = _PREV_CPU_SAMPLE
            if first is None:
                first = _read_proc_stat_sample()
                if first is not None:
                    time.sleep(0.1)
            second = _read_proc_stat_sample()
            if second is not None:
                _PREV_CPU_SAMPLE = second
            if first is not None and second is not None:
                total_delta = second[0] - first[0]
                idle_delta = second[1] - first[1]
                if total_delta > 0:
                    busy = ((total_delta - idle_delta) / total_delta) * 100.0
                    usage_pct = round(max(0.0, min(100.0, busy)), 1)

    if usage_pct is None:
        estimated = (load_average[0] / max(1, logical_cores)) * 100.0
        usage_pct = round(max(0.0, min(100.0, estimated)), 1)

    return {
        "model": model,
        "logical_cores": logical_cores,
        "physical_cores": physical_cores,
        "usage_pct": usage_pct,
    }


def _collect_memory() -> dict:
    meminfo = _read_proc_file("/proc/meminfo")
    if meminfo:
        values_kb: dict[str, int] = {}
        for line in meminfo.splitlines():
            if ":" not in line:
                continue
            key, _, rest = line.partition(":")
            parts = rest.strip().split()
            if parts and parts[0].isdigit():
                values_kb[key.strip()] = int(parts[0])
        total_kb = values_kb.get("MemTotal", 0)
        if "MemAvailable" in values_kb:
            avail_kb = values_kb["MemAvailable"]
        else:
            avail_kb = (
                values_kb.get("MemFree", 0)
                + values_kb.get("Buffers", 0)
                + values_kb.get("Cached", 0)
            )
        total_bytes = total_kb * 1024
        available_bytes = min(total_bytes, avail_kb * 1024)
        used_bytes = max(0, total_bytes - available_bytes)
        usage_pct = round((used_bytes / total_bytes) * 100.0, 1) if total_bytes > 0 else 0.0
        return {
            "total_bytes": total_bytes,
            "used_bytes": used_bytes,
            "available_bytes": available_bytes,
            "usage_pct": usage_pct,
        }

    if platform.system() == "Darwin":
        raw_total = _run_cmd(["sysctl", "-n", "hw.memsize"])
        vm_out = _run_cmd(["vm_stat"])
        if raw_total and raw_total.isdigit() and vm_out:
            total_bytes = int(raw_total)
            page_match = re.search(r"page size of (\d+) bytes", vm_out)
            page_size = int(page_match.group(1)) if page_match else 4096
            pages: dict[str, int] = {}
            for line in vm_out.splitlines():
                if ":" not in line:
                    continue
                k, _, v = line.partition(":")
                cleaned = v.strip().rstrip(".")
                if cleaned.isdigit():
                    pages[k.strip()] = int(cleaned)
            used_pages = (
                pages.get("Pages active", 0)
                + pages.get("Pages wired down", 0)
                + pages.get("Pages occupied by compressor", 0)
            )
            used_bytes = min(total_bytes, used_pages * page_size)
            available_bytes = max(0, total_bytes - used_bytes)
            usage_pct = round((used_bytes / total_bytes) * 100.0, 1) if total_bytes > 0 else 0.0
            return {
                "total_bytes": total_bytes,
                "used_bytes": used_bytes,
                "available_bytes": available_bytes,
                "usage_pct": usage_pct,
            }

    return {
        "total_bytes": 0,
        "used_bytes": 0,
        "available_bytes": 0,
        "usage_pct": 0.0,
    }


def _parse_float(raw: str, default: float = 0.0) -> float:
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _parse_optional_float(raw: str) -> float | None:
    try:
        return round(float(raw.strip()), 1)
    except ValueError:
        return None


def _collect_gpu() -> dict:
    output = _run_cmd(
        [
            "nvidia-smi",
            "--query-gpu=index,name,memory.total,memory.used,utilization.gpu,temperature.gpu",
            "--format=csv,noheader,nounits",
        ],
        timeout=2.0,
    )
    if not output:
        return {"available": False, "gpus": []}

    gpus: list[dict] = []
    for line in output.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 6:
            continue
        mem_total = _parse_float(parts[2])
        mem_used = _parse_float(parts[3])
        mem_pct = round((mem_used / mem_total) * 100.0, 1) if mem_total > 0 else 0.0
        gpus.append(
            {
                "index": int(_parse_float(parts[0])),
                "name": parts[1],
                "memory_total_mib": round(mem_total, 1),
                "memory_used_mib": round(mem_used, 1),
                "memory_usage_pct": mem_pct,
                "utilization_pct": round(_parse_float(parts[4]), 1),
                "temperature_c": _parse_optional_float(parts[5]),
            }
        )
    return {"available": len(gpus) > 0, "gpus": gpus}


def _collect_disk() -> dict:
    usage = shutil.disk_usage("/")
    usage_pct = round((usage.used / usage.total) * 100.0, 1) if usage.total > 0 else 0.0
    return {
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "usage_pct": usage_pct,
    }


def collect_system_telemetry() -> dict:
    logical_cores = os.cpu_count() or 1
    load_average = _get_load_average()
    host = {
        "hostname": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "python_version": platform.python_version(),
        "uptime_seconds": _get_uptime_seconds(),
        "load_average": load_average,
    }
    return {
        "host": host,
        "cpu": _collect_cpu(logical_cores, load_average),
        "memory": _collect_memory(),
        "gpu": _collect_gpu(),
        "disk": _collect_disk(),
    }

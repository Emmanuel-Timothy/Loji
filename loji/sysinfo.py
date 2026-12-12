"""Read-only system status, exposed to Hermes as an MCP server.

Run by Hermes (stdio):  python -m loji.sysinfo
Nothing here changes the system.
"""
from __future__ import annotations

import datetime as _dt
import platform
import shutil
import subprocess

import psutil


def _gb(n: float) -> float:
    return round(n / 1024**3, 1)


def gpu_status() -> list[dict]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        name, util, used, total, temp = [p.strip() for p in line.split(",")]
        gpus.append({"name": name, "util_percent": float(util), "vram_used_gb": round(float(used) / 1024, 1),
                     "vram_total_gb": round(float(total) / 1024, 1), "temp_c": float(temp)})
    return gpus


def system_status() -> dict:
    vm = psutil.virtual_memory()
    disks = []
    for part in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(part.mountpoint)
        except (PermissionError, OSError):
            continue
        disks.append({"mount": part.mountpoint, "used_gb": _gb(u.used), "total_gb": _gb(u.total),
                      "percent": u.percent})
    boot = _dt.datetime.fromtimestamp(psutil.boot_time())
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    return {
        "time": _dt.datetime.now().isoformat(timespec="seconds"),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "hostname": platform.node(),
        "uptime_hours": round((_dt.datetime.now() - boot).total_seconds() / 3600, 1),
        "cpu": {"name": platform.processor(), "cores": psutil.cpu_count(logical=True),
                "percent": psutil.cpu_percent(interval=0.5)},
        "ram": {"used_gb": _gb(vm.used), "total_gb": _gb(vm.total), "percent": vm.percent},
        "disks": disks,
        "gpus": gpu_status(),
        "battery_percent": battery.percent if battery else None,
    }


def top_processes(limit: int = 10) -> list[dict]:
    procs = []
    for p in psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"]):
        info = p.info
        if not info.get("memory_info"):
            continue
        procs.append({"pid": info["pid"], "name": info["name"], "ram_mb": round(info["memory_info"].rss / 1024**2),
                      "cpu_percent": info.get("cpu_percent") or 0.0})
    procs.sort(key=lambda x: x["ram_mb"], reverse=True)
    return procs[: max(1, min(limit, 50))]


def build_server():
    try:  # mcp >= 2
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:  # mcp 1.x
        from mcp.server.fastmcp import FastMCP as Server
    server = Server("loji-sysinfo")

    @server.tool()
    def get_system_status() -> dict:
        """Current time, OS, uptime, CPU, RAM, disk, GPU/VRAM and battery of Timothy's PC."""
        return system_status()

    @server.tool()
    def get_top_processes(limit: int = 10) -> list[dict]:
        """Processes using the most RAM (read-only)."""
        return top_processes(limit)

    return server


if __name__ == "__main__":
    build_server().run("stdio")

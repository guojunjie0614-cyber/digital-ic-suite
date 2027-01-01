"""Short Linux host sample and upper bounds for a shared EDA worker."""

from __future__ import annotations

import math
import os
import shutil
import time
from pathlib import Path


def _sample() -> tuple:
    # Do not collect command lines or other users' names. Only surviving PIDs
    # contribute to the ownership estimate. Whole-host busy time includes the rest.
    processes = {}
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            fields = (entry / "stat").read_text(errors="replace").rsplit(")", 1)[1].split()
            own = entry.stat().st_uid == os.getuid()
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
        processes[(entry.name, fields[19], own)] = int(fields[11]) + int(fields[12])
    cpu = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    return cpu, processes


def sample_host(directory: Path) -> dict:
    first, before = _sample()
    time.sleep(0.3)
    last, after = _sample()
    ticks = [b - a for a, b in zip(first, last)]
    total = sum(ticks)
    cpus = os.cpu_count()
    own, others = 0, 0
    for key in before.keys() & after.keys():
        if key[2]:
            own += after[key] - before[key]
        else:
            others += after[key] - before[key]
    mem_kib = next(int(row.split()[1]) for row in Path("/proc/meminfo").read_text().splitlines()
                   if row.startswith("MemAvailable:"))
    return dict(cpus=cpus, affinity=len(os.sched_getaffinity(0)), load_1m=os.getloadavg()[0],
                busy_cores=round(cpus * (total - sum(ticks[3:5])) / total, 2),
                own_cores_sample=round(cpus * own / total, 2),
                other_cores_sample=round(cpus * others / total, 2),
                iowait_pct=round(100 * ticks[4] / total, 2), steal_pct=round(100 * ticks[7] / total, 2),
                available_gib=round(mem_kib / 2**20, 2),
                disk_free_gib=round(shutil.disk_usage(directory).free / 2**30, 2))


def schedule(host: dict, *, jobs: int, dc_cores: int, power_cores: int,
             job_gib: float = 0, min_free_gib: float = 0) -> dict:
    """Use residual host capacity, respecting explicit CPU, memory and license ceilings."""
    if min(jobs, dc_cores, power_cores) < 1 or min(job_gib, min_free_gib) < 0:
        raise ValueError("jobs and core limits must be positive, GiB budgets nonnegative")
    if host["disk_free_gib"] < min_free_gib:
        raise ValueError(f"insufficient scratch space: {host['disk_free_gib']} GiB")
    spare = host["cpus"] - math.ceil(max(host["busy_cores"], host["load_1m"]))
    budget = min(host["affinity"], max(1, spare))
    workers = min(jobs, budget)
    if job_gib:
        workers = min(workers, int(host["available_gib"] / job_gib))
        if not workers:
            raise ValueError(f"insufficient available memory: {host['available_gib']} GiB")
    return dict(host=host, saturated=spare <= 0, cpu_budget=budget, dc_cores=min(dc_cores, budget),
                jobs=workers, power_cores=min(power_cores, budget // workers))

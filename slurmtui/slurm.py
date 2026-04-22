import getpass
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone

STATE_ABBR = {
    "RUNNING": "RN", "PENDING": "PD", "COMPLETING": "CG",
    "FAILED": "FA", "CANCELLED": "CA", "TIMEOUT": "TO",
    "NODE_FAIL": "NF", "PREEMPTED": "PR", "SUSPENDED": "SU",
}


@dataclass(slots=True)
class NodeInfo:
    name: str
    state: str
    cpu_alloc: int
    cpu_tot: int
    cpu_load: float
    mem_alloc: int
    mem_tot: int
    gpu_alloc: int
    gpu_tot: int
    uptime: str


@dataclass(slots=True)
class JobInfo:
    id: str
    user: str
    name: str
    state: str
    cpus: int
    mem: str
    gpu: int
    elapsed: str
    timeleft: str
    node: str
    priority: str


@dataclass(slots=True)
class UserJobInfo:
    running: int = 0
    pending: int = 0
    slurm_cpu: int = 0
    gpu: int = 0


@dataclass(slots=True)
class UserInfo:
    username: str
    account: str = ""
    qos: str = ""
    avail_qos: str = ""


def slurm_cmd(cmd: list[str]) -> str:
    return subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL)


def mem_mb(s: str) -> int:
    s = s.strip()
    if s.endswith("G"):
        return int(float(s[:-1]) * 1024)
    if s.endswith("T"):
        return int(float(s[:-1]) * 1024 * 1024)
    return int(s.rstrip("M") or 0)


def time_secs(s: str) -> int:
    parts = s.replace("-", ":").split(":")
    parts = [int(x) for x in reversed(parts)]
    return sum(p * m for p, m in zip(parts, [1, 60, 3600, 86400]))


def parse_node(name: str) -> NodeInfo:
    kv = dict(re.findall(r"(\w+)=(\S+)", slurm_cmd(["scontrol", "show", "node", name])))
    gres = kv.get("Gres", "")
    gpu_tot = int(m.group(1)) if (m := re.search(r"gpu.*:(\d+)$", gres)) else 0
    gpu_alloc = (
        int(m.group(1))
        if (m := re.search(r"gres/gpu(?::[^=,\s]+)?=(\d+)", kv.get("AllocTRES", "")))
        else 0
    )
    uptime = ""
    try:
        bt = datetime.fromisoformat(kv["BootTime"]).astimezone(timezone.utc)
        secs = int((datetime.now(timezone.utc) - bt).total_seconds())
        d, s = divmod(secs, 86400)
        h, s = divmod(s, 3600)
        uptime = f"{d}d {h:02d}h {divmod(s, 60)[0]:02d}m"
    except Exception:
        pass
    return NodeInfo(
        name=name,
        state=kv.get("State", "?"),
        cpu_alloc=int(kv.get("CPUAlloc", 0)),
        cpu_tot=int(kv.get("CPUTot", 0)),
        cpu_load=float(kv.get("CPULoad", 0)),
        mem_alloc=int(kv.get("AllocMem", 0)),
        mem_tot=int(kv.get("RealMemory", 0)),
        gpu_alloc=gpu_alloc,
        gpu_tot=gpu_tot,
        uptime=uptime,
    )


def parse_nodes() -> list[NodeInfo]:
    names = dict.fromkeys(slurm_cmd(["sinfo", "-h", "-o", "%n"]).split())
    return [parse_node(n) for n in names]


def parse_jobs() -> list[JobInfo]:
    out = slurm_cmd(["squeue", "-h", "-o", "%i|%u|%j|%T|%C|%m|%b|%M|%L|%R|%N|%Q"])
    jobs: list[JobInfo] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("|", 11)
        jid, user, name, state, cpus, mem, gres, elapsed, timeleft, nodelist, priority = (
            parts[0], parts[1], parts[2], parts[3], parts[4],
            parts[5], parts[6], parts[7], parts[8], parts[10], parts[11],
        )
        gpu = int(m.group(1)) if (m := re.search(r"gpu:(\d+)", gres)) else 0
        jobs.append(
            JobInfo(
                id=jid,
                user=user,
                name=name,
                state=state,
                cpus=int(cpus),
                mem=mem,
                gpu=gpu,
                elapsed=elapsed,
                timeleft=timeleft,
                node=nodelist,
                priority=priority,
            )
        )
    return jobs


def parse_jobs_by_user() -> dict[str, UserJobInfo]:
    try:
        out = slurm_cmd(["squeue", "-h", "-o", "%u|%T|%C|%b"])
    except subprocess.CalledProcessError:
        return {}
    result: dict[str, UserJobInfo] = {}
    for line in out.splitlines():
        if not line.strip():
            continue
        user, state, cpus, gres = line.split("|", 3)
        gpu = int(m.group(1)) if (m := re.search(r"gpu:(\d+)", gres)) else 0
        j = result.setdefault(user, UserJobInfo())
        if state == "RUNNING":
            j.running += 1
            j.slurm_cpu += int(cpus)
            j.gpu += gpu
        else:
            j.pending += 1
    return result


def get_user_info() -> UserInfo:
    username = getpass.getuser()
    acct, qos, avail_qos = "", "", ""
    try:
        out = subprocess.check_output(
            ["sacctmgr", "-n", "show", "user", username, "withassoc",
             "format=account,defaultqos,qos"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        if out:
            parts = out.split()
            acct = parts[0] if len(parts) > 0 else ""
            qos = parts[1] if len(parts) > 1 else ""
            avail_qos = parts[2] if len(parts) > 2 else qos
    except Exception:
        pass
    return UserInfo(username=username, account=acct, qos=qos, avail_qos=avail_qos)

from __future__ import annotations

import argparse
import getpass
import pwd
from pathlib import Path

from slurmtui.slurm import (
    NodeInfo,
    UserInfo,
    UserJobInfo,
    get_user_info,
    parse_jobs_by_user,
    parse_nodes,
)


def _gib(n: int) -> str:
    return f"{n / 1024 / 1024 / 1024:.1f} GiB"


def _format_pairs(pairs: list[tuple[str, str]]) -> list[str]:
    width = max(len(k) for k, _ in pairs) + 1
    return [f"{k + ':':<{width}}  {v}" for k, v in pairs]


def _cgroup_mem(username: str) -> list[tuple[str, str]]:
    try:
        uid = pwd.getpwnam(username).pw_uid
    except KeyError:
        return []
    base = Path(f"/sys/fs/cgroup/user.slice/user-{uid}.slice")
    if not base.exists():
        return []

    pairs: list[tuple[str, str]] = []

    limit_raw = (base / "memory.max").read_text().strip()
    if limit_raw == "max":
        pairs.append(("Login session limit", "unlimited"))
    else:
        pairs.append(("Login session limit", _gib(int(limit_raw))))

    current = int((base / "memory.current").read_text().strip())
    pairs.append(("Login session usage", _gib(current)))

    stat: dict[str, int] = {}
    for line in (base / "memory.stat").read_text().splitlines():
        parts = line.split()
        if len(parts) == 2:
            stat[parts[0]] = int(parts[1])
    if stat:
        anon = stat.get("anon", 0)
        file_cache = stat.get("file", 0)
        pairs.append(("  Anon", _gib(anon)))
        pairs.append(("  File cache", _gib(file_cache)))

    return pairs


def _node_lines(node: NodeInfo) -> list[str]:
    mem_alloc_gib = node.mem_alloc // 1024
    mem_tot_gib = node.mem_tot // 1024
    cpu_free = node.cpu_tot - node.cpu_alloc
    mem_free = mem_tot_gib - mem_alloc_gib
    gpu_free = node.gpu_tot - node.gpu_alloc
    return _format_pairs(
        [
            ("Name", node.name),
            ("State", node.state),
            ("CPU", f"{node.cpu_alloc}/{node.cpu_tot}  (free: {cpu_free})"),
            ("Memory", f"{mem_alloc_gib}/{mem_tot_gib} GiB  (free: {mem_free} GiB)"),
            ("GPU", f"{node.gpu_alloc}/{node.gpu_tot}  (free: {gpu_free})"),
            ("Load", f"{node.cpu_load:.1f}"),
            ("Uptime", node.uptime or "N/A"),
        ]
    )


def _user_lines(
    username: str,
    info: UserJobInfo,
    userinfo: UserInfo,
) -> list[str]:
    pairs: list[tuple[str, str]] = [
        ("User", f"{username} (account group {userinfo.account or 'N/A'})"),
        ("QoS", f"default {userinfo.qos} / avail {userinfo.avail_qos}"),
    ]
    pairs += _cgroup_mem(username)
    return _format_pairs(pairs)


def cmd_node() -> None:
    nodes = parse_nodes()
    if not nodes:
        print("No nodes found.")
        return
    for i, node in enumerate(nodes):
        if i:
            print()
        print("\n".join(_node_lines(node)))


def cmd_account() -> None:
    current = getpass.getuser()
    by_user = parse_jobs_by_user()
    userinfo = get_user_info()
    info = by_user.get(current, UserJobInfo())
    print("\n".join(_user_lines(current, info, userinfo)))


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="slurminfo", description="Print Slurm node/user info"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("node", help="Show node information")
    sub.add_parser("account", help="Show current user account information")

    args = parser.parse_args()

    if args.cmd == "node":
        cmd_node()
    else:
        cmd_account()


if __name__ == "__main__":
    main()

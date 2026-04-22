from __future__ import annotations

import asyncio
from dataclasses import dataclass

from rich.console import Group, RenderableType
from rich.text import Text
from rich.tree import Tree
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.coordinate import Coordinate

from textual.reactive import reactive
from textual.widgets import DataTable, Footer, Header, Static

from slurmtui.slurm import (
    JobInfo,
    NodeInfo,
    STATE_ABBR,
    UserInfo,
    get_user_info,
    mem_mb,
    parse_jobs,
    parse_nodes,
    time_secs,
)

INTERVAL = 1

COL_LABELS = ["NODE", "ID", "USER", "NAME", "STATE", "PRI", "CPU", "MEM", "GPU", "ELAPSED", "LEFT"]
COL_KEYS = ["node", "id", "user", "name", "state", "priority", "cpus", "mem", "gpu", "elapsed", "timeleft"]
SORT_COLS: list[tuple[str, bool]] = [
    ("id", False),
    ("user", False),
    ("name", False),
    ("state", False),
    ("priority", True),
    ("cpus", True),
    ("mem", True),
    ("gpu", True),
    ("elapsed", True),
    ("timeleft", False),
]


@dataclass(frozen=True, slots=True)
class SlurmSnapshotModel:
    user_info: UserInfo = UserInfo("")
    nodes: tuple[NodeInfo, ...] = ()
    jobs: tuple[JobInfo, ...] = ()

    def refresh(
        self,
    ) -> "SlurmSnapshotModel":
        return SlurmSnapshotModel(
            user_info=get_user_info(),
            nodes=tuple(parse_nodes()),
            jobs=tuple(parse_jobs()),
        )


@dataclass(frozen=True, slots=True)
class BannerModel:
    user_info: UserInfo = UserInfo("")
    nodes: tuple[NodeInfo, ...] = ()
    jobs: tuple[JobInfo, ...] = ()

    def refresh(
        self,
        snapshot: SlurmSnapshotModel,
    ) -> "BannerModel":
        return BannerModel(
            user_info=snapshot.user_info,
            nodes=snapshot.nodes,
            jobs=snapshot.jobs,
        )


@dataclass(frozen=True, slots=True)
class JobsModel:
    jobs: tuple[JobInfo, ...] = ()
    sort_col: str = "id"
    sort_rev: bool = False

    def refresh(
        self,
        snapshot: SlurmSnapshotModel,
    ) -> "JobsModel":
        return JobsModel(
            jobs=snapshot.jobs,
            sort_col=self.sort_col,
            sort_rev=self.sort_rev,
        )

    def sort_by(self, col: str) -> "JobsModel":
        default_rev = dict(SORT_COLS).get(col, False)
        sort_rev = not self.sort_rev if self.sort_col == col else default_rev
        return JobsModel(jobs=self.jobs, sort_col=col, sort_rev=sort_rev)


class BannerView(Static):
    model = reactive(BannerModel())

    def on_mount(self) -> None:
        self.styles.background = self.screen.styles.background

    def watch_model(self, model: BannerModel) -> None:
        renderables: list[RenderableType] = [Text.from_markup(self._status_text(model))]
        summary = self._summary_tree(model)
        if summary is not None:
            renderables.append(summary)
        self.update(Group(*renderables))

    def _status_text(self, model: BannerModel) -> str:
        return (
            f"User: [bold yellow]{model.user_info.username}[/bold yellow],  "
            f"account [bold yellow]{model.user_info.account}[/bold yellow],  "
            f"qos default [bold yellow]{model.user_info.qos}[/bold yellow]/[bold yellow]{model.user_info.avail_qos}[/bold yellow] allowed"
        )

    def _summary_tree(self, model: BannerModel) -> Tree | None:
        if not model.nodes:
            return None
        tree = Tree(self._nodes_summary_label(model))
        for node in model.nodes:
            self._add_node_branch(tree, node, model.jobs)
        return tree

    def _nodes_summary_label(self, model: BannerModel) -> str:
        state_counts: dict[str, int] = {}
        for node in model.nodes:
            state = node.state.lower()
            state_counts[state] = state_counts.get(state, 0) + 1
        state_summary = ",  ".join(
            f"[bold yellow]{count}[/bold yellow] {state}"
            for state, count in sorted(state_counts.items())
        )
        total_pending = sum(1 for j in model.jobs if j.state == "PENDING")
        label = (
            "Nodes: "
            f"[bold yellow]{len(model.nodes)}[/bold yellow] total"
            + (f",  {state_summary}" if state_summary else "")
        )
        label += f",  [bold yellow]{total_pending}[/bold yellow] jobs pending"
        return label

    def _add_node_branch(self, tree: Tree, node: NodeInfo, jobs: tuple[JobInfo, ...]) -> None:
        running = self._node_jobs(node, jobs)
        mem_alloc_gib = node.mem_alloc // 1024
        mem_total_gib = node.mem_tot // 1024
        cpu_free = node.cpu_tot - node.cpu_alloc
        mem_free = mem_total_gib - mem_alloc_gib
        gpu_free = node.gpu_tot - node.gpu_alloc
        tree.add(
            Text.from_markup(
                f"[bold yellow]{node.name}[/bold yellow],  "
                f"{node.state.lower()},  "
                f"[bold yellow]{len(running)}[/bold yellow] jobs running,  "
                f"up [bold yellow]{node.uptime}[/bold yellow]\n"
                f"Available CPU [bold yellow]{cpu_free}[/bold yellow]/[bold yellow]{node.cpu_tot}[/bold yellow],  "
                f"MEM [bold yellow]{mem_free}[/bold yellow]/[bold yellow]{mem_total_gib}[/bold yellow] GiB,  "
                f"GPU [bold yellow]{gpu_free}[/bold yellow]/[bold yellow]{node.gpu_tot}[/bold yellow],  "
                f"load [bold yellow]{node.cpu_load:.1f}[/bold yellow]"
            )
        )

    def _node_jobs(self, node: NodeInfo, jobs: tuple[JobInfo, ...]) -> list[JobInfo]:
        return [job for job in jobs if job.state == "RUNNING" and node.name in job.node]


class JobsView(DataTable):
    model = reactive(JobsModel())

    def on_mount(self) -> None:
        self.styles.height = "1fr"
        self.show_cursor = False
        self.cursor_coordinate = Coordinate(0, 0)
        self.watch_model(self.model)

    def watch_model(self, model: JobsModel) -> None:
        if not self.is_mounted:
            return
        self.clear(columns=True)
        for label, key in zip(self._columns(model), COL_KEYS):
            self.add_column(label, key=key)
        for job in model.jobs:
            self.add_row(*self._row(job), key=job.id)
        self.sort(
            model.sort_col,
            key=lambda value: self._sort_key(model.sort_col, value),
            reverse=model.sort_rev,
        )

    def _columns(self, model: JobsModel) -> tuple[str, ...]:
        ind = "v" if model.sort_rev else "^"
        return tuple(
            f"[black on yellow]{label}{ind}[/black on yellow]" if key == model.sort_col else f"{label} "
            for label, key in zip(COL_LABELS, COL_KEYS)
        )

    def _row(self, job: JobInfo) -> tuple[str, ...]:
        gpu_str = str(job.gpu) if job.gpu else "-"
        state = STATE_ABBR.get(job.state, job.state[:2])
        return (
            job.node or "-",
            job.id,
            job.user,
            job.name,
            state,
            job.priority,
            str(job.cpus),
            job.mem,
            gpu_str,
            job.elapsed,
            job.timeleft,
        )

    def _sort_key(self, col: str, value: object) -> object:
        if col == "mem":
            return mem_mb(str(value))
        if col == "priority":
            return int(str(value) or 0)
        if col == "elapsed" or col == "timeleft":
            return time_secs(str(value))
        if col == "cpus" or col == "gpu":
            return int(str(value) or 0)
        return value


class SlurmTopApp(App):
    TITLE = "SlurmTop"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen {
        background: $surface;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "QUIT", show=True),
        Binding("n", "sort('node')", "NODE", show=True),
        Binding("i", "sort('id')", "ID", show=True),
        Binding("u", "sort('user')", "USER", show=True),
        Binding("j", "sort('name')", "NAME", show=True),
        Binding("s", "sort('state')", "STATE", show=True),
        Binding("p", "sort('priority')", "PRI", show=True),
        Binding("c", "sort('cpus')", "CPU", show=True),
        Binding("m", "sort('mem')", "MEM", show=True),
        Binding("g", "sort('gpu')", "GPU", show=True),
        Binding("e", "sort('elapsed')", "ELAPSED", show=True),
        Binding("l", "sort('timeleft')", "LEFT", show=True),
    ]

    snapshot_model = reactive(SlurmSnapshotModel())
    header_model = reactive(BannerModel())
    jobs_model = reactive(JobsModel())

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True, icon="")
        yield BannerView(id="header-bar").data_bind(model=SlurmTopApp.header_model)
        yield JobsView(id="jobs").data_bind(model=SlurmTopApp.jobs_model)
        yield Footer()

    def on_mount(self) -> None:
        self.set_interval(INTERVAL, self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        asyncio.get_event_loop().create_task(self._async_refresh())

    async def _async_refresh(self) -> None:
        snapshot_model = await asyncio.to_thread(self.snapshot_model.refresh)
        self.snapshot_model = snapshot_model
        self.header_model = self.header_model.refresh(snapshot_model)
        self.jobs_model = self.jobs_model.refresh(snapshot_model)

    def action_sort(self, col: str) -> None:
        self.jobs_model = self.jobs_model.sort_by(col)



def main() -> None:
    SlurmTopApp().run()


if __name__ == "__main__":
    main()

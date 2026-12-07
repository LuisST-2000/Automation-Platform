from dataclasses import dataclass, field
from pathlib import Path

from ....connectors.microsoft_graph import GraphClient
from ....core.logging import RunLogger
from ..config import JobConfig
from ..state import StateStore


@dataclass
class StageContext:
    config: JobConfig
    state: StateStore
    logger: RunLogger
    summary: dict
    steps: tuple[str, ...]
    retry_unconfirmed: bool = False
    graph: GraphClient | None = None
    clients: dict = field(default_factory=dict)
    items: list = field(default_factory=list)
    present: list = field(default_factory=list)
    document_contexts: dict = field(default_factory=dict)
    downloads: list | None = None
    error_context: dict = field(default_factory=dict)

    @property
    def inventory_directory(self):
        return Path(self.summary["inventory_directory"])

    @property
    def run_directory(self):
        return Path(self.summary["run_directory"])

    @property
    def run_id(self):
        return self.summary["run_id"]

    @property
    def stage(self):
        return self.summary["stage"]

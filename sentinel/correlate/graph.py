"""Service dependency graph: compose depends_on plus observed calls. Edges point caller -> dependency."""
import networkx as nx
import yaml

from ..config import APP_SERVICES, CLOUD_SERVICE, USER_FACING

OBSERVED = (("gateway", "orders"),)      # gateway calls orders over HTTP
DEFAULT_EDGES = (("gateway", "orders"), ("orders", "inventory"), ("orders", "postgres"),
                 ("orders", "redis"), ("inventory", "postgres"), ("inventory", "redis"))


class Dependencies:
    def __init__(self, edges=DEFAULT_EDGES):
        self.g = nx.DiGraph()
        self.g.add_nodes_from((*APP_SERVICES, CLOUD_SERVICE))
        self.g.add_edges_from(edges)

    @classmethod
    def from_compose(cls, path: str) -> "Dependencies":
        try:
            with open(path, encoding="utf-8") as handle:
                services = yaml.safe_load(handle)["services"]
        except (OSError, KeyError, TypeError, yaml.YAMLError):
            return cls()
        edges = [(name, dep) for name, spec in services.items() if name in APP_SERVICES
                 for dep in (spec.get("depends_on") or []) if dep in APP_SERVICES]
        return cls([*edges, *OBSERVED]) if edges else cls()

    def observe(self, caller: str, dependency: str) -> None:
        self.g.add_edge(caller, dependency)

    def dependents(self, service: str) -> list[str]:
        """Direct callers: the blast radius of acting on this service."""
        return sorted(self.g.predecessors(service)) if service in self.g else []

    def adjacent(self, a: str, b: str) -> bool:
        return a == b or self.g.has_edge(a, b) or self.g.has_edge(b, a)

    def neighbourhood(self, service: str) -> dict:
        return {"calls": sorted(self.g.successors(service)), "called_by": self.dependents(service)}

    def user_facing(self, service: str) -> bool:
        return service in USER_FACING

    def edges(self) -> list[list[str]]:
        return [list(e) for e in sorted(self.g.edges)]

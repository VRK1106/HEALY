"""Action contract shared by every typed tool."""
from dataclasses import asdict, dataclass, field


@dataclass
class ActionResult:
    ok: bool
    before: dict = field(default_factory=dict)
    after: dict = field(default_factory=dict)
    undo: dict | None = None
    error: str = ""

    def dict(self) -> dict:
        return asdict(self)


class Action:
    name = ""
    base = 0
    reversible = True
    data_loss = False
    costs_money = False
    targets: tuple[str, ...] = ()      # empty means any labelled service

    def __init__(self, env):
        self.env = env

    def check(self, params: dict) -> str:
        """Return a reason to reject out-of-bounds parameters, or ''."""
        return ""

    def plan(self, target: str, params: dict) -> str:
        raise NotImplementedError

    def apply(self, target: str, params: dict) -> ActionResult:
        raise NotImplementedError

    def undo(self, target: str, token: dict) -> None:
        return None

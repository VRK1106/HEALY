"""Network isolation of every replica of a service, reversible with release()."""
from .base import Action, ActionResult


class Quarantine(Action):
    name, base, targets = "quarantine", 3, ("gateway", "orders", "inventory", "postgres", "redis")

    def plan(self, target, params):
        names = ", ".join(r.name for r in self.env.host.of(target))
        return f"Disconnect {names} from app_net and attach quarantine_net. Rollback: 'release'."

    def apply(self, target, params):
        moved = []
        for r in self.env.host.of(target):
            if r.quarantined:
                continue
            container = self.env.host.container(r.id)
            self.env.host.client.networks.get(self.env.host.quarantine_network).connect(container)
            self.env.host.client.networks.get(self.env.host.app_network).disconnect(container, force=True)
            moved.append(r.name)
        replicas = self.env.host.of(target)
        isolated = bool(replicas) and all(r.quarantined for r in replicas)
        return ActionResult(isolated, {"connected": moved}, {"quarantined": moved}, undo={"service": target})

    def undo(self, target, token):
        self.release(target)

    def release(self, target: str) -> list[str]:
        back = []
        for r in self.env.host.of(target):
            if not r.quarantined:
                continue
            container = self.env.host.container(r.id)
            self.env.host.client.networks.get(self.env.host.app_network).connect(container, aliases=[target])
            self.env.host.client.networks.get(self.env.host.quarantine_network).disconnect(container, force=True)
            back.append(r.name)
        return back

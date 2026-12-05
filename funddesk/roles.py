from __future__ import annotations

from dataclasses import dataclass

# Fictional, offline-only duty separation. The grantor may not keep or redeem
# vouchers; the custodian may not grant money or write off costs; the write-off
# post may only act against evidence that the verifier recorded.
ROLES: dict[str, dict[str, object]] = {
    "grantor": {
        "title": "拨款席（拨款许可岗）",
        "capabilities": [
            "grant.voucher",
            "read.any",
        ],
    },
    "custodian": {
        "title": "券保管岗（按项目保管券）",
        "capabilities": [
            "freeze.voucher",
            "unfreeze.voucher",
            "read.any",
        ],
    },
    "writeoff": {
        "title": "核销岗（可执行核销）",
        "capabilities": [
            "register.receipt",
            "register.citation",
            "redeem.voucher",
            "allot.share",
            "merge.share",
            "correct.attribution",
            "redeem.workshop",
            "read.any",
        ],
    },
    "review": {
        "title": "异议复查岗",
        "capabilities": [
            "open.objection",
            "resolve.objection",
            "read.any",
        ],
    },
    "viewer": {
        "title": "查询岗（按收据及课组号查账）",
        "capabilities": ["read.any"],
    },
}


class PermissionError(RuntimeError):
    """Raised when a role attempts an action outside its licensed capabilities."""


@dataclass(frozen=True)
class Actor:
    role: str
    actor_id: str

    @property
    def capabilities(self) -> list[str]:
        return list(ROLES[self.role]["capabilities"])  # type: ignore[arg-type]

    def require(self, capability: str) -> None:
        if self.role not in ROLES:
            raise PermissionError(f"unknown role {self.role!r}; known roles: {', '.join(sorted(ROLES))}")
        if capability not in ROLES[self.role]["capabilities"]:  # type: ignore[operator]
            raise PermissionError(
                f"role {self.role!r} ({ROLES[self.role]['title']}) lacks capability {capability!r}; "
                f"licensed capabilities: {', '.join(self.capabilities)}"
            )


def parse_actor(raw: str) -> Actor:
    if ":" not in raw:
        raise ValueError("--as must look like role:actor-id, e.g. writeoff:clerk-1")
    role, _, actor_id = raw.partition(":")
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}; choose from: {', '.join(sorted(ROLES))}")
    if not actor_id:
        raise ValueError("actor-id must not be empty")
    return Actor(role=role, actor_id=actor_id)

"""Shared mutation guards: actor attribution and state machines."""

from __future__ import annotations

from .errors import TransitionError, ValidationError


def require_actor(actor: str | None) -> str:
    """Every mutation must name who did it (audit trail attribution)."""
    value = actor.strip() if isinstance(actor, str) else ""
    if not value:
        raise ValidationError("an actor is required for changes (--actor NAME)")
    if len(value) > 80:
        raise ValidationError("actor name is longer than 80 characters")
    return value


def check_transition(
    entity: str,
    current: str,
    target: str,
    allowed: dict[str, tuple[str, ...]],
) -> None:
    """Refuse a state change the entity's machine does not allow."""
    if target not in allowed:
        raise ValidationError(
            f"unknown {entity} status: {target!r} "
            f"(choose from {', '.join(sorted(allowed))})"
        )
    if current == target:
        raise TransitionError(f"{entity} is already {target}")
    if target not in allowed.get(current, ()):
        raise TransitionError(
            f"{entity} cannot go from {current} to {target} "
            f"(allowed: {', '.join(allowed.get(current, ())) or 'none'})"
        )

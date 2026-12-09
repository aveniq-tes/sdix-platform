from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from .audit import record_mini_admin_event
from .constants import MINI_ADMIN_ACCESS_GROUP, MINI_ADMIN_GROUPS
from .permissions import can_manage_target, is_mini_admin_manager

User = get_user_model()

USER_ACTIONS = {
    "activate": ("user_activated", True),
    "deactivate": ("user_deactivated", False),
    "grant_access": ("access_granted", True),
    "revoke_access": ("access_revoked", False),
}


@transaction.atomic
def apply_mini_admin_user_action(
    *, actor, target, action, request=None, reason=""
):
    if action not in USER_ACTIONS and action != "reset_mfa":
        raise ValidationError("Unsupported mini admin user action.")
    if actor is None:
        raise PermissionDenied("An active mini admin manager is required.")

    actor = User.objects.select_for_update().get(pk=actor.pk)
    target = User.objects.select_for_update().get(pk=target.pk)
    if not is_mini_admin_manager(actor) or not can_manage_target(actor, target):
        raise PermissionDenied("You cannot change this account.")

    if action == "reset_mfa":
        from .mfa import reset_or_disable

        reset_or_disable(
            user=target,
            actor=actor,
            reason=reason,
            request=request,
        )
        return target

    event_type, enabled = USER_ACTIONS[action]
    if action in {"activate", "deactivate"}:
        target.is_active = enabled
        target.save(update_fields=["is_active"])
    else:
        group, _ = Group.objects.get_or_create(name=MINI_ADMIN_ACCESS_GROUP)
        if enabled:
            target.groups.add(group)
        else:
            target.groups.remove(group)

    record_mini_admin_event(
        event_type=event_type,
        actor=actor,
        target=target,
        target_type="user",
        request=request,
        metadata={"action": action, "outcome": "allowed"},
    )
    return target


@transaction.atomic
def set_mini_admin_groups_from_command(*, target, group_names, revoke=False):
    names = tuple(dict.fromkeys(group_names))
    if not names or not set(names).issubset(set(MINI_ADMIN_GROUPS)):
        raise ValidationError("Only recognized mini admin groups may be managed.")

    target = User.objects.select_for_update().get(pk=target.pk)
    groups = []
    for name in names:
        if revoke:
            group = Group.objects.filter(name=name).first()
            if group is not None:
                groups.append(group)
        else:
            group, _ = Group.objects.get_or_create(name=name)
            groups.append(group)

    if revoke:
        if groups:
            target.groups.remove(*groups)
        event_type = "access_groups_revoked"
        action = "revoke_groups"
    else:
        if groups:
            target.groups.add(*groups)
        event_type = "access_groups_granted"
        action = "grant_groups"

    record_mini_admin_event(
        event_type=event_type,
        target=target,
        target_type="user",
        metadata={
            "action": action,
            "reason": "mini_admin_access_command",
            "outcome": "allowed",
        },
    )
    return target
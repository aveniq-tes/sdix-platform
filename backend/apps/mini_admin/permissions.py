from .constants import (
    FULL_DJANGO_ADMIN_GROUP,
    MINI_ADMIN_ACCESS_GROUP,
    MINI_ADMIN_MANAGER_GROUP,
)


def is_mini_admin_authorized(user):
    """Return True when the user may use the mini admin at all.

    Access always requires explicit group membership. Superuser and staff flags
    are deliberately not enough: the mini admin is a separate surface with its
    own authorization.
    """

    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if not user.is_active:
        return False
    return user.groups.filter(
        name__in=(MINI_ADMIN_ACCESS_GROUP, MINI_ADMIN_MANAGER_GROUP)
    ).exists()


def is_mini_admin_manager(user):
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if not user.is_active:
        return False
    return user.groups.filter(name=MINI_ADMIN_MANAGER_GROUP).exists()


def is_full_django_admin_member(user):
    """Return True when the user is in the informational full-admin group."""

    if user is None or not getattr(user, "is_authenticated", False):
        return False
    return user.groups.filter(name=FULL_DJANGO_ADMIN_GROUP).exists()


def can_open_django_admin(user):
    """Whether to render the full-admin link.

    This is a convenience only. Django Admin itself still requires is_staff and
    the relevant model permissions; hiding the link is not an access control.
    """

    return bool(
        user
        and getattr(user, "is_authenticated", False)
        and user.is_active
        and user.is_staff
    )


def can_manage_target(actor, target):
    """Return True when a manager may change the target user's mini admin state.

    Managers may not act on themselves, staff, superusers, or other managers.
    This keeps escalation paths closed.
    """

    if actor is None or target is None:
        return False
    if actor.pk == target.pk:
        return False
    if target.is_staff or target.is_superuser:
        return False
    return not target.groups.filter(name=MINI_ADMIN_MANAGER_GROUP).exists()


def can_grant_mini_admin_access(actor, target):
    return can_manage_target(actor, target)

from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.shortcuts import render
from django.urls import reverse

from .permissions import (
    can_open_django_admin,
    is_full_django_admin_member,
    is_mini_admin_manager,
)


def mini_admin_login_redirect(request):
    return redirect_to_login(
        request.get_full_path(),
        login_url=reverse("mini_admin:login"),
    )


def mini_admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.mini_admin_user is None:
            return mini_admin_login_redirect(request)
        return view(request, *args, **kwargs)

    return wrapper


def mini_admin_manager_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.mini_admin_user is None:
            return mini_admin_login_redirect(request)
        if not is_mini_admin_manager(request.mini_admin_user):
            return render(
                request,
                "mini_admin/403.html",
                {
                    "active_section": "",
                    "mini_admin_user": request.mini_admin_user,
                    "is_manager": False,
                    "can_open_admin": can_open_django_admin(
                        request.mini_admin_user
                    ),
                    "full_admin_group_member": is_full_django_admin_member(
                        request.mini_admin_user
                    ),
                    "message": "Manager access is required for this action.",
                },
                status=403,
            )
        return view(request, *args, **kwargs)

    return wrapper

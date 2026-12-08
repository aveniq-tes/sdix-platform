from .auth import read_mini_admin_session, refresh_mini_admin_cookie
from .constants import MINI_ADMIN_COOKIE_NAME, MINI_ADMIN_COOKIE_PATH


class MiniAdminAuthMiddleware:
    """Attach the independent mini admin session to mini admin requests.

    The mini admin uses its own signed, path-scoped cookie. It never calls
    django.contrib.auth.login(), so it cannot create a Django Admin session.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.mini_admin_user = None
        request.mini_admin_session = None

        if request.path.startswith(MINI_ADMIN_COOKIE_PATH):
            session = read_mini_admin_session(request)
            if session is not None:
                request.mini_admin_session = session
                request.mini_admin_user = session.user

        response = self.get_response(request)

        # Slide the idle window only after a validated request. If a view
        # already set or deleted the cookie (login, logout, OAuth), respect it.
        if (
            request.mini_admin_user is not None
            and MINI_ADMIN_COOKIE_NAME not in response.cookies
        ):
            refresh_mini_admin_cookie(response, request.mini_admin_session)

        return response

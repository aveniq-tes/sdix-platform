from django.contrib.admin.apps import AdminConfig


class SDIXAdminConfig(AdminConfig):
    """Use Django's OTP-enforcing admin site for the private CMS."""

    default_site = "django_otp.admin.OTPAdminSite"

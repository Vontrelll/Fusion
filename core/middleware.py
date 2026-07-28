from django.conf import settings
from django.shortcuts import redirect
from django.urls import Resolver404, resolve
from django.utils import timezone
from core.models import Profile

# URL names an unverified user may still access.
_EMAIL_VERIFY_ALLOWED = frozenset({
    'email_verification_sent',
    'verify_email',
    'resend_verification',
    'logout',
    'login',
    'signup',
    'password_reset',
    'password_reset_done',
    'password_reset_confirm',
    'password_reset_complete',
    'privacy_policy',
    'terms_of_service',
})


class EmailVerificationMiddleware:
    """Block app use until the user confirms their email (staff exempt)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if (
            user is not None
            and user.is_authenticated
            and not user.is_staff
            and not user.is_superuser
        ):
            try:
                profile = user.profile
            except Profile.DoesNotExist:
                profile = None
            if profile is not None and not profile.email_verified:
                try:
                    name = resolve(request.path_info).url_name
                except Resolver404:
                    name = None
                if name not in _EMAIL_VERIFY_ALLOWED:
                    return redirect('email_verification_sent')
        return self.get_response(request)


class SecurityHeadersMiddleware:
    """Add defense-in-depth HTTP headers (CSP, Referrer-Policy, Permissions-Policy)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if getattr(settings, 'SECURITY_CSP', None):
            response['Content-Security-Policy'] = settings.SECURITY_CSP
        response['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        response['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
        return response


class TimezoneMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            try:
                profile = Profile.objects.get(user=request.user)
            except Profile.DoesNotExist:
                # Auto-create a default profile to prevent RelatedObjectDoesNotExist errors
                # (e.g. for users created directly in admin or shell without going through signup form)
                profile = Profile.objects.create(
                    user=request.user,
                    role='parent',  # safe default; owner can be changed in admin or via other flows
                    timezone='America/Chicago',  # Defensive only; real signups use the visible dropdown + JS detection on the signup form so users see/correct the value
                    email_verified=True,  # shell/admin users: don't lock out
                )
            timezone.activate(profile.timezone)
        else:
            timezone.deactivate()

        return self.get_response(request)
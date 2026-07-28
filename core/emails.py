"""
Branded transactional emails (password reset, email verification, etc.).
"""
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.contrib.auth.tokens import default_token_generator
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode

logger = logging.getLogger(__name__)


def _site_base():
    return getattr(settings, 'SITE_BASE_URL', 'https://fusionbeta.com').rstrip('/')


def _from_email():
    return (
        (getattr(settings, 'NOTIFICATION_FROM_EMAIL', None) or '').strip()
        or settings.DEFAULT_FROM_EMAIL
    )


def send_branded_email(
    *,
    to_email,
    subject,
    title,
    message,
    cta_label,
    action_url,
    badge_label='Account',
    category_label='Account',
    accent='#2563eb',
    badge_bg='#eff6ff',
    badge_fg='#1d4ed8',
    footer_hint='Open Fusion to continue.',
    recipient_name='',
    preheader='',
):
    """Send a multipart plain+HTML branded email. Returns True on success."""
    to_email = (to_email or '').strip()
    if not to_email:
        return False

    context = {
        'title': title,
        'message': message,
        'cta_label': cta_label,
        'action_url': action_url,
        'badge_label': badge_label,
        'category_label': category_label,
        'accent': accent,
        'badge_bg': badge_bg,
        'badge_fg': badge_fg,
        'footer_hint': footer_hint,
        'recipient_name': recipient_name,
        'preheader': preheader or message[:140],
        'site_url': _site_base(),
        'notifications_url': f"{_site_base()}{reverse('notifications')}",
    }
    text_body = render_to_string('core/branded_email.txt', context)
    html_body = render_to_string('core/branded_email.html', context)
    try:
        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_body,
            from_email=_from_email(),
            to=[to_email],
        )
        msg.attach_alternative(html_body, 'text/html')
        msg.send(fail_silently=False)
        return True
    except Exception:
        logger.exception('Failed branded email subject=%s to=%s', subject, to_email)
        return False


def make_uid_token(user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return uid, token


def user_from_uid_token(uidb64, token):
    from django.contrib.auth import get_user_model
    User = get_user_model()
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        return None
    if not default_token_generator.check_token(user, token):
        return None
    return user


def send_email_verification(user, *, request=None):
    """Send verify-email link. Best-effort."""
    email = (getattr(user, 'email', None) or '').strip()
    if not email:
        return False
    uid, token = make_uid_token(user)
    path = reverse('verify_email', kwargs={'uidb64': uid, 'token': token})
    if request is not None:
        action_url = request.build_absolute_uri(path)
    else:
        action_url = f"{_site_base()}{path}"
    name = (user.get_full_name() or user.username or '').strip()
    first = name.split()[0] if name else ''
    return send_branded_email(
        to_email=email,
        subject='Fusion: Confirm your email',
        title='Confirm your email address',
        message=(
            'Thanks for joining Fusion. Please confirm this email belongs to you '
            'so we can send invites, RSVPs, and reminders securely.'
        ),
        cta_label='Verify email',
        action_url=action_url,
        badge_label='Email verification',
        category_label='Account',
        accent='#2563eb',
        badge_bg='#eff6ff',
        badge_fg='#1d4ed8',
        footer_hint='This link expires after a period of time for your security.',
        recipient_name=first,
        preheader='Confirm your Fusion email to finish setting up your account.',
    )

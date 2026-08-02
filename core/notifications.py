"""
Central notification helper: in-app Notification row + optional email via Resend.
"""
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse

from .models import Notification, TeamEvent

logger = logging.getLogger(__name__)

# Official email chrome per notification kind (badge + accent + CTA).
# Keys are notification_type, with optional overrides via extra_data.action / title prefix.
_EMAIL_META = {
    'team_event_invitation': {
        'category_label': 'Events',
        'badge_label': 'Event invitation',
        'cta_label': 'Respond to invitation',
        'accent': '#2563eb',
        'badge_bg': '#eff6ff',
        'badge_fg': '#1d4ed8',
        'footer_hint': 'Open Fusion to accept or decline this invitation for your family.',
    },
    'team_event_updated': {
        'category_label': 'Events',
        'badge_label': 'Event update',
        'cta_label': 'View event details',
        'accent': '#2563eb',
        'badge_bg': '#eff6ff',
        'badge_fg': '#1d4ed8',
        'footer_hint': 'Review the latest event details in your Fusion calendar.',
    },
    'team_event_canceled': {
        'category_label': 'Events',
        'badge_label': 'Event canceled',
        'cta_label': 'Open calendar',
        'accent': '#dc2626',
        'badge_bg': '#fef2f2',
        'badge_fg': '#b91c1c',
        'footer_hint': 'This event is no longer on your schedule.',
    },
    'team_event_reminder': {
        'category_label': 'Reminders',
        'badge_label': 'Upcoming event',
        'cta_label': 'View event',
        'accent': '#7c3aed',
        'badge_bg': '#f5f3ff',
        'badge_fg': '#6d28d9',
        'footer_hint': 'A quick reminder so your family stays on track.',
    },
    'roster_request': {
        'category_label': 'Roster',
        'badge_label': 'Roster update',
        'cta_label': 'Review in Fusion',
        'accent': '#0d9488',
        'badge_bg': '#f0fdfa',
        'badge_fg': '#0f766e',
        'footer_hint': 'Roster changes affect who is listed on the team.',
    },
    'team_invite': {
        'category_label': 'Teams',
        'badge_label': 'Team invite',
        'cta_label': 'Review team invite',
        'accent': '#2563eb',
        'badge_bg': '#eff6ff',
        'badge_fg': '#1d4ed8',
        'footer_hint': 'Respond to this team invite from your notifications.',
    },
    'parent_invite': {
        'category_label': 'Family',
        'badge_label': 'Parent invite',
        'cta_label': 'Review family invite',
        'accent': '#4f46e5',
        'badge_bg': '#eef2ff',
        'badge_fg': '#4338ca',
        'footer_hint': 'Family invites let co-parents share kids and calendars.',
    },
    'family_join_request': {
        'category_label': 'Family',
        'badge_label': 'Join request',
        'cta_label': 'Review join request',
        'accent': '#4f46e5',
        'badge_bg': '#eef2ff',
        'badge_fg': '#4338ca',
        'footer_hint': 'Approve or decline this request to join your family.',
    },
    'family_invitation': {
        'category_label': 'Family',
        'badge_label': 'Family invitation',
        'cta_label': 'Open invite',
        'accent': '#4f46e5',
        'badge_bg': '#eef2ff',
        'badge_fg': '#4338ca',
        'footer_hint': 'Open Fusion to respond to this family invitation.',
    },
    'family_invite_accepted': {
        'category_label': 'Family',
        'badge_label': 'Invite accepted',
        'cta_label': 'View family',
        'accent': '#059669',
        'badge_bg': '#ecfdf5',
        'badge_fg': '#047857',
        'footer_hint': 'Your family just grew — open Fusion for details.',
    },
    'family_invite_declined': {
        'category_label': 'Family',
        'badge_label': 'Invite declined',
        'cta_label': 'Open notifications',
        'accent': '#64748b',
        'badge_bg': '#f1f5f9',
        'badge_fg': '#475569',
        'footer_hint': 'No further action is required unless you send a new invite.',
    },
    'general': {
        'category_label': 'Account',
        'badge_label': 'Notification',
        'cta_label': 'Open Fusion',
        'accent': '#2563eb',
        'badge_bg': '#eff6ff',
        'badge_fg': '#1d4ed8',
        'footer_hint': 'Open Fusion for the full details.',
    },
    'account': {
        'category_label': 'Account',
        'badge_label': 'Account update',
        'cta_label': 'Open account',
        'accent': '#2563eb',
        'badge_bg': '#eff6ff',
        'badge_fg': '#1d4ed8',
        'footer_hint': 'Account-related activity on your Fusion profile.',
    },
    'family': {
        'category_label': 'Family',
        'badge_label': 'Family update',
        'cta_label': 'View family',
        'accent': '#4f46e5',
        'badge_bg': '#eef2ff',
        'badge_fg': '#4338ca',
        'footer_hint': 'Something changed in your family on Fusion.',
    },
    'personal_event_conflict': {
        'category_label': 'Schedule',
        'badge_label': 'Schedule conflict',
        'cta_label': 'Resolve in Fusion',
        'accent': '#d97706',
        'badge_bg': '#fffbeb',
        'badge_fg': '#b45309',
        'footer_hint': 'A schedule conflict needs your attention.',
    },
}

# Finer-grained styling when the same notification_type covers several product events.
_ACTION_META_OVERRIDES = {
    'accepted_by_parent': {
        'badge_label': 'New attendance',
        'cta_label': 'View attendance',
        'accent': '#059669',
        'badge_bg': '#ecfdf5',
        'badge_fg': '#047857',
        'footer_hint': 'A parent confirmed attendance for your event.',
    },
    'kid_backed_out': {
        'badge_label': 'Attendance change',
        'cta_label': 'View event',
        'accent': '#d97706',
        'badge_bg': '#fffbeb',
        'badge_fg': '#b45309',
        'footer_hint': 'A player is no longer attending this event.',
    },
    'unregistered_by_parent': {
        'badge_label': 'Attendance change',
        'cta_label': 'View event',
        'accent': '#d97706',
        'badge_bg': '#fffbeb',
        'badge_fg': '#b45309',
        'footer_hint': 'A parent removed player(s) from this event.',
    },
    'removed_by_parent': {
        'badge_label': 'Roster change',
        'cta_label': 'View team',
        'accent': '#d97706',
        'badge_bg': '#fffbeb',
        'badge_fg': '#b45309',
        'footer_hint': 'A parent removed a player from your team roster.',
    },
    'removed_by_owner': {
        'badge_label': 'Removed from roster',
        'cta_label': 'View teams',
        'accent': '#dc2626',
        'badge_bg': '#fef2f2',
        'badge_fg': '#b91c1c',
        'footer_hint': 'A team owner removed your player from the roster.',
    },
}


def _user_owns_team_event(team_event, user):
    try:
        return team_event.team.organization.owner_id == user.id
    except AttributeError:
        return False


def build_notification_url(notification, *, base_url=None):
    """Full HTTPS link for the notification action (marks read via ?read=)."""
    base = (base_url or getattr(settings, 'SITE_BASE_URL', 'https://fusionbeta.com')).rstrip('/')
    extra = notification.extra_data or {}
    ntype = notification.notification_type
    user = notification.user

    if ntype == 'team_event_updated':
        team_event_id = extra.get('team_event_id') or extra.get('event_id')
        if team_event_id:
            try:
                te = TeamEvent.objects.select_related('team__organization').get(id=team_event_id)
                if _user_owns_team_event(te, user):
                    path = reverse('team_event_detail', args=[team_event_id])
                else:
                    path = reverse('review_team_event_update', args=[team_event_id])
            except TeamEvent.DoesNotExist:
                path = reverse('event_list')
        else:
            path = reverse('event_list')
    elif ntype == 'team_event_invitation':
        invitation_id = extra.get('invitation_id') or extra.get('team_event_id')
        path = (
            reverse('team_event_kid_selection', args=[invitation_id])
            if invitation_id else reverse('notifications')
        )
    elif ntype == 'roster_request':
        invite_id = extra.get('invite_id')
        action = extra.get('action')
        if invite_id and action not in ('removed_by_parent', 'removed_by_owner'):
            path = reverse('review_roster_request', args=[invite_id])
        elif action == 'removed_by_owner':
            path = reverse('parent_teams')
        elif extra.get('team_id'):
            try:
                path = reverse('team_detail', args=[extra['team_id']])
            except Exception:
                path = reverse('notifications')
        else:
            path = reverse('notifications')
    elif ntype == 'team_invite':
        invite_id = extra.get('invite_id')
        path = (
            reverse('team_invite_response', args=[invite_id])
            if invite_id else reverse('notifications')
        )
    elif ntype in ('family_invite', 'parent_invite', 'family_join_request'):
        invite_id = extra.get('invite_id')
        path = (
            reverse('family_invite_response', args=[invite_id])
            if invite_id else reverse('notifications')
        )
    elif ntype in ('family_invite_accepted', 'family_invite_declined'):
        family_id = extra.get('family_id')
        path = (
            reverse('family_detail', args=[family_id])
            if family_id else reverse('notifications')
        )
    elif ntype in ('team_event_canceled', 'team_event_reminder'):
        team_event_id = extra.get('team_event_id')
        if ntype == 'team_event_reminder' and team_event_id:
            try:
                te = TeamEvent.objects.select_related('team__organization').get(id=team_event_id)
                if _user_owns_team_event(te, user):
                    path = reverse('team_event_detail', args=[team_event_id])
                else:
                    path = reverse('event_list')
            except TeamEvent.DoesNotExist:
                path = reverse('event_list')
        else:
            path = reverse('event_list')
    elif extra.get('personal_event_id') and extra.get('action') == 'reminder':
        path = reverse('event_list')
    else:
        path = reverse('notifications')

    separator = '&' if '?' in path else '?'
    return f"{base}{path}{separator}read={notification.id}"


def _recipient_display_name(user):
    full = (user.get_full_name() or '').strip()
    if full:
        return full.split()[0]
    return (user.username or 'there').strip() or 'there'


def email_meta_for_notification(notification):
    """Return branding fields for the official HTML/text email templates."""
    ntype = notification.notification_type or 'general'
    extra = notification.extra_data or {}
    title = (notification.title or '').strip()

    meta = dict(_EMAIL_META.get(ntype) or _EMAIL_META['general'])

    action = extra.get('action')
    if action and action in _ACTION_META_OVERRIDES:
        meta.update(_ACTION_META_OVERRIDES[action])
    else:
        # Title-based overrides when action is not set (legacy rows).
        lower_title = title.lower()
        if ntype == 'team_event_updated' and lower_title.startswith('new attendance'):
            meta.update(_ACTION_META_OVERRIDES['accepted_by_parent'])
        elif ntype == 'team_event_updated' and lower_title.startswith('attendance change'):
            meta.update(_ACTION_META_OVERRIDES['kid_backed_out'])
        elif ntype == 'roster_request' and lower_title.startswith('roster request'):
            meta.update({
                'badge_label': 'Roster request',
                'cta_label': 'Review request',
                'footer_hint': 'A parent is waiting for your decision on this roster request.',
            })
        elif ntype == 'roster_request' and lower_title.startswith('roster change'):
            meta.update(_ACTION_META_OVERRIDES['removed_by_parent'])
        elif ntype == 'roster_request' and lower_title.startswith('removed from roster'):
            meta.update(_ACTION_META_OVERRIDES['removed_by_owner'])
        elif ntype == 'team_event_invitation' and lower_title.startswith('training'):
            meta.update({
                'badge_label': 'Training invitation',
                'cta_label': 'Respond to training invite',
                'footer_hint': 'Select which players will attend this training session.',
            })

    return meta


def build_email_context(user, notification, *, action_url=None):
    """Context dict shared by HTML and plain-text notification emails."""
    base = getattr(settings, 'SITE_BASE_URL', 'https://fusionbeta.com').rstrip('/')
    meta = email_meta_for_notification(notification)
    url = action_url or build_notification_url(notification)
    message = (notification.message or '').strip()
    title = (notification.title or 'Fusion notification').strip()
    preheader = message[:140] if message else title

    return {
        'title': title,
        'message': message,
        'action_url': url,
        'preheader': preheader,
        'recipient_name': _recipient_display_name(user),
        'site_url': base,
        'notifications_url': f"{base}{reverse('notifications')}",
        'category_label': meta['category_label'],
        'badge_label': meta['badge_label'],
        'cta_label': meta['cta_label'],
        'accent': meta['accent'],
        'badge_bg': meta['badge_bg'],
        'badge_fg': meta['badge_fg'],
        'footer_hint': meta['footer_hint'],
        'notification_type': notification.notification_type,
    }


def send_notification_email(user, notification):
    """Send a transactional email for a notification. Best-effort; never raises."""
    try:
        # Always re-read email from DB — related owners can be stale/partial instances.
        from django.contrib.auth import get_user_model
        User = get_user_model()
        fresh = (
            User.objects.filter(pk=getattr(user, 'pk', None))
            .only('id', 'email', 'first_name', 'last_name', 'username')
            .first()
        )
        if fresh is not None:
            user = fresh

        email = (getattr(user, 'email', None) or '').strip()
        if not email:
            logger.warning(
                'Skipping notification email for user_id=%s type=%s (empty email on User)',
                getattr(user, 'pk', None),
                getattr(notification, 'notification_type', None),
            )
            return False

        base = getattr(settings, 'SITE_BASE_URL', 'https://fusionbeta.com').rstrip('/')
        try:
            action_url = build_notification_url(notification)
        except Exception:
            logger.exception(
                'build_notification_url failed type=%s notif_id=%s; using notifications fallback',
                getattr(notification, 'notification_type', None),
                getattr(notification, 'pk', None),
            )
            action_url = f"{base}/notifications/?read={notification.id}"

        try:
            context = build_email_context(user, notification, action_url=action_url)
            text_body = render_to_string('core/notification_email.txt', context)
            html_body = render_to_string('core/notification_email.html', context)
        except Exception:
            logger.exception('Notification email template render failed; using plain text fallback')
            text_body = (
                f"{notification.title}\n\n{notification.message}\n\n"
                f"Open in Fusion:\n{action_url}\n"
            )
            html_body = (
                f"<p><strong>{notification.title}</strong></p>"
                f"<p>{notification.message}</p>"
                f'<p><a href="{action_url}">View in Fusion</a></p>'
            )

        subject = f"Fusion: {notification.title}"
        from_email = (
            (settings.NOTIFICATION_FROM_EMAIL or '').strip()
            or (settings.DEFAULT_FROM_EMAIL or '').strip()
            or 'notifications@mail.fusionbeta.com'
        )
        send_mail(
            subject=subject,
            message=text_body,
            from_email=from_email,
            recipient_list=[email],
            html_message=html_body,
            fail_silently=False,
        )
        logger.info(
            'Sent notification email type=%s to user=%s to=%s from=%s',
            notification.notification_type,
            user.pk,
            email,
            from_email,
        )
        return True
    except Exception:
        logger.exception(
            'Failed to send notification email type=%s to user=%s',
            getattr(notification, 'notification_type', None),
            getattr(user, 'pk', None),
        )
        return False


def notify_user(user, *, title, message, notification_type, extra_data=None):
    """Create an in-app notification and email the user when possible."""
    try:
        from django.contrib.auth import get_user_model
        User = get_user_model()
        if getattr(user, 'pk', None):
            user = User.objects.get(pk=user.pk)
    except Exception:
        pass

    notification = Notification.objects.create(
        user=user,
        title=title,
        message=message,
        notification_type=notification_type,
        extra_data=extra_data or {},
    )
    send_notification_email(user, notification)
    return notification


def notify_user_get_or_create(user, *, notification_type, defaults, **lookup):
    """
    get_or_create wrapper that emails only when a new notification row is created.

    JSONField lookups (extra_data__team_event_id) can miss matches across int/str
    types on some DBs — we do an explicit existence check first when that key is used.
    """
    event_id = lookup.get('extra_data__team_event_id')
    if event_id is not None:
        existing = (
            Notification.objects.filter(
                user=user,
                notification_type=notification_type,
            )
            .filter(
                # Match int or string form of the event id in JSON
                Q(extra_data__team_event_id=event_id)
                | Q(extra_data__team_event_id=str(event_id))
            )
            .order_by('id')
            .first()
        )
        if existing is not None:
            return existing, False

    notification, created = Notification.objects.get_or_create(
        user=user,
        notification_type=notification_type,
        defaults=defaults,
        **lookup,
    )
    if created:
        send_notification_email(user, notification)
    return notification, created
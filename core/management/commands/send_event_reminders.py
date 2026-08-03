"""
Send in-app + email reminders for events starting within the next 24 hours.

Run on a schedule (recommended hourly or daily on Railway cron):

    python manage.py send_event_reminders

Each parent is reminded once per team event (deduped via notification type + event id).
Owners/organizers are reminded separately (also once per event).
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from core.models import Event, Notification, TeamEvent, TeamEventAttendance
from core.notifications import notify_user, notify_user_get_or_create

User = get_user_model()


class Command(BaseCommand):
    help = 'Send reminders for team and personal events starting within the next 24 hours.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--hours',
            type=int,
            default=24,
            help='Look-ahead window in hours (default: 24).',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Log what would be sent without creating notifications/emails.',
        )

    def handle(self, *args, **options):
        hours = max(1, options['hours'])
        dry_run = options['dry_run']
        now = timezone.now()
        window_end = now + timedelta(hours=hours)

        team_sent = self._remind_team_events(now, window_end, dry_run)
        personal_sent = self._remind_personal_events(now, window_end, dry_run)

        self.stdout.write(
            self.style.SUCCESS(
                f"Reminders done: team={team_sent}, personal={personal_sent}, "
                f"window={hours}h, dry_run={dry_run}"
            )
        )

    def _already_reminded(self, user_id, event_id):
        """True if this user already has a reminder notification for this team event."""
        return Notification.objects.filter(
            user_id=user_id,
            notification_type='team_event_reminder',
        ).filter(
            Q(extra_data__team_event_id=event_id)
            | Q(extra_data__team_event_id=str(event_id))
        ).exists()

    def _resolve_owner(self, event):
        """Org owner for team-linked events, else created_by. Fresh User row with email."""
        owner_id = None
        try:
            if event.team_id:
                owner_id = (
                    TeamEvent.objects.filter(pk=event.pk)
                    .values_list('team__organization__owner_id', flat=True)
                    .first()
                )
        except Exception:
            owner_id = None
        if not owner_id:
            owner_id = event.created_by_id
        if not owner_id:
            return None
        return User.objects.filter(pk=owner_id).only(
            'id', 'email', 'username', 'first_name', 'last_name'
        ).first()

    def _remind_team_events(self, now, window_end, dry_run):
        events = (
            TeamEvent.objects.filter(
                start_time__gt=now,
                start_time__lte=window_end,
            )
            .select_related('team', 'team__organization', 'team__organization__owner', 'created_by')
            .order_by('start_time')
        )
        sent = 0
        for event in events:
            when = timezone.localtime(event.start_time).strftime('%a %b %d at %I:%M %p')
            location = (event.location or '').strip()
            place = f" at {location}" if location else ""
            attendances = (
                TeamEventAttendance.objects.filter(
                    team_event=event,
                    status='accepted',
                )
                .select_related('kid__parent')
            )
            # One reminder per parent (multiple kids on same event)
            parents = {}
            for att in attendances:
                parent = att.kid.parent
                if not parent:
                    continue
                parents.setdefault(parent.id, {'user': parent, 'kids': []})
                name = (att.kid.first_name or '').strip() or 'your child'
                if name not in parents[parent.id]['kids']:
                    parents[parent.id]['kids'].append(name)

            for entry in parents.values():
                user = entry['user']
                kids_str = ', '.join(entry['kids'])
                title = f"Reminder: {event.name}"
                message = (
                    f"{event.name} is coming up {when}{place}. "
                    f"Players: {kids_str}."
                )
                if dry_run:
                    self.stdout.write(
                        f"[dry-run] parent event_id={event.id} user={user.pk} email={user.email!r}"
                    )
                    sent += 1
                    continue
                if self._already_reminded(user.id, event.id):
                    continue
                notify_user(
                    user=user,
                    title=title,
                    message=message,
                    notification_type='team_event_reminder',
                    extra_data={
                        'team_event_id': event.id,
                        'action': 'reminder',
                    },
                )
                sent += 1

            # Always attempt owner/organizer reminder (separate from parent list)
            owner = self._resolve_owner(event)
            if not owner:
                self.stdout.write(
                    self.style.WARNING(
                        f"event_id={event.id} name={event.name!r}: no owner/created_by found"
                    )
                )
                continue

            if self._already_reminded(owner.id, event.id):
                self.stdout.write(
                    f"event_id={event.id}: owner user_id={owner.id} already reminded — skip"
                )
                continue

            accepted_count = TeamEventAttendance.objects.filter(
                team_event=event, status='accepted'
            ).count()
            title = f"Reminder: {event.name}"
            message = (
                f"Your event '{event.name}' is coming up {when}{place}. "
                f"{accepted_count} player(s) accepted so far."
            )
            owner_email = (owner.email or '').strip()
            if dry_run:
                self.stdout.write(
                    f"[dry-run] owner event_id={event.id} user_id={owner.id} email={owner_email!r}"
                )
                sent += 1
                continue

            if not owner_email:
                self.stdout.write(
                    self.style.WARNING(
                        f"event_id={event.id}: owner user_id={owner.id} username={owner.username!r} "
                        f"has EMPTY email — in-app only if we create notif; skipping email path"
                    )
                )
            else:
                self.stdout.write(
                    f"event_id={event.id}: sending owner reminder user_id={owner.id} to={owner_email}"
                )

            # Use notify_user (always creates + attempts email) after explicit dedupe above
            notify_user(
                user=owner,
                title=title,
                message=message,
                notification_type='team_event_reminder',
                extra_data={
                    'team_event_id': event.id,
                    'action': 'reminder_owner',
                },
            )
            sent += 1
        return sent

    def _remind_personal_events(self, now, window_end, dry_run):
        events = (
            Event.objects.filter(
                start_time__gt=now,
                start_time__lte=window_end,
            )
            .prefetch_related('kids', 'attending_parents', 'kids__parent')
            .order_by('start_time')
        )
        sent = 0
        for event in events:
            when = timezone.localtime(event.start_time).strftime('%a %b %d at %I:%M %p')
            location = (event.location or '').strip()
            place = f" at {location}" if location else ""

            recipients = {}
            if event.created_by_id:
                recipients[event.created_by_id] = event.created_by
            for parent in event.attending_parents.all():
                recipients[parent.id] = parent
            for kid in event.kids.all():
                if kid.parent_id:
                    recipients[kid.parent_id] = kid.parent

            for user in recipients.values():
                if not user:
                    continue
                title = f"Reminder: {event.name}"
                message = f"{event.name} is coming up {when}{place}."
                if dry_run:
                    self.stdout.write(f"[dry-run] personal event id={event.id} -> user={user.pk}")
                    sent += 1
                    continue
                already = Notification.objects.filter(
                    user=user,
                    notification_type='general',
                    extra_data__personal_event_id=event.id,
                    extra_data__action='reminder',
                ).exists()
                if already:
                    continue
                notify_user(
                    user=user,
                    title=title,
                    message=message,
                    notification_type='general',
                    extra_data={
                        'personal_event_id': event.id,
                        'action': 'reminder',
                    },
                )
                sent += 1
        return sent

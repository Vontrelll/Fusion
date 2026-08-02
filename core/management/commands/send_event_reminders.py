"""
Send in-app + email reminders for events starting within the next 24 hours.

Run on a schedule (recommended hourly or daily on Railway cron):

    python manage.py send_event_reminders

Each parent is reminded once per team event (deduped via notification type + event id).
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from core.models import Event, Notification, TeamEvent, TeamEventAttendance
from core.notifications import notify_user_get_or_create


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
                    self.stdout.write(f"[dry-run] team event id={event.id} -> user={user.pk}")
                    sent += 1
                    continue
                _, created = notify_user_get_or_create(
                    user=user,
                    notification_type='team_event_reminder',
                    extra_data__team_event_id=event.id,
                    defaults={
                        'title': title,
                        'message': message,
                        'extra_data': {
                            'team_event_id': event.id,
                            'action': 'reminder',
                        },
                    },
                )
                if created:
                    sent += 1

            # Also remind the owner/organizer (not just parents)
            owner = None
            try:
                if event.team_id and event.team.organization_id:
                    owner = event.team.organization.owner
            except Exception:
                owner = None
            if owner is None:
                owner = event.created_by
            if owner and owner.id not in parents:
                accepted_count = TeamEventAttendance.objects.filter(
                    team_event=event, status='accepted'
                ).count()
                title = f"Reminder: {event.name}"
                message = (
                    f"Your event '{event.name}' is coming up {when}{place}. "
                    f"{accepted_count} player(s) accepted so far."
                )
                if dry_run:
                    self.stdout.write(f"[dry-run] team event id={event.id} -> owner={owner.pk}")
                    sent += 1
                    continue
                _, created = notify_user_get_or_create(
                    user=owner,
                    notification_type='team_event_reminder',
                    extra_data__team_event_id=event.id,
                    defaults={
                        'title': title,
                        'message': message,
                        'extra_data': {
                            'team_event_id': event.id,
                            'action': 'reminder_owner',
                        },
                    },
                )
                if created:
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
                # Use general + extra_data event_id for personal (no dedicated type in choices required)
                already = Notification.objects.filter(
                    user=user,
                    notification_type='general',
                    extra_data__personal_event_id=event.id,
                    extra_data__action='reminder',
                ).exists()
                if already:
                    continue
                from core.notifications import notify_user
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

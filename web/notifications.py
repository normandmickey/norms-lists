import calendar
from datetime import datetime, time, timedelta

from django.db.models import Sum
from django.utils import timezone

from .agentmail import AgentMailError, send_agentmail_message
from .models import Client, InventoryItem, Job, NotificationRule, NotificationRun, Task


def compute_next_run(rule, reference=None):
    if not rule.enabled:
        return None
    now = timezone.localtime(reference or timezone.now())
    send_time = rule.send_time or time(hour=9, minute=0)
    tz = timezone.get_current_timezone()

    if rule.schedule_type == NotificationRule.ScheduleType.ONCE:
        if not rule.run_on_date or rule.last_sent_at:
            return None
        candidate = timezone.make_aware(datetime.combine(rule.run_on_date, send_time), tz)
        return candidate if candidate >= now else None

    if rule.schedule_type == NotificationRule.ScheduleType.DAILY:
        candidate = timezone.make_aware(datetime.combine(now.date(), send_time), tz)
        if candidate <= now:
            candidate += timedelta(days=1)
        return candidate

    if rule.schedule_type == NotificationRule.ScheduleType.WEEKLY:
        weekday = 0 if rule.weekday in (None, '') else int(rule.weekday)
        days_ahead = (weekday - now.weekday()) % 7
        candidate_date = now.date() + timedelta(days=days_ahead)
        candidate = timezone.make_aware(datetime.combine(candidate_date, send_time), tz)
        if candidate <= now:
            candidate += timedelta(days=7)
        return candidate

    if rule.schedule_type == NotificationRule.ScheduleType.MONTHLY:
        day = max(1, min(int(rule.day_of_month or 1), 31))
        year = now.year
        month = now.month

        def candidate_for(year_value, month_value):
            last_day = calendar.monthrange(year_value, month_value)[1]
            chosen_day = min(day, last_day)
            return timezone.make_aware(datetime(year_value, month_value, chosen_day, send_time.hour, send_time.minute, send_time.second), tz)

        candidate = candidate_for(year, month)
        if candidate <= now:
            if month == 12:
                year += 1
                month = 1
            else:
                month += 1
            candidate = candidate_for(year, month)
        return candidate

    return None


def sync_rule_schedule(rule, reference=None, save=True):
    rule.next_run_at = compute_next_run(rule, reference=reference)
    if save:
        rule.save(update_fields=['next_run_at', 'updated_at'])
    return rule.next_run_at


def build_notification_context(rule):
    today = timezone.localdate()
    due_soon = today + timedelta(days=7)
    task_total = Task.objects.count()
    open_tasks = Task.objects.filter(is_complete=False).count()
    completed_tasks = task_total - open_tasks
    context = {
        'project_name': 'List Manager',
        'generated_at': timezone.localtime().strftime('%Y-%m-%d %H:%M %Z'),
        'resource_type': rule.resource_type,
        'resource_label': rule.get_resource_type_display(),
        'inventory_total_items': InventoryItem.objects.count(),
    }
    inventory_total_units = InventoryItem.objects.aggregate(total=Sum('quantity')).get('total') or 0
    context.update({
        'inventory_total_units': inventory_total_units,
        'inventory_low_stock': InventoryItem.objects.filter(quantity__lte=5).count(),
        'inventory_out_of_stock': InventoryItem.objects.filter(quantity__lte=0).count(),
        'jobs_total': Job.objects.count(),
        'jobs_due_soon': Job.objects.filter(due_date__isnull=False, due_date__gte=today, due_date__lte=due_soon).count(),
        'jobs_overdue': Job.objects.filter(due_date__isnull=False, due_date__lt=today).count(),
        'tasks_total': task_total,
        'tasks_open': open_tasks,
        'tasks_completed': completed_tasks,
        'tasks_overdue': Task.objects.filter(is_complete=False, due_date__isnull=False, due_date__lt=today).count(),
        'clients_total': Client.objects.count(),
        'clients_in_progress': Client.objects.filter(in_progress=True).count(),
        'clients_missing_email': Client.objects.filter(email='').count(),
    })
    return context


def default_subject(rule):
    return f'{rule.get_resource_type_display()} update · {{generated_at}}'


def default_body(rule, context):
    bodies = {
        NotificationRule.ResourceType.INVENTORY: (
            'Inventory summary for {project_name}\n'
            '- Items: {inventory_total_items}\n'
            '- Units in stock: {inventory_total_units}\n'
            '- Low stock: {inventory_low_stock}\n'
            '- Out of stock: {inventory_out_of_stock}\n'
            'Generated: {generated_at}'
        ),
        NotificationRule.ResourceType.JOBS: (
            'Jobs summary for {project_name}\n'
            '- Total jobs: {jobs_total}\n'
            '- Due soon: {jobs_due_soon}\n'
            '- Overdue: {jobs_overdue}\n'
            'Generated: {generated_at}'
        ),
        NotificationRule.ResourceType.TASKS: (
            'Tasks summary for {project_name}\n'
            '- Total tasks: {tasks_total}\n'
            '- Open: {tasks_open}\n'
            '- Completed: {tasks_completed}\n'
            '- Overdue: {tasks_overdue}\n'
            'Generated: {generated_at}'
        ),
        NotificationRule.ResourceType.CLIENTS: (
            'Clients summary for {project_name}\n'
            '- Total clients: {clients_total}\n'
            '- In progress: {clients_in_progress}\n'
            '- Missing email: {clients_missing_email}\n'
            'Generated: {generated_at}'
        ),
        NotificationRule.ResourceType.REPORTS: (
            'Operations summary for {project_name}\n'
            '- Inventory items: {inventory_total_items}\n'
            '- Jobs overdue: {jobs_overdue}\n'
            '- Tasks open: {tasks_open}\n'
            '- Clients in progress: {clients_in_progress}\n'
            'Generated: {generated_at}'
        ),
    }
    template = bodies.get(rule.resource_type, bodies[NotificationRule.ResourceType.REPORTS])
    return template.format(**context)


def render_notification(rule):
    context = build_notification_context(rule)
    subject_template = rule.subject_template or default_subject(rule)
    body_template = rule.body_template or default_body(rule, context)
    return context, subject_template.format(**context), body_template.format(**context)


def run_rule(rule, force=False):
    now = timezone.now()
    if not force and (not rule.enabled or (rule.next_run_at and rule.next_run_at > now)):
        return NotificationRun.objects.create(rule=rule, status=NotificationRun.Status.SKIPPED, detail='Rule not due yet.')

    try:
        context, subject, body = render_notification(rule)
        response = send_agentmail_message(
            to=rule.recipient_email,
            subject=subject,
            text=body,
            labels=['notification-rule', rule.resource_type],
        )
        rule.last_sent_at = now
        rule.last_error = ''
        rule.next_run_at = compute_next_run(rule, reference=now + timedelta(seconds=1))
        rule.save(update_fields=['last_sent_at', 'last_error', 'next_run_at', 'updated_at'])
        return NotificationRun.objects.create(rule=rule, status=NotificationRun.Status.SENT, detail=str(response)[:2000])
    except AgentMailError as exc:
        rule.last_error = str(exc)
        rule.next_run_at = compute_next_run(rule, reference=now + timedelta(seconds=1))
        rule.save(update_fields=['last_error', 'next_run_at', 'updated_at'])
        return NotificationRun.objects.create(rule=rule, status=NotificationRun.Status.FAILED, detail=str(exc))


def run_due_rules(reference=None):
    now = reference or timezone.now()
    for rule in NotificationRule.objects.filter(enabled=True, next_run_at__isnull=True):
        sync_rule_schedule(rule, reference=now, save=True)
    results = []
    for rule in NotificationRule.objects.filter(enabled=True, next_run_at__isnull=False, next_run_at__lte=now).order_by('next_run_at'):
        results.append(run_rule(rule))
    return results

from pathlib import Path

from django.db import models
from django.utils.text import slugify


class InventoryItem(models.Model):
    name = models.CharField(max_length=255)
    sku = models.CharField(max_length=120, blank=True)
    quantity = models.IntegerField(default=0)
    location = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    extra_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def attachment_count(self):
        return self.attachments.count()

    def get_extra_value(self, key, default=''):
        return (self.extra_data or {}).get(key, default)


class Job(models.Model):
    title = models.CharField(max_length=255)
    client = models.CharField(max_length=255, blank=True)
    owner = models.CharField(max_length=255, blank=True)
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    extra_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['title']

    def __str__(self):
        return self.title

    @property
    def attachment_count(self):
        return self.attachments.count()

    def get_extra_value(self, key, default=''):
        return (self.extra_data or {}).get(key, default)


class Task(models.Model):
    title = models.CharField(max_length=255)
    job = models.CharField(max_length=255, blank=True)
    assignee = models.CharField(max_length=255, blank=True)
    due_date = models.DateField(null=True, blank=True)
    is_complete = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    extra_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['title']

    def __str__(self):
        return self.title

    @property
    def attachment_count(self):
        return self.attachments.count()

    def get_extra_value(self, key, default=''):
        return (self.extra_data or {}).get(key, default)


class Client(models.Model):
    name = models.CharField(max_length=255)
    primary_contact = models.CharField(max_length=255, blank=True)
    email = models.EmailField(blank=True)
    status = models.CharField(max_length=120, blank=True)
    in_progress = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    extra_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def attachment_count(self):
        return self.attachments.count()

    def get_extra_value(self, key, default=''):
        return (self.extra_data or {}).get(key, default)


class AttachmentBase(models.Model):
    label = models.CharField(max_length=255, blank=True)
    file = models.FileField(upload_to='attachments/%Y/%m/%d/')
    original_filename = models.CharField(max_length=255, blank=True)
    content_type = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        ordering = ['-uploaded_at']

    def save(self, *args, **kwargs):
        if self.file and not self.original_filename:
            self.original_filename = Path(self.file.name).name
        super().save(*args, **kwargs)

    @property
    def display_name(self):
        return self.label or self.original_filename or Path(self.file.name).name

    def __str__(self):
        return self.display_name


class InventoryAttachment(AttachmentBase):
    record = models.ForeignKey(InventoryItem, on_delete=models.CASCADE, related_name='attachments')


class JobAttachment(AttachmentBase):
    record = models.ForeignKey(Job, on_delete=models.CASCADE, related_name='attachments')


class TaskAttachment(AttachmentBase):
    record = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='attachments')


class ClientAttachment(AttachmentBase):
    record = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='attachments')


class ResourceField(models.Model):
    class ResourceType(models.TextChoices):
        INVENTORY = 'inventory', 'Inventory'
        JOBS = 'jobs', 'Jobs'
        TASKS = 'tasks', 'Tasks'
        CLIENTS = 'clients', 'Clients'

    class FieldType(models.TextChoices):
        TEXT = 'text', 'Short text'
        TEXTAREA = 'textarea', 'Long text'
        NUMBER = 'number', 'Number'
        DATE = 'date', 'Date'
        BOOLEAN = 'boolean', 'Yes / No'

    resource_type = models.CharField(max_length=20, choices=ResourceType.choices)
    label = models.CharField(max_length=255)
    key = models.SlugField(max_length=80)
    field_type = models.CharField(max_length=20, choices=FieldType.choices, default=FieldType.TEXT)
    help_text = models.CharField(max_length=255, blank=True)
    is_visible = models.BooleanField(default=True)
    show_in_list = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['resource_type', 'sort_order', 'label']
        unique_together = [('resource_type', 'key')]

    def save(self, *args, **kwargs):
        if not self.key:
            self.key = slugify(self.label).replace('-', '_')[:80]
        else:
            self.key = slugify(self.key).replace('-', '_')[:80]
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.get_resource_type_display()}: {self.label}'


class FormTemplate(models.Model):
    class ResourceType(models.TextChoices):
        INVENTORY = 'inventory', 'Inventory'
        JOBS = 'jobs', 'Jobs'
        TASKS = 'tasks', 'Tasks'
        CLIENTS = 'clients', 'Clients'

    name = models.CharField(max_length=255)
    resource_type = models.CharField(max_length=20, choices=ResourceType.choices)
    title = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    success_message = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class FormFieldMapping(models.Model):
    class SourceKind(models.TextChoices):
        BASE = 'base', 'Base field'
        CUSTOM = 'custom', 'Custom field'

    form_template = models.ForeignKey(FormTemplate, on_delete=models.CASCADE, related_name='field_mappings')
    source_kind = models.CharField(max_length=20, choices=SourceKind.choices, default=SourceKind.BASE)
    source_key = models.CharField(max_length=80)
    label_override = models.CharField(max_length=255, blank=True)
    help_text_override = models.CharField(max_length=255, blank=True)
    required = models.BooleanField(default=False)
    is_visible = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'id']
        unique_together = [('form_template', 'source_kind', 'source_key')]

    def __str__(self):
        return f'{self.form_template.name}: {self.source_key}'


class PdfTemplate(models.Model):
    class ResourceType(models.TextChoices):
        INVENTORY = 'inventory', 'Inventory'
        JOBS = 'jobs', 'Jobs'
        TASKS = 'tasks', 'Tasks'
        CLIENTS = 'clients', 'Clients'

    name = models.CharField(max_length=255)
    resource_type = models.CharField(max_length=20, choices=ResourceType.choices)
    file = models.FileField(upload_to='pdf_templates/%Y/%m/%d/')
    original_filename = models.CharField(max_length=255, blank=True)
    detected_fields = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def save(self, *args, **kwargs):
        if self.file:
            self.original_filename = Path(self.file.name).name
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class PdfFieldMapping(models.Model):
    class SourceKind(models.TextChoices):
        BASE = 'base', 'Base field'
        CUSTOM = 'custom', 'Custom field'

    class FormatHint(models.TextChoices):
        TEXT = 'text', 'Plain text'
        DATE = 'date', 'Date'
        YES_NO = 'yes_no', 'Yes / No'

    pdf_template = models.ForeignKey(PdfTemplate, on_delete=models.CASCADE, related_name='field_mappings')
    pdf_field_name = models.CharField(max_length=255)
    source_kind = models.CharField(max_length=20, choices=SourceKind.choices, default=SourceKind.BASE)
    source_key = models.CharField(max_length=80)
    format_hint = models.CharField(max_length=20, choices=FormatHint.choices, default=FormatHint.TEXT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['pdf_field_name']
        unique_together = [('pdf_template', 'pdf_field_name')]

    def __str__(self):
        return f'{self.pdf_template.name}: {self.pdf_field_name}'


class NotificationRule(models.Model):
    class ResourceType(models.TextChoices):
        INVENTORY = 'inventory', 'Inventory'
        JOBS = 'jobs', 'Jobs'
        TASKS = 'tasks', 'Tasks'
        CLIENTS = 'clients', 'Clients'
        REPORTS = 'reports', 'Reports summary'

    class ScheduleType(models.TextChoices):
        ONCE = 'once', 'One time'
        DAILY = 'daily', 'Daily'
        WEEKLY = 'weekly', 'Weekly'
        MONTHLY = 'monthly', 'Monthly'

    class Weekday(models.IntegerChoices):
        MONDAY = 0, 'Monday'
        TUESDAY = 1, 'Tuesday'
        WEDNESDAY = 2, 'Wednesday'
        THURSDAY = 3, 'Thursday'
        FRIDAY = 4, 'Friday'
        SATURDAY = 5, 'Saturday'
        SUNDAY = 6, 'Sunday'

    name = models.CharField(max_length=255)
    resource_type = models.CharField(max_length=20, choices=ResourceType.choices, default=ResourceType.REPORTS)
    recipient_email = models.EmailField()
    subject_template = models.CharField(max_length=255, blank=True)
    body_template = models.TextField(blank=True)
    schedule_type = models.CharField(max_length=20, choices=ScheduleType.choices, default=ScheduleType.DAILY)
    run_on_date = models.DateField(null=True, blank=True)
    send_time = models.TimeField(null=True, blank=True)
    weekday = models.PositiveSmallIntegerField(choices=Weekday.choices, null=True, blank=True)
    day_of_month = models.PositiveSmallIntegerField(null=True, blank=True)
    enabled = models.BooleanField(default=True)
    next_run_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class NotificationRun(models.Model):
    class Status(models.TextChoices):
        SENT = 'sent', 'Sent'
        FAILED = 'failed', 'Failed'
        SKIPPED = 'skipped', 'Skipped'

    rule = models.ForeignKey(NotificationRule, on_delete=models.CASCADE, related_name='runs')
    status = models.CharField(max_length=20, choices=Status.choices)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.rule.name} ({self.status})'

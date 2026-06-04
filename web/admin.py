from django.contrib import admin

from .models import Client, ClientAttachment, FormFieldMapping, FormTemplate, InventoryAttachment, InventoryItem, Job, JobAttachment, NotificationRule, NotificationRun, PdfFieldMapping, PdfTemplate, ResourceField, Task, TaskAttachment


@admin.register(InventoryItem)
class InventoryItemAdmin(admin.ModelAdmin):
    list_display = ['name', 'sku', 'quantity', 'location', 'status']
    search_fields = ['name', 'sku', 'location', 'status', 'notes']


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ['title', 'client', 'owner', 'due_date', 'status']
    search_fields = ['title', 'client', 'owner', 'status', 'notes']


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ['title', 'job', 'assignee', 'due_date', 'is_complete']
    search_fields = ['title', 'job', 'assignee', 'notes']


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ['name', 'primary_contact', 'email', 'status', 'in_progress']
    search_fields = ['name', 'primary_contact', 'email', 'status', 'notes']


@admin.register(InventoryAttachment)
class InventoryAttachmentAdmin(admin.ModelAdmin):
    list_display = ['display_name', 'record', 'content_type', 'uploaded_at']
    search_fields = ['label', 'original_filename', 'content_type', 'notes', 'record__name']


@admin.register(JobAttachment)
class JobAttachmentAdmin(admin.ModelAdmin):
    list_display = ['display_name', 'record', 'content_type', 'uploaded_at']
    search_fields = ['label', 'original_filename', 'content_type', 'notes', 'record__title']


@admin.register(TaskAttachment)
class TaskAttachmentAdmin(admin.ModelAdmin):
    list_display = ['display_name', 'record', 'content_type', 'uploaded_at']
    search_fields = ['label', 'original_filename', 'content_type', 'notes', 'record__title']


@admin.register(ClientAttachment)
class ClientAttachmentAdmin(admin.ModelAdmin):
    list_display = ['display_name', 'record', 'content_type', 'uploaded_at']
    search_fields = ['label', 'original_filename', 'content_type', 'notes', 'record__name']


@admin.register(ResourceField)
class ResourceFieldAdmin(admin.ModelAdmin):
    list_display = ['label', 'resource_type', 'field_type', 'is_visible', 'show_in_list', 'sort_order']
    list_filter = ['resource_type', 'field_type', 'is_visible', 'show_in_list']
    search_fields = ['label', 'key', 'help_text']


@admin.register(FormTemplate)
class FormTemplateAdmin(admin.ModelAdmin):
    list_display = ['name', 'resource_type', 'is_active', 'updated_at']
    list_filter = ['resource_type', 'is_active']
    search_fields = ['name', 'title', 'description']


@admin.register(FormFieldMapping)
class FormFieldMappingAdmin(admin.ModelAdmin):
    list_display = ['form_template', 'source_kind', 'source_key', 'required', 'is_visible', 'sort_order']
    list_filter = ['source_kind', 'required', 'is_visible']
    search_fields = ['form_template__name', 'source_key', 'label_override', 'help_text_override']


@admin.register(PdfTemplate)
class PdfTemplateAdmin(admin.ModelAdmin):
    list_display = ['name', 'resource_type', 'original_filename', 'is_active', 'updated_at']
    list_filter = ['resource_type', 'is_active']
    search_fields = ['name', 'original_filename']


@admin.register(PdfFieldMapping)
class PdfFieldMappingAdmin(admin.ModelAdmin):
    list_display = ['pdf_template', 'pdf_field_name', 'source_kind', 'source_key', 'format_hint']
    list_filter = ['source_kind', 'format_hint']
    search_fields = ['pdf_template__name', 'pdf_field_name', 'source_key']


@admin.register(NotificationRule)
class NotificationRuleAdmin(admin.ModelAdmin):
    list_display = ['name', 'resource_type', 'recipient_email', 'schedule_type', 'next_run_at', 'enabled']
    list_filter = ['resource_type', 'schedule_type', 'enabled']
    search_fields = ['name', 'recipient_email', 'subject_template', 'body_template']


@admin.register(NotificationRun)
class NotificationRunAdmin(admin.ModelAdmin):
    list_display = ['rule', 'status', 'created_at']
    list_filter = ['status']
    search_fields = ['rule__name', 'detail']

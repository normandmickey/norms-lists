from django import forms
from django.utils.text import slugify

from .models import Client, FormFieldMapping, FormTemplate, InventoryItem, Job, NotificationRule, PdfFieldMapping, PdfTemplate, ResourceField, Task


def build_dynamic_form_field(definition):
    common = {
        "label": definition.label,
        "required": False,
        "help_text": definition.help_text,
    }
    if definition.field_type == ResourceField.FieldType.TEXTAREA:
        return forms.CharField(widget=forms.Textarea(attrs={"rows": 4}), **common)
    if definition.field_type == ResourceField.FieldType.NUMBER:
        return forms.DecimalField(**common)
    if definition.field_type == ResourceField.FieldType.DATE:
        return forms.DateField(widget=forms.DateInput(attrs={"type": "date"}), **common)
    if definition.field_type == ResourceField.FieldType.BOOLEAN:
        return forms.BooleanField(**common)
    return forms.CharField(**common)


def clean_dynamic_value(definition, value):
    return build_dynamic_form_field(definition).clean(value)


def serialize_dynamic_value(value):
    if hasattr(value, "isoformat") and not isinstance(value, bool):
        return value.isoformat()
    return value


class DynamicFieldsModelForm(forms.ModelForm):
    resource_type = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.dynamic_definitions = list(ResourceField.objects.filter(resource_type=self.resource_type, is_visible=True).order_by('sort_order', 'label'))
        existing = getattr(self.instance, 'extra_data', {}) or {}
        for definition in self.dynamic_definitions:
            field_name = f'custom__{definition.key}'
            self.fields[field_name] = build_dynamic_form_field(definition)
            if definition.key in existing:
                self.initial[field_name] = existing[definition.key]

    def save(self, commit=True):
        instance = super().save(commit=False)
        extra = dict(getattr(instance, 'extra_data', {}) or {})
        for definition in self.dynamic_definitions:
            field_name = f'custom__{definition.key}'
            if field_name in self.cleaned_data:
                extra[definition.key] = serialize_dynamic_value(self.cleaned_data[field_name])
        instance.extra_data = extra
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        single_clean = super().clean
        if not data:
            return []
        if isinstance(data, (list, tuple)):
            return [single_clean(item, initial) for item in data]
        return [single_clean(data, initial)]


class InventoryItemForm(DynamicFieldsModelForm):
    resource_type = ResourceField.ResourceType.INVENTORY

    class Meta:
        model = InventoryItem
        fields = ['name', 'sku', 'quantity', 'location', 'status', 'notes']


class JobForm(DynamicFieldsModelForm):
    resource_type = ResourceField.ResourceType.JOBS

    class Meta:
        model = Job
        fields = ['title', 'client', 'owner', 'due_date', 'status', 'notes']


class TaskForm(DynamicFieldsModelForm):
    resource_type = ResourceField.ResourceType.TASKS

    class Meta:
        model = Task
        fields = ['title', 'job', 'assignee', 'due_date', 'is_complete', 'notes']


class ClientForm(DynamicFieldsModelForm):
    resource_type = ResourceField.ResourceType.CLIENTS

    class Meta:
        model = Client
        fields = ['name', 'primary_contact', 'email', 'status', 'in_progress', 'notes']


class AttachmentUploadForm(forms.Form):
    files = MultipleFileField(required=True)
    label = forms.CharField(max_length=255, required=False)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))


class ResourceFieldForm(forms.ModelForm):
    class Meta:
        model = ResourceField
        fields = ['resource_type', 'label', 'key', 'field_type', 'help_text', 'show_in_list', 'sort_order', 'is_visible']

    def clean_key(self):
        key = self.cleaned_data.get('key', '')
        label = self.cleaned_data.get('label', '')
        source = key or label
        return slugify(source).replace('-', '_')[:80]


class FormTemplateForm(forms.ModelForm):
    class Meta:
        model = FormTemplate
        fields = ['name', 'resource_type', 'title', 'description', 'success_message', 'is_active']
        widgets = {
            'description': forms.Textarea(attrs={"rows": 4}),
        }


class FormFieldMappingForm(forms.ModelForm):
    source = forms.ChoiceField()

    class Meta:
        model = FormFieldMapping
        fields = ['source', 'label_override', 'help_text_override', 'required', 'sort_order', 'is_visible']

    def __init__(self, *args, **kwargs):
        source_choices = kwargs.pop('source_choices', [])
        super().__init__(*args, **kwargs)
        self.fields['source'].choices = source_choices
        if self.instance.pk:
            self.initial['source'] = f'{self.instance.source_kind}:{self.instance.source_key}'

    def clean_source(self):
        source = self.cleaned_data['source']
        if ':' not in source:
            raise forms.ValidationError('Choose a valid source field.')
        source_kind, source_key = source.split(':', 1)
        if source_kind not in (FormFieldMapping.SourceKind.BASE, FormFieldMapping.SourceKind.CUSTOM):
            raise forms.ValidationError('Choose a valid source field.')
        self.cleaned_data['source_kind'] = source_kind
        self.cleaned_data['source_key'] = source_key
        return source

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.source_kind = self.cleaned_data['source_kind']
        instance.source_key = self.cleaned_data['source_key']
        if commit:
            instance.save()
        return instance


class PdfTemplateForm(forms.ModelForm):
    class Meta:
        model = PdfTemplate
        fields = ['name', 'resource_type', 'file', 'is_active']


class PdfFieldMappingForm(forms.ModelForm):
    source = forms.ChoiceField()

    class Meta:
        model = PdfFieldMapping
        fields = ['pdf_field_name', 'source', 'format_hint']

    def __init__(self, *args, **kwargs):
        source_choices = kwargs.pop('source_choices', [])
        super().__init__(*args, **kwargs)
        self.fields['source'].choices = source_choices
        if self.instance.pk:
            self.initial['source'] = f'{self.instance.source_kind}:{self.instance.source_key}'

    def clean_source(self):
        source = self.cleaned_data['source']
        if ':' not in source:
            raise forms.ValidationError('Choose a valid source field.')
        source_kind, source_key = source.split(':', 1)
        if source_kind not in (PdfFieldMapping.SourceKind.BASE, PdfFieldMapping.SourceKind.CUSTOM):
            raise forms.ValidationError('Choose a valid source field.')
        self.cleaned_data['source_kind'] = source_kind
        self.cleaned_data['source_key'] = source_key
        return source

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.source_kind = self.cleaned_data['source_kind']
        instance.source_key = self.cleaned_data['source_key']
        if commit:
            instance.save()
        return instance


class NotificationRuleForm(forms.ModelForm):
    class Meta:
        model = NotificationRule
        fields = [
            'name',
            'resource_type',
            'recipient_email',
            'subject_template',
            'body_template',
            'schedule_type',
            'run_on_date',
            'send_time',
            'weekday',
            'day_of_month',
            'enabled',
        ]
        widgets = {
            'body_template': forms.Textarea(attrs={"rows": 8}),
            'run_on_date': forms.DateInput(attrs={"type": "date"}),
            'send_time': forms.TimeInput(attrs={"type": "time"}),
        }

    def clean(self):
        cleaned_data = super().clean()
        schedule_type = cleaned_data.get('schedule_type')
        if schedule_type == NotificationRule.ScheduleType.ONCE:
            if not cleaned_data.get('run_on_date'):
                self.add_error('run_on_date', 'Choose a date for one-time notifications.')
            cleaned_data['weekday'] = None
            cleaned_data['day_of_month'] = None
        elif schedule_type == NotificationRule.ScheduleType.WEEKLY:
            if cleaned_data.get('weekday') in (None, ''):
                self.add_error('weekday', 'Choose a weekday for weekly notifications.')
            cleaned_data['run_on_date'] = None
            cleaned_data['day_of_month'] = None
        elif schedule_type == NotificationRule.ScheduleType.MONTHLY:
            day_of_month = cleaned_data.get('day_of_month')
            if not day_of_month or day_of_month < 1 or day_of_month > 31:
                self.add_error('day_of_month', 'Choose a day of month between 1 and 31.')
            cleaned_data['run_on_date'] = None
            cleaned_data['weekday'] = None
        else:
            cleaned_data['run_on_date'] = None
            cleaned_data['weekday'] = None
            cleaned_data['day_of_month'] = None
        return cleaned_data

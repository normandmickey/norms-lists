import base64
import binascii
import json
from datetime import timedelta
from pathlib import Path

from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db.models import Count, Sum
from django.http import FileResponse, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .agentmail import AgentMailError, send_agentmail_message
from .forms import AttachmentUploadForm, ClientForm, FormFieldMappingForm, FormTemplateForm, InventoryItemForm, JobForm, NotificationRuleForm, PdfFieldMappingForm, PdfTemplateForm, ResourceFieldForm, TaskForm, build_dynamic_form_field, clean_dynamic_value, serialize_dynamic_value
from .models import Client, ClientAttachment, FormFieldMapping, FormTemplate, InventoryAttachment, InventoryItem, Job, JobAttachment, NotificationRule, NotificationRun, PdfFieldMapping, PdfTemplate, ResourceField, Task, TaskAttachment
from .notifications import render_notification, run_rule, sync_rule_schedule
from .pdf_tools import PdfTemplateError, generate_filled_pdf, refresh_pdf_template_fields

RESOURCE_CONFIG = {
    "inventory": {
        "model": InventoryItem,
        "resource_type": ResourceField.ResourceType.INVENTORY,
        "form_class": InventoryItemForm,
        "attachment_model": InventoryAttachment,
        "fields": ["name", "sku", "quantity", "location", "status", "notes"],
        "label": "inventory item",
        "list_template": "inventory_list.html",
        "edit_template": "inventory_edit.html",
        "list_url_name": "inventory_list",
        "edit_url_name": "inventory_edit",
    },
    "jobs": {
        "model": Job,
        "resource_type": ResourceField.ResourceType.JOBS,
        "form_class": JobForm,
        "attachment_model": JobAttachment,
        "fields": ["title", "client", "owner", "due_date", "status", "notes"],
        "label": "job",
        "list_template": "job_list.html",
        "edit_template": "job_edit.html",
        "list_url_name": "job_list",
        "edit_url_name": "job_edit",
    },
    "tasks": {
        "model": Task,
        "resource_type": ResourceField.ResourceType.TASKS,
        "form_class": TaskForm,
        "attachment_model": TaskAttachment,
        "fields": ["title", "job", "assignee", "due_date", "is_complete", "notes"],
        "label": "task",
        "list_template": "task_list.html",
        "edit_template": "task_edit.html",
        "list_url_name": "task_list",
        "edit_url_name": "task_edit",
    },
    "clients": {
        "model": Client,
        "resource_type": ResourceField.ResourceType.CLIENTS,
        "form_class": ClientForm,
        "attachment_model": ClientAttachment,
        "fields": ["name", "primary_contact", "email", "status", "in_progress", "notes"],
        "label": "client",
        "list_template": "client_list.html",
        "edit_template": "client_edit.html",
        "list_url_name": "client_list",
        "edit_url_name": "client_edit",
    },
}

BASE_FIELD_TYPES = {
    "CharField": "text",
    "TextField": "textarea",
    "IntegerField": "number",
    "DecimalField": "number",
    "FloatField": "number",
    "DateField": "date",
    "BooleanField": "boolean",
    "EmailField": "text",
}


def _json_error(message: str, status: int = 400) -> JsonResponse:
    return JsonResponse({"ok": False, "error": message}, status=status)


def _check_api_key(request: HttpRequest):
    configured = settings.LIST_MANAGER_API_KEY.strip()
    if not configured:
        return _json_error("LIST_MANAGER_API_KEY is not configured.", status=503)
    auth_header = request.headers.get("Authorization", "")
    provided = ""
    if auth_header.startswith("Bearer "):
        provided = auth_header.split(" ", 1)[1].strip()
    if not provided:
        provided = request.headers.get("X-API-Key", "").strip()
    if provided != configured:
        return _json_error("Invalid API key.", status=403)
    return None


def _parse_json_body(request: HttpRequest):
    try:
        raw = request.body.decode("utf-8") if request.body else "{}"
        payload = json.loads(raw or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, _json_error("Request body must be valid JSON.")
    if not isinstance(payload, dict):
        return None, _json_error("JSON body must be an object.")
    return payload, None


def _serialize_attachment(attachment):
    return {
        "id": attachment.pk,
        "label": attachment.label,
        "filename": attachment.original_filename or Path(attachment.file.name).name,
        "content_type": attachment.content_type,
        "notes": attachment.notes,
        "uploaded_at": attachment.uploaded_at.isoformat() if attachment.uploaded_at else None,
    }


def _list_custom_fields(resource_key: str, *, visible_only: bool = True, list_only: bool = False):
    filters = {"resource_type": RESOURCE_CONFIG[resource_key]["resource_type"]}
    if visible_only:
        filters["is_visible"] = True
    if list_only:
        filters["show_in_list"] = True
    return list(ResourceField.objects.filter(**filters).order_by('sort_order', 'label'))


def _display_custom_value(value):
    if value in (None, ""):
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value)


def _base_field_catalog(resource_key: str):
    config = RESOURCE_CONFIG[resource_key]
    model = config["model"]
    catalog = []
    for field_name in config["fields"]:
        model_field = model._meta.get_field(field_name)
        catalog.append({
            "kind": FormFieldMapping.SourceKind.BASE,
            "key": field_name,
            "label": model_field.verbose_name.replace('_', ' ').title(),
            "field": model_field.formfield(required=False),
            "type": BASE_FIELD_TYPES.get(model_field.get_internal_type(), "text"),
        })
    return catalog


def _custom_field_catalog(resource_key: str, *, visible_only: bool = False):
    catalog = []
    for definition in _list_custom_fields(resource_key, visible_only=visible_only):
        catalog.append({
            "kind": FormFieldMapping.SourceKind.CUSTOM,
            "key": definition.key,
            "label": definition.label,
            "field": build_dynamic_form_field(definition),
            "type": definition.field_type,
            "definition": definition,
        })
    return catalog


def _resource_field_catalog(resource_key: str):
    catalog = _base_field_catalog(resource_key)
    catalog.extend(_custom_field_catalog(resource_key, visible_only=False))
    return catalog


def _resource_key_from_type(resource_type: str):
    for key, config in RESOURCE_CONFIG.items():
        if config["resource_type"] == resource_type:
            return key
    raise KeyError(resource_type)


def _resource_pdf_templates(resource_key: str):
    return PdfTemplate.objects.filter(resource_type=RESOURCE_CONFIG[resource_key]["resource_type"], is_active=True).order_by('name')


def _form_mapping_choices(resource_type: str):
    resource_key = _resource_key_from_type(resource_type)
    return [
        (f'{item["kind"]}:{item["key"]}', f'{item["label"]} ({item["kind"]})')
        for item in _resource_field_catalog(resource_key)
    ]


def _mapping_catalog(form_template):
    resource_key = _resource_key_from_type(form_template.resource_type)
    catalog = {(item["kind"], item["key"]): item for item in _resource_field_catalog(resource_key)}
    ordered = []
    for mapping in form_template.field_mappings.filter(is_visible=True).order_by('sort_order', 'id'):
        source = catalog.get((mapping.source_kind, mapping.source_key))
        if not source:
            continue
        field = source["field"]
        field.required = mapping.required
        if mapping.label_override:
            field.label = mapping.label_override
        if mapping.help_text_override:
            field.help_text = mapping.help_text_override
        ordered.append({
            "mapping": mapping,
            "field_name": f'mapping_{mapping.pk}',
            "field": field,
            "source": source,
            "display_label": mapping.label_override or source["label"],
        })
    return ordered


def _build_generated_form(form_template, data=None):
    fields = {}
    ordered_mappings = _mapping_catalog(form_template)
    for item in ordered_mappings:
        fields[item["field_name"]] = item["field"]
    GeneratedForm = type('GeneratedForm', (forms.Form,), fields)
    return GeneratedForm(data=data), ordered_mappings


def _submit_generated_form(form_template, cleaned_data, ordered_mappings):
    resource_key = _resource_key_from_type(form_template.resource_type)
    config = RESOURCE_CONFIG[resource_key]
    base_payload = {}
    extra_payload = {}
    for item in ordered_mappings:
        value = cleaned_data.get(item["field_name"])
        if item["mapping"].source_kind == FormFieldMapping.SourceKind.BASE:
            base_payload[item["mapping"].source_key] = value
        else:
            extra_payload[item["mapping"].source_key] = serialize_dynamic_value(value)
    instance = config["model"](**base_payload)
    instance.extra_data = extra_payload
    instance.full_clean()
    instance.save()
    return instance


def _apply_custom_field_payload(resource_key: str, instance, payload: dict):
    custom_fields = payload.get("custom_fields") or {}
    if not isinstance(custom_fields, dict):
        raise ValueError("custom_fields must be an object")
    if not custom_fields:
        return
    definitions = {definition.key: definition for definition in _list_custom_fields(resource_key, visible_only=False)}
    extra = dict(getattr(instance, 'extra_data', {}) or {})
    for key, raw_value in custom_fields.items():
        definition = definitions.get(key)
        if not definition:
            raise ValueError(f"Unknown custom field: {key}")
        cleaned = clean_dynamic_value(definition, raw_value)
        extra[key] = serialize_dynamic_value(cleaned)
    instance.extra_data = extra
    instance.save(update_fields=['extra_data', 'updated_at'])


def _serialize_record(instance, fields):
    data = {"id": instance.pk}
    for field in fields:
        value = getattr(instance, field)
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        data[field] = value
    data["attachments"] = [_serialize_attachment(attachment) for attachment in instance.attachments.all()]
    data["attachment_count"] = len(data["attachments"])
    data["custom_fields"] = dict(getattr(instance, 'extra_data', {}) or {})
    return data


def _decode_attachment_content(attachment_payload: dict):
    encoded = attachment_payload.get("content_base64") or attachment_payload.get("base64") or attachment_payload.get("data")
    if not encoded:
        raise ValueError("attachments[].content_base64 is required")
    content_type = attachment_payload.get("content_type", "")
    if isinstance(encoded, str) and encoded.startswith("data:"):
        header, encoded = encoded.split(",", 1)
        if not content_type and ";base64" in header:
            content_type = header[5:].split(";", 1)[0]
    try:
        return base64.b64decode(encoded), content_type
    except (binascii.Error, ValueError) as exc:
        raise ValueError("attachments[].content_base64 must be valid base64") from exc


def _create_attachments(resource_key: str, instance, attachment_specs):
    if not attachment_specs:
        return []
    if not isinstance(attachment_specs, list):
        raise ValueError("attachments must be an array")
    model = RESOURCE_CONFIG[resource_key]["attachment_model"]
    created = []
    for attachment_payload in attachment_specs:
        if not isinstance(attachment_payload, dict):
            raise ValueError("each attachment must be an object")
        filename = attachment_payload.get("filename") or attachment_payload.get("name")
        if not filename:
            raise ValueError("attachments[].filename is required")
        content, content_type = _decode_attachment_content(attachment_payload)
        attachment = model(
            record=instance,
            label=attachment_payload.get("label", ""),
            original_filename=filename,
            content_type=attachment_payload.get("content_type") or content_type,
            notes=attachment_payload.get("notes", ""),
        )
        attachment.file.save(filename, ContentFile(content), save=True)
        created.append(attachment)
    return created


def _run_agentmail_notification(resource_name: str, record_data: dict, payload: dict):
    notify = payload.get("notify")
    if not notify:
        return {"sent": False, "reason": "notify block not provided"}
    if not isinstance(notify, dict):
        raise AgentMailError("notify must be an object when provided")
    to = notify.get("to")
    if not to:
        raise AgentMailError("notify.to is required to send an email")
    context = {key: "" if value is None else value for key, value in record_data.items() if not isinstance(value, list)}
    subject = (notify.get("subject_template") or notify.get("subject") or "New {resource_name}: {title}".replace("{resource_name}", resource_name.title())).format(**context)
    text = (notify.get("text_template") or notify.get("text") or "A new {resource_name} was received: {title}".replace("{resource_name}", resource_name)).format(**context)
    html_template = notify.get("html_template") or notify.get("html")
    html = html_template.format(**context) if html_template else None
    response = send_agentmail_message(
        to=to,
        subject=subject,
        text=text,
        html=html,
        reply_to=notify.get("reply_to"),
        labels=notify.get("labels") or [resource_name, "automation"],
    )
    return {"sent": True, "message": response}


def _push_resource(request: HttpRequest, resource_key: str):
    auth_error = _check_api_key(request)
    if auth_error:
        return auth_error
    payload, parse_error = _parse_json_body(request)
    if parse_error:
        return parse_error
    config = RESOURCE_CONFIG[resource_key]
    form = config["form_class"]({field: payload.get(field) for field in config["fields"] if field in payload})
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": form.errors}, status=400)
    instance = form.save()
    try:
        _apply_custom_field_payload(resource_key, instance, payload)
        _create_attachments(resource_key, instance, payload.get("attachments") or [])
    except ValueError as exc:
        instance.delete()
        return _json_error(str(exc))
    record = _serialize_record(instance, config["fields"])
    email_result = None
    if payload.get("notify"):
        try:
            email_result = _run_agentmail_notification(resource_key, record, payload)
        except AgentMailError as exc:
            email_result = {"sent": False, "error": str(exc)}
    return JsonResponse({
        "ok": True,
        "resource": resource_key,
        "record": record,
        "email": email_result,
    }, status=201)


def _resource_queryset(resource_key: str):
    return RESOURCE_CONFIG[resource_key]["model"].objects.all().annotate(attachment_total=Count("attachments"))


def _resource_list(request, resource_key: str):
    config = RESOURCE_CONFIG[resource_key]
    items = _resource_queryset(resource_key)
    custom_fields = _list_custom_fields(resource_key, list_only=True)
    if request.method == "POST":
        form = config["form_class"](request.POST)
        if form.is_valid():
            form.save()
            return redirect(config["list_url_name"])
    else:
        form = config["form_class"]()
    rows = [
        {
            "item": item,
            "custom_values": [_display_custom_value((item.extra_data or {}).get(field.key)) for field in custom_fields],
        }
        for item in items
    ]
    return render(request, config["list_template"], {"form": form, "items": items, "rows": rows, "custom_fields": custom_fields})


def _resource_edit(request, resource_key: str, pk: int):
    config = RESOURCE_CONFIG[resource_key]
    item = get_object_or_404(config["model"], pk=pk)
    if request.method == "POST":
        form = config["form_class"](request.POST, instance=item)
        if form.is_valid():
            form.save()
            return redirect(config["list_url_name"])
    else:
        form = config["form_class"](instance=item)
    return render(request, config["edit_template"], {
        "form": form,
        "item": item,
        "attachments": item.attachments.all(),
        "attachment_form": AttachmentUploadForm(),
        "custom_fields": _list_custom_fields(resource_key, visible_only=False),
        "pdf_templates": _resource_pdf_templates(resource_key),
    })


def _versioned_attachment_filename(resource_key: str, record, filename: str):
    attachment_model = RESOURCE_CONFIG[resource_key]["attachment_model"]
    requested_name = Path(filename).name or 'filled-form.pdf'
    stem = Path(requested_name).stem or 'filled-form'
    suffix = Path(requested_name).suffix or '.pdf'
    existing = set(
        attachment_model.objects.filter(record=record)
        .values_list('original_filename', flat=True)
    )
    candidate = requested_name
    version = 2
    while candidate in existing:
        candidate = f'{stem}-v{version}{suffix}'
        version += 1
    return candidate


def _store_generated_pdf_attachment(resource_key: str, record, template, pdf_bytes: bytes, filename: str):
    attachment_model = RESOURCE_CONFIG[resource_key]["attachment_model"]
    filename = _versioned_attachment_filename(resource_key, record, filename)
    attachment = attachment_model(
        record=record,
        label=template.name,
        original_filename=filename,
        content_type="application/pdf",
        notes=f'Generated from PDF template "{template.name}".',
    )
    attachment.file.save(filename, ContentFile(pdf_bytes), save=True)
    return attachment


def _upload_resource_attachments(request, resource_key: str, pk: int):
    config = RESOURCE_CONFIG[resource_key]
    item = get_object_or_404(config["model"], pk=pk)
    form = AttachmentUploadForm(request.POST, request.FILES)
    if form.is_valid():
        attachment_model = config["attachment_model"]
        for uploaded in form.cleaned_data["files"]:
            attachment_model.objects.create(
                record=item,
                label=form.cleaned_data.get("label", ""),
                file=uploaded,
                original_filename=uploaded.name,
                content_type=getattr(uploaded, "content_type", ""),
                notes=form.cleaned_data.get("notes", ""),
            )
    return redirect(config["edit_url_name"], pk=item.pk)


def _download_resource_attachment(resource_key: str, attachment_pk: int):
    attachment = get_object_or_404(RESOURCE_CONFIG[resource_key]["attachment_model"], pk=attachment_pk)
    filename = attachment.original_filename or Path(attachment.file.name).name
    return FileResponse(attachment.file.open("rb"), as_attachment=True, filename=filename)


def _delete_resource_attachment(resource_key: str, pk: int, attachment_pk: int):
    attachment = get_object_or_404(RESOURCE_CONFIG[resource_key]["attachment_model"], pk=attachment_pk, record_id=pk)
    attachment.file.delete(save=False)
    attachment.delete()
    return redirect(RESOURCE_CONFIG[resource_key]["edit_url_name"], pk=pk)


@login_required
def home(request):
    return render(request, "home.html", {"project_name": "norms-lists"})


def health(_request):
    return JsonResponse({"ok": True, "service": "norms-lists"})


@login_required
def api_docs(request):
    return render(request, "api_docs.html", {"resources": RESOURCE_CONFIG})


@login_required
def forms_list(request):
    templates = FormTemplate.objects.all().order_by('name')
    if request.method == "POST":
        form = FormTemplateForm(request.POST)
        if form.is_valid():
            template = form.save()
            return redirect("form_template_edit", pk=template.pk)
    else:
        form = FormTemplateForm(initial={"resource_type": FormTemplate.ResourceType.INVENTORY, "is_active": True})
    return render(request, "forms_list.html", {"form": form, "templates": templates})


@login_required
def form_template_edit(request, pk):
    template = get_object_or_404(FormTemplate, pk=pk)
    if request.method == "POST" and request.POST.get("save_template") == "1":
        template_form = FormTemplateForm(request.POST, instance=template)
        mapping_form = FormFieldMappingForm(source_choices=_form_mapping_choices(template.resource_type))
        if template_form.is_valid():
            template = template_form.save()
            return redirect("form_template_edit", pk=template.pk)
    elif request.method == "POST":
        template_form = FormTemplateForm(instance=template)
        mapping_form = FormFieldMappingForm(request.POST, source_choices=_form_mapping_choices(template.resource_type))
        if mapping_form.is_valid():
            source_kind = mapping_form.cleaned_data['source_kind']
            source_key = mapping_form.cleaned_data['source_key']
            if template.field_mappings.filter(source_kind=source_kind, source_key=source_key).exists():
                mapping_form.add_error('source', 'That field is already mapped on this form.')
            else:
                mapping = mapping_form.save(commit=False)
                mapping.form_template = template
                mapping.save()
                return redirect("form_template_edit", pk=template.pk)
    else:
        template_form = FormTemplateForm(instance=template)
        mapping_form = FormFieldMappingForm(source_choices=_form_mapping_choices(template.resource_type))
    mappings = template.field_mappings.all()
    return render(request, "form_template_edit.html", {
        "template": template,
        "template_form": template_form,
        "mapping_form": mapping_form,
        "mappings": mappings,
    })


@login_required
def form_template_render(request, pk):
    template = get_object_or_404(FormTemplate, pk=pk, is_active=True)
    message = ""
    created_record = None
    if request.method == "POST":
        generated_form, ordered_mappings = _build_generated_form(template, data=request.POST)
        if generated_form.is_valid():
            try:
                created_record = _submit_generated_form(template, generated_form.cleaned_data, ordered_mappings)
            except ValidationError as exc:
                generated_form.add_error(None, exc)
            else:
                message = template.success_message or "Form submitted successfully."
                generated_form, ordered_mappings = _build_generated_form(template)
    else:
        generated_form, ordered_mappings = _build_generated_form(template)
    return render(request, "form_template_render.html", {
        "template": template,
        "generated_form": generated_form,
        "ordered_mappings": ordered_mappings,
        "message": message,
        "created_record": created_record,
    })


@login_required
@require_POST
def form_field_mapping_toggle(request, pk):
    mapping = get_object_or_404(FormFieldMapping, pk=pk)
    mapping.is_visible = not mapping.is_visible
    mapping.save(update_fields=['is_visible', 'updated_at'])
    return redirect("form_template_edit", pk=mapping.form_template_id)


@login_required
def pdf_templates_list(request):
    templates = PdfTemplate.objects.all().order_by('name')
    if request.method == "POST":
        form = PdfTemplateForm(request.POST, request.FILES)
        if form.is_valid():
            template = form.save()
            try:
                refresh_pdf_template_fields(template)
            except PdfTemplateError:
                pass
            return redirect("pdf_template_edit", pk=template.pk)
    else:
        form = PdfTemplateForm(initial={"resource_type": PdfTemplate.ResourceType.INVENTORY, "is_active": True})
    return render(request, "pdf_templates_list.html", {"form": form, "templates": templates})


@login_required
def pdf_template_edit(request, pk):
    template = get_object_or_404(PdfTemplate, pk=pk)
    message = ""
    if request.method == "POST" and request.POST.get("save_template") == "1":
        template_form = PdfTemplateForm(request.POST, request.FILES, instance=template)
        mapping_form = PdfFieldMappingForm(source_choices=_form_mapping_choices(template.resource_type))
        if template_form.is_valid():
            template = template_form.save()
            try:
                refresh_pdf_template_fields(template)
            except PdfTemplateError as exc:
                message = str(exc)
            else:
                return redirect("pdf_template_edit", pk=template.pk)
    elif request.method == "POST" and request.POST.get("refresh_fields") == "1":
        template_form = PdfTemplateForm(instance=template)
        mapping_form = PdfFieldMappingForm(source_choices=_form_mapping_choices(template.resource_type))
        try:
            refresh_pdf_template_fields(template)
            return redirect("pdf_template_edit", pk=template.pk)
        except PdfTemplateError as exc:
            message = str(exc)
    elif request.method == "POST":
        template_form = PdfTemplateForm(instance=template)
        mapping_form = PdfFieldMappingForm(request.POST, source_choices=_form_mapping_choices(template.resource_type))
        if mapping_form.is_valid():
            if template.field_mappings.filter(pdf_field_name=mapping_form.cleaned_data['pdf_field_name']).exists():
                mapping_form.add_error('pdf_field_name', 'That PDF field is already mapped.')
            else:
                mapping = mapping_form.save(commit=False)
                mapping.pdf_template = template
                mapping.save()
                return redirect("pdf_template_edit", pk=template.pk)
    else:
        template_form = PdfTemplateForm(instance=template)
        mapping_form = PdfFieldMappingForm(source_choices=_form_mapping_choices(template.resource_type))
    recent_records = RESOURCE_CONFIG[_resource_key_from_type(template.resource_type)]["model"].objects.order_by('-id')[:10]
    return render(request, "pdf_template_edit.html", {
        "template": template,
        "template_form": template_form,
        "mapping_form": mapping_form,
        "mappings": template.field_mappings.all(),
        "message": message,
        "recent_records": recent_records,
    })


@login_required
def pdf_template_generate(request, pk, record_pk):
    template = get_object_or_404(PdfTemplate, pk=pk, is_active=True)
    resource_key = _resource_key_from_type(template.resource_type)
    record = get_object_or_404(RESOURCE_CONFIG[resource_key]["model"], pk=record_pk)
    try:
        pdf_stream = generate_filled_pdf(template, record)
    except PdfTemplateError as exc:
        return HttpResponse(str(exc), status=400)
    filename_root = Path(template.original_filename or f'{template.name}.pdf').stem or 'filled-form'
    filename = f'{filename_root}-{record_pk}.pdf'
    attachment = _store_generated_pdf_attachment(resource_key, record, template, pdf_stream.getvalue(), filename)
    download = request.GET.get('download', '1').lower() not in ('0', 'false', 'no', 'off', 'save')
    if not download:
        return redirect(RESOURCE_CONFIG[resource_key]["edit_url_name"], pk=record.pk)
    return FileResponse(pdf_stream, as_attachment=True, filename=attachment.original_filename or filename)


@login_required
def fields_list(request):
    selected_resource = request.GET.get("resource") or ResourceField.ResourceType.INVENTORY
    if request.method == "POST":
        form = ResourceFieldForm(request.POST)
        if form.is_valid():
            field = form.save()
            return redirect(f"{request.path}?resource={field.resource_type}")
    else:
        form = ResourceFieldForm(initial={
            "resource_type": selected_resource,
            "field_type": ResourceField.FieldType.TEXT,
            "show_in_list": True,
            "is_visible": True,
        })
    fields = ResourceField.objects.all().order_by('resource_type', 'sort_order', 'label')
    return render(request, "fields_list.html", {
        "form": form,
        "fields": fields,
        "selected_resource": selected_resource,
        "resource_choices": ResourceField.ResourceType.choices,
    })


@login_required
@require_POST
def field_toggle(request, pk):
    field = get_object_or_404(ResourceField, pk=pk)
    field.is_visible = not field.is_visible
    field.save(update_fields=['is_visible', 'updated_at'])
    return redirect(f"/fields/?resource={field.resource_type}")


@login_required
def notifications_list(request):
    rules = NotificationRule.objects.all().order_by('name')
    if request.method == "POST":
        form = NotificationRuleForm(request.POST)
        if form.is_valid():
            rule = form.save()
            sync_rule_schedule(rule)
            return redirect("notifications_list")
    else:
        form = NotificationRuleForm(initial={
            "resource_type": NotificationRule.ResourceType.REPORTS,
            "schedule_type": NotificationRule.ScheduleType.DAILY,
        })
    return render(request, "notifications_list.html", {"form": form, "rules": rules})


@login_required
def notification_edit(request, pk):
    rule = get_object_or_404(NotificationRule, pk=pk)
    if request.method == "POST":
        form = NotificationRuleForm(request.POST, instance=rule)
        if form.is_valid():
            rule = form.save()
            sync_rule_schedule(rule)
            return redirect("notification_edit", pk=rule.pk)
    else:
        form = NotificationRuleForm(instance=rule)
    try:
        preview_context, preview_subject, preview_body = render_notification(rule)
        preview_error = ""
    except Exception as exc:
        preview_context, preview_subject, preview_body = {}, "Preview unavailable", ""
        preview_error = str(exc)
    recent_runs = rule.runs.all()[:10]
    return render(request, "notification_edit.html", {
        "form": form,
        "rule": rule,
        "recent_runs": recent_runs,
        "preview_context": preview_context,
        "preview_subject": preview_subject,
        "preview_body": preview_body,
        "preview_error": preview_error,
    })


@login_required
@require_POST
def notification_run_now(request, pk):
    rule = get_object_or_404(NotificationRule, pk=pk)
    run_rule(rule, force=True)
    return redirect("notification_edit", pk=rule.pk)


@require_GET
def api_reports_summary(_request):
    auth_error = _check_api_key(_request)
    if auth_error:
        return auth_error
    today = timezone.localdate()
    due_soon = today + timedelta(days=7)
    inventory_total_units = InventoryItem.objects.aggregate(total=Sum("quantity")).get("total") or 0
    task_total = Task.objects.count()
    open_tasks = Task.objects.filter(is_complete=False).count()
    return JsonResponse({
        "ok": True,
        "summary": {
            "inventory": {
                "total_items": InventoryItem.objects.count(),
                "total_units": inventory_total_units,
                "low_stock": InventoryItem.objects.filter(quantity__lte=5).count(),
            },
            "jobs": {
                "total": Job.objects.count(),
                "overdue": Job.objects.filter(due_date__isnull=False, due_date__lt=today).count(),
                "due_soon": Job.objects.filter(due_date__isnull=False, due_date__gte=today, due_date__lte=due_soon).count(),
            },
            "tasks": {
                "total": task_total,
                "open": open_tasks,
                "completed": task_total - open_tasks,
            },
            "clients": {
                "total": Client.objects.count(),
                "in_progress": Client.objects.filter(in_progress=True).count(),
            },
        },
    })


@csrf_exempt
@require_http_methods(["POST"])
def api_inventory_push(request):
    return _push_resource(request, "inventory")


@csrf_exempt
@require_http_methods(["POST"])
def api_jobs_push(request):
    return _push_resource(request, "jobs")


@csrf_exempt
@require_http_methods(["POST"])
def api_tasks_push(request):
    return _push_resource(request, "tasks")


@csrf_exempt
@require_http_methods(["POST"])
def api_clients_push(request):
    return _push_resource(request, "clients")


@login_required
def reports(request):
    today = timezone.localdate()
    month_start = today.replace(day=1)
    due_soon = today + timedelta(days=7)
    inventory_total = InventoryItem.objects.count()
    inventory_total_units = InventoryItem.objects.aggregate(total=Sum("quantity")).get("total") or 0
    job_total = Job.objects.count()
    task_total = Task.objects.count()
    open_tasks = Task.objects.filter(is_complete=False).count()
    completed_tasks = task_total - open_tasks
    client_total = Client.objects.count()

    def _status_rows(queryset, field_name, total):
        rows = []
        if total <= 0:
            return rows
        for row in queryset.exclude(**{field_name: ""}).values(field_name).annotate(total=Count("id")).order_by("-total")[:5]:
            count = row["total"]
            rows.append({
                "label": row[field_name],
                "count": count,
                "pct": round((count / total) * 100),
            })
        return rows

    context = {
        "report": {
            "inventory": {
                "total_items": inventory_total,
                "total_units": inventory_total_units,
                "low_stock": InventoryItem.objects.filter(quantity__lte=5).count(),
                "out_of_stock": InventoryItem.objects.filter(quantity__lte=0).count(),
                "status_rows": _status_rows(InventoryItem.objects, "status", inventory_total),
            },
            "jobs": {
                "total": job_total,
                "due_soon": Job.objects.filter(due_date__isnull=False, due_date__gte=today, due_date__lte=due_soon).count(),
                "overdue": Job.objects.filter(due_date__isnull=False, due_date__lt=today).count(),
                "unassigned": Job.objects.filter(owner="").count(),
                "status_rows": _status_rows(Job.objects, "status", job_total),
                "overdue_items": list(Job.objects.filter(due_date__isnull=False, due_date__lt=today).order_by("due_date").values("title", "client", "due_date")[:5]),
            },
            "tasks": {
                "total": task_total,
                "open": open_tasks,
                "due_soon": Task.objects.filter(is_complete=False, due_date__isnull=False, due_date__gte=today, due_date__lte=due_soon).count(),
                "overdue": Task.objects.filter(is_complete=False, due_date__isnull=False, due_date__lt=today).count(),
                "completed": completed_tasks,
                "completion_rate": round((completed_tasks / task_total) * 100) if task_total else 0,
                "status_rows": [
                    {"label": "Open", "count": open_tasks, "pct": round((open_tasks / task_total) * 100) if task_total else 0},
                    {"label": "Complete", "count": completed_tasks, "pct": round((completed_tasks / task_total) * 100) if task_total else 0},
                ] if task_total else [],
                "overdue_items": list(Task.objects.filter(is_complete=False, due_date__isnull=False, due_date__lt=today).order_by("due_date").values("title", "assignee", "due_date")[:5]),
            },
            "clients": {
                "total": client_total,
                "in_progress": Client.objects.filter(in_progress=True).count(),
                "missing_email": Client.objects.filter(email="").count(),
                "status_rows": _status_rows(Client.objects, "status", client_total),
            },
            "monthly": {
                "inventory": InventoryItem.objects.filter(created_at__date__gte=month_start).count(),
                "jobs": Job.objects.filter(created_at__date__gte=month_start).count(),
                "tasks": Task.objects.filter(created_at__date__gte=month_start).count(),
                "clients": Client.objects.filter(created_at__date__gte=month_start).count(),
            },
        },
        "today": today,
        "month_start": month_start,
    }
    return render(request, "reports.html", context)


@login_required
def inventory_list(request):
    return _resource_list(request, "inventory")


@login_required
def inventory_edit(request, pk):
    return _resource_edit(request, "inventory", pk)


@login_required
@require_POST
def inventory_attachment_upload(request, pk):
    return _upload_resource_attachments(request, "inventory", pk)


@login_required
def inventory_attachment_download(_request, attachment_pk):
    return _download_resource_attachment("inventory", attachment_pk)


@login_required
@require_POST
def inventory_attachment_delete(_request, pk, attachment_pk):
    return _delete_resource_attachment("inventory", pk, attachment_pk)


@login_required
def job_list(request):
    return _resource_list(request, "jobs")


@login_required
def job_edit(request, pk):
    return _resource_edit(request, "jobs", pk)


@login_required
@require_POST
def job_attachment_upload(request, pk):
    return _upload_resource_attachments(request, "jobs", pk)


@login_required
def job_attachment_download(_request, attachment_pk):
    return _download_resource_attachment("jobs", attachment_pk)


@login_required
@require_POST
def job_attachment_delete(_request, pk, attachment_pk):
    return _delete_resource_attachment("jobs", pk, attachment_pk)


@login_required
def task_list(request):
    return _resource_list(request, "tasks")


@login_required
def task_edit(request, pk):
    return _resource_edit(request, "tasks", pk)


@login_required
@require_POST
def task_attachment_upload(request, pk):
    return _upload_resource_attachments(request, "tasks", pk)


@login_required
def task_attachment_download(_request, attachment_pk):
    return _download_resource_attachment("tasks", attachment_pk)


@login_required
@require_POST
def task_attachment_delete(_request, pk, attachment_pk):
    return _delete_resource_attachment("tasks", pk, attachment_pk)


@login_required
def client_list(request):
    return _resource_list(request, "clients")


@login_required
def client_edit(request, pk):
    return _resource_edit(request, "clients", pk)


@login_required
@require_POST
def client_attachment_upload(request, pk):
    return _upload_resource_attachments(request, "clients", pk)


@login_required
def client_attachment_download(_request, attachment_pk):
    return _download_resource_attachment("clients", attachment_pk)


@login_required
@require_POST
def client_attachment_delete(_request, pk, attachment_pk):
    return _delete_resource_attachment("clients", pk, attachment_pk)

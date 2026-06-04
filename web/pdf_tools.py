from io import BytesIO


class PdfTemplateError(RuntimeError):
    pass


def _load_pypdf():
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError as exc:
        raise PdfTemplateError('pypdf is not installed for this project yet.') from exc
    return PdfReader, PdfWriter


def _read_pdf_bytes(pdf_template):
    if not pdf_template.file:
        raise PdfTemplateError('PDF template file is missing.')
    with pdf_template.file.open('rb') as handle:
        return handle.read()


def extract_pdf_field_names(pdf_template):
    PdfReader, _ = _load_pypdf()
    reader = PdfReader(BytesIO(_read_pdf_bytes(pdf_template)))
    fields = reader.get_fields() or {}
    return sorted(fields.keys())


def refresh_pdf_template_fields(pdf_template, save=True):
    pdf_template.detected_fields = extract_pdf_field_names(pdf_template)
    if save:
        pdf_template.save(update_fields=['detected_fields', 'updated_at'])
    return pdf_template.detected_fields


def _serialize_value(mapping, value):
    if value is None:
        return ''
    if hasattr(value, 'isoformat'):
        value = value.isoformat()
    if isinstance(value, bool):
        if mapping.format_hint == mapping.FormatHint.YES_NO:
            return 'Yes' if value else 'No'
        return 'Yes' if value else 'Off'
    return str(value)


def build_pdf_field_values(pdf_template, record):
    values = {}
    extra = getattr(record, 'extra_data', {}) or {}
    for mapping in pdf_template.field_mappings.all():
        if mapping.source_kind == mapping.SourceKind.BASE:
            raw = getattr(record, mapping.source_key, '')
        else:
            raw = extra.get(mapping.source_key, '')
        values[mapping.pdf_field_name] = _serialize_value(mapping, raw)
    return values


def generate_filled_pdf(pdf_template, record):
    PdfReader, PdfWriter = _load_pypdf()
    reader = PdfReader(BytesIO(_read_pdf_bytes(pdf_template)))
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    values = build_pdf_field_values(pdf_template, record)
    for page in writer.pages:
        writer.update_page_form_field_values(page, values, auto_regenerate=False)
    output = BytesIO()
    writer.write(output)
    output.seek(0)
    return output

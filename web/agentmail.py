import json
from urllib import error, request

from django.conf import settings


class AgentMailError(RuntimeError):
    pass


def send_agentmail_message(*, to, subject, text, html=None, reply_to=None, labels=None):
    if not settings.AGENTMAIL_API_KEY or not settings.AGENTMAIL_INBOX_ID:
        raise AgentMailError("AgentMail is not configured. Set AGENTMAIL_API_KEY and AGENTMAIL_INBOX_ID.")

    payload = {
        "to": to if isinstance(to, list) else [to],
        "subject": subject,
        "text": text,
        "labels": labels or [],
    }
    if html:
        payload["html"] = html
    if reply_to:
        payload["reply_to"] = reply_to

    api_base = settings.AGENTMAIL_API_BASE.rstrip("/")
    inbox_id = settings.AGENTMAIL_INBOX_ID
    req = request.Request(
        f"{api_base}/inboxes/{inbox_id}/messages/send",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {settings.AGENTMAIL_API_KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=20) as response:
            body = response.read().decode("utf-8")
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")
        raise AgentMailError(f"AgentMail returned HTTP {exc.code}: {detail[:300]}") from exc
    except error.URLError as exc:
        raise AgentMailError(f"AgentMail request failed: {exc.reason}") from exc

    try:
        return json.loads(body) if body else {"ok": True}
    except json.JSONDecodeError:
        return {"raw": body}

"""Render emails with Jinja2 and deliver them through SES v2 (one email per recipient)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from pricepulse.config import Settings
from pricepulse.services.digest import Digest
from pricepulse.storage.delivery import DeliveryLog

log = logging.getLogger(__name__)

_TEMPLATES = Path(__file__).resolve().parents[1] / "api" / "templates" / "email"
_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATES)),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def render_html(digest: Digest) -> str:
    return _env.get_template("digest.html").render(d=digest)


def render_text(digest: Digest) -> str:
    return _env.get_template("digest.txt").render(d=digest)


def ses_client(settings: Settings) -> Any:
    """One SES v2 client per invocation; passed explicitly so tests can substitute a stub."""
    import boto3

    return boto3.client("sesv2", region_name=settings.aws_region)


def send_email(to: str, subject: str, html: str, text: str, sender: str, *, ses: Any) -> None:
    simple: dict[str, Any] = {
        "Subject": {"Data": subject, "Charset": "UTF-8"},
        "Body": {
            "Html": {"Data": html, "Charset": "UTF-8"},
            "Text": {"Data": text, "Charset": "UTF-8"},
        },
    }
    ses.send_email(
        FromEmailAddress=sender, Destination={"ToAddresses": [to]}, Content={"Simple": simple}
    )


def send_digests(
    digests: dict[str, Digest], sender: str, ses: Any, delivery: DeliveryLog, run_key: str
) -> tuple[int, dict[str, str]]:
    """Send every digest, one SES call per recipient; returns (sent, {recipient: error}).
    Recipients already marked in `delivery` for this run are skipped, so a re-invocation
    (Lambda retry after a crash, manual re-run) never resends what SES accepted. A failure
    never raises: raising would retry the batch. The caller reports the failures instead."""
    sent = 0
    failed: dict[str, str] = {}
    for to, digest in digests.items():
        if delivery.was_sent(run_key, to):
            log.info("digest to %s already sent for %s", to, run_key)
            continue
        try:
            send_email(
                to, digest.subject, render_html(digest), render_text(digest), sender, ses=ses
            )
        except Exception as exc:  # noqa: BLE001 - one recipient must not block the others
            failed[to] = f"{type(exc).__name__}: {exc}"
            log.exception("digest to %s failed", to)
            continue
        delivery.mark_sent(run_key, to)
        sent += 1
        log.info("sent digest to %s: %s", to, digest.subject)
    return sent, failed

from decimal import Decimal
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from pricepulse.config import Settings
from pricepulse.lambda_handlers import notify
from pricepulse.services.digest import RETAILER_FLAG_CAP, build_digests
from pricepulse.services.ingest import AlertOut, ProcessResult
from pricepulse.services.mail import render_html, render_text, send_digests
from pricepulse.services.notify import run_notify
from pricepulse.storage.delivery import LocalDeliveryLog, marker_key


class _Ctx:
    function_name = "notify"
    memory_limit_in_mb = 256
    invoked_function_arn = "arn:aws:lambda:us-east-1:123456789012:function:notify"
    aws_request_id = "req-1"


def alert(kind: str, name: str, pct: str) -> AlertOut:
    return AlertOut(
        kind=kind,
        product_id=hash(name) % 1000,
        name=name,
        url=f"https://example.com/{name}",
        source="ikea",
        old_price=Decimal("100.00"),
        new_price=Decimal("100.00") * (1 - Decimal(pct) / 100),
        discount_pct=Decimal(pct),
    )


def result(alerts: list[AlertOut], skipped: bool = False) -> ProcessResult:
    return ProcessResult(1, "ikea", "raw/ikea/x.json.gz", 10, 10, alerts, skipped=skipped)


def test_build_digests_sections_and_recipients() -> None:
    alerts = [
        alert("new_deal", "B", "25.0"),
        alert("new_deal", "A", "40.0"),
        alert("price_drop", "C", "30.0"),
        *[alert("retailer_flag", f"F{i:03}", "0.0") for i in range(RETAILER_FLAG_CAP + 5)],
    ]
    digests = build_digests(result(alerts), ["owner@example.com", "second@example.com"])
    assert set(digests) == {"owner@example.com", "second@example.com"}
    owner = digests["owner@example.com"]
    assert [a.name for a in owner.new_deals] == ["A", "B"]  # sorted by discount desc
    assert [a.name for a in owner.price_drops] == ["C"]
    assert len(owner.retailer_flags) == RETAILER_FLAG_CAP and owner.retailer_flags_overflow == 5
    assert owner.subject.startswith("PricePulse: 2 new deals, 1 price drops (ikea, ")
    assert digests["second@example.com"].new_deals == owner.new_deals


def test_build_digests_drops_empty_and_skipped() -> None:
    assert build_digests(result([], skipped=True), ["o@example.com"]) == {}
    assert build_digests(result([]), ["o@example.com"]) == {}


def test_render_templates() -> None:
    digest = build_digests(
        result([alert("new_deal", "KALLAX", "40.0"), alert("price_drop", "BILLY", "30.0")]),
        ["o@example.com"],
    )["o@example.com"]
    text = render_text(digest)
    assert "NEW DEALS (1)" in text and "KALLAX" in text and "-40.0%" in text
    assert "PRICE DROPS (1)" in text and "$70.00" in text and "(was $100.00" in text
    html = render_html(digest)
    assert "<s>$100.00</s>" in html and "BILLY" in html and "-30.0%" in html


class _Ses:
    def __init__(self, reject: set[str] = frozenset()) -> None:
        self.calls: list[dict] = []
        self.reject = reject

    def send_email(self, **kw: object) -> None:
        to = kw["Destination"]["ToAddresses"][0]  # type: ignore[index]
        if to in self.reject:
            raise RuntimeError(f"MessageRejected for {to}")
        self.calls.append(kw)


RUN = "raw/ikea/x.json.gz"


def test_send_digests_sends_no_list_unsubscribe_headers(tmp_path: Path) -> None:
    """The digest goes to the owner's configured addresses only: nothing to unsubscribe from."""
    ses = _Ses()
    digests = build_digests(result([alert("new_deal", "KALLAX", "40.0")]), ["o@example.com"])
    log = LocalDeliveryLog(tmp_path)
    assert send_digests(digests, "sender@example.com", ses, log, RUN) == (1, {})
    assert "Headers" not in ses.calls[0]["Content"]["Simple"]


def test_send_digests_isolates_a_rejected_recipient_and_skips_delivered(tmp_path: Path) -> None:
    """One rejected recipient neither blocks the rest nor raises (a raise would make Lambda
    retry the batch); the failure is returned. A re-invocation for the same run sends only to
    recipients without a delivery marker, so the accepted digest is never resent."""
    alerts = [alert("new_deal", "BILLY", "30.0")]
    digests = build_digests(result(alerts), ["a@example.com", "b@example.com"])
    log = LocalDeliveryLog(tmp_path)
    ses = _Ses(reject={"a@example.com"})
    sent, failed = send_digests(digests, "sender@example.com", ses, log, RUN)
    assert sent == 1 and list(failed) == ["a@example.com"]
    assert failed["a@example.com"].startswith("RuntimeError: MessageRejected")
    assert [c["Destination"]["ToAddresses"][0] for c in ses.calls] == ["b@example.com"]
    assert log.was_sent(RUN, "b@example.com") and not log.was_sent(RUN, "a@example.com")
    # retry: SES accepts a@ now; b@ is skipped, not resent
    ses = _Ses()
    assert send_digests(digests, "sender@example.com", ses, log, RUN) == (1, {})
    assert [c["Destination"]["ToAddresses"][0] for c in ses.calls] == ["a@example.com"]
    # a different run is a different marker
    ses = _Ses()
    assert send_digests(digests, "sender@example.com", ses, log, "raw/ikea/z.json.gz")[0] == 2


def test_marker_key_hides_addresses() -> None:
    key = marker_key("raw/ikea/2026-09-07/130100-abcd.json.gz", "Someone@Example.com")
    assert key.startswith("sent/ikea/2026-09-07/130100-abcd/") and "example" not in key
    assert key == marker_key("raw/ikea/2026-09-07/130100-abcd.json.gz", "someone@example.com")


def test_run_notify_reports_failures_to_alarms_topic(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    published: list[dict] = []

    class _Sns:
        def publish(self, **kw: object) -> None:
            published.append(kw)

    monkeypatch.setattr("boto3.client", lambda name, **_: _Sns() if name == "sns" else None)
    monkeypatch.setattr(
        "pricepulse.services.notify.ses_client", lambda _s: _Ses(reject={"a@example.com"})
    )
    alerts = [alert("new_deal", "BILLY", "30.0")]
    recipients = ["a@example.com", "b@example.com"]
    settings = Settings(
        ses_sender="sender@example.com",
        alarms_topic_arn="arn:aws:sns:us-east-1:1:alarms",
        raw_local_dir=str(tmp_path),
        alert_recipients=recipients,
    )
    assert run_notify(result(alerts), settings) == 1
    assert len(published) == 1 and published[0]["TopicArn"] == settings.alarms_topic_arn
    assert "a@example.com: RuntimeError" in published[0]["Message"]
    assert "raw/ikea/x.json.gz" in published[0]["Message"]
    # Without a topic (local) the failure is loud instead.
    with pytest.raises(RuntimeError, match="1 digest"):
        run_notify(
            result(alerts),
            Settings(
                ses_sender="sender@example.com",
                raw_local_dir=str(tmp_path),
                alert_recipients=recipients,
            ),
        )


@mock_aws
def test_notify_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    ses = boto3.client("sesv2", region_name="us-east-1")
    ses.create_email_identity(EmailIdentity="sender@example.com")
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="pricepulse-test-raw")
    alerts = [alert("new_deal", "KALLAX", "40.0")]
    monkeypatch.setenv("SES_SENDER", "sender@example.com")
    monkeypatch.setenv("ALERT_RECIPIENTS", "o@example.com,w@example.com")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("RAW_BUCKET", "pricepulse-test-raw")
    event = {"responsePayload": result(alerts).to_dict()}
    assert notify.handler(event, _Ctx()) == {"sent": 2}
    # Lambda re-delivers the same payload: both recipients carry S3 markers, nothing resent.
    assert notify.handler(event, _Ctx()) == {"sent": 0}
    keys = boto3.client("s3", region_name="us-east-1").list_objects_v2(
        Bucket="pricepulse-test-raw", Prefix="sent/"
    )["Contents"]
    assert len(keys) == 2 and all(k["Key"].startswith("sent/ikea/x/") for k in keys)
    skipped = {"responsePayload": result([], skipped=True).to_dict()}
    assert notify.handler(skipped, _Ctx()) == {"sent": 0}


@mock_aws
def test_notify_invalidates_cdn_when_data_landed(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    class _CF:
        def create_invalidation(self, **kwargs: object) -> dict:
            calls.append(kwargs)
            return {"Invalidation": {"Id": "I1"}}

    monkeypatch.setattr("boto3.client", lambda name, **_: _CF() if name == "cloudfront" else None)
    monkeypatch.setenv("CLOUDFRONT_DISTRIBUTION_ID", "E123")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    # data landed but nothing to send: still invalidates, sends nothing
    assert notify.handler({"responsePayload": result([]).to_dict()}, _Ctx()) == {"sent": 0}
    assert len(calls) == 1
    assert calls[0]["DistributionId"] == "E123"
    assert calls[0]["InvalidationBatch"]["Paths"]["Items"] == ["/*"]
    assert calls[0]["InvalidationBatch"]["CallerReference"] == "raw/ikea/x.json.gz"
    # re-delivered event (skipped) touches nothing
    skipped = {"responsePayload": result([], skipped=True).to_dict()}
    assert notify.handler(skipped, _Ctx()) == {"sent": 0}
    assert len(calls) == 1

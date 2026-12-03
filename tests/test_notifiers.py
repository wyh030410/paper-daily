"""Notifier tests — no real network (smtplib and clawbot calls are mocked)."""

from email import message_from_string
from unittest.mock import patch

import pytest

from digest.notifiers import EmailNotifier, IlinkNotifier


# --------------------------- EmailNotifier ---------------------------

class _FakeSMTP:
    """Records login / send_message; usable as a context manager."""

    instances: list["_FakeSMTP"] = []

    def __init__(self, host, port, local_hostname=None, timeout=None):
        self.host, self.port = host, port
        self.local_hostname = local_hostname
        self.started_tls = False
        self.logged_in = None
        self.sent = None
        _FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        self.started_tls = True

    def login(self, user, password):
        self.logged_in = (user, password)

    def send_message(self, msg, from_addr=None, to_addrs=None):
        self.sent = (from_addr, to_addrs, msg.as_string())


def _email_notifier(port=587):
    return EmailNotifier(
        host="smtp.example.com",
        port=port,
        user="u@example.com",
        password="pw",
        sender="from@example.com",
        recipients=["a@example.com", "b@example.com"],
    )


def test_email_sends_multipart_with_plain_and_html():
    _FakeSMTP.instances = []
    with patch("digest.notifiers.smtplib.SMTP", _FakeSMTP):
        _email_notifier().send(
            subject="论文日报 · 2026-06-15",
            markdown="# 标题\n\n正文",
            plaintext="标题\n正文",
        )
    smtp = _FakeSMTP.instances[-1]
    assert smtp.started_tls is True          # 587 => STARTTLS
    assert smtp.logged_in == ("u@example.com", "pw")
    sender, recipients, body = smtp.sent
    assert sender == "from@example.com"
    assert recipients == ["a@example.com", "b@example.com"]
    parsed = message_from_string(body)
    subtypes = {p.get_content_type() for p in parsed.walk()}
    assert "text/plain" in subtypes and "text/html" in subtypes


def test_email_sets_list_unsubscribe_headers():
    _FakeSMTP.instances = []
    with patch("digest.notifiers.smtplib.SMTP", _FakeSMTP):
        _email_notifier().send(
            subject="s", markdown="x", plaintext="x",
            list_unsubscribe_url="https://prefs.example.com/unsubscribe?token=abc",
        )
    _, _, body = _FakeSMTP.instances[-1].sent
    parsed = message_from_string(body)
    assert parsed["List-Unsubscribe"] == "<https://prefs.example.com/unsubscribe?token=abc>"
    assert parsed["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


def test_email_omits_list_unsubscribe_when_no_url():
    _FakeSMTP.instances = []
    with patch("digest.notifiers.smtplib.SMTP", _FakeSMTP):
        _email_notifier().send(subject="s", markdown="x", plaintext="x")
    _, _, body = _FakeSMTP.instances[-1].sent
    parsed = message_from_string(body)
    assert parsed["List-Unsubscribe"] is None


def test_email_port_465_uses_ssl():
    _FakeSMTP.instances = []
    with patch("digest.notifiers.smtplib.SMTP_SSL", _FakeSMTP):
        _email_notifier(port=465).send(subject="s", markdown="x", plaintext="x")
    # SMTP_SSL path doesn't call starttls
    assert _FakeSMTP.instances[-1].started_tls is False


def test_email_empty_recipients_raises():
    n = EmailNotifier(
        host="h", port=587, user=None, password=None,
        sender="from@example.com", recipients=[],
    )
    with pytest.raises(ValueError):
        n.send(subject="s", markdown="x", plaintext="x")


# --------------------------- IlinkNotifier ---------------------------

def _make_async_recorder(record, key):
    async def _fn(*args, **kwargs):
        record.append((key, args))
        return {"messageId": "mid"}
    return _fn


def _ilink_patches(record):
    async def _upload(*args, **kwargs):
        record.append(("upload", args))
        return object()  # stand-in UploadedFileInfo

    return [
        patch("wechat_clawbot.messaging.send.send_message_weixin",
              _make_async_recorder(record, "text")),
        patch("wechat_clawbot.messaging.send.send_file_message_weixin",
              _make_async_recorder(record, "file")),
        patch("wechat_clawbot.cdn.upload.upload_file_attachment_to_weixin", _upload),
    ]


def _ilink():
    return IlinkNotifier(
        base_url="https://ilink.example.com",
        token="tok",
        to_user_id="user123",
        context_token=None,
        cdn_base_url="https://cdn.example.com/c2c",
    )


def test_ilink_text_only_when_no_attachment():
    record: list = []
    ps = _ilink_patches(record)
    for p in ps:
        p.start()
    try:
        _ilink().send(subject="s", markdown="# x", plaintext="纯文本正文")
    finally:
        for p in ps:
            p.stop()
    keys = [k for k, _ in record]
    assert keys == ["text"]  # no upload, no file


def test_ilink_uploads_and_sends_file_with_attachment(tmp_path):
    f = tmp_path / "paper-daily-2026-06-15.md"
    f.write_text("# 报告", encoding="utf-8")
    record: list = []
    ps = _ilink_patches(record)
    for p in ps:
        p.start()
    try:
        _ilink().send(
            subject="s", markdown="# x", plaintext="纯文本正文",
            attachment_path=str(f),
        )
    finally:
        for p in ps:
            p.stop()
    keys = [k for k, _ in record]
    assert keys == ["text", "upload", "file"]


def test_ehlo_hostname_falls_back_when_fqdn_is_not_ascii():
    """A non-ASCII machine/network name must not break the SMTP handshake."""
    from digest.notifiers import _ehlo_hostname

    with patch("digest.notifiers.socket.getfqdn", return_value="wyh\u7684\u7535\u8111"):
        assert _ehlo_hostname() == "localhost"
    with patch("digest.notifiers.socket.getfqdn", return_value="host.example.com"):
        assert _ehlo_hostname() == "host.example.com"


def test_email_passes_ascii_safe_local_hostname():
    _FakeSMTP.instances = []
    with patch("digest.notifiers.smtplib.SMTP", _FakeSMTP), patch(
        "digest.notifiers.socket.getfqdn", return_value="\u4e3b\u673a"
    ):
        _email_notifier().send(subject="s", markdown="x", plaintext="x")
    assert _FakeSMTP.instances[-1].local_hostname == "localhost"

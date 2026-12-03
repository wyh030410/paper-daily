"""Delivery channels (Notifier abstraction + SMTP / ClawBot implementations).

Each Notifier.send raises on failure; the deliver node isolates per-channel
errors and records status (see tasks/00-overview.md §5).
"""

from __future__ import annotations

import asyncio
import smtplib
import socket
from abc import ABC, abstractmethod
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import markdown as md_lib


def _ehlo_hostname() -> str:
    """ASCII-safe name for SMTP EHLO.

    smtplib defaults to socket.getfqdn(), which on some networks / machine
    names contains non-ASCII characters and makes the whole send fail with
    "'ascii' codec can't encode ...". Fall back to "localhost" in that case.
    """
    try:
        name = socket.getfqdn()
        name.encode("ascii")
        return name if name and " " not in name else "localhost"
    except (UnicodeError, OSError):
        return "localhost"


class Notifier(ABC):
    """A delivery channel for the assembled digest."""

    @abstractmethod
    def send(
        self,
        *,
        subject: str,
        markdown: str,
        plaintext: str,
        attachment_path: str | None = None,
        list_unsubscribe_url: str | None = None,
    ) -> None:
        raise NotImplementedError


class EmailNotifier(Notifier):
    """Send the full digest via SMTP as a multipart text + HTML email.

    Port 465 => implicit TLS (SMTP_SSL); otherwise STARTTLS.
    """

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str | None,
        password: str | None,
        sender: str,
        recipients: list[str],
    ) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._sender = sender
        self._recipients = recipients

    def send(
        self,
        *,
        subject: str,
        markdown: str,
        plaintext: str,
        attachment_path: str | None = None,
        list_unsubscribe_url: str | None = None,
    ) -> None:
        if not self._recipients:
            raise ValueError("EmailNotifier: 收件名单为空")

        html = md_lib.markdown(markdown, extensions=["extra", "sane_lists"])
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = self._sender
        msg["To"] = ", ".join(self._recipients)
        if list_unsubscribe_url:
            # RFC 8058 one-click unsubscribe (lands on POST /unsubscribe).
            msg["List-Unsubscribe"] = f"<{list_unsubscribe_url}>"
            msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        msg.attach(MIMEText(plaintext, "plain", "utf-8"))
        msg.attach(MIMEText(html, "html", "utf-8"))

        local = _ehlo_hostname()
        if self._port == 465:
            with smtplib.SMTP_SSL(
                self._host, self._port, local_hostname=local, timeout=30
            ) as smtp:
                self._login_and_send(smtp, msg)
        else:
            with smtplib.SMTP(
                self._host, self._port, local_hostname=local, timeout=30
            ) as smtp:
                smtp.starttls()
                self._login_and_send(smtp, msg)

    def _login_and_send(self, smtp: smtplib.SMTP, msg: MIMEMultipart) -> None:
        if self._user and self._password:
            smtp.login(self._user, self._password)
        # send_message serialises headers/body safely (non-ASCII included).
        smtp.send_message(msg, from_addr=self._sender, to_addrs=self._recipients)


class IlinkNotifier(Notifier):
    """Push a concise plaintext digest to WeChat via ClawBot ilink, with an
    optional file attachment (the full markdown report).

    The wechat_clawbot helpers are async; we drive them with asyncio.run since
    the pipeline runs once per process and the deliver node is synchronous.
    """

    def __init__(
        self,
        *,
        base_url: str,
        token: str | None,
        to_user_id: str,
        context_token: str | None = None,
        cdn_base_url: str,
    ) -> None:
        self._base_url = base_url
        self._token = token
        self._to_user_id = to_user_id
        self._context_token = context_token
        self._cdn_base_url = cdn_base_url

    def send(
        self,
        *,
        subject: str,
        markdown: str,
        plaintext: str,
        attachment_path: str | None = None,
        list_unsubscribe_url: str | None = None,  # ignored: IM channel
    ) -> None:
        asyncio.run(self._send_async(plaintext, attachment_path))

    async def _send_async(self, plaintext: str, attachment_path: str | None) -> None:
        from wechat_clawbot.api.client import WeixinApiOptions
        from wechat_clawbot.cdn.upload import upload_file_attachment_to_weixin
        from wechat_clawbot.messaging.send import (
            send_file_message_weixin,
            send_message_weixin,
        )

        opts = WeixinApiOptions(
            base_url=self._base_url,
            token=self._token,
            context_token=self._context_token,
        )
        to = self._to_user_id

        # 1) concise plaintext body
        await send_message_weixin(to, plaintext, opts)

        # 2) optional full-report file attachment
        if attachment_path:
            uploaded = await upload_file_attachment_to_weixin(
                attachment_path, to, opts, self._cdn_base_url
            )
            await send_file_message_weixin(
                to, "", Path(attachment_path).name, uploaded, opts
            )

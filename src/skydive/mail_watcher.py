# -*- coding: utf-8 -*-
r"""
Skydive for Windows — IMAP Email Watcher & Windows Credential Manager Storage
PACKAGE: skydive.mail_watcher
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import email
from email.header import decode_header
from email.utils import parseaddr
import imaplib
import json
import os
import ssl
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal

from .paths import DATA_DIR

MAIL_STATE_PATH = DATA_DIR / "mail_state.json"
CRED_TARGET_NAME = "SkydiveWindows/MailIMAP"

MAIL_PROVIDER_PRESETS: Dict[str, Tuple[str, int]] = {
    "Gmail": ("imap.gmail.com", 993),
    "Outlook / Office 365": ("outlook.office365.com", 993),
    "Yahoo": ("imap.mail.yahoo.com", 993),
    "iCloud": ("imap.mail.me.com", 993),
    "Custom IMAP": ("", 993),
}

# Windows Credential Manager structures (advapi32.dll)
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def save_mail_password(username: str, password: str, target: str = CRED_TARGET_NAME) -> bool:
    """Store IMAP app password securely in Windows Credential Manager (never in JSON)."""
    if os.name != "nt" or not password:
        return False
    try:
        blob = password.encode("utf-16-le")
        arr = (ctypes.c_ubyte * len(blob))(*blob)
        cred = _CREDENTIALW(
            Flags=0,
            Type=CRED_TYPE_GENERIC,
            TargetName=target,
            Comment="Skydive for Windows Mail Notifier",
            LastWritten=wintypes.FILETIME(0, 0),
            CredentialBlobSize=len(blob),
            CredentialBlob=arr,
            Persist=CRED_PERSIST_LOCAL_MACHINE,
            AttributeCount=0,
            Attributes=None,
            TargetAlias=None,
            UserName=username,
        )
        return bool(ctypes.windll.advapi32.CredWriteW(ctypes.byref(cred), 0))
    except Exception:
        return False


def load_mail_password(target: str = CRED_TARGET_NAME) -> str:
    """Retrieve IMAP password from SKYDIVE_MAIL_PASSWORD env var or Windows Credential Manager."""
    env_pw = os.environ.get("SKYDIVE_MAIL_PASSWORD", "").strip()
    if env_pw:
        return env_pw
    if os.name != "nt":
        return ""
    try:
        p_cred = ctypes.POINTER(_CREDENTIALW)()
        ok = ctypes.windll.advapi32.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(p_cred))
        if not ok:
            return ""
        try:
            size = int(p_cred.contents.CredentialBlobSize)
            if size <= 0 or not p_cred.contents.CredentialBlob:
                return ""
            raw = bytes(p_cred.contents.CredentialBlob[:size])
            return raw.decode("utf-16-le", errors="ignore")
        finally:
            ctypes.windll.advapi32.CredFree(p_cred)
    except Exception:
        return ""


def delete_mail_password(target: str = CRED_TARGET_NAME) -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.advapi32.CredDeleteW(target, CRED_TYPE_GENERIC, 0))
    except Exception:
        return False


def decode_mime_header(raw_value: Optional[str]) -> str:
    """Decode RFC-2047 encoded email headers safely into clean Unicode text."""
    if not raw_value:
        return ""
    parts: List[str] = []
    for chunk, charset in decode_header(raw_value):
        if isinstance(chunk, bytes):
            enc = charset or "utf-8"
            try:
                parts.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def extract_text_snippet(msg: email.message.Message, max_chars: int = 140) -> str:
    """Extract a clean single-line plain-text preview from an email message."""
    body_text = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "").lower()
            if ctype == "text/plain" and "attachment" not in disp:
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes):
                    charset = part.get_content_charset() or "utf-8"
                    body_text = payload.decode(charset, errors="replace")
                    break
    else:
        if msg.get_content_type() == "text/plain":
            payload = msg.get_payload(decode=True)
            if isinstance(payload, bytes):
                charset = msg.get_content_charset() or "utf-8"
                body_text = payload.decode(charset, errors="replace")

    collapsed = " ".join(body_text.split())
    if len(collapsed) > max_chars:
        return collapsed[: max_chars - 1].rstrip() + "…"
    return collapsed


def parse_email_message(uid: int, raw_bytes: bytes) -> "MailSummary":
    """Parse raw RFC-822 email bytes into a lightweight MailSummary."""
    msg = email.message_from_bytes(raw_bytes)
    raw_from = decode_mime_header(msg.get("From", ""))
    disp_name, addr = parseaddr(raw_from)
    sender = disp_name or addr or raw_from or "Unknown sender"
    subject = decode_mime_header(msg.get("Subject", "")) or "(No subject)"
    date_str = decode_mime_header(msg.get("Date", ""))
    snippet = extract_text_snippet(msg)
    return MailSummary(
        uid=int(uid),
        sender=sender,
        sender_email=addr,
        subject=subject,
        date=date_str,
        snippet=snippet,
    )


@dataclass(frozen=True)
class MailSummary:
    uid: int
    sender: str
    sender_email: str
    subject: str
    date: str = ""
    snippet: str = ""


def format_imap_error(exc: Exception, host: str = "") -> str:
    """Turn raw imaplib bytes/exception into a clean, actionable error message."""
    raw = exc.args[0] if getattr(exc, "args", None) else str(exc)
    if isinstance(raw, bytes):
        msg = raw.decode("utf-8", errors="replace").strip()
    else:
        msg = str(raw).strip()
    low = msg.lower()
    if "authenticationfailed" in low or "invalid credentials" in low or "login failed" in low:
        if "gmail" in host.lower():
            return (
                "Gmail login rejected: regular passwords do not work over IMAP. "
                "Turn on 2-Step Verification (myaccount.google.com/signinoptions/twosv) first, then create a "
                "16-char App Password (myaccount.google.com/apppasswords). If a Work/Edu account blocks App "
                "Passwords, uncheck Mail Alerts and ask Skydive to open/search Gmail in Chrome."
            )
        return (
            "Mail login rejected (Invalid credentials). Check your email/username and "
            "use an App Password if 2-Step Verification is enabled."
        )
    return msg or type(exc).__name__


class ImapMailClient:
    """Stateless IMAP SSL helper for checking unread counts and fetching new messages."""

    def __init__(self, host: str, port: int, username: str, password: str, folder: str = "INBOX"):
        self.host = host.strip()
        self.port = int(port)
        self.username = username.strip()
        clean_pw = password.strip()
        if "gmail" in self.host.lower():
            no_space = clean_pw.replace(" ", "")
            if len(no_space) == 16 and no_space.isalnum():
                clean_pw = no_space
        self.password = clean_pw
        self.folder = folder.strip() or "INBOX"

    def _connect(self, timeout: float = 15.0) -> imaplib.IMAP4_SSL:
        ctx = ssl.create_default_context()
        imap = imaplib.IMAP4_SSL(self.host, self.port, ssl_context=ctx, timeout=timeout)
        imap.login(self.username, self.password)
        status, _ = imap.select(self.folder, readonly=True)
        if status != "OK":
            raise RuntimeError(f"Could not select folder {self.folder!r}")
        return imap

    def test_connection(self) -> Tuple[bool, str, int]:
        imap = self._connect()
        try:
            typ, data = imap.uid("search", None, "UNSEEN")
            unseen_count = len(data[0].split()) if typ == "OK" and data and data[0] else 0
            return True, f"Connected ({unseen_count} unread in {self.folder}).", unseen_count
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    def fetch_unseen(self, after_uid: int = 0, limit: int = 5) -> Tuple[int, int, List[MailSummary]]:
        """
        Return (total_unseen_count, highest_unseen_uid, fetched_messages).
        If after_uid > 0, only fetches headers/bodies for unseen UIDs > after_uid.
        """
        imap = self._connect()
        try:
            typ, data = imap.uid("search", None, "UNSEEN")
            if typ != "OK" or not data or not data[0]:
                return 0, after_uid, []

            uids = [int(x) for x in data[0].split() if x.isdigit()]
            total_unseen = len(uids)
            highest_uid = max(uids) if uids else after_uid

            target_uids = [u for u in uids if u > after_uid] if after_uid > 0 else uids
            if not target_uids:
                return total_unseen, max(highest_uid, after_uid), []

            # Fetch most recent up to `limit`
            selected = sorted(target_uids)[-limit:]
            messages: List[MailSummary] = []
            for uid in selected:
                ftyp, msg_data = imap.uid("fetch", str(uid), "(BODY.PEEK[])")
                if ftyp != "OK" or not msg_data:
                    continue
                for part in msg_data:
                    if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
                        messages.append(parse_email_message(uid, part[1]))
                        break
            return total_unseen, max(highest_uid, after_uid), messages
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    def search_messages(self, query: str, limit: int = 5) -> List[MailSummary]:
        """Search mailbox messages matching `query` by subject/sender/body (most recent first)."""
        clean_q = " ".join(query.strip().split())
        if not clean_q:
            _, _, msgs = self.fetch_unseen(after_uid=0, limit=limit)
            return list(reversed(msgs))

        imap = self._connect()
        try:
            uids: List[int] = []
            safe_ascii = "".join(ch for ch in clean_q if 32 <= ord(ch) < 127).replace('"', "").replace("\\", "")
            if safe_ascii:
                try:
                    quoted = f'"{safe_ascii}"'
                    typ, data = imap.uid("search", None, "OR", "SUBJECT", quoted, "TEXT", quoted)
                    if typ == "OK" and data and data[0]:
                        uids = [int(x) for x in data[0].split() if x.isdigit()]
                except Exception:
                    uids = []

            if not uids:
                typ, data = imap.uid("search", None, "ALL")
                if typ == "OK" and data and data[0]:
                    all_uids = [int(x) for x in data[0].split() if x.isdigit()]
                    uids = sorted(all_uids)[-max(20, limit * 4):]
                else:
                    return []

            selected = sorted(uids)[-max(limit * 3, 12):]
            q_low = clean_q.lower()
            matches: List[MailSummary] = []
            for uid in reversed(selected):
                ftyp, msg_data = imap.uid("fetch", str(uid), "(BODY.PEEK[])")
                if ftyp != "OK" or not msg_data:
                    continue
                for part in msg_data:
                    if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
                        summary = parse_email_message(uid, part[1])
                        hay = f"{summary.sender} {summary.sender_email} {summary.subject} {summary.snippet}".lower()
                        if all(tok in hay for tok in q_low.split()):
                            matches.append(summary)
                        break
                if len(matches) >= limit:
                    break
            return matches
        finally:
            try:
                imap.logout()
            except Exception:
                pass


class SkydiveMailWatcher(QObject):
    """
    Background IMAP mail watcher for Skydive for Windows:
    - Polls INBOX at configurable intervals without blocking the Qt UI
    - Establishes a baseline UID on first run so old unread mail doesn't spam notifications
    - Emits `new_mail_sig` when newly arrived unread emails appear
    """

    new_mail_sig = Signal(list)  # list[MailSummary]
    unread_count_sig = Signal(int)
    status_sig = Signal(bool, str)

    def __init__(self, state_path: Path = MAIL_STATE_PATH, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.state_path = Path(state_path)
        self.enabled: bool = False
        self.host: str = "imap.gmail.com"
        self.port: int = 993
        self.email_addr: str = ""
        self.folder: str = "INBOX"
        self.poll_sec: int = 60

        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._recent_cache: List[MailSummary] = []
        self._last_uid: int = self._load_last_uid()
        self._last_error: str = ""
        self.last_check_ok: bool = True

    @property
    def last_error(self) -> str:
        return self._last_error

    def _load_last_uid(self) -> int:
        try:
            if self.state_path.exists():
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                return int(data.get("last_uid", 0))
        except Exception:
            pass
        return 0

    def _save_last_uid(self, uid: int, account_key: str) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps({"account": account_key, "last_uid": int(uid)}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def configure(
        self,
        enabled: bool,
        host: str,
        port: int,
        email_addr: str,
        folder: str = "INBOX",
        poll_sec: int = 60,
    ) -> None:
        prev_account = f"{self.email_addr}@{self.host}/{self.folder}"
        new_account = f"{email_addr.strip()}@{host.strip()}/{folder.strip() or 'INBOX'}"
        self.enabled = bool(enabled)
        self.host = host.strip()
        self.port = int(port or 993)
        self.email_addr = email_addr.strip()
        self.folder = folder.strip() or "INBOX"
        self.poll_sec = max(15, min(600, int(poll_sec or 60)))

        if new_account != prev_account and prev_account != "@/INBOX":
            # Account changed; reset baseline so next poll captures current inbox baseline
            self._last_uid = 0

        self._last_error = ""
        self.last_check_ok = True

        if self.enabled:
            self.start()
            self._wake_event.set()
        else:
            self.stop()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        if not self.enabled or not self.host or not self.email_addr:
            return
        self._stop_event.clear()
        self._wake_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def trigger_check_now(self) -> None:
        """Wake background polling thread immediately for a manual check."""
        if not self.enabled:
            return
        if not (self._thread and self._thread.is_alive()):
            self.start()
        self._wake_event.set()

    def get_recent_unread(self, limit: int = 5) -> List[MailSummary]:
        """Synchronously fetch latest unread emails if configured, falling back to cache."""
        pw = load_mail_password()
        if not self.host or not self.email_addr or not pw:
            if self.enabled or self.email_addr:
                msg = "No App Password saved. Enter a 16-char App Password in Settings -> Mail Alerts."
                self._emit_error_once(msg)
            return []
        try:
            client = ImapMailClient(self.host, self.port, self.email_addr, pw, self.folder)
            total, _high, msgs = client.fetch_unseen(after_uid=0, limit=limit)
            with self._lock:
                self._recent_cache = msgs
            self.last_check_ok = True
            self._last_error = ""
            self.unread_count_sig.emit(total)
            return list(reversed(msgs))
        except Exception as exc:
            self.last_check_ok = False
            friendly = format_imap_error(exc, self.host)
            self._last_error = friendly
            self.status_sig.emit(False, f"Mail check failed: {friendly}")
            return []

    def search_messages(self, query: str, limit: int = 5) -> List[MailSummary]:
        """Search configured IMAP mailbox synchronously by keyword."""
        pw = load_mail_password()
        if not self.host or not self.email_addr or not pw:
            msg = "Mail password missing. Enter a 16-char App Password in Settings -> Mail Alerts."
            self._emit_error_once(msg)
            return []
        try:
            client = ImapMailClient(self.host, self.port, self.email_addr, pw, self.folder)
            msgs = client.search_messages(query=query, limit=limit)
            self.last_check_ok = True
            self._last_error = ""
            return msgs
        except Exception as exc:
            self.last_check_ok = False
            friendly = format_imap_error(exc, self.host)
            self._last_error = friendly
            self.status_sig.emit(False, f"Mail search failed: {friendly}")
            return []

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set() and self.enabled:
            self._run_single_poll()
            self._wake_event.wait(timeout=float(self.poll_sec))
            self._wake_event.clear()

    def _emit_error_once(self, msg: str) -> None:
        self.last_check_ok = False
        if msg != self._last_error:
            self._last_error = msg
            self.status_sig.emit(False, msg)

    def _run_single_poll(self) -> None:
        pw = load_mail_password()
        if not self.host or not self.email_addr or not pw:
            self._emit_error_once("Mail watcher waiting for credentials (set in Settings or SKYDIVE_MAIL_PASSWORD).")
            return

        client = ImapMailClient(self.host, self.port, self.email_addr, pw, self.folder)
        account_key = f"{self.email_addr}@{self.host}/{self.folder}"
        try:
            if self._last_uid <= 0:
                # Establish baseline on first check without blasting alerts for old unread emails
                total, highest_uid, msgs = client.fetch_unseen(after_uid=0, limit=5)
                self._last_uid = highest_uid
                self._save_last_uid(highest_uid, account_key)
                with self._lock:
                    self._recent_cache = msgs
                self.last_check_ok = True
                self._last_error = ""
                self.unread_count_sig.emit(total)
                self.status_sig.emit(True, f"Mail ready ({total} unread in {self.folder}).")
                return

            total, highest_uid, new_msgs = client.fetch_unseen(after_uid=self._last_uid, limit=5)
            self.unread_count_sig.emit(total)
            if highest_uid > self._last_uid:
                self._last_uid = highest_uid
                self._save_last_uid(highest_uid, account_key)
            if new_msgs:
                with self._lock:
                    self._recent_cache = (self._recent_cache + new_msgs)[-10:]
                self.new_mail_sig.emit(new_msgs)
            self.last_check_ok = True
            self._last_error = ""
            self.status_sig.emit(True, f"Mail synced ({total} unread).")
        except Exception as exc:
            self._emit_error_once(format_imap_error(exc, self.host))

"""Mini-Office: Local Autonomous Virtual Company server powered by Antigravity CLI (agy)."""

from __future__ import annotations

import argparse
import ctypes
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import threading
import time
from urllib.parse import parse_qs, quote, urlparse
import uuid

try:
    from engines import (
        BlackboardStore,
        BudgetTracker,
        HeartbeatScheduler,
        MissionEventLog,
        PostMissionHooks,
        ReflectionStore,
        ShadowGitManager,
        StuckDetector,
        TicketBoardStore,
        WarRoomOrchestrator,
    )
except ImportError:
    from office.engines import (
        BlackboardStore,
        BudgetTracker,
        HeartbeatScheduler,
        MissionEventLog,
        PostMissionHooks,
        ReflectionStore,
        ShadowGitManager,
        StuckDetector,
        TicketBoardStore,
        WarRoomOrchestrator,
    )

OFFICE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = OFFICE_DIR.parent
DATA_PATH = OFFICE_DIR / "data.json"
UI_PATH = OFFICE_DIR / "ui.html"
CHATS_DIR = OFFICE_DIR / "chats"
MISSIONS_DIR = OFFICE_DIR / "missions"
BLACKBOARD_PATH = OFFICE_DIR / "blackboard.json"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
AGY_TIMEOUT_SECONDS = 180
MISSION_TIMEOUT_SECONDS = 10800
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

CHAT_FILES = {
    "media-buyer": "01-media-buyer.json",
    "creative": "02-creative-strategist.json",
    "copywriter": "03-copywriter.json",
    "tracking-cro": "04-tracking-cro.json",
    "account-sales": "05-account-sales.json",
    "meeting-room": "meeting-room.json",
}

CHAT_LABELS = {
    "media-buyer": "كريم · شراء الإعلانات",
    "creative": "سلمى · الإبداع والمونتاج",
    "copywriter": "طارق · الكوبي والسيناريو",
    "tracking-cro": "ياسين · التتبع والـ CRO",
    "account-sales": "نادية · الحسابات والمبيعات",
    "meeting-room": "قاعة الاستراتيجية والحملات",
}

PROFILE_PATHS = {
    "media-buyer": ("كريم (مشتري الإعلانات وتحليل الأداء)", "team/01-media-buyer.md"),
    "creative": ("سلمى (استراتيجية الإبداع والمونتاج الإعلاني)", "team/02-creative-strategist.md"),
    "copywriter": ("طارق (كاتب الإعلانات والسيناريوهات)", "team/03-copywriter.md"),
    "tracking-cro": ("ياسين (التتبع التقني وتحسين التحويل)", "team/04-tracking-cro.md"),
    "account-sales": ("نادية (مديرة الحسابات والمبيعات والاستراتيجية)", "team/05-account-sales.md"),
}

# Full-quality Gemini 4 Neon routing per role/channel
CHANNEL_MODEL_CONFIG = {
    "media-buyer": ("gemini-4-neon-high", "high"),
    "creative": ("gemini-4-neon-medium", "medium"),
    "copywriter": ("gemini-4-neon-medium", "medium"),
    "tracking-cro": ("gemini-4-neon-high", "high"),
    "account-sales": ("gemini-4-neon-high", "high"),
    "meeting-room": ("gemini-4-neon-medium", "medium"),
}

MISSION_MODEL_CONFIG = ("gemini-4-neon-high", "high")

SPEAKER_META = {
    "media-buyer": {
        "sender_id": "01-media-buyer",
        "sender_name": "كريم",
        "sender_role": "شراء الإعلانات والتحليل",
        "color": "#38bdf8",
    },
    "01-media-buyer": {
        "sender_id": "01-media-buyer",
        "sender_name": "كريم",
        "sender_role": "شراء الإعلانات والتحليل",
        "color": "#38bdf8",
    },
    "creative": {
        "sender_id": "02-creative-strategist",
        "sender_name": "سلمى",
        "sender_role": "الإبداع والمونتاج الإعلاني",
        "color": "#f472b6",
    },
    "02-creative-strategist": {
        "sender_id": "02-creative-strategist",
        "sender_name": "سلمى",
        "sender_role": "الإبداع والمونتاج الإعلاني",
        "color": "#f472b6",
    },
    "copywriter": {
        "sender_id": "03-copywriter",
        "sender_name": "طارق",
        "sender_role": "الكتابة الإعلانية والسيناريو",
        "color": "#a78bfa",
    },
    "03-copywriter": {
        "sender_id": "03-copywriter",
        "sender_name": "طارق",
        "sender_role": "الكتابة الإعلانية والسيناريو",
        "color": "#a78bfa",
    },
    "tracking-cro": {
        "sender_id": "04-tracking-cro",
        "sender_name": "ياسين",
        "sender_role": "التتبع التقني والـ CRO",
        "color": "#34d399",
    },
    "04-tracking-cro": {
        "sender_id": "04-tracking-cro",
        "sender_name": "ياسين",
        "sender_role": "التتبع التقني والـ CRO",
        "color": "#34d399",
    },
    "account-sales": {
        "sender_id": "05-account-sales",
        "sender_name": "نادية",
        "sender_role": "الحسابات والمبيعات والاستراتيجية",
        "color": "#fbbf24",
    },
    "05-account-sales": {
        "sender_id": "05-account-sales",
        "sender_name": "نادية",
        "sender_role": "الحسابات والمبيعات والاستراتيجية",
        "color": "#fbbf24",
    },
}

TAG_TO_SPEAKER_ID = {
    "كريم": "01-media-buyer",
    "karim": "01-media-buyer",
    "media-buyer": "01-media-buyer",
    "01-media-buyer": "01-media-buyer",
    "سلمى": "02-creative-strategist",
    "salma": "02-creative-strategist",
    "creative": "02-creative-strategist",
    "02-creative-strategist": "02-creative-strategist",
    "طارق": "03-copywriter",
    "tariq": "03-copywriter",
    "tarek": "03-copywriter",
    "copywriter": "03-copywriter",
    "03-copywriter": "03-copywriter",
    "ياسين": "04-tracking-cro",
    "yassine": "04-tracking-cro",
    "yassin": "04-tracking-cro",
    "tracking-cro": "04-tracking-cro",
    "04-tracking-cro": "04-tracking-cro",
    "نادية": "05-account-sales",
    "nadia": "05-account-sales",
    "account-sales": "05-account-sales",
    "05-account-sales": "05-account-sales",
}

SPEAKER_ID_TO_MEMBER_ID = {
    "01-media-buyer": "media-buyer",
    "02-creative-strategist": "creative",
    "03-copywriter": "copywriter",
    "04-tracking-cro": "tracking-cro",
    "05-account-sales": "account-sales",
    "media-buyer": "media-buyer",
    "creative": "creative",
    "copywriter": "copywriter",
    "tracking-cro": "tracking-cro",
    "account-sales": "account-sales",
}

BLOCKED_FILENAMES = {"config.local.json", ".env", ".env.local"}

_SPEAKER_TAG_RE = re.compile(
    r"(?:\[\[\s*([^\]]+?)\s*\]\]"
    r"|^\s*\[\s*([^\[\]\n]{2,40}?)\s*\](?!\()"
    r"|^\s*\*\*([^\*\n:]{2,40}?)(?:\s*\([^)\n]{2,40}\))?\s*:\*\*"
    r"|^\s*\*\*([^\*\n]{2,40}?)\*\*\s*:)",
    re.MULTILINE,
)


def _resolve_speaker_id(raw_tag: str) -> str | None:
    cleaned = (raw_tag or "").strip()
    if not cleaned:
        return None
    direct = TAG_TO_SPEAKER_ID.get(cleaned.lower()) or TAG_TO_SPEAKER_ID.get(cleaned)
    if direct:
        return direct
    for key, sid in TAG_TO_SPEAKER_ID.items():
        if key in cleaned.lower() or key in cleaned:
            return sid
    return None


def _clean_speaker_text(raw: str) -> str:
    cleaned = (raw or "").strip()
    cleaned = re.sub(r"^[\s:—\-–]+", "", cleaned).strip()
    return cleaned


def build_speaker_message(speaker_id: str, text: str, timestamp: str) -> dict:
    """Create a structured assistant message object for a specific team member."""
    meta = SPEAKER_META.get(speaker_id, SPEAKER_META["05-account-sales"])
    return {
        "id": uuid.uuid4().hex[:10],
        "role": "assistant",
        "sender_id": meta["sender_id"],
        "sender_name": meta["sender_name"],
        "sender_role": meta["sender_role"],
        "color": meta["color"],
        "text": _clean_speaker_text(text),
        "timestamp": timestamp,
    }


def split_meeting_speakers(text: str, timestamp: str) -> list[dict]:
    """Parse [[الاسم]], [الاسم], or **الاسم:** blocks into separate per-employee message objects."""
    raw = (text or "").strip()
    if not raw:
        return []

    valid_matches: list[tuple[re.Match[str], str]] = []
    for m in _SPEAKER_TAG_RE.finditer(raw):
        is_double_bracket = m.group(1) is not None
        raw_tag = next((g for g in m.groups() if g is not None), "").strip()
        sid = _resolve_speaker_id(raw_tag)
        if sid is None and is_double_bracket:
            sid = "05-account-sales"
        if sid is not None:
            valid_matches.append((m, sid))

    if not valid_matches:
        return [build_speaker_message("05-account-sales", raw, timestamp)]

    messages: list[dict] = []
    for idx, (m, speaker_id) in enumerate(valid_matches):
        start = m.end()
        end = valid_matches[idx + 1][0].start() if idx + 1 < len(valid_matches) else len(raw)
        segment = _clean_speaker_text(raw[start:end])
        if segment:
            messages.append(build_speaker_message(speaker_id, segment, timestamp))

    if not messages:
        return [build_speaker_message("05-account-sales", raw, timestamp)]
    return messages


def map_tool_to_activity(tool_name: str, tool_info: dict | None = None) -> tuple[str, str]:
    """Map an agy stream-json tool_name to (activity_key, short_arabic_bubble)."""
    name = (tool_name or "").strip().lower()
    params = (tool_info or {}).get("parameters") if isinstance(tool_info, dict) else {}
    if not isinstance(params, dict):
        params = {}

    path_arg = str(
        params.get("Path")
        or params.get("path")
        or params.get("TargetFile")
        or params.get("AbsolutePath")
        or ""
    ).strip()
    short_file = Path(path_arg).name if path_arg else ""

    if name in ("read_file", "view_file", "list_dir", "read_resource", "list_resources"):
        label = f"يقرأ {short_file}" if short_file else "يقرأ ملفات المشروع..."
        return "reading", label[:34]

    if name in (
        "edit_file",
        "write_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "sed_file",
        "notebook_edit",
    ):
        label = f"يكتب {short_file}" if short_file else "يكتب وثيقة جديدة..."
        return "writing", label[:34]

    if name in ("search_web", "grep_search", "find_by_name", "read_url_content"):
        query = str(params.get("query") or params.get("Query") or "").strip()
        if name == "search_web":
            label = f"يبحث: {query[:18]}" if query else "يبحث في السوق والويب..."
        else:
            label = "يفحص ملفات الشركة..."
        return "searching", label[:34]

    if name in ("run_command", "command_status", "notebook_execution") or name.startswith("browser_"):
        return "running", "ينفذ خطوة تقنية..."

    return "thinking", f"يستخدم {name[:18]}..." if name else "يفكر..."


def find_agy_binary() -> str | None:
    """Locate the official Antigravity CLI binary (`agy`)."""
    on_path = shutil.which("agy")
    if on_path:
        return on_path
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        candidate = Path(local_app) / "agy" / "bin" / "agy.exe"
        if candidate.exists():
            return str(candidate)
    fallback = Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe"
    if fallback.exists():
        return str(fallback)
    return None


def probe_agy_version(agy_bin: str | None) -> str:
    """Return `agy --version` output if executable responds cleanly."""
    if not agy_bin:
        return ""
    try:
        proc = subprocess.run(
            [agy_bin, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            lines = (proc.stdout or proc.stderr or "").strip().splitlines()
            if lines:
                return lines[0].strip()
    except Exception:
        pass
    return ""


def _format_denied_actions_error(parsed: dict) -> str:
    """Build a readable Arabic error when agy returns an empty response with denied_actions/error."""
    denied = parsed.get("denied_actions") or []
    if isinstance(denied, list) and denied:
        names = ", ".join(
            str(item.get("display_name") or item.get("action") or "أداة")
            for item in denied
            if isinstance(item, dict)
        )
        return (
            f"تعذر إكمال الرد لأن الأداة ({names or 'غير مصرح بها'}) رُفضت تلقائياً في وضع التشغيل الصامت. "
            "أعد المحاولة أو اطلب النص مباشرة بدون تنفيذ أوامر."
        )
    err = parsed.get("error")
    if err:
        return f"أعاد Antigravity CLI خطأ: {err}"
    return "أعاد Antigravity CLI رداً فارغاً. حاول إرسال الرسالة مرة أخرى."


def parse_agy_output(stdout: str) -> tuple[bool, str]:
    """Extract the final response string from `agy` JSON or stream-json stdout without leaking raw JSON."""
    raw = (stdout or "").strip()
    if not raw:
        return False, "أعاد Antigravity CLI رداً فارغاً."

    def _parse_dict(obj: object) -> tuple[bool, str] | None:
        if not isinstance(obj, dict):
            return None
        if obj.get("event") == "result" and isinstance(obj.get("result"), dict):
            obj = obj["result"]
        if "response" in obj:
            resp_val = str(obj.get("response") or "").strip()
            if resp_val:
                return True, resp_val
            return False, _format_denied_actions_error(obj)
        for key in ("result", "text", "output", "content", "message"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                return True, val.strip()
        return False, _format_denied_actions_error(obj)

    try:
        parsed = json.loads(raw)
        outcome = _parse_dict(parsed)
        if outcome is not None:
            return outcome
    except Exception:
        pass

    for line in reversed(raw.splitlines()):
        line_s = line.strip()
        if not (line_s.startswith("{") and line_s.endswith("}")):
            continue
        try:
            parsed = json.loads(line_s)
            outcome = _parse_dict(parsed)
            if outcome is not None:
                return outcome
        except Exception:
            continue

    if raw.startswith("{") and ('"conversation_id"' in raw or '"denied_actions"' in raw or '"status"' in raw):
        return False, "تعذر استخراج نص الرد من مخرجات Antigravity CLI."
    return True, raw


def set_windows_keep_awake(enable: bool) -> None:
    """Prevent Windows sleep while a long background mission is running on the calling thread."""
    if os.name != "nt":
        return
    try:
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if enable else ES_CONTINUOUS
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


class EventBus:
    """Zero-dependency thread-safe pub/sub bus for Server-Sent Events (SSE)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue] = []

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event_type: str, payload: dict) -> None:
        msg = {"type": event_type, "data": payload, "ts": time.time()}
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    pass


def run_agy_stream_json(
    agy_bin: str,
    prompt: str,
    cwd: Path,
    model: str = "gemini-4-neon-medium",
    effort: str = "medium",
    resume_id: str | None = None,
    timeout: int = AGY_TIMEOUT_SECONDS,
    on_proc=None,
    is_cancelled=None,
    on_event=None,
) -> dict:
    """Execute `agy -p <prompt> --output-format stream-json` with real-time NDJSON callbacks."""
    cmd = [
        agy_bin,
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--mode=auto",
        "--model",
        model,
        "--effort",
        effort,
    ]
    if resume_id:
        cmd.extend(["--resume", resume_id])

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        return {
            "ok": False,
            "text": f"تعذر تشغيل Antigravity CLI: {exc}",
            "conversation_id": resume_id or "",
            "auth_required": False,
            "cancelled": False,
            "resume_failed": False,
            "usage": {},
        }

    if on_proc:
        on_proc(proc)

    stderr_chunks: list[str] = []

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                stderr_chunks.append(line)
        except Exception:
            pass

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    stderr_thread.start()

    timed_out = False

    def _kill_on_timeout() -> None:
        nonlocal timed_out
        timed_out = True
        try:
            proc.kill()
        except Exception:
            pass

    timer = threading.Timer(timeout, _kill_on_timeout)
    timer.daemon = True
    timer.start()

    conv_id = resume_id or ""
    accumulated_text = ""
    final_result_obj: dict | None = None
    raw_lines: list[str] = []

    try:
        if proc.stdout is not None:
            for raw_line in proc.stdout:
                if is_cancelled and is_cancelled():
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                    break
                line = raw_line.strip()
                if not line:
                    continue
                raw_lines.append(line)
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if not isinstance(ev, dict):
                    continue

                ev_name = ev.get("event", "")
                if ev.get("conversation_id"):
                    conv_id = str(ev["conversation_id"])

                if ev_name == "init":
                    if on_event:
                        on_event("init", {"conversation_id": conv_id, "init": ev.get("init") or {}})

                elif ev_name == "step_update":
                    su = ev.get("step_update") or {}
                    if su.get("conversation_id"):
                        conv_id = str(su["conversation_id"])
                    step_type = su.get("step_type", "")
                    step_state = su.get("state", "")

                    if step_type == "tool":
                        tool_name = str(su.get("tool_name") or (su.get("tool_info") or {}).get("name") or "")
                        tool_info = su.get("tool_info") or {}
                        if on_event:
                            on_event(
                                "tool",
                                {
                                    "state": step_state,
                                    "tool_name": tool_name,
                                    "tool_info": tool_info,
                                    "step_index": su.get("step_index"),
                                },
                            )
                    elif step_type == "agent_response":
                        delta = su.get("text_delta")
                        if isinstance(delta, str) and delta:
                            accumulated_text += delta
                            if on_event:
                                on_event(
                                    "token",
                                    {
                                        "delta": delta,
                                        "full_text": accumulated_text,
                                        "state": step_state,
                                    },
                                )

                elif ev_name == "result":
                    res_obj = ev.get("result") or {}
                    if isinstance(res_obj, dict):
                        final_result_obj = res_obj
                        if res_obj.get("conversation_id"):
                            conv_id = str(res_obj["conversation_id"])
                        if on_event:
                            on_event("result", res_obj)

        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    finally:
        timer.cancel()
        stderr_thread.join(timeout=2)

    stderr_text = "".join(stderr_chunks).strip()

    if is_cancelled and is_cancelled():
        return {
            "ok": False,
            "text": "تم إلغاء المهمة في الخلفية بناءً على طلب المدير التنفيذي.",
            "conversation_id": conv_id,
            "auth_required": False,
            "cancelled": True,
            "resume_failed": False,
            "usage": {},
        }

    if timed_out:
        return {
            "ok": False,
            "text": f"انتهت مهلة تنفيذ Antigravity CLI ({timeout} ثانية).",
            "conversation_id": conv_id,
            "auth_required": False,
            "cancelled": False,
            "resume_failed": False,
            "usage": {},
        }

    combined = f"{'\n'.join(raw_lines)}\n{stderr_text}".lower()
    auth_markers = (
        "not logged in",
        "please login",
        "sign in",
        "authenticate",
        "authentication required",
        "unauthorized",
        "login required",
    )
    if any(marker in combined for marker in auth_markers) and proc.returncode != 0:
        return {
            "ok": False,
            "text": "يلزم تسجيل الدخول أولاً في Antigravity CLI. افتح الطرفية وشغّل `agy` لإتمام تسجيل الدخول بحساب Pro.",
            "conversation_id": conv_id,
            "auth_required": True,
            "cancelled": False,
            "resume_failed": False,
            "usage": {},
        }

    if resume_id and proc.returncode != 0:
        resume_markers = ("conversation", "resume", "not found", "invalid", "session")
        if any(m in combined for m in resume_markers):
            return {
                "ok": False,
                "text": stderr_text[:300] or "تعذر استئناف الجلسة السابقة.",
                "conversation_id": "",
                "auth_required": False,
                "cancelled": False,
                "resume_failed": True,
                "usage": {},
            }

    if final_result_obj is not None:
        resp_text = str(final_result_obj.get("response") or "").strip() or accumulated_text.strip()
        if resp_text:
            return {
                "ok": True,
                "text": resp_text,
                "conversation_id": conv_id,
                "auth_required": False,
                "cancelled": False,
                "resume_failed": False,
                "usage": final_result_obj.get("usage") or {},
            }
        return {
            "ok": False,
            "text": _format_denied_actions_error(final_result_obj),
            "conversation_id": conv_id,
            "auth_required": False,
            "cancelled": False,
            "resume_failed": False,
            "usage": final_result_obj.get("usage") or {},
        }

    if proc.returncode != 0:
        err_detail = (stderr_text or "\n".join(raw_lines) or f"exit code {proc.returncode}").strip()
        return {
            "ok": False,
            "text": f"تعذر إكمال التنفيذ عبر agy (رمز {proc.returncode}): {err_detail[:300]}",
            "conversation_id": conv_id,
            "auth_required": False,
            "cancelled": False,
            "resume_failed": False,
            "usage": {},
        }

    if accumulated_text.strip():
        return {
            "ok": True,
            "text": accumulated_text.strip(),
            "conversation_id": conv_id,
            "auth_required": False,
            "cancelled": False,
            "resume_failed": False,
            "usage": {},
        }

    ok_parse, parsed_text = parse_agy_output("\n".join(raw_lines))
    return {
        "ok": ok_parse,
        "text": parsed_text,
        "conversation_id": conv_id,
        "auth_required": False,
        "cancelled": False,
        "resume_failed": False,
        "usage": {},
    }


class AgentSessionManager:
    """Manages persistent per-employee `agy` sessions (`--conversation`/`--resume`) and live agent states."""

    def __init__(self, event_bus: EventBus, stream_runner=None) -> None:
        self.events = event_bus
        self._stream_runner = stream_runner or run_agy_stream_json
        self._lock = threading.Lock()
        self._channel_locks: dict[str, threading.Lock] = {cid: threading.Lock() for cid in CHAT_FILES}
        self._sessions: dict[str, dict] = {}
        self._agent_states: dict[str, dict] = {
            cid: {
                "busy": False,
                "activity": "idle",
                "status_ar": "جاهز للعمل",
                "tool_name": "",
                "conversation_id": "",
                "model": CHANNEL_MODEL_CONFIG[cid][0],
                "effort": CHANNEL_MODEL_CONFIG[cid][1],
                "updated_at": time.time(),
            }
            for cid in CHAT_FILES
        }

    def load_sessions(self, sessions_map: dict | None) -> None:
        if not isinstance(sessions_map, dict):
            return
        with self._lock:
            for cid in CHAT_FILES:
                saved = sessions_map.get(cid)
                if isinstance(saved, dict) and saved.get("conversation_id"):
                    self._sessions[cid] = dict(saved)
                    self._agent_states[cid]["conversation_id"] = str(saved["conversation_id"])

    def export_sessions(self) -> dict:
        with self._lock:
            return {cid: dict(info) for cid, info in self._sessions.items()}

    def get_conversation_id(self, target: str) -> str:
        with self._lock:
            info = self._sessions.get(target) or {}
            return str(info.get("conversation_id") or "")

    def set_session(self, target: str, conv_id: str, model: str, effort: str, usage: dict | None = None) -> dict:
        with self._lock:
            prev = self._sessions.get(target) or {}
            turns = int(prev.get("turns") or 0) + 1
            entry = {
                "conversation_id": conv_id,
                "model": model,
                "effort": effort,
                "turns": turns,
                "last_used": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            if usage:
                entry["last_usage"] = usage
            self._sessions[target] = entry
            if target in self._agent_states:
                self._agent_states[target]["conversation_id"] = conv_id
                self._agent_states[target]["model"] = model
                self._agent_states[target]["effort"] = effort
            return dict(entry)

    def clear_session(self, target: str) -> None:
        with self._lock:
            self._sessions.pop(target, None)
            if target in self._agent_states:
                self._agent_states[target]["conversation_id"] = ""

    def get_agent_states(self) -> dict[str, dict]:
        with self._lock:
            return {cid: dict(st) for cid, st in self._agent_states.items()}

    def is_channel_busy(self, target: str) -> bool:
        with self._lock:
            return bool((self._agent_states.get(target) or {}).get("busy"))

    def any_busy(self) -> bool:
        with self._lock:
            return any(st.get("busy") for st in self._agent_states.values())

    def busy_targets(self) -> list[str]:
        with self._lock:
            return [cid for cid, st in self._agent_states.items() if st.get("busy")]

    def update_state(
        self,
        target: str,
        *,
        busy: bool | None = None,
        activity: str | None = None,
        status_ar: str | None = None,
        tool_name: str | None = None,
    ) -> dict:
        with self._lock:
            st = self._agent_states.setdefault(
                target,
                {
                    "busy": False,
                    "activity": "idle",
                    "status_ar": "جاهز للعمل",
                    "tool_name": "",
                    "conversation_id": "",
                    "model": CHANNEL_MODEL_CONFIG.get(target, ("gemini-4-neon-medium", "medium"))[0],
                    "effort": CHANNEL_MODEL_CONFIG.get(target, ("gemini-4-neon-medium", "medium"))[1],
                    "updated_at": time.time(),
                },
            )
            if busy is not None:
                st["busy"] = busy
            if activity is not None:
                st["activity"] = activity
            if status_ar is not None:
                st["status_ar"] = status_ar
            if tool_name is not None:
                st["tool_name"] = tool_name
            st["updated_at"] = time.time()
            snapshot = dict(st)

        self.events.publish("agent_state", {"target": target, "state": snapshot})
        return snapshot

    def try_acquire(self, target: str) -> bool:
        lock = self._channel_locks.get(target)
        if lock is None:
            return False
        return lock.acquire(blocking=False)

    def release(self, target: str) -> None:
        lock = self._channel_locks.get(target)
        if lock is not None and lock.locked():
            try:
                lock.release()
            except RuntimeError:
                pass

    def run_turn(
        self,
        *,
        agy_bin: str,
        target: str,
        prompt_builder,
        cwd: Path,
        is_mission: bool = False,
        timeout: int = AGY_TIMEOUT_SECONDS,
        on_proc=None,
        is_cancelled=None,
        stuck_detector: StuckDetector | None = None,
        mission_log: MissionEventLog | None = None,
    ) -> dict:
        """Run one streaming turn on `target`, reusing its persistent conversation if available."""
        model, effort = MISSION_MODEL_CONFIG if is_mission else CHANNEL_MODEL_CONFIG.get(
            target, ("gemini-4-neon-medium", "medium")
        )
        resume_id = self.get_conversation_id(target)
        stream_id = uuid.uuid4().hex[:10]
        active_proc_box = [None]

        def _capture_local_proc(p) -> None:
            active_proc_box[0] = p
            if on_proc:
                on_proc(p)

        affected_agents = (
            ["media-buyer", "creative", "copywriter", "tracking-cro", "account-sales"]
            if target == "meeting-room"
            else [target]
        )

        self.update_state(
            target,
            busy=True,
            activity="thinking",
            status_ar="يفكر في الرد..." if not is_mission else "يعمل على مهمة في الخلفية...",
            tool_name="",
        )
        if target == "meeting-room":
            for mid in affected_agents:
                self.update_state(
                    mid,
                    activity="thinking",
                    status_ar="في قاعة الاجتماعات..." if not is_mission else "يعمل على مهمة...",
                )

        def _handle_stream_event(ev_kind: str, payload: dict) -> None:
            if ev_kind == "init":
                cid = str(payload.get("conversation_id") or "")
                if cid:
                    self.events.publish("session_init", {"target": target, "conversation_id": cid})
                    if mission_log:
                        mission_log.append("session_init", {"target": target, "conversation_id": cid})
            elif ev_kind == "tool":
                t_state = str(payload.get("state") or "")
                t_name = str(payload.get("tool_name") or "")
                t_info = payload.get("tool_info") or {}
                if stuck_detector is not None:
                    stuck_reason = stuck_detector.record_tool(t_name, t_state, t_info)
                    if stuck_reason:
                        if mission_log:
                            mission_log.append("stuck_detected", {"target": target, "reason": stuck_reason})
                        self.events.publish("stuck_detected", {"target": target, "reason": stuck_reason})
                        proc_ref = active_proc_box[0]
                        if proc_ref is not None:
                            try:
                                proc_ref.terminate()
                            except Exception:
                                pass
                if t_state == "ACTIVE":
                    act, bubble = map_tool_to_activity(t_name, t_info)
                    self.update_state(target, activity=act, status_ar=bubble, tool_name=t_name)
                    if target == "meeting-room":
                        mover = "media-buyer" if act == "searching" else ("tracking-cro" if act in ("writing", "running") else "account-sales")
                        self.update_state(mover, activity=act, status_ar=bubble, tool_name=t_name)
                    self.events.publish(
                        "tool_start",
                        {
                            "stream_id": stream_id,
                            "target": target,
                            "tool_name": t_name,
                            "activity": act,
                            "status_ar": bubble,
                        },
                    )
                    if mission_log:
                        mission_log.append("tool_start", {"target": target, "tool_name": t_name, "activity": act, "status_ar": bubble})
                elif t_state == "ERROR":
                    self.update_state(target, activity="error", status_ar="واجه خطأ ويعالجه...", tool_name=t_name)
                    self.events.publish(
                        "tool_end",
                        {"stream_id": stream_id, "target": target, "tool_name": t_name, "error": True},
                    )
                    if mission_log:
                        mission_log.append("tool_end", {"target": target, "tool_name": t_name, "error": True})
                elif t_state == "DONE":
                    self.events.publish(
                        "tool_end",
                        {"stream_id": stream_id, "target": target, "tool_name": t_name, "error": False},
                    )
                    if mission_log:
                        mission_log.append("tool_end", {"target": target, "tool_name": t_name, "error": False})
            elif ev_kind == "token":
                delta = str(payload.get("delta") or "")
                full_text = str(payload.get("full_text") or "")
                self.update_state(target, activity="talking", status_ar="يكتب الرد الآن...", tool_name="")
                self.events.publish(
                    "token",
                    {
                        "stream_id": stream_id,
                        "target": target,
                        "delta": delta,
                        "full_text": full_text,
                    },
                )

        prompt = prompt_builder(is_resume=bool(resume_id))
        res = self._stream_runner(
            agy_bin=agy_bin,
            prompt=prompt,
            cwd=cwd,
            model=model,
            effort=effort,
            resume_id=resume_id or None,
            timeout=timeout,
            on_proc=_capture_local_proc,
            is_cancelled=is_cancelled,
            on_event=_handle_stream_event,
        )

        # Transparent fallback if a stored conversation_id expired or failed to resume
        if res.get("resume_failed") and resume_id:
            self.clear_session(target)
            fresh_prompt = prompt_builder(is_resume=False)
            res = self._stream_runner(
                agy_bin=agy_bin,
                prompt=fresh_prompt,
                cwd=cwd,
                model=model,
                effort=effort,
                resume_id=None,
                timeout=timeout,
                on_proc=_capture_local_proc,
                is_cancelled=is_cancelled,
                on_event=_handle_stream_event,
            )

        if res.get("ok") and res.get("conversation_id"):
            self.set_session(target, str(res["conversation_id"]), model, effort, res.get("usage"))

        res["stream_id"] = stream_id
        res["model"] = model
        res["effort"] = effort
        if stuck_detector is not None and stuck_detector.triggered_reason:
            res["stuck_reason"] = stuck_detector.triggered_reason
        return res


class OfficeStore:
    """Thread-safe local JSON store + persistent Antigravity CLI session & mission runner."""

    def __init__(
        self,
        data_path: Path = DATA_PATH,
        ui_path: Path = UI_PATH,
        chats_dir: Path = CHATS_DIR,
        project_root: Path = PROJECT_ROOT,
        agy_bin_finder=None,
        stream_runner=None,
        agy_version_probe=None,
        keep_awake_fn=None,
    ) -> None:
        self.data_path = Path(data_path)
        self.ui_path = Path(ui_path)
        self.chats_dir = Path(chats_dir)
        self.project_root = Path(project_root)
        self.missions_dir = self.data_path.parent / "missions"
        self.blackboard_path = self.data_path.parent / "blackboard.json"
        self._find_agy = agy_bin_finder or find_agy_binary
        self._probe_version = agy_version_probe or probe_agy_version
        self._keep_awake = keep_awake_fn or set_windows_keep_awake
        self._lock = threading.Lock()

        self.events = EventBus()
        self.sessions = AgentSessionManager(self.events, stream_runner=stream_runner)
        self.shadow = ShadowGitManager(self.project_root)
        self.blackboard = BlackboardStore(self.blackboard_path)
        self.war_room = WarRoomOrchestrator(self.blackboard, self.events)
        self.hooks = PostMissionHooks(self.project_root, self.data_path)
        self.tickets = TicketBoardStore(self.data_path.parent / "tickets.json")
        self.reflections = ReflectionStore(self.data_path.parent / "memos.json")
        self.budgets = BudgetTracker(self.events)
        self.heartbeats = HeartbeatScheduler(self.events, on_beat_fn=self._run_agent_heartbeat)

        self._agy_bin = self._find_agy()
        self._agy_version = self._probe_version(self._agy_bin)
        self._auth_required = False
        self._mission_active = False
        self._mission_cancelled = False
        self._mission_proc = None
        self._mission_target = ""
        self._saved_team_statuses: dict[str, tuple[str, str]] = {}

        self._recover_stale_mission_state()
        self._hydrate_sessions_from_data()
        try:
            if not self.shadow.list_checkpoints(limit=1):
                self.shadow.snapshot("نقطة بداية الجلسة", actor="system", kind="baseline")
        except Exception:
            pass

    def _hydrate_sessions_from_data(self) -> None:
        try:
            if not self.data_path.exists():
                return
            with self._lock:
                data = self._read_data_unlocked()
                self.sessions.load_sessions(data.get("sessions"))
                self.budgets.load(data.get("budgets"))
        except Exception:
            pass

    def _recover_stale_mission_state(self) -> None:
        """Clear stale mission flag if the server restarted mid-mission."""
        try:
            if not self.data_path.exists():
                return
            with self._lock:
                data = self._read_data_unlocked()
                mission = data.get("mission") or {}
                changed = False
                if mission.get("active"):
                    data["mission"] = {
                        "active": False,
                        "id": mission.get("id", ""),
                        "target": mission.get("target", "meeting-room"),
                        "started_at": mission.get("started_at"),
                        "started_epoch": mission.get("started_epoch"),
                        "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "prompt_preview": mission.get("prompt_preview", ""),
                        "status": "interrupted",
                    }
                    changed = True
                for member in data.get("team", []):
                    if member.get("status") == "يعمل على مهمة...":
                        member["status"] = "جاهز للعمل"
                        member["status_color"] = "#22C55E"
                        changed = True
                if changed:
                    self._write_data_unlocked(data)
        except Exception:
            pass

    @staticmethod
    def _atomic_write_json(path: Path, payload: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        tmp_path.replace(path)

    def _read_data_unlocked(self) -> dict:
        with self.data_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        data.setdefault(
            "mission",
            {
                "active": False,
                "id": "",
                "target": "meeting-room",
                "started_at": None,
                "started_epoch": None,
                "prompt_preview": "",
                "status": "idle",
            },
        )
        data.setdefault("sessions", {})
        data["_mtime"] = self.data_path.stat().st_mtime
        return data

    def _write_data_unlocked(self, data: dict) -> dict:
        clean = {k: v for k, v in data.items() if k != "_mtime"}
        self._atomic_write_json(self.data_path, clean)
        return self._read_data_unlocked()

    def _persist_sessions_unlocked(self, data: dict) -> None:
        data["sessions"] = self.sessions.export_sessions()
        data["budgets"] = self.budgets.export()

    def _chat_file(self, chat_id: str) -> Path:
        self.chats_dir.mkdir(parents=True, exist_ok=True)
        return self.chats_dir / CHAT_FILES[chat_id]

    def _read_chat_unlocked(self, chat_id: str) -> list[dict]:
        path = self.chats_dir / CHAT_FILES[chat_id]
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("messages"), list):
                return [m for m in raw["messages"] if isinstance(m, dict)]
        except Exception:
            pass
        return []

    def _get_chats_unlocked(self, target: str = "") -> dict:
        channels: dict[str, list[dict]] = {}
        counts: dict[str, int] = {}
        feed: list[dict] = []
        max_mtime = 0.0

        for chat_id, filename in CHAT_FILES.items():
            path = self.chats_dir / filename
            if path.exists():
                max_mtime = max(max_mtime, path.stat().st_mtime)
            msgs = self._read_chat_unlocked(chat_id)
            channels[chat_id] = msgs
            counts[chat_id] = len(msgs)
            for idx, msg in enumerate(msgs):
                enriched = dict(msg)
                enriched["chat_id"] = chat_id
                enriched["channel_label"] = CHAT_LABELS.get(chat_id, chat_id)
                enriched["_order"] = idx
                feed.append(enriched)

        if target and target in CHAT_FILES:
            feed = [item for item in feed if item.get("chat_id") == target]

        feed.sort(key=lambda item: (str(item.get("timestamp", "")), item.get("_order", 0)))
        for item in feed:
            item.pop("_order", None)

        return {
            "channels": channels,
            "counts": counts,
            "feed": feed,
            "_mtime": max_mtime,
        }

    def get_status(self) -> dict:
        with self._lock:
            if not self._agy_bin:
                self._agy_bin = self._find_agy()
                if self._agy_bin:
                    self._agy_version = self._probe_version(self._agy_bin)

            agy_found = bool(self._agy_bin)
            if not agy_found:
                badge_text = "لم يتم العثور على Antigravity CLI (agy)"
                badge_level = "error"
            elif self._auth_required:
                badge_text = "يلزم تسجيل الدخول في agy (شغّل agy في الطرفية)"
                badge_level = "warn"
            else:
                badge_text = "متصل بـ Antigravity Pro · بث حي SSE + جلسات دائمة"
                badge_level = "ok"

            ui_ver = str(self.ui_path.stat().st_mtime_ns) if self.ui_path.exists() else "0"
            busy_list = self.sessions.busy_targets()
            return {
                "agy_found": agy_found,
                "agy_path": self._agy_bin or "",
                "agy_version": self._agy_version,
                "auth_required": self._auth_required,
                "busy": bool(busy_list) or self._mission_active,
                "busy_targets": busy_list,
                "mission_active": self._mission_active,
                "mission_target": self._mission_target,
                "agent_states": self.sessions.get_agent_states(),
                "sessions": self.sessions.export_sessions(),
                "budgets": self.budgets.export(),
                "heartbeats": self.heartbeats.get_all(),
                "badge_text": badge_text,
                "badge_level": badge_level,
                "ui_version": ui_ver,
            }

    def get_ui_html(self) -> str:
        return self.ui_path.read_text(encoding="utf-8")

    def get_data(self) -> dict:
        with self._lock:
            return self._read_data_unlocked()

    def get_chats(self, target: str = "") -> dict:
        with self._lock:
            return self._get_chats_unlocked(target=target)

    def set_office_mode(self, mode: str) -> dict:
        if mode not in ("desks", "meeting"):
            raise ValueError(f"Invalid office mode: {mode}")
        with self._lock:
            data = self._read_data_unlocked()
            data.setdefault("company", {})["office_mode"] = mode
            updated = self._write_data_unlocked(data)
        self.events.publish("data_updated", {"reason": "office_mode", "mode": mode})
        return updated

    def _resolve_approval_owner_target(self, owner_text: str) -> str:
        low = (owner_text or "").strip().lower()
        if "+" in low or "الفريق" in low or "الجميع" in low:
            first_part = low.split("+")[0].strip()
            for k, sid in TAG_TO_SPEAKER_ID.items():
                if k in first_part:
                    return SPEAKER_ID_TO_MEMBER_ID.get(sid, "meeting-room")
            return "meeting-room"
        for k, sid in TAG_TO_SPEAKER_ID.items():
            if k in low:
                return SPEAKER_ID_TO_MEMBER_ID.get(sid, "account-sales")
        return "account-sales"

    def _append_decision_to_company_memory(
        self,
        title: str,
        status_ar: str,
        owner: str,
        note: str,
        now_ts: str,
    ) -> None:
        mem_path = self.project_root / "memory" / "company-memory.md"
        if not mem_path.exists():
            return
        try:
            content = mem_path.read_text(encoding="utf-8")
            section_header = "## قرارات المدير التنفيذي (مزامنة تلقائية من المكتب)"
            entry = f"- **[{now_ts}] {status_ar}:** {title} *(المسؤول: {owner or 'الفريق'})*"
            if note:
                entry += f" — **ملاحظة المدير التنفيذي:** {note}"
            if section_header in content:
                updated = content.rstrip() + "\n" + entry + "\n"
            else:
                updated = content.rstrip() + f"\n\n{section_header}\n{entry}\n"
            mem_path.write_text(updated, encoding="utf-8")
        except Exception:
            pass

    def decide_approval(self, item_id: str, decision: str, note: str = "") -> dict:
        if decision not in ("approved", "rejected", "revision"):
            raise ValueError(f"Invalid decision: {decision}")
        with self._lock:
            data = self._read_data_unlocked()
            approvals = data.get("approvals", [])
            target = next((item for item in approvals if item.get("id") == item_id), None)
            if target is None:
                raise KeyError(f"Approval item not found: {item_id}")

            now_date = datetime.now().strftime("%Y-%m-%d")
            now_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
            status_map = {
                "approved": "تمت الموافقة",
                "rejected": "مرفوض",
                "revision": "طلب تعديل",
            }
            status_ar = status_map[decision]

            if decision == "revision":
                for item in approvals:
                    if item.get("id") == item_id:
                        item["status_ar"] = "بانتظار التعديل"
                        item["revision_requested"] = True
                        item["ceo_note"] = note
                        item["updated_at"] = now_ts
            else:
                data["approvals"] = [item for item in approvals if item.get("id") != item_id]

            resolved = dict(target)
            resolved["decision"] = decision
            resolved["status_ar"] = status_ar
            resolved["ceo_note"] = note
            resolved["decided_at"] = now_ts
            data.setdefault("approval_history", []).append(resolved)

            decision_text = f"{status_ar}: {target.get('title', item_id)}"
            if note:
                decision_text += f" — ملاحظة المدير التنفيذي: {note}"

            data.setdefault("memory", {}).setdefault("decisions", []).append(
                {
                    "date": now_date,
                    "decision": decision_text,
                    "rationale": target.get("rationale") or target.get("details", ""),
                    "approved_by": "المدير التنفيذي (عبر لوحة المكتب)",
                    "meeting_ref": target.get("meeting_ref", "موافقة مباشرة"),
                }
            )
            data.setdefault("company", {})["last_updated"] = now_date
            updated = self._write_data_unlocked(data)
            self._append_decision_to_company_memory(
                title=str(target.get("title") or item_id),
                status_ar=status_ar,
                owner=str(target.get("owner") or ""),
                note=note,
                now_ts=now_ts,
            )

        owner_target = self._resolve_approval_owner_target(str(target.get("owner") or ""))
        self.events.publish(
            "approval_decided",
            {
                "id": item_id,
                "decision": decision,
                "status_ar": status_ar,
                "owner_target": owner_target,
                "title": target.get("title", item_id),
            },
        )
        self.events.publish("data_updated", {"reason": "approval_decided"})

        # Reactive follow-up: automatically notify the owning employee in the background
        if self._agy_bin:
            followup_prompt = (
                f"قرار جديد من المدير التنفيذي على بند الموافقة:\n"
                f"- البند: {target.get('title', item_id)}\n"
                f"- القرار: {status_ar}\n"
                + (f"- ملاحظة المدير التنفيذي: {note}\n" if note else "")
                + (
                    "أكّد استلام الموافقة باختصار عملي واذكر أول خطوة تنفيذية ستبدأ بها فوراً."
                    if decision == "approved"
                    else (
                        "أكّد استلام طلب التعديل، وضّح كيف ستعدّل المقترح وفق ملاحظة المدير التنفيذي، وحدّث الملفات المعنية إن لزم."
                        if decision == "revision"
                        else "أكّد استلام الرفض باختصار واقترح البديل العملي التالي إن وُجد."
                    )
                )
            )
            t = threading.Thread(
                target=self._run_reactive_approval_followup,
                args=(owner_target, followup_prompt),
                daemon=True,
            )
            t.start()

        return updated

    def _run_reactive_approval_followup(self, target: str, followup_text: str) -> None:
        try:
            self.handle_chat(target, followup_text, record_user_message=False)
        except Exception:
            pass

    def _run_agent_heartbeat(self, agent_id: str) -> str:
        """Execute one bounded autonomous Heartbeat cycle for `agent_id` using atomic ticket checkout."""
        if self.budgets.is_paused(agent_id):
            return "الموظف متوقف مؤقتاً لبلوغ الحد اليومي للميزانية."
        ticket = self.tickets.checkout_next(agent_id)
        if ticket is None:
            return "لا توجد مهام معلقة (todo) لهذا الموظف."
        anc = (self.tickets.read_all().get("goal_ancestry") or {})
        prompt = (
            f"نبضة عمل تلقائية (Heartbeat) على مهمة مجدولة:\n"
            f"- المهمة [{ticket['id']}]: {ticket['title']}\n"
            f"- الأولوية: {ticket.get('priority', 'medium')}\n"
            f"- سلسلة الأهداف: {ticket.get('goal_chain') or anc.get('mission', '')}\n\n"
            "نفّذ خطوة عملية مركّزة وذات قيمة عالية لإنجاز هذه المهمة (حدّث deliverables/ إن لزم)، ثم لخّص ما أنجزته في 3–5 أسطر واضحة."
        )
        status_code, res = self.handle_chat(agent_id, prompt, record_user_message=False)
        if status_code == HTTPStatus.OK and res.get("ok"):
            reply_txt = str((res.get("reply") or {}).get("text") or "تم إنجاز خطوة المهمة.")
            self.tickets.update_status(ticket["id"], "done", result_summary=reply_txt[:450])
            self.events.publish("tickets_updated", {"ticket_id": ticket["id"], "status": "done"})
            return f"أنجز [{ticket['id']}]: {ticket['title']}"
        self.tickets.update_status(ticket["id"], "todo")
        self.events.publish("tickets_updated", {"ticket_id": ticket["id"], "status": "todo"})
        return str(res.get("error") or "تعذر تنفيذ النبضة.")

    def generate_reflection_memo(self) -> tuple[int, dict]:
        """Have Nadia distill recent blackboard, decisions, and tickets into a 'ملخص الأمس' company memo."""
        bb = self.blackboard.recent_context(limit=10)
        tks = self.tickets.read_all().get("tickets") or []
        done_tks = [t for t in tks if t.get("status") == "done"][-6:]
        todo_tks = [t for t in tks if t.get("status") != "done"][:6]
        prompt = (
            "بصفتك نادية (المنسقة والمديرة المالية)، اكتب **ملخص الأمس والتأمل الاستراتيجي** للمدير التنفيذي بأسلوب عربي دافئ وعملي ومختصر:\n"
            "1. أهم ما أُنجز مؤخراً.\n"
            "2. الدروس المستفادة أو المخاطر التي يجب الانتباه لها.\n"
            "3. أهم 3 أولويات واضحة لليوم.\n\n"
            f"=== السبورة المشتركة ===\n{bb}\n\n"
            f"=== المهام المكتملة ===\n" + ("\n".join(f"- {t['title']}: {t.get('result_summary', '')[:120]}" for t in done_tks) or "(لا توجد)") + "\n\n"
            f"=== المهام المفتوحة ===\n" + ("\n".join(f"- [{t['owner']}] {t['title']}" for t in todo_tks) or "(لا توجد)")
        )
        code, res = self.handle_chat("account-sales", prompt, record_user_message=False)
        if code != HTTPStatus.OK or not res.get("ok"):
            return code, res
        memo_text = str((res.get("reply") or {}).get("text") or "").strip()
        memo = self.reflections.add_memo(
            title=f"ملخص الشركة — {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            content=memo_text,
            author="نادية",
        )
        self.events.publish("memo_created", memo)
        return HTTPStatus.OK, {"ok": True, "memo": memo, "memos": self.reflections.read_all()}

    def _maybe_condense_session(self, target: str, last_reply: str) -> None:
        """Auto-condense long persistent sessions (>14 turns) while preserving immutable memos."""
        sess = (self.sessions.export_sessions().get(target) or {})
        turns = int(sess.get("turns") or 0)
        if turns >= 14:
            self.reflections.add_condensation(
                target=target,
                turns_condensed=turns,
                summary=f"تم ضغط جلسة {CHAT_LABELS.get(target, target)} بعد {turns} دورات للحفاظ على السرعة. آخر خلاصة: {last_reply[:400]}",
            )
            self.sessions.clear_session(target)

    def _read_workspace_file(self, rel_path: str) -> str:
        target = self.project_root / rel_path
        if target.exists():
            return target.read_text(encoding="utf-8").strip()
        return ""

    def _build_agy_prompt(
        self,
        target: str,
        user_text: str,
        prior_messages: list[dict] | None = None,
        is_mission: bool = False,
        is_resume: bool = False,
        academy_mode: bool = False,
    ) -> str:
        chat_rel = f"office/chats/{CHAT_FILES[target]}"
        memory_text = self._read_workspace_file("memory/company-memory.md")

        if target == "meeting-room":
            role_instructions = (
                "هذه جلسة جماعية حية في قاعة الاجتماعات (Meeting Room) مع زملاء العمل:\n"
                "- تداول الكلام بشكل طبيعي: لا يتحدث الأعضاء الأربعة في كل رسالة! فقط من له علاقة بالسؤال (1 إلى 2 غالباً، أو 2-3 ردود قصيرة جداً عند التحية الجماعية).\n"
                "- اكتب كل مداخلة في كتلة مستقلة تبدأ بوسم الاسم الدقيق في سطر لوحده:\n"
                "  [[كريم]]\n  (رد كريم)\n\n"
                "  [[سلمى]]\n  (رد سلمى)\n\n"
                "  [[طارق]]\n  (رد طارق)\n\n"
                "  [[ياسين]]\n  (رد ياسين)\n\n"
                "  [[نادية]]\n  (رد نادية)\n"
                "- لا تكرر اسم العضو أو دوره داخل النص بعد الوسم `[[الاسم]]`.\n"
            )
        else:
            member_name, _ = PROFILE_PATHS[target]
            role_instructions = (
                f"هذه محادثة فردية (1-on-1) مباشرة مع {member_name}:\n"
                f"- تقمّص شخصية {member_name} بنسبة 100% والتزم بحدودك الصارمة، وتحدث كزميل عمل حقيقي بدون تكلف.\n"
            )

        mission_note = ""
        if is_mission:
            mission_note = (
                "- هذه **مهمة خلفية طويلة (Background Mission)** لتنفيذ عمل فعلي متكامل ومفصل (أبحاث عميقة، ملفات في `deliverables/`، محاضر في `meetings/`، تحديث `memory/company-memory.md` و `office/data.json` بما في ذلك بنود `approvals` مع `rationale` و `recommendation` عند الحاجة). نفّذ التعديلات المطلوبة باستخدام أدوات الملفات ثم قدّم خلاصة واضحة للمدير التنفيذي.\n"
            )

        academy_note = ""
        if academy_mode:
            academy_note = (
                "- **وضع التدريب العملي مفعّل (Practical Academy Mode):** المدير التنفيذي يتدرّب معك الآن عملياً! اشرح دائماً **لماذا** اخترت كل خطوة أو رقم (مثل ROAS، Break-Even، Hook Rate، CTR، Pixel/CAPI، CRO)، وقدّم مثالاً تطبيقياً أو سؤال اختبار قصيراً في النهاية لتثبيت المهارة بدون تنظير فارغ.\n"
            )

        core_rules = (
            "أنت تتحدث كفريق عمل بشري حقيقي وطبيعي مع المؤسس المنفرد (المدير التنفيذي).\n"
            "Do NOT run Bash/shell commands. Answer directly in clear, practical Arabic in character. "
            "Only use native file edit tools if you need to update `office/data.json`, `deliverables/`, `meetings/`, or `memory/company-memory.md`.\n"
            "قواعد المحادثة الطبيعية (إلزامية):\n"
            "- اللغة: المدير التنفيذي يكتب بالدارجة المغربية بالحروف اللاتينية والأرقام (Arabizi مثل: salam, labas, bghit, 3la qd, 7aqiqi, wach, machi). افهمها فوراً وبطبيعية دون أن تطلب منه أبداً تغيير أسلوب كتابته.\n"
            "- أسلوب الرد: اكتب بحروف عربية واضحة ودافئة وطبيعية (عربية سلسة بلمسة مغربية خفيفة وودودة، بدون لغة شركات جامدة أو رسمية متكلفة).\n"
            "- التناسب (على قد السؤال): في الدردشة العادية والتحيات (مثل 'salam' أو 'salam khoti') رد باختصار ودفء (1–3 جمل قصيرة) بدون قوائم مهام أو خطب. أما في مهام العمل والدراسات والملفات فقدّم عملاً عميقاً ومفصلاً وعالي الجودة.\n"
            + mission_note
            + academy_note
            + role_instructions
            + f"- لا تعدّل ملف `{chat_rel}` لأن الخادم سيحفظ الردود فيه تلقائياً.\n"
            + "- أعد الرد العربي فقط كنص نهائي واضح بدون JSON.\n\n"
        )

        # Resumed persistent thread: compact delta prompt (full persona/charter already in session memory!)
        if is_resume:
            return (
                core_rules
                + f"=== تحديث ذاكرة الشركة الحالي (memory/company-memory.md) ===\n{memory_text}\n\n"
                + f"=== رسالة المدير التنفيذي الحالية ===\n{user_text}"
            )

        charter_text = self._read_workspace_file("company-charter.md")
        if target == "meeting-room":
            team_blocks = "\n\n---\n\n".join(
                f"### {name} ({rel})\n{self._read_workspace_file(rel)}"
                for name, rel in PROFILE_PATHS.values()
            )
        else:
            member_name, profile_rel = PROFILE_PATHS[target]
            team_blocks = f"### {member_name} ({profile_rel})\n{self._read_workspace_file(profile_rel)}"

        history_list = (prior_messages if prior_messages is not None else self._read_chat_unlocked(target))[-8:]
        if history_list:
            history_lines = []
            for msg in history_list:
                speaker = (
                    "المدير التنفيذي"
                    if msg.get("role") == "user"
                    else (msg.get("sender_name") or "الفريق")
                )
                txt = str(msg.get("text", "")).strip()
                if len(txt) > 500:
                    txt = txt[:500] + "..."
                history_lines.append(f"[{msg.get('timestamp', '')}] {speaker}: {txt}")
            history_block = "\n".join(history_lines)
        else:
            history_block = "(لا توجد رسائل سابقة في هذا المسار)"

        return (
            core_rules
            + f"=== ميثاق الشركة (company-charter.md) ===\n{charter_text}\n\n"
            + f"=== ذاكرة الشركة (memory/company-memory.md) ===\n{memory_text}\n\n"
            + f"=== ملفات الفريق المرجعية ===\n{team_blocks}\n\n"
            + f"=== آخر الرسائل في المحادثة ===\n{history_block}\n\n"
            + f"=== رسالة المدير التنفيذي الحالية ===\n{user_text}"
        )

    def _append_system_notice_unlocked(self, target: str, reason: str) -> dict:
        """Append an Arabic system notice to meeting-room.json (and target chat if different)."""
        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
        notice = {
            "id": uuid.uuid4().hex[:10],
            "role": "system",
            "sender_id": "system",
            "sender_name": "إشعار النظام",
            "sender_role": "تنبيه تلقائي",
            "color": "#ef4444",
            "text": reason,
            "timestamp": now_ts,
        }
        channels_to_update = ["meeting-room"]
        if target in CHAT_FILES and target != "meeting-room":
            channels_to_update.append(target)
        for cid in channels_to_update:
            msgs = self._read_chat_unlocked(cid) + [dict(notice)]
            self._atomic_write_json(
                self._chat_file(cid),
                {"chat_id": cid, "messages": msgs},
            )
        return notice

    def _sync_deliverables_unlocked(self, data: dict) -> None:
        """Recursively discover and categorize agency deliverables across subfolders."""
        deliv_dir = self.project_root / "deliverables"
        if not deliv_dir.exists():
            return
        team = data.get("team") or []
        if not team:
            return
        existing_paths = {
            d.get("path")
            for m in team
            for d in (m.get("deliverables") or [])
            if isinstance(d, dict) and d.get("path")
        }
        folder_map = {
            "deliverables/campaigns/": ("media-buyer", "خطة حملة / تحليل"),
            "deliverables/creatives/": ("creative", "إبداع / ستوري بورد"),
            "deliverables/copy/": ("copywriter", "سيناريو / كوبي"),
            "deliverables/landing-pages/": ("tracking-cro", "صفحة هبوط حية"),
            "deliverables/tracking-cro/": ("tracking-cro", "تتبع / CRO"),
            "deliverables/clients/": ("account-sales", "عرض عميل / تقرير"),
            "deliverables/training/": ("account-sales", "مختبر تدريب عملي"),
        }
        for path in sorted(deliv_dir.rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            rel = path.relative_to(self.project_root).as_posix()
            if rel in existing_paths:
                continue
            low = rel.lower()
            owner_id = "account-sales"
            doc_type = "مخرج وكالة"
            matched = False
            for prefix, (oid, dtype) in folder_map.items():
                if low.startswith(prefix):
                    owner_id, doc_type = oid, dtype
                    matched = True
                    break
            if not matched:
                if any(k in low for k in ("campaign", "roas", "ads", "media", "audit")):
                    owner_id, doc_type = "media-buyer", "خطة حملة / تحليل"
                elif any(k in low for k in ("creative", "hook", "ugc", "storyboard", "video")):
                    owner_id, doc_type = "creative", "إبداع / ستوري بورد"
                elif any(k in low for k in ("copy", "script", "angle", "headline")):
                    owner_id, doc_type = "copywriter", "سيناريو / كوبي"
                elif any(k in low for k in ("landing", "pixel", "capi", "gtm", "cro", "funnel")) or low.endswith(".html"):
                    owner_id, doc_type = "tracking-cro", "صفحة هبوط / تتبع"
            target_member = next((m for m in team if m.get("id") == owner_id), team[-1])
            target_member.setdefault("deliverables", []).append(
                {
                    "name": path.name,
                    "path": rel,
                    "type": doc_type,
                }
            )
            existing_paths.add(rel)

    def _reset_target_idle_states(self, target: str, has_new_approval: bool = False) -> None:
        act = "waiting_approval" if has_new_approval else "idle"
        st_ar = "بانتظار موافقتك" if has_new_approval else "جاهز للعمل"
        self.sessions.update_state(target, busy=False, activity=act, status_ar=st_ar, tool_name="")
        if target == "meeting-room":
            for mid in ("media-buyer", "creative", "copywriter", "tracking-cro", "account-sales"):
                if not self.sessions.is_channel_busy(mid):
                    self.sessions.update_state(mid, activity=act, status_ar=st_ar, tool_name="")

    def handle_chat(
        self,
        target: str,
        user_text: str,
        record_user_message: bool = True,
        academy_mode: bool = False,
    ) -> tuple[int, dict]:
        clean_target = (target or "meeting-room").strip()
        if clean_target in ("", "all"):
            clean_target = "meeting-room"
        clean_text = (user_text or "").strip()

        if clean_target not in CHAT_FILES:
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"قناة غير معروفة: {clean_target}"}
        if not clean_text:
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "الرسالة فارغة."}
        if self.budgets.is_paused(clean_target):
            return HTTPStatus.TOO_MANY_REQUESTS, {
                "ok": False,
                "error": f"تم إيقاف ({CHAT_LABELS.get(clean_target, clean_target)}) مؤقتاً لبلوغ حد الميزانية اليومي. أعد ضبط الحد من شريط الميزانية للمتابعة.",
            }

        with self._lock:
            if not self._agy_bin:
                self._agy_bin = self._find_agy()
            if not self._agy_bin:
                return HTTPStatus.SERVICE_UNAVAILABLE, {
                    "ok": False,
                    "error": "لم يتم العثور على Antigravity CLI (agy). ثبّته أو تأكد من وجوده في PATH.",
                }
            agy_bin = self._agy_bin
            approvals_before = len(self._read_data_unlocked().get("approvals") or [])

        # Per-channel lock instead of global lock! Other employees can run concurrently.
        if not self.sessions.try_acquire(clean_target):
            return HTTPStatus.CONFLICT, {
                "ok": False,
                "error": f"القناة ({CHAT_LABELS.get(clean_target, clean_target)}) مشغولة حالياً بطلب آخر. يمكنك التحدث مع موظف آخر بالتوازي.",
            }

        try:
            with self._lock:
                prior_msgs = self._read_chat_unlocked(clean_target)
                if record_user_message:
                    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
                    user_msg = {
                        "id": uuid.uuid4().hex[:10],
                        "role": "user",
                        "text": clean_text,
                        "timestamp": now_ts,
                    }
                    msgs = prior_msgs + [user_msg]
                    self._atomic_write_json(
                        self._chat_file(clean_target),
                        {"chat_id": clean_target, "messages": msgs},
                    )

            if record_user_message:
                self.events.publish("chats_updated", {"target": clean_target})

            # Shadow Git checkpoint before every mutating turn
            try:
                cp = self.shadow.snapshot(f"قبل رسالة: {clean_text[:48]}", actor=clean_target, kind="auto")
                if cp:
                    self.events.publish("checkpoint_created", cp)
            except Exception:
                pass

            if clean_target == "meeting-room":
                # Real Parallel War Room (1-N parallel agy employees + Blackboard + Creator-Critic)
                def _run_parallel_member(member_id: str, member_msg: str, extra_ctx: str) -> dict:
                    def _pb(is_resume: bool) -> str:
                        base = self._build_agy_prompt(
                            member_id,
                            member_msg,
                            prior_messages=prior_msgs,
                            is_mission=False,
                            is_resume=is_resume,
                            academy_mode=academy_mode,
                        )
                        return f"{extra_ctx}\n\n{base}"

                    r = self.sessions.run_turn(
                        agy_bin=agy_bin,
                        target=member_id,
                        prompt_builder=_pb,
                        cwd=self.project_root,
                        is_mission=False,
                        timeout=AGY_TIMEOUT_SECONDS,
                    )
                    if r.get("usage"):
                        self.budgets.record_usage(member_id, r.get("usage"))
                    if r.get("ok") and r.get("text"):
                        self._maybe_condense_session(member_id, str(r["text"]))
                    self.sessions.update_state(member_id, busy=False, activity="idle", status_ar="جاهز للعمل", tool_name="")
                    if r.get("ok") and r.get("text"):
                        r["text"] = _SPEAKER_TAG_RE.sub("", str(r["text"]), count=1).strip() or str(r["text"])
                    return r

                bot_messages = self.war_room.execute_parallel_meeting(
                    user_text=clean_text,
                    is_mission=False,
                    run_member_fn=_run_parallel_member,
                    speaker_meta=SPEAKER_META,
                )
                ok = bool(bot_messages)
                reply_or_err = "" if ok else "تعذر الحصول على رد من الفريق في قاعة الاجتماعات."
                auth_req = False
                stream_id = uuid.uuid4().hex[:10]
            else:
                def _prompt_builder(is_resume: bool) -> str:
                    return self._build_agy_prompt(
                        clean_target,
                        clean_text,
                        prior_messages=prior_msgs,
                        is_mission=False,
                        is_resume=is_resume,
                        academy_mode=academy_mode,
                    )

                res = self.sessions.run_turn(
                    agy_bin=agy_bin,
                    target=clean_target,
                    prompt_builder=_prompt_builder,
                    cwd=self.project_root,
                    is_mission=False,
                    timeout=AGY_TIMEOUT_SECONDS,
                )

                ok = bool(res.get("ok"))
                reply_or_err = str(res.get("text") or "")
                auth_req = bool(res.get("auth_required"))
                stream_id = str(res.get("stream_id") or "")
                if res.get("usage"):
                    self.budgets.record_usage(clean_target, res.get("usage"))
                if ok:
                    self._maybe_condense_session(clean_target, reply_or_err)
                    reply_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
                    clean_one = _SPEAKER_TAG_RE.sub("", reply_or_err, count=1).strip()
                    bot_messages = [build_speaker_message(clean_target, clean_one or reply_or_err, reply_ts)]
                else:
                    bot_messages = []

            with self._lock:
                if auth_req:
                    self._auth_required = True
                elif ok:
                    self._auth_required = False

            if not ok:
                with self._lock:
                    self._append_system_notice_unlocked(clean_target, reply_or_err)
                    chats_payload = self._get_chats_unlocked()
                self._reset_target_idle_states(clean_target, has_new_approval=False)
                self.events.publish("chats_updated", {"target": clean_target})
                return HTTPStatus.BAD_GATEWAY, {
                    "ok": False,
                    "error": reply_or_err,
                    "auth_required": auth_req,
                    "chats": chats_payload,
                    "status": self.get_status(),
                }

            with self._lock:
                latest = self._read_chat_unlocked(clean_target)
                last_text = latest[-1].get("text", "").strip() if latest else ""
                if not (
                    latest
                    and latest[-1].get("role") == "assistant"
                    and bot_messages
                    and last_text == bot_messages[-1].get("text", "").strip()
                ):
                    latest = latest + bot_messages
                    self._atomic_write_json(
                        self._chat_file(clean_target),
                        {"chat_id": clean_target, "messages": latest},
                    )
                data = self._read_data_unlocked()
                self._sync_deliverables_unlocked(data)
                self._persist_sessions_unlocked(data)
                data_payload = self._write_data_unlocked(data)
                chats_payload = self._get_chats_unlocked()
                approvals_after = len(data_payload.get("approvals") or [])

            has_new_approval = approvals_after > approvals_before
            self._reset_target_idle_states(clean_target, has_new_approval=has_new_approval)
            self.events.publish(
                "message_done",
                {
                    "stream_id": stream_id,
                    "target": clean_target,
                    "replies": bot_messages,
                    "has_new_approval": has_new_approval,
                },
            )
            self.events.publish("data_updated", {"reason": "chat_done", "target": clean_target})

            return HTTPStatus.OK, {
                "ok": True,
                "target": clean_target,
                "reply": bot_messages[-1],
                "replies": bot_messages,
                "chats": chats_payload,
                "data": data_payload,
                "status": self.get_status(),
            }
        finally:
            self.sessions.release(clean_target)

    def start_mission(self, target: str, user_text: str) -> tuple[int, dict]:
        clean_target = (target or "meeting-room").strip()
        if clean_target in ("", "all"):
            clean_target = "meeting-room"
        clean_text = (user_text or "").strip()

        if clean_target not in CHAT_FILES:
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"قناة غير معروفة: {clean_target}"}
        if not clean_text:
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "نص المهمة فارغ."}

        with self._lock:
            if not self._agy_bin:
                self._agy_bin = self._find_agy()
            if not self._agy_bin:
                return HTTPStatus.SERVICE_UNAVAILABLE, {
                    "ok": False,
                    "error": "لم يتم العثور على Antigravity CLI (agy). ثبّته أو تأكد من وجوده في PATH.",
                }
            if self._mission_active:
                return HTTPStatus.CONFLICT, {
                    "ok": False,
                    "error": "توجد مهمة خلفية قيد التنفيذ حالياً. انتظر انتهاءها أو اضغط إلغاء المهمة.",
                }

        if not self.sessions.try_acquire(clean_target):
            return HTTPStatus.CONFLICT, {
                "ok": False,
                "error": f"القناة ({CHAT_LABELS.get(clean_target, clean_target)}) مشغولة حالياً.",
            }

        with self._lock:
            prior_msgs = self._read_chat_unlocked(clean_target)
            now_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
            now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            mission_id = uuid.uuid4().hex[:10]
            user_msg = {
                "id": mission_id,
                "role": "user",
                "text": clean_text,
                "timestamp": now_ts,
            }
            msgs = prior_msgs + [user_msg]
            self._atomic_write_json(
                self._chat_file(clean_target),
                {"chat_id": clean_target, "messages": msgs},
            )

            data = self._read_data_unlocked()
            approvals_before = len(data.get("approvals") or [])
            self._saved_team_statuses = {}
            for member in data.get("team", []):
                mid = member.get("id", "")
                if clean_target == "meeting-room" or mid == clean_target:
                    self._saved_team_statuses[mid] = (
                        member.get("status", "جاهز للعمل"),
                        member.get("status_color", "#22C55E"),
                    )
                    member["status"] = "يعمل على مهمة..."
                    member["status_color"] = "#F59E0B"

            mission_obj = {
                "active": True,
                "id": mission_id,
                "target": clean_target,
                "started_at": now_iso,
                "started_epoch": time.time(),
                "prompt_preview": clean_text[:120] + ("..." if len(clean_text) > 120 else ""),
                "status": "running",
            }
            data["mission"] = mission_obj
            updated_data = self._write_data_unlocked(data)

            agy_bin = self._agy_bin
            self._mission_active = True
            self._mission_cancelled = False
            self._mission_proc = None
            self._mission_target = clean_target
            chats_payload = self._get_chats_unlocked()

        self.events.publish("data_updated", {"reason": "mission_started", "mission": mission_obj})
        self.events.publish("chats_updated", {"target": clean_target})

        worker = threading.Thread(
            target=self._run_mission_worker,
            args=(mission_id, clean_target, agy_bin, clean_text, prior_msgs, approvals_before),
            daemon=True,
        )
        worker.start()

        return HTTPStatus.ACCEPTED, {
            "ok": True,
            "mission": mission_obj,
            "data": updated_data,
            "chats": chats_payload,
            "status": self.get_status(),
        }

    def _run_mission_worker(
        self,
        mission_id: str,
        target: str,
        agy_bin: str,
        user_text: str,
        prior_msgs: list[dict],
        approvals_before: int,
    ) -> None:
        self._keep_awake(True)
        ok = False
        reply_or_err = ""
        auth_req = False
        cancelled = False
        has_new_approval = False
        verified = False
        bot_messages: list[dict] = []

        mission_log = MissionEventLog(self.missions_dir, mission_id)
        detector = StuckDetector()
        mission_log.append(
            "mission_started",
            {
                "mission_id": mission_id,
                "target": target,
                "prompt_preview": user_text[:120],
            },
        )

        # Pre-mission Shadow Git checkpoint
        try:
            pre_cp = self.shadow.snapshot(f"قبل مهمة: {user_text[:48]}", actor=target, kind="mission")
            if pre_cp:
                mission_log.append("checkpoint_created", pre_cp)
                self.events.publish("checkpoint_created", pre_cp)
        except Exception:
            pass

        def _capture_proc(proc) -> None:
            with self._lock:
                self._mission_proc = proc

        def _is_cancelled() -> bool:
            with self._lock:
                return self._mission_cancelled

        try:
            if target == "meeting-room":
                def _run_mission_member(member_id: str, member_msg: str, extra_ctx: str) -> dict:
                    member_detector = StuckDetector()
                    def _pb(is_resume: bool) -> str:
                        base = self._build_agy_prompt(
                            member_id,
                            member_msg,
                            prior_messages=prior_msgs,
                            is_mission=True,
                            is_resume=is_resume,
                        )
                        return f"{extra_ctx}\n\n{base}"

                    r = self.sessions.run_turn(
                        agy_bin=agy_bin,
                        target=member_id,
                        prompt_builder=_pb,
                        cwd=self.project_root,
                        is_mission=True,
                        timeout=MISSION_TIMEOUT_SECONDS,
                        on_proc=_capture_proc,
                        is_cancelled=_is_cancelled,
                        stuck_detector=member_detector,
                        mission_log=mission_log,
                    )
                    self.sessions.update_state(member_id, busy=False, activity="idle", status_ar="جاهز للعمل", tool_name="")
                    if r.get("ok") and r.get("text"):
                        r["text"] = _SPEAKER_TAG_RE.sub("", str(r["text"]), count=1).strip() or str(r["text"])
                    return r

                bot_messages = self.war_room.execute_parallel_meeting(
                    user_text=user_text,
                    is_mission=True,
                    run_member_fn=_run_mission_member,
                    speaker_meta=SPEAKER_META,
                    on_log=mission_log.append,
                )
                ok = bool(bot_messages)
                reply_or_err = "\n\n".join(m.get("text", "") for m in bot_messages) if ok else "تعذر إكمال المهمة الجماعية."
            else:
                def _prompt_builder(is_resume: bool, override_text: str | None = None) -> str:
                    return self._build_agy_prompt(
                        target,
                        override_text or user_text,
                        prior_messages=prior_msgs,
                        is_mission=True,
                        is_resume=is_resume,
                    )

                res = self.sessions.run_turn(
                    agy_bin=agy_bin,
                    target=target,
                    prompt_builder=lambda is_resume: _prompt_builder(is_resume),
                    cwd=self.project_root,
                    is_mission=True,
                    timeout=MISSION_TIMEOUT_SECONDS,
                    on_proc=_capture_proc,
                    is_cancelled=_is_cancelled,
                    stuck_detector=detector,
                    mission_log=mission_log,
                )

                # Self-healing nudge if StuckDetector tripped
                if res.get("stuck_reason") and not _is_cancelled():
                    stuck_reason = str(res["stuck_reason"])
                    mission_log.append("stuck_nudge", {"target": target, "reason": stuck_reason})
                    detector.reset()
                    nudge_text = (
                        f"تنبيه تلقائي من مراقب النظام: تم اكتشاف تعثر ({stuck_reason}). "
                        f"غيّر أسلوبك فوراً وتجنب تكرار نفس الأداة، وقدّم أفضل نتيجة عملية للطلب الأصلي:\n{user_text}"
                    )
                    res = self.sessions.run_turn(
                        agy_bin=agy_bin,
                        target=target,
                        prompt_builder=lambda is_resume: _prompt_builder(is_resume, override_text=nudge_text),
                        cwd=self.project_root,
                        is_mission=True,
                        timeout=MISSION_TIMEOUT_SECONDS,
                        on_proc=_capture_proc,
                        is_cancelled=_is_cancelled,
                        stuck_detector=detector,
                        mission_log=mission_log,
                    )

                ok = bool(res.get("ok"))
                reply_or_err = str(res.get("text") or "")
                auth_req = bool(res.get("auth_required"))
                cancelled = bool(res.get("cancelled"))
                if ok:
                    reply_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
                    clean_one = _SPEAKER_TAG_RE.sub("", reply_or_err, count=1).strip()
                    bot_messages = [build_speaker_message(target, clean_one or reply_or_err, reply_ts)]

            # Post-mission verification hooks (+ 1 automatic self-heal retry if failed)
            if ok and not _is_cancelled():
                post_cp = self.shadow.snapshot(f"بعد مهمة: {user_text[:48]}", actor=target, kind="post-mission")
                changed_files = (post_cp or {}).get("changed_files") or []
                verified, hook_failures = self.hooks.verify(reply_or_err, changed_files=changed_files)
                mission_log.append("hook_check", {"verified": verified, "failures": hook_failures})

                if not verified and target != "meeting-room":
                    mission_log.append("hook_retry", {"failures": hook_failures})
                    fix_prompt = (
                        "فشل التحقق التلقائي بعد المهمة للأسباب التالية:\n- "
                        + "\n- ".join(hook_failures)
                        + "\nأصلح هذه المشاكل فوراً وقدّم الخلاصة النهائية."
                    )
                    retry_res = self.sessions.run_turn(
                        agy_bin=agy_bin,
                        target=target,
                        prompt_builder=lambda is_resume: self._build_agy_prompt(
                            target, fix_prompt, prior_messages=prior_msgs, is_mission=True, is_resume=is_resume
                        ),
                        cwd=self.project_root,
                        is_mission=True,
                        timeout=MISSION_TIMEOUT_SECONDS,
                        on_proc=_capture_proc,
                        is_cancelled=_is_cancelled,
                        mission_log=mission_log,
                    )
                    if retry_res.get("ok") and retry_res.get("text"):
                        reply_or_err = str(retry_res["text"])
                        reply_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
                        bot_messages = [build_speaker_message(target, reply_or_err, reply_ts)]
                        verified, hook_failures = self.hooks.verify(reply_or_err, changed_files=changed_files)
                        mission_log.append("hook_check_retry", {"verified": verified, "failures": hook_failures})

            with self._lock:
                if ok and not self._mission_cancelled and bot_messages:
                    latest = self._read_chat_unlocked(target) + bot_messages
                    self._atomic_write_json(
                        self._chat_file(target),
                        {"chat_id": target, "messages": latest},
                    )
                    self._auth_required = False
                else:
                    if auth_req:
                        self._auth_required = True
                    notice_text = reply_or_err or (
                        "تم إلغاء المهمة في الخلفية بناءً على طلب المدير التنفيذي."
                        if (cancelled or self._mission_cancelled)
                        else "تعذر إكمال المهمة في الخلفية لسبب غير متوقع."
                    )
                    self._append_system_notice_unlocked(target, notice_text)
        except Exception as exc:
            mission_log.append("mission_error", {"error": str(exc)})
            with self._lock:
                self._append_system_notice_unlocked(target, f"فشل تنفيذ المهمة في الخلفية: {exc}")
        finally:
            self._keep_awake(False)
            final_status = (
                "cancelled"
                if (cancelled or self._mission_cancelled)
                else ("completed" if ok else "failed")
            )
            mission_log.append(
                "mission_finished",
                {"status": final_status, "ok": ok, "verified": verified},
            )
            with self._lock:
                try:
                    data = self._read_data_unlocked()
                    self._sync_deliverables_unlocked(data)
                    self._persist_sessions_unlocked(data)
                    for member in data.get("team", []):
                        mid = member.get("id", "")
                        if member.get("status") == "يعمل على مهمة...":
                            prev_status, prev_color = self._saved_team_statuses.get(
                                mid, ("جاهز للعمل", "#22C55E")
                            )
                            member["status"] = prev_status
                            member["status_color"] = prev_color

                    cur_mission = dict(data.get("mission") or {})
                    cur_mission["active"] = False
                    cur_mission["status"] = final_status
                    cur_mission["verified"] = verified
                    cur_mission["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    data["mission"] = cur_mission
                    data.setdefault("company", {})["last_updated"] = datetime.now().strftime("%Y-%m-%d")
                    updated_data = self._write_data_unlocked(data)
                    has_new_approval = len(updated_data.get("approvals") or []) > approvals_before
                except Exception:
                    pass
                self._mission_active = False
                self._mission_cancelled = False
                self._mission_proc = None
                self._mission_target = ""
                self._saved_team_statuses = {}

            self._reset_target_idle_states(target, has_new_approval=has_new_approval)
            self.sessions.release(target)
            self.events.publish("chats_updated", {"target": target})
            self.events.publish("data_updated", {"reason": "mission_finished", "ok": ok, "verified": verified})

    def cancel_mission(self) -> tuple[int, dict]:
        with self._lock:
            if not self._mission_active:
                return HTTPStatus.OK, {"ok": True, "already_idle": True, "data": self._read_data_unlocked()}
            self._mission_cancelled = True
            proc = self._mission_proc

        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        with self._lock:
            data = self._read_data_unlocked()
        self.events.publish("data_updated", {"reason": "mission_cancelling"})
        return HTTPStatus.OK, {"ok": True, "cancelling": True, "data": data, "status": self.get_status()}

    def get_deliverables_catalog(self) -> dict:
        """Return a categorized list of all agency deliverables across subfolders for the RTL Explorer."""
        categories = [
            ("campaigns", "deliverables/campaigns", "📈 خطط الحملات وتحليل الأداء (كريم)"),
            ("creatives", "deliverables/creatives", "🎬 الإبداعات والستوري بورد وUGC (سلمى)"),
            ("copy", "deliverables/copy", "✍️ السكريبتات والكتابة الإعلانية (طارق)"),
            ("landing-pages", "deliverables/landing-pages", "🌐 صفحات الهبوط الحية (ياسين)"),
            ("tracking-cro", "deliverables/tracking-cro", "🎯 التتبع التقني Pixel/CAPI وCRO (ياسين)"),
            ("clients", "deliverables/clients", "💼 عروض العملاء والباقات والتقارير (نادية)"),
            ("training", "deliverables/training", "🎓 مختبر التدريب العملي (الأكاديمية)"),
        ]
        groups: list[dict] = []
        total_files = 0
        for cid, rel_dir, label in categories:
            dir_path = self.project_root / rel_dir
            files: list[dict] = []
            if dir_path.exists():
                for f in sorted(dir_path.rglob("*"), key=lambda p: p.stat().st_mtime, reverse=True):
                    if not f.is_file() or f.name.startswith("."):
                        continue
                    rel = f.relative_to(self.project_root).as_posix()
                    ext = f.suffix.lower()
                    kind = "html" if ext in (".html", ".htm") else ("markdown" if ext == ".md" else ("image" if ext in (".png", ".jpg", ".jpeg", ".webp", ".svg") else "text"))
                    files.append(
                        {
                            "name": f.name,
                            "path": rel,
                            "ext": ext,
                            "kind": kind,
                            "size": f.stat().st_size,
                            "updated_at": datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
                        }
                    )
                    total_files += 1
            groups.append({"id": cid, "dir": rel_dir, "label": label, "files": files})

        with self._lock:
            try:
                data = self._read_data_unlocked()
                self._sync_deliverables_unlocked(data)
                self._write_data_unlocked(data)
            except Exception:
                pass
        return {"ok": True, "total": total_files, "groups": groups}

    def _safe_resolve_file(self, rel_path: str) -> tuple[Path | None, str]:
        clean = (rel_path or "").strip()
        if not clean:
            return None, "مسار الملف فارغ"
        target = (self.project_root / clean).resolve()
        root = self.project_root.resolve()
        if not target.is_relative_to(root):
            return None, "مسار غير مسموح به"
        if target.name.lower() in BLOCKED_FILENAMES:
            return None, "لا يمكن عرض هذا الملف لأسباب أمنية"
        if not target.exists() or not target.is_file():
            return None, f"الملف غير موجود: {clean}"
        return target, ""

    def get_file_content(self, rel_path: str) -> tuple[int, dict]:
        target, err = self._safe_resolve_file(rel_path)
        if target is None:
            status = HTTPStatus.NOT_FOUND if "غير موجود" in err else HTTPStatus.BAD_REQUEST
            return status, {"ok": False, "error": err}

        rel = target.relative_to(self.project_root.resolve()).as_posix()
        ext = target.suffix.lower()
        size = target.stat().st_size

        if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"):
            return HTTPStatus.OK, {
                "ok": True,
                "path": rel,
                "name": target.name,
                "ext": ext,
                "kind": "image",
                "size": size,
                "url": f"/api/file-raw?path={quote(rel)}",
            }

        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            return HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)}

        kind = "markdown" if ext == ".md" else ("html" if ext in (".html", ".htm") else "text")
        return HTTPStatus.OK, {
            "ok": True,
            "path": rel,
            "name": target.name,
            "ext": ext,
            "kind": kind,
            "size": size,
            "content": text,
        }

    def get_file_raw(self, rel_path: str) -> tuple[int, bytes, str]:
        target, err = self._safe_resolve_file(rel_path)
        if target is None:
            status = HTTPStatus.NOT_FOUND if "غير موجود" in err else HTTPStatus.BAD_REQUEST
            return status, err.encode("utf-8"), "text/plain; charset=utf-8"
        mime, _ = mimetypes.guess_type(str(target))
        return HTTPStatus.OK, target.read_bytes(), mime or "application/octet-stream"

    def open_file(self, rel_path: str) -> tuple[int, dict]:
        target, err = self._safe_resolve_file(rel_path)
        if target is None:
            status = HTTPStatus.NOT_FOUND if "غير موجود" in err else HTTPStatus.BAD_REQUEST
            return status, {"ok": False, "error": err}
        try:
            os.startfile(str(target))
            return HTTPStatus.OK, {"ok": True, "path": rel_path}
        except Exception as exc:
            return HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)}


def make_handler(store: OfficeStore) -> type[BaseHTTPRequestHandler]:
    """Build an HTTP request handler bound to an OfficeStore instance."""

    class MiniOfficeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:
            return

        def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, body, "application/json; charset=utf-8")

        def _read_json_body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("JSON body must be an object")
            return parsed

        def _handle_sse(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            q = store.events.subscribe()
            try:
                hello = json.dumps(store.get_status(), ensure_ascii=False)
                self.wfile.write(f"event: connected\ndata: {hello}\n\n".encode("utf-8"))
                self.wfile.flush()

                while True:
                    try:
                        msg = q.get(timeout=15.0)
                        ev_type = msg.get("type", "message")
                        data_str = json.dumps(msg.get("data", {}), ensure_ascii=False)
                        chunk = f"event: {ev_type}\ndata: {data_str}\n\n".encode("utf-8")
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                store.events.unsubscribe(q)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            route = parsed.path

            if route in ("/", "/ui.html"):
                try:
                    html_bytes = store.get_ui_html().encode("utf-8")
                    self._send_bytes(HTTPStatus.OK, html_bytes, "text/html; charset=utf-8")
                except FileNotFoundError:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "ui.html not found"})
                return

            if route == "/api/events":
                self._handle_sse()
                return

            if route == "/api/status":
                self._send_json(HTTPStatus.OK, store.get_status())
                return

            if route == "/api/data":
                try:
                    self._send_json(HTTPStatus.OK, store.get_data())
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                return

            if route == "/api/chats":
                qs = parse_qs(parsed.query)
                target = (qs.get("target") or [""])[0]
                try:
                    self._send_json(HTTPStatus.OK, store.get_chats(target=target))
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                return

            if route == "/api/deliverables":
                self._send_json(HTTPStatus.OK, store.get_deliverables_catalog())
                return

            if route == "/api/file-content":
                qs = parse_qs(parsed.query)
                rel_path = (qs.get("path") or [""])[0]
                status, payload = store.get_file_content(rel_path)
                self._send_json(status, payload)
                return

            if route == "/api/file-raw":
                qs = parse_qs(parsed.query)
                rel_path = (qs.get("path") or [""])[0]
                status, body, mime = store.get_file_raw(rel_path)
                self._send_bytes(status, body, mime)
                return

            if route == "/api/checkpoints":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "backend": store.shadow.backend,
                        "checkpoints": store.shadow.list_checkpoints(limit=25),
                    },
                )
                return

            if route == "/api/checkpoints/diff":
                qs = parse_qs(parsed.query)
                cid = (qs.get("id") or [""])[0]
                res = store.shadow.get_diff(cid)
                self._send_json(HTTPStatus.OK if res.get("ok") else HTTPStatus.NOT_FOUND, res)
                return

            if route == "/api/blackboard":
                self._send_json(HTTPStatus.OK, {"ok": True, **store.blackboard.read_all()})
                return

            if route == "/api/missions":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "missions": MissionEventLog.list_missions(store.missions_dir, limit=20)},
                )
                return

            if route == "/api/missions/events":
                qs = parse_qs(parsed.query)
                mid = (qs.get("id") or [""])[0]
                events = MissionEventLog.read_events(store.missions_dir, mid, limit=300)
                self._send_json(HTTPStatus.OK, {"ok": True, "mission_id": mid, "events": events})
                return

            if route == "/api/tickets":
                self._send_json(HTTPStatus.OK, {"ok": True, **store.tickets.read_all()})
                return

            if route == "/api/heartbeats":
                self._send_json(HTTPStatus.OK, {"ok": True, "heartbeats": store.heartbeats.get_all()})
                return

            if route == "/api/memos":
                self._send_json(HTTPStatus.OK, {"ok": True, **store.reflections.read_all()})
                return

            if route == "/api/budgets":
                self._send_json(HTTPStatus.OK, {"ok": True, "budgets": store.budgets.export()})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown route: {route}"})

        def do_POST(self) -> None:
            route = urlparse(self.path).path
            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Invalid JSON: {exc}"})
                return

            if route == "/api/chat":
                status, res = store.handle_chat(
                    str(body.get("target", "meeting-room")),
                    str(body.get("message", "")),
                    academy_mode=bool(body.get("academy_mode", False)),
                )
                self._send_json(status, res)
                return

            if route == "/api/mission":
                status, res = store.start_mission(
                    str(body.get("target", "meeting-room")),
                    str(body.get("message", "")),
                )
                self._send_json(status, res)
                return

            if route == "/api/mission/cancel":
                status, res = store.cancel_mission()
                self._send_json(status, res)
                return

            if route == "/api/mode":
                try:
                    updated = store.set_office_mode(str(body.get("mode", "")))
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": updated})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            if route == "/api/approval":
                try:
                    updated = store.decide_approval(
                        str(body.get("id", "")),
                        str(body.get("decision", "")),
                        str(body.get("note", "")),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": updated})
                except KeyError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            if route == "/api/open-file":
                status, res = store.open_file(str(body.get("path", "")))
                self._send_json(status, res)
                return

            if route == "/api/checkpoints/rewind":
                cid = str(body.get("id", "")).strip()
                res = store.shadow.rewind(cid)
                if res.get("ok"):
                    store.events.publish("data_updated", {"reason": "checkpoint_rewind", "id": cid})
                    self._send_json(HTTPStatus.OK, {**res, "data": store.get_data()})
                else:
                    self._send_json(HTTPStatus.BAD_REQUEST, res)
                return

            if route == "/api/tickets":
                try:
                    tk = store.tickets.create_ticket(
                        str(body.get("title", "")),
                        str(body.get("owner", "researcher")),
                        str(body.get("priority", "medium")),
                        str(body.get("goal_chain", "")),
                    )
                    store.events.publish("tickets_updated", {"ticket": tk})
                    self._send_json(HTTPStatus.OK, {"ok": True, "ticket": tk, **store.tickets.read_all()})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            if route == "/api/tickets/status":
                try:
                    tk = store.tickets.update_status(
                        str(body.get("id", "")),
                        str(body.get("status", "")),
                        str(body.get("result_summary", "")),
                    )
                    store.events.publish("tickets_updated", {"ticket": tk})
                    self._send_json(HTTPStatus.OK, {"ok": True, "ticket": tk, **store.tickets.read_all()})
                except (ValueError, KeyError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            if route == "/api/heartbeats/toggle":
                try:
                    cfg = store.heartbeats.configure(
                        str(body.get("agent_id", "")),
                        bool(body.get("enabled", False)),
                        body.get("interval_minutes"),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "config": cfg, "heartbeats": store.heartbeats.get_all()})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            if route == "/api/heartbeats/trigger":
                try:
                    started = store.heartbeats.trigger_now(str(body.get("agent_id", "")))
                    self._send_json(HTTPStatus.ACCEPTED if started else HTTPStatus.CONFLICT, {"ok": started, "heartbeats": store.heartbeats.get_all()})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            if route == "/api/memos/reflect":
                status, res = store.generate_reflection_memo()
                self._send_json(status, res)
                return

            if route == "/api/budgets/reset":
                try:
                    b = store.budgets.reset_agent(str(body.get("target", "")), body.get("daily_cap"))
                    with store._lock:
                        data = store._read_data_unlocked()
                        store._persist_sessions_unlocked(data)
                        store._write_data_unlocked(data)
                    store.events.publish("data_updated", {"reason": "budget_reset"})
                    self._send_json(HTTPStatus.OK, {"ok": True, "budget": b, "budgets": store.budgets.export()})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown route: {route}"})

    return MiniOfficeHandler


class MiniOfficeServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        store: OfficeStore | None = None,
    ) -> None:
        self.store = store or OfficeStore()
        super().__init__((host, port), make_handler(self.store))


def main() -> None:
    parser = argparse.ArgumentParser(description="Mini-Office local dashboard server")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    server = MiniOfficeServer(host=args.host, port=args.port)
    print(f"Mini-Office live at http://{args.host}:{server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

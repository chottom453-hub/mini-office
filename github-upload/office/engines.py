"""Wave 2 Core Engines for Mini-Office:
- ShadowGitManager: Hidden `.office-shadow-git` checkpoints, diffs, and 1-click rewind (git or pure-Python CAS).
- BlackboardStore & WarRoomOrchestrator: Parallel multi-employee War Room + Creator-Critic quality gate.
- MissionEventLog, StuckDetector, PostMissionHooks: Self-healing append-only mission daemon.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import difflib
import hashlib
import json
import os
from pathlib import Path
import py_compile
import re
import shutil
import subprocess
import threading
import time
import uuid

SHADOW_EXCLUDED_DIRS = {
    ".git",
    ".office-shadow-git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    ".pytest_cache",
}

SHADOW_EXCLUDED_REL_PREFIXES = (
    "office/missions/",
    "office/chats/",
)

SHADOW_EXCLUDED_FILES = {
    "office/config.local.json",
    ".env",
    ".env.local",
}

AGENCY_MEMBERS = ("media-buyer", "creative", "copywriter", "tracking-cro", "account-sales")

MAJOR_WORK_KEYWORDS = (
    "حملة",
    "إعلان",
    "اعلان",
    "سيناريو",
    "سكريبت",
    "خطاف",
    "هوك",
    "صفحة هبوط",
    "بيكسل",
    "تتبع",
    "تحويل",
    "تدقيق",
    "محاكاة",
    "تدريب",
    "عرض",
    "باقة",
    "تقرير",
    "مبيعات",
    "دراسة",
    "خطة",
    "ملف",
    "بناء",
    "كتابة",
    "محتوى",
    "كود",
    "تسعير",
    "تحليل",
    "إطلاق",
    "استراتيجية",
    "campaign",
    "ads",
    "roas",
    "cpa",
    "hook",
    "ugc",
    "script",
    "copy",
    "landing",
    "pixel",
    "capi",
    "gtm",
    "cro",
    "funnel",
    "audit",
    "deliverable",
    "plan",
    "build",
    "draft",
    "report",
    "offer",
    "pitch",
    "simulation",
)

CASUAL_GREETINGS = (
    "salam",
    "slm",
    "salut",
    "hello",
    "hi",
    "hey",
    "labas",
    "cv",
    "ça va",
    "ca va",
    "السلام",
    "مرحبا",
    "أهلا",
    "اهلا",
    "صباح الخير",
    "مساء الخير",
    "كيف داير",
    "شخبارك",
    "chokran",
    "merci",
    "شكرا",
    "شكراً",
)


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    tmp.replace(path)


def _find_git_binary() -> str | None:
    found = shutil.which("git")
    if found:
        return found
    for candidate in (
        Path(r"C:\Program Files\Git\cmd\git.exe"),
        Path(r"C:\Program Files (x86)\Git\cmd\git.exe"),
        Path.home() / "AppData" / "Local" / "Programs" / "Git" / "cmd" / "git.exe",
    ):
        if candidate.exists():
            return str(candidate)
    return None


class ShadowGitManager:
    """Hidden `.office-shadow-git` checkpoint & 1-click rewind engine.

    Uses real `git --git-dir=.office-shadow-git --work-tree=<root>` when Git is installed,
    and falls back transparently to a zero-dependency content-addressed SHA-256 snapshot store
    inside `.office-shadow-git/` when Git is absent.
    """

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root).resolve()
        self.shadow_dir = self.project_root / ".office-shadow-git"
        self.objects_dir = self.shadow_dir / "objects"
        self.commits_path = self.shadow_dir / "commits.json"
        self._lock = threading.RLock()
        self.file_edit_lock = threading.RLock()
        self._git_bin = _find_git_binary()
        self._backend = "git" if self._git_bin else "cas"
        self._initialized = False
        self._ensure_initialized()

    @property
    def backend(self) -> str:
        return self._backend

    def _is_excluded(self, rel_posix: str) -> bool:
        low = rel_posix.lower()
        if low in SHADOW_EXCLUDED_FILES:
            return True
        if any(low.startswith(pref) for pref in SHADOW_EXCLUDED_REL_PREFIXES):
            return True
        parts = rel_posix.split("/")
        if any(p in SHADOW_EXCLUDED_DIRS for p in parts):
            return True
        if low.endswith(".tmp") or low.endswith(".pyc"):
            return True
        return False

    def _run_git(self, *args: str) -> subprocess.CompletedProcess:
        cmd = [
            self._git_bin or "git",
            f"--git-dir={self.shadow_dir}",
            f"--work-tree={self.project_root}",
            *args,
        ]
        return subprocess.run(
            cmd,
            cwd=str(self.project_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _ensure_initialized(self) -> None:
        with self._lock:
            if self._initialized:
                return
            self.shadow_dir.mkdir(parents=True, exist_ok=True)
            if self._backend == "git":
                if not (self.shadow_dir / "HEAD").exists():
                    self._run_git("init")
                    self._run_git("config", "user.name", "Mini-Office")
                    self._run_git("config", "user.email", "office@local")
                    exclude_file = self.shadow_dir / "info" / "exclude"
                    exclude_file.parent.mkdir(parents=True, exist_ok=True)
                    exclude_file.write_text(
                        "\n".join(
                            [
                                ".git/",
                                ".office-shadow-git/",
                                "__pycache__/",
                                "node_modules/",
                                ".venv/",
                                "office/config.local.json",
                                "office/missions/",
                                "office/chats/",
                                ".env",
                                ".env.local",
                                "*.tmp",
                                "*.pyc",
                            ]
                        )
                        + "\n",
                        encoding="utf-8",
                    )
            else:
                self.objects_dir.mkdir(parents=True, exist_ok=True)
                if not self.commits_path.exists():
                    _atomic_write_json(self.commits_path, {"commits": []})
            self._initialized = True

    def _scan_workspace_files(self) -> dict[str, tuple[str, bytes]]:
        files: dict[str, tuple[str, bytes]] = {}
        for root, dirs, filenames in os.walk(self.project_root):
            dirs[:] = [d for d in dirs if d not in SHADOW_EXCLUDED_DIRS]
            for fn in filenames:
                full = Path(root) / fn
                try:
                    rel = full.relative_to(self.project_root).as_posix()
                except ValueError:
                    continue
                if self._is_excluded(rel):
                    continue
                try:
                    raw = full.read_bytes()
                    if len(raw) > 5 * 1024 * 1024:
                        continue
                    sha = hashlib.sha256(raw).hexdigest()
                    files[rel] = (sha, raw)
                except Exception:
                    continue
        return files

    def _load_cas_commits(self) -> list[dict]:
        try:
            data = json.loads(self.commits_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("commits"), list):
                return data["commits"]
        except Exception:
            pass
        return []

    def _save_cas_commits(self, commits: list[dict]) -> None:
        _atomic_write_json(self.commits_path, {"commits": commits[-80:]})

    def snapshot(self, label: str, actor: str = "system", kind: str = "auto") -> dict | None:
        """Create a shadow checkpoint before a mutating turn or mission."""
        with self._lock:
            self._ensure_initialized()
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            clean_label = (label or "نقطة أمان").strip()[:90]

            if self._backend == "git":
                self._run_git("add", "-A")
                msg = f"[{kind}|{actor}] {clean_label}"
                res = self._run_git("commit", "--allow-empty", "-m", msg)
                if res.returncode != 0:
                    return None
                rev = self._run_git("rev-parse", "--short=10", "HEAD")
                commit_id = (rev.stdout or "").strip() or uuid.uuid4().hex[:10]
                return {
                    "id": commit_id,
                    "label": clean_label,
                    "actor": actor,
                    "kind": kind,
                    "timestamp": ts,
                    "backend": "git",
                }

            # Pure-Python CAS snapshot
            scanned = self._scan_workspace_files()
            commits = self._load_cas_commits()
            prev_manifest = commits[-1]["files"] if commits else {}

            manifest: dict[str, str] = {}
            changed_files: list[str] = []
            for rel, (sha, raw) in scanned.items():
                manifest[rel] = sha
                obj_file = self.objects_dir / sha
                if not obj_file.exists():
                    obj_file.write_bytes(raw)
                if prev_manifest.get(rel) != sha:
                    changed_files.append(rel)
            for old_rel in prev_manifest:
                if old_rel not in manifest:
                    changed_files.append(old_rel)

            # Always allow first baseline or explicit rewind safety snapshot; skip duplicate empty autos
            if commits and not changed_files and kind == "auto":
                return {
                    "id": commits[-1]["id"],
                    "label": commits[-1]["label"],
                    "actor": commits[-1]["actor"],
                    "kind": commits[-1]["kind"],
                    "timestamp": commits[-1]["timestamp"],
                    "files_changed": 0,
                    "reused": True,
                    "backend": "cas",
                }

            commit_id = uuid.uuid4().hex[:10]
            entry = {
                "id": commit_id,
                "label": clean_label,
                "actor": actor,
                "kind": kind,
                "timestamp": ts,
                "changed_files": sorted(set(changed_files)),
                "files_changed": len(changed_files),
                "files": manifest,
                "backend": "cas",
            }
            commits.append(entry)
            self._save_cas_commits(commits)
            return {k: v for k, v in entry.items() if k != "files"}

    def list_checkpoints(self, limit: int = 25) -> list[dict]:
        with self._lock:
            self._ensure_initialized()
            if self._backend == "git":
                res = self._run_git(
                    "log",
                    f"-n{limit}",
                    "--pretty=format:%h\t%ci\t%s",
                )
                if res.returncode != 0 or not res.stdout.strip():
                    return []
                out: list[dict] = []
                for line in res.stdout.strip().splitlines():
                    parts = line.split("\t", 2)
                    if len(parts) < 3:
                        continue
                    cid, ts, subj = parts
                    kind, actor, label = "auto", "system", subj
                    m = re.match(r"^\[([^|\]]+)\|([^\]]+)\]\s*(.*)$", subj)
                    if m:
                        kind, actor, label = m.group(1), m.group(2), m.group(3)
                    out.append(
                        {
                            "id": cid,
                            "label": label,
                            "actor": actor,
                            "kind": kind,
                            "timestamp": ts[:19],
                            "backend": "git",
                        }
                    )
                return out

            commits = self._load_cas_commits()
            return [
                {
                    "id": c["id"],
                    "label": c.get("label", ""),
                    "actor": c.get("actor", "system"),
                    "kind": c.get("kind", "auto"),
                    "timestamp": c.get("timestamp", ""),
                    "files_changed": c.get("files_changed", len(c.get("changed_files") or [])),
                    "changed_files": c.get("changed_files") or [],
                    "backend": "cas",
                }
                for c in reversed(commits[-limit:])
            ]

    def get_diff(self, commit_id: str) -> dict:
        with self._lock:
            self._ensure_initialized()
            if self._backend == "git":
                res = self._run_git("show", "--stat", "--patch", commit_id)
                if res.returncode != 0:
                    return {"ok": False, "error": f"نقطة الأمان غير موجودة: {commit_id}"}
                return {
                    "ok": True,
                    "id": commit_id,
                    "diff": (res.stdout or "")[:60000],
                    "backend": "git",
                }

            commits = self._load_cas_commits()
            idx = next((i for i, c in enumerate(commits) if c["id"] == commit_id), None)
            if idx is None:
                return {"ok": False, "error": f"نقطة الأمان غير موجودة: {commit_id}"}
            cur = commits[idx]
            prev = commits[idx - 1]["files"] if idx > 0 else {}
            cur_files = cur.get("files") or {}

            diff_parts: list[str] = []
            all_keys = sorted(set(prev.keys()) | set(cur_files.keys()))
            changed: list[str] = []
            for rel in all_keys:
                old_sha = prev.get(rel)
                new_sha = cur_files.get(rel)
                if old_sha == new_sha:
                    continue
                changed.append(rel)
                old_txt = ""
                new_txt = ""
                if old_sha and (self.objects_dir / old_sha).exists():
                    old_txt = (self.objects_dir / old_sha).read_text(encoding="utf-8", errors="replace")
                if new_sha and (self.objects_dir / new_sha).exists():
                    new_txt = (self.objects_dir / new_sha).read_text(encoding="utf-8", errors="replace")
                udiff = list(
                    difflib.unified_diff(
                        old_txt.splitlines(),
                        new_txt.splitlines(),
                        fromfile=f"a/{rel}",
                        tofile=f"b/{rel}",
                        lineterm="",
                    )
                )
                if udiff:
                    diff_parts.append("\n".join(udiff[:200]))

            diff_text = "\n\n".join(diff_parts) if diff_parts else "(لا توجد تغييرات نصية في هذه النقطة — نسخة مرجعية)"
            return {
                "ok": True,
                "id": commit_id,
                "label": cur.get("label", ""),
                "timestamp": cur.get("timestamp", ""),
                "changed_files": changed,
                "diff": diff_text[:60000],
                "backend": "cas",
            }

    def rewind(self, commit_id: str) -> dict:
        """Restore workspace files to `commit_id` after taking a safety snapshot."""
        with self._lock, self.file_edit_lock:
            self._ensure_initialized()
            safety = self.snapshot(f"نسخة أمان قبل التراجع إلى {commit_id}", actor="ceo", kind="safety")

            if self._backend == "git":
                res = self._run_git("checkout", commit_id, "--", ".")
                if res.returncode != 0:
                    return {"ok": False, "error": f"تعذر التراجع إلى {commit_id}: {res.stderr[:200]}"}
                return {
                    "ok": True,
                    "rewound_to": commit_id,
                    "safety_checkpoint": safety,
                    "backend": "git",
                }

            commits = self._load_cas_commits()
            target_commit = next((c for c in commits if c["id"] == commit_id), None)
            if target_commit is None:
                return {"ok": False, "error": f"نقطة الأمان غير موجودة: {commit_id}"}

            target_files: dict[str, str] = target_commit.get("files") or {}
            restored_count = 0
            for rel, sha in target_files.items():
                if self._is_excluded(rel):
                    continue
                obj_file = self.objects_dir / sha
                if not obj_file.exists():
                    continue
                dest = (self.project_root / rel).resolve()
                if not dest.is_relative_to(self.project_root):
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(obj_file.read_bytes())
                restored_count += 1

            return {
                "ok": True,
                "rewound_to": commit_id,
                "restored_files": restored_count,
                "safety_checkpoint": safety,
                "backend": "cas",
            }


class BlackboardStore:
    """Shared team blackboard (`office/blackboard.json`) for parallel War Room collaboration."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        if not self.path.exists():
            _atomic_write_json(self.path, {"entries": [], "updated_at": ""})

    def read_all(self) -> dict:
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("entries"), list):
                    return data
            except Exception:
                pass
            return {"entries": [], "updated_at": ""}

    def add_entry(
        self,
        *,
        topic: str,
        author_id: str,
        author_name: str,
        kind: str,
        content: str,
        peer_reviewed: bool = False,
        critic_name: str = "",
        critique_summary: str = "",
    ) -> dict:
        with self._lock:
            data = self.read_all()
            entry = {
                "id": uuid.uuid4().hex[:10],
                "topic": topic[:120],
                "author_id": author_id,
                "author_name": author_name,
                "kind": kind,
                "content": content[:2500],
                "peer_reviewed": peer_reviewed,
                "critic_name": critic_name,
                "critique_summary": critique_summary[:600],
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            entries = data.get("entries") or []
            entries.append(entry)
            data["entries"] = entries[-60:]
            data["updated_at"] = entry["timestamp"]
            _atomic_write_json(self.path, data)
            return entry

    def recent_context(self, limit: int = 6) -> str:
        entries = (self.read_all().get("entries") or [])[-limit:]
        if not entries:
            return "(السبورة المشتركة فارغة حالياً)"
        lines = []
        for e in entries:
            tag = f" [مراجع من {e['critic_name']}]" if e.get("peer_reviewed") else ""
            lines.append(
                f"- [{e.get('timestamp', '')}] {e.get('author_name', '')} ({e.get('kind', 'note')}){tag}: "
                f"{str(e.get('content', ''))[:320]}"
            )
        return "\n".join(lines)


class WarRoomOrchestrator:
    """Real multi-agent War Room: Nadia routes to 1-N parallel `agy` employees + Creator-Critic quality gate."""

    def __init__(self, blackboard: BlackboardStore, event_bus) -> None:
        self.blackboard = blackboard
        self.events = event_bus

    def plan_routing(self, user_text: str, is_mission: bool = False) -> dict:
        """Determine which of the 5 agency specialists run in parallel + role-accurate Creator-Critic chain."""
        raw = (user_text or "").strip()
        low = raw.lower()

        mentioned: list[str] = []
        if any(k in low for k in ("كريم", "karim", "meta", "tiktok", "google", "roas", "cpa", "ctr", "cpm", "abo", "cbo", "scaling", "إعلانات", "حملة", "ميزانية إعلان", "media", "تحليل", "مشتري")):
            mentioned.append("media-buyer")
        if any(k in low for k in ("سلمى", "salma", "creative", "hook", "ugc", "reels", "capcut", "storyboard", "إبداع", "مونتاج", "فيديو", "خطاف", "هوك", "تصميم", "ستوري")):
            mentioned.append("creative")
        if any(k in low for k in ("طارق", "tariq", "tarek", "copy", "script", "angle", "headline", "سيناريو", "سكريبت", "كتابة", "زاوية", "عناوين", "نص", "إقناع", "اعتراض")):
            mentioned.append("copywriter")
        if any(k in low for k in ("ياسين", "yassin", "pixel", "capi", "gtm", "cro", "funnel", "landing", "html", "تتبع", "بيكسل", "صفحة هبوط", "قمع", "تحويل", "تطوير", "بناء", "كود")):
            mentioned.append("tracking-cro")
        if any(k in low for k in ("نادية", "nadia", "client", "sales", "pitch", "package", "proposal", "training", "عميل", "مبيعات", "باقة", "عرض الوكالة", "تقرير", "حسابات", "تدريب", "محاكاة", "خطة")):
            mentioned.append("account-sales")

        is_casual = (
            not is_mission
            and len(raw) <= 55
            and not any(k in low for k in MAJOR_WORK_KEYWORDS)
            and any(g in low for g in CASUAL_GREETINGS)
        )

        is_major_work = is_mission or any(k in low for k in MAJOR_WORK_KEYWORDS)

        addresses_all = any(
            k in low
            for k in (
                "team",
                "khoti",
                "drari",
                "lkhrin",
                "lokhrin",
                "kolchi",
                "kamlin",
                "kmlin",
                "everyone",
                "all",
                "الفريق",
                "الجميع",
                "الكل",
                "كاملين",
                "كلشي",
                "الباقي",
                "الآخرين",
                "شباب",
                "إخوتي",
            )
        )

        if addresses_all:
            members = list(AGENCY_MEMBERS)
        elif is_casual and not mentioned:
            members = list(AGENCY_MEMBERS)
        elif mentioned:
            members = list(dict.fromkeys(mentioned))
            if is_major_work and len(members) == 1:
                primary = members[0]
                if primary == "copywriter":
                    members.extend(["creative", "media-buyer"])
                elif primary == "creative":
                    members.extend(["copywriter", "media-buyer"])
                elif primary == "tracking-cro":
                    members.extend(["copywriter", "media-buyer"])
                elif primary == "account-sales":
                    members.append("media-buyer")
                else:
                    members.append("account-sales")
        elif is_major_work:
            members = list(AGENCY_MEMBERS)
        else:
            members = list(AGENCY_MEMBERS)

        members = list(dict.fromkeys(members))

        # Agency-Grade Creator-Critic Chains:
        # - Ad Scripts/Angles: طارق -> سلمى & كريم
        # - Creative Briefs/Storyboards: سلمى -> طارق & كريم
        # - Landing Pages/Funnels/Tracking: ياسين -> طارق & كريم
        # - Client Offers/Pitches/Reports: نادية -> كريم
        enable_critic = is_major_work and len(members) >= 2
        creator_id = ""
        critic_ids: list[str] = []
        if enable_critic:
            if any(k in low for k in ("صفحة هبوط", "landing", "pixel", "capi", "gtm", "cro", "funnel", "تتبع", "قمع")) and "tracking-cro" in members:
                creator_id = "tracking-cro"
                critic_ids = ["copywriter", "media-buyer"]
            elif any(k in low for k in ("سيناريو", "سكريبت", "script", "copy", "angle", "زاوية", "عناوين")) and "copywriter" in members:
                creator_id = "copywriter"
                critic_ids = ["creative", "media-buyer"]
            elif any(k in low for k in ("ugc", "storyboard", "hook", "creative", "إبداع", "مونتاج", "ستوري", "خطاف")) and "creative" in members:
                creator_id = "creative"
                critic_ids = ["copywriter", "media-buyer"]
            elif any(k in low for k in ("عرض الوكالة", "باقة", "عميل", "مبيعات", "pitch", "proposal", "offer", "client", "تقرير")) and "account-sales" in members:
                creator_id = "account-sales"
                critic_ids = ["media-buyer"]
            else:
                for cand in ("copywriter", "creative", "tracking-cro", "account-sales"):
                    if cand in members:
                        creator_id = cand
                        break
                if creator_id == "copywriter":
                    critic_ids = ["creative", "media-buyer"]
                elif creator_id == "creative":
                    critic_ids = ["copywriter", "media-buyer"]
                elif creator_id == "tracking-cro":
                    critic_ids = ["copywriter", "media-buyer"]
                elif creator_id:
                    critic_ids = ["media-buyer"]

        critic_ids = [c for c in dict.fromkeys(critic_ids) if c != creator_id]
        return {
            "members": members,
            "is_casual": is_casual,
            "is_major_work": is_major_work,
            "enable_critic": bool(enable_critic and creator_id and critic_ids),
            "creator_id": creator_id,
            "critic_ids": critic_ids,
        }

    def execute_parallel_meeting(
        self,
        *,
        user_text: str,
        is_mission: bool,
        run_member_fn,
        speaker_meta: dict,
        on_log=None,
    ) -> list[dict]:
        """Run 1-5 real agency specialists in parallel + role-accurate Creator-Critic quality gate."""
        plan = self.plan_routing(user_text, is_mission=is_mission)
        members: list[str] = plan["members"]
        bb_context = self.blackboard.recent_context(limit=6)

        if on_log:
            on_log("war_room_plan", plan)

        # Emit initial Nadia (Agency Director) routing handoffs on the 3D floor
        for mid in members:
            if mid != "account-sales":
                self.events.publish(
                    "handoff",
                    {
                        "from": "account-sales",
                        "to": mid,
                        "label": "توزيع مهمة" if plan["is_major_work"] else "مداخلة جماعية",
                        "duration_ms": 4200,
                    },
                )

        # Phase A: True parallel execution via ThreadPoolExecutor
        results: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=max(1, len(members))) as pool:
            future_map = {}
            for mid in members:
                extra_ctx = (
                    "أنت جالس الآن في قاعة الاستراتيجية والحملات مع المدير التنفيذي وباقي فريق الوكالة الكامل (كريم، سلمى، طارق، ياسين، نادية) — الجميع حاضرون حول نفس الطاولة!\n"
                    f"=== أحدث مساهمات السبورة المشتركة (blackboard.json) ===\n{bb_context}\n"
                    + (
                        "هذا تفاعل سريع/تحية: رد بجملة واحدة دافئة وقصيرة فقط كزميل عمل حقيقي بدون قوائم مهام."
                        if plan["is_casual"]
                        else "قدّم مساهمتك المركّزة والعملية في نطاق تخصصك داخل الوكالة فقط دون تكرار أدوار زملائك."
                    )
                )
                future_map[pool.submit(run_member_fn, mid, user_text, extra_ctx)] = mid

            for fut in as_completed(future_map):
                mid = future_map[fut]
                try:
                    results[mid] = fut.result()
                except Exception as exc:
                    results[mid] = {"ok": False, "text": f"تعذر الحصول على رد: {exc}"}

        # Post initial drafts to Shared Blackboard
        for mid in members:
            r = results.get(mid) or {}
            if r.get("ok") and r.get("text"):
                self.blackboard.add_entry(
                    topic=user_text,
                    author_id=mid,
                    author_name=speaker_meta[mid]["sender_name"],
                    kind="draft" if plan["is_major_work"] else "note",
                    content=str(r["text"]),
                )

        # Phase B: Agency-Grade 1-Round Creator-Critic Quality Gate (supports 1 or 2 parallel critics!)
        peer_review_meta: dict[str, dict] = {}
        if plan["enable_critic"]:
            creator_id = plan["creator_id"]
            critic_ids: list[str] = plan["critic_ids"]
            creator_res = results.get(creator_id) or {}
            if creator_res.get("ok") and len(str(creator_res.get("text") or "")) >= 60:
                creator_name = speaker_meta[creator_id]["sender_name"]

                # Run critics in parallel & draw live 3D handoff arcs Creator -> each Critic
                critique_notes: list[tuple[str, str]] = []
                with ThreadPoolExecutor(max_workers=max(1, len(critic_ids))) as cpool:
                    cfuts = {}
                    for cid in critic_ids:
                        self.events.publish(
                            "handoff",
                            {
                                "from": creator_id,
                                "to": cid,
                                "label": "مراجعة جودة (Creator–Critic)",
                                "duration_ms": 6000,
                            },
                        )
                        if on_log:
                            on_log("handoff", {"from": creator_id, "to": cid, "phase": "critique"})
                        cprompt = (
                            f"طلب المدير التنفيذي: {user_text}\n\n"
                            f"مسودة {creator_name}:\n{creator_res['text']}\n\n"
                            "بصفتك مراجع الجودة (Critic) من زاوية تخصصك: اذكر في 2–3 نقاط حادة وعملية أهم ثغرة أو تحسين لازم (Hook/سياسة إعلانات/تطابق الرسالة/أرقام ROAS) قبل التسليم للمدير التنفيذي."
                        )
                        cfuts[cpool.submit(run_member_fn, cid, cprompt, "قدّم نقداً عملياً حاداً ومختصراً فقط بدون مجاملة.")] = cid

                    for fut in as_completed(cfuts):
                        cid = cfuts[fut]
                        try:
                            cres = fut.result()
                            if cres.get("ok") and cres.get("text"):
                                cname = speaker_meta[cid]["sender_name"]
                                ctxt = str(cres["text"]).strip()
                                critique_notes.append((cname, ctxt))
                                self.blackboard.add_entry(
                                    topic=user_text,
                                    author_id=cid,
                                    author_name=cname,
                                    kind="critique",
                                    content=ctxt,
                                )
                        except Exception:
                            pass

                if critique_notes:
                    combined_critics = " و".join(n for n, _ in critique_notes)
                    combined_text = "\n\n".join(f"• ملاحظات {n}:\n{t}" for n, t in critique_notes)

                    for cid in critic_ids:
                        self.events.publish(
                            "handoff",
                            {
                                "from": cid,
                                "to": creator_id,
                                "label": "تعديل بعد المراجعة",
                                "duration_ms": 6000,
                            },
                        )
                    if on_log:
                        on_log("handoff", {"from": critic_ids[0], "to": creator_id, "phase": "revision"})

                    revision_prompt = (
                        f"طلب المدير التنفيذي الأصلي: {user_text}\n\n"
                        f"مسودتك السابقة:\n{creator_res['text']}\n\n"
                        f"ملاحظات مراجعة الجودة من ({combined_critics}):\n{combined_text}\n\n"
                        "أعد صياغة النسخة النهائية المحسّنة بعد معالجة هذه الملاحظات بدقة (وحدّث الملفات إن كنت أنشأت ملفاً)."
                    )
                    rev_res = run_member_fn(
                        creator_id,
                        revision_prompt,
                        "قدّم النسخة النهائية المحسّنة فقط للمدير التنفيذي بأعلى جودة وكالة.",
                    )
                    if rev_res.get("ok") and rev_res.get("text"):
                        results[creator_id] = rev_res
                        peer_review_meta[creator_id] = {
                            "peer_reviewed": True,
                            "critic_id": critic_ids[0],
                            "critic_name": combined_critics,
                            "critique_summary": combined_text[:600],
                        }
                        self.blackboard.add_entry(
                            topic=user_text,
                            author_id=creator_id,
                            author_name=creator_name,
                            kind="revision",
                            content=str(rev_res["text"]),
                            peer_reviewed=True,
                            critic_name=combined_critics,
                            critique_summary=combined_text[:600],
                        )

        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
        messages: list[dict] = []
        for mid in members:
            r = results.get(mid) or {}
            txt = str(r.get("text") or "").strip()
            if not r.get("ok") or not txt:
                continue
            meta = speaker_meta[mid]
            msg = {
                "id": uuid.uuid4().hex[:10],
                "role": "assistant",
                "sender_id": meta["sender_id"],
                "sender_name": meta["sender_name"],
                "sender_role": meta["sender_role"],
                "color": meta["color"],
                "text": txt,
                "timestamp": now_ts,
            }
            if mid in peer_review_meta:
                msg.update(peer_review_meta[mid])
            messages.append(msg)
        return messages


class MissionEventLog:
    """Append-only NDJSON event log (`office/missions/<id>/events.jsonl`) for live replay & crash resume."""

    def __init__(self, missions_dir: Path, mission_id: str) -> None:
        self.missions_dir = Path(missions_dir)
        self.mission_id = mission_id
        self.dir_path = self.missions_dir / mission_id
        self.log_path = self.dir_path / "events.jsonl"
        self._lock = threading.Lock()
        self.dir_path.mkdir(parents=True, exist_ok=True)

    def append(self, event_type: str, data: dict) -> dict:
        record = {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "epoch": time.time(),
            "type": event_type,
            "data": data,
        }
        with self._lock:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    @staticmethod
    def read_events(missions_dir: Path, mission_id: str, limit: int = 300) -> list[dict]:
        path = Path(missions_dir) / mission_id / "events.jsonl"
        if not path.exists():
            return []
        events: list[dict] = []
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except Exception:
                    continue
        except Exception:
            return []
        return events[-limit:]

    @staticmethod
    def list_missions(missions_dir: Path, limit: int = 20) -> list[dict]:
        root = Path(missions_dir)
        if not root.exists():
            return []
        items: list[dict] = []
        for sub in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            log_file = sub / "events.jsonl"
            if not sub.is_dir() or not log_file.exists():
                continue
            evs = MissionEventLog.read_events(root, sub.name, limit=500)
            first = evs[0] if evs else {}
            last = evs[-1] if evs else {}
            start_data = first.get("data") or {}
            end_data = last.get("data") or {}
            items.append(
                {
                    "id": sub.name,
                    "started_at": first.get("ts", ""),
                    "finished_at": last.get("ts", "") if last.get("type") == "mission_finished" else "",
                    "status": end_data.get("status", "running" if last.get("type") != "mission_finished" else "completed"),
                    "target": start_data.get("target", "meeting-room"),
                    "prompt_preview": start_data.get("prompt_preview", ""),
                    "event_count": len(evs),
                    "verified": bool(end_data.get("verified")),
                }
            )
            if len(items) >= limit:
                break
        return items


class StuckDetector:
    """Watches trailing mission tool events to catch infinite loops and repeated errors early."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._consecutive_errors = 0
        self._recent_actions: list[str] = []
        self.triggered_reason = ""

    def record_tool(self, tool_name: str, state: str, tool_info: dict | None = None) -> str | None:
        with self._lock:
            if self.triggered_reason:
                return self.triggered_reason

            if state == "ERROR":
                self._consecutive_errors += 1
                if self._consecutive_errors >= 3:
                    self.triggered_reason = f"تكرار أخطاء الأداة ({tool_name}) 3 مرات متتالية"
                    return self.triggered_reason
                return None

            if state == "DONE":
                self._consecutive_errors = 0
                return None

            if state == "ACTIVE":
                params = (tool_info or {}).get("parameters") if isinstance(tool_info, dict) else {}
                sig_raw = f"{tool_name}:{json.dumps(params, sort_keys=True, ensure_ascii=False)}"
                sig = hashlib.sha1(sig_raw.encode("utf-8", errors="ignore")).hexdigest()[:12]
                self._recent_actions.append(sig)
                if len(self._recent_actions) > 10:
                    self._recent_actions = self._recent_actions[-10:]

                # Signature 2: Identical tool+args >= 4 times in trailing 8 calls
                tail8 = self._recent_actions[-8:]
                if tail8.count(sig) >= 4:
                    self.triggered_reason = f"حلقة تكرار مكتشفة في الأداة ({tool_name}) 4 مرات متكررة"
                    return self.triggered_reason

                # Signature 3: Ping-pong A-B-A-B-A-B
                tail6 = self._recent_actions[-6:]
                if len(tail6) == 6 and tail6[0] == tail6[2] == tail6[4] and tail6[1] == tail6[3] == tail6[5] and tail6[0] != tail6[1]:
                    self.triggered_reason = f"حلقة تذبذب (Ping-Pong) مكتشفة بين أداتين"
                    return self.triggered_reason

            return None

    def reset(self) -> None:
        with self._lock:
            self._consecutive_errors = 0
            self._recent_actions.clear()
            self.triggered_reason = ""


class PostMissionHooks:
    """Deterministic post-mission verification checks before marking a mission complete."""

    def __init__(self, project_root: Path, data_path: Path) -> None:
        self.project_root = Path(project_root).resolve()
        self.data_path = Path(data_path).resolve()

    def verify(self, reply_text: str, changed_files: list[str] | None = None) -> tuple[bool, list[str]]:
        failures: list[str] = []

        # 1. Non-empty output
        if not (reply_text or "").strip():
            failures.append("الرد النهائي للمهمة فارغ.")

        # 2. office/data.json integrity check
        if self.data_path.exists():
            try:
                parsed = json.loads(self.data_path.read_text(encoding="utf-8"))
                if not isinstance(parsed, dict) or "team" not in parsed:
                    failures.append("ملف office/data.json فقد بنيته الأساسية (حقل team مفقود).")
            except Exception as exc:
                failures.append(f"ملف office/data.json تالف بعد المهمة: {exc}")

        # 3. Compile check any modified Python files
        for rel in (changed_files or []):
            if rel.endswith(".py"):
                full = (self.project_root / rel).resolve()
                if full.exists() and full.is_relative_to(self.project_root):
                    try:
                        py_compile.compile(str(full), doraise=True)
                    except Exception as exc:
                        failures.append(f"خطأ نحوي في الملف {rel}: {exc}")

        return (len(failures) == 0), failures


# ==============================================================================
# PHASE 3: AUTONOMOUS VIRTUAL COMPANY OS ENGINES
# ==============================================================================


class TicketBoardStore:
    """Atomic Kanban Ticket Board (`office/tickets.json`) with Goal Ancestry & Checkout Locks."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        if not self.path.exists():
            _atomic_write_json(
                self.path,
                {
                    "goal_ancestry": {
                        "mission": "بناء شركة مصغرة رقمية مربحة ومستقلة لمؤسس منفرد انطلاقاً من المغرب",
                        "initiative": "اختيار وإطلاق أول مسار مدرّ للدخل خلال 14 يوماً بأقل مخاطرة",
                        "project": "تقييم المسارات الثلاثة المعتمدة والتحقق السريع مع أول عملاء",
                    },
                    "tickets": [
                        {
                            "id": "tk-01",
                            "title": "مراجعة المسارات الـ 3 في fresh-start-opportunities.md وترشيح أسرع مسار",
                            "owner": "researcher",
                            "priority": "high",
                            "status": "todo",
                            "locked_by": "",
                            "goal_chain": "المهمة ← الإطلاق السريع ← اختيار المسار الأول",
                            "result_summary": "",
                            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        },
                        {
                            "id": "tk-02",
                            "title": "تجهيز رسالة تواصل أولى مقنعة لـ 10 عملاء محتملين فور اختيار المسار",
                            "owner": "marketer",
                            "priority": "medium",
                            "status": "todo",
                            "locked_by": "",
                            "goal_chain": "المهمة ← الإطلاق السريع ← التحقق مع أول عملاء",
                            "result_summary": "",
                            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        },
                        {
                            "id": "tk-03",
                            "title": "تجهيز البنية التقنية الخفيفة (قالب/أتمتة/صفحة هبوط) لأول عرض تجريبي",
                            "owner": "builder",
                            "priority": "medium",
                            "status": "todo",
                            "locked_by": "",
                            "goal_chain": "المهمة ← الإطلاق السريع ← نموذج أولي MVP",
                            "result_summary": "",
                            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        },
                        {
                            "id": "tk-04",
                            "title": "مراجعة حسابات الهامش الصافي ومسار الدفع (Payoneer / Auto-Entrepreneur)",
                            "owner": "finance",
                            "priority": "high",
                            "status": "todo",
                            "locked_by": "",
                            "goal_chain": "المهمة ← الإطلاق السريع ← حماية السيولة والامتثال",
                            "result_summary": "",
                            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                        },
                    ],
                },
            )

    def read_all(self) -> dict:
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("tickets"), list):
                    return data
            except Exception:
                pass
            return {"goal_ancestry": {}, "tickets": []}

    def create_ticket(self, title: str, owner: str = "researcher", priority: str = "medium", goal_chain: str = "") -> dict:
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("عنوان المهمة فارغ")
        with self._lock:
            data = self.read_all()
            now_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
            anc = data.get("goal_ancestry") or {}
            default_chain = f"{anc.get('initiative', 'الشركة')} ← {anc.get('project', 'المشروع')}"
            ticket = {
                "id": f"tk-{uuid.uuid4().hex[:6]}",
                "title": clean_title[:160],
                "owner": owner if owner in AGENCY_MEMBERS else "media-buyer",
                "priority": priority if priority in ("high", "medium", "low") else "medium",
                "status": "todo",
                "locked_by": "",
                "goal_chain": (goal_chain or default_chain)[:180],
                "result_summary": "",
                "created_at": now_ts,
                "updated_at": now_ts,
            }
            data.setdefault("tickets", []).append(ticket)
            _atomic_write_json(self.path, data)
            return ticket

    def update_status(self, ticket_id: str, status: str, result_summary: str = "") -> dict:
        if status not in ("todo", "in_progress", "done"):
            raise ValueError(f"حالة غير صالحة: {status}")
        with self._lock:
            data = self.read_all()
            for tk in data.get("tickets", []):
                if tk.get("id") == ticket_id:
                    tk["status"] = status
                    if status != "in_progress":
                        tk["locked_by"] = ""
                    if result_summary:
                        tk["result_summary"] = result_summary[:500]
                    tk["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                    _atomic_write_json(self.path, data)
                    return dict(tk)
            raise KeyError(f"المهمة غير موجودة: {ticket_id}")

    def checkout_next(self, agent_id: str) -> dict | None:
        """Atomically lock and return the highest-priority `todo` ticket for `agent_id`."""
        prio_rank = {"high": 0, "medium": 1, "low": 2}
        with self._lock:
            data = self.read_all()
            candidates = [
                tk
                for tk in data.get("tickets", [])
                if tk.get("owner") == agent_id and tk.get("status") == "todo" and not tk.get("locked_by")
            ]
            if not candidates:
                return None
            candidates.sort(key=lambda t: (prio_rank.get(t.get("priority", "medium"), 1), t.get("created_at", "")))
            chosen = candidates[0]
            chosen["status"] = "in_progress"
            chosen["locked_by"] = agent_id
            chosen["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            _atomic_write_json(self.path, data)
            return dict(chosen)


class HeartbeatScheduler:
    """Paperclip-inspired scheduled wake/sleep heartbeat loop per employee."""

    def __init__(self, event_bus, on_beat_fn) -> None:
        self.events = event_bus
        self._on_beat = on_beat_fn
        self._lock = threading.Lock()
        self._configs: dict[str, dict] = {
            mid: {
                "enabled": False,
                "interval_minutes": 60,
                "last_beat_at": "",
                "next_beat_epoch": 0.0,
                "last_summary": "",
                "running": False,
            }
            for mid in AGENCY_MEMBERS
        }
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def get_all(self) -> dict:
        with self._lock:
            return {k: dict(v) for k, v in self._configs.items()}

    def configure(self, agent_id: str, enabled: bool, interval_minutes: int | None = None) -> dict:
        if agent_id not in self._configs:
            raise ValueError(f"موظف غير معروف: {agent_id}")
        with self._lock:
            cfg = self._configs[agent_id]
            cfg["enabled"] = bool(enabled)
            if interval_minutes is not None:
                cfg["interval_minutes"] = max(5, min(720, int(interval_minutes)))
            cfg["next_beat_epoch"] = (time.time() + cfg["interval_minutes"] * 60) if cfg["enabled"] else 0.0
            snap = dict(cfg)
        self.events.publish("heartbeat_updated", {"agent_id": agent_id, "config": snap})
        return snap

    def trigger_now(self, agent_id: str) -> bool:
        if agent_id not in self._configs:
            raise ValueError(f"موظف غير معروف: {agent_id}")
        with self._lock:
            if self._configs[agent_id]["running"]:
                return False
            self._configs[agent_id]["running"] = True
        t = threading.Thread(target=self._execute_beat, args=(agent_id,), daemon=True)
        t.start()
        return True

    def _execute_beat(self, agent_id: str) -> None:
        summary = ""
        try:
            summary = str(self._on_beat(agent_id) or "")
        except Exception as exc:
            summary = f"تعذر تنفيذ النبضة: {exc}"
        finally:
            with self._lock:
                cfg = self._configs[agent_id]
                cfg["running"] = False
                cfg["last_beat_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                cfg["last_summary"] = summary[:240]
                if cfg["enabled"]:
                    cfg["next_beat_epoch"] = time.time() + cfg["interval_minutes"] * 60
                snap = dict(cfg)
            self.events.publish("heartbeat_updated", {"agent_id": agent_id, "config": snap})

    def _loop(self) -> None:
        while True:
            time.sleep(15)
            now = time.time()
            due: list[str] = []
            with self._lock:
                for mid, cfg in self._configs.items():
                    if cfg["enabled"] and not cfg["running"] and cfg["next_beat_epoch"] > 0 and now >= cfg["next_beat_epoch"]:
                        cfg["running"] = True
                        due.append(mid)
            for mid in due:
                threading.Thread(target=self._execute_beat, args=(mid,), daemon=True).start()


class ReflectionStore:
    """Stores nightly/on-demand 'ملخص الأمس' reflections and Context Condensation snapshots (`office/memos.json`)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        if not self.path.exists():
            _atomic_write_json(self.path, {"memos": [], "condensations": []})

    def read_all(self) -> dict:
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("memos", [])
                    data.setdefault("condensations", [])
                    return data
            except Exception:
                pass
            return {"memos": [], "condensations": []}

    def add_memo(self, title: str, content: str, author: str = "نادية") -> dict:
        with self._lock:
            data = self.read_all()
            memo = {
                "id": uuid.uuid4().hex[:8],
                "title": title[:120],
                "content": content[:4000],
                "author": author,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            data["memos"].append(memo)
            data["memos"] = data["memos"][-30:]
            _atomic_write_json(self.path, data)
            return memo

    def add_condensation(self, target: str, turns_condensed: int, summary: str) -> dict:
        with self._lock:
            data = self.read_all()
            ev = {
                "id": uuid.uuid4().hex[:8],
                "target": target,
                "turns_condensed": turns_condensed,
                "summary": summary[:2000],
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            data["condensations"].append(ev)
            data["condensations"] = data["condensations"][-40:]
            _atomic_write_json(self.path, data)
            return ev


class BudgetTracker:
    """Per-agent daily token budget tracking with 80% warning and 100% auto-pause guardrails."""

    DEFAULT_DAILY_CAP = 500_000

    def __init__(self, event_bus) -> None:
        self.events = event_bus
        self._lock = threading.Lock()
        self._today = datetime.now().strftime("%Y-%m-%d")
        self._budgets: dict[str, dict] = {
            mid: {
                "used_tokens": 0,
                "daily_cap": self.DEFAULT_DAILY_CAP,
                "turns": 0,
                "paused": False,
                "warning_emitted": False,
            }
            for mid in (*AGENCY_MEMBERS, "meeting-room")
        }

    def _rollover_if_new_day(self) -> None:
        today = datetime.now().strftime("%Y-%m-%d")
        if today != self._today:
            self._today = today
            for b in self._budgets.values():
                b["used_tokens"] = 0
                b["turns"] = 0
                b["paused"] = False
                b["warning_emitted"] = False

    def load(self, saved: dict | None) -> None:
        if not isinstance(saved, dict):
            return
        with self._lock:
            if saved.get("date") == self._today and isinstance(saved.get("agents"), dict):
                for mid, entry in saved["agents"].items():
                    if mid in self._budgets and isinstance(entry, dict):
                        self._budgets[mid].update(entry)

    def export(self) -> dict:
        with self._lock:
            self._rollover_if_new_day()
            return {"date": self._today, "agents": {k: dict(v) for k, v in self._budgets.items()}}

    def is_paused(self, target: str) -> bool:
        with self._lock:
            self._rollover_if_new_day()
            return bool((self._budgets.get(target) or {}).get("paused"))

    def record_usage(self, target: str, usage: dict | None) -> dict:
        total = 0
        if isinstance(usage, dict):
            total = int(usage.get("total_tokens") or (int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)))
        with self._lock:
            self._rollover_if_new_day()
            b = self._budgets.setdefault(
                target,
                {"used_tokens": 0, "daily_cap": self.DEFAULT_DAILY_CAP, "turns": 0, "paused": False, "warning_emitted": False},
            )
            b["turns"] += 1
            b["used_tokens"] += max(0, total)
            ratio = b["used_tokens"] / max(1, b["daily_cap"])
            emit_warn = False
            emit_pause = False
            if ratio >= 1.0 and not b["paused"]:
                b["paused"] = True
                emit_pause = True
            elif ratio >= 0.8 and not b["warning_emitted"]:
                b["warning_emitted"] = True
                emit_warn = True
            snap = dict(b)

        if emit_pause:
            self.events.publish("budget_paused", {"target": target, "budget": snap})
        elif emit_warn:
            self.events.publish("budget_warning", {"target": target, "budget": snap})
        return snap

    def reset_agent(self, target: str, new_cap: int | None = None) -> dict:
        with self._lock:
            b = self._budgets.get(target)
            if b is None:
                raise ValueError(f"قناة غير معروفة: {target}")
            b["used_tokens"] = 0
            b["paused"] = False
            b["warning_emitted"] = False
            if new_cap is not None:
                b["daily_cap"] = max(50_000, int(new_cap))
            return dict(b)

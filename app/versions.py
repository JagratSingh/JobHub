"""Other versions of my resume, kept beside the main one (Resume screen).

The main resume drives every score. A version is another file (say, a backend-focused one)
that I can pick for a job: the job pane says which version names more of the job's skills,
the application records which one went out, and one-click apply uploads that file.
"""
import hashlib
from pathlib import Path
from typing import Any

from . import db
from . import resume as resume_mod
from .skills import implied

MAX_VERSIONS = 8


class VersionError(ValueError):
    """Shown to the user as-is."""


def _folder() -> Path:
    return db.DATA_DIR / "resumes"


def all_versions() -> list[dict[str, Any]]:
    return db.kv_get("resume_versions") or []


def get(version_id: str) -> dict[str, Any] | None:
    return next((v for v in all_versions() if v["id"] == version_id), None)


def public(version: dict[str, Any]) -> dict[str, Any]:
    """What the screen needs: no resume text."""
    return {k: version[k] for k in ("id", "label", "filename", "uploaded_at")} | {
        "skills": len(version.get("skills", []))}


def add(label: str, filename: str, data: bytes) -> dict[str, Any]:
    """Store one more version. The same file twice replaces itself (the id comes from its bytes)."""
    parsed = resume_mod.parse(filename, data)  # ResumeError on unreadable files
    digest = hashlib.sha1(data).hexdigest()
    version_id = "v" + digest[:10]
    current = [v for v in all_versions() if v["id"] != version_id]
    if len(current) >= MAX_VERSIONS:
        raise VersionError(f"Keep at most {MAX_VERSIONS} versions: remove one first.")
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "pdf"
    _folder().mkdir(parents=True, exist_ok=True)
    (_folder() / f"{version_id}.{ext}").write_bytes(data)
    entry = {"id": version_id, "label": (label or "").strip()[:60] or Path(filename).stem,
             "filename": filename, "file": f"{version_id}.{ext}", "sha1": digest,
             "skills": parsed["skills"], "text": parsed["text"], "uploaded_at": db.now()}
    db.kv_set("resume_versions", [*current, entry])
    return entry


def remove(version_id: str) -> bool:
    versions = all_versions()
    gone = next((v for v in versions if v["id"] == version_id), None)
    if not gone:
        return False
    (_folder() / gone["file"]).unlink(missing_ok=True)
    db.kv_set("resume_versions", [v for v in versions if v["id"] != version_id])
    with db.connect() as conn:  # jobs that picked it go back to the main resume
        conn.execute("UPDATE jobs SET resume_choice = '' WHERE resume_choice = ?", (version_id,))
    return True


def path(version_id: str) -> Path | None:
    version = get(version_id) if version_id else None
    if not version:
        return None
    file = _folder() / version["file"]
    return file if file.is_file() else None


def tag(version_id: str) -> str | None:
    """Same form as the main resume's tag in the history: 'file.pdf@1a2b3c4d'."""
    version = get(version_id)
    return f"{version['filename']}@{version['sha1'][:8]}" if version else None


def fit(job_skills: list[str]) -> list[dict[str, Any]]:
    """How many of the job's skills each resume names (implied ones count), best first."""
    if not job_skills:
        return []
    want = {s.lower() for s in job_skills}
    main = db.kv_get("resume") or {}
    rows = [("", "Main resume", main.get("filename") or "", main.get("skills") or [])]
    rows += [(v["id"], v["label"], v["filename"], v.get("skills") or []) for v in all_versions()]
    out = []
    for version_id, label, filename, skills in rows:
        have = {s.lower() for s in skills + implied(skills)}
        out.append({"id": version_id, "label": label, "filename": filename,
                    "covers": len(want & have), "of": len(want)})
    out.sort(key=lambda r: (-r["covers"], r["id"] != ""))  # a tie keeps the main resume first
    for i, row in enumerate(out):
        row["best"] = i == 0 and len(out) > 1 and row["covers"] > out[1]["covers"]
    return out

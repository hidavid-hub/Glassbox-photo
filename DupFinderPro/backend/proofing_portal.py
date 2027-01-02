"""Read-Only Local Client & Family Proofing Portal Engine (v9.26.0 — Zero-Cloud).

Security & Privacy Guarantees:
- 100% local, zero cloud uploads, zero external CDN dependencies.
- Strict path isolation: each tokenized session exposes ONLY an immutable
  allowlist of chosen photo paths mapped behind opaque IDs (`p0001`, ...).
  Client responses NEVER leak raw host filesystem paths.
- Optional PIN protection using per-session random salt + PBKDF2-HMAC-SHA256
  (100,000 iterations) verified via constant-time `hmac.compare_digest`.
- Strictly read-only on media & catalog files: reviewers can ONLY browse
  previews and submit favorites, 0–5 star votes, and short notes. Zero delete,
  vault, rename, or settings endpoints exist under `/proofing/*`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import base64
import hashlib
import hmac
import html as _html
import io
import json
import logging
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Any, Callable, Optional, Sequence

from PIL import Image, ImageOps

from backend.qr_svg import render_qr_data_uri
from backend.xmp_writer import write_xmp_metadata
from utils.image_io import open_image_safe

logger = logging.getLogger(__name__)

PROOFING_COOKIE_PREFIX = "gb_proof_"
DEFAULT_PROOFING_TTL_HOURS = 12.0
MIN_PROOFING_TTL_HOURS = 0.25
MAX_PROOFING_TTL_HOURS = 72.0
MAX_PROOFING_PHOTOS = 1000
MAX_NOTE_LEN = 500
MAX_REVIEWER_LEN = 80
_PIN_PBKDF2_ITERS = 100_000


def _hash_pin(pin: str, salt_hex: str) -> str:
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode("utf-8"),
        bytes.fromhex(salt_hex),
        _PIN_PBKDF2_ITERS,
    )
    return dk.hex()


def _hash_session_token(token: str) -> str:
    return f"sha256:{hashlib.sha256(token.encode('utf-8')).hexdigest()}"


def _normalize_canonical_path(raw: str) -> Optional[str]:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        resolved = str(Path(text).resolve())
    except OSError:
        return None
    return resolved


@dataclass
class ProofingVote:
    favorite: bool = False
    rating: int = 0
    note: str = ""
    reviewer: str = ""
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "favorite": bool(self.favorite),
            "rating": int(self.rating),
            "note": str(self.note),
            "reviewer": str(self.reviewer),
            "updated_at": float(self.updated_at),
        }


@dataclass
class ProofingSession:
    token: str
    title: str
    created_at: float
    expires_at: float
    allow_download: bool = False
    pin_salt: str = ""
    pin_hash: str = ""
    cookie_secret: str = ""
    active: bool = True
    photo_ids: list[str] = field(default_factory=list)
    id_to_path: dict[str, str] = field(default_factory=dict)
    votes: dict[str, ProofingVote] = field(default_factory=dict)

    @property
    def pin_required(self) -> bool:
        return bool(self.pin_hash and self.pin_salt)

    def is_expired(self, now: Optional[float] = None) -> bool:
        ts = time.time() if now is None else float(now)
        return ts >= self.expires_at

    def is_accessible(self, now: Optional[float] = None) -> bool:
        return bool(self.active) and not self.is_expired(now)

    def cookie_name(self) -> str:
        digest = hashlib.sha256(self.token.encode("utf-8")).hexdigest()[:12]
        return f"{PROOFING_COOKIE_PREFIX}{digest}"

    def make_unlock_cookie_value(self) -> str:
        mac = hmac.new(
            self.cookie_secret.encode("utf-8"),
            f"unlocked:{self.token}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return mac

    def verify_unlock_cookie(self, cookie_val: Optional[str]) -> bool:
        if not self.pin_required:
            return True
        if not cookie_val or not isinstance(cookie_val, str):
            return False
        expected = self.make_unlock_cookie_value()
        return hmac.compare_digest(cookie_val.strip(), expected)

    def verify_pin(self, candidate_pin: str) -> bool:
        if not self.pin_required:
            return True
        cleaned = str(candidate_pin or "").strip()
        if not cleaned:
            return False
        cand_hash = _hash_pin(cleaned, self.pin_salt)
        return hmac.compare_digest(cand_hash, self.pin_hash)

    def summary(self, base_url: str = "") -> dict[str, Any]:
        fav_count = sum(1 for v in self.votes.values() if v.favorite)
        rated_count = sum(1 for v in self.votes.values() if v.rating > 0)
        notes_count = sum(1 for v in self.votes.values() if v.note.strip())
        rel_url = f"/proofing/{self.token}"
        full_url = f"{base_url.rstrip('/')}{rel_url}" if base_url else rel_url
        qr_svg = render_qr_data_uri(full_url) if base_url else ""
        return {
            "token": self.token,
            "title": self.title,
            "photo_count": len(self.photo_ids),
            "pin_required": self.pin_required,
            "allow_download": bool(self.allow_download),
            "active": bool(self.active),
            "expired": self.is_expired(),
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "url": rel_url,
            "full_url": full_url,
            "qr_svg": qr_svg,
            "favorites_count": fav_count,
            "rated_count": rated_count,
            "notes_count": notes_count,
        }


class ProofingPortalManager:
    """Thread-safe manager for strictly isolated read-only proofing sessions."""

    def __init__(self, state_file: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, ProofingSession] = {}
        self._state_file = Path(state_file) if state_file is not None else None

    def create_session(
        self,
        title: str,
        paths: Sequence[str],
        *,
        pin: Optional[str] = None,
        ttl_hours: float = DEFAULT_PROOFING_TTL_HOURS,
        allow_download: bool = False,
        base_url: str = "",
    ) -> dict[str, Any]:
        clean_title = str(title or "").strip()[:120] or "GlassBox Photo Proofing"
        ttl = max(MIN_PROOFING_TTL_HOURS, min(MAX_PROOFING_TTL_HOURS, float(ttl_hours or DEFAULT_PROOFING_TTL_HOURS)))

        unique_paths: list[str] = []
        seen: set[str] = set()
        for raw in paths or []:
            canon = _normalize_canonical_path(raw)
            if not canon or canon in seen:
                continue
            if not os.path.isfile(canon):
                continue
            seen.add(canon)
            unique_paths.append(canon)
            if len(unique_paths) >= MAX_PROOFING_PHOTOS:
                break

        if not unique_paths:
            raise ValueError("At least one existing photo file is required to create a proofing session.")

        pin_clean = str(pin or "").strip()
        if pin_clean and (len(pin_clean) < 4 or len(pin_clean) > 16):
            raise ValueError("Optional PIN must be between 4 and 16 characters.")

        pin_salt = secrets.token_hex(16) if pin_clean else ""
        pin_hash = _hash_pin(pin_clean, pin_salt) if pin_clean else ""
        now = time.time()
        token = secrets.token_urlsafe(24)

        photo_ids: list[str] = []
        id_to_path: dict[str, str] = {}
        for idx, p in enumerate(unique_paths, start=1):
            pid = f"p{idx:04d}"
            photo_ids.append(pid)
            id_to_path[pid] = p

        sess = ProofingSession(
            token=token,
            title=clean_title,
            created_at=now,
            expires_at=now + ttl * 3600.0,
            allow_download=bool(allow_download),
            pin_salt=pin_salt,
            pin_hash=pin_hash,
            cookie_secret=secrets.token_hex(32),
            active=True,
            photo_ids=photo_ids,
            id_to_path=id_to_path,
        )

        with self._lock:
            self._sessions[token] = sess
            self._persist_feedback_snapshot()
        return sess.summary(base_url=base_url)

    def get_session(self, token: str) -> Optional[ProofingSession]:
        tok = str(token or "").strip()
        if not tok:
            return None
        with self._lock:
            # Constant-time scan over active session tokens to avoid timing leaks
            matched: Optional[ProofingSession] = None
            for k, s in self._sessions.items():
                if hmac.compare_digest(k, tok):
                    matched = s
            return matched

    def list_sessions(self, base_url: str = "") -> list[dict[str, Any]]:
        with self._lock:
            items = sorted(self._sessions.values(), key=lambda s: s.created_at, reverse=True)
            return [s.summary(base_url=base_url) for s in items]

    def revoke_session(self, token: str) -> bool:
        with self._lock:
            sess = self.get_session(token)
            if sess is None:
                return False
            sess.active = False
            self._persist_feedback_snapshot()
            return True

    def shutdown_all_sessions(self) -> int:
        """Mark all active proofing sessions inactive and persist the snapshot cleanly."""
        with self._lock:
            closed = 0
            for sess in self._sessions.values():
                if sess.active:
                    sess.active = False
                    closed += 1
            self._persist_feedback_snapshot()
            return closed

    def get_photo_path(self, token: str, photo_id: str) -> Optional[str]:
        pid = str(photo_id or "").strip()
        with self._lock:
            sess = self.get_session(token)
            if sess is None or not sess.is_accessible():
                return None
            return sess.id_to_path.get(pid)

    def list_client_items(self, token: str) -> list[dict[str, Any]]:
        """Return strictly sanitized client items (opaque photo_id + basename only, zero host paths)."""
        with self._lock:
            sess = self.get_session(token)
            if sess is None or not sess.is_accessible():
                return []
            out: list[dict[str, Any]] = []
            for pid in sess.photo_ids:
                real_path = sess.id_to_path.get(pid)
                if not real_path:
                    continue
                vote = sess.votes.get(pid)
                out.append(
                    {
                        "photo_id": pid,
                        "filename": os.path.basename(real_path),
                        "thumb_url": f"/proofing/{sess.token}/api/thumb/{pid}",
                        "vote": vote.to_dict() if vote else ProofingVote().to_dict(),
                    }
                )
            return out

    def record_vote(
        self,
        token: str,
        photo_id: str,
        *,
        favorite: Optional[bool] = None,
        rating: Optional[int] = None,
        note: Optional[str] = None,
        reviewer: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        pid = str(photo_id or "").strip()
        with self._lock:
            sess = self.get_session(token)
            if sess is None or not sess.is_accessible():
                return None
            if pid not in sess.id_to_path:
                return None
            cur = sess.votes.get(pid) or ProofingVote()
            if favorite is not None:
                cur.favorite = bool(favorite)
            if rating is not None:
                cur.rating = max(0, min(5, int(rating)))
            if note is not None:
                cur.note = str(note).strip()[:MAX_NOTE_LEN]
            if reviewer is not None:
                cur.reviewer = str(reviewer).strip()[:MAX_REVIEWER_LEN]
            cur.updated_at = time.time()
            sess.votes[pid] = cur
            self._persist_feedback_snapshot()
            return {"photo_id": pid, "vote": cur.to_dict()}

    def get_feedback_for_desktop(self, token: str) -> Optional[dict[str, Any]]:
        """Desktop-only view mapping opaque proofing votes back to real host paths."""
        with self._lock:
            sess = self.get_session(token)
            if sess is None:
                return None
            items: list[dict[str, Any]] = []
            for pid in sess.photo_ids:
                real_path = sess.id_to_path.get(pid, "")
                vote = sess.votes.get(pid)
                items.append(
                    {
                        "photo_id": pid,
                        "path": real_path,
                        "filename": os.path.basename(real_path),
                        "vote": vote.to_dict() if vote else ProofingVote().to_dict(),
                    }
                )
            return {
                "session": sess.summary(),
                "items": items,
            }

    def sync_feedback_to_xmp(
        self,
        token: str,
        *,
        naming: str = "darktable",
        apply_favorites_tag: bool = True,
        apply_ratings: bool = True,
        apply_notes: bool = True,
        dry_run: bool = False,
        photo_ids: Optional[list[str]] = None,
        is_path_protected: Optional[Callable[[str], bool]] = None,
    ) -> Optional[dict[str, Any]]:
        """Non-destructively sync client proofing favorites, ratings & notes to .xmp sidecars."""
        allowed_ids: Optional[set[str]] = (
            {str(pid).strip() for pid in photo_ids if str(pid).strip()}
            if photo_ids is not None
            else None
        )
        with self._lock:
            sess = self.get_session(token)
            if sess is None:
                return None
            targets: list[tuple[str, str, ProofingVote]] = []
            for pid in sess.photo_ids:
                if allowed_ids is not None and pid not in allowed_ids:
                    continue
                vote = sess.votes.get(pid)
                if not vote:
                    continue
                if not (vote.favorite or vote.rating > 0 or vote.note.strip()):
                    continue
                real_path = sess.id_to_path.get(pid)
                if real_path and os.path.isfile(real_path):
                    targets.append((pid, real_path, vote))

        synced: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for pid, real_path, vote in targets:
            rating_val: Optional[int] = int(vote.rating) if (apply_ratings and vote.rating > 0) else None
            tags_to_add: list[str] = []
            label_val: Optional[str] = None
            if apply_favorites_tag and vote.favorite:
                tags_to_add.append("GlassBox|Proofing|Favorite")
                label_val = "Green"
            note_text = vote.note.strip() if (apply_notes and vote.note.strip()) else ""
            if note_text and vote.reviewer.strip():
                desc_val: Optional[str] = f"[{vote.reviewer.strip()}] {note_text}"
            elif note_text:
                desc_val = note_text
            else:
                desc_val = None

            if rating_val is None and not tags_to_add and label_val is None and desc_val is None:
                continue

            if callable(is_path_protected) and is_path_protected(real_path):
                skipped.append({"photo_id": pid, "path": real_path, "error": "Protected reference folder"})
                continue

            entry = {
                "photo_id": pid,
                "path": real_path,
                "favorite": bool(vote.favorite),
                "rating": rating_val,
                "label": label_val,
                "tags_added": tags_to_add,
                "description": desc_val,
            }
            if dry_run:
                synced.append(entry)
                continue

            try:
                kwargs: dict[str, Any] = {"naming": naming}
                if rating_val is not None:
                    kwargs["rating"] = rating_val
                if label_val is not None:
                    kwargs["label"] = label_val
                if desc_val is not None:
                    kwargs["description"] = desc_val
                if tags_to_add:
                    kwargs["add_tags"] = tags_to_add
                xmp_res = write_xmp_metadata(real_path, **kwargs)
                if isinstance(xmp_res, dict):
                    xmp_path = str(xmp_res.get("sidecar_path") or xmp_res.get("xmp_path") or "")
                    synced.append(
                        {
                            **entry,
                            "xmp_path": xmp_path,
                            "final_rating": xmp_res.get("rating"),
                            "final_label": xmp_res.get("label"),
                            "final_title": xmp_res.get("title"),
                            "final_description": xmp_res.get("description"),
                            "final_tags": xmp_res.get("tags"),
                        }
                    )
                else:
                    synced.append({**entry, "xmp_path": str(xmp_res)})
            except Exception as exc:
                skipped.append({"photo_id": pid, "path": real_path, "error": str(exc)})

        return {
            "token": token,
            "dry_run": bool(dry_run),
            "synced_count": len(synced),
            "skipped_count": len(skipped),
            "synced": synced,
            "skipped": skipped,
        }

    def export_offline_proofing_html(
        self,
        token: str,
        output_path: Path,
        *,
        max_dim: int = 960,
    ) -> Optional[dict[str, Any]]:
        """Generate a 100% self-contained offline HTML proofing file (zero host paths)."""
        with self._lock:
            sess = self.get_session(token)
            if sess is None:
                return None
            title = sess.title
            pids = list(sess.photo_ids)
            votes_copy = {pid: (sess.votes[pid].to_dict() if pid in sess.votes else ProofingVote().to_dict()) for pid in pids}
            basenames = {pid: os.path.basename(sess.id_to_path[pid]) for pid in pids if pid in sess.id_to_path}

        embedded_items: list[dict[str, Any]] = []
        for pid in pids:
            jpeg_bytes = self.render_thumb_jpeg(token, pid, max_dim=max_dim)
            if not jpeg_bytes:
                continue
            data_uri = "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode("ascii")
            embedded_items.append(
                {
                    "photo_id": pid,
                    "filename": basenames.get(pid, f"{pid}.jpg"),
                    "data_uri": data_uri,
                    "vote": votes_copy.get(pid, ProofingVote().to_dict()),
                }
            )

        safe_title = _html.escape(title)
        # Escape HTML-significant characters inside JSON script payload to prevent </script> breakout XSS
        safe_json = (
            json.dumps(
                {"session_token_hint": token[:8], "title": title, "items": embedded_items},
                ensure_ascii=False,
            )
            .replace("<", "\\u003c")
            .replace(">", "\\u003e")
            .replace("&", "\\u0026")
        )

        html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_title} — Offline Proofing Package</title>
  <style>
    body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #11161f; color: #edf2f7; }}
    .hdr {{ padding: 14px 22px; background: #18202c; border-bottom: 1px solid #263143; display: flex; flex-wrap: wrap; gap: 12px; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 10; }}
    .hdr h1 {{ margin: 0; font-size: 18px; }}
    .sub {{ font-size: 12px; color: #9aa7bd; }}
    .actions {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }}
    .reviewer {{ padding: 6px 10px; border-radius: 7px; border: 1px solid #334155; background: #0f141c; color: #fff; font-size: 12.5px; }}
    .export-btn {{ border: none; border-radius: 8px; background: #3b82f6; color: #fff; font-weight: 600; padding: 8px 14px; cursor: pointer; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 14px; padding: 20px 22px; }}
    .card {{ background: #18202c; border: 1px solid #263143; border-radius: 10px; overflow: hidden; display: flex; flex-direction: column; }}
    .card.is-fav {{ border-color: #ef4444; }}
    .thumb {{ position: relative; aspect-ratio: 4 / 3; background: #0c1017; }}
    .thumb img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
    .fav {{ position: absolute; top: 8px; right: 8px; width: 32px; height: 32px; border-radius: 50%; border: 1px solid rgba(255,255,255,0.25); background: rgba(15,23,42,0.75); color: #cbd5e1; font-size: 16px; cursor: pointer; }}
    .fav.active {{ background: #ef4444; border-color: #ef4444; color: #fff; }}
    .body {{ padding: 10px 12px; display: flex; flex-direction: column; gap: 7px; }}
    .fname {{ font-size: 12px; font-weight: 600; color: #cbd5e1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .stars {{ display: flex; gap: 3px; }}
    .star {{ border: none; background: transparent; color: #475569; font-size: 16px; cursor: pointer; padding: 0 2px; }}
    .star.active {{ color: #f59e0b; }}
    .note {{ width: 100%; box-sizing: border-box; padding: 6px 8px; border-radius: 6px; border: 1px solid #2b3648; background: #0f141c; color: #fff; font-size: 12px; }}
  </style>
</head>
<body>
  <header class="hdr">
    <div>
      <h1>{safe_title}</h1>
      <div class="sub">100% Offline Proofing Package &middot; {len(embedded_items)} Photos &middot; GlassBox Photo</div>
    </div>
    <div class="actions">
      <input type="text" id="off-reviewer" class="reviewer" maxlength="80" placeholder="Your name (optional)" />
      <button type="button" id="off-export-json" class="export-btn">Export Feedback JSON</button>
    </div>
  </header>
  <main class="grid" id="off-grid"></main>
  <script id="proofing-data" type="application/json">{safe_json}</script>
  <script>
    (function () {{
      const payload = JSON.parse(document.getElementById("proofing-data").textContent || "{{}}");
      const items = Array.isArray(payload.items) ? payload.items : [];
      const grid = document.getElementById("off-grid");
      const reviewerEl = document.getElementById("off-reviewer");
      function esc(s) {{ return String(s || "").replace(/[&<>"']/g, (c) => ({{ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }}[c])); }}
      function render() {{
        grid.innerHTML = items.map((it) => {{
          const v = it.vote || {{}};
          const r = Number(v.rating || 0);
          const stars = [1,2,3,4,5].map((n) => '<button type="button" class="star' + (n <= r ? ' active' : '') + '" data-star="' + n + '">&#9733;</button>').join('');
          return '<article class="card' + (v.favorite ? ' is-fav' : '') + '" data-pid="' + esc(it.photo_id) + '">' +
            '<div class="thumb"><img src="' + it.data_uri + '" alt="' + esc(it.filename) + '" />' +
            '<button type="button" class="fav' + (v.favorite ? ' active' : '') + '" data-fav="1">&#9829;</button></div>' +
            '<div class="body"><div class="fname">' + esc(it.filename) + '</div><div class="stars">' + stars + '</div>' +
            '<input type="text" class="note" data-note="1" maxlength="500" placeholder="Add a note..." value="' + esc(v.note || '') + '" /></div></article>';
        }}).join('');
      }}
      grid.addEventListener("click", (e) => {{
        const card = e.target.closest(".card[data-pid]"); if (!card) return;
        const item = items.find((x) => x.photo_id === card.dataset.pid); if (!item) return;
        item.vote = item.vote || {{}};
        if (e.target.closest("[data-fav]")) {{ item.vote.favorite = !item.vote.favorite; render(); return; }}
        const sb = e.target.closest("[data-star]");
        if (sb) {{ const n = Number(sb.dataset.star || 0); item.vote.rating = item.vote.rating === n ? 0 : n; render(); }}
      }});
      grid.addEventListener("input", (e) => {{
        const inp = e.target.closest("[data-note]"); if (!inp) return;
        const card = inp.closest(".card[data-pid]"); if (!card) return;
        const item = items.find((x) => x.photo_id === card.dataset.pid); if (!item) return;
        item.vote = item.vote || {{}}; item.vote.note = inp.value;
      }});
      document.getElementById("off-export-json").addEventListener("click", () => {{
        const reviewer = reviewerEl ? reviewerEl.value.trim() : "";
        const out = {{
          schema: "glassbox_proofing_feedback_v1",
          session_token_hint: payload.session_token_hint || "",
          reviewer,
          votes: items.map((it) => ({{ photo_id: it.photo_id, filename: it.filename, favorite: Boolean(it.vote && it.vote.favorite), rating: Number((it.vote && it.vote.rating) || 0), note: String((it.vote && it.vote.note) || "") }}))
        }};
        const blob = new Blob([JSON.stringify(out, null, 2)], {{ type: "application/json" }});
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "proofing_feedback_" + (payload.session_token_hint || "export") + ".json";
        a.click();
      }});
      render();
    }})();
  </script>
</body>
</html>
"""
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_file.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(html_doc, encoding="utf-8")
        os.replace(tmp, out_file)
        return {
            "token": token,
            "path": str(out_file),
            "filename": out_file.name,
            "photo_count": len(embedded_items),
            "size_bytes": out_file.stat().st_size,
        }

    def import_offline_feedback_json(
        self,
        token: str,
        payload: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        """Safely import reviewer feedback JSON strictly against allowlisted session photo_ids."""
        if not isinstance(payload, dict):
            raise ValueError("Feedback payload must be a JSON object.")
        raw_votes = payload.get("votes")
        if not isinstance(raw_votes, list):
            raise ValueError("Feedback payload must contain a 'votes' list.")
        default_reviewer = str(payload.get("reviewer") or "").strip()[:MAX_REVIEWER_LEN]

        imported = 0
        ignored = 0
        with self._lock:
            sess = self.get_session(token)
            if sess is None:
                return None
            for entry in raw_votes[:MAX_PROOFING_PHOTOS]:
                if not isinstance(entry, dict):
                    ignored += 1
                    continue
                pid = str(entry.get("photo_id") or "").strip()
                if pid not in sess.id_to_path:
                    ignored += 1
                    continue
                fav = bool(entry.get("favorite", False))
                try:
                    rating = max(0, min(5, int(entry.get("rating", 0) or 0)))
                except (TypeError, ValueError):
                    rating = 0
                note = str(entry.get("note") or "").strip()[:MAX_NOTE_LEN]
                rev = str(entry.get("reviewer") or default_reviewer).strip()[:MAX_REVIEWER_LEN]
                sess.votes[pid] = ProofingVote(
                    favorite=fav,
                    rating=rating,
                    note=note,
                    reviewer=rev,
                    updated_at=time.time(),
                )
                imported += 1
            self._persist_feedback_snapshot()

        return {
            "token": token,
            "imported_count": imported,
            "ignored_count": ignored,
        }

    def render_thumb_jpeg(self, token: str, photo_id: str, max_dim: int = 960) -> Optional[bytes]:
        from utils.helpers import win_long_path

        real_path = self.get_photo_path(token, photo_id)
        if not real_path or not os.path.isfile(win_long_path(real_path)):
            return None
        bounded = max(160, min(1600, int(max_dim or 960)))
        try:
            with open_image_safe(win_long_path(real_path), max_dim=bounded) as img:
                try:
                    img = ImageOps.exif_transpose(img)
                except Exception:
                    pass
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.thumbnail((bounded, bounded), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=84, optimize=True)
                return buf.getvalue()
        except Exception as exc:
            logger.debug("Proofing thumb failed for %s: %s", photo_id, exc)
            return None

    def _persist_feedback_snapshot(self) -> None:
        if self._state_file is None:
            return
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            payload: dict[str, Any] = {}
            for tok, s in self._sessions.items():
                digest = hashlib.sha256(tok.encode("utf-8")).hexdigest()
                payload[f"sha256:{digest}"] = {
                    "token_sha256": digest,
                    "title": s.title,
                    "active": s.active,
                    "created_at": s.created_at,
                    "expires_at": s.expires_at,
                    "votes": {pid: v.to_dict() for pid, v in s.votes.items()},
                }
            tmp = self._state_file.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self._state_file)
        except OSError as exc:
            logger.debug("Could not persist proofing snapshot: %s", exc)

    def load_feedback_snapshot(self) -> dict[str, Any]:
        """Read persisted snapshot, normalizing both hashed (sha256:<hex>) and legacy plaintext keys."""
        if self._state_file is None or not self._state_file.is_file():
            return {}
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("Could not load proofing snapshot: %s", exc)
            return {}
        if not isinstance(raw, dict):
            return {}
        normalized: dict[str, Any] = {}
        for key, entry in raw.items():
            if not isinstance(entry, dict):
                continue
            k_str = str(key)
            if k_str.startswith("sha256:"):
                norm_key = k_str
            elif isinstance(entry.get("token_sha256"), str) and entry["token_sha256"].strip():
                norm_key = f"sha256:{entry['token_sha256'].strip()}"
            else:
                norm_key = _hash_session_token(k_str)
            normalized[norm_key] = entry
        return normalized


def render_proofing_client_js() -> str:
    """Zero-build, CSP-safe client JS for the /proofing/<token> interactive gallery."""
    return r"""(function () {
  const grid = document.getElementById("proof-grid");
  if (!grid) return;
  const token = grid.dataset.token || "";
  const base = "/proofing/" + encodeURIComponent(token);
  const reviewerInput = document.getElementById("proof-reviewer-name");
  const statsEl = document.getElementById("proof-stats");
  const filterBar = document.getElementById("proof-filters");
  const lightbox = document.getElementById("proof-lightbox");
  const lbImg = document.getElementById("proof-lb-img");
  const lbTitle = document.getElementById("proof-lb-title");
  const lbClose = document.getElementById("proof-lb-close");
  let items = [];
  let activeFilter = "all";

  try {
    if (reviewerInput) {
      reviewerInput.value = localStorage.getItem("gb_proof_reviewer") || "";
      reviewerInput.addEventListener("input", () => {
        try { localStorage.setItem("gb_proof_reviewer", reviewerInput.value.trim()); } catch (_) {}
      });
    }
  } catch (_) {}

  function esc(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function updateStats() {
    if (!statsEl) return;
    const favs = items.filter((it) => it.vote && it.vote.favorite).length;
    const rated = items.filter((it) => it.vote && it.vote.rating > 0).length;
    const noted = items.filter((it) => it.vote && it.vote.note && it.vote.note.trim()).length;
    statsEl.textContent = items.length + " photos \u00b7 \u2665 " + favs + " favorites \u00b7 \u2605 " + rated + " rated \u00b7 " + noted + " notes";
  }

  async function saveVote(photoId, patch) {
    const reviewer = reviewerInput ? reviewerInput.value.trim() : "";
    const body = Object.assign({}, patch);
    if (reviewer) body.reviewer = reviewer;
    const res = await fetch(base + "/api/vote/" + encodeURIComponent(photoId), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) return null;
    const data = await res.json();
    const target = items.find((it) => it.photo_id === photoId);
    if (target && data && data.vote) {
      target.vote = data.vote;
    }
    updateStats();
    return data;
  }

  function render() {
    const visible = items.filter((it) => {
      const v = it.vote || {};
      if (activeFilter === "favorites") return Boolean(v.favorite);
      if (activeFilter === "rated") return Number(v.rating || 0) > 0;
      if (activeFilter === "notes") return Boolean(v.note && v.note.trim());
      return true;
    });
    updateStats();
    if (!visible.length) {
      grid.innerHTML = '<div class="empty-msg">No photos match this filter yet.</div>';
      return;
    }
    grid.innerHTML = visible.map((it) => {
      const v = it.vote || {};
      const rating = Number(v.rating || 0);
      const hasNote = Boolean(v.note && v.note.trim());
      const badges =
        (rating > 0 ? '<span class="tile-pill is-star">\u2605 ' + rating + '</span>' : "") +
        (hasNote ? '<span class="tile-pill is-note">\uD83D\uDCAC</span>' : "");
      return (
        '<article class="card' + (v.favorite ? " is-fav" : "") + '" data-pid="' + esc(it.photo_id) + '">' +
          '<div class="thumb-wrap" data-open-lb="1">' +
            '<img src="' + esc(it.thumb_url) + '?size=480" alt="' + esc(it.filename) + '" loading="lazy" />' +
            '<button type="button" class="fav-btn' + (v.favorite ? " active" : "") + '" data-fav="1" aria-label="Toggle Favorite">\u2665</button>' +
            (badges ? '<div class="tile-badges">' + badges + '</div>' : '') +
          '</div>' +
        '</article>'
      );
    }).join("");
  }

  let visibleList = [];
  let lbIndex = -1;
  const lbFavBtn = document.getElementById("proof-lb-fav");
  const lbStarsEl = document.getElementById("proof-lb-stars");
  const lbNoteEl = document.getElementById("proof-lb-note");
  const lbPrevBtn = document.getElementById("proof-lb-prev");
  const lbNextBtn = document.getElementById("proof-lb-next");
  const lbStage = document.getElementById("proof-lb-stage");

  function getVisibleItems() {
    return items.filter((it) => {
      const v = it.vote || {};
      if (activeFilter === "favorites") return Boolean(v.favorite);
      if (activeFilter === "rated") return Number(v.rating || 0) > 0;
      if (activeFilter === "notes") return Boolean(v.note && v.note.trim());
      return true;
    });
  }

  function renderLightbox() {
    if (!lightbox || lbIndex < 0 || lbIndex >= visibleList.length) return;
    const item = visibleList[lbIndex];
    const v = item.vote || {};
    const rating = Number(v.rating || 0);
    if (lbImg) lbImg.src = item.thumb_url + "?size=1600";
    if (lbTitle) lbTitle.textContent = (lbIndex + 1) + " / " + visibleList.length + " · " + item.filename;
    if (lbFavBtn) {
      lbFavBtn.classList.toggle("active", Boolean(v.favorite));
      lbFavBtn.textContent = v.favorite ? "\u2665 Favorited" : "\u2661 Favorite";
    }
    if (lbStarsEl) {
      lbStarsEl.innerHTML = [1, 2, 3, 4, 5].map((n) =>
        '<button type="button" class="lb-star' + (n <= rating ? " active" : "") + '" data-lb-star="' + n + '">\u2605</button>'
      ).join("");
    }
    if (lbNoteEl && document.activeElement !== lbNoteEl) {
      lbNoteEl.value = v.note || "";
    }
    if (lbPrevBtn) lbPrevBtn.disabled = lbIndex <= 0;
    if (lbNextBtn) lbNextBtn.disabled = lbIndex >= visibleList.length - 1;
  }

  function openLightboxFor(pid) {
    visibleList = getVisibleItems();
    lbIndex = visibleList.findIndex((it) => it.photo_id === pid);
    if (lbIndex < 0) return;
    document.documentElement.classList.add("lb-open");
    document.body.classList.add("lb-open");
    lightbox.classList.remove("hidden");
    renderLightbox();
  }

  function closeLightbox() {
    if (!lightbox) return;
    lightbox.classList.add("hidden");
    document.documentElement.classList.remove("lb-open");
    document.body.classList.remove("lb-open");
    lbIndex = -1;
    render();
  }

  grid.addEventListener("click", async (e) => {
    const card = e.target.closest(".card[data-pid]");
    if (!card) return;
    const pid = card.dataset.pid;
    const item = items.find((it) => it.photo_id === pid);
    if (!item) return;

    const favBtn = e.target.closest("[data-fav]");
    if (favBtn) {
      e.stopPropagation();
      const nextFav = !(item.vote && item.vote.favorite);
      await saveVote(pid, { favorite: nextFav });
      render();
      return;
    }

    if (e.target.closest("[data-open-lb]")) {
      openLightboxFor(pid);
    }
  });

  if (lbFavBtn) {
    lbFavBtn.addEventListener("click", async () => {
      const item = visibleList[lbIndex];
      if (!item) return;
      await saveVote(item.photo_id, { favorite: !(item.vote && item.vote.favorite) });
      renderLightbox();
      updateStats();
    });
  }
  if (lbStarsEl) {
    lbStarsEl.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-lb-star]");
      const item = visibleList[lbIndex];
      if (!btn || !item) return;
      const val = Number(btn.dataset.lbStar || 0);
      const cur = Number((item.vote && item.vote.rating) || 0);
      await saveVote(item.photo_id, { rating: cur === val ? 0 : val });
      renderLightbox();
      updateStats();
    });
  }
  if (lbNoteEl) {
    lbNoteEl.addEventListener("change", async () => {
      const item = visibleList[lbIndex];
      if (!item) return;
      await saveVote(item.photo_id, { note: lbNoteEl.value });
      updateStats();
    });
  }
  if (lbPrevBtn) {
    lbPrevBtn.addEventListener("click", () => {
      if (lbIndex > 0) { lbIndex -= 1; renderLightbox(); }
    });
  }
  if (lbNextBtn) {
    lbNextBtn.addEventListener("click", () => {
      if (lbIndex < visibleList.length - 1) { lbIndex += 1; renderLightbox(); }
    });
  }
  if (lbStage) {
    let sx = 0, sy = 0;
    lbStage.addEventListener("touchstart", (e) => {
      if (e.touches && e.touches.length === 1) { sx = e.touches[0].clientX; sy = e.touches[0].clientY; }
    }, { passive: true });
    lbStage.addEventListener("touchend", (e) => {
      if (!e.changedTouches || !e.changedTouches.length) return;
      const dx = e.changedTouches[0].clientX - sx;
      const dy = e.changedTouches[0].clientY - sy;
      if (Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(dy) * 1.4) {
        if (dx < 0 && lbIndex < visibleList.length - 1) { lbIndex += 1; renderLightbox(); }
        else if (dx > 0 && lbIndex > 0) { lbIndex -= 1; renderLightbox(); }
      }
    }, { passive: true });
  }

  if (filterBar) {
    filterBar.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-filter]");
      if (!btn) return;
      activeFilter = btn.dataset.filter || "all";
      filterBar.querySelectorAll("[data-filter]").forEach((b) => b.classList.toggle("active", b === btn));
      render();
    });
  }

  if (lbClose && lightbox) {
    lbClose.addEventListener("click", closeLightbox);
    document.addEventListener("keydown", (e) => {
      if (lightbox.classList.contains("hidden")) return;
      if (e.key === "Escape") closeLightbox();
      else if (e.key === "ArrowLeft" && lbIndex > 0) { lbIndex -= 1; renderLightbox(); }
      else if (e.key === "ArrowRight" && lbIndex < visibleList.length - 1) { lbIndex += 1; renderLightbox(); }
    });
  }

  fetch(base + "/api/items")
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error("HTTP " + r.status))))
    .then((data) => {
      items = Array.isArray(data.items) ? data.items : [];
      render();
    })
    .catch(() => {
      grid.innerHTML = '<div class="empty-msg">Could not load proofing gallery.</div>';
    });
})();
"""


def render_proofing_client_css() -> str:
    """External strict-CSP stylesheet served at `/proofing/<token>/style.css` (zero unsafe-inline)."""
    return """* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
html { margin: 0; padding: 0; overflow-x: clip; background: #0b1120; }
body { margin: 0; padding: 0; min-height: 100dvh; overflow-x: clip; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif; background: #0b1120; color: #f1f5f9; }
html.lb-open, body.lb-open { overflow: hidden !important; overscroll-behavior: none; }
.hidden { display: none !important; }
.m-shell { min-height: 100dvh; display: flex; flex-direction: column; padding-bottom: env(safe-area-inset-bottom, 12px); }
.m-header { position: sticky; top: 0; z-index: 20; display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: calc(10px + env(safe-area-inset-top, 0px)) 12px 10px; background: rgba(11, 17, 32, 0.92); backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px); border-bottom: 1px solid rgba(148, 163, 184, 0.14); }
.m-brand { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1; }
.m-brand-title { font-size: 15px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.m-pill { font-size: 11px; font-weight: 600; color: #94a3b8; background: rgba(30, 41, 59, 0.9); border: 1px solid rgba(148, 163, 184, 0.18); padding: 3px 8px; border-radius: 999px; white-space: nowrap; flex-shrink: 0; }
.m-name-input { width: 120px; padding: 6px 10px; border-radius: 999px; border: 1px solid rgba(148, 163, 184, 0.22); background: rgba(15, 23, 42, 0.9); color: #f8fafc; font-size: 14px; flex-shrink: 0; }
.m-filters { display: flex; gap: 8px; padding: 10px 12px; overflow-x: auto; scrollbar-width: none; background: #0b1120; }
.m-filters::-webkit-scrollbar { display: none; }
.m-chip { border: 1px solid rgba(148, 163, 184, 0.2); background: rgba(30, 41, 59, 0.65); color: #cbd5e1; padding: 7px 14px; border-radius: 999px; font-size: 13px; font-weight: 600; cursor: pointer; white-space: nowrap; flex-shrink: 0; }
.m-chip.active { background: #3b82f6; border-color: #3b82f6; color: #fff; }
.m-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 3px; padding: 0 3px 16px; }
@media (min-width: 640px) { .m-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; padding: 0 12px 20px; } }
@media (min-width: 1024px) { .m-grid { grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; padding: 0 20px 28px; } }
.empty-msg { grid-column: 1 / -1; text-align: center; padding: 48px 16px; color: #94a3b8; font-size: 14px; }
.card { position: relative; border-radius: 4px; overflow: hidden; background: #0f172a; }
@media (min-width: 640px) { .card { border-radius: 10px; } }
.card.is-fav { box-shadow: inset 0 0 0 2px #ef4444; }
.thumb-wrap { position: relative; aspect-ratio: 1 / 1; background: #0f172a; cursor: pointer; overflow: hidden; }
.thumb-wrap img { width: 100%; height: 100%; object-fit: cover; display: block; }
.fav-btn { position: absolute; top: 6px; right: 6px; width: 30px; height: 30px; border-radius: 50%; border: 1px solid rgba(255,255,255,0.28); background: rgba(11, 17, 32, 0.65); color: #e2e8f0; font-size: 15px; cursor: pointer; display: flex; align-items: center; justify-content: center; }
.fav-btn.active { background: #ef4444; border-color: #ef4444; color: #fff; }
.tile-badges { position: absolute; left: 6px; bottom: 6px; display: flex; gap: 4px; pointer-events: none; }
.tile-pill { padding: 2px 6px; border-radius: 999px; font-size: 11px; font-weight: 700; background: rgba(11, 17, 32, 0.78); color: #f8fafc; }
.tile-pill.is-star { color: #fbbf24; }
.m-loupe { position: fixed; inset: 0; z-index: 50; background: #050912; display: flex; flex-direction: column; padding-top: env(safe-area-inset-top, 0px); padding-bottom: env(safe-area-inset-bottom, 0px); }
.m-loupe-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 14px; border-bottom: 1px solid rgba(148, 163, 184, 0.14); }
.m-loupe-title { font-size: 13px; font-weight: 600; color: #e2e8f0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.m-btn { border: 1px solid rgba(148, 163, 184, 0.25); background: rgba(30, 41, 59, 0.85); color: #fff; border-radius: 999px; padding: 7px 14px; font-size: 13px; font-weight: 600; cursor: pointer; flex-shrink: 0; }
.m-loupe-stage { position: relative; flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center; overflow: hidden; padding: 8px; }
.m-loupe-stage img { max-width: 100%; max-height: 100%; object-fit: contain; border-radius: 6px; user-select: none; }
.m-nav-btn { position: absolute; top: 50%; transform: translateY(-50%); width: 40px; height: 40px; border-radius: 50%; border: 1px solid rgba(255,255,255,0.2); background: rgba(11, 17, 32, 0.62); color: #fff; font-size: 24px; line-height: 1; cursor: pointer; display: flex; align-items: center; justify-content: center; }
.m-nav-btn.is-prev { left: 10px; }
.m-nav-btn.is-next { right: 10px; }
.m-nav-btn:disabled { opacity: 0.22; pointer-events: none; }
.m-loupe-dock { padding: 10px 14px 14px; background: rgba(15, 23, 42, 0.96); border-top: 1px solid rgba(148, 163, 184, 0.16); display: flex; flex-direction: column; gap: 10px; }
.m-dock-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.m-fav-pill { border: 1px solid rgba(148, 163, 184, 0.25); background: rgba(30, 41, 59, 0.9); color: #f1f5f9; border-radius: 999px; padding: 9px 16px; font-size: 14px; font-weight: 700; cursor: pointer; }
.m-fav-pill.active { background: #ef4444; border-color: #ef4444; color: #fff; }
.m-stars { display: flex; gap: 4px; }
.lb-star { border: none; background: transparent; color: #475569; font-size: 26px; line-height: 1; padding: 4px; cursor: pointer; }
.lb-star.active { color: #fbbf24; }
.m-note-input { width: 100%; padding: 10px 12px; border-radius: 10px; border: 1px solid rgba(148, 163, 184, 0.24); background: #0b1120; color: #f8fafc; font-size: 16px; }
.gate-card { max-width: 380px; margin: 12vh auto; padding: 24px; background: #161f2e; border: 1px solid #263348; border-radius: 16px; }
.gate-card h1 { margin: 0 0 8px; font-size: 19px; }
.gate-card .sub { margin: 0 0 16px; color: #94a3b8; font-size: 13.5px; }
.gate-card input { width: 100%; padding: 12px 14px; border-radius: 10px; border: 1px solid #334155; background: #0b111b; color: #fff; font-size: 16px; margin-bottom: 12px; }
.gate-card button { width: 100%; padding: 12px; border: none; border-radius: 10px; background: #3b82f6; color: #fff; font-size: 15px; font-weight: 600; cursor: pointer; }
"""


def render_proofing_shell_html(session: ProofingSession, unlocked: bool) -> str:
    """Zero-cloud, XSS-escaped read-only HTML shell for `/proofing/<token>` (matches Mobile Companion layout)."""
    safe_title = _html.escape(session.title)
    safe_token = _html.escape(session.token)
    count = len(session.photo_ids)
    is_locked = session.pin_required and not unlocked
    body = (
        f"""
        <main class="gate-card">
          <h1>{safe_title}</h1>
          <p class="sub">Read-only local proofing gallery ({count} photos). Enter PIN to continue.</p>
          <form method="post" action="/proofing/{safe_token}/unlock" id="pin-form">
            <input type="password" name="pin" id="pin-input" placeholder="Enter PIN" autocomplete="off" required />
            <button type="submit">Unlock Gallery</button>
          </form>
        </main>
        """
        if is_locked
        else f"""
        <div class="m-shell">
          <header class="m-header">
            <div class="m-brand">
              <span class="m-brand-title">{safe_title}</span>
              <span class="m-pill" id="proof-stats">{count} photos</span>
            </div>
            <input type="text" id="proof-reviewer-name" class="m-name-input" maxlength="80" placeholder="Your name" aria-label="Your name" />
          </header>
          <div class="m-filters" id="proof-filters" role="group" aria-label="Filter Photos">
            <button type="button" class="m-chip active" data-filter="all">All</button>
            <button type="button" class="m-chip" data-filter="favorites">&#9829; Favorites</button>
            <button type="button" class="m-chip" data-filter="rated">&#9733; Rated</button>
            <button type="button" class="m-chip" data-filter="notes">&#128172; Notes</button>
          </div>
          <main class="m-grid" id="proof-grid" data-token="{safe_token}"></main>
        </div>
        <div class="m-loupe hidden" id="proof-lightbox" role="dialog" aria-modal="true">
          <div class="m-loupe-top">
            <span class="m-loupe-title" id="proof-lb-title"></span>
            <button type="button" id="proof-lb-close" class="m-btn">Close</button>
          </div>
          <div class="m-loupe-stage" id="proof-lb-stage">
            <button type="button" class="m-nav-btn is-prev" id="proof-lb-prev" aria-label="Previous">&#8249;</button>
            <img id="proof-lb-img" alt="Preview" />
            <button type="button" class="m-nav-btn is-next" id="proof-lb-next" aria-label="Next">&#8250;</button>
          </div>
          <div class="m-loupe-dock">
            <div class="m-dock-row">
              <button type="button" class="m-fav-pill" id="proof-lb-fav">&#9825; Favorite</button>
              <div class="m-stars" id="proof-lb-stars"></div>
            </div>
            <input type="text" class="m-note-input" id="proof-lb-note" maxlength="500" placeholder="Add a note (e.g. Print 20x30)..." />
          </div>
        </div>
        <script src="/proofing/{safe_token}/app.js" defer></script>
        """
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <meta name="referrer" content="no-referrer" />
  <meta name="theme-color" content="#0b1120" />
  <title>{safe_title} — GlassBox Proofing</title>
  <link rel="stylesheet" href="/proofing/{safe_token}/style.css" />
</head>
<body>
  {body}
</body>
</html>
"""

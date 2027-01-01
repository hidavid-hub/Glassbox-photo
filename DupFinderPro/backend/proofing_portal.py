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
from typing import Any, Optional, Sequence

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
    ) -> Optional[dict[str, Any]]:
        """Non-destructively sync client proofing favorites, ratings & notes to .xmp sidecars."""
        with self._lock:
            sess = self.get_session(token)
            if sess is None:
                return None
            targets: list[tuple[str, str, ProofingVote]] = []
            for pid in sess.photo_ids:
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
            if apply_favorites_tag and vote.favorite:
                tags_to_add.append("GlassBox|Proofing|Favorite")
            note_text = vote.note.strip() if (apply_notes and vote.note.strip()) else ""
            if note_text and vote.reviewer.strip():
                desc_val: Optional[str] = f"[{vote.reviewer.strip()}] {note_text}"
            elif note_text:
                desc_val = note_text
            else:
                desc_val = None

            if rating_val is None and not tags_to_add and desc_val is None:
                continue

            entry = {
                "photo_id": pid,
                "path": real_path,
                "favorite": bool(vote.favorite),
                "rating": rating_val,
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
                if desc_val is not None:
                    kwargs["description"] = desc_val
                if tags_to_add:
                    kwargs["add_tags"] = tags_to_add
                xmp_res = write_xmp_metadata(real_path, **kwargs)
                xmp_path = str(xmp_res.get("xmp_path") or "") if isinstance(xmp_res, dict) else str(xmp_res)
                synced.append({**entry, "xmp_path": xmp_path})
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
        # Escape '</' inside JSON script payload to prevent </script> breakout XSS
        safe_json = json.dumps(
            {"session_token_hint": token[:8], "title": title, "items": embedded_items},
            ensure_ascii=False,
        ).replace("</", "<\\/")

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
        tmp = out_file.with_suffix(".tmp")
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
        real_path = self.get_photo_path(token, photo_id)
        if not real_path or not os.path.isfile(real_path):
            return None
        bounded = max(160, min(1600, int(max_dim or 960)))
        try:
            with open_image_safe(real_path, max_dim=bounded) as img:
                img = ImageOps.exif_transpose(img)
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
            payload = {
                tok: {
                    "title": s.title,
                    "active": s.active,
                    "created_at": s.created_at,
                    "expires_at": s.expires_at,
                    "votes": {pid: v.to_dict() for pid, v in s.votes.items()},
                }
                for tok, s in self._sessions.items()
            }
            tmp = self._state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self._state_file)
        except OSError as exc:
            logger.debug("Could not persist proofing snapshot: %s", exc)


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
      const stars = [1, 2, 3, 4, 5].map((n) =>
        '<button type="button" class="star-btn' + (n <= rating ? " active" : "") + '" data-star="' + n + '" aria-label="Rate ' + n + ' stars">\u2605</button>'
      ).join("");
      return (
        '<article class="card' + (v.favorite ? " is-fav" : "") + '" data-pid="' + esc(it.photo_id) + '">' +
          '<div class="thumb-wrap" data-open-lb="1">' +
            '<img src="' + esc(it.thumb_url) + '?size=720" alt="' + esc(it.filename) + '" loading="lazy" />' +
            '<button type="button" class="fav-btn' + (v.favorite ? " active" : "") + '" data-fav="1" aria-label="Toggle Favorite">\u2665</button>' +
          '</div>' +
          '<div class="card-body">' +
            '<div class="fname" title="' + esc(it.filename) + '">' + esc(it.filename) + '</div>' +
            '<div class="stars-row">' + stars + '</div>' +
            '<input type="text" class="note-input" data-note="1" maxlength="500" placeholder="Add a note (e.g. Print 20x30)..." value="' + esc(v.note || "") + '" />' +
          '</div>' +
        '</article>'
      );
    }).join("");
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

    const starBtn = e.target.closest("[data-star]");
    if (starBtn) {
      e.stopPropagation();
      const val = Number(starBtn.dataset.star || 0);
      const cur = Number((item.vote && item.vote.rating) || 0);
      await saveVote(pid, { rating: cur === val ? 0 : val });
      render();
      return;
    }

    if (e.target.closest("[data-open-lb]") && lightbox && lbImg) {
      lbImg.src = item.thumb_url + "?size=1600";
      if (lbTitle) lbTitle.textContent = item.filename;
      lightbox.classList.remove("hidden");
    }
  });

  grid.addEventListener("change", async (e) => {
    const inp = e.target.closest("[data-note]");
    if (!inp) return;
    const card = inp.closest(".card[data-pid]");
    if (!card) return;
    await saveVote(card.dataset.pid, { note: inp.value });
  });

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
    lbClose.addEventListener("click", () => lightbox.classList.add("hidden"));
    lightbox.addEventListener("click", (e) => {
      if (e.target === lightbox) lightbox.classList.add("hidden");
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") lightbox.classList.add("hidden");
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


def render_proofing_shell_html(session: ProofingSession, unlocked: bool) -> str:
    """Zero-cloud, XSS-escaped read-only HTML shell for `/proofing/<token>`."""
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
        <header class="hdr">
          <div class="hdr-left">
            <h1>{safe_title}</h1>
            <span class="badge" id="proof-stats">Read-Only Proofing &middot; {count} Photos &middot; Zero-Cloud LAN</span>
          </div>
          <div class="hdr-right">
            <input type="text" id="proof-reviewer-name" class="reviewer-input" maxlength="80" placeholder="Your name (optional)" />
            <div class="filters" id="proof-filters" role="group" aria-label="Filter Photos">
              <button type="button" class="filter-btn active" data-filter="all">All</button>
              <button type="button" class="filter-btn" data-filter="favorites">&#9829; Favorites</button>
              <button type="button" class="filter-btn" data-filter="rated">&#9733; Rated</button>
              <button type="button" class="filter-btn" data-filter="notes">Notes</button>
            </div>
          </div>
        </header>
        <main class="grid" id="proof-grid" data-token="{safe_token}"></main>
        <div class="lightbox hidden" id="proof-lightbox" role="dialog" aria-modal="true">
          <div class="lb-inner">
            <div class="lb-bar">
              <span id="proof-lb-title"></span>
              <button type="button" id="proof-lb-close" class="lb-close">Close (Esc)</button>
            </div>
            <img id="proof-lb-img" alt="Preview" />
          </div>
        </div>
        <script src="/proofing/{safe_token}/app.js" defer></script>
        """
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="referrer" content="no-referrer" />
  <title>{safe_title} — GlassBox Proofing</title>
  <style>
    body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #11161f; color: #edf2f7; }}
    .hdr {{ padding: 14px 22px; background: #18202c; border-bottom: 1px solid #263143; display: flex; flex-wrap: wrap; gap: 12px; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 20; }}
    .hdr h1 {{ margin: 0; font-size: 18px; }}
    .badge {{ display: inline-block; margin-top: 3px; font-size: 12px; color: #9aa7bd; }}
    .hdr-right {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }}
    .reviewer-input {{ padding: 6px 10px; border-radius: 7px; border: 1px solid #334155; background: #0f141c; color: #edf2f7; font-size: 12.5px; width: 170px; }}
    .filters {{ display: inline-flex; gap: 4px; background: #0f141c; padding: 3px; border-radius: 8px; border: 1px solid #263143; }}
    .filter-btn {{ border: none; background: transparent; color: #9aa7bd; padding: 5px 10px; border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer; }}
    .filter-btn.active {{ background: #3b82f6; color: #fff; }}
    .gate-card {{ max-width: 380px; margin: 14vh auto; padding: 24px; background: #18202c; border: 1px solid #263143; border-radius: 12px; }}
    .gate-card h1 {{ margin: 0 0 8px; font-size: 18px; }}
    .gate-card .sub {{ margin: 0 0 16px; color: #9aa7bd; font-size: 13px; }}
    .gate-card input {{ width: 100%; box-sizing: border-box; padding: 10px 12px; border-radius: 8px; border: 1px solid #334155; background: #0f141c; color: #fff; margin-bottom: 12px; }}
    .gate-card button {{ width: 100%; padding: 10px; border: none; border-radius: 8px; background: #3b82f6; color: #fff; font-weight: 600; cursor: pointer; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 14px; padding: 20px 22px; }}
    .empty-msg {{ grid-column: 1 / -1; text-align: center; padding: 48px 16px; color: #9aa7bd; font-size: 14px; }}
    .card {{ background: #18202c; border: 1px solid #263143; border-radius: 10px; overflow: hidden; display: flex; flex-direction: column; transition: border-color 0.15s; }}
    .card.is-fav {{ border-color: #ef4444; box-shadow: 0 0 0 1px rgba(239, 68, 68, 0.45); }}
    .thumb-wrap {{ position: relative; aspect-ratio: 4 / 3; background: #0c1017; cursor: zoom-in; overflow: hidden; }}
    .thumb-wrap img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
    .fav-btn {{ position: absolute; top: 8px; right: 8px; width: 32px; height: 32px; border-radius: 50%; border: 1px solid rgba(255,255,255,0.22); background: rgba(15,23,42,0.72); color: #cbd5e1; font-size: 16px; cursor: pointer; display: flex; align-items: center; justify-content: center; }}
    .fav-btn.active {{ background: #ef4444; border-color: #ef4444; color: #fff; }}
    .card-body {{ padding: 10px 12px; display: flex; flex-direction: column; gap: 7px; }}
    .fname {{ font-size: 12px; font-weight: 600; color: #cbd5e1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .stars-row {{ display: flex; gap: 3px; }}
    .star-btn {{ border: none; background: transparent; color: #475569; font-size: 16px; cursor: pointer; padding: 0 2px; }}
    .star-btn.active {{ color: #f59e0b; }}
    .note-input {{ width: 100%; box-sizing: border-box; padding: 6px 8px; border-radius: 6px; border: 1px solid #2b3648; background: #0f141c; color: #edf2f7; font-size: 12px; }}
    .lightbox {{ position: fixed; inset: 0; background: rgba(6, 9, 14, 0.92); z-index: 50; display: flex; align-items: center; justify-content: center; padding: 20px; }}
    .lightbox.hidden {{ display: none; }}
    .lb-inner {{ max-width: 94vw; max-height: 92vh; display: flex; flex-direction: column; gap: 10px; }}
    .lb-bar {{ display: flex; justify-content: space-between; align-items: center; color: #e2e8f0; font-size: 13px; font-weight: 600; }}
    .lb-close {{ border: 1px solid #334155; background: #1e293b; color: #fff; border-radius: 6px; padding: 5px 12px; cursor: pointer; }}
    .lb-inner img {{ max-width: 92vw; max-height: 84vh; object-fit: contain; border-radius: 8px; }}
  </style>
</head>
<body>
  {body}
</body>
</html>
"""

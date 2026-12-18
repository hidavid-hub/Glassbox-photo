"""Offline ONNX Face Detection (YuNet) & Eye-Focus / Blink Culling (MediaPipe Landmarks)."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
import gc
import json
import logging
import math
import os
import threading
from typing import Any, Callable, Optional

import numpy as np
from PIL import Image, ImageOps

from backend.hashing_utils import get_hash_cache
from config import MODELS_DIR
from utils.helpers import win_long_path
from utils.image_io import open_image_safe

logger = logging.getLogger(__name__)

YUNET_MODEL_NAME = "face_detection_yunet_2023mar.onnx"
LANDMARK_MODEL_NAME = "face_landmark_256.onnx"
FACE_CACHE_ALGO = "face:v3"

# Canonical 6-point EAR landmark indices: [outer, top1, top2, inner, bot2, bot1]
RIGHT_EYE_INDICES: tuple[int, int, int, int, int, int] = (33, 160, 158, 133, 153, 144)
LEFT_EYE_INDICES: tuple[int, int, int, int, int, int] = (362, 385, 387, 263, 373, 380)
DEFAULT_SMILE_THRESHOLD = 0.52
DEFAULT_MOUTH_OPEN_THRESHOLD = 0.24
DEFAULT_WINK_EAR_DIFF = 0.06

DEFAULT_BLINK_EAR_THRESHOLD = 0.20

_YUNET_INPUT_SIZE = 640
_LANDMARK_INPUT_SIZE = 256
_YUNET_SCORE_THRESHOLD = 0.70
_YUNET_NMS_IOU_THRESHOLD = 0.35
_MIN_FACE_AREA_RATIO = 0.15
_MIN_FACE_WIDTH_PX = 32.0
_ROI_PADDING_RATIO = 0.25


def _clamp01(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        out = float(val)
        return out if math.isfinite(out) else default
    except (TypeError, ValueError):
        return default


def _parse_point(raw: Any) -> tuple[float, float]:
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        return (_clamp01(_safe_float(raw[0])), _clamp01(_safe_float(raw[1])))
    return (0.0, 0.0)


@dataclass
class FaceBox:
    """Normalized (0..1) face bounding box, eye centers, EAR, gaze, pose, and expression metrics."""

    x: float
    y: float
    w: float
    h: float
    conf: float
    left_eye: tuple[float, float]
    right_eye: tuple[float, float]
    ear: float = 0.0
    left_ear: float = 0.0
    right_ear: float = 0.0
    eye_sharpness: float = 0.0
    eyes_closed: bool = False
    is_wink: bool = False
    smile_score: float = 0.0
    is_smiling: bool = False
    looking_at_camera: bool = False
    looking_away: bool = False
    gaze_score: float = 0.0
    head_pose: str = "frontal"
    head_yaw: float = 0.0
    mouth_open_ratio: float = 0.0
    mouth_open: bool = False
    kps5: Optional[list[tuple[float, float]]] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "x": round(self.x, 5),
            "y": round(self.y, 5),
            "w": round(self.w, 5),
            "h": round(self.h, 5),
            "conf": round(self.conf, 4),
            "left_eye": [round(self.left_eye[0], 5), round(self.left_eye[1], 5)],
            "right_eye": [round(self.right_eye[0], 5), round(self.right_eye[1], 5)],
            "ear": round(self.ear, 4),
            "left_ear": round(self.left_ear, 4),
            "right_ear": round(self.right_ear, 4),
            "eye_sharpness": round(self.eye_sharpness, 2),
            "eyes_closed": bool(self.eyes_closed),
            "is_wink": bool(self.is_wink),
            "smile_score": round(self.smile_score, 4),
            "is_smiling": bool(self.is_smiling),
            "looking_at_camera": bool(self.looking_at_camera),
            "looking_away": bool(self.looking_away),
            "gaze_score": round(self.gaze_score, 4),
            "head_pose": str(self.head_pose or "frontal"),
            "head_yaw": round(self.head_yaw, 4),
            "mouth_open_ratio": round(self.mouth_open_ratio, 4),
            "mouth_open": bool(self.mouth_open),
        }
        if self.kps5 and len(self.kps5) == 5:
            out["kps5"] = [[round(pt[0], 5), round(pt[1], 5)] for pt in self.kps5]
        return out

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        blink_ear_threshold: Optional[float] = None,
    ) -> FaceBox:
        ear = _safe_float(data.get("ear"), 0.0)
        left_ear = _safe_float(data.get("left_ear"), 0.0)
        right_ear = _safe_float(data.get("right_ear"), 0.0)
        if blink_ear_threshold is not None:
            thresh = float(blink_ear_threshold)
            eyes_closed = bool(ear > 0.0 and ear < thresh)
            is_wink = compute_is_wink(left_ear, right_ear, thresh)
        else:
            eyes_closed = bool(data.get("eyes_closed", False))
            is_wink = bool(data.get("is_wink", False))
        smile_score = _clamp01(_safe_float(data.get("smile_score"), 0.0))
        is_smiling = bool(data.get("is_smiling", smile_score >= DEFAULT_SMILE_THRESHOLD))
        mouth_open_ratio = max(0.0, _safe_float(data.get("mouth_open_ratio"), 0.0))
        mouth_open = bool(data.get("mouth_open", mouth_open_ratio >= DEFAULT_MOUTH_OPEN_THRESHOLD))
        head_pose = str(data.get("head_pose") or "frontal")
        if head_pose not in ("frontal", "angled", "profile"):
            head_pose = "frontal"
        raw_kps5 = data.get("kps5")
        parsed_kps5: Optional[list[tuple[float, float]]] = None
        if isinstance(raw_kps5, (list, tuple)) and len(raw_kps5) == 5:
            parsed_kps5 = [_parse_point(pt) for pt in raw_kps5]
        return cls(
            x=_clamp01(_safe_float(data.get("x"), 0.0)),
            y=_clamp01(_safe_float(data.get("y"), 0.0)),
            w=_clamp01(_safe_float(data.get("w"), 0.0)),
            h=_clamp01(_safe_float(data.get("h"), 0.0)),
            conf=_clamp01(_safe_float(data.get("conf"), 0.0)),
            left_eye=_parse_point(data.get("left_eye")),
            right_eye=_parse_point(data.get("right_eye")),
            ear=ear,
            left_ear=left_ear,
            right_ear=right_ear,
            eye_sharpness=max(0.0, _safe_float(data.get("eye_sharpness"), 0.0)),
            eyes_closed=eyes_closed,
            is_wink=is_wink,
            smile_score=smile_score,
            is_smiling=is_smiling,
            looking_at_camera=bool(data.get("looking_at_camera", False)),
            looking_away=bool(data.get("looking_away", False)),
            gaze_score=_clamp01(_safe_float(data.get("gaze_score"), 0.0)),
            head_pose=head_pose,
            head_yaw=max(-1.0, min(1.0, _safe_float(data.get("head_yaw"), 0.0))),
            mouth_open_ratio=mouth_open_ratio,
            mouth_open=mouth_open,
            kps5=parsed_kps5,
        )


def classify_portrait_type(face_count: int, max_face_area: float) -> str:
    """Classifies portrait framing from detected face count and largest normalized bbox area."""
    if face_count >= 2:
        return "group"
    if face_count == 1:
        return "closeup" if float(max_face_area) >= 0.10 else "single"
    return ""


def compute_is_wink(
    left_ear: float,
    right_ear: float,
    blink_ear_threshold: float = DEFAULT_BLINK_EAR_THRESHOLD,
) -> bool:
    """Returns True when exactly one eye is closed with a clear EAR asymmetry (>= 0.06)."""
    if left_ear <= 0.0 or right_ear <= 0.0:
        return False
    thresh = float(blink_ear_threshold)
    left_closed = left_ear < thresh
    right_closed = right_ear < thresh
    return bool(left_closed != right_closed and abs(left_ear - right_ear) >= DEFAULT_WINK_EAR_DIFF)


@dataclass
class FaceMetrics:
    """Aggregated face & eye-focus culling metrics for a single image."""

    face_count: int = 0
    primary_eye_sharpness: float = 0.0
    any_eyes_closed: bool = False
    all_eyes_closed: bool = False
    any_smiling: bool = False
    any_looking_at_camera: bool = False
    any_looking_away: bool = False
    any_mouth_open: bool = False
    any_wink: bool = False
    portrait_type: str = ""
    head_pose: str = ""
    faces: list[FaceBox] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "face_count": self.face_count,
            "primary_eye_sharpness": round(self.primary_eye_sharpness, 2),
            "any_eyes_closed": bool(self.any_eyes_closed),
            "all_eyes_closed": bool(self.all_eyes_closed),
            "any_smiling": bool(self.any_smiling),
            "any_looking_at_camera": bool(self.any_looking_at_camera),
            "any_looking_away": bool(self.any_looking_away),
            "any_mouth_open": bool(self.any_mouth_open),
            "any_wink": bool(self.any_wink),
            "portrait_type": str(self.portrait_type or ""),
            "head_pose": str(self.head_pose or ""),
            "faces": [f.to_dict() for f in self.faces],
        }

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        blink_ear_threshold: Optional[float] = None,
    ) -> FaceMetrics:
        raw_faces = data.get("faces")
        faces: list[FaceBox] = []
        if isinstance(raw_faces, list):
            for entry in raw_faces:
                if isinstance(entry, dict):
                    faces.append(FaceBox.from_dict(entry, blink_ear_threshold=blink_ear_threshold))
        faces.sort(key=lambda f: f.w * f.h, reverse=True)
        face_count = len(faces)
        if face_count == 0:
            return cls()
        primary_sharp = faces[0].eye_sharpness
        max_area = faces[0].w * faces[0].h
        return cls(
            face_count=face_count,
            primary_eye_sharpness=round(primary_sharp, 2),
            any_eyes_closed=any(f.eyes_closed for f in faces),
            all_eyes_closed=all(f.eyes_closed for f in faces),
            any_smiling=any(f.is_smiling for f in faces),
            any_looking_at_camera=any(f.looking_at_camera for f in faces),
            any_looking_away=any(f.looking_away for f in faces),
            any_mouth_open=any(f.mouth_open for f in faces),
            any_wink=any(f.is_wink for f in faces),
            portrait_type=classify_portrait_type(face_count, max_area),
            head_pose=faces[0].head_pose,
            faces=faces,
        )


def compute_gaze_and_pose(landmarks_xy: np.ndarray) -> dict[str, Any]:
    """Computes head pose (yaw) and eye-contact gaze from MediaPipe 478-point landmarks.

    - Uses nose tip (#1) relative to cheek contour (#234, #454) for horizontal yaw ratio.
    - Uses iris centers (#468..472 right iris, #473..477 left iris) relative to inner/outer
      eye corners (#33/#133, #362/#263) when iris landmarks are present.
    """
    default = {
        "looking_at_camera": False,
        "looking_away": False,
        "gaze_score": 0.0,
        "head_pose": "frontal",
        "head_yaw": 0.0,
    }
    pts = np.asarray(landmarks_xy, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] <= 454 or pts.shape[1] < 2:
        return default

    nose = pts[1, :2]
    cheek_r = pts[234, :2]
    cheek_l = pts[454, :2]
    cheek_span = float(np.linalg.norm(cheek_l - cheek_r))
    if cheek_span < 1e-4 or not math.isfinite(cheek_span):
        return default

    cheek_mid_x = 0.5 * (float(cheek_r[0]) + float(cheek_l[0]))
    half_span = 0.5 * cheek_span
    head_yaw = max(-1.0, min(1.0, (float(nose[0]) - cheek_mid_x) / half_span))
    abs_yaw = abs(head_yaw)

    if abs_yaw < 0.22:
        head_pose = "frontal"
    elif abs_yaw < 0.42:
        head_pose = "angled"
    else:
        head_pose = "profile"

    # Iris centering when 478-point iris landmarks are available
    if pts.shape[0] >= 478:
        offsets: list[float] = []
        r_outer, r_inner = pts[33, :2], pts[133, :2]
        r_w = float(np.linalg.norm(r_inner - r_outer))
        if r_w > 1e-4:
            r_iris = np.mean(pts[468:473, :2], axis=0)
            r_mid_x = 0.5 * (float(r_outer[0]) + float(r_inner[0]))
            offsets.append(min(1.0, abs(float(r_iris[0]) - r_mid_x) / (0.5 * r_w)))

        l_inner, l_outer = pts[362, :2], pts[263, :2]
        l_w = float(np.linalg.norm(l_outer - l_inner))
        if l_w > 1e-4:
            l_iris = np.mean(pts[473:478, :2], axis=0)
            l_mid_x = 0.5 * (float(l_inner[0]) + float(l_outer[0]))
            offsets.append(min(1.0, abs(float(l_iris[0]) - l_mid_x) / (0.5 * l_w)))

        if offsets:
            iris_offset = float(np.mean(offsets))
            gaze_score = max(0.0, min(1.0, 1.0 - 0.60 * iris_offset - 0.40 * min(1.0, abs_yaw / 0.45)))
            looking_at_camera = bool(head_pose == "frontal" and iris_offset <= 0.35)
            looking_away = bool(
                head_pose == "profile"
                or iris_offset >= 0.55
                or (head_pose == "angled" and iris_offset >= 0.42)
            )
            return {
                "looking_at_camera": looking_at_camera,
                "looking_away": looking_away,
                "gaze_score": round(gaze_score, 4),
                "head_pose": head_pose,
                "head_yaw": round(head_yaw, 4),
            }

    gaze_score = max(0.0, min(1.0, 1.0 - min(1.0, abs_yaw / 0.45)))
    return {
        "looking_at_camera": bool(head_pose == "frontal"),
        "looking_away": bool(head_pose == "profile"),
        "gaze_score": round(gaze_score, 4),
        "head_pose": head_pose,
        "head_yaw": round(head_yaw, 4),
    }


def compute_mouth_open_ratio(landmarks_xy: np.ndarray) -> float:
    """Computes inner lip gap (#13..#14) divided by mouth width (#61..#291)."""
    pts = np.asarray(landmarks_xy, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] <= 291 or pts.shape[1] < 2:
        return 0.0
    mouth_w = float(np.linalg.norm(pts[291, :2] - pts[61, :2]))
    if mouth_w < 1e-4 or not math.isfinite(mouth_w):
        return 0.0
    lip_gap = float(np.linalg.norm(pts[14, :2] - pts[13, :2]))
    if not math.isfinite(lip_gap):
        return 0.0
    return round(max(0.0, lip_gap / mouth_w), 4)


def compute_smile_score(landmarks_xy: np.ndarray) -> float:
    """Computes a geometric smile score in [0.0, 1.0] from MediaPipe 478-point face landmarks.

    Combines inter-ocular-normalized mouth width (`#61`..`#291`) and upward mouth-corner
    lift relative to the inner lip center (`#13`/`#14`). Zero extra ONNX inference.
    """
    pts = np.asarray(landmarks_xy, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] < 388 or pts.shape[1] < 2:
        return 0.0
    right_eye_c = np.mean(pts[list(RIGHT_EYE_INDICES), :2], axis=0)
    left_eye_c = np.mean(pts[list(LEFT_EYE_INDICES), :2], axis=0)
    eye_dist = float(np.linalg.norm(left_eye_c - right_eye_c))
    if eye_dist < 1e-4 or not math.isfinite(eye_dist):
        return 0.0

    left_corner = pts[61, :2]
    right_corner = pts[291, :2]
    upper_lip = pts[13, :2]
    lower_lip = pts[14, :2]

    mouth_width = float(np.linalg.norm(right_corner - left_corner))
    w_ratio = mouth_width / eye_dist
    width_score = max(0.0, min(1.0, (w_ratio - 0.74) / 0.24))

    lip_mid_y = 0.5 * (float(upper_lip[1]) + float(lower_lip[1]))
    corners_y = 0.5 * (float(left_corner[1]) + float(right_corner[1]))
    lift_ratio = (lip_mid_y - corners_y) / eye_dist
    lift_score = max(0.0, min(1.0, (lift_ratio + 0.01) / 0.09))

    score = 0.55 * width_score + 0.45 * lift_score
    return round(max(0.0, min(1.0, score)), 4)


def compute_ear(pts_6: np.ndarray) -> float:
    """Computes Eye Aspect Ratio (EAR) from 6 canonical eye landmarks [outer, top1, top2, inner, bot2, bot1]."""
    pts = np.asarray(pts_6, dtype=np.float32)
    if pts.ndim != 2 or pts.shape[0] < 6 or pts.shape[1] < 2:
        return 0.0
    xy = pts[:6, :2]
    v1 = float(np.linalg.norm(xy[1] - xy[5]))
    v2 = float(np.linalg.norm(xy[2] - xy[4]))
    h = float(np.linalg.norm(xy[0] - xy[3]))
    return float((v1 + v2) / (2.0 * h + 1e-6))


def _laplacian_var_64(gray_64: Image.Image) -> float:
    """Computes pure-NumPy 3x3 4-neighbor Laplacian variance on a 64x64 grayscale eye crop."""
    arr = np.asarray(gray_64, dtype=np.float32)
    if arr.ndim != 2 or arr.shape[0] < 3 or arr.shape[1] < 3:
        return 0.0
    lap = (
        arr[:-2, 1:-1]
        + arr[2:, 1:-1]
        + arr[1:-1, :-2]
        + arr[1:-1, 2:]
        - 4.0 * arr[1:-1, 1:-1]
    )
    return float(np.var(lap))


def compute_eye_sharpness(
    img_rgb_or_l: Image.Image,
    left_eye_px: tuple[float, float],
    right_eye_px: tuple[float, float],
) -> float:
    """Measures local Laplacian sharpness on high-res eye crops around both eye centers."""
    img_w, img_h = img_rgb_or_l.size
    if img_w < 8 or img_h < 8:
        return 0.0

    lx, ly = float(left_eye_px[0]), float(left_eye_px[1])
    rx, ry = float(right_eye_px[0]), float(right_eye_px[1])
    interocular = math.hypot(lx - rx, ly - ry)
    side = max(32, min(256, int(round(0.45 * interocular))))
    half = side * 0.5

    best_sharp = 0.0
    for ex, ey in ((lx, ly), (rx, ry)):
        x0 = max(0, int(math.floor(ex - half)))
        y0 = max(0, int(math.floor(ey - half)))
        x1 = min(img_w, int(math.ceil(ex + half)))
        y1 = min(img_h, int(math.ceil(ey + half)))
        if (x1 - x0) < 4 or (y1 - y0) < 4:
            continue
        crop = img_rgb_or_l.crop((x0, y0, x1, y1))
        if crop.mode != "L":
            crop = crop.convert("L")
        crop_64 = crop.resize((64, 64), Image.Resampling.BILINEAR)
        sharp = _laplacian_var_64(crop_64)
        if sharp > best_sharp:
            best_sharp = sharp

    return round(best_sharp, 2)


def _nms_xywh(
    boxes_xywh: np.ndarray,
    scores: np.ndarray,
    iou_threshold: float = _YUNET_NMS_IOU_THRESHOLD,
) -> list[int]:
    """Greedy Non-Maximum Suppression on [x, y, w, h] boxes."""
    if boxes_xywh.shape[0] == 0:
        return []
    x1 = boxes_xywh[:, 0]
    y1 = boxes_xywh[:, 1]
    x2 = x1 + boxes_xywh[:, 2]
    y2 = y1 + boxes_xywh[:, 3]
    areas = np.maximum(0.0, boxes_xywh[:, 2]) * np.maximum(0.0, boxes_xywh[:, 3])
    order = np.argsort(scores)[::-1]

    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        inter_w = np.maximum(0.0, xx2 - xx1)
        inter_h = np.maximum(0.0, yy2 - yy1)
        inter = inter_w * inter_h
        denom = areas[i] + areas[rest] - inter + 1e-6
        iou = inter / denom
        order = rest[iou <= iou_threshold]
    return keep


class YuNetDetector:
    """Thread-safe lazy-loaded ONNX Runtime CPU wrapper for OpenCV YuNet face detection."""

    _lock = threading.Lock()
    _instances: dict[str, YuNetDetector] = {}

    def __init__(self, model_path: str) -> None:
        self.model_path = model_path
        self._sess_lock = threading.Lock()
        self._session: Any = None
        self._input_name: Optional[str] = None
        self._output_names: list[str] = []

    @classmethod
    def get_instance(cls, models_dir: str = MODELS_DIR) -> Optional[YuNetDetector]:
        model_path = os.path.join(models_dir, YUNET_MODEL_NAME)
        if not os.path.isfile(model_path):
            return None
        real_path = os.path.realpath(model_path)
        with cls._lock:
            inst = cls._instances.get(real_path)
            if inst is None:
                inst = cls(real_path)
                cls._instances[real_path] = inst
            return inst

    def _ensure_session(self) -> Any:
        if self._session is not None:
            return self._session
        with self._sess_lock:
            if self._session is not None:
                return self._session
            import onnxruntime as ort  # type: ignore

            sess = ort.InferenceSession(
                self.model_path,
                providers=["CPUExecutionProvider"],
            )
            self._input_name = sess.get_inputs()[0].name
            self._output_names = [o.name for o in sess.get_outputs()]
            self._session = sess
            return sess

    def close(self) -> None:
        """Releases the underlying ONNX Runtime session."""
        with self._sess_lock:
            self._session = None
            self._input_name = None
            self._output_names = []

    def detect(
        self,
        img_rgb: Image.Image,
        score_threshold: float = _YUNET_SCORE_THRESHOLD,
        nms_iou_threshold: float = _YUNET_NMS_IOU_THRESHOLD,
    ) -> list[dict[str, Any]]:
        """Detects primary faces in `img_rgb`. Returns pixel-space dicts sorted by descending area."""
        orig_w, orig_h = img_rgb.size
        if orig_w < 16 or orig_h < 16:
            return []

        sess = self._ensure_session()
        if self._input_name is None:
            return []

        scale = float(_YUNET_INPUT_SIZE) / float(max(orig_w, orig_h))
        new_w = max(1, min(_YUNET_INPUT_SIZE, int(round(orig_w * scale))))
        new_h = max(1, min(_YUNET_INPUT_SIZE, int(round(orig_h * scale))))

        resized = img_rgb.resize((new_w, new_h), Image.Resampling.BILINEAR)
        rgb_arr = np.asarray(resized, dtype=np.float32)
        bgr_arr = rgb_arr[:, :, ::-1]  # YuNet expects BGR [0..255]

        canvas = np.zeros((_YUNET_INPUT_SIZE, _YUNET_INPUT_SIZE, 3), dtype=np.float32)
        canvas[:new_h, :new_w, :] = bgr_arr
        tensor = np.transpose(canvas, (2, 0, 1))[None, :, :, :]  # (1, 3, 640, 640)

        raw_outputs = sess.run(None, {self._input_name: tensor})
        out_map = {
            name: np.asarray(val, dtype=np.float32)
            for name, val in zip(self._output_names, raw_outputs)
        }

        all_boxes: list[np.ndarray] = []
        all_scores: list[np.ndarray] = []
        all_kps: list[np.ndarray] = []

        for stride in (8, 16, 32):
            cls_t = out_map.get(f"cls_{stride}")
            obj_t = out_map.get(f"obj_{stride}")
            bbox_t = out_map.get(f"bbox_{stride}")
            kps_t = out_map.get(f"kps_{stride}")
            if cls_t is None or obj_t is None or bbox_t is None or kps_t is None:
                continue

            cls_flat = np.clip(cls_t.reshape(-1), 0.0, 1.0)
            obj_flat = np.clip(obj_t.reshape(-1), 0.0, 1.0)
            scores = np.sqrt(cls_flat * obj_flat)

            mask = scores >= score_threshold
            if not np.any(mask):
                continue

            grid_w = _YUNET_INPUT_SIZE // stride
            idxs = np.nonzero(mask)[0]
            grid_y = (idxs // grid_w).astype(np.float32)
            grid_x = (idxs % grid_w).astype(np.float32)

            bbox = bbox_t.reshape(-1, 4)[mask]
            kps = kps_t.reshape(-1, 10)[mask]

            cx = (grid_x + bbox[:, 0]) * float(stride)
            cy = (grid_y + bbox[:, 1]) * float(stride)
            bw = np.exp(np.clip(bbox[:, 2], -10.0, 10.0)) * float(stride)
            bh = np.exp(np.clip(bbox[:, 3], -10.0, 10.0)) * float(stride)

            x1 = (cx - bw * 0.5) / scale
            y1 = (cy - bh * 0.5) / scale
            w_px = bw / scale
            h_px = bh / scale

            boxes_arr = np.stack([x1, y1, w_px, h_px], axis=1)
            kps_decoded = np.empty_like(kps)
            for k in range(5):
                kps_decoded[:, 2 * k] = (grid_x + kps[:, 2 * k]) * float(stride) / scale
                kps_decoded[:, 2 * k + 1] = (grid_y + kps[:, 2 * k + 1]) * float(stride) / scale

            all_boxes.append(boxes_arr)
            all_scores.append(scores[mask])
            all_kps.append(kps_decoded)

        if not all_boxes:
            return []

        boxes_cat = np.concatenate(all_boxes, axis=0)
        scores_cat = np.concatenate(all_scores, axis=0)
        kps_cat = np.concatenate(all_kps, axis=0)

        keep_indices = _nms_xywh(boxes_cat, scores_cat, iou_threshold=nms_iou_threshold)
        if not keep_indices:
            return []

        candidates: list[dict[str, Any]] = []
        for idx in keep_indices:
            bx = float(boxes_cat[idx, 0])
            by = float(boxes_cat[idx, 1])
            bw = float(boxes_cat[idx, 2])
            bh = float(boxes_cat[idx, 3])

            # Clamp box to image bounds
            x1_c = max(0.0, min(float(orig_w), bx))
            y1_c = max(0.0, min(float(orig_h), by))
            x2_c = max(0.0, min(float(orig_w), bx + bw))
            y2_c = max(0.0, min(float(orig_h), by + bh))
            w_c = x2_c - x1_c
            h_c = y2_c - y1_c
            if w_c < _MIN_FACE_WIDTH_PX or h_c <= 0.0:
                continue

            # YuNet keypoints order: right_eye, left_eye, nose, right_mouth, left_mouth
            kps5_px = [
                (
                    max(0.0, min(float(orig_w), float(kps_cat[idx, kp_i * 2]))),
                    max(0.0, min(float(orig_h), float(kps_cat[idx, kp_i * 2 + 1]))),
                )
                for kp_i in range(5)
            ]
            r_eye = kps5_px[0]
            l_eye = kps5_px[1]
            candidates.append(
                {
                    "x": x1_c,
                    "y": y1_c,
                    "w": w_c,
                    "h": h_c,
                    "area": w_c * h_c,
                    "conf": float(scores_cat[idx]),
                    "right_eye": r_eye,
                    "left_eye": l_eye,
                    "kps5": kps5_px,
                }
            )

        if not candidates:
            return []

        max_area = max(c["area"] for c in candidates)
        min_area = max_area * _MIN_FACE_AREA_RATIO
        filtered = [c for c in candidates if c["area"] >= min_area]
        filtered.sort(key=lambda c: c["area"], reverse=True)
        return filtered


class EyeLandmarkAnalyzer:
    """Thread-safe lazy-loaded ONNX Runtime CPU wrapper for MediaPipe 478-point Face Landmarker."""

    _lock = threading.Lock()
    _instances: dict[str, EyeLandmarkAnalyzer] = {}

    def __init__(self, model_path: str) -> None:
        self.model_path = model_path
        self._sess_lock = threading.Lock()
        self._session: Any = None
        self._input_name: Optional[str] = None

    @classmethod
    def get_instance(cls, models_dir: str = MODELS_DIR) -> Optional[EyeLandmarkAnalyzer]:
        model_path = os.path.join(models_dir, LANDMARK_MODEL_NAME)
        if not os.path.isfile(model_path):
            return None
        real_path = os.path.realpath(model_path)
        with cls._lock:
            inst = cls._instances.get(real_path)
            if inst is None:
                inst = cls(real_path)
                cls._instances[real_path] = inst
            return inst

    def _ensure_session(self) -> Any:
        if self._session is not None:
            return self._session
        with self._sess_lock:
            if self._session is not None:
                return self._session
            import onnxruntime as ort  # type: ignore

            sess = ort.InferenceSession(
                self.model_path,
                providers=["CPUExecutionProvider"],
            )
            self._input_name = sess.get_inputs()[0].name
            self._session = sess
            return sess

    def close(self) -> None:
        """Releases the underlying ONNX Runtime session."""
        with self._sess_lock:
            self._session = None
            self._input_name = None

    def analyze_face_roi(
        self,
        img_rgb: Image.Image,
        bbox_px: tuple[float, float, float, float],
    ) -> Optional[dict[str, Any]]:
        """Runs 478-point landmark inference on a padded square ROI around `bbox_px`."""
        sess = self._ensure_session()
        if self._input_name is None:
            return None

        bx, by, bw, bh = bbox_px
        cx = bx + bw * 0.5
        cy = by + bh * 0.5
        roi_side = max(bw, bh) * (1.0 + 2.0 * _ROI_PADDING_RATIO)
        if roi_side < 8.0:
            return None

        roi_x1 = cx - roi_side * 0.5
        roi_y1 = cy - roi_side * 0.5
        roi_side_i = max(8, int(round(roi_side)))
        x0_i = int(round(roi_x1))
        y0_i = int(round(roi_y1))

        # Crop with black padding if ROI extends beyond image borders
        roi_img = img_rgb.crop((x0_i, y0_i, x0_i + roi_side_i, y0_i + roi_side_i))
        roi_256 = roi_img.resize(
            (_LANDMARK_INPUT_SIZE, _LANDMARK_INPUT_SIZE),
            Image.Resampling.BILINEAR,
        )
        arr = np.asarray(roi_256, dtype=np.float32) / 255.0
        tensor = arr[None, :, :, :]  # (1, 256, 256, 3) NHWC RGB [0, 1]

        outputs = sess.run(None, {self._input_name: tensor})
        raw = np.asarray(outputs[0], dtype=np.float32).reshape(-1)
        if raw.size < 478 * 3:
            return None

        landmarks = raw[: 478 * 3].reshape(478, 3)
        right_pts_roi = landmarks[list(RIGHT_EYE_INDICES), :2]
        left_pts_roi = landmarks[list(LEFT_EYE_INDICES), :2]

        right_ear = compute_ear(right_pts_roi)
        left_ear = compute_ear(left_pts_roi)
        avg_ear = (right_ear + left_ear) * 0.5
        smile_score = compute_smile_score(landmarks[:, :2])
        gaze_pose = compute_gaze_and_pose(landmarks[:, :2])
        mouth_open_ratio = compute_mouth_open_ratio(landmarks[:, :2])

        scale_back = float(roi_side_i) / float(_LANDMARK_INPUT_SIZE)
        right_center_roi = np.mean(right_pts_roi, axis=0)
        left_center_roi = np.mean(left_pts_roi, axis=0)

        img_w, img_h = img_rgb.size
        right_eye_px = (
            max(0.0, min(float(img_w), float(x0_i) + float(right_center_roi[0]) * scale_back)),
            max(0.0, min(float(img_h), float(y0_i) + float(right_center_roi[1]) * scale_back)),
        )
        left_eye_px = (
            max(0.0, min(float(img_w), float(x0_i) + float(left_center_roi[0]) * scale_back)),
            max(0.0, min(float(img_h), float(y0_i) + float(left_center_roi[1]) * scale_back)),
        )

        return {
            "right_ear": right_ear,
            "left_ear": left_ear,
            "ear": avg_ear,
            "smile_score": smile_score,
            "looking_at_camera": gaze_pose["looking_at_camera"],
            "looking_away": gaze_pose["looking_away"],
            "gaze_score": gaze_pose["gaze_score"],
            "head_pose": gaze_pose["head_pose"],
            "head_yaw": gaze_pose["head_yaw"],
            "mouth_open_ratio": mouth_open_ratio,
            "right_eye": right_eye_px,
            "left_eye": left_eye_px,
        }


def get_face_culling_status(models_dir: str = MODELS_DIR) -> dict[str, Any]:
    """Reports installation and runtime readiness of the ONNX Face & Eye-Focus Culling models."""
    yunet_path = os.path.join(models_dir, YUNET_MODEL_NAME) if models_dir else ""
    landmark_path = os.path.join(models_dir, LANDMARK_MODEL_NAME) if models_dir else ""
    yunet_installed = bool(yunet_path and os.path.isfile(yunet_path))
    landmark_installed = bool(landmark_path and os.path.isfile(landmark_path))
    ort_available = False
    try:
        import importlib.util

        ort_available = importlib.util.find_spec("onnxruntime") is not None
    except Exception:
        ort_available = False

    return {
        "yunet_installed": yunet_installed,
        "landmark_installed": landmark_installed,
        "onnxruntime_available": ort_available,
        "ready": bool(yunet_installed and landmark_installed and ort_available),
    }


def apply_blink_threshold_to_face_dict(
    meta: dict[str, Any],
    blink_ear_threshold: float = DEFAULT_BLINK_EAR_THRESHOLD,
) -> dict[str, Any]:
    """Re-evaluates `eyes_closed`, `any_eyes_closed`, and `all_eyes_closed` live from raw `ear` values."""
    thresh = float(blink_ear_threshold)
    raw_faces = meta.get("faces")
    if not isinstance(raw_faces, list) or not raw_faces:
        return {
            "face_count": int(meta.get("face_count") or 0),
            "primary_eye_sharpness": round(_safe_float(meta.get("primary_eye_sharpness"), 0.0), 2),
            "any_eyes_closed": bool(meta.get("any_eyes_closed", False)),
            "all_eyes_closed": bool(meta.get("all_eyes_closed", False)),
            "any_smiling": bool(meta.get("any_smiling", False)),
            "any_looking_at_camera": bool(meta.get("any_looking_at_camera", False)),
            "any_looking_away": bool(meta.get("any_looking_away", False)),
            "any_mouth_open": bool(meta.get("any_mouth_open", False)),
            "any_wink": bool(meta.get("any_wink", False)),
            "portrait_type": str(meta.get("portrait_type") or ""),
            "head_pose": str(meta.get("head_pose") or ""),
            "faces": [],
        }

    updated_faces: list[dict[str, Any]] = []
    for entry in raw_faces:
        if not isinstance(entry, dict):
            continue
        ear = _safe_float(entry.get("ear"), 0.0)
        l_ear = _safe_float(entry.get("left_ear"), 0.0)
        r_ear = _safe_float(entry.get("right_ear"), 0.0)
        eyes_closed = bool(ear > 0.0 and ear < thresh)
        is_wink = compute_is_wink(l_ear, r_ear, thresh) if (l_ear > 0.0 and r_ear > 0.0) else bool(entry.get("is_wink", False))
        updated_faces.append({**entry, "eyes_closed": eyes_closed, "is_wink": is_wink})

    face_count = len(updated_faces)
    if face_count == 0:
        return {
            "face_count": 0,
            "primary_eye_sharpness": 0.0,
            "any_eyes_closed": False,
            "all_eyes_closed": False,
            "any_smiling": False,
            "any_looking_at_camera": False,
            "any_looking_away": False,
            "any_mouth_open": False,
            "any_wink": False,
            "portrait_type": "",
            "head_pose": "",
            "faces": [],
        }

    primary_sharp = _safe_float(
        updated_faces[0].get("eye_sharpness"),
        _safe_float(meta.get("primary_eye_sharpness"), 0.0),
    )
    any_closed = any(bool(f["eyes_closed"]) for f in updated_faces)
    all_closed = all(bool(f["eyes_closed"]) for f in updated_faces)
    max_area = max(
        (_safe_float(f.get("w"), 0.0) * _safe_float(f.get("h"), 0.0) for f in updated_faces),
        default=0.0,
    )
    return {
        "face_count": face_count,
        "primary_eye_sharpness": round(primary_sharp, 2),
        "any_eyes_closed": any_closed,
        "all_eyes_closed": all_closed,
        "any_smiling": bool(meta.get("any_smiling", False)) or any(bool(f.get("is_smiling")) for f in updated_faces),
        "any_looking_at_camera": any(bool(f.get("looking_at_camera")) for f in updated_faces),
        "any_looking_away": any(bool(f.get("looking_away")) for f in updated_faces),
        "any_mouth_open": any(bool(f.get("mouth_open")) for f in updated_faces),
        "any_wink": any(bool(f.get("is_wink")) for f in updated_faces),
        "portrait_type": str(meta.get("portrait_type") or classify_portrait_type(face_count, max_area)),
        "head_pose": str(updated_faces[0].get("head_pose") or meta.get("head_pose") or ""),
        "faces": updated_faces,
    }


def _get_file_stat(
    filepath: str,
    file_stat: Optional[tuple[int, int]] = None,
) -> Optional[tuple[int, int]]:
    if file_stat is not None and len(file_stat) == 2:
        return (file_stat[0], file_stat[1])
    try:
        st = os.stat(win_long_path(filepath))
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def _decode_rgb_image(filepath: str) -> Optional[Image.Image]:
    """Opens, EXIF-transposes, and converts an image to a detached RGB PIL Image."""
    long_fp = win_long_path(filepath)
    if not os.path.isfile(long_fp):
        return None
    try:
        with open_image_safe(long_fp, max_dim=1600) as raw_img:
            if getattr(raw_img, "format", None) == "JPEG":
                try:
                    raw_img.draft("RGB", (1600, 1600))
                except Exception:
                    pass
            exif = raw_img.getexif()
            if exif and exif.get(274, 1) != 1:
                img = ImageOps.exif_transpose(raw_img)
            else:
                img = raw_img
            return img.convert("RGB") if img.mode != "RGB" else img.copy()
    except Exception as e:
        logger.debug("Face culling image decode failed for %s: %s", filepath, e)
        return None


def _analyze_decoded_image(
    img_rgb: Image.Image,
    detector: YuNetDetector,
    landmarker: EyeLandmarkAnalyzer,
    blink_ear_threshold: float = DEFAULT_BLINK_EAR_THRESHOLD,
    filepath: str = "",
) -> FaceMetrics:
    """Runs YuNet detection, MediaPipe eye landmarks, and high-res eye sharpness on an RGB image."""
    orig_w, orig_h = img_rgb.size
    if orig_w < 16 or orig_h < 16:
        return FaceMetrics()

    # Stage 1: YuNet face detection
    detections = detector.detect(img_rgb)
    if not detections:
        return FaceMetrics()

    # Stage 2 & 3: Landmarks (EAR) + high-res eye sharpness
    faces: list[FaceBox] = []
    inv_w = 1.0 / float(orig_w)
    inv_h = 1.0 / float(orig_h)

    for det in detections:
        bx = float(det["x"])
        by = float(det["y"])
        bw = float(det["w"])
        bh = float(det["h"])
        conf = float(det["conf"])
        left_eye_px: tuple[float, float] = det["left_eye"]
        right_eye_px: tuple[float, float] = det["right_eye"]
        ear = 0.0
        left_ear = 0.0
        right_ear = 0.0
        smile_score = 0.0
        looking_at_camera = False
        looking_away = False
        gaze_score = 0.0
        head_pose = "frontal"
        head_yaw = 0.0
        mouth_open_ratio = 0.0

        try:
            lm_res = landmarker.analyze_face_roi(img_rgb, (bx, by, bw, bh))
            if lm_res is not None:
                ear = float(lm_res["ear"])
                left_ear = float(lm_res.get("left_ear") or 0.0)
                right_ear = float(lm_res.get("right_ear") or 0.0)
                smile_score = float(lm_res.get("smile_score") or 0.0)
                looking_at_camera = bool(lm_res.get("looking_at_camera", False))
                looking_away = bool(lm_res.get("looking_away", False))
                gaze_score = float(lm_res.get("gaze_score") or 0.0)
                head_pose = str(lm_res.get("head_pose") or "frontal")
                head_yaw = float(lm_res.get("head_yaw") or 0.0)
                mouth_open_ratio = float(lm_res.get("mouth_open_ratio") or 0.0)
                left_eye_px = lm_res["left_eye"]
                right_eye_px = lm_res["right_eye"]
        except Exception as lm_err:
            logger.debug("Face landmark inference failed for %s: %s", filepath, lm_err)

        eye_sharp = compute_eye_sharpness(img_rgb, left_eye_px, right_eye_px)
        eyes_closed = bool(ear > 0.0 and ear < float(blink_ear_threshold))
        is_wink = compute_is_wink(left_ear, right_ear, float(blink_ear_threshold))
        is_smiling = bool(smile_score >= DEFAULT_SMILE_THRESHOLD)
        mouth_open = bool(mouth_open_ratio >= DEFAULT_MOUTH_OPEN_THRESHOLD)
        raw_kps5_px = det.get("kps5")
        norm_kps5: Optional[list[tuple[float, float]]] = None
        if isinstance(raw_kps5_px, list) and len(raw_kps5_px) == 5:
            norm_kps5 = [
                (_clamp01(pt[0] * inv_w), _clamp01(pt[1] * inv_h))
                for pt in raw_kps5_px
            ]

        faces.append(
            FaceBox(
                x=_clamp01(bx * inv_w),
                y=_clamp01(by * inv_h),
                w=_clamp01(bw * inv_w),
                h=_clamp01(bh * inv_h),
                conf=_clamp01(conf),
                left_eye=(_clamp01(left_eye_px[0] * inv_w), _clamp01(left_eye_px[1] * inv_h)),
                right_eye=(_clamp01(right_eye_px[0] * inv_w), _clamp01(right_eye_px[1] * inv_h)),
                ear=round(ear, 4),
                left_ear=round(left_ear, 4),
                right_ear=round(right_ear, 4),
                eye_sharpness=eye_sharp,
                eyes_closed=eyes_closed,
                is_wink=is_wink,
                smile_score=round(smile_score, 4),
                is_smiling=is_smiling,
                looking_at_camera=looking_at_camera,
                looking_away=looking_away,
                gaze_score=round(gaze_score, 4),
                head_pose=head_pose,
                head_yaw=round(head_yaw, 4),
                mouth_open_ratio=round(mouth_open_ratio, 4),
                mouth_open=mouth_open,
                kps5=norm_kps5,
            )
        )

    faces.sort(key=lambda f: f.w * f.h, reverse=True)
    max_area = faces[0].w * faces[0].h if faces else 0.0
    return FaceMetrics(
        face_count=len(faces),
        primary_eye_sharpness=faces[0].eye_sharpness if faces else 0.0,
        any_eyes_closed=any(f.eyes_closed for f in faces),
        all_eyes_closed=all(f.eyes_closed for f in faces) if faces else False,
        any_smiling=any(f.is_smiling for f in faces),
        any_looking_at_camera=any(f.looking_at_camera for f in faces),
        any_looking_away=any(f.looking_away for f in faces),
        any_mouth_open=any(f.mouth_open for f in faces),
        any_wink=any(f.is_wink for f in faces),
        portrait_type=classify_portrait_type(len(faces), max_area),
        head_pose=faces[0].head_pose if faces else "",
        faces=faces,
    )


def analyze_faces(
    filepath: str,
    blink_ear_threshold: float = DEFAULT_BLINK_EAR_THRESHOLD,
    use_cache: bool = True,
    file_stat: Optional[tuple[int, int]] = None,
    models_dir: str = MODELS_DIR,
) -> FaceMetrics:
    """
    Runs the 3-stage offline face & eye-focus pipeline on `filepath`:
      1. YuNet ONNX face detection (640x640 BGR letterbox)
      2. MediaPipe 478-point ONNX eye landmarks & EAR (256x256 RGB ROI)
      3. High-resolution local eye Laplacian sharpness

    Caches raw `ear` values in `HashCache` (`algo="face:v1"`) and applies
    `blink_ear_threshold` dynamically on read. Never raises on unreadable files
    or missing models.
    """
    if not filepath or not isinstance(filepath, str):
        return FaceMetrics()
    long_fp = win_long_path(filepath)
    if not os.path.isfile(long_fp):
        return FaceMetrics()

    stat_info = _get_file_stat(filepath, file_stat)
    if stat_info is None:
        return FaceMetrics()
    file_size, file_mtime_ns = stat_info

    cache = get_hash_cache() if use_cache else None
    if cache is not None and file_size > 0 and file_mtime_ns > 0:
        cached_raw = cache.get(filepath, file_size, file_mtime_ns, FACE_CACHE_ALGO)
        if cached_raw is not None:
            try:
                parsed = json.loads(cached_raw)
                if isinstance(parsed, dict):
                    return FaceMetrics.from_dict(parsed, blink_ear_threshold=blink_ear_threshold)
            except (ValueError, TypeError):
                pass

    status = get_face_culling_status(models_dir=models_dir)
    if not status["ready"]:
        return FaceMetrics()

    detector = YuNetDetector.get_instance(models_dir=models_dir)
    landmarker = EyeLandmarkAnalyzer.get_instance(models_dir=models_dir)
    if detector is None or landmarker is None:
        return FaceMetrics()

    try:
        with open_image_safe(long_fp, max_dim=1600) as raw_img:
            if getattr(raw_img, "format", None) == "JPEG":
                try:
                    raw_img.draft("RGB", (1600, 1600))
                except Exception:
                    pass
            exif = raw_img.getexif()
            if exif and exif.get(274, 1) != 1:
                img = ImageOps.exif_transpose(raw_img)
            else:
                img = raw_img
            img_rgb = img if img.mode == "RGB" else img.convert("RGB")
            orig_w, orig_h = img_rgb.size
            if orig_w < 16 or orig_h < 16:
                return FaceMetrics()

            metrics = _analyze_decoded_image(
                img_rgb,
                detector=detector,
                landmarker=landmarker,
                blink_ear_threshold=blink_ear_threshold,
                filepath=filepath,
            )

            if cache is not None and file_size > 0 and file_mtime_ns > 0:
                cache.set(
                    filepath,
                    file_size,
                    file_mtime_ns,
                    FACE_CACHE_ALGO,
                    json.dumps(metrics.to_dict(), separators=(",", ":")),
                )
            return metrics
    except Exception as e:
        logger.debug("Face culling analysis failed for %s: %s", filepath, e)
        return FaceMetrics()


def analyze_faces_batch(
    filepaths: list[str],
    blink_ear_threshold: float = DEFAULT_BLINK_EAR_THRESHOLD,
    max_workers: int = 4,
    cancel_event: Optional[threading.Event] = None,
    *,
    use_cache: bool = True,
    file_stats: Optional[dict[str, tuple[int, int]]] = None,
    models_dir: str = MODELS_DIR,
    chunk_size: int = 8,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> dict[str, FaceMetrics]:
    """
    Batch face & eye-focus analyzer with fast cache lookup and chunked parallel image prefetching.

    1. Resolves all `HashCache` (`algo="face:v1"`) hits immediately with zero image I/O.
    2. For cache misses, decodes and EXIF-transposes images in RAM-bounded chunks
       (default 8 images) via `ThreadPoolExecutor(max_workers=min(max_workers, 4))`
       while overlapping YuNet + MediaPipe ONNX inference and Eye-Sharpness computation.
    3. Writes cache entries in batches per chunk and respects `cancel_event`.
    """
    results: dict[str, FaceMetrics] = {}
    if not filepaths:
        return results

    unique_paths = list(dict.fromkeys(p for p in filepaths if isinstance(p, str) and p))
    total = len(unique_paths)
    if total == 0:
        return results

    cache = get_hash_cache() if use_cache else None
    misses: list[tuple[str, int, int]] = []
    completed = 0

    for fp in unique_paths:
        if cancel_event is not None and cancel_event.is_set():
            return results

        provided_stat = file_stats.get(fp) if file_stats is not None else None
        if provided_stat is not None and len(provided_stat) == 2 and provided_stat[0] > 0 and provided_stat[1] > 0:
            stat_info: Optional[tuple[int, int]] = (provided_stat[0], provided_stat[1])
        else:
            stat_info = _get_file_stat(fp)

        if stat_info is None:
            results[fp] = FaceMetrics()
            completed += 1
            continue

        fsize, fmtime = stat_info
        if cache is not None and fsize > 0 and fmtime > 0:
            cached_raw = cache.get(fp, fsize, fmtime, FACE_CACHE_ALGO)
            if cached_raw is not None:
                try:
                    parsed = json.loads(cached_raw)
                    if isinstance(parsed, dict):
                        results[fp] = FaceMetrics.from_dict(
                            parsed, blink_ear_threshold=blink_ear_threshold
                        )
                        completed += 1
                        continue
                except (ValueError, TypeError):
                    pass

        misses.append((fp, fsize, fmtime))

    if progress_callback is not None and completed > 0:
        progress_callback(completed, total)

    if not misses:
        return results

    status = get_face_culling_status(models_dir=models_dir)
    if not status["ready"]:
        for fp, _, _ in misses:
            results[fp] = FaceMetrics()
        return results

    detector = YuNetDetector.get_instance(models_dir=models_dir)
    landmarker = EyeLandmarkAnalyzer.get_instance(models_dir=models_dir)
    if detector is None or landmarker is None:
        for fp, _, _ in misses:
            results[fp] = FaceMetrics()
        return results

    workers = max(1, min(max_workers, 4))
    effective_chunk = max(1, chunk_size)

    with ThreadPoolExecutor(max_workers=workers) as executor:
        for start in range(0, len(misses), effective_chunk):
            if cancel_event is not None and cancel_event.is_set():
                break

            chunk = misses[start : start + effective_chunk]
            future_map: dict[Future[Optional[Image.Image]], tuple[str, int, int]] = {
                executor.submit(_decode_rgb_image, fp): (fp, fsize, fmtime)
                for fp, fsize, fmtime in chunk
            }
            cache_entries: list[tuple[str, int, int, str, str]] = []

            for fut in as_completed(future_map):
                fp, fsize, fmtime = future_map[fut]
                img_rgb: Optional[Image.Image] = None
                try:
                    img_rgb = fut.result()
                except Exception as dec_err:
                    logger.debug("Face culling prefetch failed for %s: %s", fp, dec_err)

                if cancel_event is not None and cancel_event.is_set():
                    if img_rgb is not None:
                        try:
                            img_rgb.close()
                        except Exception:
                            pass
                    for pending_fut in future_map:
                        pending_fut.cancel()
                    break

                if img_rgb is None:
                    results[fp] = FaceMetrics()
                else:
                    try:
                        orig_w, orig_h = img_rgb.size
                        if orig_w < 16 or orig_h < 16:
                            metrics = FaceMetrics()
                        else:
                            metrics = _analyze_decoded_image(
                                img_rgb,
                                detector=detector,
                                landmarker=landmarker,
                                blink_ear_threshold=blink_ear_threshold,
                                filepath=fp,
                            )
                            if cache is not None and fsize > 0 and fmtime > 0:
                                cache_entries.append(
                                    (
                                        fp,
                                        fsize,
                                        fmtime,
                                        FACE_CACHE_ALGO,
                                        json.dumps(metrics.to_dict(), separators=(",", ":")),
                                    )
                                )
                        results[fp] = metrics
                    except Exception as e:
                        logger.debug("Face culling analysis failed for %s: %s", fp, e)
                        results[fp] = FaceMetrics()
                    finally:
                        try:
                            img_rgb.close()
                        except Exception:
                            pass

                completed += 1
                if progress_callback is not None:
                    progress_callback(completed, total)

            if cache is not None and cache_entries:
                cache.set_many(cache_entries)

    return results


def release_face_sessions() -> None:
    """Closes all cached YuNet and MediaPipe ONNX sessions and triggers GC."""
    with YuNetDetector._lock:
        yunet_instances = list(YuNetDetector._instances.values())
        YuNetDetector._instances.clear()
    for det in yunet_instances:
        try:
            det.close()
        except Exception as e:
            logger.debug("Failed to close YuNetDetector session: %s", e)

    with EyeLandmarkAnalyzer._lock:
        landmark_instances = list(EyeLandmarkAnalyzer._instances.values())
        EyeLandmarkAnalyzer._instances.clear()
    for lm in landmark_instances:
        try:
            lm.close()
        except Exception as e:
            logger.debug("Failed to close EyeLandmarkAnalyzer session: %s", e)

    gc.collect()


__all__ = [
    "DEFAULT_BLINK_EAR_THRESHOLD",
    "DEFAULT_MOUTH_OPEN_THRESHOLD",
    "DEFAULT_SMILE_THRESHOLD",
    "DEFAULT_WINK_EAR_DIFF",
    "EyeLandmarkAnalyzer",
    "FACE_CACHE_ALGO",
    "FaceBox",
    "FaceMetrics",
    "LANDMARK_MODEL_NAME",
    "LEFT_EYE_INDICES",
    "RIGHT_EYE_INDICES",
    "YUNET_MODEL_NAME",
    "YuNetDetector",
    "analyze_faces",
    "analyze_faces_batch",
    "apply_blink_threshold_to_face_dict",
    "classify_portrait_type",
    "compute_ear",
    "compute_eye_sharpness",
    "compute_gaze_and_pose",
    "compute_is_wink",
    "compute_mouth_open_ratio",
    "compute_smile_score",
    "get_face_culling_status",
    "release_face_sessions",
]

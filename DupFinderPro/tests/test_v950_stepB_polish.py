"""Tests for v9.5.0 Step B polish: IPTC Location XMP, Viterbi Unigram tokenizer, and optional .npz aesthetic heads."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image

from backend.aesthetic_scorer import (
    load_aesthetic_npz_head,
    release_aesthetic_cache,
    score_embedding_with_npz_head,
    score_photos_aesthetic,
)
from backend.commands import WriteXmpMetadataCommand
from backend.text_search import SimpleJsonTokenizer
from backend.xmp_writer import read_xmp_metadata, write_xmp_metadata


def _make_jpg(path: Path) -> Path:
    img = Image.new("RGB", (32, 32), color=(90, 140, 210))
    img.save(path, format="JPEG", quality=85)
    return path


def test_xmp_iptc_location_roundtrip_and_undo(tmp_path: Path) -> None:
    photo = _make_jpg(tmp_path / "berlin_gate.jpg")

    # Initial write via WriteXmpMetadataCommand (including IPTC Location)
    cmd = WriteXmpMetadataCommand(
        target_paths=[str(photo)],
        rating=5,
        label="Green",
        title="Brandenburger Tor",
        location="Berlin, Pariser Platz",
        description="Golden hour shot",
    )
    assert cmd.execute() is True

    meta = read_xmp_metadata(str(photo))
    assert meta["rating"] == 5
    assert meta["label"] == "Green"
    assert meta["title"] == "Brandenburger Tor"
    assert meta["location"] == "Berlin, Pariser Platz"
    assert meta["description"] == "Golden hour shot"

    # Partial update clearing location while preserving title/rating
    write_xmp_metadata(str(photo), location="")
    meta2 = read_xmp_metadata(str(photo))
    assert meta2["location"] == ""
    assert meta2["title"] == "Brandenburger Tor"
    assert meta2["rating"] == 5

    # Undo removes newly created sidecar cleanly
    assert cmd.undo() is True
    assert not (tmp_path / "berlin_gate.jpg.xmp").exists()


def test_simple_json_tokenizer_viterbi_unigram_beats_greedy(tmp_path: Path) -> None:
    """Viterbi DP must choose higher total log-prob segmentation over naive longest-prefix greedy."""
    # Word "sonnenaufgang":
    # Greedy longest-prefix from "▁sonnenaufgang": picks "▁sonnena" (-12.0) + "uf" (-10.0) + "gang" (-3.0) = -25.0
    # Optimal Viterbi DP: picks "▁sonnen" (-2.0) + "auf" (-2.5) + "gang" (-2.0) = -6.5
    tok_json = {
        "model": {
            "type": "Unigram",
            "vocab": [
                ["<pad>", 0.0],
                ["</s>", 0.0],
                ["<unk>", -20.0],
                ["\u2581sonnena", -12.0],
                ["uf", -10.0],
                ["\u2581sonnen", -2.0],
                ["auf", -2.5],
                ["gang", -2.0],
            ],
        }
    }
    tok_path = tmp_path / "siglip2-tokenizer.json"
    tok_path.write_text(json.dumps(tok_json), encoding="utf-8")

    tok = SimpleJsonTokenizer(str(tok_path))
    # Force pure-Python path even if optional Rust `tokenizers` wheel is installed
    tok._rust_tokenizer = None
    assert tok._has_unigram_scores is True

    ids = tok.encode_ids("Sonnenaufgang")
    assert ids == [5, 6, 7]

    arr = tok.encode("Sonnenaufgang", context_length=8)
    assert arr.shape == (1, 8)
    assert arr[0, :4].tolist() == [5, 6, 7, 1]


def test_aesthetic_optional_npz_linear_and_mlp_heads(tmp_path: Path) -> None:
    """Optional `.npz` linear and 2-layer MLP heads load safely and score embeddings cleanly."""
    release_aesthetic_cache()
    dim = 8

    # 1. Linear head
    lin_path = tmp_path / "aesthetic_head_clip-vit-b32-text-int8.npz"
    w = np.zeros(dim, dtype=np.float32)
    w[0] = 3.0
    np.savez(lin_path, weights=w, bias=np.array([5.0], dtype=np.float32), scale=np.array([10.0]), offset=np.array([0.0]))

    head = load_aesthetic_npz_head(encoder_id="clip-vit-b32-text-int8", models_dir=str(tmp_path))
    assert head is not None and head["kind"] == "linear" and head["dim"] == dim

    v_good = np.zeros(dim, dtype=np.float32)
    v_good[0] = 1.0
    v_bad = np.zeros(dim, dtype=np.float32)
    v_bad[0] = -1.0
    assert score_embedding_with_npz_head(v_good, head) == 80.0
    assert score_embedding_with_npz_head(v_bad, head) == 20.0

    # End-to-end auto-discovery in score_photos_aesthetic without needing ONNX text encoder
    p1 = str(_make_jpg(tmp_path / "good.jpg"))
    p2 = str(_make_jpg(tmp_path / "bad.jpg"))
    scores = score_photos_aesthetic(
        [{"path": p1}, {"path": p2}],
        embeddings_by_path={p1: v_good, p2: v_bad},
        encoder_id="clip-vit-b32-text-int8",
        models_dir=str(tmp_path),
        use_cache=False,
    )
    assert scores[p1] == 80.0
    assert scores[p2] == 20.0

    # 2. 2-layer MLP head
    mlp_path = tmp_path / "mlp_head.npz"
    w1 = np.eye(dim, 4, dtype=np.float32)
    b1 = np.zeros(4, dtype=np.float32)
    w2 = np.array([4.0, 0.0, 0.0, 0.0], dtype=np.float32)
    b2 = np.array([3.5], dtype=np.float32)
    np.savez(mlp_path, w1=w1, b1=b1, w2=w2, b2=b2, scale=np.array([10.0]), offset=np.array([0.0]))

    mlp_head = load_aesthetic_npz_head(head_path=str(mlp_path))
    assert mlp_head is not None and mlp_head["kind"] == "mlp"
    assert score_embedding_with_npz_head(v_good, mlp_head) == 75.0
    assert score_embedding_with_npz_head(v_bad, mlp_head) == 35.0  # ReLU clamps negative hidden to 0 -> 3.5 * 10 = 35.0

    release_aesthetic_cache()

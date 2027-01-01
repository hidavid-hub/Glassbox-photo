"""Pydantic request schemas and application settings model for DupFinder Pro Web API."""

from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field

from config import DEFAULT_SIMILARITY_THRESHOLD


# ---------------------------------------------------------------------------
# Application Settings (Single Source of Truth)
# ---------------------------------------------------------------------------

class AppSettings(BaseModel):
    """Canonical persisted user settings schema for DupFinder Pro."""

    active_ai_model: Optional[str] = None
    compute_device: str = "auto"
    quarantine_path: str = ""
    default_exclude_patterns: str = ""
    preserve_earliest_date: bool = False
    default_cleanup_action: str = "vault"
    window_width: int = 1440
    window_height: int = 900
    window_x: Optional[int] = None
    window_y: Optional[int] = None
    theme: str = "dark"
    inspector_width: int = 480
    sidebar_collapsed: bool = False
    density: str = "comfortable"
    ignore_raw_jpeg_pairs: bool = True
    protect_derivative_copies: bool = False
    sync_xmp_sidecars: bool = True
    sidecar_extensions: list[str] = Field(
        default_factory=lambda: [".xmp", ".dop", ".pp3", ".cos"]
    )
    recent_folders: list[str] = Field(default_factory=list)
    catalog_provider: str = "lightroom"
    lightroom_catalog_path: Optional[str] = None
    darktable_catalog_path: Optional[str] = None
    face_culling_enabled: bool = True
    blink_ear_threshold: float = 0.20
    face_identity_enabled: bool = False
    face_cluster_threshold: float = 0.42
    auto_tag_threshold: float = 0.26
    auto_tag_suggest_threshold: float = 0.22
    auto_tag_max_per_photo: int = 5
    auto_tag_include_season: bool = False
    auto_tag_include_location: bool = True
    auto_tag_include_people: bool = True
    auto_tag_language: str = "en"
    xmp_sidecar_naming: str = "filename"
    map_online_tiles: bool = False
    map_tile_style: str = "dark"
    semantic_encoder: str = "auto"
    vlm_enabled: bool = False
    vlm_provider: str = "ollama"
    vlm_base_url: str = "http://127.0.0.1:11434"
    vlm_model: str = "qwen2.5vl:3b"
    vlm_language: str = "auto"
    vlm_benchmarks: dict[str, Any] = Field(default_factory=dict)
    show_catalog_edited_previews: bool = True
    last_workspace: str = "session"
    library_ai_search: bool = True
    library_auto_watch: bool = False
    library_include_offline: bool = True
    library_show_all: bool = False
    library_show_edited: bool = True
    library_sort: str = "date_desc"
    library_inspector_collapsed: bool = False
    library_stack_similar: bool = False
    library_stack_mode: str = "visual"
    library_stack_sensitivity: str = "balanced"
    library_stack_window: int = 300
    library_stack_only: bool = False
    session_show_all: bool = False
    show_help_hints: bool = True
    dismissed_ai_setup_banner: bool = False
    loupe_auto_advance: bool = True
    pair_raw_jpeg: bool = False
    offline_thumb_cache_mb: int = 500


DEFAULT_SETTINGS: dict[str, Any] = AppSettings().model_dump()


def build_default_settings(active_ai_model: Optional[str] = None) -> dict[str, Any]:
    """Returns a fresh copy of DEFAULT_SETTINGS with optional active AI model."""
    return AppSettings(active_ai_model=active_ai_model).model_dump()


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------

class ScanStartRequest(BaseModel):
    folders: list[str] = Field(default_factory=list)
    protected_folders: list[str] = Field(default_factory=list)
    mode: str = "exact"
    exact_algo: str = "xxHash"
    similar_algo: str = "dHash"
    ai_model: Optional[str] = None
    compute_device: Optional[str] = None
    threshold: int = DEFAULT_SIMILARITY_THRESHOLD
    file_types: Optional[str] = None
    exclude_patterns: Optional[str] = None
    min_size: Optional[Any] = 0
    max_size: Optional[Any] = 0
    min_date: Optional[Any] = None
    burst_mode: bool = False
    ignore_companion_pairs: Optional[bool] = None
    protect_derivative_copies: Optional[bool] = None
    query_image_path: Optional[str] = None
    query_text: Optional[str] = None
    keyword_sensitivity: Optional[str] = "balanced"
    top_k: Optional[int] = 200
    highlight_count: int = 25
    highlight_diversity: float = 0.5
    highlight_exclude_blinks: bool = True
    highlight_exclude_blurry: bool = True
    highlight_exclude_documents: bool = True


class ModelSelectRequest(BaseModel):
    model_name: str


class ModelCatalogActionRequest(BaseModel):
    model_id: str


class DeviceSelectRequest(BaseModel):
    device: str


class ProcessActionRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)
    mode: str = "trash"
    quarantine_path: Optional[str] = None
    preserve_earliest_date: bool = False
    sync_xmp: Optional[bool] = None


class OpenActionRequest(BaseModel):
    path: str
    target: str = "file"  # "file" | "folder"


class RenameActionRequest(BaseModel):
    path: str
    new_name: str
    sync_xmp: Optional[bool] = None


class ValidateFoldersRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)


class ValidateImageRequest(BaseModel):
    path: str = ""


class DeleteEmptyRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)


class HardlinkActionRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)


class FixExifDateRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)


class ConsolidateRequest(BaseModel):
    target_dir: str
    action: str = "copy_best"
    organize_by_date: bool = True
    dry_run: bool = True
    preserve_earliest_date: bool = False
    sync_xmp: Optional[bool] = None


class CopyToFolderRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)
    target_dir: str
    organize_by_date: bool = False
    sync_xmp: Optional[bool] = None
    numbered_prefix: bool = False


class IgnoreSetRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)


class VaultNamesRequest(BaseModel):
    vaulted_names: list[str] = Field(default_factory=list)


class ExportRequest(BaseModel):
    format: str = "html"  # "html" | "csv" | "json"


class ProfileSaveRequest(BaseModel):
    name: str
    folders: list[str] = Field(default_factory=list)
    protected_folders: list[str] = Field(default_factory=list)
    mode: str = "exact"
    exact_algo: str = "xxHash"
    similar_algo: str = "dHash"
    threshold: int = DEFAULT_SIMILARITY_THRESHOLD
    exclude_patterns: Optional[str] = None
    burst_mode: bool = False


class ExplorerMenuRequest(BaseModel):
    enabled: bool


class InstanceFocusRequest(BaseModel):
    folders: list[str] = Field(default_factory=list)
    reverse_image: Optional[str] = None
    token: str = Field(default="")


class LightroomCatalogRequest(BaseModel):
    catalog_path: Optional[str] = None
    path: Optional[str] = None


class LightroomExportRejectsRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)


class CatalogDialogRequest(BaseModel):
    provider: Optional[str] = None


class CatalogConnectRequest(BaseModel):
    provider: Optional[str] = None
    catalog_path: Optional[str] = None
    path: Optional[str] = None


class CatalogExportRejectsRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)
    provider: Optional[str] = None


class CatalogActionGroup(BaseModel):
    model_config = {"extra": "ignore"}

    leader: str = ""
    members: list[str] = Field(default_factory=list)
    label: str = ""
    # Frontend alias fields (v8.3.0)
    best_path: str = ""
    paths: list[str] = Field(default_factory=list)
    name: str = ""


class CatalogActionTag(BaseModel):
    model_config = {"extra": "ignore"}

    tag: str
    paths: list[str] = Field(default_factory=list)


class CatalogExportActionsRequest(BaseModel):
    model_config = {"extra": "ignore"}

    provider: Optional[str] = None
    pick_paths: list[str] = Field(default_factory=list)
    reject_paths: list[str] = Field(default_factory=list)
    include_picks: bool = True
    include_rejects: bool = True
    include_labels: bool = True
    include_groups: bool = True
    include_tags: bool = True
    include_ratings: bool = False
    ratings: dict[str, list[str]] = Field(default_factory=dict)
    color_labels: dict[str, list[str]] = Field(default_factory=dict)
    groups: list[CatalogActionGroup] = Field(default_factory=list)
    tags: list[CatalogActionTag] = Field(default_factory=list)
    # Single-tag shorthand sent by Web-UI
    tag: Optional[str] = None
    tag_paths: list[str] = Field(default_factory=list)


class CatalogOpenPluginFolderRequest(BaseModel):
    provider: Optional[str] = None


class AutoTagSuggestRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(default_factory=list)
    auto_tag_threshold: Optional[float] = None
    auto_tag_suggest_threshold: Optional[float] = None
    max_per_photo: Optional[int] = None
    include_season: Optional[bool] = None
    include_location: Optional[bool] = None
    include_people: Optional[bool] = None
    language: Optional[str] = None


class AutoTagApplyRequest(BaseModel):
    model_config = {"extra": "ignore"}

    items: dict[str, list[str]] = Field(default_factory=dict)
    xmp_sidecar_naming: Optional[str] = None


class HighlightsPickRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(default_factory=list)
    count: int = 25
    diversity: float = 0.5
    exclude_blinks: bool = True
    exclude_blurry: bool = True
    exclude_documents: bool = True


class PeopleClusterRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(default_factory=list)
    threshold: Optional[float] = None


class PersonIdentifyPhotoRequest(BaseModel):
    model_config = {"extra": "ignore"}

    path: str
    threshold: Optional[float] = None


class PersonPatchRequest(BaseModel):
    model_config = {"extra": "ignore"}

    name: Optional[str] = None
    is_priority: Optional[bool] = None


class PeopleMergeRequest(BaseModel):
    model_config = {"extra": "ignore"}

    source_person_id: str
    target_person_id: str


class PeopleUnassignRequest(BaseModel):
    model_config = {"extra": "ignore"}

    path: str
    face_index: int = 0
    propagate_similar: bool = False
    propagate_threshold: Optional[float] = Field(default=None, ge=0.35, le=0.90)


class ClutterAnalyzeRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(default_factory=list)


class SurveySessionRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(..., min_length=1, max_length=2000)
    title: str = Field(default="Survey View", max_length=160)
    selected_paths: list[str] = Field(default_factory=list, max_length=2000)


class SurveyKnockoutRequest(BaseModel):
    model_config = {"extra": "ignore"}

    path: str = Field(..., min_length=1)
    knocked_out: bool = True


class SurveyMarksRequest(BaseModel):
    model_config = {"extra": "ignore"}

    winners: list[str] = Field(default_factory=list, max_length=5000)
    losers: list[str] = Field(default_factory=list, max_length=5000)


class LibraryRootAddRequest(BaseModel):
    model_config = {"extra": "ignore"}

    path: str = Field(..., min_length=1)
    label: str = ""
    is_protected: bool = False


class LibrarySyncRequest(BaseModel):
    model_config = {"extra": "ignore"}

    root_id: Optional[int] = None
    root_ids: Optional[list[int]] = None
    force_reindex: bool = False
    compute_clip: bool = False


class OcrExtractRequest(BaseModel):
    model_config = {"extra": "ignore"}

    path: str = Field(..., min_length=1)
    force: bool = False


class OcrBatchRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(default_factory=list, max_length=500)
    source: str = Field(default="library", max_length=32)


class OcrDocDedupRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(default_factory=list, max_length=500)
    min_jaccard: float = Field(default=0.55, ge=0.2, le=0.95)


class PeopleRebuildPrototypesRequest(BaseModel):
    model_config = {"extra": "ignore"}

    person_id: Optional[str] = None
    max_prototypes: int = Field(default=5, ge=1, le=5)


class VideoSceneIndexRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(default_factory=list, max_length=200)
    interval_sec: float = Field(default=8.0, ge=1.0, le=120.0)
    max_frames: int = Field(default=30, ge=1, le=120)


class VideoGrabFrameRequest(BaseModel):
    model_config = {"extra": "ignore"}

    path: str = Field(..., min_length=1)
    timestamp_sec: float = Field(default=0.0, ge=0.0)


class MapSettingsRequest(BaseModel):
    model_config = {"extra": "ignore"}

    online_tiles: bool = False
    tile_style: str = Field(default="dark", max_length=16)


class SemanticEncoderSelectRequest(BaseModel):
    model_config = {"extra": "ignore"}

    encoder: str = Field(..., min_length=1, max_length=32)


class OcrEngineSelectRequest(BaseModel):
    model_config = {"extra": "ignore"}

    engine: str = Field(..., min_length=1, max_length=32)


class PeopleAssignRequest(BaseModel):
    model_config = {"extra": "ignore"}

    path: str
    face_index: int = 0
    person_id: Optional[str] = None
    new_person_name: Optional[str] = None
    propagate_similar: bool = False
    propagate_threshold: Optional[float] = None


class SettingsPatchRequest(BaseModel):
    model_config = {"extra": "ignore"}

    active_ai_model: Optional[str] = None
    compute_device: Optional[str] = None
    quarantine_path: Optional[str] = None
    default_exclude_patterns: Optional[str] = None
    preserve_earliest_date: Optional[bool] = None
    default_cleanup_action: Optional[str] = None
    window_width: Optional[int] = None
    window_height: Optional[int] = None
    window_x: Optional[int] = None
    window_y: Optional[int] = None
    theme: Optional[str] = None
    inspector_width: Optional[int] = None
    sidebar_collapsed: Optional[bool] = None
    density: Optional[str] = None
    ignore_raw_jpeg_pairs: Optional[bool] = None
    protect_derivative_copies: Optional[bool] = None
    sync_xmp_sidecars: Optional[bool] = None
    sidecar_extensions: Optional[list[str]] = None
    recent_folders: Optional[list[str]] = None
    catalog_provider: Optional[str] = None
    lightroom_catalog_path: Optional[str] = None
    darktable_catalog_path: Optional[str] = None
    face_culling_enabled: Optional[bool] = None
    blink_ear_threshold: Optional[float] = None
    face_identity_enabled: Optional[bool] = None
    face_cluster_threshold: Optional[float] = None
    auto_tag_threshold: Optional[float] = None
    auto_tag_suggest_threshold: Optional[float] = None
    auto_tag_max_per_photo: Optional[int] = None
    auto_tag_include_season: Optional[bool] = None
    auto_tag_include_location: Optional[bool] = None
    auto_tag_include_people: Optional[bool] = None
    auto_tag_language: Optional[str] = None
    xmp_sidecar_naming: Optional[str] = None
    map_online_tiles: Optional[bool] = None
    map_tile_style: Optional[str] = None
    semantic_encoder: Optional[str] = None
    vlm_enabled: Optional[bool] = None
    vlm_provider: Optional[str] = None
    vlm_base_url: Optional[str] = None
    vlm_model: Optional[str] = None
    vlm_language: Optional[str] = None
    show_catalog_edited_previews: Optional[bool] = None
    last_workspace: Optional[str] = None
    library_ai_search: Optional[bool] = None
    library_auto_watch: Optional[bool] = None
    library_include_offline: Optional[bool] = None
    library_show_all: Optional[bool] = None
    library_show_edited: Optional[bool] = None
    library_sort: Optional[str] = Field(default=None, max_length=32)
    library_inspector_collapsed: Optional[bool] = None
    library_stack_similar: Optional[bool] = None
    library_stack_mode: Optional[str] = Field(default=None, pattern="^(visual|burst)$")
    library_stack_sensitivity: Optional[str] = Field(default=None, pattern="^(strict|balanced|loose)$")
    library_stack_window: Optional[int] = Field(default=None, ge=5, le=86400)
    library_stack_only: Optional[bool] = None
    session_show_all: Optional[bool] = None
    show_help_hints: Optional[bool] = None
    dismissed_ai_setup_banner: Optional[bool] = None
    loupe_auto_advance: Optional[bool] = None
    pair_raw_jpeg: Optional[bool] = None
    offline_thumb_cache_mb: Optional[int] = Field(None, ge=0, le=4096)


class ReverseFaceSearchRequest(BaseModel):
    image_b64: Optional[str] = None
    path: Optional[str] = None
    face_index: Optional[int] = Field(default=None, ge=0, le=64)
    threshold: float = Field(default=0.42, ge=0.20, le=0.90)
    max_results: int = Field(default=200, ge=1, le=500)


class ReverseFaceSavePersonRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    paths: list[str] = Field(..., min_length=1, max_length=200)
    merge_person_id: Optional[str] = None


class CollectionCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    kind: str = Field(default="manual")
    query: dict[str, Any] = Field(default_factory=dict)
    paths: list[str] = Field(default_factory=list, max_length=500)


class CollectionUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    query: Optional[dict[str, Any]] = None


class CollectionItemsRequest(BaseModel):
    paths: list[str] = Field(..., min_length=1, max_length=500)


class XmpMetadataWriteRequest(BaseModel):
    paths: list[str] = Field(..., min_length=1, max_length=200)
    rating: Optional[int] = Field(default=None, ge=-1, le=5)
    label: Optional[str] = Field(default=None, max_length=32)
    title: Optional[str] = Field(default=None, max_length=500)
    description: Optional[str] = Field(default=None, max_length=4000)
    location: Optional[str] = Field(default=None, max_length=300)
    tags: Optional[list[str]] = Field(default=None, max_length=200)
    add_tags: Optional[list[str]] = Field(default=None, max_length=100)
    remove_tags: Optional[list[str]] = Field(default=None, max_length=100)


class XmpEnrichItem(BaseModel):
    model_config = {"extra": "ignore"}

    path: str = Field(..., min_length=1)
    title: Optional[str] = Field(default=None, max_length=500)
    description: Optional[str] = Field(default=None, max_length=4000)
    rating: Optional[int] = Field(default=None, ge=-1, le=5)
    label: Optional[str] = Field(default=None, max_length=32)
    tags: Optional[list[str]] = Field(default=None, max_length=64)


class XmpEnrichRequest(BaseModel):
    model_config = {"extra": "ignore"}

    items: list[XmpEnrichItem] = Field(..., min_length=1, max_length=200)
    xmp_sidecar_naming: Optional[str] = None


class XmpGpsWriteRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(default_factory=list, max_length=500)
    gps_lat: Optional[float] = None
    gps_lon: Optional[float] = None
    clear: bool = False
    xmp_sidecar_naming: Optional[str] = None


class GpxGeotagRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(default_factory=list, max_length=2000)
    gpx_xml: str = Field(default="")
    gpx_xmls: Optional[list[str]] = Field(default=None, max_length=64)
    timezone_offset_min: int = Field(default=0, ge=-840, le=840)
    clock_drift_sec: int = Field(default=0, ge=-86400, le=86400)
    max_gap_sec: int = Field(default=1800, ge=0, le=86400)
    xmp_sidecar_naming: Optional[str] = None


class XmpTemplateUpsertRequest(BaseModel):
    model_config = {"extra": "ignore"}

    id: Optional[str] = Field(default=None, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    creator: str = Field(default="", max_length=200)
    rights: str = Field(default="", max_length=300)
    usage_terms: str = Field(default="", max_length=400)
    location: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=64)
    overwrite_existing: bool = False


class XmpTemplateApplyRequest(BaseModel):
    model_config = {"extra": "ignore"}

    template_id: Optional[str] = Field(default=None, max_length=64)
    paths: list[str] = Field(default_factory=list, max_length=2000)
    creator: Optional[str] = Field(default=None, max_length=200)
    rights: Optional[str] = Field(default=None, max_length=300)
    usage_terms: Optional[str] = Field(default=None, max_length=400)
    location: Optional[str] = Field(default=None, max_length=200)
    tags: Optional[list[str]] = Field(default=None, max_length=64)
    overwrite_existing: Optional[bool] = None
    xmp_sidecar_naming: Optional[str] = None


class XmpConflictCheckRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(..., min_length=1, max_length=500)


class XmpConflictResolveRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(..., min_length=1, max_length=500)
    direction: Literal["keep_glassbox", "reload_xmp"]


class DarktableImportSelectionRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(..., min_length=1, max_length=500)
    collection_name: Optional[str] = Field(default=None, max_length=160)
    launch_darktable: bool = False


class IntegrityScrubRequest(BaseModel):
    root_id: Optional[int] = None
    root_ids: Optional[list[int]] = None
    only_unscrubbed: bool = False
    max_files: Optional[int] = Field(default=None, ge=1, le=500000)


class IntegrityExportRequest(BaseModel):
    format: Literal["csv", "json"] = "json"
    root_id: Optional[int] = None
    root_ids: Optional[list[int]] = None


class BackupSyncRequest(BaseModel):
    model_config = {"extra": "ignore"}

    paths: list[str] = Field(default_factory=list, max_length=5000)
    scope: Optional[str] = Field(default=None, max_length=32)
    min_rating: int = Field(default=4, ge=1, le=5)
    root_id: Optional[int] = None
    root_ids: Optional[list[int]] = None
    max_files: int = Field(default=500, ge=1, le=5000)
    target_dir: str = Field(..., min_length=1, max_length=1024)
    organize_by_date: bool = True
    sync_sidecars: bool = True
    register_target_root: bool = True
    allow_same_drive: bool = False


class BackupExportRequest(BaseModel):
    model_config = {"extra": "ignore"}

    format: Literal["csv", "json"] = "json"
    scope: str = Field(default="important", max_length=32)
    min_rating: int = Field(default=4, ge=1, le=5)
    root_id: Optional[int] = None
    root_ids: Optional[list[int]] = None
    include_offline: bool = True


class TasteTrainRequest(BaseModel):
    album_ids: list[int] = Field(default_factory=list, max_length=50)
    use_unrated_background: bool = True
    model_id: Optional[str] = Field(default=None, max_length=80)


class PhotobookSequenceRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=300)
    collection_id: Optional[int] = None


class PhotobookPrintCheckRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=300)
    collection_id: Optional[int] = None


class GalleryExportRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=200)
    collection_id: Optional[int] = Field(default=None, ge=1)
    scope: Optional[str] = Field(default=None, pattern=r"^(winners|paths|collection)$")
    title: str = Field(default="Photo Selection", min_length=1, max_length=120)
    layout: str = Field(default="gallery", pattern=r"^(gallery|contact_sheet)$")
    max_dim: int = Field(default=1200, ge=320, le=2000)
    quality: int = Field(default=82, ge=55, le=95)
    include_exif: bool = True
    columns: int = Field(default=4, ge=2, le=6)


class VlmModelPullRequest(BaseModel):
    model: str = Field(..., min_length=1, max_length=96)
    base_url: Optional[str] = Field(default=None, max_length=200)


class VlmModelDeleteRequest(BaseModel):
    model: str = Field(..., min_length=1, max_length=96)
    base_url: Optional[str] = Field(default=None, max_length=200)


class VlmBenchmarkRequest(BaseModel):
    model: Optional[str] = Field(default=None, max_length=96)
    provider: Optional[str] = Field(default=None, max_length=32)
    base_url: Optional[str] = Field(default=None, max_length=200)


class VlmCompareRequest(BaseModel):
    paths: list[str] = Field(..., min_length=2, max_length=8)
    question: str = Field(default="", max_length=600)
    model: Optional[str] = Field(default=None, max_length=96)
    provider: Optional[str] = Field(default=None, max_length=32)
    base_url: Optional[str] = Field(default=None, max_length=200)
    language: Optional[str] = Field(default=None, max_length=16)


class VlmCaptionRequest(BaseModel):
    paths: list[str] = Field(..., min_length=1, max_length=20)
    language: str = Field(default="en", max_length=16)
    style: str = Field(default="concise", max_length=32)
    include_tags: bool = True
    model: Optional[str] = Field(default=None, max_length=96)
    provider: Optional[str] = Field(default=None, max_length=32)
    base_url: Optional[str] = Field(default=None, max_length=200)


class VlmFilterRequest(BaseModel):
    paths: list[str] = Field(..., min_length=1, max_length=24)
    condition: str = Field(..., min_length=1, max_length=500)
    model: Optional[str] = Field(default=None, max_length=96)
    provider: Optional[str] = Field(default=None, max_length=32)
    base_url: Optional[str] = Field(default=None, max_length=200)


class LibraryHighlightsRequest(BaseModel):
    count: int = Field(default=25, ge=1, le=200)
    diversity: float = Field(default=0.5, ge=0.0, le=1.0)
    exclude_blinks: bool = True
    exclude_blurry: bool = True
    exclude_documents: bool = True
    aesthetic_weight: float = Field(default=0.25, ge=0.0, le=1.0)
    personal_taste_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    q: str = ""
    semantic: bool = False
    sensitivity: str = "balanced"
    root_id: Optional[int] = None
    root_ids: Optional[list[int]] = None
    year: Optional[int] = None
    month: Optional[int] = None
    camera: Optional[str] = None
    lens: Optional[str] = None
    place: Optional[str] = None
    person: Optional[str] = None
    tag: Optional[str] = None
    collection_id: Optional[int] = None
    min_rating: Optional[int] = None
    xmp_label: Optional[str] = None
    catalog_status: Optional[str] = None
    lat_min: Optional[float] = None
    lat_max: Optional[float] = None
    lon_min: Optional[float] = None
    lon_max: Optional[float] = None
    include_offline: bool = False


class LibraryStacksRequest(BaseModel):
    mode: str = Field(default="visual", pattern="^(visual|burst)$")
    stack_sensitivity: str = Field(default="balanced", pattern="^(strict|balanced|loose)$")
    time_window_sec: int = Field(default=300, ge=5, le=86400)
    min_stack_size: int = Field(default=2, ge=2, le=50)
    only_stacks: bool = False
    sort: str = "date_desc"
    q: str = ""
    semantic: bool = False
    sensitivity: str = "balanced"
    root_id: Optional[int] = None
    root_ids: Optional[list[int]] = None
    year: Optional[int] = None
    month: Optional[int] = None
    date_from: Optional[Union[float, int, str]] = None
    date_to: Optional[Union[float, int, str]] = None
    camera: Optional[str] = None
    lens: Optional[str] = None
    place: Optional[str] = None
    person: Optional[str] = None
    tag: Optional[str] = None
    is_blink: Optional[bool] = None
    any_smile: Optional[bool] = None
    any_eye_contact: Optional[bool] = None
    clutter_type: Optional[str] = None
    exposure_status: Optional[str] = None
    edited_only: Optional[bool] = None
    collection_id: Optional[int] = None
    min_rating: Optional[int] = None
    xmp_label: Optional[str] = None
    survey_mark: Optional[str] = None
    catalog_status: Optional[str] = None
    lat_min: Optional[float] = None
    lat_max: Optional[float] = None
    lon_min: Optional[float] = None
    lon_max: Optional[float] = None
    include_offline: bool = False
    pair_raw_jpeg: Optional[bool] = None


class LibraryBracketsRequest(BaseModel):
    model_config = {"extra": "ignore"}

    root_id: Optional[int] = None
    root_ids: Optional[list[int]] = None
    include_offline: bool = False
    hdr_max_gap_sec: float = Field(default=5.0, ge=0.5, le=60.0)
    focus_max_gap_sec: float = Field(default=3.0, ge=0.5, le=30.0)
    pano_max_gap_sec: float = Field(default=8.0, ge=0.5, le=60.0)
    min_hdr_ev_span: float = Field(default=0.65, ge=0.3, le=6.0)
    enrich_exif: bool = False
    limit: int = Field(default=5000, ge=10, le=50000)


class LibraryBracketsExportRequest(BaseModel):
    model_config = {"extra": "ignore"}

    root_id: Optional[int] = None
    root_ids: Optional[list[int]] = None
    include_offline: bool = False
    provider: Optional[str] = None
    kinds: list[str] = Field(default_factory=lambda: ["hdr", "focus_stack", "pano"])
    limit: int = Field(default=5000, ge=10, le=50000)


class StackExclusionRequest(BaseModel):
    model_config = {"extra": "ignore"}

    path: str = Field(..., min_length=1, max_length=4096)


class PeopleRematchUnnamedRequest(BaseModel):
    model_config = {"extra": "ignore"}

    threshold: Optional[float] = Field(default=None, ge=0.30, le=0.70)


class OpenReleaseUrlRequest(BaseModel):
    url: Optional[str] = None


__all__ = [
    "AppSettings",
    "DEFAULT_SETTINGS",
    "build_default_settings",
    "ScanStartRequest",
    "ModelSelectRequest",
    "ModelCatalogActionRequest",
    "DeviceSelectRequest",
    "ProcessActionRequest",
    "OpenActionRequest",
    "RenameActionRequest",
    "ValidateFoldersRequest",
    "ValidateImageRequest",
    "DeleteEmptyRequest",
    "HardlinkActionRequest",
    "FixExifDateRequest",
    "ConsolidateRequest",
    "CopyToFolderRequest",
    "IgnoreSetRequest",
    "VaultNamesRequest",
    "ExportRequest",
    "ProfileSaveRequest",
    "ExplorerMenuRequest",
    "InstanceFocusRequest",
    "LightroomCatalogRequest",
    "LightroomExportRejectsRequest",
    "CatalogDialogRequest",
    "CatalogConnectRequest",
    "CatalogActionGroup",
    "CatalogActionTag",
    "CatalogExportActionsRequest",
    "CatalogExportRejectsRequest",
    "CatalogOpenPluginFolderRequest",
    "AutoTagSuggestRequest",
    "AutoTagApplyRequest",
    "HighlightsPickRequest",
    "PeopleClusterRequest",
    "PersonIdentifyPhotoRequest",
    "PersonPatchRequest",
    "PeopleMergeRequest",
    "PeopleUnassignRequest",
    "PeopleAssignRequest",
    "ClutterAnalyzeRequest",
    "SurveySessionRequest",
    "SurveyKnockoutRequest",
    "SurveyMarksRequest",
    "LibraryRootAddRequest",
    "LibrarySyncRequest",
    "OcrExtractRequest",
    "OcrBatchRequest",
    "OcrDocDedupRequest",
    "OcrEngineSelectRequest",
    "PeopleRebuildPrototypesRequest",
    "VideoSceneIndexRequest",
    "VideoGrabFrameRequest",
    "MapSettingsRequest",
    "SemanticEncoderSelectRequest",
    "ReverseFaceSearchRequest",
    "ReverseFaceSavePersonRequest",
    "CollectionCreateRequest",
    "CollectionUpdateRequest",
    "CollectionItemsRequest",
    "XmpMetadataWriteRequest",
    "XmpGpsWriteRequest",
    "GpxGeotagRequest",
    "XmpTemplateUpsertRequest",
    "XmpTemplateApplyRequest",
    "XmpEnrichItem",
    "XmpEnrichRequest",
    "XmpConflictCheckRequest",
    "XmpConflictResolveRequest",
    "DarktableImportSelectionRequest",
    "IntegrityScrubRequest",
    "IntegrityExportRequest",
    "BackupSyncRequest",
    "BackupExportRequest",
    "TasteTrainRequest",
    "PhotobookSequenceRequest",
    "PhotobookPrintCheckRequest",
    "GalleryExportRequest",
    "VlmModelPullRequest",
    "VlmModelDeleteRequest",
    "VlmBenchmarkRequest",
    "VlmCompareRequest",
    "VlmCaptionRequest",
    "VlmFilterRequest",
    "LibraryHighlightsRequest",
    "LibraryStacksRequest",
    "LibraryBracketsRequest",
    "LibraryBracketsExportRequest",
    "StackExclusionRequest",
    "PeopleRematchUnnamedRequest",
    "OpenReleaseUrlRequest",
    "SettingsPatchRequest",
]

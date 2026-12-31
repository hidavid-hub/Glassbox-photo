/**
 * GlassBox Photo — Zero-Build Desktop-Web-UI Controller
 */
import { CompareInspector, formatBitrate, formatDuration, isAudioMeta } from "./compare.js";
import { createCatalogBridgeController } from "./catalog_bridge_ui.js";
import { createDashboardController } from "./dashboard_controller.js";
import { createPeopleManager } from "./people.js";
import { ReviewOverlay } from "./review.js";
import { SurveyOverlay } from "./survey.js";
import { LibraryView } from "./library.js";
import { createPhotobookModal } from "./photobook.js";
import { createVlmController } from "./vlm.js";
import { createAutoTagController } from "./autotag.js";
import { createXmpEditorController } from "./xmp_editor.js";
import { createAlbumsModalController } from "./albums_modal.js";
import { createReverseFaceController } from "./reverse_face.js";
import { createCommandPaletteController } from "./command_palette.js";
import { createModelManagerController } from "./model_manager.js";
import { createMobileCompanionController } from "./mobile_companion_ui.js";
import { createBatchRenameController } from "./batch_rename.js";
import { createGalleryExportController } from "./gallery_export_ui.js";
import { createCardIngestController } from "./ingest_modal.js";
import {
  createResultsViewController,
  formatClutterLabel,
  formatExposureLabel,
  formatSensitivityLabel,
  hasClutterMeta,
  isExposureIssueMeta,
} from "./results_view.js";
import {
  apiFetch,
  clampInspectorWidth,
  copyToClipboard,
  escapeHtml,
  formatBlinkTooltip,
  formatBytes,
  formatEta,
  formatEyeFocusTooltip,
  formatVersionBadge,
  getFileBasename,
  extractXmpLeafTag,
  renderCatalogPillsHtml,
  renderXmpTagPillsHtml,
  showToast,
  splitFilenameStemExt,
  writeTextToClipboard,
} from "/static/utils.js";

const VIDEO_EXTS = new Set(["MP4", "MKV", "MOV", "AVI", "WEBM", "WMV", "M4V", "FLV", "MPG", "MPEG"]);
const DEFAULT_GITHUB_RELEASES_URL = "https://github.com/hidavid-hub/Glassbox-photo/releases";
const FALLBACK_THIRD_PARTY_LICENSES = [
  { name: "CLIP", license: "MIT" },
  { name: "DINOv2", license: "Apache-2.0" },
  { name: "MobileNetV2", license: "Apache-2.0" },
  { name: "FFmpeg/PyAV", license: "LGPL-2.1+" },
  { name: "LibRaw/rawpy", license: "LGPL-2.1 / CDDL" },
  { name: "libheif", license: "LGPL-3.0" },
  { name: "ONNX Runtime/DirectML", license: "MIT" },
  { name: "Core Stack", license: "MIT / BSD-3-Clause / HPND" },
];
const prefetchedThumbs = new Set();

const state = {
  folders: [],
  protectedFolders: new Set(),
  mode: "similar",
  viewMode: "list",
  queryImagePath: "",
  queryImageMeta: null,
  keywordQuery: "",
  keywordSensitivity: "balanced",
  keywordSearchInfo: null,
  highlightCount: 25,
  highlightDiversity: 0.5,
  highlightExcludeBlinks: true,
  highlightExcludeBlurry: true,
  modelCatalog: [],
  modelCatalogBusyIds: new Set(),
  scanning: false,
  workspace: "session",
  activeTab: "results",
  dashboardSubTab: "overview",
  gearAnalytics: null,
  gearSource: "session",
  dashboardOverviewSource: "session",
  libraryDashboard: null,
  backupAudit: null,
  backupAuditScope: "important",
  backupSyncStatus: null,
  gearBlurDiagnosing: false,
  faceIdentityEnabled: false,
  faceClusterThreshold: 0.42,
  autoTagIncludePeople: true,
  personFilter: null,
  gearFilter: null,
  clutterAnalyzing: false,
  surveyPopoutActive: false,
  inspectorOcrPath: null,
  inspectorOcrText: "",
  inspectorOcrBoxes: [],
  inspectorOcrBoxesVisible: false,
  inspectorOcrBusy: false,
  libVideoPath: null,
  settingsTab: "general",
  query: "",
  sort: "default",
  quickFilter: "all",
  resultFilter: "all",
  totalSets: 0,
  totalWastedSpace: 0,
  dashboardStats: { space_by_folder: {}, space_by_type: {}, cloned_folders: [], health_issues: [] },
  sets: [],
  emptyFolders: [],
  selectedPaths: new Set(),
  selectedEmptyFolders: new Set(),
  focusedPath: null,
  compareSetId: null,
  compareAPath: null,
  compareBPath: null,
  quarantinePath: "",
  vaultItems: [],
  vaultTotalBytes: 0,
  vaultTotalCount: 0,
  vaultQuery: "",
  selectedVaultNames: new Set(),
  contextPath: null,
  renameTargetPath: null,
  profiles: [],
  theme: "dark",
  density: "comfortable",
  sidebarCollapsed: false,
  inspectorWidth: 440,
  actionInProgress: false,
  defaultAction: "trash",
  preserveEarliestDate: false,
  faceCullingEnabled: false,
  blinkEarThreshold: 0.20,
  capabilities: {
    face_culling: false,
    face_culling_ready: false,
    text_encoder_ready: false,
    siglip2_ready: false,
  },
  dismissedAiSetupBanner: false,
  aiSetupBootstrapped: false,
  loupeAutoAdvance: true,
  ignoreCompanionPairs: false,
  protectDerivativeCopies: false,
  syncXmpSidecars: false,
  sidecarExtensions: [".xmp", ".dop", ".pp3", ".cos"],
  lastSavedSidecarExtensions: ".xmp, .dop, .pp3, .cos",
  recentFolders: [],
  ignoredCount: 0,
  explorerMenu: { supported: false, enabled: false },
  hasInitialFolders: false,
  hasPreviousSession: false,
  lastSavedExcludePatterns: "",
  videoSupported: true,
  videoBackend: null,
  audioSupported: true,
  audioBackend: null,
  aiModels: [],
  activeAiModel: null,
  aiProviders: [],
  aiBackend: null,
  computeDevice: "auto",
  gpuAvailable: false,
  gpuInfo: null,
  activeProvider: "CPUExecutionProvider",
  sessionShowAll: false,
  sessionGridPage: 0,
  catalogProvider: "lightroom",
  lightroom: { connected: false, catalogPath: "", photoCount: 0, ratedCount: 0, pendingRejects: 0 },
  catalogAudit: null,
  showCatalogEditedPreviews: true,
  previewRev: 0,
  autoTagThreshold: 0.26,
  autoTagSuggestThreshold: 0.22,
  autoTagMaxPerPhoto: 5,
  autoTagIncludeSeason: false,
  autoTagIncludeLocation: true,
  autoTagLanguage: "en",
  xmpSidecarNaming: "filename",
  canUndo: false,
  undoLabel: "",
  redoLabel: "",
  latestReleaseUrl: DEFAULT_GITHUB_RELEASES_URL,
  updateCheckBusy: false,
};

const virtualList = {
  offsets: [],
  totalHeight: 0,
  startIdx: -1,
  endIdx: -1,
  rafId: null,
  topSpacer: null,
  itemsEl: null,
  bottomSpacer: null,
  mounted: false,
};

// DOM References
const el = {
  appShell: document.getElementById("app-shell"),
  aiSetupBanner: document.getElementById("ai-setup-banner"),
  aiSetupBannerText: document.getElementById("ai-setup-banner-text"),
  btnAiSetupInstall: document.getElementById("btn-ai-setup-install"),
  btnAiSetupManage: document.getElementById("btn-ai-setup-manage"),
  btnAiSetupDismiss: document.getElementById("btn-ai-setup-dismiss"),
  workspace: document.getElementById("workspace"),
  appName: document.getElementById("app-name"),
  appVersion: document.getElementById("app-version"),
  badgeResults: document.getElementById("badge-results-count"),
  badgeVault: document.getElementById("badge-vault-count"),
  btnToggleSidebar: document.getElementById("btn-toggle-sidebar"),
  btnToggleHelpHints: document.getElementById("btn-toggle-help-hints"),
  gbHintTooltip: document.getElementById("gb-hint-tooltip"),
  btnThemeToggle: document.getElementById("btn-theme-toggle"),
  iconSun: document.getElementById("icon-sun"),
  iconMoon: document.getElementById("icon-moon"),
  btnUndo: document.getElementById("btn-undo"),
  btnRedo: document.getElementById("btn-redo"),

  btnCmdPalette: document.getElementById("btn-cmd-palette"),
  btnSettings: document.getElementById("btn-settings"),
  settingsPopover: document.getElementById("settings-popover"),
  settingsTabs: document.getElementById("settings-tabs"),
  settingsAboutVersion: document.getElementById("settings-about-version"),
  btnOpenShortcuts: document.getElementById("btn-open-shortcuts"),
  selectAiModel: document.getElementById("select-ai-model"),
  settingsAiProviders: document.getElementById("settings-ai-providers"),
  selectComputeDevice: document.getElementById("select-compute-device"),
  badgeComputeProvider: document.getElementById("badge-compute-provider"),
  btnOpenModelManager: document.getElementById("btn-open-model-manager"),
  aiModelInlineInfo: document.getElementById("ai-model-inline-info"),
  aiModelActiveLabel: document.getElementById("ai-model-active-label"),
  aiModelComputeBadge: document.getElementById("ai-model-compute-badge"),
  btnOpenAiSettings: document.getElementById("btn-open-ai-settings"),
  settingsCacheStats: document.getElementById("settings-cache-stats"),
  btnCachePrune: document.getElementById("btn-cache-prune"),
  btnCacheCompact: document.getElementById("btn-cache-compact"),
  btnCacheClear: document.getElementById("btn-cache-clear"),
  selectOfflineThumbCacheMb: document.getElementById("select-offline-thumb-cache-mb"),
  offlineThumbCacheStats: document.getElementById("offline-thumb-cache-stats"),
  btnClearOfflineThumbCache: document.getElementById("btn-clear-offline-thumb-cache"),
  selectDefaultAction: document.getElementById("select-default-action"),
  togglePreserveDate: document.getElementById("toggle-preserve-date"),
  chkFaceCullingEnabled: document.getElementById("chk-face-culling-enabled"),
  faceCullingStatusText: document.getElementById("face-culling-status-text"),
  btnFaceModelsShortcut: document.getElementById("btn-face-models-shortcut"),
  inputBlinkEarThreshold: document.getElementById("input-blink-ear-threshold"),
  blinkEarValue: document.getElementById("blink-ear-value"),
  toggleIgnoreCompanionPairs: document.getElementById("toggle-ignore-companion-pairs"),
  toggleProtectDerivatives: document.getElementById("toggle-protect-derivatives"),
  toggleSyncXmp: document.getElementById("toggle-sync-xmp"),
  inputSidecarExtensions: document.getElementById("input-sidecar-extensions"),
  catalogProviderControl: document.getElementById("catalog-provider-control"),
  lrStatusText: document.getElementById("lr-status-text"),
  btnLrDetect: document.getElementById("btn-lr-detect"),
  btnLrConnect: document.getElementById("btn-lr-connect"),
  btnCatalogRefresh: document.getElementById("btn-catalog-refresh"),
  btnLrDisconnect: document.getElementById("btn-lr-disconnect"),
  btnLrPluginFolder: document.getElementById("btn-lr-plugin-folder"),
  btnInstallLrPlugin: document.getElementById("btn-install-lr-plugin"),
  btnInstallDtBridge: document.getElementById("btn-install-dt-bridge"),
  lrDetectedList: document.getElementById("lr-detected-list"),
  chkCatalogEditedPreviews: document.getElementById("chk-catalog-edited-previews"),
  catalogPreviewCacheHint: document.getElementById("catalog-preview-cache-hint"),
  settingsAutotagSection: document.getElementById("settings-autotag-section"),
  selectXmpNaming: document.getElementById("select-xmp-naming"),
  selectAutotagLang: document.getElementById("select-autotag-lang"),
  chkAutotagSeason: document.getElementById("chk-autotag-season"),
  chkAutotagLocation: document.getElementById("chk-autotag-location"),
  chkAutotagPeople: document.getElementById("chk-autotag-people"),
  toggleFaceIdentity: document.getElementById("toggle-face-identity"),
  sliderFaceClusterThreshold: document.getElementById("slider-face-cluster-threshold"),
  labelFaceClusterThreshold: document.getElementById("label-face-cluster-threshold"),
  btnOpenPeopleManager: document.getElementById("btn-open-people-manager"),
  btnSettingsClearPeople: document.getElementById("btn-settings-clear-people"),
  chipFilterPerson: document.getElementById("chip-filter-person"),
  chipFilterGear: document.getElementById("chip-filter-gear"),
  peopleModal: document.getElementById("people-modal"),
  peopleModalBody: document.getElementById("people-modal-body"),
  peopleFilterBar: document.getElementById("people-filter-bar"),
  inputPeopleSearch: document.getElementById("input-people-search"),
  btnClearPeopleSearch: document.getElementById("btn-clear-people-search"),
  chkPeopleUnnamedOnly: document.getElementById("chk-people-unnamed-only"),
  peopleStatusPill: document.getElementById("people-status-pill"),
  btnPeopleCluster: document.getElementById("btn-people-cluster"),
  btnPeopleReverseFace: document.getElementById("btn-people-reverse-face"),
  btnPeopleRebuildProtos: document.getElementById("btn-people-rebuild-protos"),
  btnPeopleRematchUnnamed: document.getElementById("btn-people-rematch-unnamed"),
  btnPeopleClearAll: document.getElementById("btn-people-clear-all"),
  btnPeopleCloseX: document.getElementById("btn-people-close-x"),
  btnPeopleClose: document.getElementById("btn-people-close"),
  inputAutotagMax: document.getElementById("input-autotag-max"),
  settingsIgnoredCount: document.getElementById("settings-ignored-count"),
  btnResetIgnored: document.getElementById("btn-reset-ignored"),
  settingsExplorerSection: document.getElementById("settings-explorer-section"),
  toggleExplorerMenu: document.getElementById("toggle-explorer-menu"),
  chkVerboseLogging: document.getElementById("chk-verbose-logging"),
  btnCopyDiagnostics: document.getElementById("btn-copy-diagnostics"),
  btnExportDiagnostics: document.getElementById("btn-export-diagnostics"),
  btnOpenAbout: document.getElementById("btn-open-about"),
  btnSettingsCheckUpdates: document.getElementById("btn-settings-check-updates"),
  btnSettingsOpenRelease: document.getElementById("btn-settings-open-release"),
  settingsUpdateStatus: document.getElementById("settings-update-status"),

  selectProfile: document.getElementById("select-profile"),
  btnLoadProfile: document.getElementById("btn-load-profile"),
  inputProfileName: document.getElementById("input-profile-name"),
  btnSaveProfile: document.getElementById("btn-save-profile"),
  btnDeleteProfile: document.getElementById("btn-delete-profile"),

  folderList: document.getElementById("folder-list"),
  btnOpenImportCheck: document.getElementById("btn-open-import-check"),
  btnAddFolder: document.getElementById("btn-add-folder"),
  btnTogglePasteFolder: document.getElementById("btn-toggle-paste-folder"),
  btnRecentFolders: document.getElementById("btn-recent-folders"),
  recentFoldersPopover: document.getElementById("recent-folders-popover"),
  recentFoldersList: document.getElementById("recent-folders-list"),
  btnClearRecentFolders: document.getElementById("btn-clear-recent-folders"),
  pasteFolderBox: document.getElementById("paste-folder-box"),
  inputPasteFolder: document.getElementById("input-paste-folder"),
  btnSubmitPasteFolder: document.getElementById("btn-submit-paste-folder"),
  btnClearFolders: document.getElementById("btn-clear-folders"),
  scanModeControl: document.getElementById("scan-mode-control"),
  modeBtnHighlights: document.getElementById("mode-btn-highlights"),
  keywordSearchBox: document.getElementById("keyword-search-box"),
  inputKeywordQuery: document.getElementById("input-keyword-query"),
  keywordParsedChips: document.getElementById("keyword-parsed-chips"),
  keywordQuickChips: document.getElementById("keyword-quick-chips"),
  keywordSensitivityControl: document.getElementById("keyword-sensitivity-control"),
  optionsHighlights: document.getElementById("options-highlights"),
  inputHighlightCount: document.getElementById("input-highlight-count"),
  highlightCountValue: document.getElementById("highlight-count-value"),
  inputHighlightDiversity: document.getElementById("input-highlight-diversity"),
  highlightDiversityValue: document.getElementById("highlight-diversity-value"),
  chkHighlightExcludeBlinks: document.getElementById("chk-highlight-exclude-blinks"),
  chkHighlightExcludeBlurry: document.getElementById("chk-highlight-exclude-blurry"),
  chkHighlightExcludeDocuments: document.getElementById("chk-highlight-exclude-documents"),
  reverseQueryBox: document.getElementById("reverse-query-box"),
  reverseQueryThumb: document.getElementById("reverse-query-thumb"),
  reverseQueryPlaceholder: document.getElementById("reverse-query-placeholder"),
  reverseQueryName: document.getElementById("reverse-query-name"),
  btnPickQueryImage: document.getElementById("btn-pick-query-image"),
  inputQueryImagePath: document.getElementById("input-query-image-path"),
  optionsSimilar: document.getElementById("options-similar"),
  optionsExact: document.getElementById("options-exact"),
  optionsVideos: document.getElementById("options-videos"),
  videoBackendBadge: document.getElementById("video-backend-badge"),
  inputVideoThreshold: document.getElementById("input-video-threshold"),
  videoThresholdValue: document.getElementById("video-threshold-value"),
  optionsAudio: document.getElementById("options-audio"),
  audioBackendBadge: document.getElementById("audio-backend-badge"),
  inputAudioThreshold: document.getElementById("input-audio-threshold"),
  audioThresholdValue: document.getElementById("audio-threshold-value"),
  selectSimilarAlgo: document.getElementById("select-similar-algo"),
  selectExactAlgo: document.getElementById("select-exact-algo"),
  inputThreshold: document.getElementById("input-threshold"),
  thresholdValue: document.getElementById("threshold-value"),
  inputBurstMode: document.getElementById("input-burst-mode"),
  inputFileTypes: document.getElementById("input-file-types"),
  inputMinSize: document.getElementById("input-min-size"),
  inputMaxSize: document.getElementById("input-max-size"),
  inputMinDate: document.getElementById("input-min-date"),
  inputExcludePatterns: document.getElementById("input-exclude-patterns"),

  scanStatusText: document.getElementById("scan-status-text"),
  scanProgressPct: document.getElementById("scan-progress-pct"),
  scanProgressFill: document.getElementById("scan-progress-fill"),
  btnStartScan: document.getElementById("btn-start-scan"),
  btnCancelScan: document.getElementById("btn-cancel-scan"),

  selectSmartSelect: document.getElementById("select-smart-select"),
  selectionCountPill: document.getElementById("selection-count-pill"),
  btnReviewMode: document.getElementById("btn-review-mode"),
  btnSurveyMode: document.getElementById("btn-survey-mode"),
  btnOpenInLibrary: document.getElementById("btn-open-in-library"),
  btnActionTrash: document.getElementById("btn-action-trash"),
  btnActionQuarantine: document.getElementById("btn-action-quarantine"),
  btnActionVault: document.getElementById("btn-action-vault"),
  btnActionHardlink: document.getElementById("btn-action-hardlink"),
  btnSendLightroom: document.getElementById("btn-send-lightroom"),
  btnAutoTag: document.getElementById("btn-auto-tag"),
  selectExport: document.getElementById("select-export"),
  inputSearch: document.getElementById("input-search"),
  btnClearSearch: document.getElementById("btn-clear-search"),
  qfChipSelected: document.getElementById("qf-chip-selected"),
  qfChipBursts: document.getElementById("qf-chip-bursts"),
  resultFilterChips: document.getElementById("result-filter-chips"),
  cullingMenuWrap: document.getElementById("culling-menu-wrap"),
  btnCullingMenu: document.getElementById("btn-culling-menu"),
  cullingDropdown: document.getElementById("culling-dropdown"),
  rfChipDivider: document.getElementById("rf-chip-divider"),
  chipFilterAll: document.getElementById("chip-filter-all"),
  chipFilterBlinks: document.getElementById("chip-filter-blinks"),
  chipFilterBlurry: document.getElementById("chip-filter-blurry"),
  chipFilterSmiling: document.getElementById("chip-filter-smiling"),
  chipFilterEyeContact: document.getElementById("chip-filter-eye-contact"),
  chipFilterTalking: document.getElementById("chip-filter-talking"),
  chipFilterExposure: document.getElementById("chip-filter-exposure"),
  chipFilterTilted: document.getElementById("chip-filter-tilted"),
  chipFilterClutter: document.getElementById("chip-filter-clutter"),
  chipFilterCatalog: document.getElementById("chip-filter-catalog"),
  btnDetectClutter: document.getElementById("btn-detect-clutter"),
  viewModeControl: document.getElementById("view-mode-control"),
  densityControl: document.getElementById("density-control"),
  selectSort: document.getElementById("select-sort"),
  resultsSummaryText: document.getElementById("results-summary-text"),
  actionProgressBar: document.getElementById("action-progress-bar"),
  actionProgressText: document.getElementById("action-progress-text"),
  actionProgressFile: document.getElementById("action-progress-file"),
  actionProgressFill: document.getElementById("action-progress-fill"),
  resultsList: document.getElementById("results-list"),

  dashboardContent: document.getElementById("dashboard-content"),
  dashboardGearContent: document.getElementById("dashboard-gear-content"),
  btnDashTabOverview: document.getElementById("btn-dash-tab-overview"),
  btnDashTabGear: document.getElementById("btn-dash-tab-gear"),
  btnRefreshGearAnalytics: document.getElementById("btn-refresh-gear-analytics"),

  vaultList: document.getElementById("vault-list"),
  vaultSummaryPill: document.getElementById("vault-summary-pill"),
  vaultSearchInput: document.getElementById("vault-search-input"),
  btnClearVaultSearch: document.getElementById("btn-clear-vault-search"),
  btnVaultSelectAll: document.getElementById("btn-vault-select-all"),
  btnVaultDeselectAll: document.getElementById("btn-vault-deselect-all"),
  btnVaultRestore: document.getElementById("btn-vault-restore"),
  btnVaultDelete: document.getElementById("btn-vault-delete"),
  btnVaultEmpty: document.getElementById("btn-vault-empty"),

  inspector: document.getElementById("inspector"),
  inspectorResizer: document.getElementById("inspector-resizer"),
  inspectorBody: document.getElementById("inspector-body"),
  compareModeControl: document.getElementById("compare-mode-control"),

  sessionBanner: document.getElementById("session-banner"),
  sessionBannerText: document.getElementById("session-banner-text"),
  btnRestoreSession: document.getElementById("btn-restore-session"),
  btnDismissSession: document.getElementById("btn-dismiss-session"),

  reviewOverlay: document.getElementById("review-overlay"),
  surveyOverlay: document.getElementById("survey-overlay"),
  inspectorOcrPanel: document.getElementById("inspector-ocr-panel"),
  inspectorOcrText: document.getElementById("inspector-ocr-text"),
  inspectorOcrMeta: document.getElementById("inspector-ocr-meta"),
  btnInspectorOcrQuick: document.getElementById("btn-inspector-ocr-quick"),
  btnInspectorXmpQuick: document.getElementById("btn-inspector-xmp-quick"),
  btnInspectorOcr: document.getElementById("btn-inspector-ocr"),
  btnInspectorOcrBoxes: document.getElementById("btn-inspector-ocr-boxes"),
  btnInspectorOcrCopy: document.getElementById("btn-inspector-ocr-copy"),
  btnInspectorOcrClose: document.getElementById("btn-inspector-ocr-close"),
  ocrDocModal: document.getElementById("ocr-doc-modal"),
  ocrDocModalBody: document.getElementById("ocr-doc-modal-body"),
  ocrDocSummaryPill: document.getElementById("ocr-doc-summary-pill"),
  btnOcrDocCloseX: document.getElementById("btn-ocr-doc-close-x"),
  btnOcrDocClose: document.getElementById("btn-ocr-doc-close"),
  btnOcrDocRefresh: document.getElementById("btn-ocr-doc-refresh"),
  libVideoModal: document.getElementById("lib-video-modal"),
  libVideoModalTitle: document.getElementById("lib-video-modal-title"),
  libVideoTsPill: document.getElementById("lib-video-ts-pill"),
  libVideoPlayer: document.getElementById("lib-video-player"),
  btnLibVideoGrab: document.getElementById("btn-lib-video-grab"),
  btnLibVideoCloseX: document.getElementById("btn-lib-video-close-x"),
  btnLibVideoClose: document.getElementById("btn-lib-video-close"),
  btnLibImportCard: document.getElementById("btn-lib-import-card"),
  headerJobPill: document.getElementById("header-job-pill"),
  headerJobLabel: document.getElementById("header-job-label"),
  btnHeaderJobCancel: document.getElementById("btn-header-job-cancel"),
  reverseFaceModal: document.getElementById("reverse-face-modal"),
  revFaceDropzone: document.getElementById("rev-face-dropzone"),
  revFaceFileInput: document.getElementById("rev-face-file-input"),
  revFaceThreshold: document.getElementById("rev-face-threshold"),
  revFaceThresholdVal: document.getElementById("rev-face-threshold-val"),
  revFacePicker: document.getElementById("rev-face-picker"),
  revFaceResults: document.getElementById("rev-face-results"),
  btnRevFaceCloseX: document.getElementById("btn-rev-face-close-x"),
  btnRevFaceClose: document.getElementById("btn-rev-face-close"),
  albumModal: document.getElementById("album-modal"),
  albumModalTitle: document.getElementById("album-modal-title"),
  albumModalSubtitle: document.getElementById("album-modal-subtitle"),
  albumExistingWrap: document.getElementById("album-existing-wrap"),
  selectAlbumExisting: document.getElementById("select-album-existing"),
  inputAlbumName: document.getElementById("input-album-name"),
  albumSummaryBox: document.getElementById("album-summary-box"),
  btnAlbumCloseX: document.getElementById("btn-album-close-x"),
  btnAlbumCancel: document.getElementById("btn-album-cancel"),
  btnAlbumSave: document.getElementById("btn-album-save"),
  xmpEditorModal: document.getElementById("xmp-editor-modal"),
  xmpEditorFilename: document.getElementById("xmp-editor-filename"),
  xmpEditorCatalogHint: document.getElementById("xmp-editor-catalog-hint"),
  xmpRatingStars: document.getElementById("xmp-rating-stars"),
  xmpLabelPicker: document.getElementById("xmp-label-picker"),
  xmpTitleInput: document.getElementById("xmp-title-input"),
  xmpLocationInput: document.getElementById("xmp-location-input"),
  xmpDescInput: document.getElementById("xmp-desc-input"),
  xmpTagsHint: document.getElementById("xmp-tags-hint"),
  xmpTagsChips: document.getElementById("xmp-tags-chips"),
  xmpTagAddInput: document.getElementById("xmp-tag-add-input"),
  btnXmpTagAdd: document.getElementById("btn-xmp-tag-add"),
  btnXmpCloseX: document.getElementById("btn-xmp-close-x"),
  btnXmpAutotag: document.getElementById("btn-xmp-autotag"),
  btnXmpCancel: document.getElementById("btn-xmp-cancel"),
  btnXmpSave: document.getElementById("btn-xmp-save"),
  tasteSettingsCard: document.getElementById("taste-settings-card"),
  tasteStatusPill: document.getElementById("taste-status-pill"),
  tasteDetailsBox: document.getElementById("taste-details-box"),
  chkTasteBgFallback: document.getElementById("chk-taste-bg-fallback"),
  btnTasteTrain: document.getElementById("btn-taste-train"),
  btnTasteReset: document.getElementById("btn-taste-reset"),
  faceIdentityStatusPill: document.getElementById("face-identity-status-pill"),
  photobookModal: document.getElementById("photobook-modal"),
  photobookModalBody: document.getElementById("photobook-modal-body"),
  photobookSummaryPill: document.getElementById("photobook-summary-pill"),
  btnPhotobookResequence: document.getElementById("btn-photobook-resequence"),
  btnPhotobookExport: document.getElementById("btn-photobook-export"),
  btnPhotobookCloseX: document.getElementById("btn-photobook-close-x"),
  btnPhotobookClose: document.getElementById("btn-photobook-close"),
  settingsVlmPanel: document.getElementById("settings-vlm-panel"),
  settingsVlmStatusPill: document.getElementById("settings-vlm-status-pill"),
  settingsVlmSummaryHint: document.getElementById("settings-vlm-summary-hint"),
  btnOpenVlmManager: document.getElementById("btn-open-vlm-manager"),
  btnOpenMobilePairing: document.getElementById("btn-open-mobile-pairing"),
  mobilePairingDot: document.getElementById("mobile-pairing-dot"),
  mobilePairingModal: document.getElementById("mobile-pairing-modal"),
  mobilePairStatusPill: document.getElementById("mobile-pair-status-pill"),
  btnMobilePairCloseX: document.getElementById("btn-mobile-pair-close-x"),
  btnMobilePairClose: document.getElementById("btn-mobile-pair-close"),
  selectMobilePairIp: document.getElementById("select-mobile-pair-ip"),
  btnMobilePairStart: document.getElementById("btn-mobile-pair-start"),
  btnMobilePairStop: document.getElementById("btn-mobile-pair-stop"),
  mobilePairQrStage: document.getElementById("mobile-pair-qr-stage"),
  mobilePairQrImg: document.getElementById("mobile-pair-qr-img"),
  mobilePairQrExpired: document.getElementById("mobile-pair-qr-expired"),
  btnMobilePairRegenInline: document.getElementById("btn-mobile-pair-regen-inline"),
  inputMobilePairUrl: document.getElementById("input-mobile-pair-url"),
  btnMobilePairCopy: document.getElementById("btn-mobile-pair-copy"),
  btnMobilePairRegen: document.getElementById("btn-mobile-pair-regen"),
  mobilePairTtl: document.getElementById("mobile-pair-ttl"),
  mobilePairDeviceCount: document.getElementById("mobile-pair-device-count"),
  btnMobilePairDisconnectAll: document.getElementById("btn-mobile-pair-disconnect-all"),
  mobilePairDevicesList: document.getElementById("mobile-pair-devices-list"),
  inputMobileImportDir: document.getElementById("input-mobile-import-dir"),
  btnMobileImportBrowse: document.getElementById("btn-mobile-import-browse"),
  mobileImportStatsPill: document.getElementById("mobile-import-stats-pill"),
  modelsTabsBar: document.getElementById("models-tabs-bar"),
  modelsVlmPanel: document.getElementById("models-vlm-panel"),
  vlmModal: document.getElementById("vlm-modal"),
  vlmModalTitle: document.getElementById("vlm-modal-title"),
  vlmModalSubtitle: document.getElementById("vlm-modal-subtitle"),
  vlmModalBody: document.getElementById("vlm-modal-body"),
  btnVlmModalCloseX: document.getElementById("btn-vlm-modal-close-x"),
  btnVlmModalClose: document.getElementById("btn-vlm-modal-close"),
  tabLabelResults: document.getElementById("tab-label-results"),
  libHighlightsModal: document.getElementById("lib-highlights-modal"),
  inputLibHlCount: document.getElementById("input-lib-hl-count"),
  inputLibHlDiversity: document.getElementById("input-lib-hl-diversity"),
  libHlDiversityVal: document.getElementById("lib-hl-diversity-val"),
  inputLibHlTaste: document.getElementById("input-lib-hl-taste"),
  libHlTasteVal: document.getElementById("lib-hl-taste-val"),
  chkLibHlExcludeBlinks: document.getElementById("chk-lib-hl-exclude-blinks"),
  chkLibHlExcludeBlurry: document.getElementById("chk-lib-hl-exclude-blurry"),
  chkLibHlExcludeDocuments: document.getElementById("chk-lib-hl-exclude-documents"),
  btnLibHlRun: document.getElementById("btn-lib-hl-run"),
  btnLibHlCancel: document.getElementById("btn-lib-hl-cancel"),
  btnLibHlCloseX: document.getElementById("btn-lib-hl-close-x"),
  workspaceSwitcher: document.getElementById("workspace-switcher"),
  btnWsSession: document.getElementById("btn-ws-session"),
  btnWsLibrary: document.getElementById("btn-ws-library"),
  libraryWorkspace: document.getElementById("library-workspace"),
  navTabsBar: document.querySelector(".nav-tabs"),
  confirmModal: document.getElementById("confirm-modal"),
  confirmModalTitle: document.getElementById("confirm-modal-title"),
  confirmModalMessage: document.getElementById("confirm-modal-message"),
  confirmModalCancel: document.getElementById("confirm-modal-cancel"),
  confirmModalOk: document.getElementById("confirm-modal-ok"),

  renameModal: document.getElementById("rename-modal"),
  renameModalPath: document.getElementById("rename-modal-path"),
  inputRenameName: document.getElementById("input-rename-name"),
  btnRenameCancel: document.getElementById("btn-rename-cancel"),
  btnRenameConfirm: document.getElementById("btn-rename-confirm"),

  cmdPaletteModal: document.getElementById("cmd-palette-modal"),
  cmdPaletteInput: document.getElementById("cmd-palette-input"),
  cmdPaletteList: document.getElementById("cmd-palette-list"),

  consolidateModal: document.getElementById("consolidate-modal"),
  btnConsolidateClose: document.getElementById("btn-consolidate-close"),
  consolidateTargetDir: document.getElementById("consolidate-target-dir"),
  btnConsolidateBrowse: document.getElementById("btn-consolidate-browse"),
  consolidateOrganizeDate: document.getElementById("consolidate-organize-date"),
  consolidatePreview: document.getElementById("consolidate-preview"),
  btnConsolidateCancel: document.getElementById("btn-consolidate-cancel"),
  btnConsolidatePreview: document.getElementById("btn-consolidate-preview"),
  btnConsolidateRun: document.getElementById("btn-consolidate-run"),

  shortcutsModal: document.getElementById("shortcuts-modal"),
  btnShortcutsClose: document.getElementById("btn-shortcuts-close"),

  importCheckModal: document.getElementById("import-check-modal"),
  btnImportCheckClose: document.getElementById("btn-import-check-close"),
  inputImportNewFolder: document.getElementById("input-import-new-folder"),
  btnImportBrowseNew: document.getElementById("btn-import-browse-new"),
  inputImportArchiveFolder: document.getElementById("input-import-archive-folder"),
  btnImportBrowseArchive: document.getElementById("btn-import-browse-archive"),
  btnImportCheckCancel: document.getElementById("btn-import-check-cancel"),
  btnImportCheckStart: document.getElementById("btn-import-check-start"),

  aboutModal: document.getElementById("about-modal"),
  aboutVersionBadge: document.getElementById("about-version-badge"),
  aboutMetaLine: document.getElementById("about-meta-line"),
  aboutUpdateRow: document.getElementById("about-update-row"),
  aboutUpdateStatus: document.getElementById("about-update-status"),
  aboutEnginesPills: document.getElementById("about-engines-pills"),
  aboutLicensesList: document.getElementById("about-licenses-list"),
  btnAboutCloseX: document.getElementById("btn-about-close-x"),
  btnAboutCheckUpdates: document.getElementById("btn-about-check-updates"),
  btnAboutOpenRelease: document.getElementById("btn-about-open-release"),
  btnAboutCopyDiagnostics: document.getElementById("btn-about-copy-diagnostics"),
  btnAboutClose: document.getElementById("btn-about-close"),

  modelsModal: document.getElementById("models-modal"),
  modelsSummaryPill: document.getElementById("models-summary-pill"),
  modelsCatalogList: document.getElementById("models-catalog-list"),
  modelsOcrCard: document.getElementById("models-ocr-card"),
  modelsOcrBadge: document.getElementById("models-ocr-badge"),
  modelsOcrDesc: document.getElementById("models-ocr-desc"),
  modelsOcrSelector: document.getElementById("models-ocr-selector"),
  btnModelsOcrInstall: document.getElementById("btn-models-ocr-install"),
  btnModelsOcrWinLangs: document.getElementById("btn-models-ocr-win-langs"),
  modelsSemanticCard: document.getElementById("models-semantic-card"),
  modelsSemanticBadge: document.getElementById("models-semantic-badge"),
  modelsSemanticDesc: document.getElementById("models-semantic-desc"),
  modelsSemanticSelector: document.getElementById("models-semantic-selector"),
  btnModelsCloseX: document.getElementById("btn-models-close-x"),
  btnModelsRefresh: document.getElementById("btn-models-refresh"),
  btnModelsClose: document.getElementById("btn-models-close"),

  catalogExportModal: document.getElementById("catalog-export-modal"),
  catalogExportModalTitle: document.getElementById("catalog-export-modal-title"),
  btnCatExportClose: document.getElementById("btn-cat-export-close"),
  chkCatExportRejects: document.getElementById("chk-cat-export-rejects"),
  catExportRejectsCount: document.getElementById("cat-export-rejects-count"),
  chkCatExportPicks: document.getElementById("chk-cat-export-picks"),
  catExportPicksCount: document.getElementById("cat-export-picks-count"),
  chkCatExportRatings: document.getElementById("chk-cat-export-ratings"),
  catExportRatingsCount: document.getElementById("cat-export-ratings-count"),
  chkCatExportGroups: document.getElementById("chk-cat-export-groups"),
  catExportGroupsCount: document.getElementById("cat-export-groups-count"),
  catExportGroupsSubtitle: document.getElementById("cat-export-groups-subtitle"),
  chkCatExportTags: document.getElementById("chk-cat-export-tags"),
  catExportTagsCount: document.getElementById("cat-export-tags-count"),
  inputCatExportTag: document.getElementById("input-cat-export-tag"),
  catExportTagHint: document.getElementById("cat-export-tag-hint"),
  btnCatExportCancel: document.getElementById("btn-cat-export-cancel"),
  btnCatExportConfirm: document.getElementById("btn-cat-export-confirm"),

  autotagModal: document.getElementById("autotag-modal"),
  autotagModalTitle: document.getElementById("autotag-modal-title"),
  autotagEnginePill: document.getElementById("autotag-engine-pill"),
  btnAutotagClose: document.getElementById("btn-autotag-close"),
  btnAutotagSelectAll: document.getElementById("btn-autotag-select-all"),
  btnAutotagClearAll: document.getElementById("btn-autotag-clear-all"),
  autotagLoading: document.getElementById("autotag-loading"),
  autotagList: document.getElementById("autotag-list"),
  autotagSummary: document.getElementById("autotag-summary"),
  btnAutotagCancel: document.getElementById("btn-autotag-cancel"),
  btnAutotagApply: document.getElementById("btn-autotag-apply"),

  contextMenu: document.getElementById("context-menu"),
  toastContainer: document.getElementById("toast-container"),
};

// Inspector & Fullscreen Review instances
const inspector = new CompareInspector(el.inspectorBody, el.compareModeControl, {
  onOpen: (path, target) => openPath(path, target),
  onCopy: (path) => copyToClipboard(path),
  onContextMenu: (x, y, path) => showContextMenu(x, y, path, { source: "session" }),
  onSelectCompareA: (path) => setCompareRoleFromInspector("A", path),
  onSelectCompareB: (path) => setCompareRoleFromInspector("B", path),
  onSwapCompare: () => swapCompareAB(),
  onPrevSet: () => stepSessionSet(-1),
  onNextSet: () => stepSessionSet(1),
  onToggleSelect: (path) => togglePathSelection(path),
  onFilterByPerson: (person) => {
    if (!person?.person_id) return;
    state.personFilter = { person_id: person.person_id, name: person.name };
    switchTab("results");
    renderResults();
    updateSelectionUI();
    showToast(`Filtered results by person: ${person.name}`, "info");
  },
  onUseBNameOnA: (refMeta, _compMeta, suggestedName) => {
    if (state.mode === "highlights" || state.mode === "keywords" || state.mode === "reverse" || state.mode === "all_photos") {
      return;
    }
    openRenameModal(refMeta.path, suggestedName);
  },
  onKeepSide: (side, refMeta, compMeta) => {
    keepCompareSide(side, refMeta, compMeta);
  },
  onMarkWinner: (refMeta, compMeta) => {
    if (!refMeta?.path) return;
    const loserList = compMeta?.path && compMeta.path !== refMeta.path ? [compMeta.path] : [];
    applySurveyWinnerState(refMeta.path, [refMeta.path, ...loserList], loserList);
  },
  onQuickRate5: async (refMeta) => {
    if (!refMeta?.path) return;
    try {
      const res = await apiFetch("/api/xmp/metadata", {
        method: "POST",
        body: { paths: [refMeta.path], rating: 5 },
      });
      applyHistoryState(res);
      if (typeof libraryView !== "undefined" && libraryView) {
        libraryView.markDirty([refMeta.path]);
      }
      showToast(`Rated ${getFileBasename(refMeta.path)} 5★ in .xmp (Ctrl+Z Undo).`, "success");
    } catch (err) {
      showToast(`Failed to rate photo: ${err.message}`, "error");
    }
  },
  onCloseCompare: () => {
    state.compareSetId = null;
    state.compareAPath = null;
    state.compareBPath = null;
    if (virtualList.mounted) {
      renderVirtualWindow(true);
    } else if (state.viewMode === "grid") {
      renderResults();
    }
    renderActiveCompareInspector(false);
  },
});

const reviewOverlay = new ReviewOverlay(el.reviewOverlay, {
  getDefaultAction: () => (state.defaultAction === "vault" ? "vault" : "trash"),
  getAutoAdvance: () => Boolean(state.loupeAutoAdvance),
  onSetAutoAdvance: (enabled) => {
    state.loupeAutoAdvance = Boolean(enabled);
    apiFetch("/api/settings", {
      method: "PATCH",
      body: { loupe_auto_advance: state.loupeAutoAdvance },
    }).catch(() => {});
  },
  onToggleWinner: (path) => {
    if (path) toggleWinnerMark(path);
  },
  onToggleLoser: (path) => {
    if (path) toggleLoserMark(path);
  },
  onUnflagPhoto: (path) => {
    if (!path) return;
    if (state.surveyWinners?.has(path)) toggleWinnerMark(path);
    if (state.surveyLosers?.has(path)) toggleLoserMark(path);
  },
  onFocusSinglePhoto: (path) => {
    if (!path) return;
    state.focusedPath = path;
    if (state.workspace === "library" && typeof libraryView !== "undefined" && libraryView) {
      libraryView.setFocusedPath(path);
    }
  },
  onRejectPhoto: (rejectedPath, remainingWinnerPath = null) => {
    if (!rejectedPath) return;
    if (!state.surveyLosers) state.surveyLosers = new Set();
    if (!state.surveyWinners) state.surveyWinners = new Set();
    state.surveyLosers.add(rejectedPath);
    state.surveyWinners.delete(rejectedPath);
    if (remainingWinnerPath) {
      state.surveyWinners.add(remainingWinnerPath);
      state.surveyLosers.delete(remainingWinnerPath);
    }
    if (typeof libraryView !== "undefined" && libraryView) {
      libraryView.applySurveyOutcome({
        path: rejectedPath,
        isKnockedOut: true,
        ...(remainingWinnerPath ? { winnerPath: remainingWinnerPath, sessionPaths: [remainingWinnerPath] } : {}),
      });
    }
    if (state.workspace === "session" && state.sets.length > 0) {
      renderResults();
      updateSummary();
      updateActionBar();
    }
    persistSurveyOutcomes();
    if (remainingWinnerPath) {
      showToast(`★ ${getFileBasename(remainingWinnerPath)} is the last remaining Winner in the stack!`, "success");
    } else {
      showToast(`Rejected ${getFileBasename(rejectedPath)} — loaded next photo`, "info");
    }
  },
  onUnrejectPhoto: (restoredPath) => {
    if (!restoredPath) return;
    if (state.surveyLosers) state.surveyLosers.delete(restoredPath);
    if (typeof libraryView !== "undefined" && libraryView) {
      libraryView.applySurveyOutcome({ path: restoredPath, isKnockedOut: false });
    }
    if (state.workspace === "session" && state.sets.length > 0) {
      renderResults();
      updateSummary();
      updateActionBar();
    }
    persistSurveyOutcomes();
    showToast(`Restored: ${getFileBasename(restoredPath)}`, "info");
  },
  onEditXmp: (path) => {
    if (path) openXmpEditorModal(Array.isArray(path) ? path : [path]);
  },
  onContextMenu: (x, y, path, meta) => {
    if (!path) return;
    const isLib = state.workspace === "library";
    const libItem = isLib
      ? (libraryView?.items?.find((it) => it.path === path || it.canonical_path === path) || meta || null)
      : null;
    showContextMenu(x, y, path, {
      source: isLib ? "library" : "session",
      item: libItem,
    });
  },
  onQuickXmp: async (path, patch) => {
    if (!path) return false;
    try {
      const res = await apiFetch("/api/xmp/metadata", {
        method: "POST",
        body: { paths: [path], ...patch },
      });
      if (res) updateUndoRedoUI(res);
      const foundSess = findMetaAndSet(path);
      if (foundSess?.meta) {
        if ("rating" in patch) foundSess.meta.xmp_rating = patch.rating;
        if ("label" in patch) foundSess.meta.xmp_label = patch.label;
        if (state.workspace === "session") renderResults();
      }
      if (typeof libraryView !== "undefined" && libraryView) {
        const item = libraryView.items.find((it) => it && it.path === path);
        if (item) {
          if ("rating" in patch) item.xmp_rating = patch.rating;
          if ("label" in patch) item.xmp_label = patch.label;
        }
        libraryView.invalidateExifCache([path]);
        if (state.workspace === "library") {
          libraryView.renderGrid();
          if (libraryView.inspectorOpen) libraryView.renderInspector();
          libraryView.loadFacets();
        } else {
          libraryView.markDirty([path]);
        }
      }
      if ("rating" in patch) {
        showToast(
          patch.rating > 0 ? `Saved ${patch.rating}★ to .xmp (Ctrl+Z Undo)` : "Cleared star rating (.xmp)",
          "success"
        );
      } else if ("label" in patch) {
        showToast(
          patch.label ? `Saved ${patch.label} label to .xmp (Ctrl+Z Undo)` : "Cleared color label (.xmp)",
          "success"
        );
      }
      return true;
    } catch (err) {
      showToast(`Quick XMP update failed: ${err.message}`, "error");
      return false;
    }
  },
  onCleanupPaths: async (paths, actionMode = "trash") => {
    const mode = actionMode === "vault" ? "vault" : "trash";
    try {
      const res = await apiFetch("/api/actions/process", {
        method: "POST",
        body: {
          paths,
          mode,
          quarantine_path: null,
          preserve_earliest_date: Boolean(state.preserveEarliestDate),
        },
      });
      paths.forEach((p) => state.selectedPaths.delete(p));
      applyHistoryState(res);
      const moved = typeof res?.processed === "number" ? res.processed : paths.length;
      if (mode === "vault") {
        fetchVaultCount();
        const canUndo = res?.can_undo !== false;
        showToast(
          `Moved ${moved} file(s) to vault.`,
          "success",
          canUndo ? { actionLabel: "Undo", onAction: () => runHistory("undo") } : null
        );
      } else {
        showToast(`Moved ${moved} file(s) to trash.`, "success");
      }
      return true;
    } catch (err) {
      showToast(`${mode === "vault" ? "Vault" : "Trash"} failed: ${err.message}`, "error");
      return false;
    }
  },
  onIgnoreSet: async (paths, dupSet) => {
    try {
      const res = await apiFetch("/api/sets/ignore", {
        method: "POST",
        body: { paths },
      });
      const idx = state.sets.findIndex((s) => String(s.id) === String(dupSet?.id));
      if (idx >= 0) {
        const removedSet = state.sets.splice(idx, 1)[0];
        state.totalSets = Math.max(0, state.totalSets - 1);
        state.totalWastedSpace = Math.max(0, state.totalWastedSpace - Number(removedSet?.wasted_space || 0));
      }
      paths.forEach((p) => state.selectedPaths.delete(p));
      if (typeof res?.ignored_count === "number") {
        updateIgnoredStatsUI(res.ignored_count);
      }
      showToast("Set ignored — it will be hidden in future scans.", "info");
      return true;
    } catch (err) {
      showToast(`Failed to ignore set: ${err.message}`, "error");
      return false;
    }
  },
  onClose: async () => {
    await Promise.all([fetchStatus(), fetchResults(), fetchVaultCount()]);
    if (typeof libraryView !== "undefined" && libraryView) {
      libraryView.invalidateExifCache();
      if (state.workspace === "library") {
        await Promise.all([libraryView.queryItems(), libraryView.loadFacets()]);
        libraryView.renderInspector();
      } else {
        libraryView.markDirty();
      }
    }
  },
});

function showConfirmModal(title, message, confirmLabel = "Confirm") {
  return new Promise((resolve) => {
    el.confirmModalTitle.textContent = title;
    el.confirmModalMessage.textContent = message;
    el.confirmModalOk.textContent = confirmLabel;
    el.confirmModal.classList.remove("hidden");

    const cleanup = (result) => {
      el.confirmModal.classList.add("hidden");
      el.confirmModalOk.removeEventListener("click", onOk);
      el.confirmModalCancel.removeEventListener("click", onCancel);
      el.confirmModal.removeEventListener("click", onBackdrop);
      resolve(result);
    };
    const onOk = () => cleanup(true);
    const onCancel = () => cleanup(false);
    const onBackdrop = (e) => {
      if (e.target === el.confirmModal) cleanup(false);
    };

    el.confirmModalOk.addEventListener("click", onOk);
    el.confirmModalCancel.addEventListener("click", onCancel);
    el.confirmModal.addEventListener("click", onBackdrop);
  });
}

// ============================================================================
// Diagnostics & App Actions (Stateless utilities imported from /static/utils.js)
// ============================================================================
function buildDiagnosticsFallbackText(data) {
  const ver = formatVersionBadge(data?.app_version || data?.version || "8.9.1");
  const buildMode = resolveBuildMode(data);
  const py = data?.python_version || data?.python || "Unknown";
  const osLabel = data?.os || data?.platform || data?.os_info || "Unknown";
  return `GlassBox Photo ${ver} (${buildMode})\nPython: ${py}\nOS: ${osLabel}`;
}

async function copyDiagnostics() {
  try {
    const data = await apiFetch("/api/diagnostics");
    const text = typeof data?.text === "string" && data.text.trim()
      ? data.text
      : buildDiagnosticsFallbackText(data);
    const copied = await writeTextToClipboard(text);
    if (copied) {
      showToast("Diagnostics copied to clipboard", "success");
    } else {
      showToast("Failed to copy diagnostics to clipboard.", "error");
    }
  } catch (err) {
    showToast(`Failed to copy diagnostics: ${err.message}`, "error");
  }
}

function applyHistoryState(payload) {
  if (!payload || typeof payload !== "object") return;
  if (typeof payload.can_undo === "boolean") {
    state.canUndo = payload.can_undo;
    el.btnUndo.disabled = !payload.can_undo;
  }
  if (typeof payload.can_redo === "boolean") {
    el.btnRedo.disabled = !payload.can_redo;
  }
  if ("undo_label" in payload || typeof payload.can_undo === "boolean") {
    const uLabel = typeof payload.undo_label === "string" ? payload.undo_label.trim() : "";
    state.undoLabel = uLabel;
    el.btnUndo.title = !el.btnUndo.disabled && uLabel ? `Undo: ${uLabel} (Ctrl+Z)` : "Undo (Ctrl+Z)";
  }
  if ("redo_label" in payload || typeof payload.can_redo === "boolean") {
    const rLabel = typeof payload.redo_label === "string" ? payload.redo_label.trim() : "";
    state.redoLabel = rLabel;
    el.btnRedo.title = !el.btnRedo.disabled && rLabel ? `Redo: ${rLabel} (Ctrl+Y)` : "Redo (Ctrl+Y)";
  }
}

function updateUndoRedoUI(payload = null) {
  applyHistoryState(
    payload || {
      can_undo: state.canUndo,
      undo_label: state.undoLabel,
      redo_label: state.redoLabel,
    }
  );
}

async function openPath(path, target) {
  try {
    await apiFetch("/api/actions/open", { method: "POST", body: { path, target } });
  } catch (err) {
    showToast(`Failed to open ${target}: ${err.message}`, "error");
  }
}

// ============================================================================
// Theme & Layout Controls
// ============================================================================
function applyTheme(theme, persist = false) {
  const validTheme = theme === "light" ? "light" : "dark";
  state.theme = validTheme;
  document.documentElement.dataset.theme = validTheme;
  el.appShell?.setAttribute("data-theme", validTheme);
  localStorage.setItem("dupfinder_theme", validTheme);
  el.iconSun.classList.toggle("hidden", validTheme !== "dark");
  el.iconMoon.classList.toggle("hidden", validTheme === "dark");
  if (persist) {
    saveSettingsPatch({ theme: validTheme });
  }
}

function applyDensity(density, persist = false) {
  state.density = density === "compact" ? "compact" : "comfortable";
  localStorage.setItem("dupfinder_density", state.density);
  el.appShell?.setAttribute("data-density", state.density);
  el.resultsList.classList.toggle("density-compact", state.density === "compact");
  el.densityControl?.querySelectorAll("[data-density]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.density === state.density);
  });
  if (state.mode !== "empty" && getVisibleSets().length > 0 && virtualList.mounted) {
    rebuildVirtualOffsets();
    renderVirtualWindow(true);
  }
  if (persist) {
    saveSettingsPatch({ density: state.density });
  }
}

function applyViewMode(view, rerender = true) {
  const valid = view === "grid" ? "grid" : "list";
  state.viewMode = valid;
  el.viewModeControl?.querySelectorAll("[data-view]").forEach((btn) => {
    const active = btn.dataset.view === valid;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  if (rerender) {
    renderResults();
  }
}

function applySidebarCollapsed(collapsed, persist = false) {
  state.sidebarCollapsed = Boolean(collapsed);
  localStorage.setItem("dupfinder_sidebar_collapsed", state.sidebarCollapsed ? "true" : "false");
  el.workspace?.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
  el.appShell?.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
  el.btnToggleSidebar?.setAttribute("aria-expanded", String(!state.sidebarCollapsed));
  if (persist) {
    saveSettingsPatch({ sidebar_collapsed: state.sidebarCollapsed });
  }
}

function applyInspectorWidth(widthPx, persist = false) {
  const num = Number(widthPx);
  if (!Number.isFinite(num) || num <= 0) return;
  const clamped = clampInspectorWidth(num);
  state.inspectorWidth = clamped;
  localStorage.setItem("dupfinder_inspector_width", String(clamped));
  if (el.inspector) {
    el.inspector.style.width = `${clamped}px`;
  }
  if (persist) {
    saveSettingsPatch({ inspector_width: clamped });
  }
}

// ============================================================================
// Persistent Settings Sync (/api/settings)
// ============================================================================
async function saveSettingsPatch(patch) {
  if (!patch || typeof patch !== "object") return;
  try {
    await apiFetch("/api/settings", { method: "PATCH", body: patch });
  } catch {
    // Non-blocking persistence
  }
}

function persistExcludePatternsIfChanged() {
  if (!el.inputExcludePatterns) return;
  const val = el.inputExcludePatterns.value.trim();
  if (val === state.lastSavedExcludePatterns) return;
  state.lastSavedExcludePatterns = val;
  saveSettingsPatch({ default_exclude_patterns: val });
}

function applyHelpHintsEnabled(enabled, persist = false) {
  const on = Boolean(enabled);
  document.body.classList.toggle("hints-off", !on);
  if (el.btnToggleHelpHints) {
    el.btnToggleHelpHints.classList.toggle("is-active", on);
    el.btnToggleHelpHints.setAttribute("aria-pressed", on ? "true" : "false");
    el.btnToggleHelpHints.title = on
      ? "Interactive Help Hints: ON (click to hide hover explanations)"
      : "Interactive Help Hints: OFF (click to enable hover explanations)";
  }
  if (!on && el.gbHintTooltip) {
    el.gbHintTooltip.classList.add("hidden");
  }
  if (persist) {
    apiFetch("/api/settings", {
      method: "PATCH",
      body: { show_help_hints: on },
    }).catch(() => {});
  }
}

function bindInteractiveHelpHints() {
  const tip = el.gbHintTooltip;
  if (!tip) return;
  let activeHost = null;
  let showTimer = null;
  let lastMouseX = 0;
  let lastMouseY = 0;

  const hideTip = () => {
    if (showTimer) {
      clearTimeout(showTimer);
      showTimer = null;
    }
    activeHost = null;
    tip.classList.add("hidden");
  };

  const positionTipAt = (x, y) => {
    const tipRect = tip.getBoundingClientRect();
    let left = x + 14;
    if (left + tipRect.width > window.innerWidth - 10) {
      left = Math.max(10, x - tipRect.width - 14);
    }
    let top = y + 18;
    if (top + tipRect.height > window.innerHeight - 10) {
      top = Math.max(10, y - tipRect.height - 14);
    }
    tip.style.left = `${Math.round(left)}px`;
    tip.style.top = `${Math.round(top)}px`;
  };

  const showTipFor = (host) => {
    if (!host || document.body.classList.contains("hints-off")) {
      hideTip();
      return;
    }
    const title = String(host.dataset.helpTitle || "").trim();
    const body = String(host.dataset.helpBody || "").trim();
    if (!title && !body) return;

    tip.innerHTML = "";
    if (title) {
      const strong = document.createElement("strong");
      strong.textContent = title;
      tip.appendChild(strong);
    }
    if (body) {
      const span = document.createElement("span");
      span.textContent = body;
      tip.appendChild(span);
    }

    tip.classList.remove("hidden");
    positionTipAt(lastMouseX, lastMouseY);
  };

  document.addEventListener("mousemove", (e) => {
    lastMouseX = e.clientX;
    lastMouseY = e.clientY;
    if (activeHost && !tip.classList.contains("hidden")) {
      positionTipAt(lastMouseX, lastMouseY);
    }
  });

  document.addEventListener("mouseover", (e) => {
    if (document.body.classList.contains("hints-off")) return;
    const host = e.target?.closest?.("[data-help-title][data-help-body]");
    if (!host) return;
    lastMouseX = e.clientX;
    lastMouseY = e.clientY;
    if (host === activeHost) return;
    hideTip();
    activeHost = host;
    showTimer = setTimeout(() => showTipFor(host), 220);
  });

  document.addEventListener("mouseout", (e) => {
    if (!activeHost) return;
    const related = e.relatedTarget;
    if (related && activeHost.contains(related)) return;
    hideTip();
  });

  document.addEventListener("mousedown", hideTip);
  window.addEventListener("scroll", hideTip, true);
  window.addEventListener("blur", hideTip);
}

function applyBootstrapSettings(settings) {
  if (!settings || typeof settings !== "object") return;
  if (settings.theme === "dark" || settings.theme === "light") {
    applyTheme(settings.theme, false);
  }
  if (settings.density === "comfortable" || settings.density === "compact") {
    applyDensity(settings.density, false);
  }
  if (typeof settings.sidebar_collapsed === "boolean") {
    applySidebarCollapsed(settings.sidebar_collapsed, false);
  }
  if (typeof settings.show_help_hints === "boolean") {
    applyHelpHintsEnabled(settings.show_help_hints, false);
  }
  if (typeof settings.dismissed_ai_setup_banner === "boolean") {
    state.dismissedAiSetupBanner = settings.dismissed_ai_setup_banner;
  }
  if (typeof settings.loupe_auto_advance === "boolean") {
    state.loupeAutoAdvance = settings.loupe_auto_advance;
    reviewOverlay?.setAutoAdvance?.(state.loupeAutoAdvance, { notify: false });
  }
  if (typeof settings.inspector_width === "number" && Number.isFinite(settings.inspector_width) && settings.inspector_width > 0) {
    applyInspectorWidth(settings.inspector_width, false);
  }
  if (typeof settings.quarantine_path === "string") {
    state.quarantinePath = settings.quarantine_path;
  }
  if (Array.isArray(settings.default_exclude_patterns)) {
    const joined = settings.default_exclude_patterns.join(", ");
    if (el.inputExcludePatterns) el.inputExcludePatterns.value = joined;
    state.lastSavedExcludePatterns = joined.trim();
  } else if (typeof settings.default_exclude_patterns === "string") {
    if (el.inputExcludePatterns) el.inputExcludePatterns.value = settings.default_exclude_patterns;
    state.lastSavedExcludePatterns = settings.default_exclude_patterns.trim();
  }
  if (typeof settings.preserve_earliest_date === "boolean") {
    applyPreserveEarliestDate(settings.preserve_earliest_date);
  }
  if (typeof settings.face_culling_enabled === "boolean") {
    applyFaceCullingEnabled(settings.face_culling_enabled);
  }
  if (typeof settings.blink_ear_threshold === "number" && Number.isFinite(settings.blink_ear_threshold)) {
    applyBlinkEarThreshold(settings.blink_ear_threshold);
  }
  if (typeof settings.ignore_raw_jpeg_pairs === "boolean") {
    applyIgnoreCompanionPairs(settings.ignore_raw_jpeg_pairs);
  }
  if (typeof settings.protect_derivative_copies === "boolean") {
    applyProtectDerivativeCopies(settings.protect_derivative_copies);
  }
  if (typeof settings.sync_xmp_sidecars === "boolean") {
    applySyncXmpSidecars(settings.sync_xmp_sidecars);
  }
  if (Array.isArray(settings.sidecar_extensions) || typeof settings.sidecar_extensions === "string") {
    applySidecarExtensions(settings.sidecar_extensions);
  }
  if (Array.isArray(settings.recent_folders)) {
    applyRecentFolders(settings.recent_folders);
  }
  if (typeof settings.default_cleanup_action === "string" && settings.default_cleanup_action) {
    applyDefaultAction(settings.default_cleanup_action);
  }
  if (el.selectOfflineThumbCacheMb) {
    const val = String(settings.offline_thumb_cache_mb ?? 500);
    if ([...el.selectOfflineThumbCacheMb.options].some((o) => o.value === val)) {
      el.selectOfflineThumbCacheMb.value = val;
    }
  }
  if (typeof settings.active_ai_model === "string" && settings.active_ai_model) {
    state.activeAiModel = settings.active_ai_model;
  }
  if (typeof settings.compute_device === "string" && settings.compute_device) {
    state.computeDevice = settings.compute_device === "cpu" ? "cpu" : "auto";
    renderComputeDeviceUI();
  }
  applyCatalogProvider(settings.catalog_provider || "lightroom", {
    persist: false,
    fetchStatus: false,
  });
  if (typeof settings.auto_tag_threshold === "number" && Number.isFinite(settings.auto_tag_threshold)) {
    state.autoTagThreshold = Math.max(0.15, Math.min(0.45, settings.auto_tag_threshold));
  }
  if (typeof settings.auto_tag_suggest_threshold === "number" && Number.isFinite(settings.auto_tag_suggest_threshold)) {
    state.autoTagSuggestThreshold = Math.max(0.10, Math.min(0.40, settings.auto_tag_suggest_threshold));
  }
  if (typeof settings.auto_tag_max_per_photo === "number" && Number.isFinite(settings.auto_tag_max_per_photo)) {
    applyAutoTagMaxPerPhoto(settings.auto_tag_max_per_photo);
  }
  if (typeof settings.auto_tag_include_season === "boolean") {
    applyAutoTagIncludeSeason(settings.auto_tag_include_season);
  }
  applyAutoTagIncludeLocation(settings.auto_tag_include_location !== false);
  state.autoTagIncludePeople = settings.auto_tag_include_people !== false;
  if (el.chkAutotagPeople) el.chkAutotagPeople.checked = state.autoTagIncludePeople;
  state.faceIdentityEnabled = Boolean(settings.face_identity_enabled);
  if (el.toggleFaceIdentity) el.toggleFaceIdentity.checked = state.faceIdentityEnabled;
  syncFaceIdentityStatusPill();
  if (typeof settings.face_cluster_threshold === "number" && Number.isFinite(settings.face_cluster_threshold)) {
    state.faceClusterThreshold = Math.max(0.30, Math.min(0.70, settings.face_cluster_threshold));
  }
  if (el.sliderFaceClusterThreshold) {
    el.sliderFaceClusterThreshold.value = state.faceClusterThreshold.toFixed(2);
  }
  if (el.labelFaceClusterThreshold) {
    el.labelFaceClusterThreshold.textContent = state.faceClusterThreshold.toFixed(2);
  }
  if (typeof settings.auto_tag_language === "string") {
    applyAutoTagLanguage(settings.auto_tag_language);
  }
  if (typeof settings.xmp_sidecar_naming === "string") {
    applyXmpSidecarNaming(settings.xmp_sidecar_naming);
  }
  if (typeof settings.session_show_all === "boolean") {
    state.sessionShowAll = settings.session_show_all;
    state.sessionGridPage = 0;
  }
  const showEdited =
    typeof settings.library_show_edited === "boolean"
      ? settings.library_show_edited
      : settings.show_catalog_edited_previews !== false;
  state.showCatalogEditedPreviews = showEdited;
  if (el.chkCatalogEditedPreviews) {
    el.chkCatalogEditedPreviews.checked = state.showCatalogEditedPreviews;
  }
  if (typeof libraryView !== "undefined" && libraryView) {
    if (typeof libraryView.applyPersistedSettings === "function") {
      libraryView.applyPersistedSettings(settings);
    } else if (typeof libraryView.setEditedPreviewEnabled === "function") {
      libraryView.setEditedPreviewEnabled(state.showCatalogEditedPreviews, { bumpRev: false, rerender: false });
    }
    if (typeof settings.pair_raw_jpeg === "boolean") {
      libraryView.setPairRawJpeg?.(Boolean(settings.pair_raw_jpeg));
    }
  }
}

// ============================================================================
// Settings Popover (Hash Cache, Default Cleanup Action, Explorer Integration)
// ============================================================================
function applyDefaultAction(action) {
  const valid = ["trash", "vault", "hardlink"].includes(action) ? action : "trash";
  state.defaultAction = valid;
  localStorage.setItem("dupfinder_default_action", valid);
  if (el.selectDefaultAction) {
    el.selectDefaultAction.value = valid;
  }
  updateDefaultActionHighlight();
}

function updateDefaultActionHighlight() {
  const activeAction =
    state.defaultAction === "hardlink" && state.mode !== "exact" ? "trash" : state.defaultAction;
  el.btnActionTrash?.classList.toggle("is-default-action", activeAction === "trash");
  el.btnActionVault?.classList.toggle("is-default-action", activeAction === "vault");
  el.btnActionHardlink?.classList.toggle("is-default-action", activeAction === "hardlink");
}

function runDefaultCleanupAction() {
  if (state.selectedPaths.size === 0) return;
  if (state.defaultAction === "vault") {
    processSelectedFiles("vault");
  } else if (state.defaultAction === "hardlink") {
    if (state.mode === "exact") {
      hardlinkSelectedFiles();
    } else {
      processSelectedFiles("trash");
    }
  } else {
    processSelectedFiles("trash");
  }
}

function updateExplorerMenuUI() {
  if (!el.settingsExplorerSection || !el.toggleExplorerMenu) return;
  el.settingsExplorerSection.classList.toggle("hidden", !state.explorerMenu.supported);
  el.toggleExplorerMenu.checked = Boolean(state.explorerMenu.enabled);
}

async function fetchCacheStats() {
  if (!el.settingsCacheStats) return;
  try {
    const stats = await apiFetch("/api/cache/stats");
    if (stats && stats.enabled === false) {
      el.settingsCacheStats.textContent = "Hash cache is disabled.";
      el.btnCachePrune.disabled = true;
      if (el.btnCacheCompact) el.btnCacheCompact.disabled = true;
      el.btnCacheClear.disabled = true;
      return;
    }
    const count = Number(stats?.entry_count ?? 0);
    const bytes = Number(stats?.size_bytes ?? 0);
    el.settingsCacheStats.textContent = `${count.toLocaleString()} entr${count === 1 ? "y" : "ies"} · ${formatBytes(bytes)}`;
    el.btnCachePrune.disabled = false;
    if (el.btnCacheCompact) el.btnCacheCompact.disabled = false;
    el.btnCacheClear.disabled = count === 0 && bytes === 0;
  } catch {
    el.settingsCacheStats.textContent = "Cache stats unavailable.";
  }
}

function renderOfflineThumbCacheStats(st) {
  if (!el.offlineThumbCacheStats) return;
  const count = Number(st?.file_count ?? 0);
  const bytes = Number(st?.total_bytes ?? 0);
  const maxMb = Number(st?.max_mb ?? 500);
  if (!st || !st.enabled) {
    el.offlineThumbCacheStats.textContent = "Disabled (0 MB)";
  } else {
    el.offlineThumbCacheStats.textContent = `${count.toLocaleString()} cached · ${formatBytes(bytes)} / ${maxMb} MB`;
  }
  if (el.btnClearOfflineThumbCache) {
    el.btnClearOfflineThumbCache.disabled = count === 0;
  }
}

async function refreshOfflineThumbCacheStats() {
  if (!el.offlineThumbCacheStats) return;
  try {
    const st = await apiFetch("/api/cache/offline-thumbs/stats");
    renderOfflineThumbCacheStats(st);
  } catch {
    el.offlineThumbCacheStats.textContent = "Offline cache stats unavailable.";
    if (el.btnClearOfflineThumbCache) el.btnClearOfflineThumbCache.disabled = true;
  }
}

async function fetchExplorerMenuSetting() {
  try {
    const res = await apiFetch("/api/settings/explorer-menu");
    if (res && typeof res.supported === "boolean") {
      state.explorerMenu = { supported: res.supported, enabled: Boolean(res.enabled) };
      updateExplorerMenuUI();
    }
  } catch {
    // Keep existing explorerMenu state
  }
}

// ============================================================================
// Multi-Model AI Vision Selection
// ============================================================================
function formatAiModelOption(model) {
  const label = model.label || model.name;
  if (typeof model.size_mb === "number" && Number.isFinite(model.size_mb)) {
    return `${label} · ${model.size_mb.toFixed(1)} MB`;
  }
  return label;
}

function getActiveAiModelLabel() {
  const active = state.aiModels.find((m) => m.name === state.activeAiModel);
  if (active) return active.label || active.name;
  if (state.activeAiModel) return state.activeAiModel;
  return "Color Histogram (Fallback)";
}

function isGpuProviderActive() {
  return state.activeProvider === "DmlExecutionProvider";
}

function formatProvidersTooltip() {
  const shortProviders = state.aiProviders.length
    ? state.aiProviders.map((p) => String(p).replace(/ExecutionProvider$/i, ""))
    : ["CPU"];
  const activeShort = String(state.activeProvider || "CPUExecutionProvider").replace(/ExecutionProvider$/i, "");
  return `Active: ${activeShort} · Available providers: ${shortProviders.join(", ")}`;
}

function syncComputeStateFromPayload(payload) {
  if (!payload || typeof payload !== "object") return;
  if (typeof payload.compute_device === "string") {
    state.computeDevice = payload.compute_device === "cpu" ? "cpu" : "auto";
  }
  if (typeof payload.gpu_available === "boolean") {
    state.gpuAvailable = payload.gpu_available;
  }
  if (typeof payload.active_provider === "string" && payload.active_provider) {
    state.activeProvider = payload.active_provider;
  }
  if (Array.isArray(payload.providers) && payload.providers.length) {
    state.aiProviders = payload.providers;
  }
}

function updateAiModelInlineUI() {
  if (!el.aiModelInlineInfo || !el.aiModelActiveLabel) return;
  const isAiSelected = el.selectSimilarAlgo?.value === "AI-Embedding";
  el.aiModelInlineInfo.classList.toggle("hidden", !isAiSelected);
  const modelLabel = getActiveAiModelLabel();
  const gpuActive = isGpuProviderActive();
  const deviceTag = gpuActive ? "GPU" : "CPU";
  el.aiModelActiveLabel.textContent = modelLabel;
  el.aiModelInlineInfo.title = `${modelLabel} · ${deviceTag} (${formatProvidersTooltip()})`;
  if (el.aiModelComputeBadge) {
    el.aiModelComputeBadge.textContent = deviceTag;
    el.aiModelComputeBadge.classList.toggle("compute-badge-gpu", gpuActive);
    el.aiModelComputeBadge.classList.toggle("compute-badge-cpu", !gpuActive);
    el.aiModelComputeBadge.title = formatProvidersTooltip();
  }
}

function renderComputeDeviceUI() {
  if (el.selectComputeDevice) {
    el.selectComputeDevice.value = state.computeDevice === "cpu" ? "cpu" : "auto";
  }
  if (el.badgeComputeProvider) {
    const gpuActive = isGpuProviderActive();
    el.badgeComputeProvider.textContent = gpuActive ? "GPU · DirectML" : "CPU";
    el.badgeComputeProvider.classList.toggle("compute-badge-gpu", gpuActive);
    el.badgeComputeProvider.classList.toggle("compute-badge-cpu", !gpuActive);
    el.badgeComputeProvider.title = formatProvidersTooltip();
  }
  updateAiModelInlineUI();
}

function renderAiModelSelect() {
  if (!el.selectAiModel) return;
  if (!state.aiModels.length) {
    el.selectAiModel.innerHTML = `<option value="">No ONNX models available</option>`;
    el.selectAiModel.disabled = true;
    if (el.settingsAiProviders) {
      el.settingsAiProviders.textContent = "Fallback: Color Histogram";
    }
    renderComputeDeviceUI();
    return;
  }

  el.selectAiModel.disabled = false;
  el.selectAiModel.innerHTML = state.aiModels
    .map((m) => {
      const selected = m.name === state.activeAiModel ? "selected" : "";
      return `<option value="${escapeHtml(m.name)}" ${selected}>${escapeHtml(formatAiModelOption(m))}</option>`;
    })
    .join("");

  if (state.activeAiModel) {
    el.selectAiModel.value = state.activeAiModel;
  }

  if (el.settingsAiProviders) {
    if (state.aiProviders.length) {
      const shortProviders = state.aiProviders.map((p) => String(p).replace(/ExecutionProvider$/i, ""));
      el.settingsAiProviders.textContent = `Providers: ${shortProviders.join(", ")}`;
    } else {
      el.settingsAiProviders.textContent = "ONNX Runtime vision encoder";
    }
  }
  renderComputeDeviceUI();
}

async function fetchAiModels() {
  try {
    const data = await apiFetch("/api/models");
    state.aiModels = Array.isArray(data?.models) ? data.models : [];
    state.activeAiModel = data?.active_model || (state.aiModels[0]?.name ?? null);
    state.aiProviders = Array.isArray(data?.providers) ? data.providers : [];
    state.gpuInfo = data?.gpu_info || null;
    syncComputeStateFromPayload(data);
    renderAiModelSelect();
    if (typeof modelManagerController !== "undefined" && modelManagerController?.renderGpuHintBanner) {
      modelManagerController.renderGpuHintBanner(state.gpuInfo);
    }
  } catch {
    renderAiModelSelect();
  }
}

async function setComputeDevice(device) {
  const target = device === "cpu" ? "cpu" : "auto";
  try {
    if (el.selectComputeDevice) el.selectComputeDevice.disabled = true;
    const res = await apiFetch("/api/models/device", {
      method: "POST",
      body: { device: target },
    });
    if (res?.ai_backend && typeof res.ai_backend === "object") {
      state.aiBackend = res.ai_backend;
      syncComputeStateFromPayload(res.ai_backend);
    }
    syncComputeStateFromPayload(res);
    renderComputeDeviceUI();
    if (isGpuProviderActive()) {
      showToast("AI Compute set to Auto (GPU · DirectML).", "success");
    } else if (state.computeDevice === "cpu") {
      showToast("AI Compute set to CPU Only.", "success");
    } else {
      showToast("AI Compute set to Auto (CPU).", "info");
    }
  } catch (err) {
    renderComputeDeviceUI();
    showToast(`Failed to switch compute device: ${err.message}`, "error");
  } finally {
    if (el.selectComputeDevice) {
      el.selectComputeDevice.disabled = false;
    }
  }
}

async function selectAiModel(modelName) {
  if (!modelName) return;
  try {
    if (el.selectAiModel) el.selectAiModel.disabled = true;
    const res = await apiFetch("/api/models/select", {
      method: "POST",
      body: { model_name: modelName },
    });
    state.activeAiModel = res?.active_model || modelName;
    if (res?.ai_backend) {
      state.aiBackend = res.ai_backend;
      syncComputeStateFromPayload(res.ai_backend);
    }
    renderAiModelSelect();
    showToast(`AI Vision Model switched to ${getActiveAiModelLabel()}.`, "success");
  } catch (err) {
    renderAiModelSelect();
    showToast(`Failed to switch AI model: ${err.message}`, "error");
  } finally {
    if (el.selectAiModel && state.aiModels.length) {
      el.selectAiModel.disabled = false;
    }
  }
}

function applyPreserveEarliestDate(enabled) {
  state.preserveEarliestDate = Boolean(enabled);
  localStorage.setItem("dupfinder_preserve_earliest_date", state.preserveEarliestDate ? "true" : "false");
  if (el.togglePreserveDate) {
    el.togglePreserveDate.checked = state.preserveEarliestDate;
  }
}

function applyFaceCullingEnabled(enabled) {
  state.faceCullingEnabled = Boolean(enabled);
  localStorage.setItem("dupfinder_face_culling_enabled", state.faceCullingEnabled ? "true" : "false");
  if (el.chkFaceCullingEnabled) {
    el.chkFaceCullingEnabled.checked = state.faceCullingEnabled;
  }
}

function applyBlinkEarThreshold(rawValue) {
  const num = Number(rawValue);
  const clamped = Number.isFinite(num)
    ? Math.max(0.1, Math.min(0.35, Math.round(num * 100) / 100))
    : 0.2;
  state.blinkEarThreshold = clamped;
  localStorage.setItem("dupfinder_blink_ear_threshold", clamped.toFixed(2));
  if (el.inputBlinkEarThreshold) {
    el.inputBlinkEarThreshold.value = clamped.toFixed(2);
  }
  if (el.blinkEarValue) {
    el.blinkEarValue.textContent = clamped.toFixed(2);
  }
}

function applyCapabilities(caps) {
  if (!caps || typeof caps !== "object") return;
  if (typeof caps.face_culling === "boolean") {
    state.capabilities.face_culling = caps.face_culling;
  }
  if (typeof caps.face_culling_ready === "boolean") {
    state.capabilities.face_culling_ready = caps.face_culling_ready;
  }
  if (typeof caps.text_encoder_ready === "boolean") {
    state.capabilities.text_encoder_ready = caps.text_encoder_ready;
  }
  if (typeof caps.siglip2_ready === "boolean") {
    state.capabilities.siglip2_ready = caps.siglip2_ready;
  }
  state.aiSetupBootstrapped = true;
  updateFaceCullingStatusUI();
  if (typeof syncAiSetupBanner === "function") {
    syncAiSetupBanner();
  }
}

function updateFaceCullingStatusUI() {
  const ready = Boolean(state.capabilities?.face_culling_ready);
  if (el.faceCullingStatusText) {
    el.faceCullingStatusText.textContent = ready ? "Ready" : "Model not installed (~4.9 MB)";
    el.faceCullingStatusText.classList.toggle("is-ready", ready);
  }
  if (el.btnFaceModelsShortcut) {
    el.btnFaceModelsShortcut.classList.toggle("hidden", ready);
  }
}

function applyIgnoreCompanionPairs(enabled) {
  state.ignoreCompanionPairs = Boolean(enabled);
  localStorage.setItem("dupfinder_ignore_raw_jpeg_pairs", state.ignoreCompanionPairs ? "true" : "false");
  if (el.toggleIgnoreCompanionPairs) {
    el.toggleIgnoreCompanionPairs.checked = state.ignoreCompanionPairs;
  }
}

function applyProtectDerivativeCopies(enabled) {
  state.protectDerivativeCopies = Boolean(enabled);
  localStorage.setItem("dupfinder_protect_derivative_copies", state.protectDerivativeCopies ? "true" : "false");
  if (el.toggleProtectDerivatives) {
    el.toggleProtectDerivatives.checked = state.protectDerivativeCopies;
  }
}

const DEFAULT_SIDECAR_EXTENSIONS = [".xmp", ".dop", ".pp3", ".cos"];

function parseSidecarExtensions(raw) {
  const parts = Array.isArray(raw)
    ? raw
    : String(raw ?? "").split(/[\s,;]+/);
  const seen = new Set();
  const normalized = [];
  for (const part of parts) {
    const cleaned = String(part || "").trim().toLowerCase().replace(/^\.+/, "");
    if (!cleaned) continue;
    const ext = `.${cleaned}`;
    if (!seen.has(ext)) {
      seen.add(ext);
      normalized.push(ext);
    }
  }
  return normalized.length ? normalized : [...DEFAULT_SIDECAR_EXTENSIONS];
}

function applySyncXmpSidecars(enabled) {
  state.syncXmpSidecars = Boolean(enabled);
  localStorage.setItem("dupfinder_sync_xmp_sidecars", state.syncXmpSidecars ? "true" : "false");
  if (el.toggleSyncXmp) {
    el.toggleSyncXmp.checked = state.syncXmpSidecars;
  }
}

function applySidecarExtensions(rawValue) {
  const exts = parseSidecarExtensions(rawValue);
  const formatted = exts.join(", ");
  state.sidecarExtensions = exts;
  state.lastSavedSidecarExtensions = formatted;
  localStorage.setItem("dupfinder_sidecar_extensions", formatted);
  if (el.inputSidecarExtensions) {
    el.inputSidecarExtensions.value = formatted;
  }
}

function persistSidecarExtensionsIfChanged() {
  if (!el.inputSidecarExtensions) return;
  const exts = parseSidecarExtensions(el.inputSidecarExtensions.value);
  const formatted = exts.join(", ");
  el.inputSidecarExtensions.value = formatted;
  if (formatted === state.lastSavedSidecarExtensions) return;
  state.sidecarExtensions = exts;
  state.lastSavedSidecarExtensions = formatted;
  localStorage.setItem("dupfinder_sidecar_extensions", formatted);
  saveSettingsPatch({ sidecar_extensions: exts });
  showToast(`Sidecar extensions saved: ${formatted}`, "info");
}

function updateIgnoredStatsUI(count) {
  const n = Math.max(0, Number(count) || 0);
  state.ignoredCount = n;
  if (el.settingsIgnoredCount) {
    el.settingsIgnoredCount.textContent = `${n.toLocaleString()} ignored set${n === 1 ? "" : "s"}`;
  }
  if (el.btnResetIgnored) {
    el.btnResetIgnored.disabled = n === 0;
  }
}

async function fetchIgnoredStats() {
  if (!el.settingsIgnoredCount) return;
  try {
    const res = await apiFetch("/api/sets/ignored/stats");
    updateIgnoredStatsUI(res?.ignored_count ?? 0);
  } catch {
    el.settingsIgnoredCount.textContent = "Unavailable";
  }
}

async function resetIgnoredSets() {
  try {
    if (el.btnResetIgnored) el.btnResetIgnored.disabled = true;
    const res = await apiFetch("/api/sets/ignored", { method: "DELETE" });
    const removed = Number(res?.removed ?? 0);
    updateIgnoredStatsUI(0);
    showToast(
      removed > 0
        ? `Reset ${removed.toLocaleString()} ignored set${removed === 1 ? "" : "s"}.`
        : "Ignored sets list is already empty.",
      "success"
    );
  } catch (err) {
    showToast(`Failed to reset ignored sets: ${err.message}`, "error");
    await fetchIgnoredStats();
  }
}

function setSettingsTab(tabName) {
  const mapped = tabName === "photographer" ? "culling" : tabName;
  const valid = ["general", "culling", "catalog", "ai", "about"].includes(mapped) ? mapped : "general";
  state.settingsTab = valid;
  el.settingsTabs?.querySelectorAll("[data-settings-tab]").forEach((btn) => {
    const active = btn.dataset.settingsTab === valid;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  el.settingsPopover?.querySelectorAll("[data-settings-pane]").forEach((pane) => {
    const active = pane.dataset.settingsPane === valid;
    pane.classList.toggle("hidden", !active);
    pane.hidden = !active;
  });
  if (valid === "ai") {
    fetchTasteStatus();
    refreshSettingsVlmSummary();
  }
}

function syncFaceIdentityStatusPill() {
  if (!el.faceIdentityStatusPill) return;
  if (state.faceIdentityEnabled) {
    el.faceIdentityStatusPill.textContent = "Active";
    el.faceIdentityStatusPill.classList.add("has-selection");
  } else {
    el.faceIdentityStatusPill.textContent = "Off";
    el.faceIdentityStatusPill.classList.remove("has-selection");
  }
}

async function refreshSettingsVlmSummary() {
  if (!el.settingsVlmStatusPill) return;
  try {
    const st = await apiFetch("/api/vlm/status");
    const installedCount = Array.isArray(st?.installed_models) ? st.installed_models.length : 0;
    if (st?.reachable) {
      el.settingsVlmStatusPill.textContent = st?.enabled
        ? `Ready · ${st.model || "Ollama"}`
        : `Connected (${installedCount} installed)`;
      el.settingsVlmStatusPill.classList.add("has-selection");
    } else {
      el.settingsVlmStatusPill.textContent = st?.ollama_binary_found ? "Ollama stopped" : "Optional (Offline)";
      el.settingsVlmStatusPill.classList.remove("has-selection");
    }
    if (el.settingsVlmSummaryHint) {
      const providerLabel = st?.provider === "openai_compat" ? "llama.cpp / OpenAI" : "Ollama";
      const cleanUrl = String(st?.base_url || "127.0.0.1").replace(/^https?:\/\//i, "");
      el.settingsVlmSummaryHint.textContent = st?.reachable
        ? `${providerLabel} on ${cleanUrl}`
        : "Optional local Vision-LLM (127.0.0.1) for captions, compare & filters.";
    }
  } catch {
    el.settingsVlmStatusPill.textContent = "Optional (Offline)";
    el.settingsVlmStatusPill.classList.remove("has-selection");
  }
}

function openSettingsPopover(tab = null) {
  if (!el.settingsPopover || !el.btnSettings) return;
  setSettingsTab(tab || state.settingsTab || "general");
  el.settingsPopover.classList.remove("hidden");
  el.btnSettings.classList.add("active");
  el.btnSettings.setAttribute("aria-expanded", "true");
  fetchCacheStats();
  refreshOfflineThumbCacheStats();
  fetchIgnoredStats();
  fetchExplorerMenuSetting();
  fetchAiModels();
  fetchLightroomStatus();
  fetchTasteStatus();
  if ((tab || state.settingsTab) === "ai") {
    refreshSettingsVlmSummary();
  }
}

// Personal Taste ("Cull like Me") — Modularized in model_manager.js

// Universal Photo Catalog Bridge — Modularized in catalog_bridge_ui.js

// ============================================================================
// Zero-Clutter Auto-Tagging (Modularized in autotag.js)
// ============================================================================
const autoTagController = createAutoTagController({
  el,
  state,
  videoExts: VIDEO_EXTS,
  isAudioMeta,
  findMetaAndSet,
  getVisibleSets,
  getBestMetaForSet,
  apiFetch,
  showToast,
  fetchResults,
  onTagsApplied: async (appliedPaths) => {
    if (typeof libraryView !== "undefined" && libraryView) {
      if (state.workspace === "library") {
        libraryView.invalidateExifCache(appliedPaths);
        await Promise.all([libraryView.queryItems(), libraryView.loadFacets()]);
        libraryView.renderInspector();
      } else {
        libraryView.markDirty(appliedPaths);
      }
    }
  },
  updateUndoRedoUI,
  setActionBusy,
  runHistory,
  closeOtherOverlays: () => {
    hideContextMenu();
    closeSettingsPopover();
    closeCommandPalette();
    closeShortcutsModal();
    closeAboutModal();
    closeModelsModal();
    closeCatalogExportModal();
    peopleManager.close();
    closeFaceAssignModal();
  },
  escapeHtml,
  extractXmpLeafTag,
  getFileBasename,
});
const {
  applyXmpSidecarNaming,
  applyAutoTagLanguage,
  applyAutoTagIncludeSeason,
  applyAutoTagIncludeLocation,
  applyAutoTagMaxPerPhoto,
  openAutoTagModal,
  closeAutoTagModal,
} = autoTagController;

const peopleManager = createPeopleManager({
  modalEl: el.peopleModal,
  bodyEl: el.peopleModalBody,
  filterBarEl: el.peopleFilterBar,
  searchInputEl: el.inputPeopleSearch,
  clearSearchBtnEl: el.btnClearPeopleSearch,
  unnamedOnlyEl: el.chkPeopleUnnamedOnly,
  statusPillEl: el.peopleStatusPill,
  btnClusterEl: el.btnPeopleCluster,
  btnReverseFaceEl: el.btnPeopleReverseFace,
  btnRebuildProtosEl: el.btnPeopleRebuildProtos,
  btnRematchUnnamedEl: el.btnPeopleRematchUnnamed,
  btnClearEl: el.btnPeopleClearAll,
  btnCloseXEl: el.btnPeopleCloseX,
  btnCloseEl: el.btnPeopleClose,
  apiFetch,
  showToast,
  onFilterByPerson: (person) => {
    state.personFilter = person ? { person_id: person.person_id, name: person.name } : null;
    switchTab("results");
    renderResults();
    updateSelectionUI();
    if (person) showToast(`Filtered results by person: ${person.name}`, "info");
  },
  onYearlyEvolution: (person) => {
    if (!person) return;
    switchWorkspace("library");
    libraryView.openPersonEvolution(person);
  },
  onPeopleChanged: async (updatedPeople) => {
    if (state.personFilter && Array.isArray(updatedPeople)) {
      const targetId = String(state.personFilter.person_id);
      const match = updatedPeople.find((p) => String(p?.person_id) === targetId);
      if (!match) {
        state.personFilter = null;
      } else if (match.name && match.name !== state.personFilter.name) {
        state.personFilter = { person_id: match.person_id, name: match.name };
      }
    }
    if (state.sets.length > 0) {
      await fetchResults(false);
    } else {
      updateResultFilterChips();
    }
  },
  onOpenModelManager: () => openModelsModal(),
  onOpenReverseFace: () => openReverseFaceModal(),
});

function closeSettingsPopover() {
  if (!el.settingsPopover || !el.btnSettings) return;
  el.settingsPopover.classList.add("hidden");
  el.btnSettings.classList.remove("active");
  el.btnSettings.setAttribute("aria-expanded", "false");
}

function toggleSettingsPopover() {
  if (!el.settingsPopover) return;
  if (el.settingsPopover.classList.contains("hidden")) {
    openSettingsPopover();
  } else {
    closeSettingsPopover();
  }
}

async function pruneHashCache() {
  try {
    el.btnCachePrune.disabled = true;
    const res = await apiFetch("/api/cache/prune", { method: "POST" });
    const removed = Number(res?.removed ?? 0);
    const remaining = Number(res?.remaining ?? 0);
    const bytes = Number(res?.size_bytes ?? 0);
    el.settingsCacheStats.textContent = `${remaining.toLocaleString()} entr${remaining === 1 ? "y" : "ies"} · ${formatBytes(bytes)}`;
    showToast(
      removed > 0
        ? `Pruned ${removed.toLocaleString()} missing cache entr${removed === 1 ? "y" : "ies"}.`
        : "Hash cache is already clean (0 missing entries).",
      "success"
    );
  } catch (err) {
    showToast(`Failed to prune cache: ${err.message}`, "error");
  } finally {
    el.btnCachePrune.disabled = false;
  }
}

async function compactHashCache() {
  try {
    if (el.btnCacheCompact) el.btnCacheCompact.disabled = true;
    const res = await apiFetch("/api/cache/compact", { method: "POST" });
    const ok = res?.ok !== false;
    const integrity = String(res?.integrity || (ok ? "ok" : "warning")).trim();
    const freed = Number(res?.total_reclaimed_bytes ?? res?.freed_bytes ?? 0);
    const dbCount = res?.databases && typeof res.databases === "object" ? Object.keys(res.databases).length : 0;
    const scopeLbl = dbCount > 1 ? `All ${dbCount} databases` : "Cache";
    if (!ok) {
      showToast(`${scopeLbl} integrity warning (${integrity})`, "warning");
    } else if (freed > 0) {
      showToast(`${scopeLbl} healthy (${integrity}) · reclaimed ${formatBytes(freed)}`, "success");
    } else {
      showToast(`${scopeLbl} healthy (${integrity})`, "success");
    }
  } catch (err) {
    showToast(`Failed to compact databases: ${err.message}`, "error");
  } finally {
    if (el.btnCacheCompact) el.btnCacheCompact.disabled = false;
    await fetchCacheStats();
  }
}

async function clearHashCache() {
  const confirmed = await showConfirmModal(
    "Clear Hash Cache",
    "Remove all cached file hashes? Future scans will re-compute hashes for previously scanned files.",
    "Clear Cache"
  );
  if (!confirmed) return;
  try {
    el.btnCacheClear.disabled = true;
    const res = await apiFetch("/api/cache/clear", { method: "POST" });
    const removed = Number(res?.removed ?? 0);
    const remaining = Number(res?.remaining ?? 0);
    const bytes = Number(res?.size_bytes ?? 0);
    el.settingsCacheStats.textContent = `${remaining.toLocaleString()} entr${remaining === 1 ? "y" : "ies"} · ${formatBytes(bytes)}`;
    showToast(`Cleared ${removed.toLocaleString()} cached hash entr${removed === 1 ? "y" : "ies"}.`, "success");
  } catch (err) {
    showToast(`Failed to clear cache: ${err.message}`, "error");
  } finally {
    await fetchCacheStats();
  }
}

async function onToggleExplorerMenu() {
  const nextEnabled = Boolean(el.toggleExplorerMenu.checked);
  try {
    el.toggleExplorerMenu.disabled = true;
    const res = await apiFetch("/api/settings/explorer-menu", {
      method: "POST",
      body: { enabled: nextEnabled },
    });
    state.explorerMenu.enabled = Boolean(res?.enabled ?? nextEnabled);
    updateExplorerMenuUI();
    showToast(
      state.explorerMenu.enabled
        ? "Added 'Scan with GlassBox Photo' to folder right-click menu."
        : "Removed 'Scan with GlassBox Photo' from folder right-click menu.",
      "success"
    );
  } catch (err) {
    el.toggleExplorerMenu.checked = !nextEnabled;
    showToast(`Explorer menu update failed: ${err.message}`, "error");
  } finally {
    el.toggleExplorerMenu.disabled = false;
  }
}

// ============================================================================
// Scan Profiles
// ============================================================================
async function fetchProfiles() {
  try {
    const data = await apiFetch("/api/profiles");
    state.profiles = Array.isArray(data?.profiles) ? data.profiles : [];
    renderProfileSelect();
  } catch {
    state.profiles = [];
    renderProfileSelect();
  }
  updateEmptyStateActions();
}

function renderProfileSelect(selectedName = "") {
  const options = [`<option value="">Load profile...</option>`].concat(
    state.profiles.map(
      (p) => `<option value="${escapeHtml(p.name)}" ${p.name === selectedName ? "selected" : ""}>${escapeHtml(p.name)}</option>`
    )
  );
  el.selectProfile.innerHTML = options.join("");
  const hasSelection = Boolean(el.selectProfile.value);
  el.btnLoadProfile.disabled = !hasSelection;
  el.btnDeleteProfile.disabled = !hasSelection;
}

function loadProfileByName(name) {
  const profile = state.profiles.find((p) => p.name === name);
  el.btnLoadProfile.disabled = !profile;
  el.btnDeleteProfile.disabled = !profile;
  if (!profile) return;
  state.folders = Array.isArray(profile.folders) ? [...profile.folders] : [];
  state.protectedFolders = new Set(
    Array.isArray(profile.protected_folders)
      ? profile.protected_folders.filter((f) => state.folders.includes(f))
      : []
  );
  renderFolders();
  if (profile.mode) updateModeUI(profile.mode);
  if (profile.exact_algo) el.selectExactAlgo.value = profile.exact_algo;
  if (profile.similar_algo) el.selectSimilarAlgo.value = profile.similar_algo;
  updateAiModelInlineUI();
  if (typeof profile.threshold === "number") {
    el.inputThreshold.value = String(profile.threshold);
    el.thresholdValue.textContent = String(profile.threshold);
    el.inputVideoThreshold.value = String(profile.threshold);
    el.videoThresholdValue.textContent = String(profile.threshold);
    if (el.inputAudioThreshold && el.audioThresholdValue) {
      el.inputAudioThreshold.value = String(profile.threshold);
      el.audioThresholdValue.textContent = String(profile.threshold);
    }
  }
  if (Array.isArray(profile.exclude_patterns)) {
    el.inputExcludePatterns.value = profile.exclude_patterns.join(", ");
  } else if (typeof profile.exclude_patterns === "string") {
    el.inputExcludePatterns.value = profile.exclude_patterns;
  } else {
    el.inputExcludePatterns.value = "";
  }
  if (el.inputBurstMode) {
    el.inputBurstMode.checked = Boolean(profile.burst_mode);
  }
  el.inputProfileName.value = profile.name;
  showToast(`Loaded profile "${profile.name}".`, "success");
}

async function saveCurrentProfile() {
  const name = (el.inputProfileName.value || el.selectProfile.value || "").trim();
  if (!name) {
    el.inputProfileName.focus();
    showToast("Please enter a profile name before saving.", "warning");
    return;
  }
  try {
    await apiFetch("/api/profiles", {
      method: "POST",
      body: {
        name,
        folders: state.folders,
        protected_folders: [...state.protectedFolders],
        mode: state.mode,
        exact_algo: el.selectExactAlgo.value,
        similar_algo: el.selectSimilarAlgo.value,
        threshold:
          state.mode === "videos"
            ? Number(el.inputVideoThreshold.value)
            : state.mode === "audio"
              ? Number(el.inputAudioThreshold?.value ?? 8)
              : Number(el.inputThreshold.value),
        burst_mode: Boolean(el.inputBurstMode?.checked),
        exclude_patterns: el.inputExcludePatterns.value.trim(),
      },
    });
    await fetchProfiles();
    renderProfileSelect(name);
    showToast(`Profile "${name}" saved.`, "success");
  } catch (err) {
    showToast(`Failed to save profile: ${err.message}`, "error");
  }
}

async function deleteSelectedProfile() {
  const name = el.selectProfile.value;
  if (!name) return;
  const confirmed = await showConfirmModal("Delete Profile", `Delete saved scan profile "${name}"?`, "Delete");
  if (!confirmed) return;
  try {
    await apiFetch(`/api/profiles/${encodeURIComponent(name)}`, { method: "DELETE" });
    if (el.inputProfileName.value.trim() === name) {
      el.inputProfileName.value = "";
    }
    await fetchProfiles();
    showToast(`Profile "${name}" deleted.`, "info");
  } catch (err) {
    showToast(`Failed to delete profile: ${err.message}`, "error");
  }
}

// ============================================================================
// Persistent Session Restore
// ============================================================================
async function checkPreviousSession() {
  if (state.scanning || state.totalSets > 0 || state.emptyFolders.length > 0) {
    state.hasPreviousSession = false;
    el.sessionBanner.classList.add("hidden");
    updateEmptyStateActions();
    return;
  }
  try {
    const data = await apiFetch("/api/session");
    if (data && data.has_session) {
      state.hasPreviousSession = true;
      const setsCount = Number(data.total_sets ?? data.sets_count ?? 0);
      const wasted = Number(data.total_wasted_space ?? 0);
      const mode = data.mode || "similar";
      const detail = mode === "empty"
        ? `${Number(data.empty_count ?? 0)} empty folders`
        : `${setsCount.toLocaleString()} set${setsCount === 1 ? "" : "s"} · ${formatBytes(wasted)}`;
      el.sessionBannerText.textContent = `Previous session available (${detail})`;
      el.sessionBanner.classList.remove("hidden");
    } else {
      state.hasPreviousSession = false;
      el.sessionBanner.classList.add("hidden");
    }
  } catch {
    state.hasPreviousSession = false;
    el.sessionBanner.classList.add("hidden");
  }
  updateEmptyStateActions();
}

async function restorePreviousSession() {
  try {
    el.btnRestoreSession.disabled = true;
    const res = await apiFetch("/api/session/restore", { method: "POST" });
    state.hasPreviousSession = false;
    el.sessionBanner.classList.add("hidden");
    if (Array.isArray(res?.folders) && res.folders.length) {
      state.folders = [...res.folders];
      state.protectedFolders = new Set(
        Array.isArray(res?.protected_folders)
          ? res.protected_folders.filter((f) => state.folders.includes(f))
          : []
      );
      renderFolders();
    }
    await Promise.all([fetchStatus(), fetchResults(), fetchVaultCount()]);
    if (typeof libraryView !== "undefined" && libraryView) {
      libraryView.invalidateExifCache();
      if (state.workspace === "library") {
        await Promise.all([libraryView.queryItems(), libraryView.loadFacets()]);
        libraryView.renderInspector();
      } else {
        libraryView.markDirty();
      }
    }
    showToast("Previous session restored.", "success");
  } catch (err) {
    showToast(`Failed to restore session: ${err.message}`, "error");
  } finally {
    el.btnRestoreSession.disabled = false;
  }
}

function initInspectorResizer() {
  let dragging = false;
  el.inspectorResizer.addEventListener("pointerdown", (e) => {
    dragging = true;
    el.inspectorResizer.classList.add("dragging");
    el.inspectorResizer.setPointerCapture(e.pointerId);
  });
  el.inspectorResizer.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const maxViewport = Math.max(260, Math.min(1200, Math.floor(window.innerWidth * 0.65)));
    const newWidth = Math.max(260, Math.min(maxViewport, Math.round(window.innerWidth - e.clientX)));
    el.inspector.style.width = `${newWidth}px`;
  });
  const finishResize = () => {
    if (!dragging) return;
    dragging = false;
    el.inspectorResizer.classList.remove("dragging");
    const currentPx = parseInt(el.inspector.style.width, 10) || el.inspector.getBoundingClientRect().width;
    applyInspectorWidth(clampInspectorWidth(currentPx), true);
  };
  el.inspectorResizer.addEventListener("pointerup", finishResize);
  el.inspectorResizer.addEventListener("pointercancel", finishResize);
}

// ============================================================================
// Navigation Tabs
// ============================================================================
function syncWorkspaceTabVisibility() {
  const isLib = state.workspace === "library";
  const isSharedTab = state.activeTab === "dashboard" || state.activeTab === "vault";
  if (el.tabLabelResults) {
    el.tabLabelResults.textContent = isLib ? "Library" : "Results";
  }
  el.badgeResults?.classList.toggle("hidden", isLib);
  el.navTabsBar?.classList.remove("hidden");
  el.btnToggleSidebar?.classList.toggle("hidden", isLib);
  if (isLib && !isSharedTab) {
    el.libraryWorkspace?.classList.remove("hidden");
    el.workspace?.classList.add("hidden");
    el.workspace?.classList.remove("workspace-shared-tab");
  } else if (isLib && isSharedTab) {
    el.libraryWorkspace?.classList.add("hidden");
    el.workspace?.classList.remove("hidden");
    el.workspace?.classList.add("workspace-shared-tab");
  } else {
    el.libraryWorkspace?.classList.add("hidden");
    el.workspace?.classList.remove("hidden");
    el.workspace?.classList.remove("workspace-shared-tab");
  }
}

function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `panel-${tabName}`);
  });
  syncWorkspaceTabVisibility();

  if (tabName === "dashboard") {
    const defaultSrc = state.workspace === "library" ? "library" : "session";
    state.dashboardOverviewSource = defaultSrc;
    state.gearSource = defaultSrc;
    if (defaultSrc === "library") {
      fetchLibraryDashboard({ silent: true });
    }
    refreshDashboardView();
    fetchDashboardStats();
    fetchIntegrityStatus({ silent: true });
    fetchBackupAudit({ silent: true });
    fetchBackupSyncStatus({ silent: true });
    if (state.lightroom?.connected) {
      fetchCatalogAudit({ silent: true });
    }
  } else if (tabName === "vault") {
    fetchVault();
  } else if (tabName === "results" && state.workspace === "library") {
    libraryView.activate();
  }
}

// ============================================================================
// Sidebar & Scan Controls
// ============================================================================
function renderFolders() {
  if (el.btnOpenInLibrary) {
    el.btnOpenInLibrary.disabled = state.scanning || (state.folders.length === 0 && state.sets.length === 0);
  }
  if (!state.folders.length) {
    el.folderList.innerHTML = `<div class="folder-empty">No folders selected yet.</div>`;
    return;
  }
  el.folderList.innerHTML = state.folders
    .map((folder, idx) => {
      const isProtected = state.protectedFolders.has(folder);
      return `
      <div class="folder-chip ${isProtected ? "is-protected" : ""}" title="${escapeHtml(folder)}${isProtected ? " (Protected Reference Folder)" : ""}">
        <button class="folder-chip-lock" type="button" data-toggle-protect="${idx}" aria-pressed="${isProtected}"
                title="Protect reference folder — files inside will never be selected or deleted">${isProtected ? "🔒" : "🔓"}</button>
        <span class="folder-chip-path">${escapeHtml(folder)}</span>
        <button class="folder-chip-remove" type="button" data-remove-folder="${idx}" title="Remove folder">&times;</button>
      </div>
    `;
    })
    .join("");
}

function setKeywordSensitivity(sensitivity) {
  const valid = ["strict", "balanced", "broad"].includes(sensitivity) ? sensitivity : "balanced";
  state.keywordSensitivity = valid;
  el.keywordSensitivityControl?.querySelectorAll("[data-sensitivity]").forEach((btn) => {
    const active = btn.dataset.sensitivity === valid;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}

function parseCompoundKeywordQuery(raw) {
  const input = String(raw || "").trim();
  if (!input) return { positive: [], negative: [] };
  const positive = [];
  const negative = [];
  const tokenRe = /([+-]?)(?:"([^"]+)"|'([^']+)'|([^,\s]+))/g;
  let match;
  while ((match = tokenRe.exec(input)) !== null) {
    const prefix = match[1] || "";
    const rawTerm = (match[2] ?? match[3] ?? match[4] ?? "").replace(/,+$/g, "").trim();
    if (!rawTerm) continue;
    if (prefix === "-") {
      if (!negative.includes(rawTerm)) negative.push(rawTerm);
    } else {
      if (!positive.includes(rawTerm)) positive.push(rawTerm);
    }
  }
  return { positive, negative };
}

function resolveKeywordTerms(rawQuery, serverInfo = null) {
  const hasServerPos = Array.isArray(serverInfo?.positive_terms);
  const hasServerNeg = Array.isArray(serverInfo?.negative_terms);
  if (
    serverInfo &&
    (hasServerPos || hasServerNeg) &&
    String(serverInfo.query || "").trim() === String(rawQuery || "").trim()
  ) {
    return {
      positive: (serverInfo.positive_terms || []).map((t) => String(t).trim()).filter(Boolean),
      negative: (serverInfo.negative_terms || []).map((t) => String(t).trim()).filter(Boolean),
    };
  }
  return parseCompoundKeywordQuery(rawQuery);
}

function renderKeywordParsedChipsHtml(positive, negative) {
  const chips = [];
  for (const term of positive) {
    chips.push(
      `<span class="kw-chip kw-chip-pos" title="Include: ${escapeHtml(term)}">+ ${escapeHtml(term)}</span>`
    );
  }
  for (const term of negative) {
    chips.push(
      `<span class="kw-chip kw-chip-neg" title="Exclude: ${escapeHtml(term)}">&minus; ${escapeHtml(term)}</span>`
    );
  }
  if (positive.length === 0 && negative.length > 0) {
    chips.push(`<span class="kw-chip-warn">Add at least one positive term</span>`);
  }
  return chips.join("");
}

function renderKeywordParsedChips(rawQuery, serverInfo = null) {
  if (!el.keywordParsedChips) return;
  const { positive, negative } = resolveKeywordTerms(rawQuery, serverInfo);
  if (!positive.length && !negative.length) {
    el.keywordParsedChips.innerHTML = "";
    el.keywordParsedChips.classList.add("hidden");
    return;
  }
  el.keywordParsedChips.innerHTML = renderKeywordParsedChipsHtml(positive, negative);
  el.keywordParsedChips.classList.remove("hidden");
}

function updateModeUI(mode) {
  state.mode = mode;
  el.scanModeControl.querySelectorAll("[data-mode]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === mode);
  });
  el.reverseQueryBox?.classList.toggle("hidden", mode !== "reverse");
  el.keywordSearchBox?.classList.toggle("hidden", mode !== "keywords");
  el.optionsHighlights?.classList.toggle("hidden", mode !== "highlights");
  el.optionsSimilar.classList.toggle("hidden", mode !== "similar" && mode !== "reverse");
  el.inputBurstMode?.closest(".burst-toggle-row")?.classList.toggle("hidden", mode === "reverse");
  el.optionsExact.classList.toggle("hidden", mode !== "exact");
  el.optionsVideos.classList.toggle("hidden", mode !== "videos");
  el.optionsAudio?.classList.toggle("hidden", mode !== "audio");
  if (mode === "keywords") {
    renderKeywordParsedChips(el.inputKeywordQuery?.value ?? state.keywordQuery, state.keywordSearchInfo);
  }
  updateAiModelInlineUI();
  updateSelectionUI();
  updateDefaultActionHighlight();
}

function renderReverseQueryBox() {
  const p = String(state.queryImagePath || "").trim();
  if (el.inputQueryImagePath && el.inputQueryImagePath.value !== p) {
    el.inputQueryImagePath.value = p;
  }
  if (!p) {
    if (el.reverseQueryThumb) {
      el.reverseQueryThumb.removeAttribute("src");
      el.reverseQueryThumb.classList.add("hidden");
    }
    el.reverseQueryPlaceholder?.classList.remove("hidden");
    if (el.reverseQueryName) {
      el.reverseQueryName.textContent = "No image selected";
      el.reverseQueryName.title = "";
    }
    return;
  }
  const name = state.queryImageMeta?.name || getFileBasename(p);
  if (el.reverseQueryThumb) {
    if (!el.reverseQueryThumb.dataset.errBound) {
      el.reverseQueryThumb.dataset.errBound = "1";
      el.reverseQueryThumb.addEventListener("error", () => {
        el.reverseQueryThumb.classList.add("hidden");
        el.reverseQueryPlaceholder?.classList.remove("hidden");
      });
    }
    el.reverseQueryThumb.src = `/api/thumbnail?path=${encodeURIComponent(p)}&size=120`;
    el.reverseQueryThumb.classList.remove("hidden");
  }
  el.reverseQueryPlaceholder?.classList.add("hidden");
  if (el.reverseQueryName) {
    el.reverseQueryName.textContent = name;
    el.reverseQueryName.title = p;
  }
}

function setQueryImage(path, meta = null) {
  const cleaned = String(path || "").trim();
  state.queryImagePath = cleaned;
  if (cleaned) {
    state.queryImageMeta = {
      path: cleaned,
      name: meta?.name || getFileBasename(cleaned),
      size: typeof meta?.size === "number" ? meta.size : (state.queryImageMeta?.path === cleaned ? state.queryImageMeta.size : 0),
      resolution: Array.isArray(meta?.resolution) ? meta.resolution : (state.queryImageMeta?.path === cleaned ? state.queryImageMeta.resolution : null),
    };
  } else {
    state.queryImageMeta = null;
  }
  renderReverseQueryBox();
}

async function pickQueryImage() {
  if (state.scanning) return null;
  try {
    const res = await apiFetch("/api/dialog/image", { method: "POST" });
    if (res?.path) {
      setQueryImage(res.path, res);
      return res.path;
    }
  } catch (err) {
    showToast(`Could not open image picker: ${err.message}`, "error");
  }
  return null;
}

async function validateAndSetQueryImage(rawPath, silentSuccess = false) {
  const cleaned = String(rawPath || "").trim().replace(/^["']+|["']+$/g, "").trim();
  if (!cleaned) {
    showToast("Please enter or choose a reference image path.", "warning");
    return false;
  }
  try {
    const res = await apiFetch("/api/images/validate", {
      method: "POST",
      body: { path: cleaned },
    });
    if (res && res.valid === false) {
      showToast(res.error || res.detail || `Invalid image path: ${cleaned}`, "error");
      return false;
    }
    const finalPath = res?.path || cleaned;
    setQueryImage(finalPath, res);
    if (!silentSuccess) {
      showToast(`Reference image set: ${getFileBasename(finalPath)}`, "success");
    }
    return true;
  } catch (err) {
    showToast(`Invalid image: ${err.message}`, "error");
    return false;
  }
}

async function findSimilarToImage(path) {
  if (!path) return;
  const ok = await validateAndSetQueryImage(path, true);
  if (!ok) return;
  updateModeUI("reverse");
  if (state.folders.length > 0 && !state.scanning) {
    await startScan();
  } else if (!state.folders.length) {
    if (el.workspace?.classList.contains("sidebar-collapsed")) {
      applySidebarCollapsed(false, false);
    }
    showToast("Reference image set. Add a folder to search for similar images.", "info");
  }
}

function setScanningUI(isScanning) {
  state.scanning = isScanning;
  el.btnStartScan.classList.toggle("hidden", isScanning);
  el.btnCancelScan.classList.toggle("hidden", !isScanning);
  el.btnAddFolder.disabled = isScanning;
  if (el.btnPickQueryImage) el.btnPickQueryImage.disabled = isScanning;
  if (el.inputQueryImagePath) el.inputQueryImagePath.disabled = isScanning;
  if (el.inputKeywordQuery) el.inputKeywordQuery.disabled = isScanning;
  el.keywordSensitivityControl?.querySelectorAll("[data-sensitivity]").forEach((btn) => {
    btn.disabled = isScanning;
  });
  el.keywordQuickChips?.querySelectorAll(".keyword-chip").forEach((btn) => {
    btn.disabled = isScanning;
  });
  el.resultsList?.querySelectorAll(".keyword-inline-input, .keyword-inline-btn").forEach((node) => {
    node.disabled = isScanning;
  });
  if (el.btnTogglePasteFolder) el.btnTogglePasteFolder.disabled = isScanning;
  if (el.btnRecentFolders) el.btnRecentFolders.disabled = isScanning;
  if (el.btnOpenImportCheck) el.btnOpenImportCheck.disabled = isScanning;
  if (el.btnSubmitPasteFolder) el.btnSubmitPasteFolder.disabled = isScanning;
  if (el.inputPasteFolder) el.inputPasteFolder.disabled = isScanning;
  if (isScanning) closeRecentFoldersPopover();
}

// ============================================================================
// Recent Folders Popover
// ============================================================================
function normalizeRecentFolders(list) {
  if (!Array.isArray(list)) return [];
  const seen = new Set();
  const out = [];
  for (const item of list) {
    const trimmed = typeof item === "string" ? item.trim() : "";
    if (!trimmed) continue;
    const key = trimmed.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(trimmed);
    if (out.length >= 10) break;
  }
  return out;
}

function applyRecentFolders(list) {
  state.recentFolders = normalizeRecentFolders(list);
  renderRecentFoldersPopover();
}

function recordRecentFolders(folders) {
  if (!Array.isArray(folders) || !folders.length) return;
  applyRecentFolders([...folders, ...state.recentFolders]);
}

function renderRecentFoldersPopover() {
  if (!el.recentFoldersList) return;
  const items = state.recentFolders;
  if (el.btnClearRecentFolders) {
    el.btnClearRecentFolders.disabled = items.length === 0;
  }
  if (!items.length) {
    el.recentFoldersList.innerHTML = `<div class="recent-folders-empty">No recent folders yet.</div>`;
    return;
  }
  el.recentFoldersList.innerHTML = "";
  items.forEach((folderPath, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "recent-folder-item";
    btn.setAttribute("role", "menuitem");
    btn.dataset.recentFolderIdx = String(idx);
    btn.title = folderPath;

    const parts = folderPath.split(/[/\\]/).filter(Boolean);
    const shortName = parts.length ? parts[parts.length - 1] : folderPath;

    const nameEl = document.createElement("span");
    nameEl.className = "recent-folder-name";
    nameEl.textContent = shortName;

    const pathEl = document.createElement("span");
    pathEl.className = "recent-folder-path";
    pathEl.textContent = folderPath;

    btn.appendChild(nameEl);
    btn.appendChild(pathEl);
    el.recentFoldersList.appendChild(btn);
  });
}

function openRecentFoldersPopover() {
  if (!el.recentFoldersPopover || !el.btnRecentFolders || state.scanning) return;
  renderRecentFoldersPopover();
  el.recentFoldersPopover.classList.remove("hidden");
  el.btnRecentFolders.classList.add("active");
  el.btnRecentFolders.setAttribute("aria-expanded", "true");
}

function closeRecentFoldersPopover() {
  if (!el.recentFoldersPopover || !el.btnRecentFolders) return;
  el.recentFoldersPopover.classList.add("hidden");
  el.btnRecentFolders.classList.remove("active");
  el.btnRecentFolders.setAttribute("aria-expanded", "false");
}

function toggleRecentFoldersPopover() {
  if (!el.recentFoldersPopover) return;
  if (el.recentFoldersPopover.classList.contains("hidden")) {
    openRecentFoldersPopover();
  } else {
    closeRecentFoldersPopover();
  }
}

function addFolderFromRecent(folderPath) {
  const path = String(folderPath || "").trim();
  if (!path || state.scanning) return;
  closeRecentFoldersPopover();
  if (!state.folders.includes(path)) {
    state.folders.push(path);
    renderFolders();
    el.sessionBanner?.classList.add("hidden");
    const label = path.split(/[/\\]/).filter(Boolean).pop() || path;
    showToast(`Added "${label}" to scan folders.`, "success");
  } else {
    showToast("Folder is already in scan list.", "info");
  }
}

async function clearRecentFolders() {
  if (!state.recentFolders.length) return;
  applyRecentFolders([]);
  await saveSettingsPatch({ recent_folders: [] });
  showToast("Cleared recent folders history.", "info");
}

// ============================================================================
// 1-Click Import-Check Wizard Modal
// ============================================================================
function openImportCheckModal() {
  if (!el.importCheckModal || state.scanning) return;
  closeRecentFoldersPopover();
  const exactRadio = document.getElementById("import-check-mode-exact");
  if (exactRadio && !document.querySelector('input[name="import-check-mode"]:checked')) {
    exactRadio.checked = true;
  }
  el.importCheckModal.classList.remove("hidden");
  el.inputImportNewFolder?.focus();
}

function closeImportCheckModal() {
  if (!el.importCheckModal) return;
  el.importCheckModal.classList.add("hidden");
}

function getImportCheckMode() {
  const checked = document.querySelector('input[name="import-check-mode"]:checked');
  return checked?.value === "similar" ? "similar" : "exact";
}

async function browseImportCheckFolder(inputEl) {
  if (!inputEl) return;
  try {
    const res = await apiFetch("/api/dialog/folder", { method: "POST" });
    if (res?.path) {
      inputEl.value = res.path;
      inputEl.focus();
    }
  } catch (err) {
    showToast(`Could not open folder picker: ${err.message}`, "error");
  }
}

async function startImportCheck() {
  if (state.scanning) return;
  const cleanPath = (val) => String(val || "").trim().replace(/^["']+|["']+$/g, "").trim();
  const newFolder = cleanPath(el.inputImportNewFolder?.value);
  const archiveFolder = cleanPath(el.inputImportArchiveFolder?.value);

  if (!newFolder) {
    showToast("Please select a New Import Folder.", "warning");
    el.inputImportNewFolder?.focus();
    return;
  }
  if (!archiveFolder) {
    showToast("Please select a Protected Master Archive folder.", "warning");
    el.inputImportArchiveFolder?.focus();
    return;
  }
  if (newFolder.toLowerCase() === archiveFolder.toLowerCase()) {
    showToast("New Import Folder and Master Archive must be different folders.", "warning");
    el.inputImportArchiveFolder?.focus();
    return;
  }

  try {
    if (el.btnImportCheckStart) el.btnImportCheckStart.disabled = true;
    const res = await apiFetch("/api/folders/validate", {
      method: "POST",
      body: { paths: [newFolder, archiveFolder] },
    });
    const valid = Array.isArray(res?.valid) ? res.valid : [];
    const invalid = Array.isArray(res?.invalid) ? res.invalid : [];

    if (invalid.length > 0 || valid.length < 2) {
      const bad = invalid[0] || (valid.length < 1 ? newFolder : archiveFolder);
      showToast(`Invalid folder path: ${bad}`, "error");
      if (bad === newFolder) {
        el.inputImportNewFolder?.focus();
      } else {
        el.inputImportArchiveFolder?.focus();
      }
      return;
    }

    const validNew = valid[0];
    const validArchive = valid[1];
    const selectedMode = getImportCheckMode();

    state.folders = [validNew, validArchive];
    state.protectedFolders.clear();
    state.protectedFolders.add(validArchive);
    renderFolders();
    updateModeUI(selectedMode);
    closeImportCheckModal();
    showToast("Import Check started — Master Archive is 🔒 Protected", "success");
    await startScan();
  } catch (err) {
    showToast(`Folder validation failed: ${err.message}`, "error");
  } finally {
    if (el.btnImportCheckStart) el.btnImportCheckStart.disabled = false;
  }
}

function togglePasteFolderBox(forceOpen = null) {
  if (!el.pasteFolderBox || !el.btnTogglePasteFolder) return;
  const shouldOpen = forceOpen !== null ? Boolean(forceOpen) : el.pasteFolderBox.classList.contains("hidden");
  el.pasteFolderBox.classList.toggle("hidden", !shouldOpen);
  el.btnTogglePasteFolder.classList.toggle("active", shouldOpen);
  el.btnTogglePasteFolder.setAttribute("aria-expanded", String(shouldOpen));
  if (shouldOpen) {
    el.inputPasteFolder?.focus();
  }
}

async function submitPastedFolders() {
  if (!el.inputPasteFolder || state.scanning) return;
  const rawText = el.inputPasteFolder.value || "";
  const lines = [
    ...new Set(
      rawText
        .split(/\r?\n/)
        .map((line) => line.trim().replace(/^["']+|["']+$/g, "").trim())
        .filter(Boolean)
    ),
  ];
  if (!lines.length) {
    el.inputPasteFolder.focus();
    return;
  }

  try {
    if (el.btnSubmitPasteFolder) el.btnSubmitPasteFolder.disabled = true;
    const res = await apiFetch("/api/folders/validate", {
      method: "POST",
      body: { paths: lines },
    });
    const valid = Array.isArray(res?.valid) ? res.valid : [];
    const invalid = Array.isArray(res?.invalid) ? res.invalid : [];

    let addedCount = 0;
    for (const folder of valid) {
      if (folder && !state.folders.includes(folder)) {
        state.folders.push(folder);
        addedCount++;
      }
    }
    if (addedCount > 0) {
      renderFolders();
      el.sessionBanner?.classList.add("hidden");
    }

    if (invalid.length === 0) {
      el.inputPasteFolder.value = "";
      togglePasteFolderBox(false);
      if (addedCount > 0) {
        showToast(`Added ${addedCount} folder${addedCount === 1 ? "" : "s"}.`, "success");
      } else {
        showToast("Folder(s) already in scan list.", "info");
      }
    } else {
      el.inputPasteFolder.value = invalid.join("\n");
      el.inputPasteFolder.focus();
      if (addedCount > 0) {
        showToast(
          `Added ${addedCount} folder(s) · ${invalid.length} invalid path(s): ${invalid[0]}`,
          "warning"
        );
      } else {
        showToast(
          `Invalid folder path: ${invalid[0]}${invalid.length > 1 ? ` (+${invalid.length - 1} more)` : ""}`,
          "error"
        );
      }
    }
  } catch (err) {
    showToast(`Folder validation failed: ${err.message}`, "error");
  } finally {
    if (el.btnSubmitPasteFolder && !state.scanning) {
      el.btnSubmitPasteFolder.disabled = false;
    }
  }
}

function updateProgressUI(statusText, progress, etaSec = null) {
  if (typeof statusText === "string" && statusText.length) {
    el.scanStatusText.textContent = statusText;
  }
  if (typeof progress === "number" && !Number.isNaN(progress)) {
    const pct = Math.max(0, Math.min(100, Math.round(progress * 100)));
    const etaStr = pct < 100 ? formatEta(etaSec) : "";
    el.scanProgressPct.textContent = etaStr ? `${pct}% · ${etaStr}` : `${pct}%`;
    el.scanProgressFill.style.width = `${pct}%`;
  }
}

async function startScan() {
  if (!state.folders.length) {
    showToast("Please add at least one folder to scan.", "warning");
    return;
  }
  if (state.mode === "reverse") {
    if (!state.queryImagePath) {
      const typedPath = (el.inputQueryImagePath?.value || "").trim();
      if (typedPath) {
        const ok = await validateAndSetQueryImage(typedPath, true);
        if (!ok) return;
      } else {
        showToast("Please choose a reference image first.", "warning");
        el.inputQueryImagePath?.focus();
        return;
      }
    }
  }
  if (state.mode === "keywords") {
    const typedKeywords = (el.inputKeywordQuery?.value || "").trim();
    if (typedKeywords) {
      state.keywordQuery = typedKeywords;
    } else if (!state.keywordQuery.trim()) {
      showToast("Please enter one or more keywords to search.", "warning");
      el.inputKeywordQuery?.focus();
      return;
    }
    const parsedKw = parseCompoundKeywordQuery(state.keywordQuery);
    renderKeywordParsedChips(state.keywordQuery);
    if (parsedKw.positive.length === 0 && parsedKw.negative.length > 0) {
      showToast("Add at least one positive term to search.", "warning");
      el.inputKeywordQuery?.focus();
      return;
    }
  }
  const rawHighlightCount = Number(el.inputHighlightCount?.value ?? state.highlightCount);
  const highlightCount = Number.isFinite(rawHighlightCount)
    ? Math.max(1, Math.min(200, Math.round(rawHighlightCount)))
    : 25;
  const rawHighlightDiv = Number(el.inputHighlightDiversity?.value ?? state.highlightDiversity);
  const highlightDiversity = Number.isFinite(rawHighlightDiv)
    ? Math.max(0, Math.min(1, rawHighlightDiv))
    : 0.5;
  const highlightExcludeBlinks = Boolean(
    el.chkHighlightExcludeBlinks ? el.chkHighlightExcludeBlinks.checked : state.highlightExcludeBlinks
  );
  const highlightExcludeBlurry = Boolean(
    el.chkHighlightExcludeBlurry ? el.chkHighlightExcludeBlurry.checked : state.highlightExcludeBlurry
  );
  const highlightExcludeDocuments = Boolean(
    el.chkHighlightExcludeDocuments ? el.chkHighlightExcludeDocuments.checked : (state.highlightExcludeDocuments ?? true)
  );
  persistExcludePatternsIfChanged();
  try {
    setScanningUI(true);
    updateProgressUI("Starting scan...", 0);
    await apiFetch("/api/scan/start", {
      method: "POST",
      body: {
        folders: state.folders,
        protected_folders: [...state.protectedFolders],
        mode: state.mode,
        query_image_path: state.mode === "reverse" ? state.queryImagePath : null,
        query_text: state.mode === "keywords" ? state.keywordQuery : null,
        keyword_sensitivity: state.mode === "keywords" ? state.keywordSensitivity : "balanced",
        highlight_count: highlightCount,
        highlight_diversity: highlightDiversity,
        highlight_exclude_blinks: highlightExcludeBlinks,
        highlight_exclude_blurry: highlightExcludeBlurry,
        highlight_exclude_documents: highlightExcludeDocuments,
        exact_algo: el.selectExactAlgo.value,
        similar_algo: el.selectSimilarAlgo.value,
        ai_model: state.activeAiModel || null,
        compute_device: state.computeDevice,
        threshold:
          state.mode === "videos"
            ? Number(el.inputVideoThreshold.value)
            : state.mode === "audio"
              ? Number(el.inputAudioThreshold?.value ?? 8)
              : Number(el.inputThreshold.value),
        burst_mode: Boolean(el.inputBurstMode?.checked),
        ignore_companion_pairs: Boolean(state.ignoreCompanionPairs),
        protect_derivative_copies: Boolean(state.protectDerivativeCopies),
        file_types: el.inputFileTypes.value.trim() || null,
        min_size: el.inputMinSize.value.trim() || null,
        max_size: el.inputMaxSize.value.trim() || null,
        min_date: el.inputMinDate.value || null,
        exclude_patterns: el.inputExcludePatterns.value.trim() || null,
      },
    });
    recordRecentFolders(state.folders);
    el.sessionBanner.classList.add("hidden");
  } catch (err) {
    setScanningUI(false);
    showToast(`Failed to start scan: ${err.message}`, "error");
  }
}

async function cancelScan() {
  try {
    el.btnCancelScan.disabled = true;
    await apiFetch("/api/scan/cancel", { method: "POST" });
    updateProgressUI("Cancelling scan...", null);
  } catch (err) {
    showToast(`Cancel failed: ${err.message}`, "error");
  } finally {
    el.btnCancelScan.disabled = false;
  }
}

async function handleExternalReverseImage(rawPath) {
  const cleaned = String(rawPath || "").trim();
  if (!cleaned) return;
  setQueryImage(cleaned);
  updateModeUI("reverse");
  if (el.workspace?.classList.contains("sidebar-collapsed")) {
    applySidebarCollapsed(false, true);
  }
  el.sessionBanner?.classList.add("hidden");
  if (state.folders.length > 0 && !state.scanning) {
    showToast(`Loaded reference image "${getFileBasename(cleaned)}" — starting Reverse Search.`, "info");
    await startScan();
  } else {
    showToast("Loaded reference image — add folder(s) and click Scan", "info");
  }
}

// ============================================================================
// SSE Stream & Status Hydration
// ============================================================================
let eventSource = null;
let sseReconnectTimer = null;
let sseReconnectDelayMs = 1500;
let sseLifecycleBound = false;
let _mobileUploadRefreshTimer = null;

function _normDesktopPathKey(p) {
  return String(p || "").replace(/\//g, "\\").toLowerCase();
}

function _resolveMobileSyncPaths(rawPath) {
  const clean = String(rawPath || "").trim();
  if (!clean) {
    return { matchedPaths: [], libPath: "", sessPath: "", hasSessMatch: false };
  }
  const needle = _normDesktopPathKey(clean);
  const matched = new Set([clean]);
  let libPath = "";
  let sessPath = "";
  let hasSessMatch = false;

  const hasLib = typeof libraryView !== "undefined" && libraryView;
  if (hasLib) {
    if (Array.isArray(libraryView.items)) {
      for (const it of libraryView.items) {
        const ip = String(it?.path || "");
        if (ip && _normDesktopPathKey(ip) === needle) {
          matched.add(ip);
          if (!libPath) libPath = ip;
        }
      }
    }
    for (const wp of libraryView.winnerPaths || []) {
      if (wp && _normDesktopPathKey(wp) === needle) matched.add(wp);
    }
    for (const lp of libraryView.loserPaths || []) {
      if (lp && _normDesktopPathKey(lp) === needle) matched.add(lp);
    }
  }

  for (const wp of state.surveyWinners || []) {
    if (wp && _normDesktopPathKey(wp) === needle) matched.add(wp);
  }
  for (const lp of state.surveyLosers || []) {
    if (lp && _normDesktopPathKey(lp) === needle) matched.add(lp);
  }

  for (const dupSet of state.sets || []) {
    for (const m of dupSet?.metas || []) {
      const mp = String(m?.path || "");
      if (mp && _normDesktopPathKey(mp) === needle) {
        matched.add(mp);
        hasSessMatch = true;
        if (!sessPath) sessPath = mp;
      }
    }
  }

  return {
    matchedPaths: [...matched],
    libPath: libPath || clean,
    sessPath: sessPath || clean,
    hasSessMatch,
  };
}

function _handleMobileActivityEvent(msg) {
  if (!msg || typeof msg !== "object") return;
  const hasLib = typeof libraryView !== "undefined" && libraryView;

  if (msg.action === "mark") {
    const rawPath = String(msg.path || "").trim();
    if (!rawPath) return;
    if (!state.surveyWinners) state.surveyWinners = new Set();
    if (!state.surveyLosers) state.surveyLosers = new Set();

    const rawMark = String(msg.mark || "").trim().toLowerCase();
    const normMark =
      rawMark === "winner"
        ? "winner"
        : rawMark === "loser" || rawMark === "reject"
          ? "loser"
          : "";

    const { matchedPaths, libPath, sessPath, hasSessMatch } = _resolveMobileSyncPaths(rawPath);
    for (const p of matchedPaths) {
      state.surveyWinners.delete(p);
      state.surveyLosers.delete(p);
      if (hasLib) {
        libraryView.winnerPaths?.delete(p);
        libraryView.loserPaths?.delete(p);
      }
    }

    if (normMark === "winner") {
      state.surveyWinners.add(sessPath);
      if (libPath !== sessPath) state.surveyWinners.add(libPath);
      state.selectedPaths.delete(sessPath);
      if (hasLib) {
        libraryView.winnerPaths?.add(libPath);
        libraryView.selectedPaths?.delete(libPath);
      }
    } else if (normMark === "loser") {
      state.surveyLosers.add(sessPath);
      if (libPath !== sessPath) state.surveyLosers.add(libPath);
      if (hasLib) {
        libraryView.loserPaths?.add(libPath);
      }
    }

    try {
      const payload = _collectSurveyOutcomes();
      if (payload.winners.length === 0 && payload.losers.length === 0) {
        localStorage.removeItem(SURVEY_OUTCOMES_STORAGE_KEY);
      } else {
        localStorage.setItem(SURVEY_OUTCOMES_STORAGE_KEY, JSON.stringify(payload));
      }
    } catch {
      // Ignore storage quota errors
    }

    if (hasLib) {
      const needle = _normDesktopPathKey(rawPath);
      if (Array.isArray(libraryView.items)) {
        for (const it of libraryView.items) {
          if (it && _normDesktopPathKey(it.path) === needle) {
            it.survey_mark = normMark;
          }
        }
      }
      for (const p of matchedPaths) {
        libraryView.patchCardInPlace?.(p);
      }
      libraryView.renderStatusBar?.();
      libraryView.renderFacets?.();
    }

    if (state.workspace === "session" && state.sets.length > 0 && hasSessMatch) {
      renderResults();
      updateSelectionUI();
    }
  } else if (msg.action === "rate") {
    const rawPath = String(msg.path || "").trim();
    if (!rawPath) return;
    const patch = {};
    if (msg.has_rating || (msg.rating !== undefined && msg.rating !== null)) {
      const rVal = Number(msg.rating);
      patch.rating = rVal;
      patch.xmp_rating = rVal;
    }
    if (msg.has_label || typeof msg.label === "string") {
      const lVal = String(msg.label || "");
      patch.label = lVal;
      patch.xmp_label = lVal;
    }
    if (!("rating" in patch) && !("label" in patch)) return;

    const { matchedPaths, hasSessMatch } = _resolveMobileSyncPaths(rawPath);
    const needle = _normDesktopPathKey(rawPath);

    for (const p of matchedPaths) {
      inspector?.exifCache?.delete(p);
    }

    if (hasSessMatch) {
      for (const dupSet of state.sets || []) {
        for (const m of dupSet?.metas || []) {
          if (m && _normDesktopPathKey(m.path) === needle) {
            if ("rating" in patch) m.xmp_rating = patch.rating;
            if ("label" in patch) m.xmp_label = patch.label;
          }
        }
      }
      if (state.workspace === "session") {
        renderResults();
      }
    }

    if (hasLib) {
      libraryView.invalidateExifCache?.(matchedPaths);
      if (Array.isArray(libraryView.items)) {
        for (const it of libraryView.items) {
          if (it && _normDesktopPathKey(it.path) === needle) {
            if ("rating" in patch) it.xmp_rating = patch.rating;
            if ("label" in patch) it.xmp_label = patch.label;
          }
        }
      }
      const patched = libraryView.applyXmpPatch?.(matchedPaths, patch);
      if (!patched) {
        for (const p of matchedPaths) {
          libraryView.patchCardInPlace?.(p);
        }
      }
      if (state.workspace === "library") {
        libraryView.loadFacets?.();
      } else {
        libraryView.markDirty?.(matchedPaths);
      }
    }
  } else if (msg.action === "upload") {
    showToast(`📱 Mobile upload: ${msg.filename || "file"}`, "info");
    if (msg.library_indexed && hasLib) {
      if (state.workspace !== "library") {
        libraryView.markDirty?.(msg.path ? [msg.path] : null);
      }
      if (_mobileUploadRefreshTimer) clearTimeout(_mobileUploadRefreshTimer);
      _mobileUploadRefreshTimer = setTimeout(() => {
        _mobileUploadRefreshTimer = null;
        if (typeof libraryView !== "undefined" && libraryView) {
          libraryView.queryItems?.();
          libraryView.loadFacets?.();
        }
      }, 600);
    }
  }
}

function scheduleSSEReconnect() {
  if (sseReconnectTimer !== null) return;
  const delay = sseReconnectDelayMs;
  sseReconnectDelayMs = Math.min(15000, Math.round(sseReconnectDelayMs * 1.8));
  sseReconnectTimer = window.setTimeout(() => {
    sseReconnectTimer = null;
    if (!eventSource || eventSource.readyState === EventSource.CLOSED) {
      connectSSE();
    }
  }, delay);
}

function bindSSELifecycleListeners() {
  if (sseLifecycleBound) return;
  sseLifecycleBound = true;
  const recover = () => {
    if (document.visibilityState === "hidden") return;
    if (!eventSource || eventSource.readyState === EventSource.CLOSED) {
      sseReconnectDelayMs = 1500;
      connectSSE();
      fetchStatus();
    }
  };
  document.addEventListener("visibilitychange", recover);
  window.addEventListener("online", recover);
}

function connectSSE() {
  bindSSELifecycleListeners();
  if (sseReconnectTimer !== null) {
    window.clearTimeout(sseReconnectTimer);
    sseReconnectTimer = null;
  }
  if (eventSource) eventSource.close();
  eventSource = new EventSource("/api/scan/events");
  eventSource.addEventListener("open", () => {
    sseReconnectDelayMs = 1500;
  });

  eventSource.onmessage = async (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "status") {
        updateProgressUI(msg.status || msg.message || "", null);
      } else if (msg.type === "progress") {
        updateProgressUI(null, Number(msg.progress ?? msg.value ?? 0), msg.eta_sec ?? null);
      } else if (msg.type === "complete") {
        setScanningUI(false);
        updateProgressUI("Scan complete", 1, null);
        prefetchedThumbs.clear();
        state.selectedPaths.clear();
        state.lastSelectedPath = null;
        state.selectedEmptyFolders.clear();
        state.quickFilter = "all";
        state.resultFilter = "all";
        state.personFilter = null;
        state.gearFilter = null;
        await Promise.all([fetchStatus(), fetchResults(true)]);
        if (state.mode === "reverse") {
          const matchCount = getReverseMatchItems(state.sets).length;
          showToast(
            `Found ${matchCount} similar image${matchCount === 1 ? "" : "s"}.`,
            "success"
          );
        } else if (state.mode === "keywords") {
          const matchCount = getKeywordMatchItems(state.sets).length;
          const q = state.keywordSearchInfo?.query || state.keywordQuery || "";
          showToast(
            `Found ${matchCount} matching photo${matchCount === 1 ? "" : "s"}${q ? ` for "${q}"` : ""}.`,
            "success"
          );
        } else if (state.mode === "highlights") {
          const matchCount = getHighlightItems(state.sets).length;
          showToast(
            `Picked ${matchCount} highlight photo${matchCount === 1 ? "" : "s"}.`,
            "success"
          );
        } else if (state.mode === "all_photos") {
          const totalPhotos = getHighlightItems(state.sets).length;
          showToast(
            `Loaded ${totalPhotos} photo${totalPhotos === 1 ? "" : "s"}.`,
            "success"
          );
        } else {
          showToast(
            state.mode === "empty"
              ? `Found ${state.emptyFolders.length} empty folders.`
              : `Found ${state.totalSets} duplicate sets (${formatBytes(state.totalWastedSpace)} reclaimable).`,
            "success"
          );
        }
      } else if (msg.type === "cancelled") {
        setScanningUI(false);
        updateProgressUI("Scan cancelled", 0, null);
        showToast("Scan cancelled.", "warning");
      } else if (msg.type === "error") {
        setScanningUI(false);
        updateProgressUI(msg.message || "Scan error", 0, null);
        showToast(msg.message || "Scan encountered an error.", "error");
      } else if (msg.type === "external_folders") {
        const incoming = Array.isArray(msg.folders)
          ? msg.folders.map((f) => String(f || "").trim()).filter(Boolean)
          : [];
        if (incoming.length > 0) {
          const added = [];
          for (const folder of incoming) {
            if (!state.folders.includes(folder)) {
              state.folders.push(folder);
              added.push(folder);
            }
          }
          renderFolders();
          if (el.workspace?.classList.contains("sidebar-collapsed")) {
            applySidebarCollapsed(false, true);
          }
          el.sessionBanner?.classList.add("hidden");
          if (added.length === 1) {
            showToast(`Added folder: ${added[0]}`, "success");
          } else if (added.length > 1) {
            showToast(`Added folder: ${added[0]} (+${added.length - 1} more)`, "success");
          } else {
            showToast(`Added folder: ${incoming[0]} (already in scan list)`, "info");
          }
        }
      } else if (msg.type === "external_reverse_image") {
        if (typeof msg.path === "string" && msg.path.trim()) {
          await handleExternalReverseImage(msg.path);
        }
      } else if (msg.type === "action_progress") {
        showActionProgress(msg.action, msg.done, msg.total, msg.pct, msg.file);
      } else if (msg.type === "action_complete") {
        hideActionProgress();
      } else if (msg.type === "mobile_activity") {
        _handleMobileActivityEvent(msg);
      }
    } catch {
      // Ignore malformed heartbeat frames
    }
  };

  eventSource.addEventListener("error", () => {
    if (eventSource && eventSource.readyState === EventSource.CLOSED) {
      scheduleSSEReconnect();
    }
  });
}

async function fetchStatus(syncMode = false) {
  try {
    const st = await apiFetch("/api/scan/status");
    setScanningUI(Boolean(st.scanning));
    updateProgressUI(st.status || "Ready", Number(st.progress || 0), st.scanning ? (st.eta_sec ?? null) : null);
    applyHistoryState(st);
    if (st.mode && (syncMode || st.scanning)) updateModeUI(st.mode);
  } catch {
    // Ignore transient startup failure
  }
}

// ============================================================================
// Results Fetching & 60-FPS Virtualized Rendering
// ============================================================================
async function fetchResults(resetScroll = false) {
  try {
    const params = new URLSearchParams({
      q: state.query,
      sort: state.sort,
      all: "true",
    });
    const data = await apiFetch(`/api/results?${params.toString()}`);

    state.mode = data.mode || state.mode;
    if (data.query_image && typeof data.query_image === "object" && data.query_image.path) {
      setQueryImage(data.query_image.path, data.query_image);
    } else if (typeof data.query_image_path === "string" && data.query_image_path) {
      setQueryImage(data.query_image_path);
    }
    if (data.keyword_search && typeof data.keyword_search === "object") {
      state.keywordSearchInfo = data.keyword_search;
      if (typeof data.keyword_search.query === "string" && data.keyword_search.query.trim()) {
        state.keywordQuery = data.keyword_search.query.trim();
        if (el.inputKeywordQuery && document.activeElement !== el.inputKeywordQuery) {
          el.inputKeywordQuery.value = state.keywordQuery;
        }
      }
      if (typeof data.keyword_search.sensitivity === "string" && data.keyword_search.sensitivity) {
        setKeywordSensitivity(data.keyword_search.sensitivity);
      }
      renderKeywordParsedChips(state.keywordQuery, state.keywordSearchInfo);
    } else if (state.mode !== "keywords") {
      state.keywordSearchInfo = null;
    }
    state.totalSets = data.total_sets ?? (data.sets ? data.sets.length : 0);
    state.totalWastedSpace = data.total_wasted_space || 0;
    state.dashboardStats = data.dashboard_stats || {
      space_by_folder: {},
      space_by_type: {},
      cloned_folders: [],
      health_issues: [],
    };
    state.sets = data.sets || [];
    state.emptyFolders = data.empty_folders || [];

    if (
      (state.mode === "reverse" && resetScroll && state.sets.length > 0) ||
      (state.mode === "keywords" && resetScroll) ||
      (state.mode === "highlights" && resetScroll) ||
      (state.mode === "all_photos" && resetScroll)
    ) {
      applyViewMode("grid", false);
    } else if (resetScroll && state.mode !== "reverse" && state.mode !== "keywords" && state.mode !== "highlights" && state.mode !== "all_photos") {
      applyViewMode("list", false);
    }

    // Ensure no protected path ever remains in selectedPaths
    for (const dupSet of state.sets) {
      for (const meta of dupSet.metas || []) {
        if (meta.is_protected) {
          state.selectedPaths.delete(meta.path);
        }
      }
    }

    // Revalidate active A/B compare state against refreshed sets
    if (state.compareSetId !== null) {
      const activeSet = state.sets.find((s) => String(s.id) === String(state.compareSetId));
      if (!activeSet || !activeSet.metas?.length) {
        state.compareSetId = null;
        state.compareAPath = null;
        state.compareBPath = null;
        inspector.clear();
      } else {
        const hasA = activeSet.metas.some((m) => m.path === state.compareAPath);
        const hasB = activeSet.metas.some((m) => m.path === state.compareBPath);
        if (!hasA || !hasB) {
          const bestMeta = activeSet.metas.find((m) => m.is_best) || activeSet.metas[activeSet.best_index] || activeSet.metas[0];
          state.compareAPath = hasA ? state.compareAPath : bestMeta.path;
          state.compareBPath = hasB
            ? state.compareBPath
            : activeSet.metas.find((m) => m.path !== state.compareAPath)?.path || state.compareAPath;
        }
        if (state.focusedPath && !activeSet.metas.some((m) => m.path === state.focusedPath)) {
          state.focusedPath = state.compareAPath;
        }
        renderActiveCompareInspector(true);
      }
    }

    el.badgeResults.textContent = String(getResultsBadgeCount());
    if (resetScroll) {
      state.sessionGridPage = 0;
      el.resultsList.scrollTop = 0;
    }
    renderResults();
    updateSelectionUI();
    if (state.activeTab === "dashboard") {
      refreshDashboardView();
    }
  } catch (err) {
    showToast(`Failed to load results: ${err.message}`, "error");
  }
}

function getResultsBadgeCount() {
  if (state.mode === "empty") {
    return state.emptyFolders.length;
  }
  if (state.mode === "all_photos" || state.mode === "highlights") {
    return getHighlightItems(state.sets).length;
  }
  if (state.mode === "keywords") {
    return getKeywordMatchItems(state.sets).length;
  }
  if (state.mode === "reverse") {
    return getReverseMatchItems(state.sets).length;
  }
  return state.totalSets;
}

function setHasBlink(dupSet) {
  return (dupSet?.metas || []).some((m) => Boolean(m?.is_blink));
}

function setHasBlurry(dupSet) {
  return (dupSet?.metas || []).some((m) => Boolean(m?.is_blurry));
}

function hasCatalogSignal(m) {
  return (
    (typeof m?.lr_rating === "number" && m.lr_rating > 0) ||
    m?.lr_pick === 1 ||
    m?.lr_edited === true ||
    m?.lr_published === true ||
    m?.is_published === true ||
    m?.is_stack_leader === true ||
    m?.lr_stack_leader === true ||
    (typeof m?.lr_collections === "number" && m.lr_collections > 0) ||
    m?.lr_virtual_copy === true ||
    m?.catalog_rejected === true
  );
}

function setHasCatalogMeta(dupSet) {
  return (dupSet?.metas || []).some(hasCatalogSignal);
}

function setHasSmile(dupSet) {
  return (dupSet?.metas || []).some((m) => m.any_smiling === true);
}

function isSearchBrowseMode() {
  return (
    state.mode === "highlights" ||
    state.mode === "keywords" ||
    state.mode === "reverse" ||
    state.mode === "all_photos"
  );
}

function applyMetaOrSetFilter(sets, searchMode, pred) {
  if (searchMode) {
    return sets
      .map((dupSet) => {
        const filteredMetas = (dupSet.metas || []).filter(pred);
        return filteredMetas.length ? { ...dupSet, metas: filteredMetas } : null;
      })
      .filter(Boolean);
  }
  return sets.filter((dupSet) => (dupSet.metas || []).some(pred));
}

function getVisibleSets() {
  let sets = state.sets;
  const searchMode = isSearchBrowseMode();
  if (state.quickFilter === "selected") {
    sets = sets.filter((dupSet) => (dupSet.metas || []).some((m) => state.selectedPaths.has(m.path)));
  } else if (state.quickFilter === "bursts") {
    sets = sets.filter((dupSet) => Boolean(dupSet.is_burst));
  }
  const isCatalogMeta = (m) =>
    Boolean(
      (typeof m?.lr_rating === "number" && m.lr_rating > 0) ||
        (typeof m?.lr_pick === "number" && m.lr_pick !== 0) ||
        m?.lr_edited ||
        m?.is_published ||
        m?.lr_published ||
        m?.is_stack_leader ||
        m?.lr_stack_leader ||
        m?.catalog_rejected
    );
  if (state.resultFilter === "blinks") {
    sets = applyMetaOrSetFilter(
      sets,
      searchMode,
      (m) => m.is_blink === true || (searchMode && m.any_eyes_closed === true)
    );
  } else if (state.resultFilter === "blurry") {
    sets = applyMetaOrSetFilter(sets, searchMode, (m) => m.is_blurry === true);
  } else if (state.resultFilter === "smiling") {
    sets = applyMetaOrSetFilter(sets, searchMode, (m) => m.any_smiling === true);
  } else if (state.resultFilter === "eye_contact") {
    sets = applyMetaOrSetFilter(sets, searchMode, (m) => m.any_looking_at_camera === true);
  } else if (state.resultFilter === "talking") {
    sets = applyMetaOrSetFilter(sets, searchMode, (m) => m.any_mouth_open === true);
  } else if (state.resultFilter === "exposure") {
    sets = applyMetaOrSetFilter(sets, searchMode, isExposureIssueMeta);
  } else if (state.resultFilter === "tilted") {
    sets = applyMetaOrSetFilter(sets, searchMode, (m) => m.is_tilted_horizon === true);
  } else if (state.resultFilter === "clutter") {
    sets = applyMetaOrSetFilter(sets, searchMode, hasClutterMeta);
  } else if (state.resultFilter === "catalog") {
    sets = applyMetaOrSetFilter(sets, searchMode, isCatalogMeta);
  }
  if (state.personFilter && state.personFilter.person_id) {
    const targetPid = String(state.personFilter.person_id);
    const matchesPerson = (m) =>
      Array.isArray(m?.people) && m.people.some((p) => String(p?.person_id) === targetPid);
    sets = applyMetaOrSetFilter(sets, searchMode, matchesPerson);
  }
  if (state.gearFilter && state.gearFilter.value) {
    const gKind = state.gearFilter.kind === "camera" ? "camera" : "lens";
    const gVal = String(state.gearFilter.value).trim().toLowerCase();
    const fallbackVal = gKind === "camera" ? "unknown camera" : "unknown lens";
    const matchesGear = (m) => {
      const raw = gKind === "camera" ? m?.camera_model : m?.lens_model;
      const norm = String(raw || "").trim().toLowerCase() || fallbackVal;
      return norm === gVal;
    };
    sets = applyMetaOrSetFilter(sets, searchMode, matchesGear);
  }
  return sets;
}

function countResultFilterSets() {
  let blinks = 0;
  let blurry = 0;
  let smiling = 0;
  let eyeContact = 0;
  let talking = 0;
  let exposure = 0;
  let tilted = 0;
  let clutter = 0;
  let catalog = 0;
  const searchMode = isSearchBrowseMode();
  const isCatalogMeta = (m) =>
    Boolean(
      (typeof m?.lr_rating === "number" && m.lr_rating > 0) ||
        (typeof m?.lr_pick === "number" && m.lr_pick !== 0) ||
        m?.lr_edited ||
        m?.is_published ||
        m?.lr_published ||
        m?.is_stack_leader ||
        m?.lr_stack_leader ||
        m?.catalog_rejected
    );
  for (const dupSet of state.sets) {
    const metas = dupSet.metas || [];
    if (searchMode) {
      for (const m of metas) {
        if (m.is_blink === true || m.any_eyes_closed === true) blinks++;
        if (m.is_blurry === true) blurry++;
        if (m.any_smiling === true) smiling++;
        if (m.any_looking_at_camera === true) eyeContact++;
        if (m.any_mouth_open === true) talking++;
        if (isExposureIssueMeta(m)) exposure++;
        if (m.is_tilted_horizon === true) tilted++;
        if (hasClutterMeta(m)) clutter++;
        if (isCatalogMeta(m)) catalog++;
      }
    } else {
      if (setHasBlink(dupSet)) blinks++;
      if (setHasBlurry(dupSet)) blurry++;
      if (setHasSmile(dupSet)) smiling++;
      if (metas.some((m) => m.any_looking_at_camera === true)) eyeContact++;
      if (metas.some((m) => m.any_mouth_open === true)) talking++;
      if (metas.some(isExposureIssueMeta)) exposure++;
      if (metas.some((m) => m.is_tilted_horizon === true)) tilted++;
      if (metas.some(hasClutterMeta)) clutter++;
      if (setHasCatalogMeta(dupSet)) catalog++;
    }
  }
  return {
    total: state.sets.length,
    blinks,
    blurry,
    smiling,
    eyeContact,
    talking,
    exposure,
    tilted,
    clutter,
    catalog,
  };
}

function updateResultFilterChips() {
  if (!el.resultFilterChips) return;
  const hasResults = state.mode !== "empty" && state.sets.length > 0;
  if (!hasResults) {
    el.resultFilterChips.classList.add("hidden");
    return;
  }

  const counts = countResultFilterSets();
  const selectedSetsCount = countSelectedSets();
  const hasBursts = state.sets.some((s) => Boolean(s.is_burst));
  if (state.quickFilter === "bursts" && !hasBursts) {
    state.quickFilter = "all";
  }

  const showBlinks = counts.blinks > 0 || state.resultFilter === "blinks";
  const showBlurry = counts.blurry > 0 || state.resultFilter === "blurry";
  const showSmiling = counts.smiling > 0 || state.resultFilter === "smiling";
  const showEyeContact = counts.eyeContact > 0 || state.resultFilter === "eye_contact";
  const showTalking = counts.talking > 0 || state.resultFilter === "talking";
  const showExposure = counts.exposure > 0 || state.resultFilter === "exposure";
  const showTilted = counts.tilted > 0 || state.resultFilter === "tilted";
  const showClutter = counts.clutter > 0 || state.resultFilter === "clutter";
  const showCatalog = counts.catalog > 0 || state.resultFilter === "catalog";
  const showPerson = Boolean(state.personFilter && state.personFilter.person_id);
  const showGear = Boolean(state.gearFilter && state.gearFilter.value);
  const showSelected = selectedSetsCount > 0 || state.quickFilter === "selected";
  const showBursts = hasBursts || state.quickFilter === "bursts";
  const canDetectClutter =
    hasResults && state.mode !== "empty" && state.mode !== "audio" && state.mode !== "videos";

  const hasAnyCategory =
    showBlinks ||
    showBlurry ||
    showSmiling ||
    showEyeContact ||
    showTalking ||
    showExposure ||
    showTilted ||
    showClutter ||
    showCatalog ||
    showPerson ||
    showGear;
  const hasAnyQuick = showSelected || showBursts || canDetectClutter;
  const showBar = hasAnyCategory || hasAnyQuick;
  el.resultFilterChips.classList.toggle("hidden", !showBar);
  if (!showBar) return;

  if (el.chipFilterPerson) {
    el.chipFilterPerson.classList.toggle("hidden", !showPerson);
    if (showPerson) {
      el.chipFilterPerson.textContent = `Person: ${state.personFilter.name} ×`;
    }
  }
  if (el.chipFilterGear) {
    el.chipFilterGear.classList.toggle("hidden", !showGear);
    if (showGear) {
      const kindLbl = state.gearFilter.kind === "camera" ? "Camera" : "Lens";
      el.chipFilterGear.textContent = `${kindLbl}: ${state.gearFilter.value} ×`;
    }
  }

  if (el.chipFilterAll) {
    el.chipFilterAll.textContent = "All";
    const allActive =
      state.resultFilter === "all" &&
      state.quickFilter === "all" &&
      !showPerson &&
      !showGear;
    el.chipFilterAll.classList.toggle("active", allActive);
    el.chipFilterAll.setAttribute("aria-pressed", String(allActive));
  }
  if (el.chipFilterBlinks) {
    el.chipFilterBlinks.textContent = `Blinks (${counts.blinks})`;
    el.chipFilterBlinks.classList.toggle("hidden", !showBlinks);
    el.chipFilterBlinks.classList.toggle("is-empty", counts.blinks === 0 && state.resultFilter !== "blinks");
  }
  if (el.chipFilterBlurry) {
    el.chipFilterBlurry.textContent = `Blurry (${counts.blurry})`;
    el.chipFilterBlurry.classList.toggle("hidden", !showBlurry);
    el.chipFilterBlurry.classList.toggle("is-empty", counts.blurry === 0 && state.resultFilter !== "blurry");
  }
  if (el.chipFilterSmiling) {
    el.chipFilterSmiling.textContent = `Smiling (${counts.smiling})`;
    el.chipFilterSmiling.classList.toggle("hidden", !showSmiling);
    el.chipFilterSmiling.classList.toggle("is-empty", counts.smiling === 0 && state.resultFilter !== "smiling");
  }
  if (el.chipFilterEyeContact) {
    el.chipFilterEyeContact.textContent = `Eye Contact (${counts.eyeContact})`;
    el.chipFilterEyeContact.classList.toggle("hidden", !showEyeContact);
    el.chipFilterEyeContact.classList.toggle(
      "is-empty",
      counts.eyeContact === 0 && state.resultFilter !== "eye_contact"
    );
  }
  if (el.chipFilterTalking) {
    el.chipFilterTalking.textContent = `Talking (${counts.talking})`;
    el.chipFilterTalking.classList.toggle("hidden", !showTalking);
    el.chipFilterTalking.classList.toggle("is-empty", counts.talking === 0 && state.resultFilter !== "talking");
  }
  if (el.chipFilterExposure) {
    el.chipFilterExposure.textContent = `Exposure (${counts.exposure})`;
    el.chipFilterExposure.classList.toggle("hidden", !showExposure);
    el.chipFilterExposure.classList.toggle("is-empty", counts.exposure === 0 && state.resultFilter !== "exposure");
  }
  if (el.chipFilterTilted) {
    el.chipFilterTilted.textContent = `Tilted (${counts.tilted})`;
    el.chipFilterTilted.classList.toggle("hidden", !showTilted);
    el.chipFilterTilted.classList.toggle("is-empty", counts.tilted === 0 && state.resultFilter !== "tilted");
  }
  if (el.chipFilterClutter) {
    el.chipFilterClutter.textContent = `Clutter (${counts.clutter})`;
    el.chipFilterClutter.classList.toggle("hidden", !showClutter);
    el.chipFilterClutter.classList.toggle("is-empty", counts.clutter === 0 && state.resultFilter !== "clutter");
  }
  const cullingItems = [
    { key: "blinks", label: "Blinks", count: counts.blinks, show: showBlinks },
    { key: "blurry", label: "Blurry", count: counts.blurry, show: showBlurry },
    { key: "smiling", label: "Smiling", count: counts.smiling, show: showSmiling },
    { key: "eye_contact", label: "Eye Contact", count: counts.eyeContact, show: showEyeContact },
    { key: "talking", label: "Talking", count: counts.talking, show: showTalking },
    { key: "exposure", label: "Exposure", count: counts.exposure, show: showExposure },
    { key: "tilted", label: "Tilted", count: counts.tilted, show: showTilted },
    { key: "clutter", label: "Clutter", count: counts.clutter, show: showClutter },
  ];
  const activeCulling = cullingItems.find((c) => c.key === state.resultFilter);
  const cullingHitCats = cullingItems.filter((c) => c.count > 0).length;
  const showCullingMenu = cullingItems.some((c) => c.show);
  if (el.cullingMenuWrap) {
    el.cullingMenuWrap.classList.toggle("hidden", !showCullingMenu);
  }
  if (el.btnCullingMenu) {
    if (activeCulling) {
      el.btnCullingMenu.textContent = `Culling: ${activeCulling.label} (${activeCulling.count}) ▾`;
      el.btnCullingMenu.classList.add("active");
    } else {
      el.btnCullingMenu.textContent = cullingHitCats > 0 ? `Culling (${cullingHitCats}) ▾` : "Culling ▾";
      el.btnCullingMenu.classList.remove("active");
    }
  }
  if (el.chipFilterCatalog) {
    el.chipFilterCatalog.textContent = `Catalog (${counts.catalog})`;
    el.chipFilterCatalog.classList.toggle("hidden", !showCatalog);
    el.chipFilterCatalog.classList.toggle("is-empty", counts.catalog === 0 && state.resultFilter !== "catalog");
  }
  if (el.btnDetectClutter) {
    el.btnDetectClutter.classList.toggle("hidden", !canDetectClutter);
    el.btnDetectClutter.disabled = !canDetectClutter || state.actionInProgress || state.clutterAnalyzing;
    el.btnDetectClutter.textContent = state.clutterAnalyzing ? "Detecting Clutter…" : "Detect Clutter (CLIP)";
  }
  if (el.rfChipDivider) {
    el.rfChipDivider.classList.toggle("hidden", !(hasAnyCategory && hasAnyQuick));
  }
  if (el.qfChipSelected) {
    el.qfChipSelected.textContent = `Selected (${selectedSetsCount})`;
    el.qfChipSelected.classList.toggle("hidden", !showSelected);
  }
  if (el.qfChipBursts) {
    el.qfChipBursts.classList.toggle("hidden", !showBursts);
  }

  el.resultFilterChips.querySelectorAll("[data-result-filter]").forEach((btn) => {
    if (btn.dataset.resultFilter === "all") return;
    const active = btn.dataset.resultFilter === state.resultFilter;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  el.resultFilterChips.querySelectorAll("[data-quick-filter]").forEach((btn) => {
    const active = btn.dataset.quickFilter === state.quickFilter;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
}

function closeCullingDropdown() {
  el.cullingDropdown?.classList.add("hidden");
  el.btnCullingMenu?.setAttribute("aria-expanded", "false");
}

function toggleCullingDropdown() {
  if (!el.cullingDropdown) return;
  const isOpen = !el.cullingDropdown.classList.contains("hidden");
  el.cullingDropdown.classList.toggle("hidden", isOpen);
  el.btnCullingMenu?.setAttribute("aria-expanded", String(!isOpen));
}

function setResultFilter(filter) {
  closeCullingDropdown();
  const valid = [
    "all",
    "blinks",
    "blurry",
    "smiling",
    "eye_contact",
    "talking",
    "exposure",
    "tilted",
    "clutter",
    "catalog",
  ].includes(filter)
    ? filter
    : "all";
  if (valid === "all") {
    resetAllResultFilters();
    return;
  }
  const next = state.resultFilter === valid ? "all" : valid;
  state.resultFilter = next;
  el.resultsList.scrollTop = 0;
  updateResultFilterChips();
  renderResults();
}

async function runClutterAnalysis() {
  if (
    state.actionInProgress ||
    state.clutterAnalyzing ||
    !state.sets.length ||
    state.mode === "empty" ||
    state.mode === "audio" ||
    state.mode === "videos"
  ) {
    return;
  }
  state.clutterAnalyzing = true;
  setActionBusy(true);
  updateResultFilterChips();
  showToast("Analyzing photos for clutter (OpenCLIP)…", "info");
  try {
    const res = await apiFetch("/api/culling/analyze-clutter", {
      method: "POST",
      body: {},
    });
    const scanned = Number(res?.scanned_files ?? res?.scanned ?? 0);
    const flagged = Number(
      res?.flagged_count ??
        (typeof res?.flagged === "number"
          ? res.flagged
          : res?.flagged && typeof res.flagged === "object"
            ? Object.keys(res.flagged).length
            : 0)
    );
    const countsObj =
      (res?.counts_by_type && typeof res.counts_by_type === "object" && res.counts_by_type) ||
      (res?.counts && typeof res.counts === "object" && res.counts) ||
      {};
    await fetchResults(false);

    if (flagged > 0) {
      const breakdown = Object.entries(countsObj)
        .filter(([, n]) => Number(n) > 0)
        .map(([k, n]) => `${Number(n)} ${formatClutterLabel(k)}`)
        .join(", ");
      showToast(
        `Flagged ${flagged} clutter photo${flagged === 1 ? "" : "s"}${breakdown ? `: ${breakdown}` : ""}.`,
        "success"
      );
      state.resultFilter = "clutter";
      el.resultsList.scrollTop = 0;
      updateResultFilterChips();
      renderResults();
    } else {
      showToast(
        scanned > 0
          ? `Scanned ${scanned} photo${scanned === 1 ? "" : "s"} — no clutter detected.`
          : "No eligible photos found for clutter analysis.",
        "info"
      );
    }
  } catch (err) {
    showToast(`Clutter detection failed: ${err.message}`, "error");
  } finally {
    state.clutterAnalyzing = false;
    setActionBusy(false);
    updateResultFilterChips();
  }
}

function resetAllResultFilters() {
  const changed =
    state.quickFilter !== "all" ||
    state.resultFilter !== "all" ||
    Boolean(state.personFilter) ||
    Boolean(state.gearFilter);
  state.quickFilter = "all";
  state.resultFilter = "all";
  state.personFilter = null;
  state.gearFilter = null;
  el.resultsList.scrollTop = 0;
  updateResultFilterChips();
  if (changed) {
    renderResults();
  }
}

function countSelectedSets() {
  let count = 0;
  for (const dupSet of state.sets) {
    if ((dupSet.metas || []).some((m) => state.selectedPaths.has(m.path))) {
      count++;
    }
  }
  return count;
}

function updateQuickFilterBar() {
  updateResultFilterChips();
}

function setQuickFilter(filter) {
  const valid = ["all", "selected", "bursts"].includes(filter) ? filter : "all";
  if (valid === "all") {
    resetAllResultFilters();
    return;
  }
  const next = state.quickFilter === valid ? "all" : valid;
  state.quickFilter = next;
  el.resultsList.scrollTop = 0;
  updateResultFilterChips();
  renderResults();
}

const resultsViewController = createResultsViewController({
  el,
  state,
  virtualList,
  prefetchedThumbs,
  videoExts: VIDEO_EXTS,
  getVisibleSets,
  getRenderLightroomPillsHtml: () => renderLightroomPillsHtml,
  resolveKeywordTerms,
  renderKeywordParsedChipsHtml,
  updateQuickFilterBar,
  updateResultFilterChips,
  clearInspector: () => inspector.clear(),
  deleteSelectedEmptyFolders,
  saveSettingsPatch,
});

const {
  getVirtualMetrics,
  rebuildVirtualOffsets,
  mountVirtualContainer,
  unmountVirtualContainer,
  renderSetCardHtml,
  renderVirtualWindow,
  scheduleVirtualRender,
  renderQuickStartEmptyHtml,
  updateEmptyStateActions,
  getReverseQueryInfo,
  getReverseMatchItems,
  getKeywordMatchItems,
  getHighlightItems,
  renderHighlightsBannerHtml,
  renderKeywordSearchBannerHtml,
  renderGridCardHtml,
  renderGridResults,
  renderEmptyFolderResults,
  renderResults,
} = resultsViewController;

function runInlineKeywordSearch(inputEl = null) {
  if (state.scanning) return;
  const field = inputEl || el.resultsList?.querySelector(".keyword-inline-input");
  const nextQuery = (field?.value || "").trim();
  if (!nextQuery) {
    showToast("Please enter one or more keywords to search.", "warning");
    field?.focus();
    return;
  }
  state.keywordQuery = nextQuery;
  if (el.inputKeywordQuery) {
    el.inputKeywordQuery.value = nextQuery;
  }
  if (state.mode !== "keywords") {
    updateModeUI("keywords");
  }
  startScan();
}

function formatActionVerb(action) {
  const key = String(action || "").toLowerCase();
  if (key === "trash") return "Moving files to Trash…";
  if (key === "vault") return "Moving files to Vault…";
  if (key === "quarantine") return "Moving files to Quarantine…";
  if (key === "hardlink") return "Hardlinking files…";
  if (key === "copy_to_folder" || key === "copy_selected") return "Copying files…";
  if (key.includes("consolidate") || key === "copy_best" || key === "move_best_vault_dupes") {
    return "Consolidating files…";
  }
  if (key === "restore" || key === "vault_restore") return "Restoring files…";
  if (key === "undo") return "Undoing action…";
  if (key === "redo") return "Redoing action…";
  return "Moving files…";
}

function showActionProgress(action, done = 0, total = 0, pct = null, filePath = "") {
  if (!el.actionProgressBar || !el.actionProgressText || !el.actionProgressFill) return;
  const safeDone = Math.max(0, Math.round(Number(done) || 0));
  const safeTotal = Math.max(0, Math.round(Number(total) || 0));
  const verb = formatActionVerb(action);

  let displayPct = null;
  if (safeTotal > 0) {
    displayPct = Math.max(0, Math.min(100, Math.round((safeDone / safeTotal) * 100)));
  } else if (typeof pct === "number" && Number.isFinite(pct)) {
    const normalized = pct > 0 && pct <= 1 ? pct * 100 : pct;
    displayPct = Math.max(0, Math.min(100, Math.round(normalized)));
  }

  if (safeTotal > 0) {
    el.actionProgressText.textContent = `${verb} ${safeDone.toLocaleString()} / ${safeTotal.toLocaleString()} (${displayPct}%)`;
    el.actionProgressFill.classList.remove("is-indeterminate");
    el.actionProgressFill.style.width = `${displayPct}%`;
  } else if (displayPct !== null) {
    el.actionProgressText.textContent = `${verb} (${displayPct}%)`;
    el.actionProgressFill.classList.remove("is-indeterminate");
    el.actionProgressFill.style.width = `${displayPct}%`;
  } else {
    el.actionProgressText.textContent = verb;
    el.actionProgressFill.classList.add("is-indeterminate");
    el.actionProgressFill.style.width = "35%";
  }

  if (el.actionProgressFile) {
    const rawFile = String(filePath || "").trim();
    const shortName = rawFile ? rawFile.split(/[/\\]/).pop() || rawFile : "";
    el.actionProgressFile.textContent = shortName;
    el.actionProgressFile.title = rawFile;
  }

  el.actionProgressBar.classList.remove("hidden");
}

function hideActionProgress() {
  if (!el.actionProgressBar) return;
  el.actionProgressBar.classList.add("hidden");
  if (el.actionProgressFill) {
    el.actionProgressFill.classList.remove("is-indeterminate");
    el.actionProgressFill.style.width = "0%";
  }
  if (el.actionProgressFile) {
    el.actionProgressFile.textContent = "";
    el.actionProgressFile.title = "";
  }
}

function setActionBusy(busy) {
  state.actionInProgress = Boolean(busy);
  if (el.selectSmartSelect) el.selectSmartSelect.disabled = state.actionInProgress;
  if (el.selectExport) el.selectExport.disabled = state.actionInProgress;
  updateSelectionUI();
}

function updateSelectionUI() {
  const count = state.selectedPaths.size;
  const busy = state.actionInProgress;
  el.selectionCountPill.textContent = `${count} selected`;
  el.selectionCountPill.classList.toggle("has-selection", count > 0);
  el.btnActionTrash.disabled = busy || count === 0;
  el.btnActionQuarantine.disabled = busy || count === 0;
  el.btnActionVault.disabled = busy || count === 0;
  const isExact = state.mode === "exact";
  el.btnActionHardlink.classList.toggle("hidden", !isExact);
  el.btnActionHardlink.disabled = busy || !isExact || count === 0;
  const lrConnected = Boolean(state.lightroom?.connected);
  const hasExportableSets = state.mode !== "empty" && state.sets.length > 0;
  el.btnSendLightroom?.classList.toggle("hidden", !lrConnected);
  if (el.btnSendLightroom) {
    el.btnSendLightroom.disabled = busy || !lrConnected || (count === 0 && !hasExportableSets);
  }
  if (typeof libraryView !== "undefined" && libraryView?.syncCatalogButton) {
    const catMeta = getCatalogProviderMeta(normalizeCatalogProvider(state.catalogProvider));
    libraryView.syncCatalogButton({
      connected: lrConnected,
      label: catMeta.sendText,
      title: catMeta.sendTitle,
    });
  }
  if (el.btnAutoTag) {
    const canAutoTag =
      !busy &&
      state.mode !== "empty" &&
      state.mode !== "audio" &&
      state.mode !== "videos" &&
      state.sets.length > 0;
    el.btnAutoTag.disabled = !canAutoTag;
  }
  el.btnReviewMode.disabled = busy || state.mode === "empty" || state.sets.length === 0;
  if (el.btnSurveyMode) {
    el.btnSurveyMode.disabled =
      busy || state.mode === "empty" || state.mode === "audio" || state.mode === "videos" || state.sets.length === 0;
  }
  if (el.btnOpenInLibrary) {
    el.btnOpenInLibrary.disabled = busy || (state.folders.length === 0 && state.sets.length === 0);
  }
  const isSearchMode =
    state.mode === "highlights" ||
    state.mode === "keywords" ||
    state.mode === "reverse" ||
    state.mode === "all_photos";
  const copyOpt = el.selectExport?.querySelector('option[value="copy_selected"]');
  if (copyOpt) {
    if (count > 0) {
      copyOpt.textContent = `Copy Selected (${count}) to Folder\u2026`;
    } else if (isSearchMode) {
      const visibleUnique = new Set();
      for (const s of getVisibleSets()) {
        for (const m of s.metas || []) {
          if (m?.path) visibleUnique.add(m.path);
        }
      }
      copyOpt.textContent =
        visibleUnique.size > 0
          ? `Copy All ${visibleUnique.size} Results to Folder\u2026`
          : "Copy Selected to Folder\u2026";
    } else {
      copyOpt.textContent = "Copy Selected to Folder\u2026";
    }
  }
  const batchRenameOpt = el.selectExport?.querySelector('option[value="batch_rename"]');
  if (batchRenameOpt) {
    batchRenameOpt.textContent =
      count > 0 ? `Batch Rename Selected (${count})\u2026` : "Batch Rename Selected\u2026";
  }
  const consOpt = el.selectExport?.querySelector('option[value="consolidate"]');
  if (consOpt) {
    consOpt.disabled = isSearchMode;
    consOpt.textContent = isSearchMode
      ? "Consolidate Best (Duplicates only)"
      : "Consolidate Best to Folder\u2026";
  }
  updateQuickFilterBar();
}

function findMetaAndSet(path) {
  for (let setIndex = 0; setIndex < state.sets.length; setIndex++) {
    const dupSet = state.sets[setIndex];
    const metaIndex = dupSet.metas.findIndex((m) => m.path === path);
    if (metaIndex >= 0) {
      return { meta: dupSet.metas[metaIndex], dupSet, setIndex, metaIndex };
    }
  }
  return null;
}

function findVisibleMetaAndSet(path) {
  const visibleSets = getVisibleSets();
  for (let setIndex = 0; setIndex < visibleSets.length; setIndex++) {
    const dupSet = visibleSets[setIndex];
    const metaIndex = dupSet.metas.findIndex((m) => m.path === path);
    if (metaIndex >= 0) {
      return { meta: dupSet.metas[metaIndex], dupSet, setIndex, metaIndex };
    }
  }
  return null;
}

function getBestMetaForSet(dupSet) {
  if (!dupSet?.metas?.length) return null;
  if (typeof dupSet.best_index === "number" && dupSet.best_index >= 0 && dupSet.best_index < dupSet.metas.length) {
    return dupSet.metas[dupSet.best_index];
  }
  return dupSet.metas.find((m) => m.is_best) || dupSet.metas[0];
}

function syncCompareStateForSet(dupSet, targetPath, role = "B") {
  if (!dupSet?.metas?.length) return;
  const metas = dupSet.metas;
  const refInfo = state.mode === "reverse" ? getReverseQueryInfo([dupSet]) : null;
  const reverseRefPath = refInfo?.path || "";
  const bestMeta = getBestMetaForSet(dupSet) || metas[0];
  const isNewSet = String(state.compareSetId) !== String(dupSet.id);

  if (state.mode === "reverse" && reverseRefPath && role !== "A") {
    state.compareSetId = dupSet.id;
    state.compareAPath = reverseRefPath;
    state.compareBPath = targetPath;
    return;
  }

  if (isNewSet) {
    state.compareSetId = dupSet.id;
    if (role === "A") {
      state.compareAPath = targetPath;
      const fallbackB = bestMeta.path !== targetPath
        ? bestMeta.path
        : (metas.find((m) => m.path !== targetPath)?.path || targetPath);
      state.compareBPath = fallbackB;
    } else {
      if (targetPath === bestMeta.path) {
        state.compareAPath = bestMeta.path;
        state.compareBPath = metas.find((m) => m.path !== bestMeta.path)?.path || bestMeta.path;
      } else {
        state.compareAPath = bestMeta.path;
        state.compareBPath = targetPath;
      }
    }
    return;
  }

  if (role === "A") {
    if (targetPath === state.compareBPath && metas.length >= 2) {
      state.compareBPath = state.compareAPath || metas.find((m) => m.path !== targetPath)?.path || targetPath;
    }
    state.compareAPath = targetPath;
  } else {
    if (targetPath !== state.compareAPath) {
      state.compareBPath = targetPath;
    } else if (!state.compareBPath && metas.length >= 2) {
      state.compareBPath = metas.find((m) => m.path !== targetPath)?.path || targetPath;
    }
  }
}

function renderActiveCompareInspector(preserveZoom = false) {
  const nextActivePath = state.focusedPath || state.compareBPath || state.compareAPath || null;
  if (state.inspectorOcrPath && nextActivePath !== state.inspectorOcrPath) {
    resetInspectorOcr(false);
  }
  if (state.compareSetId === null) {
    inspector.clear();
    resetInspectorOcr(true);
    return;
  }
  const dupSet = state.sets.find((s) => String(s.id) === String(state.compareSetId));
  if (!dupSet) {
    inspector.clear();
    return;
  }
  const isSearchMode =
    state.mode === "highlights" ||
    state.mode === "keywords" ||
    state.mode === "reverse" ||
    state.mode === "all_photos";
  if (isSearchMode) {
    const metas = dupSet.metas || [];
    const targetPath = state.focusedPath || state.compareBPath || state.compareAPath;
    const singleMeta = metas.find((m) => m.path === targetPath) || metas[0];
    if (!singleMeta) {
      inspector.clear();
      return;
    }
    const effectiveSet = {
      ...dupSet,
      best_index: 0,
      is_highlights: Boolean(dupSet.is_highlights || state.mode === "highlights"),
      is_all_photos: Boolean(dupSet.is_all_photos || state.mode === "all_photos"),
      is_keyword_search: Boolean(dupSet.is_keyword_search || state.mode === "keywords"),
      is_reverse: Boolean(dupSet.is_reverse || state.mode === "reverse"),
      metas: [singleMeta],
    };
    inspector.render(effectiveSet, singleMeta.path, singleMeta.path, state.selectedPaths, preserveZoom);
    return;
  }
  inspector.render(dupSet, state.compareAPath, state.compareBPath, state.selectedPaths, preserveZoom);
}

function pinCompareA(path) {
  const found = findMetaAndSet(path);
  if (!found) return;
  state.focusedPath = path;
  syncCompareStateForSet(found.dupSet, path, "A");
  if (virtualList.mounted) {
    renderVirtualWindow(true);
  } else if (state.viewMode === "grid") {
    renderResults();
  }
  renderActiveCompareInspector(true);
}

function setCompareRoleFromInspector(role, path) {
  if (state.compareSetId === null || !path) return;
  const dupSet = state.sets.find((s) => String(s.id) === String(state.compareSetId));
  if (!dupSet) return;
  if (role === "A") {
    if (path === state.compareBPath && dupSet.metas.length >= 2) {
      state.compareBPath = state.compareAPath;
    }
    state.compareAPath = path;
  } else {
    if (path === state.compareAPath && dupSet.metas.length >= 2) {
      state.compareAPath = state.compareBPath;
    }
    state.compareBPath = path;
  }
  state.focusedPath = path;
  if (virtualList.mounted) {
    renderVirtualWindow(true);
  } else if (state.viewMode === "grid") {
    renderResults();
  }
  renderActiveCompareInspector(true);
}

function swapCompareAB() {
  if (state.compareSetId === null || !state.compareAPath || !state.compareBPath) return;
  const prevA = state.compareAPath;
  state.compareAPath = state.compareBPath;
  state.compareBPath = prevA;
  if (virtualList.mounted) {
    renderVirtualWindow(true);
  } else if (state.viewMode === "grid") {
    renderResults();
  }
  renderActiveCompareInspector(true);
}

function keepCompareSide(side, refMeta = null, compMeta = null) {
  const pathA = refMeta?.path || state.compareAPath;
  const pathB = compMeta?.path || state.compareBPath;
  if (!pathA || !pathB || pathA === pathB) return;
  const keepPath = side === "B" ? pathB : pathA;
  const dropMeta = side === "B" ? (refMeta || findMetaAndSet(pathA)?.meta) : (compMeta || findMetaAndSet(pathB)?.meta);
  const dropPath = side === "B" ? pathA : pathB;
  state.selectedPaths.delete(keepPath);
  if (dropMeta?.is_protected) {
    showToast(`Protected file cannot be marked for cleanup: ${getFileBasename(dropPath)}`, "warning");
  } else {
    state.selectedPaths.add(dropPath);
    showToast(`Keeping ${side} (${getFileBasename(keepPath)}) — marked ${side === "B" ? "A" : "B"} for cleanup.`, "info");
  }
  if (virtualList.mounted) {
    renderVirtualWindow(true);
  } else if (state.viewMode === "grid") {
    renderResults();
  }
  updateSelectionUI();
}

function stepSessionSet(delta) {
  const visible = getVisibleSets();
  if (!visible.length) return;
  let curIdx = visible.findIndex((s) => String(s.id) === String(state.compareSetId));
  if (curIdx < 0 && state.focusedPath) {
    curIdx = visible.findIndex((s) => (s.metas || []).some((m) => m.path === state.focusedPath));
  }
  const nextIdx = curIdx < 0
    ? (delta >= 0 ? 0 : visible.length - 1)
    : Math.max(0, Math.min(visible.length - 1, curIdx + delta));
  const targetSet = visible[nextIdx];
  if (!targetSet?.metas?.length) return;
  const bestMeta = getBestMetaForSet(targetSet) || targetSet.metas[0];
  const focusMeta = targetSet.metas.find((m) => m.path !== bestMeta.path) || bestMeta;
  focusFileRow(focusMeta.path);
}

function focusFileRow(path) {
  state.focusedPath = path;
  const found = findVisibleMetaAndSet(path) || findMetaAndSet(path);
  const visibleFound = findVisibleMetaAndSet(path);
  if (found) {
    syncCompareStateForSet(found.dupSet, path, "B");
  }

  if (visibleFound && virtualList.mounted) {
    const metrics = getVirtualMetrics();
    const setTop = virtualList.offsets[visibleFound.setIndex] || 0;
    const rowTop = metrics.pad + setTop + metrics.headerH + visibleFound.metaIndex * metrics.rowH;
    const rowBottom = rowTop + metrics.rowH;
    const viewTop = el.resultsList.scrollTop;
    const viewBottom = viewTop + (el.resultsList.clientHeight || 640);

    if (rowTop < viewTop) {
      el.resultsList.scrollTop = Math.max(0, rowTop - 16);
    } else if (rowBottom > viewBottom) {
      el.resultsList.scrollTop = Math.max(0, rowBottom - (el.resultsList.clientHeight || 640) + 16);
    } else if (visibleFound.setIndex < virtualList.startIdx || visibleFound.setIndex >= virtualList.endIdx) {
      el.resultsList.scrollTop = Math.max(0, setTop);
    }
    renderVirtualWindow(true);
  } else if (state.viewMode === "grid") {
    el.resultsList.querySelectorAll(".grid-card.focused").forEach((c) => c.classList.remove("focused"));
    const cardEl = el.resultsList.querySelector(`.grid-card[data-path="${CSS.escape(path)}"]`);
    if (cardEl) {
      cardEl.classList.add("focused");
      cardEl.scrollIntoView({ block: "nearest" });
    }
  }

  const rowEl = el.resultsList.querySelector(`.file-row[data-path="${CSS.escape(path)}"]`);
  if (rowEl) {
    rowEl.scrollIntoView({ block: "nearest" });
  }
  if (found) {
    renderActiveCompareInspector(false);
  }
}

function togglePathSelection(path) {
  const found = findMetaAndSet(path);
  if (found?.meta?.is_protected) {
    return;
  }

  if (state.selectedPaths.has(path)) state.selectedPaths.delete(path);
  else state.selectedPaths.add(path);
  state.lastSelectedPath = path;

  const escaped = CSS.escape(path);
  el.resultsList.querySelectorAll(`.file-row[data-path="${escaped}"], .grid-card[data-path="${escaped}"]`).forEach((itemEl) => {
    const checked = state.selectedPaths.has(path);
    itemEl.classList.toggle("selected", checked);
    const cb = itemEl.querySelector(".file-checkbox");
    if (cb) cb.checked = checked;
  });
  if (found?.dupSet) {
    const dupSet = found.dupSet;
    const bestMeta = dupSet.metas.find((m) => m.is_best) || dupSet.metas[dupSet.best_index] || dupSet.metas[0];
    const selectableNonBestPaths = dupSet.metas
      .filter((m) => m.path !== bestMeta?.path && !m.is_protected)
      .map((m) => m.path);
    const allDupesSelected =
      selectableNonBestPaths.length > 0 && selectableNonBestPaths.every((p) => state.selectedPaths.has(p));
    const btn = el.resultsList.querySelector(`[data-select-dupes="${CSS.escape(String(dupSet.id))}"]`);
    if (btn) {
      btn.classList.toggle("active", allDupesSelected);
      btn.textContent = allDupesSelected ? "Deselect Set" : "Select Dupes";
    }
  }
  updateSelectionUI();
  inspector.updateSelectionButtons(state.selectedPaths);
  if (state.quickFilter === "selected") {
    renderResults();
  }
}

function selectPathRange(targetPath) {
  if (!targetPath) return;
  const orderedMetas = [];
  const seen = new Set();
  for (const dupSet of getVisibleSets()) {
    for (const m of dupSet.metas || []) {
      if (m?.path && !seen.has(m.path)) {
        seen.add(m.path);
        orderedMetas.push(m);
      }
    }
  }
  const targetIdx = orderedMetas.findIndex((m) => m.path === targetPath);
  if (targetIdx < 0) {
    togglePathSelection(targetPath);
    return;
  }
  const anchorPath = state.lastSelectedPath || state.focusedPath;
  const anchorIdx = anchorPath ? orderedMetas.findIndex((m) => m.path === anchorPath) : -1;
  if (anchorIdx < 0) {
    togglePathSelection(targetPath);
    return;
  }
  const start = Math.min(anchorIdx, targetIdx);
  const end = Math.max(anchorIdx, targetIdx);
  for (let i = start; i <= end; i++) {
    const m = orderedMetas[i];
    if (!m || m.is_protected) continue;
    state.selectedPaths.add(m.path);
    const escaped = CSS.escape(m.path);
    el.resultsList.querySelectorAll(`.file-row[data-path="${escaped}"], .grid-card[data-path="${escaped}"]`).forEach((itemEl) => {
      itemEl.classList.add("selected");
      const cb = itemEl.querySelector(".file-checkbox");
      if (cb) cb.checked = true;
    });
  }
  state.lastSelectedPath = targetPath;
  updateSelectionUI();
  inspector.updateSelectionButtons(state.selectedPaths);
  if (state.quickFilter === "selected") {
    renderResults();
  }
}

// ============================================================================
// Smart Select & File Actions
// ============================================================================
function applySmartSelect(strategy) {
  if (!strategy) return;
  const targetSets = getVisibleSets();
  if (strategy === "deselect") {
    state.selectedPaths.clear();
  } else if (strategy === "unprotected_dupes") {
    state.selectedPaths.clear();
    for (const dupSet of targetSets) {
      const hasProtected = dupSet.metas.some((m) => m.is_protected);
      if (!hasProtected) continue;
      for (const meta of dupSet.metas) {
        if (!meta.is_protected) {
          state.selectedPaths.add(meta.path);
        }
      }
    }
  } else if (strategy === "blurry") {
    state.selectedPaths.clear();
    for (const dupSet of targetSets) {
      for (const meta of dupSet.metas) {
        if (!meta.is_protected && meta.is_blurry === true) {
          state.selectedPaths.add(meta.path);
        }
      }
    }
  } else if (strategy === "blinks") {
    state.selectedPaths.clear();
    const isBrowse = isSearchBrowseMode();
    for (const dupSet of targetSets) {
      for (const meta of dupSet.metas) {
        const isBlink = meta.is_blink === true || (isBrowse && meta.any_eyes_closed === true);
        if (!meta.is_protected && (isBrowse || !meta.is_best) && isBlink) {
          state.selectedPaths.add(meta.path);
        }
      }
    }
  } else if (strategy === "clutter") {
    state.selectedPaths.clear();
    for (const dupSet of targetSets) {
      for (const meta of dupSet.metas) {
        if (!meta.is_protected && typeof meta.clutter_type === "string" && meta.clutter_type.trim()) {
          state.selectedPaths.add(meta.path);
        }
      }
    }
  } else if (strategy === "bad_shots") {
    state.selectedPaths.clear();
    const isBrowse = isSearchBrowseMode();
    for (const dupSet of targetSets) {
      for (const meta of dupSet.metas) {
        if (meta.is_protected) continue;
        if (!isBrowse && meta.is_best) continue;
        const exp = String(meta.exposure_status || "");
        const isBad =
          meta.is_blurry === true ||
          meta.is_blink === true ||
          meta.any_eyes_closed === true ||
          exp === "overexposed" ||
          exp === "underexposed" ||
          (typeof meta.clutter_type === "string" && Boolean(meta.clutter_type.trim()));
        if (isBad) {
          state.selectedPaths.add(meta.path);
        }
      }
    }
  } else if (strategy === "best_portraits") {
    state.selectedPaths.clear();
    for (const dupSet of targetSets) {
      for (const meta of dupSet.metas) {
        if (meta.is_protected) continue;
        const hasFace = Number(meta.face_count || 0) > 0;
        const isGood =
          hasFace &&
          meta.is_blurry !== true &&
          meta.is_blink !== true &&
          meta.any_eyes_closed !== true &&
          meta.any_looking_at_camera === true &&
          meta.any_smiling === true;
        if (isGood) {
          state.selectedPaths.add(meta.path);
        }
      }
    }
  } else {
    state.selectedPaths.clear();
    for (const dupSet of targetSets) {
      const metas = [...dupSet.metas];
      if (metas.length < 2) continue;
      if (strategy === "best_quality") {
        metas.sort((a, b) => {
          const aq = typeof a.quality_score === "number" ? a.quality_score : -1;
          const bq = typeof b.quality_score === "number" ? b.quality_score : -1;
          if (bq !== aq) return bq - aq;
          const ap = Array.isArray(a.resolution) && a.resolution[0] ? a.resolution[0] * a.resolution[1] : 0;
          const bp = Array.isArray(b.resolution) && b.resolution[0] ? b.resolution[0] * b.resolution[1] : 0;
          return bp - ap || b.size - a.size;
        });
      } else if (strategy === "highest_res") {
        metas.sort((a, b) => {
          const ap = Array.isArray(a.resolution) && a.resolution[0] ? a.resolution[0] * a.resolution[1] : 0;
          const bp = Array.isArray(b.resolution) && b.resolution[0] ? b.resolution[0] * b.resolution[1] : 0;
          return bp - ap || b.size - a.size;
        });
      } else if (strategy === "oldest") {
        metas.sort((a, b) => (a.mtime || 0) - (b.mtime || 0));
      } else if (strategy === "newest") {
        metas.sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
      } else if (strategy === "shortest_path") {
        metas.sort((a, b) => a.path.length - b.path.length);
      }
      for (let i = 1; i < metas.length; i++) {
        if (!metas[i].is_protected) {
          state.selectedPaths.add(metas[i].path);
        }
      }
    }
  }
  el.selectSmartSelect.value = "";
  if (state.quickFilter === "selected" || state.viewMode === "grid") {
    renderResults();
  } else {
    renderVirtualWindow(true);
  }
  updateSelectionUI();
  inspector.updateSelectionButtons(state.selectedPaths);
  if (strategy === "blurry") {
    showToast(`Selected ${state.selectedPaths.size} blurry photo(s).`, "info");
  } else if (strategy === "blinks") {
    showToast(`Selected ${state.selectedPaths.size} blink photo(s) (eyes closed).`, "info");
  } else if (strategy === "clutter") {
    showToast(
      state.selectedPaths.size > 0
        ? `Selected ${state.selectedPaths.size} clutter photo(s).`
        : 'No clutter flagged yet — click "Detect Clutter (CLIP)" first.',
      "info"
    );
  } else if (strategy === "bad_shots") {
    showToast(`Selected ${state.selectedPaths.size} bad shot(s) (blurry / blinks / bad exposure / clutter).`, "info");
  } else if (strategy === "best_portraits") {
    showToast(`Selected ${state.selectedPaths.size} best portrait(s) (sharp + eye contact + smile).`, "success");
  } else {
    showToast(`Smart Select updated (${state.selectedPaths.size} files selected).`, "info");
  }
}

function toggleSetDupes(setId) {
  const dupSet = state.sets.find((s) => String(s.id) === String(setId));
  if (!dupSet || dupSet.metas.length < 2) return;
  const bestMeta = dupSet.metas.find((m) => m.is_best) || dupSet.metas[dupSet.best_index] || dupSet.metas[0];
  const nonBestPaths = dupSet.metas
    .filter((m) => m.path !== bestMeta?.path && !m.is_protected)
    .map((m) => m.path);
  if (!nonBestPaths.length) return;
  const allSelected = nonBestPaths.every((p) => state.selectedPaths.has(p));
  if (allSelected) {
    nonBestPaths.forEach((p) => state.selectedPaths.delete(p));
  } else {
    nonBestPaths.forEach((p) => state.selectedPaths.add(p));
  }
  if (state.viewMode === "grid") {
    renderResults();
  } else {
    renderVirtualWindow(true);
  }
  updateSelectionUI();
  inspector.updateSelectionButtons(state.selectedPaths);
  if (state.quickFilter === "selected" && state.viewMode !== "grid") {
    renderResults();
  }
}

async function ignoreSet(setId) {
  const idx = state.sets.findIndex((s) => String(s.id) === String(setId));
  if (idx < 0) return;
  const dupSet = state.sets[idx];
  const paths = (dupSet.metas || []).map((m) => m.path).filter(Boolean);
  if (!paths.length) return;

  try {
    const res = await apiFetch("/api/sets/ignore", {
      method: "POST",
      body: { paths },
    });
    state.sets.splice(idx, 1);
    state.totalSets = Math.max(0, state.totalSets - 1);
    state.totalWastedSpace = Math.max(0, state.totalWastedSpace - Number(dupSet.wasted_space || 0));
    paths.forEach((p) => state.selectedPaths.delete(p));
    if (String(state.compareSetId) === String(setId)) {
      state.compareSetId = null;
      state.compareAPath = null;
      state.compareBPath = null;
      inspector.clear();
    }
    if (paths.includes(state.focusedPath)) {
      state.focusedPath = null;
    }
    el.badgeResults.textContent = String(getResultsBadgeCount());
    renderResults();
    updateSelectionUI();
    if (typeof res?.ignored_count === "number") {
      updateIgnoredStatsUI(res.ignored_count);
    }
    showToast("Set ignored — it will be hidden in future scans.", "info");
  } catch (err) {
    showToast(`Failed to ignore set: ${err.message}`, "error");
  }
}

function estimateSelectedBytes(paths) {
  const pathSet = new Set(paths);
  const seen = new Set();
  let total = 0;
  for (const dupSet of state.sets) {
    for (const meta of dupSet.metas || []) {
      if (pathSet.has(meta.path) && !seen.has(meta.path)) {
        seen.add(meta.path);
        total += Number(meta.size || 0);
      }
    }
  }
  return total;
}

async function confirmBulkActionIfNeeded(actionMode, paths) {
  if (paths.length <= 5) return true;
  const totalBytes = estimateSelectedBytes(paths);
  const summaryLine = `${paths.length.toLocaleString()} files · ${formatBytes(totalBytes)}`;
  const config = {
    trash: {
      title: "Confirm Bulk Trash",
      message: `Move ${summaryLine} to Recycle Bin?\n0 protected files · Restore via Recycle Bin (no in-app Undo).`,
      label: "Move to Trash",
    },
    vault: {
      title: "Confirm Bulk Vault",
      message: `Move ${summaryLine} to Recovery Vault?\n0 protected files · Undo available.`,
      label: "Move to Vault",
    },
    quarantine: {
      title: "Confirm Bulk Quarantine",
      message: `Move ${summaryLine} to Quarantine?\n0 protected files · Undo available.`,
      label: "Move to Quarantine",
    },
    hardlink: {
      title: "Confirm Bulk Hardlink",
      message: `Replace ${summaryLine} with NTFS hardlinks?\n0 protected files · Undo available.`,
      label: "Create Hardlinks",
    },
  };
  const cfg = config[actionMode] || {
    title: "Confirm Bulk Action",
    message: `Process ${summaryLine}?\n0 protected files.`,
    label: "Confirm",
  };
  return showConfirmModal(cfg.title, cfg.message, cfg.label);
}

async function processSelectedFiles(mode) {
  if (state.actionInProgress) return;
  const paths = [...state.selectedPaths];
  if (!paths.length) return;

  if (!(await confirmBulkActionIfNeeded(mode, paths))) return;

  let quarantinePath = state.quarantinePath;
  if (mode === "quarantine" && !quarantinePath) {
    try {
      const res = await apiFetch("/api/dialog/folder", { method: "POST" });
      if (!res.path) return;
      quarantinePath = res.path;
      state.quarantinePath = quarantinePath;
      saveSettingsPatch({ quarantine_path: quarantinePath });
    } catch (err) {
      showToast(`Folder dialog failed: ${err.message}`, "error");
      return;
    }
  }

  try {
    setActionBusy(true);
    showActionProgress(mode, 0, paths.length, 0, "");
    const res = await apiFetch("/api/actions/process", {
      method: "POST",
      body: {
        paths,
        mode,
        quarantine_path: quarantinePath || null,
        preserve_earliest_date: Boolean(state.preserveEarliestDate),
      },
    });
    state.selectedPaths.clear();
    applyHistoryState(res);
    await Promise.all([fetchStatus(), fetchResults(), fetchVaultCount()]);
    if (typeof libraryView !== "undefined" && libraryView) {
      libraryView.invalidateExifCache();
      if (state.workspace === "library") {
        await Promise.all([libraryView.queryItems(), libraryView.loadFacets()]);
        libraryView.renderInspector();
      } else {
        libraryView.markDirty();
      }
    }
    const moved = typeof res.processed === "number" ? res.processed : paths.length;
    if (mode === "trash") {
      showToast(
        `Moved ${moved} file(s) to Recycle Bin (restore via Windows Recycle Bin; use Vault/Quarantine for Undo).`,
        "info"
      );
    } else {
      const canUndo = res?.can_undo !== false;
      showToast(
        `Moved ${moved} file(s) to ${mode}.`,
        "success",
        canUndo ? { actionLabel: "Undo", onAction: () => runHistory("undo") } : null
      );
    }
  } catch (err) {
    showToast(`Action failed: ${err.message}`, "error");
  } finally {
    hideActionProgress();
    setActionBusy(false);
  }
}

async function hardlinkSelectedFiles() {
  if (state.actionInProgress) return;
  if (state.mode !== "exact") return;
  const paths = [...state.selectedPaths];
  if (!paths.length) return;

  if (!(await confirmBulkActionIfNeeded("hardlink", paths))) return;

  try {
    setActionBusy(true);
    showActionProgress("hardlink", 0, paths.length, 0, "");
    const res = await apiFetch("/api/actions/hardlink", {
      method: "POST",
      body: { paths },
    });
    state.selectedPaths.clear();
    applyHistoryState(res);
    await Promise.all([fetchStatus(), fetchResults()]);

    const linked = Number(res.linked || 0);
    const skipped = Number(res.skipped || 0);
    const saved = Number(res.bytes_saved || 0);
    if (linked > 0) {
      const canUndo = res?.can_undo !== false;
      showToast(
        `Hardlinked ${linked} file(s), saved ${formatBytes(saved)}${skipped ? ` · ${skipped} skipped` : ""}.`,
        "success",
        canUndo ? { actionLabel: "Undo", onAction: () => runHistory("undo") } : null
      );
    } else {
      showToast(`No files hardlinked (${skipped} skipped).`, "warning");
    }
    if (Array.isArray(res.warnings) && res.warnings.length) {
      showToast(res.warnings[0], "warning");
    }
  } catch (err) {
    showToast(`Hardlink failed: ${err.message}`, "error");
  } finally {
    hideActionProgress();
    setActionBusy(false);
  }
}

async function deleteSelectedEmptyFolders() {
  const paths = [...state.selectedEmptyFolders];
  if (!paths.length) return;
  const confirmed = await showConfirmModal(
    "Delete Empty Folders",
    `Permanently delete ${paths.length} empty folder(s)? This cannot be undone.`,
    "Delete Permanently"
  );
  if (!confirmed) return;
  try {
    await apiFetch("/api/actions/delete_empty", { method: "POST", body: { paths } });
    state.selectedEmptyFolders.clear();
    await fetchResults();
    showToast(`Deleted ${paths.length} empty folder(s).`, "success");
  } catch (err) {
    showToast(`Failed to delete folders: ${err.message}`, "error");
  }
}

async function fixExifDates(paths) {
  const list = Array.isArray(paths) ? paths.filter(Boolean) : [];
  if (!list.length || state.actionInProgress) return;
  try {
    setActionBusy(true);
    const res = await apiFetch("/api/actions/fix-exif-date", {
      method: "POST",
      body: { paths: list },
    });
    list.forEach((p) => inspector.exifCache?.delete(p));
    applyHistoryState(res);
    await Promise.all([fetchStatus(), fetchResults()]);
    const updated = Number(res?.updated ?? res?.processed ?? res?.fixed ?? 0);
    const skipped = Number(res?.skipped ?? 0);
    const canUndo = res?.can_undo !== false;
    if (updated > 0) {
      showToast(
        `Updated EXIF date on ${updated} file(s).${skipped > 0 ? ` (${skipped} skipped)` : ""}`,
        "success",
        canUndo ? { actionLabel: "Undo", onAction: () => runHistory("undo") } : null
      );
    } else {
      showToast(`No EXIF dates updated${skipped > 0 ? ` (${skipped} skipped)` : ""}.`, "info");
    }
  } catch (err) {
    showToast(`Fix EXIF date failed: ${err.message}`, "error");
  } finally {
    setActionBusy(false);
  }
}

async function runHistory(action) {
  if (state.actionInProgress) return;
  try {
    setActionBusy(true);
    el.btnUndo.disabled = true;
    el.btnRedo.disabled = true;
    const res = await apiFetch(`/api/actions/${action}`, { method: "POST" });
    applyHistoryState(res);
    await Promise.all([fetchStatus(), fetchResults(), fetchVaultCount()]);
    if (typeof libraryView !== "undefined" && libraryView) {
      libraryView.invalidateExifCache();
      if (state.workspace === "library") {
        await Promise.all([libraryView.queryItems(), libraryView.loadFacets()]);
        libraryView.renderInspector();
      } else {
        libraryView.markDirty();
      }
    }
    if (res && res.ok === false) {
      showToast(
        `${action === "undo" ? "Undo" : "Redo"} not available for this action (Recycle Bin moves must be restored in Windows).`,
        "warning"
      );
    } else {
      showToast(`${action === "undo" ? "Undo" : "Redo"} completed.`, "success");
    }
  } catch (err) {
    showToast(`${action} failed: ${err.message}`, "error");
    await fetchStatus();
  } finally {
    hideActionProgress();
    setActionBusy(false);
  }
}

async function copySelectedToFolder(explicitPaths = null) {
  if (state.actionInProgress) return;
  let paths = [];
  if (Array.isArray(explicitPaths) && explicitPaths.length > 0) {
    paths = explicitPaths.filter((p) => typeof p === "string" && p.trim());
  } else {
    const isSearchMode =
      state.mode === "highlights" ||
      state.mode === "keywords" ||
      state.mode === "reverse" ||
      state.mode === "all_photos";
    if (state.selectedPaths.size > 0) {
      paths = Array.from(state.selectedPaths);
    } else if (isSearchMode) {
      const seen = new Set();
      for (const s of getVisibleSets()) {
        for (const m of s.metas || []) {
          if (m?.path && !seen.has(m.path)) {
            seen.add(m.path);
            paths.push(m.path);
          }
        }
      }
    }
  }
  if (!paths.length) {
    showToast("Select one or more files first to copy them to a folder.", "info");
    return;
  }

  let dlg;
  try {
    dlg = await apiFetch("/api/dialog/folder", { method: "POST" });
  } catch (err) {
    showToast(`Folder dialog failed: ${err.message}`, "error");
    return;
  }
  if (!dlg?.path) return;

  try {
    setActionBusy(true);
    showActionProgress("copy_to_folder", 0, paths.length, 0, "");
    const res = await apiFetch("/api/actions/copy-to-folder", {
      method: "POST",
      body: {
        paths,
        target_dir: dlg.path,
        organize_by_date: false,
      },
    });
    updateUndoRedoUI(res);
    const requested = Number(res?.requested ?? paths.length);
    const copied = Number(res?.copied ?? 0);
    const skipped = Number(res?.skipped ?? Math.max(0, requested - copied));
    const warnings = Array.isArray(res?.warnings) ? res.warnings : [];
    const sidecars = Number(res?.sidecars_copied || 0);
    const sidecarSuffix = sidecars > 0 ? ` (+ ${sidecars} sidecar${sidecars === 1 ? "" : "s"})` : "";
    const dest = res?.target_dir || dlg.path;
    if (copied === 0) {
      const detail = warnings.length ? ` — ${warnings[0]}` : "";
      showToast(`No files copied (0 of ${requested})${detail}`, "error");
    } else if (skipped > 0 || warnings.length > 0) {
      const detail = warnings.length ? `: ${warnings[0]}` : "";
      showToast(`Copied ${copied} of ${requested} file(s)${sidecarSuffix} to ${dest} (${skipped} skipped${detail})`, "warning");
    } else {
      showToast(`Copied ${copied} file(s)${sidecarSuffix} to ${dest}`, "success");
    }
  } catch (err) {
    showToast(`Copy to folder failed: ${err.message}`, "error");
  } finally {
    hideActionProgress();
    setActionBusy(false);
  }
}

async function runExport(format) {
  if (!format) return;
  el.selectExport.value = "";
  if (format === "people_manager") {
    peopleManager.open();
    return;
  }
  if (format === "ocr_doc_dups") {
    openDocumentDedupModal();
    return;
  }
  if (format === "copy_selected") {
    await copySelectedToFolder();
    return;
  }
  if (format === "batch_rename") {
    const paths =
      state.selectedPaths.size > 0
        ? [...state.selectedPaths]
        : state.focusedPath
          ? [state.focusedPath]
          : [];
    batchRenameController.open(paths);
    return;
  }
  if (format === "gallery_export") {
    openSessionGalleryExport();
    return;
  }
  if (format === "consolidate") {
    openConsolidateModal();
    return;
  }
  try {
    const res = await apiFetch("/api/export", { method: "POST", body: { format } });
    showToast(res.path ? `Exported ${format.toUpperCase()} to ${res.path}` : `Exported ${format.toUpperCase()} report.`, "success");
  } catch (err) {
    showToast(`Export failed: ${err.message}`, "error");
  }
}

// ============================================================================
// Smart Consolidate Modal (Merge Best into Clean Folder)
// ============================================================================
function getSelectedConsolidateAction() {
  const checked = document.querySelector('input[name="consolidate-action"]:checked');
  return checked ? checked.value : "copy_best";
}

function resetConsolidatePreview() {
  if (el.consolidatePreview) {
    el.consolidatePreview.classList.add("hidden");
    el.consolidatePreview.innerHTML = "";
  }
  if (el.btnConsolidateRun) {
    el.btnConsolidateRun.disabled = true;
  }
}

function openConsolidateModal() {
  if (!el.consolidateModal) return;
  if (state.mode === "highlights" || state.mode === "keywords" || state.mode === "reverse") {
    showToast("Use 'Copy Selected to Folder…' in Search / Highlights mode to export chosen or all results.", "info");
    return;
  }
  if (state.mode === "empty" || !state.sets.length) {
    showToast("Run a duplicate scan first before consolidating files.", "warning");
    return;
  }
  hideContextMenu();
  closeSettingsPopover();
  resetConsolidatePreview();
  el.consolidateModal.classList.remove("hidden");
  el.consolidateTargetDir?.focus();
}

function closeConsolidateModal() {
  if (!el.consolidateModal) return;
  el.consolidateModal.classList.add("hidden");
}

async function browseConsolidateTargetDir() {
  try {
    const res = await apiFetch("/api/dialog/folder", { method: "POST" });
    if (res?.path && el.consolidateTargetDir) {
      el.consolidateTargetDir.value = res.path;
      resetConsolidatePreview();
    }
  } catch (err) {
    showToast(`Folder dialog failed: ${err.message}`, "error");
  }
}

async function previewConsolidate() {
  const targetDir = (el.consolidateTargetDir?.value || "").trim();
  if (!targetDir) {
    showToast("Please choose a target folder first.", "warning");
    el.consolidateTargetDir?.focus();
    return;
  }
  const action = getSelectedConsolidateAction();
  const organizeByDate = Boolean(el.consolidateOrganizeDate?.checked);

  try {
    el.btnConsolidatePreview.disabled = true;
    el.btnConsolidateRun.disabled = true;
    const res = await apiFetch("/api/actions/consolidate", {
      method: "POST",
      body: {
        target_dir: targetDir,
        action,
        organize_by_date: organizeByDate,
        preserve_earliest_date: Boolean(state.preserveEarliestDate),
        dry_run: true,
      },
    });

    const setsCount = Number(res.sets_count ?? 0);
    const bestCount = Number(res.best_count ?? 0);
    const dupesToVault = Number(res.dupes_to_vault ?? 0);
    const protectedSkipped = Number(res.protected_skipped ?? 0);
    const bytesToSave = Number(res.bytes_to_save ?? 0);
    const samples = Array.isArray(res.sample_destinations) ? res.sample_destinations : [];

    const samplesHtml = samples.length
      ? `
        <div class="consolidate-samples-title">Sample Destinations</div>
        <ul class="consolidate-samples">
          ${samples.slice(0, 6).map((p) => `<li title="${escapeHtml(p)}">${escapeHtml(p)}</li>`).join("")}
        </ul>
      `
      : "";

    el.consolidatePreview.innerHTML = `
      <div class="consolidate-stats-grid">
        <div class="consolidate-stat"><span>Sets</span><strong>${setsCount.toLocaleString()}</strong></div>
        <div class="consolidate-stat"><span>${action === "copy_best" ? "Best to Copy" : "Best to Move"}</span><strong>${bestCount.toLocaleString()}</strong></div>
        <div class="consolidate-stat"><span>Dupes to Vault</span><strong>${dupesToVault.toLocaleString()}</strong></div>
        <div class="consolidate-stat"><span>Space Saved</span><strong>${escapeHtml(formatBytes(bytesToSave))}</strong></div>
      </div>
      ${protectedSkipped > 0 ? `<div class="consolidate-note">${protectedSkipped} protected file(s) will be skipped.</div>` : ""}
      ${samplesHtml}
    `;
    el.consolidatePreview.classList.remove("hidden");
    el.btnConsolidateRun.disabled = bestCount === 0 && dupesToVault === 0;
  } catch (err) {
    showToast(`Consolidate preview failed: ${err.message}`, "error");
    resetConsolidatePreview();
  } finally {
    el.btnConsolidatePreview.disabled = false;
  }
}

async function runConsolidate() {
  if (state.actionInProgress) return;
  const targetDir = (el.consolidateTargetDir?.value || "").trim();
  if (!targetDir) {
    showToast("Please choose a target folder first.", "warning");
    return;
  }
  const action = getSelectedConsolidateAction();
  const organizeByDate = Boolean(el.consolidateOrganizeDate?.checked);

  try {
    setActionBusy(true);
    showActionProgress("consolidate", 0, 0, null, "");
    el.btnConsolidateRun.disabled = true;
    el.btnConsolidatePreview.disabled = true;
    const res = await apiFetch("/api/actions/consolidate", {
      method: "POST",
      body: {
        target_dir: targetDir,
        action,
        organize_by_date: organizeByDate,
        preserve_earliest_date: Boolean(state.preserveEarliestDate),
        dry_run: false,
      },
    });
    closeConsolidateModal();
    applyHistoryState(res);
    await Promise.all([fetchStatus(), fetchResults(), fetchVaultCount()]);
    if (typeof libraryView !== "undefined" && libraryView) {
      libraryView.invalidateExifCache();
      if (state.workspace === "library") {
        await Promise.all([libraryView.queryItems(), libraryView.loadFacets()]);
        libraryView.renderInspector();
      } else {
        libraryView.markDirty();
      }
    }

    const consolidated = Number(res.consolidated ?? 0);
    const vaulted = Number(res.vaulted ?? 0);
    const saved = Number(res.bytes_saved ?? 0);
    const canUndo = res?.can_undo !== false;
    const parts = [`Consolidated ${consolidated.toLocaleString()} best file(s)`];
    if (vaulted > 0) parts.push(`vaulted ${vaulted.toLocaleString()} duplicate(s)`);
    if (saved > 0) parts.push(`saved ${formatBytes(saved)}`);
    showToast(
      `${parts.join(" · ")}.`,
      "success",
      canUndo ? { actionLabel: "Undo", onAction: () => runHistory("undo") } : null
    );
  } catch (err) {
    showToast(`Consolidate failed: ${err.message}`, "error");
  } finally {
    hideActionProgress();
    setActionBusy(false);
    el.btnConsolidatePreview.disabled = false;
    el.btnConsolidateRun.disabled = false;
  }
}

// ============================================================================
// Dashboard & Vault
// ============================================================================
function selectClonedFolderRedundant(entry) {
  const paths = Array.isArray(entry?.redundant_paths) ? entry.redundant_paths : [];
  if (!paths.length) return;

  const protectedSet = new Set();
  for (const dupSet of state.sets) {
    for (const meta of dupSet.metas || []) {
      if (meta.is_protected) protectedSet.add(meta.path);
    }
  }

  let added = 0;
  for (const p of paths) {
    if (!protectedSet.has(p)) {
      state.selectedPaths.add(p);
      added++;
    }
  }
  updateSelectionUI();
  switchTab("results");
  if (virtualList.mounted) {
    renderVirtualWindow(true);
  } else if (state.viewMode === "grid") {
    renderResults();
  }
  inspector.updateSelectionButtons(state.selectedPaths);
  const folderName = String(entry.redundant_folder || "").split(/[/\\]/).filter(Boolean).pop() || entry.redundant_folder;
  showToast(`Selected ${added.toLocaleString()} redundant file(s) from "${folderName}".`, "success");
}

// Dashboard Overview, Integrity, 3-2-1 Backup & Gear — Modularized in dashboard_controller.js

function syncVaultPayload(data) {
  const items = Array.isArray(data) ? data : (data?.items || []);
  const count = typeof data?.count === "number" ? data.count : items.length;
  const totalBytes = typeof data?.total_bytes === "number"
    ? data.total_bytes
    : items.reduce((sum, it) => sum + (Number(it?.size) || 0), 0);
  return { items, count, totalBytes };
}

async function fetchVaultCount() {
  try {
    const data = await apiFetch("/api/vault");
    const { count, totalBytes } = syncVaultPayload(data);
    state.vaultTotalCount = count;
    state.vaultTotalBytes = totalBytes;
    el.badgeVault.textContent = String(count);
  } catch {
    // Ignore
  }
}

async function fetchVault() {
  try {
    const data = await apiFetch("/api/vault");
    const { items, count, totalBytes } = syncVaultPayload(data);
    state.vaultItems = items;
    state.vaultTotalCount = count;
    state.vaultTotalBytes = totalBytes;
    const validNames = new Set(items.map((i) => i.vaulted_name || i.name));
    state.selectedVaultNames.forEach((n) => {
      if (!validNames.has(n)) state.selectedVaultNames.delete(n);
    });
    el.badgeVault.textContent = String(count);
    renderVault();
  } catch (err) {
    showToast(`Failed to load vault: ${err.message}`, "error");
  }
}

function getFilteredVaultItems() {
  const q = state.vaultQuery.trim().toLowerCase();
  if (!q) return state.vaultItems;
  return state.vaultItems.filter((item) => {
    const orig = String(item.original_path || "").toLowerCase();
    const vname = String(item.vaulted_name || item.name || "").toLowerCase();
    return orig.includes(q) || vname.includes(q);
  });
}

function renderVault() {
  if (el.vaultSummaryPill) {
    el.vaultSummaryPill.textContent = `${state.vaultTotalCount.toLocaleString()} file${state.vaultTotalCount === 1 ? "" : "s"} · ${formatBytes(state.vaultTotalBytes)}`;
  }
  const filtered = getFilteredVaultItems();
  el.btnVaultRestore.disabled = state.selectedVaultNames.size === 0;
  el.btnVaultDelete.disabled = state.selectedVaultNames.size === 0;
  if (el.btnVaultEmpty) el.btnVaultEmpty.disabled = state.vaultItems.length === 0;
  if (el.btnVaultSelectAll) el.btnVaultSelectAll.disabled = filtered.length === 0;
  if (el.btnVaultDeselectAll) el.btnVaultDeselectAll.disabled = state.selectedVaultNames.size === 0;

  if (!state.vaultItems.length) {
    el.vaultList.innerHTML = `
      <div class="empty-state">
        <h3>Recovery Vault is Empty</h3>
        <p>Files moved to the Vault can be restored safely at any time.</p>
      </div>
    `;
    return;
  }

  if (!filtered.length) {
    el.vaultList.innerHTML = `
      <div class="empty-state">
        <h3>No Matching Vault Files</h3>
        <p>Try clearing or adjusting your vault filter.</p>
      </div>
    `;
    return;
  }

  el.vaultList.innerHTML = filtered
    .map((item) => {
      const name = item.vaulted_name || item.name;
      const checked = state.selectedVaultNames.has(name);
      const hasThumb = Boolean(item.is_media && item.vault_path);
      const thumbUrl = hasThumb ? `/api/thumbnail?path=${encodeURIComponent(item.vault_path)}&size=96` : "";
      const sizeStr = formatBytes(Number(item.size) || 0);
      return `
        <label class="vault-row">
          <input type="checkbox" class="file-checkbox vault-cb" data-vault-name="${escapeHtml(name)}" ${checked ? "checked" : ""} />
          <div class="vault-thumb-wrap">
            ${hasThumb ? `<img class="vault-thumb" src="${thumbUrl}" loading="lazy" alt="" data-img-fallback="next" />` : ""}
            <span class="vault-thumb-icon ${hasThumb ? "hidden" : ""}" aria-hidden="true">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
            </span>
          </div>
          <div class="file-info">
            <div class="file-top-line">
              <span class="file-name vault-file-path" title="${escapeHtml(item.original_path || name)}">${escapeHtml(item.original_path || name)}</span>
              <span class="pill pill-meta">${escapeHtml(sizeStr)}</span>
            </div>
            <div class="file-dir">Vaulted: ${escapeHtml(item.timestamp || "—")}</div>
          </div>
        </label>
      `;
    })
    .join("");

  el.vaultList.querySelectorAll(".vault-cb").forEach((cb) => {
    cb.addEventListener("change", () => {
      const n = cb.dataset.vaultName;
      if (cb.checked) state.selectedVaultNames.add(n);
      else state.selectedVaultNames.delete(n);
      el.btnVaultRestore.disabled = state.selectedVaultNames.size === 0;
      el.btnVaultDelete.disabled = state.selectedVaultNames.size === 0;
      if (el.btnVaultDeselectAll) el.btnVaultDeselectAll.disabled = state.selectedVaultNames.size === 0;
    });
  });
}

async function emptyVault() {
  if (!state.vaultItems.length) return;
  const confirmed = await showConfirmModal(
    "Empty Recovery Vault",
    `Permanently delete all ${state.vaultTotalCount.toLocaleString()} file(s) (${formatBytes(state.vaultTotalBytes)}) from the Recovery Vault? This cannot be undone.`,
    "Empty Vault"
  );
  if (!confirmed) return;
  try {
    if (el.btnVaultEmpty) el.btnVaultEmpty.disabled = true;
    const res = await apiFetch("/api/vault/empty", { method: "POST" });
    const deleted = Number(res?.deleted ?? state.vaultTotalCount);
    const freed = Number(res?.freed_bytes ?? state.vaultTotalBytes);
    state.selectedVaultNames.clear();
    await fetchVault();
    showToast(`Emptied vault (${deleted.toLocaleString()} file${deleted === 1 ? "" : "s"} · ${formatBytes(freed)} freed).`, "success");
  } catch (err) {
    showToast(`Failed to empty vault: ${err.message}`, "error");
    await fetchVault();
  }
}

// ============================================================================
// Rename Modal & Context Menu
// ============================================================================
function openRenameModal(path, prefillName = null) {
  if (!path || !el.renameModal || !el.inputRenameName) return;
  const found = findMetaAndSet(path);
  if (found?.meta?.is_protected) {
    showToast("Protected files cannot be renamed.", "warning");
    return;
  }
  state.renameTargetPath = path;
  const currentName = found?.meta?.name || String(path).split(/[/\\]/).pop() || "";
  const initialValue = prefillName !== null && prefillName !== undefined ? String(prefillName) : currentName;
  if (el.renameModalPath) {
    el.renameModalPath.textContent = path;
    el.renameModalPath.title = path;
  }
  el.inputRenameName.value = initialValue;
  hideContextMenu();
  closeSettingsPopover();
  closeCommandPalette();
  closeShortcutsModal();
  el.renameModal.classList.remove("hidden");
  el.inputRenameName.focus();
  const { stem } = splitFilenameStemExt(initialValue);
  el.inputRenameName.setSelectionRange(0, stem.length || initialValue.length);
}

function closeRenameModal() {
  if (!el.renameModal) return;
  el.renameModal.classList.add("hidden");
  state.renameTargetPath = null;
}

async function confirmRenameModal() {
  const targetPath = state.renameTargetPath;
  if (!targetPath || !el.inputRenameName) return;
  const newName = el.inputRenameName.value.trim();
  if (!newName) {
    showToast("Please enter a valid file name.", "warning");
    el.inputRenameName.focus();
    return;
  }

  try {
    if (el.btnRenameConfirm) el.btnRenameConfirm.disabled = true;
    const res = await apiFetch("/api/actions/rename", {
      method: "POST",
      body: { path: targetPath, new_name: newName },
    });
    const oldPath = res?.old_path || targetPath;
    const newPath = res?.new_path;
    const finalName = res?.new_name || newName;
    closeRenameModal();

    if (newPath && newPath !== oldPath) {
      if (state.compareAPath === oldPath) state.compareAPath = newPath;
      if (state.compareBPath === oldPath) state.compareBPath = newPath;
      if (state.focusedPath === oldPath) state.focusedPath = newPath;
      if (state.selectedPaths.has(oldPath)) {
        state.selectedPaths.delete(oldPath);
        state.selectedPaths.add(newPath);
      }
      inspector.exifCache?.delete(oldPath);
    }

    applyHistoryState(res);
    await Promise.all([fetchStatus(), fetchResults()]);

    const canUndo = res?.can_undo !== false;
    showToast(
      `Renamed to "${finalName}".`,
      "success",
      canUndo ? { actionLabel: "Undo", onAction: () => runHistory("undo") } : null
    );
  } catch (err) {
    showToast(`Rename failed: ${err.message}`, "error");
    el.inputRenameName?.focus();
  } finally {
    if (el.btnRenameConfirm) el.btnRenameConfirm.disabled = false;
  }
}

function showContextMenu(x, y, path, options = {}) {
  const source = options.source === "library" ? "library" : "session";
  const libItem = source === "library" ? (options.item || null) : null;
  state.contextPath = path;
  state.contextSource = source;
  state.contextLibraryItem = libItem;

  const found = source === "session" ? findMetaAndSet(path) : null;
  const isProtected = source === "library"
    ? Boolean(libItem?.is_protected)
    : Boolean(found?.meta?.is_protected);
  const isOffline = source === "library" && Boolean(libItem?.is_offline);
  const ext = (String(found?.meta?.name || libItem?.filename || path || "").split(".").pop() || "").toUpperCase();
  const isVideo = source === "library"
    ? (libItem?.media_type === "video" || VIDEO_EXTS.has(ext))
    : (typeof found?.meta?.duration === "number" || VIDEO_EXTS.has(ext));
  const isAudio = source === "library"
    ? (libItem?.media_type === "audio" || isAudioMeta({ path, name: libItem?.filename }))
    : (state.mode === "audio" || isAudioMeta(found?.meta));

  const openFileBtn = el.contextMenu.querySelector('[data-ctx="open-file"]');
  if (openFileBtn) openFileBtn.disabled = isOffline;
  const openFolderBtn = el.contextMenu.querySelector('[data-ctx="open-folder"]');
  if (openFolderBtn) openFolderBtn.disabled = isOffline;

  const toggleBtn = el.contextMenu.querySelector('[data-ctx="toggle-select"]');
  if (toggleBtn) {
    if (source === "library") {
      toggleBtn.disabled = false;
      toggleBtn.textContent = libItem?.is_selected ? "Remove from Selection" : "Select Photo";
    } else {
      toggleBtn.disabled = isProtected;
      toggleBtn.textContent = isProtected ? "Protected (Locked)" : "Toggle Selection";
    }
  }
  const renameBtn = el.contextMenu.querySelector('[data-ctx="rename-file"]');
  if (renameBtn) {
    renameBtn.disabled = isProtected || isOffline;
  }
  const batchRenameBtn = el.contextMenu.querySelector('[data-ctx="batch-rename"]');
  if (batchRenameBtn) {
    batchRenameBtn.disabled = isProtected || isOffline;
  }
  const fixExifBtn = el.contextMenu.querySelector('[data-ctx="fix-exif-date"]');
  if (fixExifBtn) {
    fixExifBtn.disabled = isProtected || isOffline;
  }
  const findSimBtn = el.contextMenu.querySelector('[data-ctx="find-similar"]');
  if (findSimBtn) {
    findSimBtn.disabled = isOffline || isAudio;
  }
  const autoTagBtn = el.contextMenu.querySelector('[data-ctx="auto-tag"]');
  if (autoTagBtn) {
    autoTagBtn.disabled = isProtected || isOffline || isAudio || isVideo;
  }
  const identifyFacesBtn = el.contextMenu.querySelector('[data-ctx="identify-faces"]');
  if (identifyFacesBtn) {
    identifyFacesBtn.disabled = isOffline || isAudio || isVideo;
  }
  const extractOcrBtn = el.contextMenu.querySelector('[data-ctx="extract-ocr"]');
  if (extractOcrBtn) {
    extractOcrBtn.disabled = isOffline || isAudio || isVideo;
  }
  const editXmpBtn = el.contextMenu.querySelector('[data-ctx="edit-xmp"]');
  if (editXmpBtn) {
    editXmpBtn.disabled = isProtected || isOffline || isAudio;
  }
  const vlmCaptionBtn = el.contextMenu.querySelector('[data-ctx="vlm-caption"]');
  if (vlmCaptionBtn) {
    vlmCaptionBtn.disabled = isProtected || isOffline || isAudio || isVideo;
  }
  const vlmCompareBtn = el.contextMenu.querySelector('[data-ctx="vlm-compare"]');
  if (vlmCompareBtn) {
    const selCount = source === "library" ? libraryView.selectedPaths.size : state.selectedPaths.size;
    vlmCompareBtn.disabled = isOffline || isAudio || isVideo || selCount < 2 || selCount > 8;
  }
  const addToAlbumBtn = el.contextMenu.querySelector('[data-ctx="add-to-album"]');
  if (addToAlbumBtn) {
    addToAlbumBtn.disabled = isAudio;
  }
  const exportGalleryBtn = el.contextMenu.querySelector('[data-ctx="export-gallery"]');
  if (exportGalleryBtn) {
    exportGalleryBtn.disabled = isOffline || isAudio || isVideo;
  }
  const openSurveyBtn = el.contextMenu.querySelector('[data-ctx="open-survey"]');
  if (openSurveyBtn) {
    openSurveyBtn.disabled = isOffline || isAudio || isVideo;
  }
  const toggleWinnerBtn = el.contextMenu.querySelector('[data-ctx="toggle-winner"]');
  if (toggleWinnerBtn) {
    const isMarkedWinner = Boolean(
      state.surveyWinners?.has(path) ||
        (typeof libraryView !== "undefined" && libraryView?.winnerPaths?.has(path))
    );
    toggleWinnerBtn.disabled = isAudio || isVideo;
    toggleWinnerBtn.textContent = isMarkedWinner ? "Remove ★ Winner" : "★ Mark as Winner";
  }
  const toggleLoserBtn = el.contextMenu.querySelector('[data-ctx="toggle-loser"]');
  if (toggleLoserBtn) {
    const isMarkedLoser = Boolean(
      state.surveyLosers?.has(path) ||
        (typeof libraryView !== "undefined" && libraryView?.loserPaths?.has(path))
    );
    toggleLoserBtn.disabled = isAudio || isVideo;
    toggleLoserBtn.textContent = isMarkedLoser ? "Remove Rejected" : "Mark as Rejected";
  }
  el.contextMenu.classList.remove("hidden");
  const rect = el.contextMenu.getBoundingClientRect();
  const left = Math.min(x, window.innerWidth - rect.width - 8);
  const top = Math.min(y, window.innerHeight - rect.height - 8);
  el.contextMenu.style.left = `${Math.max(8, left)}px`;
  el.contextMenu.style.top = `${Math.max(8, top)}px`;
}

function hideContextMenu() {
  el.contextMenu.classList.add("hidden");
  state.contextPath = null;
  state.contextSource = "session";
  state.contextLibraryItem = null;
}

async function identifyFacesInPhoto(path) {
  if (!path || state.actionInProgress) return;
  const basename = getFileBasename(path);
  showToast(`Identifying faces in "${basename}"…`, "info");
  setActionBusy(true);
  try {
    const res = await apiFetch("/api/people/identify-photo", {
      method: "POST",
      body: { path },
    });
    const facesDetected = Number(res?.faces_detected ?? 0);
    if (facesDetected === 0) {
      showToast(`No clear faces detected in "${basename}".`, "info");
      return;
    }

    const faces = Array.isArray(res?.faces) ? res.faces : [];
    const matchedKnown = Number(res?.matched_known ?? 0);
    const newPeople = Number(res?.new_people ?? 0);
    const highlightIds = [
      ...new Set(faces.map((f) => String(f?.person_id || "").trim()).filter(Boolean)),
    ];

    if (state.sets.length > 0) {
      await fetchResults(false);
    }
    if (state.compareSetId !== null) {
      renderActiveCompareInspector(true);
    }

    const namedMatches = [
      ...new Set(
        faces
          .filter((f) => !f?.is_new && f?.name)
          .map((f) => String(f.name).trim())
          .filter(Boolean)
      ),
    ];
    const parts = [];
    if (namedMatches.length > 0) {
      parts.push(`matched ${namedMatches.join(", ")}`);
    } else if (matchedKnown > 0) {
      parts.push(`matched ${matchedKnown} known ${matchedKnown === 1 ? "person" : "people"}`);
    }
    if (newPeople > 0) {
      parts.push(`${newPeople} new ${newPeople === 1 ? "person" : "people"}`);
    }
    const detail = parts.length ? ` (${parts.join("; ")})` : "";
    showToast(
      `Identified ${facesDetected} ${facesDetected === 1 ? "face" : "faces"} in "${basename}"${detail}.`,
      "success"
    );

    openFaceAssignModal(path, faces, Array.isArray(res?.people) ? res.people : [], highlightIds);
  } catch (err) {
    showToast(`Face identification failed: ${err.message}`, "error");
  } finally {
    setActionBusy(false);
  }
}

let _faceAssignState = { path: null, faces: [], people: [], highlightIds: [] };
let _faceAssignZoomEl = null;

function _ensureFaceAssignZoom() {
  if (_faceAssignZoomEl) return _faceAssignZoomEl;
  const pop = document.createElement("div");
  pop.className = "person-avatar-zoom-popover hidden";
  pop.setAttribute("aria-hidden", "true");
  document.body.appendChild(pop);
  _faceAssignZoomEl = pop;
  return pop;
}

function _hideFaceAssignZoom() {
  if (_faceAssignZoomEl) {
    _faceAssignZoomEl.classList.add("hidden");
  }
}

function _showFaceAssignZoom(anchorEl, zoomUrl, title, sub) {
  if (!anchorEl || !zoomUrl) return;
  const pop = _ensureFaceAssignZoom();
  pop.innerHTML = `
    <img class="person-avatar-zoom-img" src="${escapeHtml(zoomUrl)}" alt="${escapeHtml(title)}" data-img-fallback="hide" />
    <div class="person-avatar-zoom-caption">
      <div class="person-avatar-zoom-name">${escapeHtml(title)}</div>
      <div class="person-avatar-zoom-sub">${escapeHtml(sub)}</div>
    </div>
  `;
  pop.classList.remove("hidden");
  const rect = anchorEl.getBoundingClientRect();
  const popW = pop.offsetWidth || 220;
  const popH = pop.offsetHeight || 264;
  const gap = 12;
  let left = rect.right + gap;
  if (left + popW > window.innerWidth - 10) {
    left = rect.left - popW - gap;
  }
  left = Math.max(10, Math.min(left, window.innerWidth - popW - 10));
  let top = rect.top + rect.height * 0.5 - popH * 0.5;
  top = Math.max(10, Math.min(top, window.innerHeight - popH - 10));
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

function closeFaceAssignModal() {
  _hideFaceAssignZoom();
  const modal = document.getElementById("face-assign-modal");
  if (modal) modal.classList.add("hidden");
  _faceAssignState = { path: null, faces: [], people: [], highlightIds: [] };
}

function renderFaceAssignModal() {
  _hideFaceAssignZoom();
  const body = document.getElementById("face-assign-body");
  const sub = document.getElementById("face-assign-subtitle");
  if (!body) return;
  const { path, faces, people } = _faceAssignState;
  const basename = getFileBasename(path || "");
  if (sub) {
    sub.textContent = `${basename} · ${faces.length} ${faces.length === 1 ? "face" : "faces"}`;
  }
  if (!faces.length) {
    body.innerHTML = `<div class="people-empty-state"><p>All faces in this photo have been unassigned.</p></div>`;
    return;
  }

  const rowsHtml = faces
    .map((face) => {
      const fIdx = Number(face.face_index ?? 0);
      const bboxParam = Array.isArray(face.bbox) && face.bbox.length === 4 ? face.bbox.join(",") : "";
      const cropUrl = `/api/people/face-crop?path=${encodeURIComponent(path)}&bbox=${encodeURIComponent(bboxParam)}&size=144`;
      const zoomUrl = `/api/people/face-crop?path=${encodeURIComponent(path)}&bbox=${encodeURIComponent(bboxParam)}&size=224`;
      const isIgnored = Boolean(face.is_ignored) || !String(face.person_id || "").trim();
      const unassignedOpt = `<option value="__unassign__" ${isIgnored ? "selected" : ""}>&mdash; Unassigned (Remove) &mdash;</option>`;
      const optionsHtml =
        unassignedOpt +
        people
          .map((p) => {
            const sel = !isIgnored && String(p.person_id) === String(face.person_id) ? "selected" : "";
            const suffix = p.is_named ? "" : " (unnamed)";
            return `<option value="${escapeHtml(p.person_id)}" ${sel}>${escapeHtml(p.name)}${suffix} (${p.file_count})</option>`;
          })
          .join("");

      return `
        <div class="face-assign-row" data-face-index="${fIdx}">
          <div class="face-assign-thumb has-zoom" data-zoom-url="${escapeHtml(zoomUrl)}" data-zoom-title="Face #${fIdx + 1}" data-zoom-sub="${escapeHtml(isIgnored ? "Unassigned" : face.name || "Unknown")}" title="Hover to enlarge face preview">
            <img src="${escapeHtml(cropUrl)}" alt="Face ${fIdx + 1}" data-img-fallback="hide" />
          </div>
          <div class="face-assign-controls">
            <div class="face-assign-row-head">
              <span class="face-assign-label">Face #${fIdx + 1}</span>
              <span class="pill ${face.is_named ? "pill-meta" : ""}">${escapeHtml(isIgnored ? "Unassigned" : face.name || "Unknown")}</span>
            </div>
            <div class="face-assign-inputs">
              <select class="select-input select-compact face-assign-select" data-assign-select="${fIdx}" aria-label="Select person for face ${fIdx + 1}">
                ${optionsHtml}
                <option value="__new__">+ Create New Person&hellip;</option>
              </select>
              <input type="text" class="input-text input-compact face-assign-new-name hidden" data-assign-new-name="${fIdx}" placeholder="Enter new person name&hellip;" maxlength="80" />
            </div>
            <div class="face-assign-actions">
              <button type="button" class="btn btn-primary btn-xs" data-assign-save="${fIdx}" title="Assign this face and add a dedicated multi-prototype sub-centroid for this angle, lighting, or age so one correction improves future recognition immediately">Save &amp; Train</button>
              <button type="button" class="btn btn-ghost btn-xs" data-assign-remove="${fIdx}" ${isIgnored ? "disabled" : ""} title="Remove &amp; ignore this face so it is not automatically re-assigned">Remove</button>
            </div>
          </div>
        </div>
      `;
    })
    .join("");

  body.innerHTML = `<div class="face-assign-list">${rowsHtml}</div>`;

  body.querySelectorAll("[data-assign-select]").forEach((sel) => {
    sel.addEventListener("change", () => {
      const fIdx = sel.dataset.assignSelect;
      const inp = body.querySelector(`[data-assign-new-name="${fIdx}"]`);
      if (!inp) return;
      const isNew = sel.value === "__new__";
      inp.classList.toggle("hidden", !isNew);
      if (isNew) inp.focus();
    });
  });

  body.querySelectorAll("[data-assign-new-name]").forEach((inp) => {
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        const fIdx = Number(inp.dataset.assignNewName);
        body.querySelector(`[data-assign-save="${fIdx}"]`)?.click();
      }
    });
  });

  const syncReviewOverlayPeople = () => {
    if (!reviewOverlay?.isOpen) return;
    const updatedPeopleForPhoto = (_faceAssignState.faces || [])
      .filter((f) => f && !f.is_ignored && String(f.person_id || "").trim())
      .map((f) => ({
        person_id: f.person_id,
        name: f.name,
        is_named: Boolean(f.is_named),
        is_priority: Boolean(f.is_priority),
        face_index: f.face_index,
        bbox: f.bbox,
      }));
    reviewOverlay.updatePhotoPeople(path, updatedPeopleForPhoto);
  };

  body.querySelectorAll("[data-assign-save]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const fIdx = Number(btn.dataset.assignSave);
      const sel = body.querySelector(`[data-assign-select="${fIdx}"]`);
      const inp = body.querySelector(`[data-assign-new-name="${fIdx}"]`);
      if (!sel) return;
      const isNew = sel.value === "__new__";
      const isUnassign = sel.value === "__unassign__" || !String(sel.value || "").trim();
      if (isUnassign) {
        btn.disabled = true;
        const propagateSimilarUnassign = Boolean(document.getElementById("chk-face-assign-propagate")?.checked);
        try {
          const res = await apiFetch("/api/people/unassign", {
            method: "POST",
            body: { path, face_index: fIdx, propagate_similar: propagateSimilarUnassign },
          });
          const propRemoved = Number(res?.propagated_count ?? 0);
          if (Array.isArray(res?.people)) {
            _faceAssignState.people = res.people;
          }
          const targetFace = _faceAssignState.faces.find((f) => Number(f.face_index) === fIdx);
          if (targetFace) {
            targetFace.person_id = "";
            targetFace.name = "Unassigned";
            targetFace.is_named = false;
            targetFace.is_priority = false;
            targetFace.is_ignored = true;
          }
          renderFaceAssignModal();
          syncReviewOverlayPeople();
          const rmSuffix = propRemoved > 0 ? ` (+${propRemoved} similar ${propRemoved === 1 ? "face" : "faces"} removed)` : "";
          showToast(`Removed assignment for Face #${fIdx + 1}${rmSuffix}.`, "info");
          if (state.sets.length > 0) await fetchResults(false);
          if (state.compareSetId !== null) renderActiveCompareInspector(true);
          if (typeof libraryView !== "undefined" && libraryView) {
            if (state.workspace === "library") {
              await Promise.all([libraryView.loadFacets(), libraryView.queryItems()]);
            } else {
              libraryView.markDirty();
            }
          }
        } catch (err) {
          showToast(`Failed to remove face: ${err.message}`, "error");
          btn.disabled = false;
        }
        return;
      }
      const newName = isNew ? String(inp?.value || "").trim() : "";
      if (isNew && !newName) {
        showToast("Please enter a name for the new person.", "warning");
        inp?.focus();
        return;
      }
      btn.disabled = true;
      const propagateSimilar = Boolean(document.getElementById("chk-face-assign-propagate")?.checked);
      try {
        const res = await apiFetch("/api/people/assign", {
          method: "POST",
          body: isNew
            ? { path, face_index: fIdx, new_person_name: newName, propagate_similar: propagateSimilar }
            : { path, face_index: fIdx, person_id: sel.value, propagate_similar: propagateSimilar },
        });
        const updatedPerson = res?.person;
        const propagatedCount = Number(res?.propagated_count ?? 0);
        if (Array.isArray(res?.people)) {
          _faceAssignState.people = res.people;
        }
        const targetFace = _faceAssignState.faces.find((f) => Number(f.face_index) === fIdx);
        if (targetFace && updatedPerson) {
          targetFace.person_id = updatedPerson.person_id;
          targetFace.name = updatedPerson.name;
          targetFace.is_named = Boolean(updatedPerson.is_named);
          targetFace.is_priority = Boolean(updatedPerson.is_priority);
          targetFace.is_new = false;
          targetFace.is_ignored = false;
        }
        renderFaceAssignModal();
        syncReviewOverlayPeople();
        const propSuffix =
          propagatedCount > 0
            ? ` (+${propagatedCount} similar ${propagatedCount === 1 ? "face" : "faces"} updated)`
            : "";
        showToast(`Trained "${updatedPerson?.name || "person"}" with Face #${fIdx + 1}${propSuffix}.`, "success");
        if (state.sets.length > 0) await fetchResults(false);
        if (state.compareSetId !== null) renderActiveCompareInspector(true);
        if (typeof libraryView !== "undefined" && libraryView) {
          if (state.workspace === "library") {
            await Promise.all([libraryView.loadFacets(), libraryView.queryItems()]);
          } else {
            libraryView.markDirty();
          }
        }
      } catch (err) {
        showToast(`Failed to assign face: ${err.message}`, "error");
        btn.disabled = false;
      }
    });
  });

  body.querySelectorAll(".face-assign-thumb.has-zoom[data-zoom-url]").forEach((thumbEl) => {
    thumbEl.addEventListener("mouseenter", () => {
      _showFaceAssignZoom(
        thumbEl,
        thumbEl.dataset.zoomUrl,
        thumbEl.dataset.zoomTitle || "Face",
        thumbEl.dataset.zoomSub || ""
      );
    });
    thumbEl.addEventListener("mouseleave", _hideFaceAssignZoom);
  });

  body.querySelectorAll("[data-assign-remove]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const fIdx = Number(btn.dataset.assignRemove);
      btn.disabled = true;
      const propagateSimilarRm = Boolean(document.getElementById("chk-face-assign-propagate")?.checked);
      try {
        const res = await apiFetch("/api/people/unassign", {
          method: "POST",
          body: { path, face_index: fIdx, propagate_similar: propagateSimilarRm },
        });
        const propRemoved = Number(res?.propagated_count ?? 0);
        if (Array.isArray(res?.people)) {
          _faceAssignState.people = res.people;
        }
        const targetFace = _faceAssignState.faces.find((f) => Number(f.face_index) === fIdx);
        if (targetFace) {
          targetFace.person_id = "";
          targetFace.name = "Unassigned";
          targetFace.is_named = false;
          targetFace.is_priority = false;
          targetFace.is_ignored = true;
        }
        renderFaceAssignModal();
        syncReviewOverlayPeople();
        const rmSuffix = propRemoved > 0 ? ` (+${propRemoved} similar ${propRemoved === 1 ? "face" : "faces"} removed)` : "";
        showToast(`Removed assignment for Face #${fIdx + 1}${rmSuffix}.`, "info");
        if (state.sets.length > 0) await fetchResults(false);
        if (state.compareSetId !== null) renderActiveCompareInspector(true);
        if (typeof libraryView !== "undefined" && libraryView) {
          if (state.workspace === "library") {
            await Promise.all([libraryView.loadFacets(), libraryView.queryItems()]);
          } else {
            libraryView.markDirty();
          }
        }
      } catch (err) {
        showToast(`Failed to remove face: ${err.message}`, "error");
        btn.disabled = false;
      }
    });
  });
}

function openFaceAssignModal(path, faces, people, highlightIds = []) {
  const modal = document.getElementById("face-assign-modal");
  if (!modal) {
    peopleManager.open({ highlightIds });
    return;
  }
  _faceAssignState = {
    path,
    faces: faces.map((f) => ({ ...f })),
    people: Array.isArray(people) ? people : [],
    highlightIds: Array.isArray(highlightIds) ? highlightIds : [],
  };
  if (!modal.dataset.bound) {
    modal.dataset.bound = "1";
    document.getElementById("btn-face-assign-close-x")?.addEventListener("click", closeFaceAssignModal);
    document.getElementById("btn-face-assign-close")?.addEventListener("click", closeFaceAssignModal);
    document.getElementById("btn-face-assign-open-people")?.addEventListener("click", () => {
      const ids = [..._faceAssignState.highlightIds];
      closeFaceAssignModal();
      peopleManager.open({ highlightIds: ids });
    });
    modal.addEventListener("click", (e) => {
      if (e.target === modal) closeFaceAssignModal();
    });
    document.getElementById("face-assign-body")?.addEventListener("scroll", _hideFaceAssignZoom, { passive: true });
  }
  renderFaceAssignModal();
  modal.classList.remove("hidden");
}

function renderInspectorOcrBoxes() {
  const overlay = document.getElementById("inspector-ocr-overlay");
  if (!overlay) return;
  const boxes = Array.isArray(state.inspectorOcrBoxes) ? state.inspectorOcrBoxes : [];
  const show = Boolean(state.inspectorOcrBoxesVisible && boxes.length > 0);
  overlay.classList.toggle("hidden", !show);
  if (!show) {
    overlay.innerHTML = "";
    return;
  }
  // Align overlay to the rendered image stage
  const stage = overlay.closest(".sbs-img-stage");
  const img = stage?.querySelector("img.zoomable-img");
  if (stage && img && img.naturalWidth > 0 && img.naturalHeight > 0) {
    const stageRect = stage.getBoundingClientRect();
    const scale = Math.min(stageRect.width / img.naturalWidth, stageRect.height / img.naturalHeight);
    const drawW = img.naturalWidth * scale;
    const drawH = img.naturalHeight * scale;
    const offX = (stageRect.width - drawW) / 2;
    const offY = (stageRect.height - drawH) / 2;
    overlay.style.left = `${offX}px`;
    overlay.style.top = `${offY}px`;
    overlay.style.width = `${drawW}px`;
    overlay.style.height = `${drawH}px`;
  } else {
    overlay.style.left = "0";
    overlay.style.top = "0";
    overlay.style.width = "100%";
    overlay.style.height = "100%";
  }
  overlay.innerHTML = boxes
    .map((b) => {
      const bbox = Array.isArray(b?.bbox) ? b.bbox : null;
      if (!bbox || bbox.length !== 4) return "";
      const [x, y, w, h] = bbox.map(Number);
      if (![x, y, w, h].every(Number.isFinite) || w <= 0 || h <= 0) return "";
      const txt = String(b?.text || "").trim();
      const conf = Number.isFinite(Number(b?.conf)) ? ` (${Math.round(Number(b.conf) * 100)}%)` : "";
      return `<div class="ocr-bbox-rect" style="left:${(x * 100).toFixed(2)}%;top:${(y * 100).toFixed(2)}%;width:${(w * 100).toFixed(2)}%;height:${(h * 100).toFixed(2)}%" title="${escapeHtml(txt + conf)}"></div>`;
    })
    .join("");
}

function resetInspectorOcr(hidePanel = false) {
  state.inspectorOcrPath = null;
  state.inspectorOcrText = "";
  state.inspectorOcrBoxes = [];
  state.inspectorOcrBoxesVisible = false;
  if (el.inspectorOcrText) el.inspectorOcrText.textContent = "";
  if (el.inspectorOcrMeta) el.inspectorOcrMeta.textContent = "";
  if (el.btnInspectorOcrCopy) el.btnInspectorOcrCopy.disabled = true;
  if (el.btnInspectorOcrBoxes) {
    el.btnInspectorOcrBoxes.disabled = true;
    el.btnInspectorOcrBoxes.setAttribute("aria-pressed", "false");
    el.btnInspectorOcrBoxes.classList.remove("active");
  }
  if (hidePanel) {
    el.inspectorOcrPanel?.classList.add("hidden");
  }
  renderInspectorOcrBoxes();
}

async function runInspectorOcr(path, { force = false, openPanel = true, fromLibrary = false } = {}) {
  const targetPath = path || state.focusedPath || state.compareBPath || state.compareAPath;
  if (!targetPath || state.inspectorOcrBusy) {
    if (!targetPath) showToast("Select a photo first to extract OCR text.", "info");
    return;
  }
  const basename = getFileBasename(targetPath);
  state.inspectorOcrBusy = true;
  if (el.btnInspectorOcr) {
    el.btnInspectorOcr.disabled = true;
    el.btnInspectorOcr.textContent = "Extracting…";
  }
  if (openPanel && !fromLibrary && el.inspectorOcrPanel) {
    el.inspectorOcrPanel.classList.remove("hidden");
    if (el.inspectorOcrMeta) el.inspectorOcrMeta.textContent = "Running offline OCR…";
    if (el.inspectorOcrText) el.inspectorOcrText.textContent = "";
  }
  try {
    const res = await apiFetch("/api/ocr/extract", {
      method: "POST",
      body: { path: targetPath, force: Boolean(force) },
    });
    const text = String(res?.text || "").trim();
    const boxes = Array.isArray(res?.boxes) ? res.boxes : [];
    const wordCount = Number(res?.word_count ?? (text ? text.split(/\s+/).length : 0));
    const engine = String(res?.engine || "ocr");

    if (fromLibrary) {
      if (text) {
        await copyToClipboard(text);
        const snippet = text.length > 90 ? `${text.slice(0, 90)}…` : text;
        showToast(`OCR (${wordCount} words · ${engine}) copied: "${snippet}"`, "success");
      } else {
        showToast(`No text detected in "${basename}" (${engine}).`, "info");
      }
      if (state.workspace === "library") {
        libraryView.queryItems();
      }
      return;
    }

    state.inspectorOcrPath = targetPath;
    state.inspectorOcrText = text;
    state.inspectorOcrBoxes = boxes;

    if (el.inspectorOcrPanel && openPanel) {
      el.inspectorOcrPanel.classList.remove("hidden");
    }
    if (el.inspectorOcrMeta) {
      el.inspectorOcrMeta.textContent = `${wordCount} word${wordCount === 1 ? "" : "s"} · ${engine}`;
    }
    if (el.inspectorOcrText) {
      el.inspectorOcrText.textContent = text || "No text detected in this photo.";
    }
    if (el.btnInspectorOcrCopy) {
      el.btnInspectorOcrCopy.disabled = !text;
    }
    if (el.btnInspectorOcrBoxes) {
      el.btnInspectorOcrBoxes.disabled = boxes.length === 0;
    }
    renderInspectorOcrBoxes();
  } catch (err) {
    if (el.inspectorOcrMeta && !fromLibrary) el.inspectorOcrMeta.textContent = "OCR failed";
    showToast(`OCR extraction failed: ${err.message}`, "error");
  } finally {
    state.inspectorOcrBusy = false;
    if (el.btnInspectorOcr) {
      el.btnInspectorOcr.disabled = false;
      el.btnInspectorOcr.textContent = "Extract OCR";
    }
  }
}

function closeDocumentDedupModal() {
  el.ocrDocModal?.classList.add("hidden");
}

async function openDocumentDedupModal() {
  if (!el.ocrDocModal || !el.ocrDocModalBody) return;
  const paths = [];
  const seen = new Set();
  const pushImg = (p, meta) => {
    if (!p || seen.has(p)) return;
    const ext = (String(meta?.name || p).split(".").pop() || "").toUpperCase();
    if (isAudioMeta(meta) || typeof meta?.duration === "number" || VIDEO_EXTS.has(ext)) return;
    seen.add(p);
    paths.push(p);
  };

  if (state.workspace === "library") {
    const libPaths = libraryView.selectedPaths.size > 0
      ? [...libraryView.selectedPaths]
      : libraryView.items.filter((it) => it?.path && !it.is_offline).map((it) => it.path);
    for (const p of libPaths) pushImg(p, null);
  } else if (state.selectedPaths.size >= 2) {
    for (const p of state.selectedPaths) pushImg(p, findMetaAndSet(p)?.meta);
  } else {
    for (const s of state.sets) {
      for (const m of s.metas || []) pushImg(m.path, m);
    }
  }

  if (paths.length < 2) {
    showToast("Need at least 2 photos in the active scan or Library to detect duplicate documents.", "info");
    return;
  }

  el.ocrDocModal.classList.remove("hidden");
  if (el.ocrDocSummaryPill) el.ocrDocSummaryPill.textContent = "Scanning…";
  el.ocrDocModalBody.innerHTML = `<div class="empty-state compact"><p>Comparing OCR text across ${paths.length.toLocaleString()} photo(s)&hellip;</p></div>`;

  try {
    const res = await apiFetch("/api/ocr/document-dups", {
      method: "POST",
      body: { paths, min_jaccard: 0.55 },
    });
    const sets = Array.isArray(res?.sets) ? res.sets : [];
    const scanned = Number(res?.scanned ?? paths.length);
    if (el.ocrDocSummaryPill) {
      el.ocrDocSummaryPill.textContent = `${sets.length} group${sets.length === 1 ? "" : "s"} · ${scanned} scanned`;
    }
    if (!sets.length) {
      el.ocrDocModalBody.innerHTML = `
        <div class="empty-state compact">
          <h3>No Duplicate Documents Found</h3>
          <p>Scanned ${scanned.toLocaleString()} photo(s). Tip: run <strong>Scan OCR</strong> in Library or extract OCR on document photos first.</p>
        </div>
      `;
      return;
    }

    el.ocrDocModalBody.innerHTML = sets
      .map((grp, idx) => {
        const gPaths = Array.isArray(grp.paths) ? grp.paths : [];
        const scores = Array.isArray(grp.similarity_scores) ? grp.similarity_scores : [];
        const terms = Array.isArray(grp.shared_terms) ? grp.shared_terms.slice(0, 8) : [];
        const avgSim = scores.length
          ? Math.round((scores.reduce((a, b) => a + Number(b || 0), 0) / scores.length) * 100)
          : 0;
        const thumbsHtml = gPaths
          .map((p, ti) => {
            const tileUrl = `/api/survey/tile?path=${encodeURIComponent(p)}&size=240`;
            const name = getFileBasename(p);
            const scoreBadge =
              typeof scores[ti] === "number" ? `<span class="pill pill-sim">${Math.round(scores[ti] * 100)}%</span>` : "";
            return `
              <div class="ocr-doc-thumb-card" title="${escapeHtml(p)}">
                <div class="ocr-doc-thumb-wrap">
                  <img class="ocr-doc-thumb-img" src="${escapeHtml(tileUrl)}" loading="lazy" alt="${escapeHtml(name)}" data-img-fallback="hide" />
                </div>
                <div class="ocr-doc-thumb-foot">
                  <span class="ocr-doc-thumb-name">${escapeHtml(name)}</span>
                  ${scoreBadge}
                </div>
              </div>
            `;
          })
          .join("");
        const termsHtml = terms.length
          ? `<div class="ocr-doc-terms">${terms.map((t) => `<span class="pill pill-meta">${escapeHtml(t)}</span>`).join("")}</div>`
          : "";
        return `
          <div class="ocr-doc-group" data-doc-group-idx="${idx}">
            <div class="ocr-doc-group-head">
              <div class="ocr-doc-group-title">
                <strong>Document Group ${idx + 1}</strong>
                <span class="pill pill-meta">${gPaths.length} docs</span>
                ${avgSim > 0 ? `<span class="pill pill-sim">${avgSim}% text match</span>` : ""}
              </div>
              <div class="ocr-doc-group-actions">
                <button type="button" class="btn btn-primary btn-xs" data-ocr-doc-survey="${idx}">Open in Survey</button>
                <button type="button" class="btn btn-secondary btn-xs" data-ocr-doc-select="${idx}" ${gPaths.length < 2 ? "disabled" : ""}>Select Dupes</button>
              </div>
            </div>
            ${termsHtml}
            <div class="ocr-doc-thumbs">${thumbsHtml}</div>
          </div>
        `;
      })
      .join("");

    el.ocrDocModalBody.querySelectorAll("[data-ocr-doc-survey]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const g = sets[Number(btn.dataset.ocrDocSurvey)];
        if (g?.paths?.length) {
          closeDocumentDedupModal();
          openSurveyMode(g.paths, `Document Group (${g.paths.length} docs)`);
        }
      });
    });

    el.ocrDocModalBody.querySelectorAll("[data-ocr-doc-select]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const g = sets[Number(btn.dataset.ocrDocSelect)];
        if (!g?.paths || g.paths.length < 2) return;
        let selected = 0;
        for (const p of g.paths.slice(1)) {
          const found = findMetaAndSet(p);
          if (found?.meta?.is_protected) continue;
          if (state.workspace === "library") {
            libraryView.selectedPaths.add(p);
          } else {
            state.selectedPaths.add(p);
          }
          selected++;
        }
        if (state.workspace === "library") {
          libraryView.renderGrid();
          libraryView.renderStatusBar();
        } else {
          renderResults();
          updateSelectionUI();
        }
        showToast(`Selected ${selected} duplicate document(s) (kept first copy).`, "success");
      });
    });
  } catch (err) {
    if (el.ocrDocSummaryPill) el.ocrDocSummaryPill.textContent = "Error";
    el.ocrDocModalBody.innerHTML = `<div class="empty-state compact"><h3>Document Dedup Failed</h3><p>${escapeHtml(err.message)}</p></div>`;
    showToast(`Document deduplication failed: ${err.message}`, "error");
  }
}

function formatVideoTsLabel(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

async function grabVideoFrame(path, timestampSec, btnEl = null) {
  if (!path) return;
  const ts = Math.max(0, Number(timestampSec) || 0);
  const prevText = btnEl ? btnEl.textContent : "";
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = "Saving…";
  }
  try {
    const res = await apiFetch("/api/video/grab-frame", {
      method: "POST",
      body: { path, timestamp_sec: ts },
    });
    const fname = res?.filename || getFileBasename(res?.saved_path || "frame.jpg");
    const tsLbl = formatVideoTsLabel(res?.timestamp_sec ?? ts);
    showToast(`Saved frame: ${fname} @ ${tsLbl}`, "success");
  } catch (err) {
    showToast(`Frame grab failed: ${err.message}`, "error");
  } finally {
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.textContent = prevText || "Save Frame as JPG";
    }
  }
}

function closeLibraryVideoModal() {
  if (el.libVideoPlayer) {
    el.libVideoPlayer.pause();
    el.libVideoPlayer.removeAttribute("src");
    el.libVideoPlayer.load();
  }
  state.libVideoPath = null;
  el.libVideoModal?.classList.add("hidden");
}

function openLibraryVideoModal(item) {
  if (!el.libVideoModal || !el.libVideoPlayer || !item?.path) return;
  const path = String(item.path);
  const name = item.name || getFileBasename(path);
  const startSec =
    typeof item.matched_timestamp_sec === "number" && Number.isFinite(item.matched_timestamp_sec)
      ? Math.max(0, item.matched_timestamp_sec)
      : 0;
  state.libVideoPath = path;
  if (el.libVideoModalTitle) el.libVideoModalTitle.textContent = name;
  if (el.libVideoTsPill) el.libVideoTsPill.textContent = formatVideoTsLabel(startSec);
  el.libVideoModal.classList.remove("hidden");

  const mediaUrl = `/api/media?path=${encodeURIComponent(path)}`;
  el.libVideoPlayer.src = mediaUrl;
  const onMeta = () => {
    if (startSec > 0 && Number.isFinite(el.libVideoPlayer.duration)) {
      el.libVideoPlayer.currentTime = Math.min(startSec, Math.max(0, el.libVideoPlayer.duration - 0.1));
    }
    el.libVideoPlayer.play().catch(() => {});
  };
  el.libVideoPlayer.addEventListener("loadedmetadata", onMeta, { once: true });
}

// ============================================================================
// Unified Header Background-Job Pill (v9.5.0 Step 1)
// ============================================================================
let _headerJobTimer = null;
let _activeHeaderJob = null;

async function pollHeaderJobs() {
  clearTimeout(_headerJobTimer);
  _headerJobTimer = null;
  if (typeof document !== "undefined" && document.hidden) {
    return;
  }
  let nextDelayMs = 6000;
  try {
    const data = await apiFetch("/api/jobs/status");
    const jobs = Array.isArray(data?.jobs) ? data.jobs : [];
    const active = Boolean(data?.active) && jobs.length > 0;
    if (active) {
      const primary = jobs[0];
      _activeHeaderJob = primary;
      const proc = Number(primary?.processed ?? 0);
      const tot = Number(primary?.total ?? 0);
      const progressText = tot > 0 ? ` ${proc}/${tot}` : proc > 0 ? ` ${proc}` : "";
      const extraText = jobs.length > 1 ? ` (+${jobs.length - 1})` : "";
      if (el.headerJobLabel) {
        el.headerJobLabel.textContent = `${primary?.label || "Working"}${progressText}${extraText}`;
      }
      if (el.btnHeaderJobCancel) {
        el.btnHeaderJobCancel.classList.toggle("hidden", !(primary?.cancellable && primary?.cancel_url));
      }
      el.headerJobPill?.classList.remove("hidden");
      nextDelayMs = 1500;
    } else {
      _activeHeaderJob = null;
      el.headerJobPill?.classList.add("hidden");
      nextDelayMs = 6000;
    }
  } catch {
    _activeHeaderJob = null;
    el.headerJobPill?.classList.add("hidden");
    nextDelayMs = 6000;
  }
  if (typeof document === "undefined" || !document.hidden) {
    _headerJobTimer = setTimeout(pollHeaderJobs, nextDelayMs);
  }
}

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      clearTimeout(_headerJobTimer);
      _headerJobTimer = null;
    } else {
      pollHeaderJobs();
    }
  });
}

// Reverse Face Search, Albums Modal & XMP Editor — Modularized in
// reverse_face.js, albums_modal.js, xmp_editor.js

// ============================================================================
// Command Palette (Ctrl+K)
// ============================================================================
function openReviewMode() {
  if (state.mode === "empty" || !state.sets.length) return;
  const visible = getVisibleSets();
  const reviewSets = visible.length ? visible : state.sets;
  let startIdx = 0;
  if (state.focusedPath) {
    const idx = reviewSets.findIndex((s) => s.metas.some((m) => m.path === state.focusedPath));
    if (idx >= 0) startIdx = idx;
  }
  const initialCompare = state.compareSetId !== null
    ? { setId: state.compareSetId, pathA: state.compareAPath, pathB: state.compareBPath }
    : null;
  const isSearchMode =
    state.mode === "highlights" ||
    state.mode === "keywords" ||
    state.mode === "reverse" ||
    state.mode === "all_photos";
  reviewOverlay.open(reviewSets, startIdx, initialCompare, {
    defaultAction: state.defaultAction === "vault" ? "vault" : "trash",
    singleImageMode: isSearchMode,
    focusedPath: state.focusedPath || null,
    rejectedPaths: [...(state.surveyLosers || [])],
  });
}

const SURVEY_OUTCOMES_STORAGE_KEY = "dupfinder_survey_outcomes_v1";
const SURVEY_OUTCOMES_MAX_PATHS = 5000;
let _surveyMarksSaveTimer = null;

function _cleanMarkList(list) {
  return (Array.isArray(list) ? list : [])
    .map((p) => String(p || ""))
    .filter(Boolean)
    .slice(-SURVEY_OUTCOMES_MAX_PATHS);
}

// Fast local cache only. The authoritative copy lives server-side (GET/PUT /api/survey/marks)
// because the app picks a random localhost port per launch, so localStorage does not survive restarts.
function loadPersistedSurveyOutcomes() {
  try {
    const raw = localStorage.getItem(SURVEY_OUTCOMES_STORAGE_KEY);
    if (!raw) return { winners: [], losers: [] };
    const parsed = JSON.parse(raw);
    return { winners: _cleanMarkList(parsed?.winners), losers: _cleanMarkList(parsed?.losers) };
  } catch {
    return { winners: [], losers: [] };
  }
}

function _collectSurveyOutcomes() {
  const wSet = new Set(state.surveyWinners || []);
  const lSet = new Set(state.surveyLosers || []);
  if (typeof libraryView !== "undefined" && libraryView) {
    for (const p of libraryView.winnerPaths || []) wSet.add(p);
    for (const p of libraryView.loserPaths || []) lSet.add(p);
  }
  for (const w of wSet) lSet.delete(w);
  return {
    winners: [...wSet].slice(-SURVEY_OUTCOMES_MAX_PATHS),
    losers: [...lSet].slice(-SURVEY_OUTCOMES_MAX_PATHS),
  };
}

function _saveSurveyMarksToServer(payload) {
  return apiFetch("/api/survey/marks", { method: "PUT", body: payload }).catch((err) => {
    console.warn("Saving survey marks to server failed:", err);
  });
}

function persistSurveyOutcomes() {
  const payload = _collectSurveyOutcomes();
  try {
    if (payload.winners.length === 0 && payload.losers.length === 0) {
      localStorage.removeItem(SURVEY_OUTCOMES_STORAGE_KEY);
    } else {
      localStorage.setItem(SURVEY_OUTCOMES_STORAGE_KEY, JSON.stringify(payload));
    }
  } catch {
    // Storage quota or private browsing — server copy below is authoritative anyway
  }
  // Debounce server writes so rapid knockouts collapse into one request
  if (_surveyMarksSaveTimer) clearTimeout(_surveyMarksSaveTimer);
  _surveyMarksSaveTimer = setTimeout(() => {
    _surveyMarksSaveTimer = null;
    _saveSurveyMarksToServer(_collectSurveyOutcomes());
  }, 300);
}

function _applySurveyOutcomeSets(winners, losers) {
  state.surveyWinners = new Set(winners);
  state.surveyLosers = new Set(losers);
  if (typeof libraryView !== "undefined" && libraryView) {
    libraryView.winnerPaths = new Set(winners);
    libraryView.loserPaths = new Set(losers);
  }
}

async function hydrateSurveyOutcomesFromServer() {
  let server;
  try {
    server = await apiFetch("/api/survey/marks");
  } catch (err) {
    console.warn("Loading survey marks from server failed:", err);
    return;
  }
  const sWinners = _cleanMarkList(server?.winners);
  const sLosers = _cleanMarkList(server?.losers);
  if (sWinners.length === 0 && sLosers.length === 0) {
    // One-time migration: push any marks still cached in this browser profile to the server
    const local = _collectSurveyOutcomes();
    if (local.winners.length || local.losers.length) {
      await _saveSurveyMarksToServer(local);
    }
    return;
  }
  _applySurveyOutcomeSets(sWinners, sLosers);
  try {
    localStorage.setItem(SURVEY_OUTCOMES_STORAGE_KEY, JSON.stringify({ winners: sWinners, losers: sLosers }));
  } catch {
    // ignore
  }
  if (state.sets.length > 0) {
    renderResults();
    updateSelectionUI();
  }
  if (typeof libraryView !== "undefined" && libraryView?.items?.length > 0) {
    libraryView.renderGrid();
    libraryView.renderStatusBar();
  }
}

function _toggleSurveyMark(kind, path) {
  if (!path) return;
  if (!state.surveyWinners) state.surveyWinners = new Set();
  if (!state.surveyLosers) state.surveyLosers = new Set();
  const isWinner = kind === "winner";
  const hasLib = typeof libraryView !== "undefined" && libraryView;
  const wasMarked = isWinner
    ? Boolean(state.surveyWinners.has(path) || (hasLib && libraryView.winnerPaths?.has(path)))
    : Boolean(state.surveyLosers.has(path) || (hasLib && libraryView.loserPaths?.has(path)));

  if (isWinner) {
    if (wasMarked) {
      state.surveyWinners.delete(path);
      if (hasLib && libraryView.winnerPaths) libraryView.winnerPaths.delete(path);
    } else {
      state.surveyWinners.add(path);
      state.surveyLosers.delete(path);
      state.selectedPaths.delete(path);
      if (hasLib) {
        libraryView.winnerPaths?.add(path);
        libraryView.loserPaths?.delete(path);
        libraryView.selectedPaths?.delete(path);
      }
    }
  } else {
    if (wasMarked) {
      state.surveyLosers.delete(path);
      state.selectedPaths.delete(path);
      if (hasLib) {
        libraryView.loserPaths?.delete(path);
        libraryView.selectedPaths?.delete(path);
      }
    } else {
      state.surveyLosers.add(path);
      state.surveyWinners.delete(path);
      if (hasLib) {
        libraryView.loserPaths?.add(path);
        libraryView.winnerPaths?.delete(path);
      }
    }
  }

  persistSurveyOutcomes();

  if (state.sets.length > 0) {
    renderResults();
    updateSelectionUI();
  }
  if (hasLib) {
    if (libraryView.filters?.survey_mark === kind && wasMarked) {
      libraryView.loadFacets();
      libraryView.queryItems();
    } else if (libraryView.items?.length > 0) {
      libraryView.renderGrid();
      libraryView.renderStatusBar();
      libraryView.renderFacets();
    } else {
      libraryView.renderFacets();
    }
  }
  const base = getFileBasename(path);
  const msg = isWinner
    ? (wasMarked ? `Removed ★ Winner: ${base}` : `★ Marked as Winner: ${base}`)
    : (wasMarked ? `Removed Rejected: ${base}` : `Marked as Rejected: ${base}`);
  showToast(msg, wasMarked ? "info" : (isWinner ? "success" : "info"));
}

function toggleWinnerMark(path) {
  _toggleSurveyMark("winner", path);
}

function toggleLoserMark(path) {
  _toggleSurveyMark("loser", path);
}

function clearSurveyOutcomes() {
  if (state.surveyWinners) state.surveyWinners.clear();
  if (state.surveyLosers) state.surveyLosers.clear();
  if (typeof libraryView !== "undefined" && libraryView) {
    libraryView.winnerPaths.clear();
    libraryView.loserPaths.clear();
    if (libraryView.items.length > 0) {
      libraryView.renderGrid();
      libraryView.renderStatusBar();
    } else if (libraryView.el?.statusBar) {
      libraryView.renderStatusBar();
    }
  }
  try {
    localStorage.removeItem(SURVEY_OUTCOMES_STORAGE_KEY);
  } catch {
    // Ignore
  }
  if (_surveyMarksSaveTimer) {
    clearTimeout(_surveyMarksSaveTimer);
    _surveyMarksSaveTimer = null;
  }
  apiFetch("/api/survey/marks", { method: "DELETE" }).catch((err) => {
    console.warn("Clearing survey marks on server failed:", err);
  });
  if (state.sets.length > 0) {
    renderResults();
    updateSelectionUI();
  }
  showToast("Cleared saved Knockout Survey marks.", "info");
}

function applySurveyKnockoutPath(path, isKnockedOut) {
  if (!path) return;
  if (!state.surveyWinners) state.surveyWinners = new Set();
  if (!state.surveyLosers) state.surveyLosers = new Set();

  if (state.workspace === "library" && typeof libraryView !== "undefined" && libraryView) {
    libraryView.applySurveyOutcome({ path, isKnockedOut });
  }

  const found = findMetaAndSet(path);
  if (!found?.meta?.is_protected) {
    if (isKnockedOut) {
      state.selectedPaths.add(path);
      state.surveyLosers.add(path);
      state.surveyWinners.delete(path);
    } else {
      state.selectedPaths.delete(path);
      state.surveyLosers.delete(path);
    }
    const escaped = CSS.escape(path);
    el.resultsList
      .querySelectorAll(`.file-row[data-path="${escaped}"], .grid-card[data-path="${escaped}"]`)
      .forEach((itemEl) => {
        const checked = state.selectedPaths.has(path);
        itemEl.classList.toggle("selected", checked);
        itemEl.classList.toggle("is-survey-loser", state.surveyLosers.has(path));
        itemEl.classList.toggle("is-survey-winner", state.surveyWinners.has(path));
        const cb = itemEl.querySelector(".file-checkbox");
        if (cb) cb.checked = checked;
      });
    updateSelectionUI();
  }
  persistSurveyOutcomes();
}

function applySurveyWinnerState(winnerPath, sessionPaths, knockedOutPaths) {
  if (!state.surveyWinners) state.surveyWinners = new Set();
  if (!state.surveyLosers) state.surveyLosers = new Set();

  const paths = Array.isArray(sessionPaths) ? sessionPaths : [];
  const knockedSet = new Set(Array.isArray(knockedOutPaths) ? knockedOutPaths : []);
  for (const p of paths) {
    if (!p) continue;
    if (winnerPath && p === winnerPath) {
      state.surveyWinners.add(p);
      state.surveyLosers.delete(p);
      state.selectedPaths.delete(p);
    } else {
      if (state.surveyWinners.has(p) && p !== winnerPath) {
        state.surveyWinners.delete(p);
      }
      if (knockedSet.has(p)) {
        state.surveyLosers.add(p);
      } else {
        state.surveyLosers.delete(p);
      }
    }
  }

  if (typeof libraryView !== "undefined" && libraryView) {
    libraryView.applySurveyOutcome({ winnerPath, sessionPaths: paths, knockedOutPaths });
  }

  persistSurveyOutcomes();

  if (state.sets.length > 0) {
    renderResults();
    updateSelectionUI();
  }
  if (winnerPath) {
    showToast(`★ Winner marked: ${getFileBasename(winnerPath)}`, "success");
  }
}

function applyVlmWinnerMarkers({ winnerPaths = [], candidatePaths = [], dimOthers = true, silent = false } = {}) {
  if (!state.surveyWinners) state.surveyWinners = new Set();
  if (!state.surveyLosers) state.surveyLosers = new Set();

  const wSet = new Set((Array.isArray(winnerPaths) ? winnerPaths : []).filter(Boolean));
  const cPaths = (Array.isArray(candidatePaths) ? candidatePaths : []).filter(Boolean);
  const loserList = [];

  for (const p of cPaths) {
    if (wSet.has(p)) {
      state.surveyWinners.add(p);
      state.surveyLosers.delete(p);
      state.selectedPaths.delete(p);
    } else {
      state.surveyWinners.delete(p);
      if (dimOthers && wSet.size > 0) {
        state.surveyLosers.add(p);
        loserList.push(p);
      } else {
        state.surveyLosers.delete(p);
      }
    }
  }

  if (typeof libraryView !== "undefined" && libraryView) {
    libraryView.applySurveyOutcome({
      winnerPaths: [...wSet],
      sessionPaths: cPaths,
      knockedOutPaths: loserList,
    });
  }

  persistSurveyOutcomes();

  if (state.sets.length > 0) {
    renderResults();
    updateSelectionUI();
  }

  if (!silent) {
    if (wSet.size > 0) {
      showToast(
        `Saved ${wSet.size} ★ Winner marker${wSet.size === 1 ? "" : "s"} — preserved for later.`,
        "success"
      );
    } else {
      showToast("Cleared Winner markers for this comparison.", "info");
    }
  }
}

const surveyOverlay = new SurveyOverlay(el.surveyOverlay, {
  apiFetch,
  showToast,
  onKnockoutChange: (path, isKnockedOut) => applySurveyKnockoutPath(path, isKnockedOut),
  onAskVlm: (paths, onFocusWinner) => vlmController.openCompare(paths, { onFocusWinner }),
  onEditXmp: (path) => openXmpEditorModal([path]),
  onWinnerChange: (winnerPath, sessionPaths, knockedOutPaths) =>
    applySurveyWinnerState(winnerPath, sessionPaths, knockedOutPaths),
  onXmpOutcomeSaved: ({ lastRes }) => {
    if (lastRes) updateUndoRedoUI(lastRes);
    if (state.workspace === "library" && typeof libraryView !== "undefined" && libraryView) {
      libraryView.queryItems();
    } else if (state.sets.length > 0) {
      fetchResults(false);
    }
  },
  onPopOutOpened: () => {
    state.surveyPopoutActive = true;
  },
});

async function syncSurveyPopoutKnockouts() {
  if (!state.surveyPopoutActive) return;
  try {
    const data = await apiFetch("/api/survey/session");
    const knocked = Array.isArray(data?.knocked_out) ? data.knocked_out : [];
    const sessionPaths = (Array.isArray(data?.items) ? data.items : []).map((it) => it?.path).filter(Boolean);
    if (!sessionPaths.length) return;
    if (!state.surveyWinners) state.surveyWinners = new Set();
    if (!state.surveyLosers) state.surveyLosers = new Set();
    let changed = false;
    const knockedSet = new Set(knocked);
    const activeRemaining = sessionPaths.filter((p) => !knockedSet.has(p));
    const winnerPath = activeRemaining.length === 1 && sessionPaths.length >= 2 ? activeRemaining[0] : null;
    for (const p of sessionPaths) {
      const found = findMetaAndSet(p);
      if (found?.meta?.is_protected) continue;
      const shouldSelect = knockedSet.has(p);
      if (shouldSelect && !state.selectedPaths.has(p)) {
        state.selectedPaths.add(p);
        changed = true;
      } else if (!shouldSelect && state.selectedPaths.has(p)) {
        state.selectedPaths.delete(p);
        changed = true;
      }
      if (shouldSelect && !state.surveyLosers.has(p)) {
        state.surveyLosers.add(p);
        changed = true;
      } else if (!shouldSelect && state.surveyLosers.has(p)) {
        state.surveyLosers.delete(p);
        changed = true;
      }
    }
    if (winnerPath && !state.surveyWinners.has(winnerPath)) {
      changed = true;
    }
    applySurveyWinnerState(winnerPath, sessionPaths, knocked);
    if (changed) {
      showToast(`Synced ${knockedSet.size} knocked-out photo(s) from Survey window.`, "info");
    }
  } catch {
    // Silent ignore if session expired
  }
}

async function openSurveyMode(explicitPaths = null, explicitTitle = null) {
  const hasExplicit = Array.isArray(explicitPaths) && explicitPaths.length > 0;
  if (!hasExplicit && (state.mode === "empty" || state.mode === "audio" || state.mode === "videos")) {
    showToast("Survey View is available for photo scans.", "info");
    return;
  }

  const isSurveyImage = (m) => {
    if (!m || !m.path) return false;
    const ext = (String(m.name || m.path).split(".").pop() || "").toUpperCase();
    if (isAudioMeta(m) || typeof m.duration === "number" || VIDEO_EXTS.has(ext)) return false;
    return true;
  };

  let items = [];
  let title = explicitTitle || "Knockout Survey";
  const seen = new Set();
  const pushItem = (meta) => {
    if (!meta || !meta.path || seen.has(meta.path) || !isSurveyImage(meta)) return;
    seen.add(meta.path);
    items.push(meta);
  };

  const normPathKey = (val) => String(val || "").replace(/\//g, "\\").toLowerCase();
  const findLibMeta = (p) => {
    const key = normPathKey(p);
    if (!key || typeof libraryView === "undefined" || !libraryView) return null;
    if (Array.isArray(libraryView.items)) {
      const hit = libraryView.items.find(
        (it) => normPathKey(it?.path) === key || normPathKey(it?.canonical_path) === key
      );
      if (hit) return hit;
    }
    const stackEntries = Array.isArray(libraryView.stackData?.entries) ? libraryView.stackData.entries : [];
    for (const entry of stackEntries) {
      if (entry?.kind === "stack" && Array.isArray(entry.items)) {
        const hit = entry.items.find(
          (it) => normPathKey(it?.path) === key || normPathKey(it?.canonical_path) === key
        );
        if (hit) return hit;
      } else if (entry?.item) {
        if (normPathKey(entry.item.path) === key || normPathKey(entry.item.canonical_path) === key) {
          return entry.item;
        }
      }
    }
    return null;
  };
  const mergeSurveyMeta = (p) => {
    const sessMeta = findMetaAndSet(p)?.meta || null;
    const libMeta = findLibMeta(p);
    if (!sessMeta && !libMeta) return { path: p, name: getFileBasename(p) };
    if (!sessMeta) return { ...libMeta, path: libMeta.path || p, name: libMeta.name || libMeta.filename || getFileBasename(p) };
    if (!libMeta) return sessMeta;
    const base = state.workspace === "library" ? { ...sessMeta, ...libMeta } : { ...libMeta, ...sessMeta };
    // Preserve non-null analysis & metadata fields from whichever source has them
    const pickNum = (k) => (typeof base[k] === "number" && Number.isFinite(base[k]) && base[k] > 0)
      ? base[k]
      : (typeof libMeta[k] === "number" && Number.isFinite(libMeta[k]) && libMeta[k] > 0)
        ? libMeta[k]
        : sessMeta[k];
    return {
      ...base,
      path: base.path || p,
      name: base.name || base.filename || getFileBasename(p),
      sharpness: pickNum("sharpness"),
      quality_score: pickNum("quality_score"),
      aesthetic_score: pickNum("aesthetic_score"),
      taste_score: pickNum("taste_score"),
      xmp_rating: base.xmp_rating ?? libMeta.xmp_rating ?? sessMeta.xmp_rating ?? null,
      xmp_label: base.xmp_label || libMeta.xmp_label || sessMeta.xmp_label || "",
      xmp_tags: (Array.isArray(base.xmp_tags) && base.xmp_tags.length)
        ? base.xmp_tags
        : (Array.isArray(libMeta.xmp_tags) && libMeta.xmp_tags.length)
          ? libMeta.xmp_tags
          : (sessMeta.xmp_tags || []),
      people_names: (Array.isArray(base.people_names) && base.people_names.length)
        ? base.people_names
        : (libMeta.people_names || sessMeta.people_names || []),
      has_develop_edits: Boolean(base.has_develop_edits || libMeta.has_develop_edits || sessMeta.has_develop_edits || base.xmp_edited),
      edit_source: base.edit_source || libMeta.edit_source || sessMeta.edit_source || "",
    };
  };

  if (Array.isArray(explicitPaths) && explicitPaths.length > 0) {
    for (const p of explicitPaths) {
      pushItem(mergeSurveyMeta(p));
    }
  } else if (state.selectedPaths.size >= 2) {
    const visible = getVisibleSets();
    const orderedSets = visible.length ? visible : state.sets;
    for (const s of orderedSets) {
      for (const m of s.metas || []) {
        if (state.selectedPaths.has(m.path)) {
          pushItem(m);
          if (items.length >= 36) break;
        }
      }
      if (items.length >= 36) break;
    }
    if (items.length < state.selectedPaths.size && items.length < 36) {
      for (const p of state.selectedPaths) {
        if (items.length >= 36) break;
        const found = findMetaAndSet(p);
        pushItem(found?.meta || findLibMeta(p) || { path: p, name: getFileBasename(p) });
      }
    }
    title = explicitTitle || `Knockout Survey — ${items.length} Selected Photos`;
  } else {
    const visible = getVisibleSets();
    const pool = visible.length ? visible : state.sets;
    let targetSet = null;
    if (state.compareSetId !== null) {
      targetSet = pool.find((s) => String(s.id) === String(state.compareSetId)) || null;
    }
    if (!targetSet && state.focusedPath) {
      targetSet = pool.find((s) => (s.metas || []).some((m) => m.path === state.focusedPath)) || null;
    }
    if (!targetSet && pool.length > 0) {
      targetSet = pool[0];
    }
    if (targetSet) {
      for (const m of targetSet.metas || []) {
        pushItem(m);
        if (items.length >= 36) break;
      }
      const setIdx = pool.indexOf(targetSet);
      title = explicitTitle || (setIdx >= 0 ? `Knockout Survey — Set ${setIdx + 1}` : "Knockout Survey");
    }
  }

  if (!items.length) {
    showToast("Run a scan or select 2+ photos to open Survey View.", "info");
    return;
  }

  // Persist session to backend so Pop-Out is immediately ready
  apiFetch("/api/survey/session", {
    method: "POST",
    body: {
      paths: items.map((it) => it.path),
      title,
      selected_paths: [],
    },
  }).catch(() => {});

  surveyOverlay.open(items, { title, knockedOutPaths: [] });
}

const vlmController = createVlmController({
  settingsPanelEl: el.modelsVlmPanel || el.settingsVlmPanel,
  modalEl: el.vlmModal,
  modalTitleEl: el.vlmModalTitle,
  modalSubtitleEl: el.vlmModalSubtitle,
  modalBodyEl: el.vlmModalBody,
  modalCloseXEl: el.btnVlmModalCloseX,
  modalCloseEl: el.btnVlmModalClose,
  apiFetch,
  showToast,
  onUndoRedoUpdate: (res) => updateUndoRedoUI(res),
  onRefreshAfterXmp: async (savedPaths = null) => {
    const cleanSaved = Array.isArray(savedPaths) ? savedPaths.filter(Boolean) : [];
    if (state.workspace === "library") {
      libraryView.invalidateExifCache(cleanSaved.length ? cleanSaved : null);
      if (cleanSaved.length > 0) {
        libraryView.focusedPath = cleanSaved[0];
      }
      await Promise.all([libraryView.queryItems(), libraryView.loadFacets()]);
      if (cleanSaved.length > 0 && libraryView.items.some((it) => it.path === cleanSaved[0])) {
        libraryView.setFocusedPath(cleanSaved[0]);
      } else {
        libraryView.renderInspector();
      }
    } else {
      libraryView.markDirty(cleanSaved.length ? cleanSaved : null);
      if (state.sets.length > 0) {
        await fetchResults(false);
      }
    }
  },
  onOpenSettingsAi: () => openModelsModal("vlm"),
  onSelectLibraryMatches: (matchedPaths) => {
    switchWorkspace("library");
    libraryView.selectPaths(matchedPaths);
    showToast(`Selected ${matchedPaths.length} VLM-matched photo(s) in Library.`, "success");
  },
  onOpenSurvey: (paths, title) => openSurveyMode(paths, title),
  onSaveCompareWinners: (payload) => applyVlmWinnerMarkers(payload),
  getSavedWinnerPaths: () => {
    const out = new Set(state.surveyWinners || []);
    if (typeof libraryView !== "undefined" && libraryView?.winnerPaths) {
      for (const p of libraryView.winnerPaths) out.add(p);
    }
    return out;
  },
});

const photobookModal = createPhotobookModal({
  modalEl: el.photobookModal,
  bodyEl: el.photobookModalBody,
  summaryPillEl: el.photobookSummaryPill,
  btnResequenceEl: el.btnPhotobookResequence,
  btnExportEl: el.btnPhotobookExport,
  btnCloseXEl: el.btnPhotobookCloseX,
  btnCloseEl: el.btnPhotobookClose,
  apiFetch,
  showToast,
  onUndoRedoUpdate: (res) => updateUndoRedoUI(res),
});

function _libraryItemsToReviewMetas(items) {
  return (Array.isArray(items) ? items : []).map((it) => ({
    path: String(it.path || ""),
    name: it.filename || getFileBasename(String(it.path || "")),
    size: Number(it.size || 0),
    mtime: Number(it.mtime || 0),
    res: it.width && it.height ? [it.width, it.height] : null,
    resolution: it.width && it.height ? [it.width, it.height] : null,
    quality_score: it.quality_score ?? null,
    sharpness: it.sharpness ?? null,
    aesthetic_score: it.aesthetic_score ?? null,
    taste_score: it.taste_score ?? null,
    exposure_status: it.exposure_status || "",
    is_blink: Boolean(it.is_blink),
    is_blurry: Boolean(it.is_blurry),
    any_smile: Boolean(it.any_smile),
    any_looking_at_camera: Boolean(it.any_looking_at_camera),
    face_count: Number(it.face_count || 0),
    lr_edited: Boolean(it.lr_edited),
    xmp_edited: Boolean(it.xmp_edited),
    edit_source: String(it.edit_source || ""),
    lr_pick: Number(it.lr_pick || 0),
    lr_rating: it.lr_rating ?? it.xmp_rating ?? null,
    catalog_provider: it.catalog_provider || "",
    xmp_rating: it.xmp_rating ?? null,
    xmp_label: it.xmp_label || "",
    xmp_tags: Array.isArray(it.xmp_tags) ? it.xmp_tags : [],
  }));
}

function openLibrarySinglePreview(targetPath) {
  const cleanTarget = String(targetPath || "").trim();
  if (!cleanTarget) return;
  let metas = [];
  if (state.workspace === "library" && Array.isArray(libraryView?.items) && libraryView.items.length > 0) {
    metas = _libraryItemsToReviewMetas(libraryView.items.filter((it) => it && it.path));
  } else if (Array.isArray(state.sets) && state.sets.length > 0) {
    const seen = new Set();
    for (const s of state.sets) {
      for (const m of s.metas || []) {
        if (m?.path && !seen.has(m.path)) {
          seen.add(m.path);
          metas.push({ ...m });
        }
      }
    }
  } else if (Array.isArray(libraryView?.items) && libraryView.items.length > 0) {
    metas = _libraryItemsToReviewMetas(libraryView.items.filter((it) => it && it.path));
  }
  if (!metas.some((m) => m.path === cleanTarget)) {
    metas.unshift({
      path: cleanTarget,
      name: getFileBasename(cleanTarget),
      size: 0,
      mtime: 0,
      res: null,
      resolution: null,
    });
  }
  const syntheticSet = {
    id: "lib-single-preview",
    best_index: 0,
    metas,
  };
  reviewOverlay.open([syntheticSet], 0, null, {
    defaultAction: state.defaultAction === "vault" ? "vault" : "trash",
    singleImageMode: true,
    focusedPath: cleanTarget,
    autoAdvance: Boolean(state.loupeAutoAdvance),
    winnerPaths: [...(state.surveyWinners || [])],
    rejectedPaths: [...(state.surveyLosers || [])],
  });
}

function bumpGlobalPreviewRev() {
  state.previewRev = (Number(state.previewRev) || 0) + 1;
  inspector.setPreviewRev?.(state.previewRev);
  reviewOverlay.setPreviewRev?.(state.previewRev);
  libraryView?.bumpPreviewRev?.({ rerender: true });
  if (el.inspector && !el.inspector.classList.contains("hidden") && state.sets?.length) {
    renderActiveCompareInspector(true);
  }
}

async function setShowCatalogEditedPreviews(enabled) {
  const next = Boolean(enabled);
  state.showCatalogEditedPreviews = next;
  state.previewRev = (Number(state.previewRev) || 0) + 1;
  if (el.chkCatalogEditedPreviews) {
    el.chkCatalogEditedPreviews.checked = next;
  }
  inspector.setPreviewRev?.(state.previewRev);
  reviewOverlay.setPreviewRev?.(state.previewRev);
  await saveSettingsPatch({ show_catalog_edited_previews: next, library_show_edited: next });
  libraryView?.setEditedPreviewEnabled?.(next, { bumpRev: true, rerender: true });
  if (el.inspector && !el.inspector.classList.contains("hidden") && state.sets?.length) {
    renderActiveCompareInspector(true);
  }
  showToast(
    next
      ? "Edited View active (read-only LR / darktable cache)."
      : "Original View active (original / embedded RAW previews).",
    "info"
  );
}

const libraryView = new LibraryView({
  apiFetch,
  showToast,
  onOpenSurvey: (paths, title) => openSurveyMode(paths, title),
  onOpenSinglePreview: (path) => openLibrarySinglePreview(path),
  onToggleEditedPreview: (enabled) => setShowCatalogEditedPreviews(enabled),
  onComparePair: (paths) => {
    const clean = (Array.isArray(paths) ? paths : []).filter(Boolean);
    if (clean.length < 2) return;
    const byPath = new Map(
      (Array.isArray(libraryView.items) ? libraryView.items : []).map((it) => [String(it.path || ""), it])
    );
    const pairItems = clean.map((p) => byPath.get(String(p)) || { path: p });
    const metas = _libraryItemsToReviewMetas(pairItems);
    const syntheticSet = {
      id: "lib-compare-pair",
      best_index: 0,
      metas,
    };
    reviewOverlay.open([syntheticSet], 0, { setId: "lib-compare-pair", pathA: clean[0], pathB: clean[1] }, {
      defaultAction: state.defaultAction === "vault" ? "vault" : "trash",
      singleImageMode: false,
      focusedPath: clean[1],
      rejectedPaths: [...(state.surveyLosers || [])],
    });
  },
  onOpenVideo: (item) => openLibraryVideoModal(item),
  onOpenReverseFace: () => openReverseFaceModal(),
  onOpenAlbumModal: (opts) => openAlbumModal(opts),
  onOpenPhotobook: (opts) => photobookModal.open(opts),
  onOpenGalleryExport: (opts) => galleryExportController.open(opts),
  onOpenVlmFilter: (paths) => vlmController.openLogicalFilter(paths),
  onOpenHighlightsModal: () => openLibraryHighlightsModal(),
  onEditXmp: (path) => openXmpEditorModal(Array.isArray(path) ? path : [path]),
  onAutoTag: (path) => openAutoTagModal([path]),
  onOpenAutoTag: (paths) => openAutoTagModal(paths),
  onVlmCaption: (path) => vlmController.openCaption([path]),
  onRunOcr: (path) => runInspectorOcr(path, { force: false, openPanel: true, fromLibrary: true }),
  onIdentifyFaces: (path) => identifyFacesInPhoto(path),
  onOpenFile: (path) => openPath(path, "file"),
  onCopyPath: (text) => copyToClipboard(text),
  onCopyToFolder: (paths) => copySelectedToFolder(paths),
  onBatchRename: (paths) => batchRenameController.open(paths),
  onClearSurveyMarks: () => clearSurveyOutcomes(),
  onToggleWinner: (path) => toggleWinnerMark(path),
  onToggleLoser: (path) => toggleLoserMark(path),
  onQuickXmpSynced: (path, patch) => {
    const foundSess = findMetaAndSet(path);
    if (foundSess?.meta && patch && typeof patch === "object") {
      if ("rating" in patch) foundSess.meta.xmp_rating = patch.rating;
      if ("label" in patch) foundSess.meta.xmp_label = patch.label;
      if (state.workspace === "session") renderResults();
    }
  },
  onBatchSurveyOutcome: ({ winnerPaths = [], knockedOutPaths = [] } = {}) => {
    if (!state.surveyWinners) state.surveyWinners = new Set();
    if (!state.surveyLosers) state.surveyLosers = new Set();
    for (const wp of Array.isArray(winnerPaths) ? winnerPaths : []) {
      if (!wp) continue;
      state.surveyWinners.add(wp);
      state.surveyLosers.delete(wp);
    }
    for (const lp of Array.isArray(knockedOutPaths) ? knockedOutPaths : []) {
      if (!lp) continue;
      state.surveyLosers.add(lp);
      state.surveyWinners.delete(lp);
    }
    persistSurveyOutcomes();
  },
  onSendToCatalog: () => openCatalogExportModal(),
  onContextMenu: (x, y, item) => showContextMenu(x, y, item.path, { source: "library", item }),
  onSendToSession: (folders) => {
    switchWorkspace("session");
    switchTab("results");
    if (el.workspace?.classList.contains("sidebar-collapsed")) {
      applySidebarCollapsed(false, true);
    }
    updateModeUI("all_photos");
    const added = [];
    for (const dir of Array.isArray(folders) ? folders : []) {
      const clean = String(dir || "").trim();
      if (clean && !state.folders.includes(clean)) {
        state.folders.push(clean);
        added.push(clean);
      }
    }
    if (added.length > 0) {
      renderFolders();
      showToast(
        `Added ${added.length} folder${added.length === 1 ? "" : "s"} — Scan Mode set to All Photos (ready to scan).`,
        "success"
      );
    } else {
      showToast("Scan Mode set to All Photos — selected folder(s) are ready to scan.", "info");
    }
  },
});

const galleryExportController = createGalleryExportController({
  apiFetch,
  showToast,
});

const cardIngestController = createCardIngestController({
  apiFetch,
  showToast,
  onBrowseFolder: async () => {
    try {
      const res = await apiFetch("/api/dialog/folder", { method: "POST" });
      return res?.path || "";
    } catch (err) {
      showToast(`Could not open folder picker: ${err.message}`, "error");
      return "";
    }
  },
  onIngestComplete: async () => {
    if (typeof libraryView !== "undefined" && libraryView) {
      await libraryView.loadRoots();
      await Promise.all([libraryView.loadFacets(), libraryView.queryItems()]);
    }
  },
  onOpenImportedShoot: async (result) => {
    switchWorkspace("library");
    if (typeof libraryView !== "undefined" && libraryView) {
      await libraryView.loadRoots();
      if (result?.root_id) {
        libraryView._setSelectedRootIds([String(result.root_id)]);
        libraryView.filters.offset = 0;
      }
      await Promise.all([
        libraryView.loadTimeline(),
        libraryView.loadFacets(),
        libraryView.queryItems(),
      ]);
    }
  },
});

function openSessionGalleryExport() {
  if (state.selectedPaths.size > 0) {
    const paths = [...state.selectedPaths];
    galleryExportController.open({
      paths,
      collectionId: null,
      scope: "paths",
      scopeLabel: `${paths.length} selected photo${paths.length === 1 ? "" : "s"}`,
    });
    return;
  }
  const visiblePaths = [];
  const seen = new Set();
  for (const s of getVisibleSets()) {
    for (const m of s.metas || []) {
      const p = String(m?.path || "").trim();
      if (p && !seen.has(p)) {
        seen.add(p);
        visiblePaths.push(p);
        if (visiblePaths.length >= 200) break;
      }
    }
    if (visiblePaths.length >= 200) break;
  }
  if (visiblePaths.length > 0) {
    galleryExportController.open({
      paths: visiblePaths,
      collectionId: null,
      scope: "paths",
      scopeLabel: `${visiblePaths.length} visible photo${visiblePaths.length === 1 ? "" : "s"}`,
    });
    return;
  }
  if (state.focusedPath) {
    galleryExportController.open({
      paths: [state.focusedPath],
      collectionId: null,
      scope: "paths",
      scopeLabel: "1 selected photo",
    });
    return;
  }
  showToast("No photos available to export.", "info");
}

const batchRenameController = createBatchRenameController({
  apiFetch,
  showToast,
  onUndoRedoUpdate: (res) => updateUndoRedoUI(res),
  onApplied: async () => {
    state.selectedPaths.clear();
    libraryView.selectedPaths.clear();
    if (state.sets.length > 0) {
      await Promise.all([fetchStatus(), fetchResults(false)]);
    }
    if (state.workspace === "library") {
      await libraryView.refreshAll();
    } else if (typeof libraryView.markDirty === "function") {
      libraryView.markDirty();
    }
  },
});

const catalogBridgeController = createCatalogBridgeController({
  el,
  state,
  apiFetch,
  showToast,
  escapeHtml,
  getFileBasename,
  renderCatalogPillsHtml,
  setActionBusy,
  saveSettingsPatch,
  fetchResults,
  fetchVaultCount,
  getVisibleSets,
  getBestMetaForSet,
  updateSelectionUI,
  refreshDashboardView: () => dashboardController?.refreshDashboardView(),
  onCatalogUpdated: () => dashboardController?.refreshDashboardView(),
  onCatalogPreviewRefresh: () => bumpGlobalPreviewRev(),
  getLibraryView: () => libraryView,
  closeOtherOverlays: () => {
    hideContextMenu();
    closeSettingsPopover();
    closeCommandPalette();
    closeShortcutsModal();
    closeAboutModal();
    closeModelsModal();
    closeAutoTagModal();
  },
  closeSettingsPopover,
});
const {
  normalizeCatalogProvider,
  getCatalogProviderMeta,
  applyCatalogProvider,
  fetchCatalogStatus,
  fetchLightroomStatus,
  fetchCatalogAudit,
  autoDetectLightroomCatalogs,
  connectLightroomCatalogPath,
  connectLightroomCatalog,
  refreshConnectedCatalog,
  disconnectLightroomCatalog,
  openLightroomPluginFolder,
  installLightroomPlugin,
  installDarktableLuaBridge,
  updateCatalogExportConfirmState,
  openCatalogExportModal,
  closeCatalogExportModal,
  confirmCatalogExportModal,
  renderLightroomPillsHtml,
} = catalogBridgeController;

const dashboardController = createDashboardController({
  el,
  state,
  apiFetch,
  showToast,
  formatBytes,
  escapeHtml,
  getFileBasename,
  showConfirmModal,
  updateUndoRedoUI,
  openPath,
  switchTab,
  switchWorkspace,
  getLibraryView: () => libraryView,
  fetchResults,
  renderResults,
  updateSelectionUI,
  selectClonedFolderRedundant,
  fetchCatalogAudit,
});
const {
  fetchDashboardStats,
  fetchIntegrityStatus,
  startIntegrityScrub,
  fetchBackupAudit,
  fetchBackupSyncStatus,
  fetchLibraryDashboard,
  refreshDashboardView,
  switchDashboardSubTab,
  fetchGearAnalytics,
} = dashboardController;

const xmpEditorController = createXmpEditorController({
  el,
  state,
  apiFetch,
  showToast,
  getFileBasename,
  updateUndoRedoUI,
  runHistory,
  onRefreshAfterSave: async (savedPaths) => {
    const cleanSaved = Array.isArray(savedPaths) ? savedPaths.filter(Boolean) : [];
    if (state.workspace === "library") {
      libraryView.invalidateExifCache(cleanSaved.length ? cleanSaved : null);
      if (cleanSaved.length > 0) {
        libraryView.focusedPath = cleanSaved[0];
      }
      await Promise.all([libraryView.queryItems(), libraryView.loadFacets()]);
      if (cleanSaved.length > 0 && libraryView.items.some((it) => it.path === cleanSaved[0])) {
        libraryView.setFocusedPath(cleanSaved[0]);
      } else {
        libraryView.renderInspector();
      }
    } else {
      libraryView.markDirty(cleanSaved.length ? cleanSaved : null);
      if (state.sets.length > 0) {
        await fetchResults(false);
      }
    }
  },
  onOpenAutoTag: (targetPaths) => openAutoTagModal(targetPaths),
});
const { openXmpEditorModal, closeXmpEditorModal } = xmpEditorController;

const albumsModalController = createAlbumsModalController({
  el,
  apiFetch,
  showToast,
  escapeHtml,
  getActiveQuerySnapshot: () => libraryView.getActiveQuerySnapshot(),
  onSaved: () => libraryView.loadCollections(),
});
const { openAlbumModal, closeAlbumModal } = albumsModalController;

const reverseFaceController = createReverseFaceController({
  el,
  apiFetch,
  showToast,
  escapeHtml,
  getFileBasename,
  onOpenInLibrary: (paths, title) => openSurveyMode(paths, title),
  onPeopleUpdated: async () => {
    if (state.sets.length > 0) await fetchResults(false);
  },
});
const { openReverseFaceModal, closeReverseFaceModal } = reverseFaceController;

const commandPaletteController = createCommandPaletteController({
  el,
  getCommands: buildCommandPaletteItems,
  closeOtherOverlays: () => {
    hideContextMenu();
    closeSettingsPopover();
    closeShortcutsModal();
    closeAboutModal();
    closeModelsModal();
    closeAutoTagModal();
    closeCatalogExportModal();
  },
  escapeHtml,
});
const {
  openCommandPalette,
  closeCommandPalette,
  toggleCommandPalette,
  renderCommandPalette,
} = commandPaletteController;

const mobileCompanionController = createMobileCompanionController({
  el,
  closeOtherOverlays: () => {
    closeSettingsPopover();
  },
});

const modelManagerController = createModelManagerController({
  el,
  state,
  apiFetch,
  showToast,
  escapeHtml,
  showConfirmModal,
  fetchAiModels,
  updateFaceCullingStatusUI,
  onVlmTabActivated: () => vlmController?.loadSettingsPanel(),
  onTasteChanged: async () => {
    if (state.workspace === "library") {
      await libraryView.queryItems();
    } else if (state.sets.length > 0) {
      await fetchResults(false);
    }
  },
  closeOtherOverlays: () => {
    hideContextMenu();
    closeSettingsPopover();
    closeCommandPalette();
    closeShortcutsModal();
    closeAboutModal();
  },
  closeSettingsPopover,
});
const {
  openModelsModal,
  closeModelsModal,
  switchModelsTab: setModelsTab,
  loadModelCatalog: fetchModelCatalog,
  loadTasteStatus: fetchTasteStatus,
  syncAiSetupBanner,
} = modelManagerController;

// Hydrate persisted Knockout Survey winners & losers across restarts (Session + Library).
// Instant render from local cache, then the server copy (library.db) takes over.
(() => {
  const saved = loadPersistedSurveyOutcomes();
  _applySurveyOutcomeSets(saved.winners, saved.losers);
  hydrateSurveyOutcomesFromServer();
  // Pick up winners chosen in the Pop-Out Survey window when the main window regains focus
  window.addEventListener("focus", () => {
    if (!_surveyMarksSaveTimer) hydrateSurveyOutcomesFromServer();
  });
})();

function openLibraryHighlightsModal() {
  if (!el.libHighlightsModal) return;
  el.libHighlightsModal.classList.remove("hidden");
  el.inputLibHlCount?.focus();
}

function closeLibraryHighlightsModal() {
  el.libHighlightsModal?.classList.add("hidden");
}

function switchWorkspace(mode, { persist = true } = {}) {
  const next = mode === "library" ? "library" : "session";
  const changed = state.workspace !== next;
  state.workspace = next;
  if (persist) {
    try {
      localStorage.setItem("dupfinder.lastWorkspace", next);
    } catch {
      // ignore storage quota errors
    }
    if (changed) {
      saveSettingsPatch({ last_workspace: next });
    }
  }
  const isLib = next === "library";
  el.btnWsSession?.classList.toggle("active", !isLib);
  el.btnWsSession?.setAttribute("aria-selected", String(!isLib));
  el.btnWsLibrary?.classList.toggle("active", isLib);
  el.btnWsLibrary?.setAttribute("aria-selected", String(isLib));
  if (state.activeTab !== "results") {
    switchTab("results");
  } else {
    syncWorkspaceTabVisibility();
  }
  if (isLib) {
    const catMeta = getCatalogProviderMeta(normalizeCatalogProvider(state.catalogProvider));
    libraryView.syncCatalogButton({
      connected: Boolean(state.lightroom?.connected),
      label: catMeta.sendText,
      title: catMeta.sendTitle,
    });
    libraryView.activate();
  }
}

async function openSessionInLibrary() {
  const folderSet = new Set();
  for (const f of state.folders || []) {
    const clean = String(f || "").trim();
    if (clean) folderSet.add(clean);
  }
  if (folderSet.size === 0) {
    const firstPath =
      state.selectedPaths.size > 0
        ? [...state.selectedPaths][0]
        : (state.sets[0]?.metas?.[0]?.path || "");
    if (firstPath) {
      const idx = Math.max(firstPath.lastIndexOf("\\"), firstPath.lastIndexOf("/"));
      if (idx > 0) folderSet.add(firstPath.slice(0, idx));
    }
  }
  const targetFolders = [...folderSet];
  if (targetFolders.length === 0) {
    switchWorkspace("library");
    return;
  }

  const normPath = (p) => String(p || "").replace(/[\\/]+$/, "").toLowerCase();
  const matchedRootIds = [];
  let addedCount = 0;

  try {
    const rootsRes = await apiFetch("/api/library/roots");
    const existingRoots = Array.isArray(rootsRes?.roots) ? rootsRes.roots : [];

    for (const folder of targetFolders) {
      const normFolder = normPath(folder);
      const existing = existingRoots.find((r) => {
        const nr = normPath(r.path);
        return nr === normFolder || normFolder.startsWith(`${nr}\\`) || normFolder.startsWith(`${nr}/`);
      });
      if (existing) {
        matchedRootIds.push(String(existing.id));
      } else {
        const added = await apiFetch("/api/library/roots", {
          method: "POST",
          body: { path: folder },
        });
        if (added?.root?.id) {
          matchedRootIds.push(String(added.root.id));
        }
        addedCount += 1;
      }
    }

    if (typeof libraryView._setSelectedRootIds === "function") {
      libraryView._setSelectedRootIds(matchedRootIds);
    } else {
      libraryView.filters.root_id = matchedRootIds.length === 1 ? matchedRootIds[0] : null;
    }

    switchWorkspace("library");
    await libraryView.loadRoots();

    if (addedCount > 0) {
      showToast(
        `Added ${addedCount} Session folder(s) to Library — syncing now…`,
        "info"
      );
      await libraryView.startSync();
    } else {
      await Promise.all([libraryView.loadTimeline(), libraryView.loadFacets(), libraryView.queryItems()]);
      showToast("Opened Session folder in Library.", "success");
    }
  } catch (err) {
    showToast(`Could not open Session in Library: ${err.message}`, "error");
    switchWorkspace("library");
  }
}

function buildCommandPaletteItems() {
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  const isCompact = state.density === "compact";
  const hasSets = state.mode !== "empty" && state.sets.length > 0;

  const commands = [
    {
      id: "scan-start",
      category: "Scan",
      title: "Start Scan",
      keywords: "scan run find duplicates",
      disabled: state.scanning,
      run: () => startScan(),
    },
    {
      id: "scan-cancel",
      category: "Scan",
      title: "Cancel Scan",
      keywords: "stop abort cancel scan",
      disabled: !state.scanning,
      run: () => cancelScan(),
    },
    {
      id: "import-check",
      category: "Scan",
      title: "Import Check: Compare New Folder vs. Archive",
      keywords: "import check new folder archive protected compare wizard",
      disabled: state.scanning,
      run: () => openImportCheckModal(),
    },
    {
      id: "mode-highlights",
      category: "Scan",
      title: "Mode: Pick Best N Highlights",
      keywords: "highlights best n story picker top photos variety quality",
      disabled: state.scanning,
      run: () => {
        updateModeUI("highlights");
        if (el.workspace?.classList.contains("sidebar-collapsed")) {
          applySidebarCollapsed(false, true);
        }
      },
    },
    {
      id: "review-mode",
      category: "Review",
      title: "Open Fullscreen Review Mode",
      keywords: "triage fullscreen compare review",
      disabled: !hasSets,
      run: () => openReviewMode(),
    },
    {
      id: "survey-mode",
      category: "Review",
      title: "Open Knockout Survey View",
      keywords: "survey knockout grid 4 9 tiles eye jump pop out dual monitor compare",
      disabled: !hasSets || state.mode === "audio" || state.mode === "videos",
      run: () => openSurveyMode(),
    },
    {
      id: "survey-clear-marks",
      category: "Review",
      title: "Clear Saved Knockout Survey Marks",
      keywords: "survey clear reset winner loser knockout marks badges",
      disabled:
        (state.surveyWinners?.size || 0) === 0 &&
        (state.surveyLosers?.size || 0) === 0 &&
        libraryView.winnerPaths.size === 0 &&
        libraryView.loserPaths.size === 0,
      run: () => clearSurveyOutcomes(),
    },
    {
      id: "ocr-extract-focused",
      category: "OCR",
      title: "Extract Text (OCR) for Focused Photo",
      keywords: "ocr text extract copy bounding box focused photo inspector",
      disabled: !(state.focusedPath || state.compareBPath || state.compareAPath),
      run: () => runInspectorOcr(null, { force: false, openPanel: true }),
    },
    {
      id: "ocr-doc-dups",
      category: "OCR",
      title: "Find Duplicate Documents (OCR)",
      keywords: "ocr document duplicate receipt whiteboard text jaccard scan",
      disabled: !hasSets && state.workspace !== "library",
      run: () => openDocumentDedupModal(),
    },
    {
      id: "people-reverse-face-search",
      category: "People",
      title: "Reverse Face Search — Find Person by Photo…",
      keywords: "reverse face search find person photo drop reference sface",
      run: () => openReverseFaceModal(),
    },
    {
      id: "batch-rename-selected",
      category: "Actions",
      title: "Batch Rename Selected Photos…",
      keywords: "batch rename template exif date camera seq sequence undo files",
      run: () => {
        if (state.workspace === "library") {
          libraryView.batchRenameSelection();
          return;
        }
        const paths =
          state.selectedPaths.size > 0
            ? [...state.selectedPaths]
            : state.focusedPath
              ? [state.focusedPath]
              : [];
        batchRenameController.open(paths);
      },
    },
    {
      id: "session-open-in-library",
      category: "Navigation",
      title: "Check Current Session in Library",
      keywords: "check open session folder library workspace jump switch",
      disabled: state.folders.length === 0 && state.sets.length === 0,
      run: () => openSessionInLibrary(),
    },
    {
      id: "mobile-companion-qr",
      category: "Mobile",
      title: "Pair Phone / Tablet via Offline QR Code…",
      keywords: "phone tablet mobile qr pair wifi lan couch culling download",
      run: () => mobileCompanionController.openModal(),
    },
    {
      id: "taste-train-model",
      category: "AI",
      title: "Train Personal Taste Model (Cull like Me)",
      keywords: "taste cull like me personal model train ratings picks style",
      run: () => {
        openSettingsPopover("ai");
        if (el.tasteSettingsCard) el.tasteSettingsCard.open = true;
        el.btnTasteTrain?.focus();
      },
    },
    {
      id: "vlm-compare-photos",
      category: "Local VLM",
      title: "Local VLM: Compare Photos…",
      keywords: "vlm llm ollama vision compare winner survey ask",
      run: () => {
        const paths =
          state.workspace === "library"
            ? [...libraryView.selectedPaths].slice(0, 8)
            : state.selectedPaths.size >= 2
              ? [...state.selectedPaths].slice(0, 8)
              : (getVisibleSets()[0]?.metas || []).map((m) => m.path).slice(0, 8);
        vlmController.openCompare(paths);
      },
    },
    {
      id: "vlm-caption-photos",
      category: "Local VLM",
      title: "Local VLM: Generate AI Captions (.xmp)…",
      keywords: "vlm llm ollama caption title description xmp sidecar",
      run: () => {
        let paths = [];
        if (state.workspace === "library") {
          paths =
            libraryView.selectedPaths.size > 0
              ? [...libraryView.selectedPaths].slice(0, 20)
              : libraryView.items.slice(0, 10).map((it) => it.path).filter(Boolean);
        } else if (state.selectedPaths.size > 0) {
          paths = [...state.selectedPaths].slice(0, 20);
        } else if (state.focusedPath || state.compareBPath || state.compareAPath) {
          paths = [state.focusedPath || state.compareBPath || state.compareAPath];
        }
        vlmController.openCaption(paths);
      },
    },
    {
      id: "vlm-logical-filter",
      category: "Local VLM",
      title: "Local VLM: Logical Filter on Library…",
      keywords: "vlm llm ollama logical filter search condition library",
      run: () => {
        switchWorkspace("library");
        libraryView.openVlmFilterFromSelection();
      },
    },
    {
      id: "vlm-setup-models",
      category: "Local VLM",
      title: "Local VLM: Setup & Download Vision Models (AI Model Manager)",
      keywords: "vlm llm ollama setup download qwen gemma minicpm llava settings models",
      run: () => openModelsModal("vlm"),
    },
    {
      id: "people-rebuild-protos",
      category: "People",
      title: "Rebuild Multi-Prototype Face Models",
      keywords: "people faces rebuild prototypes sub-centroids angles lighting age sface",
      run: async () => {
        try {
          const res = await apiFetch("/api/people/rebuild-prototypes", {
            method: "POST",
            body: { person_id: null, max_prototypes: 5 },
          });
          const updated = Number(res?.persons_updated ?? 0);
          const totalProtos = Number(res?.total_prototypes ?? 0);
          showToast(
            `Rebuilt ${totalProtos} sub-centroid${totalProtos === 1 ? "" : "s"} across ${updated} named ${updated === 1 ? "person" : "people"}.`,
            "success"
          );
        } catch (err) {
          showToast(`Rebuild face models failed: ${err.message}`, "error");
        }
      },
    },
    {
      id: "db-compact-all",
      category: "Maintenance",
      title: "Compact & Check All Databases",
      keywords: "compact vacuum sqlite database hashcache library people maintenance",
      run: () => compactHashCache(),
    },
    {
      id: "nav-results",
      category: "View",
      title: "Go to Results",
      keywords: "tab results duplicates list",
      run: () => switchTab("results"),
    },
    {
      id: "nav-dashboard",
      category: "View",
      title: "Go to Dashboard",
      keywords: "tab dashboard analytics charts stats",
      run: () => switchTab("dashboard"),
    },
    {
      id: "nav-vault",
      category: "View",
      title: "Go to Vault",
      keywords: "tab recovery vault restore",
      run: () => switchTab("vault"),
    },
    {
      id: "ws-library",
      category: "Workspace",
      title: "Switch to Persistent Library Mode",
      keywords: "library persistent archive timeline facets semantic clip browse",
      run: () => switchWorkspace("library"),
    },
    {
      id: "ws-library-map",
      category: "Workspace",
      title: "Open Library World Map",
      keywords: "map world gps geo geotagged trips locations clusters library",
      run: () => {
        switchWorkspace("library");
        libraryView.setViewMode("map");
      },
    },
    {
      id: "integrity-scrub-run",
      category: "Archive",
      title: "Run Archive Integrity & Bit-Rot Scrub",
      keywords: "bitrot integrity scrub checksum xxhash archive health corrupt",
      run: () => {
        switchWorkspace("session");
        switchTab("dashboard");
        startIntegrityScrub({ onlyUnscrubbed: false });
      },
    },
    {
      id: "backup-audit-run",
      category: "Library",
      title: "Run 3-2-1 Backup & Redundancy Audit",
      keywords: "backup 3-2-1 redundancy spof drive mirror",
      run: () => {
        switchTab("dashboard");
        switchDashboardSubTab("overview");
        fetchBackupAudit({ silent: false });
      },
    },
    {
      id: "library-toggle-inspector",
      category: "Library",
      title: "Toggle Library Inspector (Histogram & Metadata)",
      keywords: "inspector library histogram exif metadata peaking panel sidebar",
      run: () => {
        switchWorkspace("library");
        libraryView.toggleInspector();
      },
    },
    {
      id: "library-copy-folder",
      category: "Library",
      title: "Copy Selected Library Photos to Folder…",
      keywords: "copy export folder album library selected backup",
      run: () => {
        switchWorkspace("library");
        libraryView.copySelectionToFolder();
      },
    },
    {
      id: "library-new-smart-album",
      category: "Library",
      title: "New Smart Album…",
      keywords: "smart album collection virtual save filter library",
      run: () => {
        switchWorkspace("library");
        openAlbumModal({ mode: "smart", query: libraryView.getActiveQuerySnapshot() });
      },
    },
    {
      id: "library-smart-highlights",
      category: "Library",
      title: "Library: Pick Smart Highlights (Best N)…",
      keywords: "library highlights best n diverse quality aesthetic taste pick",
      run: () => {
        switchWorkspace("library");
        openLibraryHighlightsModal();
      },
    },
    {
      id: "library-photobook-sequencer",
      category: "Library",
      title: "Open Photobook & Print Sequencer…",
      keywords: "photobook print sequencer spreads dpi palette export numbered",
      run: () => {
        if (state.workspace === "library") {
          libraryView.openPhotobookFromSelection();
        } else if (state.selectedPaths.size > 0) {
          photobookModal.open({ paths: [...state.selectedPaths], collectionId: null });
        } else {
          switchWorkspace("library");
          libraryView.openPhotobookFromSelection();
        }
      },
    },
    {
      id: "export-offline-gallery",
      category: "Export",
      title: "Export Offline HTML Gallery / Contact Sheet…",
      keywords: "gallery html proofing contact sheet print pdf export offline client",
      run: () => {
        if (state.workspace === "library") {
          libraryView.openGalleryExportFromSelection();
        } else if (state.selectedPaths.size > 0 || state.sets.length > 0 || state.focusedPath) {
          openSessionGalleryExport();
        } else {
          switchWorkspace("library");
          libraryView.openGalleryExportFromSelection();
        }
      },
    },
    {
      id: "xmp-edit-focused",
      category: "Metadata",
      title: "Edit XMP Metadata for Focused Photo",
      keywords: "xmp rating stars color label title description metadata sidecar",
      disabled: !(state.focusedPath || state.compareBPath || state.compareAPath),
      run: () => openXmpEditorModal([state.focusedPath || state.compareBPath || state.compareAPath]),
    },
    {
      id: "ws-session",
      category: "Workspace",
      title: "Switch to Session Mode",
      keywords: "session duplicates scan review vault",
      run: () => switchWorkspace("session"),
    },
    {
      id: "toggle-sidebar",
      category: "View",
      title: "Toggle Focus Mode (Sidebar)",
      keywords: "sidebar collapse focus hide panel",
      run: () => applySidebarCollapsed(!el.workspace.classList.contains("sidebar-collapsed"), true),
    },
    {
      id: "toggle-theme",
      category: "View",
      title: isDark ? "Toggle Light Theme" : "Toggle Dark Theme",
      keywords: "theme dark light appearance color",
      run: () => applyTheme(isDark ? "light" : "dark", true),
    },
    {
      id: "toggle-density",
      category: "View",
      title: isCompact ? "Toggle Comfortable Density" : "Toggle Compact Density",
      keywords: "density compact comfortable rows",
      run: () => applyDensity(isCompact ? "comfortable" : "compact", true),
    },
    {
      id: "smart-best-quality",
      category: "Select",
      title: "Smart Select: Keep Best Quality",
      keywords: "smart select best quality auto",
      disabled: !hasSets,
      run: () => applySmartSelect("best_quality"),
    },
    {
      id: "smart-unprotected",
      category: "Select",
      title: "Smart Select: Select Unprotected Dupes",
      keywords: "smart select unprotected protected reference dupes",
      disabled: !hasSets,
      run: () => applySmartSelect("unprotected_dupes"),
    },
    {
      id: "smart-blurry",
      category: "Select",
      title: "Select Blurry Photos",
      keywords: "smart select blurry soft out of focus sharpness",
      disabled: !hasSets,
      run: () => applySmartSelect("blurry"),
    },
    {
      id: "smart-select-blinks",
      category: "Select",
      title: "Smart Select: Blinks (Eyes Closed)",
      keywords: "smart select blinks eyes closed face culling portrait ear",
      disabled: !hasSets,
      run: () => applySmartSelect("blinks"),
    },
    {
      id: "smart-deselect",
      category: "Select",
      title: "Deselect All",
      keywords: "clear selection deselect none",
      run: () => applySmartSelect("deselect"),
    },
    {
      id: "lightroom-send-rejects",
      category: state.catalogProvider === "darktable" ? "darktable" : "Lightroom",
      title: `Export Actions to ${state.catalogProvider === "darktable" ? "darktable" : "Lightroom Classic"}…`,
      keywords: "lightroom lrcat darktable library.db dt catalog reject pick group tag export flag adobe",
      disabled: state.actionInProgress || !state.lightroom?.connected || (state.selectedPaths.size === 0 && !hasSets),
      run: () => openCatalogExportModal(),
    },
    {
      id: "people-manager-open",
      category: "People",
      title: "People Manager (Local Face Identity)",
      keywords: "people faces identity cluster priority person sface merge rename",
      disabled: false,
      run: () => peopleManager.open(),
    },
    {
      id: "auto-tag-open",
      category: "Metadata",
      title: "Auto-Tag Photos (Zero-Clutter AI)",
      keywords: "auto tag autotag ai xmp sidecar darktable lightroom keywords scene",
      disabled:
        state.actionInProgress ||
        state.mode === "empty" ||
        state.mode === "audio" ||
        state.mode === "videos" ||
        !hasSets,
      run: () => openAutoTagModal(),
    },
    {
      id: "fix-exif-date",
      category: "Metadata",
      title: "Fix Date from EXIF / Video Metadata",
      keywords: "fix exif date timestamp mtime photo video metadata",
      disabled: state.selectedPaths.size === 0 || state.actionInProgress,
      run: () => fixExifDates([...state.selectedPaths]),
    },
    {
      id: "copy-selected-folder",
      category: "Organize",
      title: "Copy Selected / Highlights to Folder…",
      keywords: "copy selected highlights folder export backup save",
      disabled:
        state.actionInProgress ||
        (state.selectedPaths.size === 0 &&
          !(
            (state.mode === "highlights" ||
              state.mode === "keywords" ||
              state.mode === "reverse") &&
            hasSets
          )),
      run: () => runExport("copy_selected"),
    },
    {
      id: "consolidate-best",
      category: "Organize",
      title: "Consolidate Best Files to Folder…",
      keywords: "consolidate merge best folder clean copy move organize date",
      disabled: !hasSets,
      run: () => openConsolidateModal(),
    },
    {
      id: "export-html",
      category: "Export",
      title: "Export HTML Report",
      keywords: "export html report",
      run: () => runExport("html"),
    },
    {
      id: "export-csv",
      category: "Export",
      title: "Export CSV Spreadsheet",
      keywords: "export csv spreadsheet",
      run: () => runExport("csv"),
    },
    {
      id: "export-json",
      category: "Export",
      title: "Export JSON Data",
      keywords: "export json data",
      run: () => runExport("json"),
    },
    {
      id: "cache-prune",
      category: "Cache",
      title: "Prune Missing Cache",
      keywords: "cache prune clean missing hashes",
      run: () => pruneHashCache(),
    },
    {
      id: "history-undo",
      category: "History",
      title: "Undo",
      keywords: "undo revert ctrl+z",
      badge: "Ctrl+Z",
      disabled: el.btnUndo.disabled,
      run: () => runHistory("undo"),
    },
    {
      id: "history-redo",
      category: "History",
      title: "Redo",
      keywords: "redo ctrl+y",
      badge: "Ctrl+Y",
      disabled: el.btnRedo.disabled,
      run: () => runHistory("redo"),
    },
    {
      id: "keyboard-shortcuts",
      category: "Help",
      title: "Keyboard Shortcuts",
      keywords: "keyboard shortcuts hotkeys help cheatsheet ?",
      badge: "?",
      run: () => openShortcutsModal(),
    },
    {
      id: "about-licenses",
      category: "Help",
      title: "About & Third-Party Licenses",
      keywords: "about version licenses third-party engines runtime info",
      run: () => openAboutModal(),
    },
    {
      id: "check-updates",
      category: "Help",
      title: "Check for Updates (GitHub Releases)",
      keywords: "check updates upgrade version release github latest download",
      run: () => {
        openAboutModal();
        checkForAppUpdates();
      },
    },
    {
      id: "copy-diagnostics",
      category: "Help",
      title: "Copy Diagnostics to Clipboard",
      keywords: "copy diagnostics clipboard debug support report info",
      run: () => copyDiagnostics(),
    },
  ];

  // AI Compute Device Commands
  commands.push(
    {
      id: "ai-compute-auto",
      category: "AI Compute",
      title: "AI Compute: Auto (GPU / CPU)",
      keywords: "ai compute device gpu directml auto cpu onnx provider",
      badge: state.computeDevice === "auto" ? "Active" : (state.gpuAvailable ? "GPU" : "CPU"),
      badgeActive: state.computeDevice === "auto",
      run: () => setComputeDevice("auto"),
    },
    {
      id: "ai-compute-cpu",
      category: "AI Compute",
      title: "AI Compute: CPU Only",
      keywords: "ai compute device cpu only fallback onnx provider",
      badge: state.computeDevice === "cpu" ? "Active" : "",
      badgeActive: state.computeDevice === "cpu",
      run: () => setComputeDevice("cpu"),
    }
  );

  // AI Model Manager Command
  commands.push({
    id: "ai-model-manager",
    category: "AI Model",
    title: "Manage AI Models…",
    keywords: "manage ai models download remove catalog clip onnx vision text multilingual",
    run: () => openModelsModal(),
  });

  // Dynamic AI Models
  for (const model of state.aiModels) {
    const isActive = model.name === state.activeAiModel;
    const label = model.label || model.name;
    const sizeText = typeof model.size_mb === "number" ? `${model.size_mb.toFixed(1)} MB` : "";
    commands.push({
      id: `ai-model-${model.name}`,
      category: "AI Model",
      title: `Switch AI Model: ${label}`,
      keywords: `ai model onnx switch vision ${model.name} ${model.preset || ""} ${label}`,
      badge: isActive ? "Active" : sizeText,
      badgeActive: isActive,
      run: () => selectAiModel(model.name),
    });
  }

  // Dynamic Profiles
  for (const profile of state.profiles) {
    commands.push({
      id: `profile-${profile.name}`,
      category: "Profile",
      title: `Load Profile: ${profile.name}`,
      keywords: `profile load preset ${profile.name}`,
      run: () => {
        if (el.selectProfile) el.selectProfile.value = profile.name;
        loadProfileByName(profile.name);
      },
    });
  }

  return commands;
}

function openShortcutsModal() {
  if (!el.shortcutsModal) return;
  hideContextMenu();
  closeSettingsPopover();
  closeCommandPalette();
  closeAboutModal();
  el.shortcutsModal.classList.remove("hidden");
}

function closeShortcutsModal() {
  if (!el.shortcutsModal) return;
  el.shortcutsModal.classList.add("hidden");
}

function toggleShortcutsModal() {
  if (!el.shortcutsModal) return;
  if (el.shortcutsModal.classList.contains("hidden")) openShortcutsModal();
  else closeShortcutsModal();
}

// ============================================================================
// About & Third-Party Licenses Modal
// ============================================================================
let aboutRequestSeq = 0;

function resolveBuildMode(data) {
  if (typeof data?.build_mode === "string" && data.build_mode.trim()) {
    return data.build_mode.trim();
  }
  if (typeof data?.frozen === "boolean") {
    return data.frozen ? "Frozen .exe" : "Source";
  }
  if (typeof data?.is_frozen === "boolean") {
    return data.is_frozen ? "Frozen .exe" : "Source";
  }
  return "Source";
}

function renderAboutLicenses(licenses) {
  if (!el.aboutLicensesList) return;
  const rows = Array.isArray(licenses) && licenses.length
    ? licenses
    : FALLBACK_THIRD_PARTY_LICENSES;
  const frag = document.createDocumentFragment();
  for (const item of rows) {
    const tr = document.createElement("tr");
    const tdName = document.createElement("td");
    tdName.className = "about-license-name";
    tdName.textContent = String(item?.name || item?.component || "Unknown");

    const tdLic = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = "about-license-spdx";
    badge.textContent = String(item?.license || item?.spdx || "See NOTICE");
    tdLic.appendChild(badge);

    tr.appendChild(tdName);
    tr.appendChild(tdLic);
    frag.appendChild(tr);
  }
  el.aboutLicensesList.replaceChildren(frag);
}

function renderAboutPills(pills) {
  if (!el.aboutEnginesPills) return;
  const frag = document.createDocumentFragment();
  for (const pill of pills) {
    const span = document.createElement("span");
    span.className = `about-pill${pill.tone ? ` is-${pill.tone}` : ""}`;
    const lbl = document.createElement("span");
    lbl.className = "about-pill-label";
    lbl.textContent = `${pill.label}:`;
    const val = document.createElement("span");
    val.className = "about-pill-value";
    val.textContent = String(pill.value);
    span.appendChild(lbl);
    span.appendChild(val);
    frag.appendChild(span);
  }
  el.aboutEnginesPills.replaceChildren(frag);
}

function extractAboutPills(data) {
  const engines = data?.engines && typeof data.engines === "object" ? data.engines : {};
  const ai = data?.ai && typeof data.ai === "object" ? data.ai : {};
  const storage = data?.storage && typeof data.storage === "object" ? data.storage : {};
  const cache = data?.cache && typeof data.cache === "object" ? data.cache : {};
  const vault = data?.vault && typeof data.vault === "object" ? data.vault : {};

  // HEIC
  const heicRaw = engines.heic ?? data?.heic_supported ?? data?.heic;
  const heicOk = typeof heicRaw === "object" && heicRaw !== null
    ? Boolean(heicRaw.available ?? heicRaw.supported ?? heicRaw.enabled)
    : typeof heicRaw === "boolean"
      ? heicRaw
      : Boolean(heicRaw && String(heicRaw).toLowerCase() !== "unavailable");
  const heicText = typeof heicRaw === "string" && heicRaw.trim()
    ? heicRaw.trim()
    : (heicOk ? "Ready" : "Unavailable");

  // RAW
  const rawObj = engines.raw ?? data?.raw;
  const rawCount = Array.isArray(engines.raw_extensions)
    ? engines.raw_extensions.length
    : typeof rawObj === "object" && rawObj !== null
      ? Number(rawObj.formats_count ?? rawObj.format_count ?? rawObj.count ?? (Array.isArray(rawObj.formats) ? rawObj.formats.length : 0))
      : typeof data?.raw_formats_count === "number"
        ? data.raw_formats_count
        : Array.isArray(data?.raw_formats)
          ? data.raw_formats.length
          : typeof data?.raw_formats === "number"
            ? data.raw_formats
            : 0;
  const rawOk = typeof rawObj === "object" && rawObj !== null
    ? Boolean(rawObj.available ?? rawObj.supported ?? rawCount > 0)
    : typeof data?.raw_supported === "boolean"
      ? data.raw_supported
      : rawCount > 0 || Boolean(rawObj);
  const rawText = rawOk
    ? (rawCount > 0 ? `${rawCount} formats` : "Ready")
    : "Unavailable";

  // Video
  const vidRaw = engines.video ?? data?.video_backend ?? data?.video;
  let videoOk = state.videoSupported;
  let videoText = state.videoBackend ? (state.videoBackend.toLowerCase() === "pyav" ? "PyAV" : state.videoBackend) : (state.videoSupported ? "Ready" : "Unavailable");
  if (typeof vidRaw === "object" && vidRaw !== null) {
    videoOk = Boolean(vidRaw.available ?? vidRaw.supported ?? vidRaw.backend);
    videoText = videoOk ? String(vidRaw.backend || "PyAV") : "Unavailable";
  } else if (typeof vidRaw === "string" && vidRaw.trim()) {
    videoOk = vidRaw.toLowerCase() !== "unavailable" && vidRaw.toLowerCase() !== "none";
    videoText = vidRaw.toLowerCase() === "pyav" ? "PyAV" : vidRaw.trim();
  } else if (typeof data?.video_supported === "boolean") {
    videoOk = data.video_supported;
    videoText = videoOk ? (data.video_backend || "PyAV") : "Unavailable";
  }

  // Audio
  const audRaw = engines.audio ?? data?.audio_backend ?? data?.audio;
  let audioOk = state.audioSupported;
  let audioText = state.audioBackend ? (state.audioBackend.toLowerCase() === "pyav" ? "PyAV" : state.audioBackend) : (state.audioSupported ? "Ready" : "Unavailable");
  if (typeof audRaw === "object" && audRaw !== null) {
    audioOk = Boolean(audRaw.available ?? audRaw.supported ?? audRaw.backend);
    audioText = audioOk ? String(audRaw.backend || "Ready") : "Unavailable";
  } else if (typeof audRaw === "string" && audRaw.trim()) {
    audioOk = audRaw.toLowerCase() !== "unavailable" && audRaw.toLowerCase() !== "none";
    audioText = audRaw.toLowerCase() === "pyav" ? "PyAV" : audRaw.trim();
  } else if (typeof data?.audio_supported === "boolean") {
    audioOk = data.audio_supported;
    audioText = audioOk ? (data.audio_backend || "Ready") : "Unavailable";
  }

  // AI Runtime
  const providerRaw = String(
    engines.active_provider ||
    ai.active_provider ||
    ai.runtime ||
    engines.ai_runtime ||
    data?.ai_runtime ||
    data?.active_provider ||
    state.activeProvider ||
    "CPU"
  );
  const isDirectMl = /dml|directml/i.test(providerRaw);
  const aiRuntimeText = isDirectMl
    ? "DirectML"
    : (/cpu/i.test(providerRaw) ? "CPU" : providerRaw.replace(/ExecutionProvider$/i, ""));

  // Active Model
  const activeModelText = String(
    ai.active_model_label ||
    ai.active_model ||
    engines.active_model ||
    data?.active_model ||
    getActiveAiModelLabel() ||
    "None"
  );

  // Cache
  const cacheDbMb = typeof storage.cache_db_mb === "number" && Number.isFinite(storage.cache_db_mb)
    ? storage.cache_db_mb
    : null;
  const cacheBytes = cacheDbMb !== null
    ? Math.round(cacheDbMb * 1024 * 1024)
    : Number(cache.size_bytes ?? data?.cache_size_bytes ?? 0);
  const cacheEntries = storage.cache_entries ?? cache.entry_count ?? cache.entries ?? data?.cache_entries;
  const cacheDisabled = cache.enabled === false;
  const cacheSizeLabel = cacheDbMb !== null && cacheDbMb >= 0.01
    ? `${cacheDbMb.toFixed(2)} MB`
    : formatBytes(cacheBytes);
  const cacheText = cacheDisabled
    ? "Disabled"
    : (typeof cacheEntries === "number" && Number.isFinite(cacheEntries)
      ? `${cacheSizeLabel} (${cacheEntries.toLocaleString()})`
      : cacheSizeLabel);

  // Vault
  const vaultCount = Number(
    storage.vault_count ?? vault.count ?? vault.file_count ?? data?.vault_count ?? state.vaultTotalCount ?? 0
  );
  const vaultBytes = Number(
    storage.vault_bytes ?? vault.size_bytes ?? vault.total_bytes ?? data?.vault_size_bytes ?? state.vaultTotalBytes ?? 0
  );
  const vaultText = `${vaultCount} file${vaultCount === 1 ? "" : "s"} · ${formatBytes(vaultBytes)}`;

  return [
    { label: "HEIC", value: heicText, tone: heicOk ? "ok" : "warn" },
    { label: "RAW", value: rawText, tone: rawOk ? "ok" : "warn" },
    { label: "Video", value: videoText, tone: videoOk ? "ok" : "warn" },
    { label: "Audio", value: audioText, tone: audioOk ? "ok" : "warn" },
    { label: "AI Runtime", value: aiRuntimeText, tone: isDirectMl ? "ok" : "accent" },
    { label: "Model", value: activeModelText, tone: "accent" },
    { label: "Cache", value: cacheText, tone: "" },
    { label: "Vault", value: vaultText, tone: "" },
  ];
}

function renderAboutDiagnostics(data) {
  const versionText = formatVersionBadge(data?.app_version || data?.version || el.appVersion?.textContent || "8.9.1");
  if (el.aboutVersionBadge) {
    el.aboutVersionBadge.textContent = versionText;
  }
  if (el.aboutMetaLine) {
    const parts = [resolveBuildMode(data)];
    const pyVer = data?.python_version || data?.python;
    if (pyVer) parts.push(`Python ${String(pyVer).replace(/^Python\s+/i, "")}`);
    const osInfo = data?.os || data?.platform || data?.os_info;
    if (osInfo) parts.push(String(osInfo));
    el.aboutMetaLine.textContent = parts.join(" · ");
  }
  renderAboutPills(extractAboutPills(data));
  renderAboutLicenses(data?.licenses);
}

async function openAboutModal() {
  if (!el.aboutModal) return;
  hideContextMenu();
  closeSettingsPopover();
  closeCommandPalette();
  closeShortcutsModal();

  const reqId = ++aboutRequestSeq;
  if (el.aboutVersionBadge) {
    el.aboutVersionBadge.textContent = formatVersionBadge(el.appVersion?.textContent || "8.9.1");
  }
  if (el.aboutMetaLine) {
    el.aboutMetaLine.textContent = "Loading runtime diagnostics…";
  }
  renderAboutPills(extractAboutPills(null));
  renderAboutLicenses(FALLBACK_THIRD_PARTY_LICENSES);
  el.aboutModal.classList.remove("hidden");
  el.btnAboutClose?.focus();

  try {
    const data = await apiFetch("/api/diagnostics");
    if (reqId !== aboutRequestSeq || el.aboutModal.classList.contains("hidden")) return;
    renderAboutDiagnostics(data);
  } catch (err) {
    if (reqId !== aboutRequestSeq || el.aboutModal.classList.contains("hidden")) return;
    if (el.aboutMetaLine) {
      el.aboutMetaLine.textContent = `Diagnostics unavailable (${err.message})`;
    }
  }
}

function closeAboutModal() {
  if (!el.aboutModal) return;
  el.aboutModal.classList.add("hidden");
}

function syncUpdateCheckUI({
  checking = false,
  tone = "",
  message = "",
  showReleaseBtn = false,
  releaseBtnStyle = "btn-primary",
  releaseLabel = "Download Update \u2197",
} = {}) {
  for (const checkBtn of [el.btnSettingsCheckUpdates, el.btnAboutCheckUpdates]) {
    if (!checkBtn) continue;
    checkBtn.disabled = Boolean(checking);
    checkBtn.textContent = checking ? "Checking\u2026" : "Check for Updates";
  }

  for (const statusEl of [el.settingsUpdateStatus, el.aboutUpdateStatus]) {
    if (!statusEl) continue;
    statusEl.classList.remove("hidden", "is-up-to-date", "is-update-available", "is-error");
    if (tone === "up-to-date") statusEl.classList.add("is-up-to-date");
    else if (tone === "update-available") statusEl.classList.add("is-update-available");
    else if (tone === "error") statusEl.classList.add("is-error");
    statusEl.textContent = message;
  }

  el.aboutUpdateRow?.classList.remove("hidden");

  for (const relBtn of [el.btnSettingsOpenRelease, el.btnAboutOpenRelease]) {
    if (!relBtn) continue;
    if (showReleaseBtn) {
      relBtn.classList.remove("hidden", "btn-primary", "btn-secondary", "btn-ghost");
      relBtn.classList.add(releaseBtnStyle || "btn-primary");
      relBtn.textContent = releaseLabel;
    } else {
      relBtn.classList.add("hidden");
    }
  }
}

async function checkForAppUpdates() {
  if (state.updateCheckBusy) return;
  state.updateCheckBusy = true;
  syncUpdateCheckUI({
    checking: true,
    tone: "",
    message: "Checking GitHub Releases\u2026",
    showReleaseBtn: false,
  });

  try {
    const res = await apiFetch("/api/system/update-check");
    if (res?.release_url) {
      state.latestReleaseUrl = String(res.release_url).trim() || DEFAULT_GITHUB_RELEASES_URL;
    }
    if (res?.ok && res?.update_available) {
      const latestTag = formatVersionBadge(res.tag_name || res.latest_version || "");
      const currentVer = formatVersionBadge(res.current_version || el.appVersion?.textContent || "");
      syncUpdateCheckUI({
        checking: false,
        tone: "update-available",
        message: `Update available: ${latestTag} (installed: ${currentVer})`,
        showReleaseBtn: true,
        releaseBtnStyle: "btn-primary",
        releaseLabel: `Download ${latestTag} \u2197`,
      });
    } else if (res?.ok) {
      const currentClean = String(res.current_version || el.appVersion?.textContent || "")
        .trim()
        .replace(/^v+/i, "");
      syncUpdateCheckUI({
        checking: false,
        tone: "up-to-date",
        message: `You are up to date (v${currentClean}).`,
        showReleaseBtn: true,
        releaseBtnStyle: "btn-ghost",
        releaseLabel: "GitHub Releases \u2197",
      });
    } else {
      syncUpdateCheckUI({
        checking: false,
        tone: "error",
        message: String(res?.error || "Could not check GitHub Releases."),
        showReleaseBtn: Boolean(res?.release_url),
        releaseBtnStyle: "btn-ghost",
        releaseLabel: "GitHub Releases \u2197",
      });
    }
  } catch (err) {
    syncUpdateCheckUI({
      checking: false,
      tone: "error",
      message: String(err?.message || "Could not check GitHub Releases."),
      showReleaseBtn: false,
    });
  } finally {
    state.updateCheckBusy = false;
  }
}

async function openGitHubReleasePage(url = "") {
  const targetUrl = String(url || state.latestReleaseUrl || DEFAULT_GITHUB_RELEASES_URL).trim() || DEFAULT_GITHUB_RELEASES_URL;
  try {
    await apiFetch("/api/system/open-release-url", {
      method: "POST",
      body: { url: targetUrl },
    });
    showToast("Opened GitHub Releases in your browser.", "info");
  } catch (err) {
    showToast(`Could not open release page: ${err?.message || "Unknown error"}`, "warning");
  }
}

function handleKeyboard(e) {
  if (commandPaletteController.handleKeydown(e)) {
    return;
  }

  const tag = (e.target?.tagName || "").toLowerCase();
  const isInput = tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable;

  if (e.key === "Escape") {
    hideContextMenu();
    closeSettingsPopover();
    closeRecentFoldersPopover();
    closeCullingDropdown();
    closeConsolidateModal();
    closeImportCheckModal();
    closeRenameModal();
    batchRenameController.close();
    galleryExportController.close();
    cardIngestController.close();
    closeShortcutsModal();
    closeAboutModal();
    closeModelsModal();
    closeCatalogExportModal();
    closeAutoTagModal();
    peopleManager.close();
    closeFaceAssignModal();
    closeDocumentDedupModal();
    closeLibraryVideoModal();
    closeReverseFaceModal();
    closeAlbumModal();
    closeXmpEditorModal();
    photobookModal.close();
    vlmController.closeModal();
    closeLibraryHighlightsModal();
    surveyOverlay.close();
    return;
  }

  if (el.surveyOverlay && !el.surveyOverlay.classList.contains("hidden")) {
    return;
  }

  if (
    !isInput &&
    e.key === "?" &&
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    el.reviewOverlay.classList.contains("hidden")
  ) {
    e.preventDefault();
    toggleShortcutsModal();
    return;
  }

  if ((e.ctrlKey || e.metaKey) && !isInput) {
    if (e.key.toLowerCase() === "z" && !el.btnUndo.disabled) {
      e.preventDefault();
      runHistory("undo");
      return;
    }
    if (e.key.toLowerCase() === "y" && !el.btnRedo.disabled) {
      e.preventDefault();
      runHistory("redo");
      return;
    }
  }

  if (isInput || state.activeTab !== "results" || state.mode === "empty") return;

  if (
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    e.key.toLowerCase() === "z" &&
    el.reviewOverlay.classList.contains("hidden")
  ) {
    e.preventDefault();
    inspector.toggleOneToOneZoom();
    return;
  }

  if (
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    e.key.toLowerCase() === "e" &&
    el.reviewOverlay.classList.contains("hidden")
  ) {
    e.preventDefault();
    inspector.jumpToEyeFocus();
    return;
  }

  if (
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    (e.key === "1" || e.key === "2") &&
    el.reviewOverlay.classList.contains("hidden") &&
    state.workspace !== "library" &&
    state.compareSetId !== null &&
    state.compareAPath &&
    state.compareBPath &&
    state.compareAPath !== state.compareBPath
  ) {
    e.preventDefault();
    keepCompareSide(e.key === "1" ? "A" : "B");
    return;
  }

  const flatPaths = getVisibleSets().flatMap((s) => s.metas.map((m) => m.path));
  if (!flatPaths.length) return;

  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const cur = state.focusedPath ? flatPaths.indexOf(state.focusedPath) : -1;
    const next = cur === -1
      ? (e.key === "ArrowDown" ? 0 : flatPaths.length - 1)
      : Math.max(0, Math.min(flatPaths.length - 1, cur + (e.key === "ArrowDown" ? 1 : -1)));
    focusFileRow(flatPaths[next]);
  } else if (e.key === " " && state.focusedPath) {
    e.preventDefault();
    togglePathSelection(state.focusedPath);
  } else if (e.key === "Delete" && state.selectedPaths.size > 0) {
    e.preventDefault();
    runDefaultCleanupAction();
  }
}

// ============================================================================
// Event Wiring & Bootstrap
// ============================================================================
function wireEvents() {
  // Theme & Sidebar Focus Mode
  dashboardController.bindEvents();
  catalogBridgeController.bindEvents();
  el.btnToggleHelpHints?.addEventListener("click", () => {
    const currentlyOn = !document.body.classList.contains("hints-off");
    applyHelpHintsEnabled(!currentlyOn, true);
    showToast(
      !currentlyOn ? "Interactive help hints enabled (?)." : "Interactive help hints hidden.",
      "info"
    );
  });
  bindInteractiveHelpHints();
  el.btnThemeToggle.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next, true);
  });
  el.btnToggleSidebar.addEventListener("click", () => {
    applySidebarCollapsed(!el.workspace.classList.contains("sidebar-collapsed"), true);
  });

  // Navigation Tabs
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  // Undo / Redo
  el.btnUndo.addEventListener("click", () => runHistory("undo"));
  el.btnRedo.addEventListener("click", () => runHistory("redo"));

  // Command Palette (Ctrl+K)
  commandPaletteController.bindEvents();
  batchRenameController.bindEvents();
  galleryExportController.bindEvents();
  cardIngestController.bindEvents();
  el.btnLibImportCard?.addEventListener("click", () => {
    const roots = Array.isArray(libraryView?.roots) ? libraryView.roots : [];
    const onlineRoot =
      roots.find((r) => r && !r.is_offline && r.path) || roots.find((r) => r && r.path);
    cardIngestController.open(onlineRoot?.path || "");
  });

  // Settings Popover & AI Model
  el.btnSettings?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleSettingsPopover();
  });
  el.settingsTabs?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-settings-tab]");
    if (!btn) return;
    e.stopPropagation();
    setSettingsTab(btn.dataset.settingsTab);
  });
  el.btnOpenShortcuts?.addEventListener("click", (e) => {
    e.stopPropagation();
    closeSettingsPopover();
    openShortcutsModal();
  });
  el.selectAiModel?.addEventListener("change", () => {
    selectAiModel(el.selectAiModel.value);
  });
  el.selectComputeDevice?.addEventListener("change", () => {
    setComputeDevice(el.selectComputeDevice.value);
  });
  el.selectSimilarAlgo?.addEventListener("change", updateAiModelInlineUI);
  el.btnOpenAiSettings?.addEventListener("click", (e) => {
    e.stopPropagation();
    openSettingsPopover("ai");
    el.selectAiModel?.focus();
  });
  el.btnCachePrune?.addEventListener("click", pruneHashCache);
  el.btnCacheCompact?.addEventListener("click", compactHashCache);
  el.btnCacheClear?.addEventListener("click", clearHashCache);
  el.selectOfflineThumbCacheMb?.addEventListener("change", async () => {
    const mb = Number(el.selectOfflineThumbCacheMb.value);
    try {
      await apiFetch("/api/settings", {
        method: "PATCH",
        body: { offline_thumb_cache_mb: mb },
      });
      await refreshOfflineThumbCacheStats();
      showToast(
        mb === 0
          ? "Offline USB thumbnail cache disabled."
          : `Offline USB thumbnail cache limit set to ${mb >= 1024 ? `${mb / 1024} GB` : `${mb} MB`}.`,
        "info"
      );
    } catch (err) {
      showToast(`Failed to update offline cache limit: ${err.message}`, "error");
    }
  });
  el.btnClearOfflineThumbCache?.addEventListener("click", async () => {
    try {
      el.btnClearOfflineThumbCache.disabled = true;
      const res = await apiFetch("/api/cache/offline-thumbs/clear", { method: "POST" });
      renderOfflineThumbCacheStats(res);
      showToast(
        `Cleared ${Number(res?.removed_files ?? 0)} cached offline thumbnails (${formatBytes(Number(res?.reclaimed_bytes ?? 0))} freed)`,
        "success"
      );
    } catch (err) {
      showToast(`Failed to clear offline thumbnail cache: ${err.message}`, "error");
      await refreshOfflineThumbCacheStats();
    }
  });
  el.selectDefaultAction?.addEventListener("change", () => {
    applyDefaultAction(el.selectDefaultAction.value);
    saveSettingsPatch({ default_cleanup_action: state.defaultAction });
    showToast(`Default cleanup action set to ${state.defaultAction}.`, "info");
  });
  el.togglePreserveDate?.addEventListener("change", () => {
    applyPreserveEarliestDate(el.togglePreserveDate.checked);
    saveSettingsPatch({ preserve_earliest_date: state.preserveEarliestDate });
    showToast(
      state.preserveEarliestDate
        ? "Earliest file date will be preserved on kept files."
        : "Original timestamps on kept files will remain unchanged.",
      "info"
    );
  });
  el.chkFaceCullingEnabled?.addEventListener("change", () => {
    applyFaceCullingEnabled(el.chkFaceCullingEnabled.checked);
    saveSettingsPatch({ face_culling_enabled: state.faceCullingEnabled });
    showToast(
      state.faceCullingEnabled
        ? "Face & Eye-Focus Culling (ONNX) enabled for next scan."
        : "Face & Eye-Focus Culling disabled.",
      "info"
    );
  });
  el.btnFaceModelsShortcut?.addEventListener("click", (e) => {
    e.stopPropagation();
    openModelsModal();
  });
  el.inputBlinkEarThreshold?.addEventListener("input", () => {
    const val = Number(el.inputBlinkEarThreshold.value);
    if (el.blinkEarValue && Number.isFinite(val)) {
      el.blinkEarValue.textContent = val.toFixed(2);
    }
  });
  el.inputBlinkEarThreshold?.addEventListener("change", async () => {
    applyBlinkEarThreshold(el.inputBlinkEarThreshold.value);
    await saveSettingsPatch({ blink_ear_threshold: state.blinkEarThreshold });
    if (state.sets.length > 0) {
      await fetchResults(true);
    }
  });
  el.toggleIgnoreCompanionPairs?.addEventListener("change", async () => {
    applyIgnoreCompanionPairs(el.toggleIgnoreCompanionPairs.checked);
    await saveSettingsPatch({ ignore_raw_jpeg_pairs: state.ignoreCompanionPairs });
    if (state.sets.length > 0) {
      await fetchResults(true);
    }
    showToast(
      state.ignoreCompanionPairs
        ? "RAW+JPEG & Live-Photo companion pairs are now hidden."
        : "RAW+JPEG & Live-Photo pairs will be compared on next scan.",
      "info"
    );
  });
  el.toggleProtectDerivatives?.addEventListener("change", async () => {
    applyProtectDerivativeCopies(el.toggleProtectDerivatives.checked);
    await saveSettingsPatch({ protect_derivative_copies: state.protectDerivativeCopies });
    if (state.sets.length > 0) {
      await fetchResults(true);
    }
    showToast(
      state.protectDerivativeCopies
        ? "AI-Enhanced & derivative copies are now protected from pairing."
        : "AI-Enhanced & derivative copies will be compared normally.",
      "info"
    );
  });
  el.toggleSyncXmp?.addEventListener("change", () => {
    applySyncXmpSidecars(el.toggleSyncXmp.checked);
    saveSettingsPatch({ sync_xmp_sidecars: state.syncXmpSidecars });
    showToast(
      state.syncXmpSidecars
        ? "Matching sidecars will be synced automatically."
        : "Matching sidecars will not be modified.",
      "info"
    );
  });
  el.inputSidecarExtensions?.addEventListener("change", persistSidecarExtensionsIfChanged);
  el.inputSidecarExtensions?.addEventListener("blur", persistSidecarExtensionsIfChanged);
  el.inputExcludePatterns?.addEventListener("change", persistExcludePatternsIfChanged);
  el.btnResetIgnored?.addEventListener("click", resetIgnoredSets);
  el.selectXmpNaming?.addEventListener("change", () => {
    applyXmpSidecarNaming(el.selectXmpNaming.value);
    saveSettingsPatch({ xmp_sidecar_naming: state.xmpSidecarNaming });
  });
  el.chkCatalogEditedPreviews?.addEventListener("change", () => {
    setShowCatalogEditedPreviews(Boolean(el.chkCatalogEditedPreviews.checked));
  });
  el.selectAutotagLang?.addEventListener("change", () => {
    applyAutoTagLanguage(el.selectAutotagLang.value);
    saveSettingsPatch({ auto_tag_language: state.autoTagLanguage });
  });
  el.chkAutotagSeason?.addEventListener("change", () => {
    applyAutoTagIncludeSeason(el.chkAutotagSeason.checked);
    saveSettingsPatch({ auto_tag_include_season: state.autoTagIncludeSeason });
  });
  el.chkAutotagLocation?.addEventListener("change", () => {
    applyAutoTagIncludeLocation(el.chkAutotagLocation.checked);
    saveSettingsPatch({ auto_tag_include_location: state.autoTagIncludeLocation });
  });
  el.chkAutotagPeople?.addEventListener("change", () => {
    state.autoTagIncludePeople = Boolean(el.chkAutotagPeople.checked);
    saveSettingsPatch({ auto_tag_include_people: state.autoTagIncludePeople });
  });
  el.toggleFaceIdentity?.addEventListener("change", () => {
    state.faceIdentityEnabled = Boolean(el.toggleFaceIdentity.checked);
    syncFaceIdentityStatusPill();
    saveSettingsPatch({ face_identity_enabled: state.faceIdentityEnabled });
    showToast(
      `Local Face Identity Clustering ${state.faceIdentityEnabled ? "enabled" : "disabled"}.`,
      "info"
    );
  });
  el.sliderFaceClusterThreshold?.addEventListener("input", () => {
    const val = Number(el.sliderFaceClusterThreshold.value);
    if (Number.isFinite(val) && el.labelFaceClusterThreshold) {
      el.labelFaceClusterThreshold.textContent = val.toFixed(2);
    }
  });
  el.sliderFaceClusterThreshold?.addEventListener("change", () => {
    const val = Math.max(0.30, Math.min(0.70, Number(el.sliderFaceClusterThreshold.value) || 0.42));
    state.faceClusterThreshold = Math.round(val * 100) / 100;
    if (el.labelFaceClusterThreshold) {
      el.labelFaceClusterThreshold.textContent = state.faceClusterThreshold.toFixed(2);
    }
    saveSettingsPatch({ face_cluster_threshold: state.faceClusterThreshold });
  });
  el.btnOpenPeopleManager?.addEventListener("click", (e) => {
    e.stopPropagation();
    closeSettingsPopover();
    peopleManager.open();
  });
  el.btnSettingsClearPeople?.addEventListener("click", async (e) => {
    e.stopPropagation();
    closeSettingsPopover();
    peopleManager.open();
  });
  el.chipFilterPerson?.addEventListener("click", () => {
    state.personFilter = null;
    renderResults();
    updateSelectionUI();
  });
  el.chipFilterGear?.addEventListener("click", () => {
    state.gearFilter = null;
    renderResults();
    updateSelectionUI();
  });
  el.btnDetectClutter?.addEventListener("click", () => {
    runClutterAnalysis();
  });

  // CSP-safe delegated image error fallback handler (zero inline error attributes)
  document.addEventListener(
    "error",
    (e) => {
      const img = e.target;
      if (!(img instanceof HTMLImageElement)) return;
      const mode = img.dataset.imgFallback;
      if (!mode) return;
      if (mode === "hide") {
        img.style.display = "none";
      } else if (mode === "next") {
        img.style.display = "none";
        const next = img.nextElementSibling;
        if (next) next.classList.remove("hidden");
      } else if (mode === "no-preview") {
        const parent = img.parentElement;
        if (parent) {
          parent.innerHTML = `<span class="file-thumb-fallback">NO PREVIEW</span>`;
        }
      }
    },
    true
  );
  el.inputAutotagMax?.addEventListener("change", () => {
    applyAutoTagMaxPerPhoto(el.inputAutotagMax.value);
    saveSettingsPatch({ auto_tag_max_per_photo: state.autoTagMaxPerPhoto });
  });
  el.toggleExplorerMenu?.addEventListener("change", onToggleExplorerMenu);
  el.btnCopyDiagnostics?.addEventListener("click", (e) => {
    e.stopPropagation();
    closeSettingsPopover();
    copyDiagnostics();
  });
  el.btnExportDiagnostics?.addEventListener("click", async (e) => {
    e.stopPropagation();
    closeSettingsPopover();
    try {
      const res = await apiFetch("/api/diagnostics/export", { method: "POST" });
      const savedPath = res?.path || "";
      showToast(
        savedPath ? `Diagnostics saved to ${savedPath}` : "Diagnostics bundle saved.",
        "success"
      );
    } catch (err) {
      showToast(`Diagnostics export failed: ${err.message}`, "error");
    }
  });
  el.chkVerboseLogging?.addEventListener("change", async () => {
    const verbose = Boolean(el.chkVerboseLogging.checked);
    try {
      const res = await apiFetch("/api/diagnostics/log-level", {
        method: "POST",
        body: { verbose },
      });
      showToast(`Debug logging ${res?.verbose ? "enabled (DEBUG)" : "disabled (INFO)"}.`, "info");
    } catch (err) {
      el.chkVerboseLogging.checked = !verbose;
      showToast(`Failed to update log level: ${err.message}`, "error");
    }
  });
  el.btnOpenAbout?.addEventListener("click", (e) => {
    e.stopPropagation();
    closeSettingsPopover();
    openAboutModal();
  });
  el.btnSettingsCheckUpdates?.addEventListener("click", (e) => {
    e.stopPropagation();
    checkForAppUpdates();
  });
  el.btnSettingsOpenRelease?.addEventListener("click", (e) => {
    e.stopPropagation();
    openGitHubReleasePage(state.latestReleaseUrl);
  });
  // On-Demand AI Model Manager Modal & Personal Taste
  modelManagerController.bindEvents();
  // Phone / Tablet Pairing (QR Mobile Companion)
  mobileCompanionController.bindEvents();

  // Keyboard Shortcuts Modal
  el.btnShortcutsClose?.addEventListener("click", closeShortcutsModal);
  el.shortcutsModal?.addEventListener("click", (e) => {
    if (e.target === el.shortcutsModal) closeShortcutsModal();
  });

  // About & Third-Party Licenses Modal
  el.btnAboutCloseX?.addEventListener("click", closeAboutModal);
  el.btnAboutClose?.addEventListener("click", closeAboutModal);
  el.btnAboutCheckUpdates?.addEventListener("click", () => {
    checkForAppUpdates();
  });
  el.btnAboutOpenRelease?.addEventListener("click", () => {
    openGitHubReleasePage(state.latestReleaseUrl);
  });
  el.btnAboutCopyDiagnostics?.addEventListener("click", copyDiagnostics);
  el.aboutModal?.addEventListener("click", (e) => {
    if (e.target === el.aboutModal) closeAboutModal();
  });

  // Profiles
  el.selectProfile.addEventListener("change", () => loadProfileByName(el.selectProfile.value));
  el.btnLoadProfile.addEventListener("click", () => loadProfileByName(el.selectProfile.value));
  el.btnSaveProfile.addEventListener("click", saveCurrentProfile);
  el.inputProfileName.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      saveCurrentProfile();
    }
  });
  el.btnDeleteProfile.addEventListener("click", deleteSelectedProfile);

  // Session Banner
  el.btnRestoreSession.addEventListener("click", restorePreviousSession);
  el.btnDismissSession.addEventListener("click", () => el.sessionBanner.classList.add("hidden"));

  // Review Mode & Knockout Survey View
  el.btnReviewMode.addEventListener("click", openReviewMode);
  el.btnSurveyMode?.addEventListener("click", () => openSurveyMode());
  el.btnOpenInLibrary?.addEventListener("click", () => openSessionInLibrary());
  el.btnInspectorOcrQuick?.addEventListener("click", () => runInspectorOcr(null, { force: false, openPanel: true }));
  xmpEditorController.bindEvents();
  albumsModalController.bindEvents();
  reverseFaceController.bindEvents();
  el.btnLibHlCloseX?.addEventListener("click", closeLibraryHighlightsModal);
  el.btnLibHlCancel?.addEventListener("click", closeLibraryHighlightsModal);
  el.libHighlightsModal?.addEventListener("click", (e) => {
    if (e.target === el.libHighlightsModal) closeLibraryHighlightsModal();
  });
  el.libHighlightsModal?.querySelectorAll("[data-lib-hl-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (el.inputLibHlCount) el.inputLibHlCount.value = btn.dataset.libHlPreset;
    });
  });
  el.inputLibHlDiversity?.addEventListener("input", () => {
    if (el.libHlDiversityVal) {
      el.libHlDiversityVal.textContent = `${Math.round(Number(el.inputLibHlDiversity.value || 0.5) * 100)}%`;
    }
  });
  el.inputLibHlTaste?.addEventListener("input", () => {
    if (el.libHlTasteVal) {
      el.libHlTasteVal.textContent = `${Math.round(Number(el.inputLibHlTaste.value || 0))}%`;
    }
  });
  el.btnLibHlRun?.addEventListener("click", async () => {
    const count = Math.max(1, Math.min(200, Math.round(Number(el.inputLibHlCount?.value || 25))));
    const diversity = Number(el.inputLibHlDiversity?.value ?? 0.5);
    const tastePct = Number(el.inputLibHlTaste?.value ?? 0);
    const excludeBlinks = Boolean(el.chkLibHlExcludeBlinks?.checked);
    const excludeBlurry = Boolean(el.chkLibHlExcludeBlurry?.checked);
    const excludeDocuments = Boolean(el.chkLibHlExcludeDocuments ? el.chkLibHlExcludeDocuments.checked : true);
    if (el.btnLibHlRun) {
      el.btnLibHlRun.disabled = true;
      el.btnLibHlRun.textContent = "Picking…";
    }
    try {
      const res = await libraryView.runHighlights({
        count,
        diversity,
        exclude_blinks: excludeBlinks,
        exclude_blurry: excludeBlurry,
        exclude_documents: excludeDocuments,
        personal_taste_weight: tastePct / 100,
      });
      closeLibraryHighlightsModal();
      showToast(
        `Picked ${Number(res?.total ?? 0)} Smart Highlight(s) from ${Number(res?.candidate_count ?? 0).toLocaleString()} candidates.`,
        "success"
      );
    } catch (err) {
      showToast(`Smart Highlights failed: ${err.message}`, "error");
    } finally {
      if (el.btnLibHlRun) {
        el.btnLibHlRun.disabled = false;
        el.btnLibHlRun.textContent = "Pick Highlights";
      }
    }
  });
  el.btnInspectorOcr?.addEventListener("click", () => runInspectorOcr(null, { force: true, openPanel: true }));
  el.btnInspectorOcrCopy?.addEventListener("click", async () => {
    if (!state.inspectorOcrText) return;
    await copyToClipboard(state.inspectorOcrText);
    showToast("Copied OCR text to clipboard.", "success");
  });
  el.btnInspectorOcrBoxes?.addEventListener("click", () => {
    state.inspectorOcrBoxesVisible = !state.inspectorOcrBoxesVisible;
    el.btnInspectorOcrBoxes.setAttribute("aria-pressed", String(state.inspectorOcrBoxesVisible));
    el.btnInspectorOcrBoxes.classList.toggle("active", state.inspectorOcrBoxesVisible);
    renderInspectorOcrBoxes();
  });
  el.btnInspectorOcrClose?.addEventListener("click", () => {
    el.inspectorOcrPanel?.classList.add("hidden");
    state.inspectorOcrBoxesVisible = false;
    renderInspectorOcrBoxes();
  });
  el.btnOcrDocCloseX?.addEventListener("click", closeDocumentDedupModal);
  el.btnOcrDocClose?.addEventListener("click", closeDocumentDedupModal);
  el.btnOcrDocRefresh?.addEventListener("click", () => openDocumentDedupModal());
  el.ocrDocModal?.addEventListener("click", (e) => {
    if (e.target === el.ocrDocModal) closeDocumentDedupModal();
  });
  el.btnCullingMenu?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleCullingDropdown();
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#culling-menu-wrap")) closeCullingDropdown();
  });
  el.btnLibVideoCloseX?.addEventListener("click", closeLibraryVideoModal);
  el.btnHeaderJobCancel?.addEventListener("click", async () => {
    if (!_activeHeaderJob?.cancel_url) return;
    const lbl = _activeHeaderJob.label || "job";
    try {
      await apiFetch(_activeHeaderJob.cancel_url, { method: "POST" });
      showToast(`Cancelling ${lbl}…`, "info");
      pollHeaderJobs();
    } catch (err) {
      showToast(`Could not cancel ${lbl}: ${err.message}`, "error");
    }
  });
  el.btnLibVideoClose?.addEventListener("click", closeLibraryVideoModal);
  el.libVideoModal?.addEventListener("click", (e) => {
    if (e.target === el.libVideoModal) closeLibraryVideoModal();
  });
  el.libVideoPlayer?.addEventListener("timeupdate", () => {
    if (el.libVideoTsPill) {
      el.libVideoTsPill.textContent = formatVideoTsLabel(el.libVideoPlayer.currentTime || 0);
    }
  });
  el.btnLibVideoGrab?.addEventListener("click", () => {
    if (!state.libVideoPath || !el.libVideoPlayer) return;
    grabVideoFrame(state.libVideoPath, el.libVideoPlayer.currentTime || 0, el.btnLibVideoGrab);
  });
  el.inspectorBody?.addEventListener("click", (e) => {
    const grabBtn = e.target.closest("[data-grab-frame-path]");
    if (!grabBtn) return;
    const vPath = grabBtn.dataset.grabFramePath;
    const card = grabBtn.closest(".video-compare-card");
    const videoEl = card?.querySelector("video");
    const ts = videoEl ? Number(videoEl.currentTime || 0) : 0;
    grabVideoFrame(vPath, ts, grabBtn);
  });
  el.btnWsSession?.addEventListener("click", () => switchWorkspace("session"));
  el.btnWsLibrary?.addEventListener("click", () => switchWorkspace("library"));
  window.addEventListener("focus", () => {
    if (state.surveyPopoutActive) syncSurveyPopoutKnockouts();
  });

  // View Mode (List / Grid) & View Density
  el.viewModeControl?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-view]");
    if (btn) applyViewMode(btn.dataset.view, true);
  });
  el.densityControl?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-density]");
    if (btn) applyDensity(btn.dataset.density, true);
  });

  // Folders
  const pickAndAddFolder = async () => {
    try {
      const res = await apiFetch("/api/dialog/folder", { method: "POST" });
      if (res.path && !state.folders.includes(res.path)) {
        state.folders.push(res.path);
        renderFolders();
      }
    } catch (err) {
      showToast(`Could not open folder picker: ${err.message}`, "error");
    }
  };
  el.btnAddFolder.addEventListener("click", pickAndAddFolder);
  el.btnOpenImportCheck?.addEventListener("click", openImportCheckModal);
  el.btnTogglePasteFolder?.addEventListener("click", () => togglePasteFolderBox());
  el.btnRecentFolders?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleRecentFoldersPopover();
  });
  el.recentFoldersList?.addEventListener("click", (e) => {
    const item = e.target.closest("[data-recent-folder-idx]");
    if (!item) return;
    const idx = Number(item.dataset.recentFolderIdx);
    const folder = state.recentFolders[idx];
    if (folder) addFolderFromRecent(folder);
  });
  el.btnClearRecentFolders?.addEventListener("click", (e) => {
    e.stopPropagation();
    clearRecentFolders();
  });
  el.btnSubmitPasteFolder?.addEventListener("click", submitPastedFolders);
  el.inputPasteFolder?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submitPastedFolders();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      togglePasteFolderBox(false);
    }
  });
  el.btnClearFolders.addEventListener("click", () => {
    state.folders = [];
    state.protectedFolders.clear();
    renderFolders();
  });
  el.folderList.addEventListener("click", (e) => {
    const lockBtn = e.target.closest("[data-toggle-protect]");
    if (lockBtn) {
      const idx = Number(lockBtn.dataset.toggleProtect);
      const folder = state.folders[idx];
      if (!folder) return;
      if (state.protectedFolders.has(folder)) {
        state.protectedFolders.delete(folder);
      } else {
        state.protectedFolders.add(folder);
      }
      renderFolders();
      return;
    }
    const rm = e.target.closest("[data-remove-folder]");
    if (!rm) return;
    const idx = Number(rm.dataset.removeFolder);
    const removed = state.folders.splice(idx, 1)[0];
    if (removed) state.protectedFolders.delete(removed);
    renderFolders();
  });

  // Scan Mode & Threshold
  el.scanModeControl.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mode]");
    if (btn) {
      updateModeUI(btn.dataset.mode);
      if (btn.dataset.mode === "keywords" && !state.scanning) {
        el.inputKeywordQuery?.focus();
      }
    }
  });
  el.inputKeywordQuery?.addEventListener("input", () => {
    state.keywordQuery = el.inputKeywordQuery.value;
    renderKeywordParsedChips(state.keywordQuery);
  });
  el.inputKeywordQuery?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      state.keywordQuery = el.inputKeywordQuery.value.trim();
      renderKeywordParsedChips(state.keywordQuery);
      startScan();
    }
  });
  el.keywordSensitivityControl?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-sensitivity]");
    if (btn && !btn.disabled) {
      setKeywordSensitivity(btn.dataset.sensitivity);
    }
  });
  el.keywordQuickChips?.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-keyword-chip]");
    if (!chip || chip.disabled || state.scanning) return;
    const kw = (chip.dataset.keywordChip || chip.textContent || "").trim();
    if (!kw) return;
    state.keywordQuery = kw;
    if (el.inputKeywordQuery) el.inputKeywordQuery.value = kw;
    renderKeywordParsedChips(kw);
    if (state.folders.length > 0) {
      startScan();
    } else {
      el.inputKeywordQuery?.focus();
      showToast("Add at least one folder to search.", "info");
    }
  });
  el.inputHighlightCount?.addEventListener("input", () => {
    const val = Math.max(1, Math.min(200, Math.round(Number(el.inputHighlightCount.value) || 25)));
    state.highlightCount = val;
    if (el.highlightCountValue) el.highlightCountValue.textContent = String(val);
  });
  el.inputHighlightDiversity?.addEventListener("input", () => {
    const raw = Number(el.inputHighlightDiversity.value);
    const val = Number.isFinite(raw) ? Math.max(0, Math.min(1, raw)) : 0.5;
    state.highlightDiversity = val;
    if (el.highlightDiversityValue) el.highlightDiversityValue.textContent = `${Math.round(val * 100)}%`;
  });
  el.chkHighlightExcludeBlinks?.addEventListener("change", () => {
    state.highlightExcludeBlinks = Boolean(el.chkHighlightExcludeBlinks.checked);
  });
  el.chkHighlightExcludeBlurry?.addEventListener("change", () => {
    state.highlightExcludeBlurry = Boolean(el.chkHighlightExcludeBlurry.checked);
  });
  el.chkHighlightExcludeDocuments?.addEventListener("change", () => {
    state.highlightExcludeDocuments = Boolean(el.chkHighlightExcludeDocuments.checked);
  });
  el.btnPickQueryImage?.addEventListener("click", () => {
    pickQueryImage();
  });
  el.inputQueryImagePath?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      validateAndSetQueryImage(el.inputQueryImagePath.value);
    }
  });
  el.inputThreshold.addEventListener("input", () => {
    el.thresholdValue.textContent = el.inputThreshold.value;
  });
  el.inputVideoThreshold.addEventListener("input", () => {
    el.videoThresholdValue.textContent = el.inputVideoThreshold.value;
  });
  el.inputAudioThreshold?.addEventListener("input", () => {
    if (el.audioThresholdValue) {
      el.audioThresholdValue.textContent = el.inputAudioThreshold.value;
    }
  });

  // Start / Cancel Scan
  el.btnStartScan.addEventListener("click", startScan);
  el.btnCancelScan.addEventListener("click", cancelScan);

  // Results Toolbar
  el.selectSmartSelect.addEventListener("change", () => applySmartSelect(el.selectSmartSelect.value));
  el.btnActionTrash.addEventListener("click", () => processSelectedFiles("trash"));
  el.btnActionQuarantine.addEventListener("click", () => processSelectedFiles("quarantine"));
  el.btnActionVault.addEventListener("click", () => processSelectedFiles("vault"));
  el.btnActionHardlink.addEventListener("click", hardlinkSelectedFiles);
  autoTagController.bindEvents();
  el.selectExport.addEventListener("change", () => runExport(el.selectExport.value));

  let searchTimer = null;
  el.inputSearch.addEventListener("input", () => {
    const val = el.inputSearch.value.trim();
    el.btnClearSearch.classList.toggle("hidden", !val);
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.query = val;
      fetchResults(true);
    }, 150);
  });
  el.btnClearSearch.addEventListener("click", () => {
    el.inputSearch.value = "";
    el.btnClearSearch.classList.add("hidden");
    state.query = "";
    fetchResults(true);
  });
  el.selectSort.addEventListener("change", () => {
    state.sort = el.selectSort.value;
    fetchResults(true);
  });
  el.resultFilterChips?.addEventListener("click", (e) => {
    const resChip = e.target.closest("[data-result-filter]");
    if (resChip) {
      setResultFilter(resChip.dataset.resultFilter);
      return;
    }
    const quickChip = e.target.closest("[data-quick-filter]");
    if (quickChip) {
      setQuickFilter(quickChip.dataset.quickFilter);
    }
  });

  // Virtual Scrolling: rAF scroll & ResizeObserver
  el.resultsList.addEventListener("scroll", scheduleVirtualRender, { passive: true });
  if (typeof ResizeObserver !== "undefined") {
    const resultsResizeObserver = new ResizeObserver(() => scheduleVirtualRender());
    resultsResizeObserver.observe(el.resultsList);
  }

  // Delegated Row Clicks, Quick-Start Empty Actions & Context Menu
  el.resultsList.addEventListener("click", (e) => {
    if (e.target.closest("#btn-empty-add-folder")) {
      pickAndAddFolder();
      return;
    }
    if (e.target.closest("#btn-empty-import-check")) {
      openImportCheckModal();
      return;
    }
    if (e.target.closest("#btn-empty-load-profile")) {
      openCommandPalette("Profile ");
      return;
    }
    if (e.target.closest("#btn-empty-restore-session")) {
      restorePreviousSession();
      return;
    }
    if (e.target.closest("[data-reset-result-filter]") || e.target.closest("[data-reset-quick-filter]")) {
      resetAllResultFilters();
      return;
    }
    const ignoreSetBtn = e.target.closest("[data-ignore-set]");
    if (ignoreSetBtn) {
      e.stopPropagation();
      ignoreSet(ignoreSetBtn.dataset.ignoreSet);
      return;
    }
    const toggleWinnerBadgeBtn = e.target.closest("[data-toggle-winner]");
    if (toggleWinnerBadgeBtn) {
      e.stopPropagation();
      toggleWinnerMark(toggleWinnerBadgeBtn.dataset.toggleWinner);
      return;
    }
    const toggleLoserBadgeBtn = e.target.closest("[data-toggle-loser]");
    if (toggleLoserBadgeBtn) {
      e.stopPropagation();
      toggleLoserMark(toggleLoserBadgeBtn.dataset.toggleLoser);
      return;
    }
    const sessEnlargeBtn = e.target.closest("[data-sess-enlarge]");
    if (sessEnlargeBtn) {
      e.stopPropagation();
      const targetPath = sessEnlargeBtn.dataset.sessEnlarge || "";
      if (targetPath) {
        state.focusedPath = targetPath;
        openLibrarySinglePreview(targetPath);
      }
      return;
    }
    const sessQuickXmpBtn = e.target.closest("[data-sess-quick-xmp]");
    if (sessQuickXmpBtn) {
      e.stopPropagation();
      const targetPath = sessQuickXmpBtn.dataset.sessQuickXmp || "";
      if (targetPath) openXmpEditorModal([targetPath]);
      return;
    }
    const sessQuickStarBtn = e.target.closest("[data-sess-quick-star]");
    if (sessQuickStarBtn) {
      e.stopPropagation();
      const targetPath = sessQuickStarBtn.dataset.sessPath || "";
      const starVal = Number(sessQuickStarBtn.dataset.sessQuickStar || 0);
      const found = findMetaAndSet(targetPath);
      if (targetPath) {
        const curRating = Number(found?.meta?.xmp_rating || found?.meta?.lr_rating || 0);
        const nextRating = curRating === starVal ? 0 : starVal;
        apiFetch("/api/xmp/metadata", { method: "POST", body: { paths: [targetPath], rating: nextRating } })
          .then((res) => {
            if (res) updateUndoRedoUI(res);
            if (found?.meta) found.meta.xmp_rating = nextRating;
            if (typeof libraryView !== "undefined" && libraryView) libraryView.markDirty([targetPath]);
            renderResults();
            showToast(nextRating > 0 ? `Saved ${nextRating}★ to .xmp (Ctrl+Z Undo)` : "Cleared star rating (.xmp)", "success");
          })
          .catch((err) => showToast(`Quick rating failed: ${err.message}`, "error"));
      }
      return;
    }
    const sessQuickLabelBtn = e.target.closest("[data-sess-quick-label]");
    if (sessQuickLabelBtn) {
      e.stopPropagation();
      const targetPath = sessQuickLabelBtn.dataset.sessPath || "";
      const lblVal = String(sessQuickLabelBtn.dataset.sessQuickLabel || "");
      const found = findMetaAndSet(targetPath);
      if (targetPath) {
        const curLbl = String(found?.meta?.xmp_label || "").trim().toLowerCase();
        const nextLabel = curLbl === lblVal.toLowerCase() ? "" : lblVal;
        apiFetch("/api/xmp/metadata", { method: "POST", body: { paths: [targetPath], label: nextLabel } })
          .then((res) => {
            if (res) updateUndoRedoUI(res);
            if (found?.meta) found.meta.xmp_label = nextLabel;
            if (typeof libraryView !== "undefined" && libraryView) libraryView.markDirty([targetPath]);
            renderResults();
            showToast(nextLabel ? `Saved ${nextLabel} label to .xmp (Ctrl+Z Undo)` : "Cleared color label (.xmp)", "success");
          })
          .catch((err) => showToast(`Quick label failed: ${err.message}`, "error"));
      }
      return;
    }
    const selectDupesBtn = e.target.closest("[data-select-dupes]");
    if (selectDupesBtn) {
      e.stopPropagation();
      toggleSetDupes(selectDupesBtn.dataset.selectDupes);
      return;
    }
    const changeRefBtn = e.target.closest("[data-change-reference]");
    if (changeRefBtn) {
      e.stopPropagation();
      pickQueryImage().then((picked) => {
        if (picked && state.folders.length > 0 && !state.scanning) {
          startScan();
        }
      });
      return;
    }
    const keywordInlineBtn = e.target.closest("[data-keyword-inline-submit]");
    if (keywordInlineBtn) {
      e.stopPropagation();
      runInlineKeywordSearch();
      return;
    }
    const pinABtn = e.target.closest("[data-pin-a]");
    if (pinABtn) {
      e.stopPropagation();
      pinCompareA(pinABtn.dataset.pinA);
      return;
    }
    const row = e.target.closest(".file-row, .grid-card");
    if (!row) {
      const setHeader = e.target.closest(".set-card-header, .grid-set-header");
      if (setHeader && !e.target.closest("button, a, input, select")) {
        const setEl = setHeader.closest("[data-set-id]");
        const setId = setEl?.dataset?.setId;
        if (setId !== undefined) {
          const dupSet = state.sets.find((s) => String(s.id) === String(setId));
          if (dupSet?.metas?.length) {
            const bestMeta = getBestMetaForSet(dupSet) || dupSet.metas[0];
            const focusMeta = dupSet.metas.find((m) => m.path !== bestMeta.path) || bestMeta;
            focusFileRow(focusMeta.path);
          }
        }
      }
      return;
    }
    const path = row.dataset.path;
    const isSearchMode =
      state.mode === "highlights" ||
      state.mode === "keywords" ||
      state.mode === "reverse" ||
      state.mode === "all_photos";
    if (e.target.classList.contains("file-checkbox")) {
      if (row.dataset.protected === "1") {
        e.preventDefault();
        return;
      }
      if (e.shiftKey) {
        e.preventDefault();
        selectPathRange(path);
        return;
      }
      togglePathSelection(path);
      return;
    }
    if (e.shiftKey) {
      if (isSearchMode) {
        selectPathRange(path);
      } else {
        pinCompareA(path);
      }
      return;
    }
    focusFileRow(path);
  });

  // Inline Keyword Follow-Up Search (Enter submits immediately)
  el.resultsList.addEventListener("keydown", (e) => {
    const inlineInput = e.target.closest?.(".keyword-inline-input");
    if (!inlineInput) return;
    if (e.key === "Enter") {
      e.preventDefault();
      runInlineKeywordSearch(inlineInput);
    }
  });

  // Double-click on Thumbnail or Grid Card opens file externally
  el.resultsList.addEventListener("dblclick", (e) => {
    if (e.target.classList.contains("file-checkbox")) return;
    const card = e.target.closest(".grid-card");
    if (card?.dataset.path) {
      e.preventDefault();
      openPath(card.dataset.path, "file");
      return;
    }
    const thumb = e.target.closest(".file-thumb, .file-thumb-wrap");
    if (!thumb) return;
    const row = thumb.closest(".file-row");
    if (!row?.dataset.path) return;
    e.preventDefault();
    openPath(row.dataset.path, "file");
  });

  // Smart Consolidate Modal
  el.btnConsolidateClose?.addEventListener("click", closeConsolidateModal);
  el.btnConsolidateCancel?.addEventListener("click", closeConsolidateModal);
  el.consolidateModal?.addEventListener("click", (e) => {
    if (e.target === el.consolidateModal) closeConsolidateModal();
  });
  el.btnConsolidateBrowse?.addEventListener("click", browseConsolidateTargetDir);
  el.btnConsolidatePreview?.addEventListener("click", previewConsolidate);
  el.btnConsolidateRun?.addEventListener("click", runConsolidate);
  el.consolidateTargetDir?.addEventListener("input", resetConsolidatePreview);
  el.consolidateOrganizeDate?.addEventListener("change", resetConsolidatePreview);
  document.querySelectorAll('input[name="consolidate-action"]').forEach((radio) => {
    radio.addEventListener("change", resetConsolidatePreview);
  });
  el.resultsList.addEventListener("contextmenu", (e) => {
    const row = e.target.closest(".file-row, .grid-card");
    if (!row) {
      const setHeader = e.target.closest(".set-card-header, .grid-set-header");
      if (setHeader && !e.target.closest("button, a, input, select")) {
        const setEl = setHeader.closest("[data-set-id]");
        const setId = setEl?.dataset?.setId;
        if (setId !== undefined) {
          const dupSet = state.sets.find((s) => String(s.id) === String(setId));
          if (dupSet?.metas?.length) {
            const bestMeta = getBestMetaForSet(dupSet) || dupSet.metas[0];
            const focusMeta = dupSet.metas.find((m) => m.path !== bestMeta.path) || bestMeta;
            focusFileRow(focusMeta.path);
          }
        }
      }
      return;
    }
    e.preventDefault();
    focusFileRow(row.dataset.path);
    showContextMenu(e.clientX, e.clientY, row.dataset.path);
  });

  // Context Menu, Settings & Recent Folders outside-click dismissal
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#context-menu")) hideContextMenu();
    if (!e.target.closest("#settings-popover") && !e.target.closest("#btn-settings")) {
      closeSettingsPopover();
    }
    if (!e.target.closest("#recent-folders-popover") && !e.target.closest("#btn-recent-folders")) {
      closeRecentFoldersPopover();
    }
  });

  // 1-Click Import-Check Wizard Modal
  el.btnImportCheckClose?.addEventListener("click", closeImportCheckModal);
  el.btnImportCheckCancel?.addEventListener("click", closeImportCheckModal);
  el.importCheckModal?.addEventListener("click", (e) => {
    if (e.target === el.importCheckModal) closeImportCheckModal();
  });
  el.btnImportBrowseNew?.addEventListener("click", () => browseImportCheckFolder(el.inputImportNewFolder));
  el.btnImportBrowseArchive?.addEventListener("click", () => browseImportCheckFolder(el.inputImportArchiveFolder));
  el.btnImportCheckStart?.addEventListener("click", startImportCheck);
  [el.inputImportNewFolder, el.inputImportArchiveFolder].forEach((input) => {
    input?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        startImportCheck();
      }
    });
  });
  el.contextMenu.addEventListener("click", (e) => {
    const item = e.target.closest("[data-ctx]");
    if (!item || item.disabled || !state.contextPath) return;
    const p = state.contextPath;
    const source = state.contextSource || "session";
    const action = item.dataset.ctx;
    hideContextMenu();
    if (action === "open-file") openPath(p, "file");
    else if (action === "open-folder") openPath(p, "folder");
    else if (action === "copy-path") copyToClipboard(p);
    else if (action === "rename-file") openRenameModal(p);
    else if (action === "batch-rename") {
      const renamePaths =
        source === "library" && libraryView.selectedPaths.size > 1 && libraryView.selectedPaths.has(p)
          ? [...libraryView.selectedPaths]
          : source !== "library" && state.selectedPaths.size > 1 && state.selectedPaths.has(p)
            ? [...state.selectedPaths]
            : [p];
      batchRenameController.open(renamePaths);
    }
    else if (action === "fix-exif-date") fixExifDates([p]);
    else if (action === "find-similar") {
      if (source === "library") {
        switchWorkspace("session");
        switchTab("results");
        if (!state.folders.length) {
          const parentDir = String(p).replace(/[\\/][^\\/]+$/, "");
          if (parentDir) {
            state.folders.push(parentDir);
            renderFolders();
          }
        }
      }
      findSimilarToImage(p);
    }
    else if (action === "auto-tag") {
      if (source === "library" && libraryView.selectedPaths.size > 1 && libraryView.selectedPaths.has(p)) {
        openAutoTagModal([...libraryView.selectedPaths]);
      } else if (source !== "library" && state.selectedPaths.size > 1 && state.selectedPaths.has(p)) {
        openAutoTagModal([...state.selectedPaths]);
      } else {
        openAutoTagModal([p]);
      }
    }
    else if (action === "identify-faces") identifyFacesInPhoto(p);
    else if (action === "extract-ocr") runInspectorOcr(p, { force: false, openPanel: true, fromLibrary: source === "library" });
    else if (action === "edit-xmp") {
      if (source === "library" && libraryView.selectedPaths.size > 1 && libraryView.selectedPaths.has(p)) {
        openXmpEditorModal([...libraryView.selectedPaths]);
      } else if (source !== "library" && state.selectedPaths.size > 1 && state.selectedPaths.has(p)) {
        openXmpEditorModal([...state.selectedPaths]);
      } else {
        openXmpEditorModal([p]);
      }
    }
    else if (action === "vlm-caption") {
      const capPaths =
        source === "library" && libraryView.selectedPaths.size > 1 && libraryView.selectedPaths.has(p)
          ? [...libraryView.selectedPaths].slice(0, 20)
          : source !== "library" && state.selectedPaths.size > 1 && state.selectedPaths.has(p)
            ? [...state.selectedPaths].slice(0, 20)
            : [p];
      vlmController.openCaption(capPaths);
    }
    else if (action === "vlm-compare") {
      const cmpPaths =
        source === "library"
          ? [...libraryView.selectedPaths].slice(0, 8)
          : [...state.selectedPaths].slice(0, 8);
      vlmController.openCompare(cmpPaths);
    }
    else if (action === "add-to-album") {
      const targetPaths =
        source === "library" && libraryView.selectedPaths.size > 1 && libraryView.selectedPaths.has(p)
          ? [...libraryView.selectedPaths]
          : source !== "library" && state.selectedPaths.size > 1 && state.selectedPaths.has(p)
            ? [...state.selectedPaths]
            : [p];
      openAlbumModal({ mode: "add", paths: targetPaths });
    }
    else if (action === "export-gallery") {
      const galleryPaths =
        source === "library" && libraryView.selectedPaths.size > 1 && libraryView.selectedPaths.has(p)
          ? [...libraryView.selectedPaths]
          : source !== "library" && state.selectedPaths.size > 1 && state.selectedPaths.has(p)
            ? [...state.selectedPaths]
            : [p];
      galleryExportController.open({
        paths: galleryPaths,
        scope: "paths",
        defaultTitle: source === "library" ? "Library Selection" : "Photo Selection",
      });
    }
    else if (action === "open-survey") {
      if (source === "library") {
        if (libraryView.selectedPaths.size >= 2 && libraryView.selectedPaths.has(p)) {
          openSurveyMode([...libraryView.selectedPaths].slice(0, 36), "Library Survey");
        } else {
          const pagePaths = libraryView.items.map((it) => it.path).filter(Boolean);
          const idx = pagePaths.indexOf(p);
          const start = Math.max(0, idx - 2);
          const slice = idx >= 0 ? pagePaths.slice(start, start + 9) : [p];
          openSurveyMode(slice.includes(p) ? slice : [p, ...slice].slice(0, 9), "Library Survey");
        }
      } else {
        openSurveyMode([p], `Survey — ${getFileBasename(p)}`);
      }
    }
    else if (action === "toggle-winner") {
      toggleWinnerMark(p);
    }
    else if (action === "toggle-loser") {
      toggleLoserMark(p);
    }
    else if (action === "toggle-select") {
      if (source === "library") libraryView.toggleSelectPath(p);
      else togglePathSelection(p);
    }
  });

  // Rename Modal
  el.btnRenameCancel?.addEventListener("click", closeRenameModal);
  el.btnRenameConfirm?.addEventListener("click", confirmRenameModal);
  el.renameModal?.addEventListener("click", (e) => {
    if (e.target === el.renameModal) closeRenameModal();
  });
  el.inputRenameName?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      confirmRenameModal();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeRenameModal();
    }
  });

  // Vault Actions & Live Search
  el.vaultSearchInput?.addEventListener("input", () => {
    state.vaultQuery = el.vaultSearchInput.value;
    el.btnClearVaultSearch?.classList.toggle("hidden", !state.vaultQuery.trim());
    renderVault();
  });
  el.btnClearVaultSearch?.addEventListener("click", () => {
    if (el.vaultSearchInput) el.vaultSearchInput.value = "";
    state.vaultQuery = "";
    el.btnClearVaultSearch.classList.add("hidden");
    renderVault();
  });
  el.btnVaultSelectAll.addEventListener("click", () => {
    getFilteredVaultItems().forEach((i) => state.selectedVaultNames.add(i.vaulted_name || i.name));
    renderVault();
  });
  el.btnVaultDeselectAll.addEventListener("click", () => {
    state.selectedVaultNames.clear();
    renderVault();
  });
  el.btnVaultEmpty?.addEventListener("click", emptyVault);
  el.btnVaultRestore.addEventListener("click", async () => {
    const names = [...state.selectedVaultNames];
    if (!names.length) return;
    try {
      await apiFetch("/api/vault/restore", { method: "POST", body: { vaulted_names: names } });
      showToast(`Restored ${names.length} file(s) from vault.`, "success");
      await fetchVault();
    } catch (err) {
      showToast(`Restore failed: ${err.message}`, "error");
    }
  });
  el.btnVaultDelete.addEventListener("click", async () => {
    const names = [...state.selectedVaultNames];
    if (!names.length) return;
    const confirmed = await showConfirmModal(
      "Permanently Delete Vault Files",
      `Permanently delete ${names.length} file(s) from the Recovery Vault? This cannot be undone.`,
      "Delete Permanently"
    );
    if (!confirmed) return;
    try {
      await apiFetch("/api/vault/delete", { method: "POST", body: { vaulted_names: names } });
      showToast(`Permanently deleted ${names.length} file(s).`, "success");
      await fetchVault();
    } catch (err) {
      showToast(`Delete failed: ${err.message}`, "error");
    }
  });

  // Keyboard shortcuts
  document.addEventListener("keydown", handleKeyboard);
}

async function bootstrap() {
  window.__dupfinderBooted = true;
  applyTheme(localStorage.getItem("dupfinder_theme") || "dark", false);
  applyDensity(localStorage.getItem("dupfinder_density") || "comfortable", false);
  applySidebarCollapsed(localStorage.getItem("dupfinder_sidebar_collapsed") === "true", false);
  const savedInspectorWidth = Number(localStorage.getItem("dupfinder_inspector_width"));
  if (Number.isFinite(savedInspectorWidth) && savedInspectorWidth >= 260) {
    applyInspectorWidth(savedInspectorWidth, false);
  }
  applyDefaultAction(localStorage.getItem("dupfinder_default_action") || "trash");
  applyPreserveEarliestDate(localStorage.getItem("dupfinder_preserve_earliest_date") === "true");
  applyFaceCullingEnabled(localStorage.getItem("dupfinder_face_culling_enabled") === "true");
  applyBlinkEarThreshold(localStorage.getItem("dupfinder_blink_ear_threshold") || "0.20");
  updateFaceCullingStatusUI();
  applyIgnoreCompanionPairs(localStorage.getItem("dupfinder_ignore_raw_jpeg_pairs") === "true");
  applyProtectDerivativeCopies(localStorage.getItem("dupfinder_protect_derivative_copies") === "true");
  applySyncXmpSidecars(localStorage.getItem("dupfinder_sync_xmp_sidecars") === "true");
  applySidecarExtensions(localStorage.getItem("dupfinder_sidecar_extensions") || DEFAULT_SIDECAR_EXTENSIONS);
  applyCatalogProvider(localStorage.getItem("dupfinder_catalog_provider") || "lightroom", {
    persist: false,
    fetchStatus: false,
  });
  initInspectorResizer();
  wireEvents();
  connectSSE();

  const [bootRes, verRes] = await Promise.allSettled([
    apiFetch("/api/bootstrap"),
    apiFetch("/api/version"),
  ]);

  let initialReverseImage = "";
  if (bootRes.status === "fulfilled" && bootRes.value) {
    const boot = bootRes.value;
    if (boot.version) {
      el.appVersion.textContent = `v${boot.version}`;
      if (el.settingsAboutVersion) el.settingsAboutVersion.textContent = el.appVersion.textContent;
      document.title = `${el.appName.textContent} ${el.appVersion.textContent}`;
    }
    applyHistoryState(boot);
    if (boot.settings && typeof boot.settings === "object") {
      applyBootstrapSettings(boot.settings);
    }
    if (boot.capabilities && typeof boot.capabilities === "object") {
      applyCapabilities(boot.capabilities);
    }
    if (boot.explorer_menu && typeof boot.explorer_menu.supported === "boolean") {
      state.explorerMenu = {
        supported: boot.explorer_menu.supported,
        enabled: Boolean(boot.explorer_menu.enabled),
      };
      updateExplorerMenuUI();
    }
    if (Array.isArray(boot.initial_folders) && boot.initial_folders.length > 0) {
      const uniqueFolders = [...new Set(boot.initial_folders.filter(Boolean))];
      if (uniqueFolders.length > 0) {
        state.folders = uniqueFolders;
        state.hasInitialFolders = true;
        renderFolders();
        el.sessionBanner.classList.add("hidden");
        const label = uniqueFolders.length === 1
          ? `Loaded folder "${uniqueFolders[0]}" — ready to scan.`
          : `Loaded ${uniqueFolders.length} folders — ready to scan.`;
        showToast(label, "success");
      }
    }
    if (typeof boot.initial_reverse_image === "string" && boot.initial_reverse_image.trim()) {
      initialReverseImage = boot.initial_reverse_image.trim();
    }
    if (!state.hasInitialFolders && !initialReverseImage) {
      const savedWs = String(
        boot.settings?.last_workspace || localStorage.getItem("dupfinder.lastWorkspace") || "session"
      ).trim().toLowerCase();
      if (savedWs === "library") {
        switchWorkspace("library", { persist: false });
      }
    }
  }

  if (verRes.status === "fulfilled" && verRes.value) {
    const ver = verRes.value;
    if (ver.app_name) el.appName.textContent = ver.app_name;
    if (ver.version) {
      el.appVersion.textContent = `v${ver.version}`;
      if (el.settingsAboutVersion) el.settingsAboutVersion.textContent = el.appVersion.textContent;
    }
    document.title = `${el.appName.textContent} ${el.appVersion.textContent}`;
    if (ver.capabilities && typeof ver.capabilities === "object") {
      applyCapabilities(ver.capabilities);
    }
    if (typeof ver.video_supported === "boolean") {
      state.videoSupported = ver.video_supported;
    }
    state.videoBackend = ver.video_backend || null;
    if (el.videoBackendBadge) {
      if (state.videoSupported && state.videoBackend) {
        const label = state.videoBackend.toLowerCase() === "pyav" ? "PyAV" : state.videoBackend.toUpperCase();
        el.videoBackendBadge.textContent = label;
      } else if (state.videoSupported) {
        el.videoBackendBadge.textContent = "Ready";
      } else {
        el.videoBackendBadge.textContent = "Unavailable";
        el.videoBackendBadge.classList.remove("pill-video");
        el.videoBackendBadge.classList.add("pill-warn");
      }
    }
    if (typeof ver.audio_supported === "boolean") {
      state.audioSupported = ver.audio_supported;
    }
    state.audioBackend = ver.audio_backend || null;
    if (el.audioBackendBadge) {
      if (state.audioSupported && state.audioBackend) {
        const label = state.audioBackend.toLowerCase() === "pyav" ? "PyAV" : state.audioBackend.toUpperCase();
        el.audioBackendBadge.textContent = label;
      } else if (state.audioSupported) {
        el.audioBackendBadge.textContent = "Ready";
      } else {
        el.audioBackendBadge.textContent = "Unavailable";
        el.audioBackendBadge.classList.remove("pill-audio");
        el.audioBackendBadge.classList.add("pill-warn");
      }
    }
    if (ver.ai_backend && typeof ver.ai_backend === "object") {
      state.aiBackend = ver.ai_backend;
      if (ver.ai_backend.model_file && !state.activeAiModel) {
        state.activeAiModel = ver.ai_backend.model_file;
      }
      if (Array.isArray(ver.ai_backend.providers) && !state.aiProviders.length) {
        state.aiProviders = ver.ai_backend.providers;
      }
      syncComputeStateFromPayload(ver.ai_backend);
      renderComputeDeviceUI();
    }
  } else {
    if (el.videoBackendBadge) el.videoBackendBadge.textContent = "Auto";
    if (el.audioBackendBadge) el.audioBackendBadge.textContent = "Auto";
  }

  await Promise.all([
    fetchStatus(),
    fetchResults(),
    fetchVaultCount(),
    fetchProfiles(),
    fetchAiModels(),
    fetchLightroomStatus(),
  ]);
  updateAiModelInlineUI();
  if (initialReverseImage) {
    await handleExternalReverseImage(initialReverseImage);
  } else if (!state.hasInitialFolders) {
    await checkPreviousSession();
  }
}

// Capture unhandled frontend runtime errors into server diagnostics log (max 10/session)
let _clientErrorsReported = 0;
function _reportClientError(kind, message, source = "", line = null, col = null) {
  if (_clientErrorsReported >= 10) return;
  const msg = String(message || "").trim();
  if (!msg) return;
  _clientErrorsReported++;
  fetch("/api/diagnostics/client-error", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      kind,
      message: msg.slice(0, 400),
      source: String(source || "").slice(0, 160),
      line: typeof line === "number" ? line : null,
      col: typeof col === "number" ? col : null,
    }),
  }).catch(() => {});
}

window.addEventListener("error", (ev) => {
  _reportClientError(
    "error",
    ev?.message || ev?.error?.message || "Unhandled script error",
    ev?.filename || "",
    ev?.lineno || null,
    ev?.colno || null
  );
});

window.addEventListener("unhandledrejection", (ev) => {
  const reason = ev?.reason;
  const msg =
    typeof reason === "string"
      ? reason
      : reason?.message || String(reason || "Unhandled promise rejection");
  _reportClientError("unhandledrejection", msg);
});

bootstrap();
pollHeaderJobs();

<script setup>
/* MD3 图标：语义名 → @mdi/js 路径（本地打包，无运行时外网依赖）。 */
import { computed } from 'vue'
import {
  mdiAlert, mdiAlertCircle, mdiClockOutline, mdiAutorenew, mdiCheckCircle,
  mdiHelpCircle, mdiCancel, mdiHandshake, mdiHardHat, mdiLightningBolt,
  mdiClipboardCheck, mdiShieldAccount, mdiAccountCog, mdiWalk, mdiEye,
  mdiRadioboxBlank, mdiDotsHorizontal, mdiArrowUpBold, mdiMinus, mdiArrowDown,
  mdiMagnify, mdiFilterVariant, mdiClose, mdiMenu, mdiChevronLeft, mdiChevronRight,
  mdiChevronDown, mdiChevronUp, mdiPlus, mdiDelete, mdiPencil, mdiRefresh,
  mdiMagnifyPlus, mdiMagnifyMinus, mdiFullscreen, mdiFullscreenExit, mdiTarget,
  mdiLayers, mdiMap, mdiDownload, mdiUpload, mdiCog, mdiLogout, mdiAccount,
  mdiWeatherNight, mdiWhiteBalanceSunny, mdiBrightnessAuto, mdiCheck, mdiArrowLeft,
  mdiDotsVertical, mdiInformation, mdiHistory, mdiDragHorizontal, mdiGestureTap,
  mdiSelectAll, mdiSelectRemove, mdiMapMarker, mdiStore, mdiDomain, mdiCalendar,
  mdiClipboardText, mdiWrench, mdiCheckDecagram, mdiFlag, mdiAlertDecagram, mdiViewGrid,
  mdiTable, mdiChartBox, mdiSwapHorizontal, mdiOpenInNew, mdiContentCopy, mdiContentSave,
  mdiPlay, mdiRestart, mdiLock, mdiKey, mdiEyeOff, mdiAccountGroup, mdiFileDocument,
  mdiTune, mdiPalette, mdiCheckboxMarked, mdiCheckboxBlankOutline, mdiMinusBox,
  mdiStar, mdiLabel, mdiShape, mdiRuler, mdiPin, mdiCheckAll, mdiCloseCircle,
  mdiFileExcel, mdiCloudUpload, mdiDatabase, mdiShieldCheck, mdiBell, mdiHome,
  mdiArrowCollapseLeft, mdiArrowCollapseRight, mdiArrowExpand, mdiVectorSquare,
  mdiChartDonut, mdiFormatListChecks, mdiNotebookEdit, mdiAccountSwitch, mdiGavel,
  mdiInbox, mdiArrowCollapseDown, mdiArrowExpandUp, mdiFileDownloadOutline, mdiCalendarClock,
} from '@mdi/js'

const ICONS = {
  warning: mdiAlert, error: mdiAlertCircle, schedule: mdiClockOutline, progress: mdiAutorenew,
  check_circle: mdiCheckCircle, help: mdiHelpCircle, block: mdiCancel, handshake: mdiHandshake,
  engineering: mdiHardHat, bolt: mdiLightningBolt, fact_check: mdiClipboardCheck,
  admin_panel_settings: mdiShieldAccount, manage_accounts: mdiAccountCog, directions_walk: mdiWalk,
  visibility: mdiEye, radio_button_unchecked: mdiRadioboxBlank, pending: mdiDotsHorizontal,
  priority_high: mdiArrowUpBold, remove: mdiMinus, arrow_downward: mdiArrowDown,
  search: mdiMagnify, filter: mdiFilterVariant, close: mdiClose, menu: mdiMenu,
  chevron_left: mdiChevronLeft, chevron_right: mdiChevronRight, chevron_down: mdiChevronDown,
  chevron_up: mdiChevronUp, add: mdiPlus, delete: mdiDelete, edit: mdiPencil, refresh: mdiRefresh,
  zoom_in: mdiMagnifyPlus, zoom_out: mdiMagnifyMinus, fullscreen: mdiFullscreen,
  fullscreen_exit: mdiFullscreenExit, center_focus: mdiTarget, layers: mdiLayers, map: mdiMap,
  download: mdiDownload, upload: mdiUpload, settings: mdiCog, logout: mdiLogout, person: mdiAccount,
  dark_mode: mdiWeatherNight, light_mode: mdiWhiteBalanceSunny, brightness_auto: mdiBrightnessAuto,
  check: mdiCheck, arrow_back: mdiArrowLeft, more_vert: mdiDotsVertical, info: mdiInformation,
  history: mdiHistory, drag_handle: mdiDragHorizontal, touch: mdiGestureTap, select_all: mdiSelectAll,
  clear_all: mdiSelectRemove, location: mdiMapMarker, store: mdiStore, business: mdiDomain, domain: mdiDomain,
  calendar: mdiCalendar, assignment: mdiClipboardText, build: mdiWrench, verified: mdiCheckDecagram,
  flag: mdiFlag, critical: mdiAlertDecagram, grid: mdiViewGrid, table: mdiTable, insights: mdiChartBox,
  swap: mdiSwapHorizontal, open_in_new: mdiOpenInNew, copy: mdiContentCopy, save: mdiContentSave,
  play: mdiPlay, restart: mdiRestart, lock: mdiLock, key: mdiKey, visibility_off: mdiEyeOff,
  group: mdiAccountGroup, audit: mdiFileDocument, tune: mdiTune, palette: mdiPalette,
  check_box: mdiCheckboxMarked, check_box_blank: mdiCheckboxBlankOutline, indeterminate: mdiMinusBox,
  star: mdiStar, label: mdiLabel, category: mdiShape, area: mdiRuler, pin: mdiPin,
  check_all: mdiCheckAll, close_circle: mdiCloseCircle, excel: mdiFileExcel, cloud_upload: mdiCloudUpload,
  database: mdiDatabase, shield: mdiShieldCheck, bell: mdiBell, home: mdiHome,
  collapse_left: mdiArrowCollapseLeft, collapse_right: mdiArrowCollapseRight, expand: mdiArrowExpand,
  vector: mdiVectorSquare, donut: mdiChartDonut, checklist: mdiFormatListChecks,
  notebook: mdiNotebookEdit, switch_account: mdiAccountSwitch, gavel: mdiGavel,
  inbox: mdiInbox, collapse_down: mdiArrowCollapseDown, expand_up: mdiArrowExpandUp,
  download_outline: mdiFileDownloadOutline, calendar_clock: mdiCalendarClock,
}

const props = defineProps({
  name: { type: String, required: true },
  size: { type: [Number, String], default: 24 },
  spin: { type: Boolean, default: false },
})
const path = computed(() => ICONS[props.name] || mdiHelpCircle)
const px = computed(() => (typeof props.size === 'number' ? `${props.size}px` : props.size))
</script>

<template>
  <svg :width="px" :height="px" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"
       :class="['md-icon', { 'md-icon--spin': spin }]" focusable="false">
    <path :d="path" />
  </svg>
</template>

<style scoped>
.md-icon { display: inline-block; flex-shrink: 0; vertical-align: middle; }
.md-icon--spin { animation: md-spin 1s linear infinite; }
@keyframes md-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .md-icon--spin { animation: none; } }
</style>
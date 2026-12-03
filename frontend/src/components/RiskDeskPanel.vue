<template>
  <section class="risk-desk viz-section" :data-desk="moduleKey">
    <header class="desk-head">
      <h3>{{ title }}</h3>
      <p class="desk-hint">{{ hint }}</p>
    </header>

    <p v-if="error" class="desk-error" role="alert">{{ error }}</p>
    <p v-if="notice" class="desk-notice" role="status">{{ notice }}</p>

    <!-- ============ 修复移交风险单 ============ -->
    <template v-if="moduleKey === 'handover_risk'">
      <div class="desk-toolbar">
        <label class="desk-field">
          <span>选择风险单</span>
          <select v-model.number="selectedId" @change="loadSheet">
            <option v-for="row in sheets" :key="String(row.id)" :value="Number(row.id)">
              {{ row["风险单号"] }} · {{ row["关联遗物"] }} · {{ row.status }}
            </option>
          </select>
        </label>
        <label class="desk-field">
          <span>操作人</span>
          <input v-model="operator" placeholder="修复师 / 库管员" />
        </label>
        <button class="btn" type="button" :disabled="loading" @click="loadSheet">刷新核查</button>
      </div>

      <div v-if="detail" class="risk-body">
        <div class="risk-summary">
          <div class="risk-badge" :class="levelClass">{{ detail.evaluation.level_label }}</div>
          <div class="risk-meta">
            <strong>{{ detail.sheet["风险单号"] }}</strong>
            <span>实物 {{ detail.sheet["关联遗物"] }}（{{ detail.sheet["器物名称"] }}）</span>
            <span>交班 {{ detail.sheet["关联移交单"] }} ｜ 材质 {{ detail.evaluation.material.label }}</span>
            <span>阈值：RH≥{{ detail.evaluation.material.humidity_threshold_pct }}% 计高湿，
              高湿并集 &gt; {{ detail.evaluation.material.duration_limit_minutes }} 分钟判超阈</span>
          </div>
          <div class="risk-metrics">
            <div><span>高湿并集时长</span><strong>{{ detail.evaluation.metrics.high_union_minutes }} 分钟</strong></div>
            <div><span>峰值湿度</span><strong>{{ detail.evaluation.metrics.high_peak_rh ?? "—" }}%RH</strong></div>
            <div><span>归因/排除读数</span><strong>{{ detail.evaluation.metrics.attributed_count }} / {{ detail.evaluation.metrics.excluded_count }}</strong></div>
          </div>
        </div>

        <div v-if="detail.evaluation.trigger_segment" class="trigger-box">
          <b>拉起后续处理的段：</b>
          {{ detail.evaluation.trigger_segment.space }}
          {{ detail.evaluation.trigger_segment.start }}–{{ detail.evaluation.trigger_segment.end }}
          （并集 {{ detail.evaluation.trigger_segment.duration_minutes }} 分钟，
          重合读数 {{ detail.evaluation.trigger_segment.reading_codes.join("、") }} 已去重）
          <div class="recheck-line">复查责任库位：<b>{{ detail.evaluation.recheck?.space }}</b>
          （{{ detail.evaluation.recheck?.owner }}）</div>
        </div>

        <div v-if="detail.evaluation.excluded_readings.length" class="excluded-box">
          <b>未计入该件的读数：</b>
          <ul>
            <li v-for="ex in detail.evaluation.excluded_readings" :key="`${ex.reading_id}-${ex.code}`">
              {{ ex.code }}（{{ ex.space }} {{ ex.start }}–{{ ex.end }}，{{ ex.rh }}%RH）：{{ ex.reason }}
            </li>
          </ul>
        </div>

        <div class="desk-actions">
          <button class="btn primary" type="button" :disabled="busy" @click="doReassess">刷新风险判定（追加新版本）</button>
          <input v-model="recheckConclusion" class="recheck-input"
                 placeholder="A库复查结论（核实高湿段/处置/校准）" />
          <button class="btn" type="button" :disabled="busy || !recheckConclusion.trim()" @click="doRecheck">A库登记复查</button>
          <button class="btn" type="button" :disabled="busy" @click="doClose">修复方闭环放行</button>
        </div>

        <div class="version-grid">
          <div class="version-col">
            <h4>风险结论版本（新旧可区分，原结论不改写）</h4>
            <article v-for="v in detail.sheet['结论版本']" :key="v.version" class="version-card"
                     :class="`v-${v.level}`">
              <header>v{{ v.version }} · {{ v.kind }} · <b>{{ v.level_label }}</b> · {{ v.evaluated_at }}</header>
              <p>{{ v.conclusion }}</p>
              <small>高湿并集 {{ v.metrics.high_union_minutes }} 分钟 ｜ 操作人 {{ v.operator }}</small>
            </article>
          </div>
          <div class="log-col">
            <h4>办理记录</h4>
            <ol class="handling-log">
              <li v-for="(log, i) in detail.sheet['办理记录']" :key="i">
                <time>{{ log.time }}</time><b>{{ log.event }}</b>
                <span>{{ log.operator }}</span>
                <p>{{ log.detail }}</p>
              </li>
            </ol>
          </div>
        </div>
      </div>
      <div v-else-if="!loading" class="empty-state">暂无风险单，可先在下方列表登记或等待 MOVE-97 场景数据。</div>
    </template>

    <!-- ============ 修复跨库移交 ============ -->
    <template v-else-if="moduleKey === 'repair_handover'">
      <div class="desk-toolbar">
        <label class="desk-field">
          <span>操作人（修复师）</span>
          <input v-model="operator" placeholder="修复师沈砚" />
        </label>
        <button class="btn" type="button" :disabled="loading" @click="loadMoves">刷新移交单</button>
      </div>
      <div class="move-cards">
        <article v-for="m in moves" :key="String(m.id)" class="move-card" :data-status="m.status">
          <header>
            <b>{{ m["移交单号"] }}</b>
            <span class="status-pill">{{ m.status }}</span>
            <span v-if="m['受限接收']" class="restricted-pill">受限接收</span>
          </header>
          <dl>
            <dt>实物</dt><dd>{{ m["遗物编号"] }} · {{ m["器物名称"] }}（{{ m["材质类别"] }}）</dd>
            <dt>跨库</dt><dd>{{ m["调出库位"] }} → {{ m["调入库位"] }} ｜ 调出 {{ m["调出时间"] }}</dd>
            <dt>领取</dt><dd>{{ m["领取人"] || "尚未领取" }} <span v-if="m['领取时间']">（{{ m["领取时间"] }}）</span></dd>
            <dt>接收</dt><dd>{{ m["接收人"] ? `${m["接收人"]}（${m["接收时间"]}）` : "尚未凭风险单签收" }}</dd>
            <dt>当前保管责任</dt>
            <dd>{{ custodyOf(m) }}</dd>
          </dl>
          <div class="desk-actions">
            <button class="btn" type="button" :disabled="busy || m.status === '已接收' || m.status === '已退回'"
                    @click="doClaim(Number(m.id))">领取申请</button>
            <button class="btn primary" type="button" :disabled="busy || m.status === '已退回'"
                    @click="doReceive(Number(m.id))">凭风险单接收（核验受限）</button>
          </div>
        </article>
        <div v-if="!moves.length && !loading" class="empty-state">暂无跨库移交单。</div>
      </div>
    </template>

    <!-- ============ 暴露时段读数 ============ -->
    <template v-else>
      <div class="desk-toolbar">
        <label class="desk-field"><span>遗物编号</span><input v-model="artifactCode" /></label>
        <label class="desk-field"><span>移交单号（可空）</span><input v-model="moveCode" /></label>
        <button class="btn primary" type="button" :disabled="loading" @click="queryExposure">按实物核对暴露</button>
      </div>
      <div v-if="exposure" class="risk-body">
        <div class="risk-summary">
          <div class="risk-badge" :class="`level-${exposure.evaluation.level}`">{{ exposure.evaluation.level_label }}</div>
          <div class="risk-meta">
            <strong>{{ exposure.artifact_code }}</strong>
            <span>{{ exposure.evaluation.artifact_name }} ｜ {{ exposure.evaluation.material.label }}</span>
            <span>交班 {{ exposure.evaluation.move_code }} ｜ 调出截止 {{ exposure.evaluation.move_out_at }}</span>
          </div>
          <div class="risk-metrics">
            <div><span>高湿并集</span><strong>{{ exposure.evaluation.metrics.high_union_minutes }} 分钟</strong></div>
            <div><span>峰值</span><strong>{{ exposure.evaluation.metrics.high_peak_rh ?? "—" }}%RH</strong></div>
          </div>
        </div>
        <div v-if="exposure.evaluation.trigger_segment" class="trigger-box">
          触发段：{{ exposure.evaluation.trigger_segment.space }}
          {{ exposure.evaluation.trigger_segment.start }}–{{ exposure.evaluation.trigger_segment.end }}
          （{{ exposure.evaluation.trigger_segment.duration_minutes }} 分钟）；
          复查责任库位：<b>{{ exposure.evaluation.recheck?.space }}</b>
          （{{ exposure.evaluation.recheck?.owner }}）
        </div>
        <ul class="segment-list">
          <li v-for="seg in exposure.evaluation.high_segments" :key="seg.start_iso">
            高湿并集段 {{ seg.start }}–{{ seg.end }}：{{ seg.duration_minutes }} 分钟，
            成员 {{ seg.reading_codes.join("、") }}
          </li>
          <li v-for="ex in exposure.evaluation.excluded_readings" :key="`ex-${ex.reading_id}`" class="excluded-li">
            排除 {{ ex.code }}：{{ ex.reason }}
          </li>
        </ul>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { listEntries } from '@/api/backend-service'
import {
  claimHandover, closeRiskSheet, fetchArtifactExposure, fetchRiskSheet,
  receiveHandover, reassessRiskSheet, registerRiskRecheck,
} from '@/api/risk-desk'

const props = defineProps<{ moduleKey: string }>()
const emit = defineEmits<{ (e: 'changed'): void }>()

const loading = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const operator = ref('修复师沈砚')
const sheets = ref<any[]>([])
const moves = ref<any[]>([])
const selectedId = ref<number>(0)
const detail = ref<any>(null)
const recheckConclusion = ref('')
const artifactCode = ref('ARTI-0971')
const moveCode = ref('MOVE-97')
const exposure = ref<any>(null)

const titleMap: Record<string, string> = {
  handover_risk: '修复移交风险单核查台',
  repair_handover: '跨库交班与修复接收',
  env_exposure: '遗物级温湿度暴露判定',
}
const hintMap: Record<string, string> = {
  handover_risk: '风险单关联实物与本次跨库交班；迟到补报只追加新版本，原读数与移交签名不变。',
  repair_handover: '领取申请不转移保管责任；凭风险单接收后责任才转移到修复室，超阈时受限操作。',
  env_exposure: '按保管时段裁剪、重合区间并集去重、阈值按材质判定；14:00 调出后的 A 库读数不计入 ARTI-0971。',
}
const title = titleMap[props.moduleKey] ?? '风险核查'
const hint = hintMap[props.moduleKey] ?? ''

const levelClass = ref('level-safe')
function syncLevelClass(level: string) {
  levelClass.value = `level-${level}`
}

function flash(text: string) {
  notice.value = text
  window.setTimeout(() => { notice.value = '' }, 6000)
}

async function loadSheets() {
  loading.value = true
  error.value = ''
  try {
    const page = await listEntries('handover_risk')
    sheets.value = page.items
    if (!selectedId.value && sheets.value.length) selectedId.value = Number(sheets.value[0].id)
    if (selectedId.value) await loadSheet()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '风险单读取失败'
  } finally {
    loading.value = false
  }
}

async function loadSheet() {
  if (!selectedId.value) return
  loading.value = true
  error.value = ''
  try {
    detail.value = await fetchRiskSheet(selectedId.value)
    syncLevelClass(detail.value.evaluation.level)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '风险单详情读取失败'
  } finally {
    loading.value = false
  }
}

async function loadMoves() {
  loading.value = true
  error.value = ''
  try {
    const page = await listEntries('repair_handover')
    moves.value = page.items
  } catch (e) {
    error.value = e instanceof Error ? e.message : '移交单读取失败'
  } finally {
    loading.value = false
  }
}

function custodyOf(m: any): string {
  if (m.status === '已接收') return `修复室 · ${m['接收人'] ?? ''}（自 ${m['接收时间'] ?? ''} 起）`
  return `${m['调出库位'] ?? '调出库位'} · ${m['交班人'] ?? ''}（接收签收前责任不转移）`
}

async function doReassess() {
  busy.value = true
  error.value = ''
  try {
    const r = await reassessRiskSheet(selectedId.value, operator.value, '核查台手动刷新')
    flash(r.message || '已追加新结论版本')
    await loadSheet()
    emit('changed')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '重新判定失败'
  } finally {
    busy.value = false
  }
}

async function doRecheck() {
  busy.value = true
  error.value = ''
  try {
    const r = await registerRiskRecheck(selectedId.value, '保管员M（A库库位责任人）', recheckConclusion.value.trim())
    flash(r.message || '复查已登记')
    recheckConclusion.value = ''
    await loadSheet()
    emit('changed')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '复查登记失败'
  } finally {
    busy.value = false
  }
}

async function doClose() {
  busy.value = true
  error.value = ''
  try {
    const r = await closeRiskSheet(selectedId.value, operator.value, '核查台闭环放行')
    flash(r.message || '风险单已闭环')
    await loadSheet()
    emit('changed')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '闭环失败'
  } finally {
    busy.value = false
  }
}

async function doClaim(id: number) {
  busy.value = true
  error.value = ''
  try {
    const r = await claimHandover(id, operator.value, '核查台领取申请')
    flash(r.message || '已领取')
    await loadMoves()
    emit('changed')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '领取失败'
  } finally {
    busy.value = false
  }
}

async function doReceive(id: number) {
  busy.value = true
  error.value = ''
  try {
    const r = await receiveHandover(id, operator.value, '核查台凭风险单接收')
    const restricted = (r as any).restrictions?.restricted_reception
    flash(`${r.message || '接收完成'}${restricted ? '（受限接收，不可逆处理暂被拦截）' : ''}`)
    await loadMoves()
    emit('changed')
  } catch (e) {
    error.value = e instanceof Error ? e.message : '接收失败'
  } finally {
    busy.value = false
  }
}

async function queryExposure() {
  loading.value = true
  error.value = ''
  try {
    exposure.value = await fetchArtifactExposure(artifactCode.value.trim(), moveCode.value.trim() || undefined)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '暴露查询失败'
  } finally {
    loading.value = false
  }
}

watch(() => props.moduleKey, () => {
  detail.value = null
  exposure.value = null
  sheets.value = []
  moves.value = []
  selectedId.value = 0
  if (props.moduleKey === 'handover_risk') void loadSheets()
  else if (props.moduleKey === 'repair_handover') void loadMoves()
  else if (props.moduleKey === 'env_exposure') void queryExposure()
})

onMounted(() => {
  if (props.moduleKey === 'handover_risk') void loadSheets()
  else if (props.moduleKey === 'repair_handover') void loadMoves()
  else if (props.moduleKey === 'env_exposure') void queryExposure()
})
</script>

<style scoped>
.risk-desk { margin: 16px 0; padding: 16px; background: #fff; border: 1px solid var(--border); border-radius: 8px; }
.desk-head h3 { margin: 0 0 4px; font-size: 15px; color: #1f2937; }
.desk-hint { margin: 0 0 12px; font-size: 12px; color: var(--muted); }
.desk-error { background: #fef2f2; border: 1px solid #fecaca; color: #b91c1c; padding: 8px 12px; border-radius: 6px; font-size: 13px; }
.desk-notice { background: #ecfdf5; border: 1px solid #a7f3d0; color: #047857; padding: 8px 12px; border-radius: 6px; font-size: 13px; }
.desk-toolbar { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; margin-bottom: 12px; }
.desk-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.desk-field input, .desk-field select { padding: 6px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; min-width: 200px; }
.desk-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 12px 0; }
.recheck-input { flex: 1; min-width: 240px; padding: 6px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; }
.risk-body { display: flex; flex-direction: column; gap: 12px; }
.risk-summary { display: flex; gap: 14px; align-items: stretch; background: #f8fafc; border: 1px solid var(--border); border-radius: 8px; padding: 12px; flex-wrap: wrap; }
.risk-badge { display: flex; align-items: center; justify-content: center; min-width: 92px; border-radius: 8px; font-weight: 700; font-size: 15px; color: #fff; padding: 8px 12px; }
.level-safe { background: #16a34a; }
.level-watch { background: #d97706; }
.level-breach { background: #dc2626; }
.risk-meta { display: flex; flex-direction: column; gap: 3px; font-size: 13px; flex: 1; min-width: 240px; }
.risk-meta strong { font-size: 15px; }
.risk-meta span { color: #475569; }
.risk-metrics { display: flex; gap: 10px; }
.risk-metrics div { background: #fff; border: 1px solid var(--border); border-radius: 6px; padding: 6px 12px; display: flex; flex-direction: column; }
.risk-metrics span { font-size: 11px; color: var(--muted); }
.risk-metrics strong { font-size: 16px; color: #1f2937; }
.trigger-box { background: #fff7ed; border: 1px solid #fdba74; border-radius: 8px; padding: 10px 12px; font-size: 13px; line-height: 1.7; }
.recheck-line { color: #9a3412; margin-top: 4px; }
.excluded-box { background: #f8fafc; border: 1px dashed var(--border); border-radius: 8px; padding: 10px 12px; font-size: 12px; }
.excluded-box ul { margin: 6px 0 0; padding-left: 18px; display: flex; flex-direction: column; gap: 4px; color: #475569; }
.version-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
@media (max-width: 980px) { .version-grid { grid-template-columns: 1fr; } }
.version-col h4, .log-col h4 { margin: 0 0 8px; font-size: 13px; color: #334155; }
.version-card { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin-bottom: 8px; background: #fff; border-left-width: 4px; }
.version-card.v-safe { border-left-color: #16a34a; }
.version-card.v-watch { border-left-color: #d97706; }
.version-card.v-breach { border-left-color: #dc2626; }
.version-card header { font-size: 12px; color: #334155; }
.version-card p { font-size: 12px; line-height: 1.6; margin: 6px 0; color: #1f2937; }
.version-card small { color: var(--muted); }
.handling-log { list-style: none; margin: 0; padding: 0; max-height: 360px; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.handling-log li { border-left: 3px solid var(--brand); background: #f8fafc; border-radius: 0 6px 6px 0; padding: 6px 10px; font-size: 12px; }
.handling-log time { color: var(--muted); margin-right: 8px; }
.handling-log b { color: #1f2937; }
.handling-log span { color: var(--brand); margin-left: 8px; }
.handling-log p { margin: 4px 0 0; color: #475569; line-height: 1.6; }
.move-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 12px; }
.move-card { border: 1px solid var(--border); border-radius: 8px; padding: 12px; background: #f8fafc; }
.move-card[data-status="已接收"] { border-left: 4px solid #16a34a; }
.move-card[data-status="修复室已领取"] { border-left: 4px solid #1f6feb; }
.move-card[data-status="申请已受理"] { border-left: 4px solid #d97706; }
.move-card[data-status="已退回"] { border-left: 4px solid #dc2626; }
.move-card header { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.status-pill, .restricted-pill { font-size: 11px; border-radius: 999px; padding: 2px 10px; background: #e2e8f0; color: #334155; }
.restricted-pill { background: #fee2e2; color: #b91c1c; }
.move-card dl { margin: 0; display: grid; grid-template-columns: 64px 1fr; gap: 4px 8px; font-size: 12px; }
.move-card dt { color: var(--muted); }
.move-card dd { margin: 0; color: #1f2937; line-height: 1.5; }
.segment-list { font-size: 13px; line-height: 1.8; padding-left: 18px; }
.excluded-li { color: #b45309; }
</style>

<template>
  <section class="page" data-module="annual_output">
    <header class="page-head">
      <div>
        <h2>产量年报</h2>
        <p class="page-desc">
          总产量与平均亩产分开办理：只有本年且已确认的采收重量进入总产量；
          面积缺项的重量保留为待认领空态并出具凭据，不与零均值混同。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">生成年报轮次</button>
        <RouterLink class="btn" to="/yield_voucher">查看待认领凭据</RouterLink>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">年报轮次总数</span>
        <strong class="stat-value">{{ total }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待处理轮次</span>
        <strong class="stat-value">{{ pendingCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已发布轮次</span>
        <strong class="stat-value">{{ publishedCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待认领重量（公斤）</span>
        <strong class="stat-value">{{ pendingWeightAll }}</strong>
      </article>
    </div>

    <div v-if="pendingVouchers.length" class="notice-bar" data-testid="pending-notice">
      <strong>待认领面积受理情况：</strong>
      <span v-for="voucher in pendingVouchers" :key="String(voucher.凭据编号)" class="notice-item">
        {{ voucher.凭据编号 }}（{{ voucher.关联地块 }}，{{ voucher.采收重量公斤 }}kg）由
        {{ voucher.受理方 || '待指派' }} 受理，回执期限 {{ voucher.回执期限 || '待告知' }}
      </span>
    </div>

    <p class="status-legend">
      <span class="legend-item"><i class="dot dot-ok" />可计算：采收归属与面积均已确认</span>
      <span class="legend-item"><i class="dot dot-pending" />待认领：有采收重量、面积缺项的空态</span>
      <span class="legend-item"><i class="dot dot-empty" />无采收：不参与总产与亩产</span>
    </p>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">
            <template v-if="column === '平均亩产'">
              <span :class="yieldCellClass(row)">{{ row[column] ?? '—' }}</span>
            </template>
            <template v-else>{{ row[column] ?? '—' }}</template>
          </td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in availableActions(row)"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button class="link" type="button" :data-testid="`trace-${row.id}`" @click="openTrace(row)">
              逐地核回
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">暂无年报轮次，可先生成一轮</td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="selected" class="breakdown-panel" data-testid="breakdown-panel">
      <h3>亩产口径明细 · {{ selected.登记编号 }}（{{ selected.统计年度 }}年度）</h3>
      <table class="data-table">
        <thead>
          <tr><th>地块</th><th>采收批次</th><th>采收重量(kg)</th><th>面积(亩)</th><th>亩产状态</th><th>平均亩产</th><th>说明</th></tr>
        </thead>
        <tbody>
          <tr v-for="item in breakdownOf(selected)" :key="`${item.地块编号}-${item.采收批次}`" :data-yield-status="item.亩产状态">
            <td>{{ item.地块编号 }}</td>
            <td>{{ item.采收批次 || '—' }}</td>
            <td>{{ item.采收重量公斤 }}</td>
            <td>{{ item.面积亩数 ?? '待核定' }}</td>
            <td><span :class="['badge', badgeClass(item.亩产状态)]">{{ item.亩产状态 }}</span></td>
            <td>
              <span v-if="item.平均亩产">{{ item.平均亩产 }}</span>
              <span v-else class="empty-yield">空态·暂不可计算</span>
            </td>
            <td class="reason-cell">{{ item.说明 }}</td>
          </tr>
        </tbody>
      </table>
      <div v-if="supplementsOf(selected).length" class="supplement-log">
        <h4>补刊记录（先前发布依据可回查）</h4>
        <ul>
          <li v-for="log in supplementsOf(selected)" :key="log.补刊版本">
            {{ log.补刊版本 }} · {{ log.补刊时间 }}：认领
            <template v-for="claim in log.认领项" :key="claim.凭据编号">
              {{ claim.地块编号 }}（{{ claim.凭据编号 }}，{{ claim.平均亩产 }}）
            </template>
            ；总产量维持 {{ log.总产量公斤 }}kg
          </li>
        </ul>
      </div>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>生成年报轮次</h3>
        <label class="create-field">
          <span>统计年度（必填）</span>
          <input v-model="createValues.统计年度" data-testid="create-统计年度" required placeholder="如 2026" />
        </label>
        <label class="create-field">
          <span>覆盖采收批次（逗号分隔，留空为全年口径）</span>
          <input v-model="createValues.覆盖采收批次" data-testid="create-覆盖采收批次" placeholder="HARV-004,HARV-005" />
        </label>
        <label class="create-field">
          <span>覆盖地块（逗号分隔）</span>
          <input v-model="createValues.覆盖地块" data-testid="create-覆盖地块" placeholder="PLOT-004,PLOT-005" />
        </label>
        <label class="create-field">
          <span>负责人</span>
          <input v-model="createValues.负责人" data-testid="create-负责人" />
        </label>
        <p class="form-hint">系统只统计本年「已确认」采收；面积未回执的重量自动挂待认领凭据，不会借用其他地块面积。</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认生成' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="traceModal" class="modal-backdrop" data-testid="trace-modal">
      <div class="modal modal-wide">
        <h3>逐地核回 · {{ traceModal.年报编号 }}（{{ traceModal.发布版本 }}，发布于 {{ traceModal.发布时间 }}）</h3>
        <h4>发布时快照（已核口径依据）</h4>
        <table class="data-table">
          <thead><tr><th>地块</th><th>采收重量(kg)</th><th>面积(亩)</th><th>状态</th><th>平均亩产</th></tr></thead>
          <tbody>
            <tr v-for="item in traceModal.发布快照.亩产口径明细" :key="`s-${item.地块编号}-${item.采收批次}`">
              <td>{{ item.地块编号 }}</td>
              <td>{{ item.采收重量公斤 }}</td>
              <td>{{ item.面积亩数 ?? '待核定' }}</td>
              <td><span :class="['badge', badgeClass(item.亩产状态)]">{{ item.亩产状态 }}</span></td>
              <td>{{ item.平均亩产 ?? '空态' }}</td>
            </tr>
          </tbody>
        </table>
        <h4>当前口径（地块回传后可进入原申请补刊）</h4>
        <table class="data-table">
          <thead><tr><th>地块</th><th>面积(亩)</th><th>状态</th><th>平均亩产</th></tr></thead>
          <tbody>
            <tr v-for="item in traceModal.当前口径明细" :key="`c-${item.地块编号}-${item.采收批次}`">
              <td>{{ item.地块编号 }}</td>
              <td>{{ item.面积亩数 ?? '待核定' }}</td>
              <td><span :class="['badge', badgeClass(item.亩产状态)]">{{ item.亩产状态 }}</span></td>
              <td>{{ item.平均亩产 ?? '空态' }}</td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions">
          <button class="btn primary" type="button" @click="traceModal = null">关闭</button>
        </div>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 轮年报</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  annualPlotTrace,
  createEntry,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { ActionResult, EntryRow } from '@/data/types'
import type { PlotTraceResult, YieldBreakdownItem } from '@/api/backend-service'

const meta = moduleMeta('annual_output')
const rows = ref<EntryRow[]>([])
const vouchers = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const showCreate = ref(false)
const creating = ref(false)
const selected = ref<EntryRow | null>(null)
const traceModal = ref<PlotTraceResult | null>(null)
const createValues = ref<Record<string, string>>({
  统计年度: '',
  覆盖采收批次: '',
  覆盖地块: '',
  负责人: '',
})

const pendingCount = computed(() => rows.value.filter((row) => row.status !== '已发布' && row.status !== '已撤回').length)
const publishedCount = computed(() => rows.value.filter((row) => row.status === '已发布').length)
const pendingWeightAll = computed(() =>
  rows.value.reduce((sum, row) => sum + Number(row.待认领重量公斤 || 0), 0),
)
const pendingVouchers = computed(() => vouchers.value.filter((row) => row.status === '待认领'))

function availableActions(row: EntryRow): string[] {
  return meta.actions.filter((action) => {
    if (action === '生成年报') return row.status === '草稿'
    if (action === '提交确认') return row.status === '草稿' || row.status === '待确认'
    if (action === '发布年报') return row.status === '草稿' || row.status === '待确认'
    if (action === '补刊亩产') return row.status === '已发布' && Number(row.待认领重量公斤 || 0) > 0
    if (action === '撤回记录') return row.status !== '已撤回'
    return true
  })
}

function breakdownOf(row: EntryRow): YieldBreakdownItem[] {
  return (row.亩产口径明细 as unknown as YieldBreakdownItem[]) ?? []
}

function supplementsOf(row: EntryRow): PlotTraceResult['补刊记录'] {
  return (row.补刊记录 as unknown as PlotTraceResult['补刊记录']) ?? []
}

function badgeClass(status: string): string {
  if (status === '可计算') return 'badge-ok'
  if (status === '待认领') return 'badge-pending'
  return 'badge-empty'
}

function yieldCellClass(row: EntryRow): string {
  return String(row.平均亩产).includes('待认领') || String(row.平均亩产).includes('无法计算')
    ? 'yield-pending'
    : 'yield-ok'
}

function openCreate() {
  createValues.value = { 统计年度: '', 覆盖采收批次: '', 覆盖地块: '', 负责人: '' }
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const values: Record<string, string> = {
      统计年度: createValues.value.统计年度,
      负责人: createValues.value.负责人,
      覆盖采收批次: createValues.value.覆盖采收批次,
      覆盖地块: createValues.value.覆盖地块,
    }
    const result: ActionResult = await createEntry('annual_output', values)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '生成失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction('annual_output', Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function openTrace(row: EntryRow) {
  errorMessage.value = ''
  try {
    traceModal.value = await annualPlotTrace(Number(row.id))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '逐地核回不可用（年报可能尚未发布）'
  }
}

function select(row: EntryRow) {
  selected.value = row
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  const [annualPage, voucherPage] = await Promise.all([
    listEntries('annual_output'),
    listEntries('yield_voucher'),
  ])
  if (current !== requestNumber) return
  rows.value = annualPage.items
  total.value = annualPage.total
  vouchers.value = voucherPage.items
  if (!selected.value && rows.value.length) select(rows.value[0])
  if (selected.value) {
    const fresh = rows.value.find((row) => row.id === selected.value?.id)
    if (fresh) selected.value = fresh
  }
}

onMounted(reload)
</script>

<style scoped>
.notice-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
  background: #fffbeb;
  border: 1px solid #f59e0b;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 12px;
  font-size: 13px;
}
.notice-item { color: #92400e; }
.status-legend { display: flex; gap: 18px; flex-wrap: wrap; font-size: 12px; color: #475569; }
.legend-item { display: inline-flex; align-items: center; gap: 6px; }
.dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
.dot-ok { background: #16a34a; }
.dot-pending { background: #f59e0b; }
.dot-empty { background: #94a3b8; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.badge-ok { background: #dcfce7; color: #166534; }
.badge-pending { background: #fef3c7; color: #92400e; }
.badge-empty { background: #f1f5f9; color: #64748b; }
.yield-ok { color: #166534; font-weight: 600; }
.yield-pending { color: #b45309; font-weight: 600; }
.empty-yield { color: #b45309; font-style: italic; }
.reason-cell { color: #475569; font-size: 12px; max-width: 360px; }
.breakdown-panel {
  margin-top: 16px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px;
}
.breakdown-panel h3 { margin: 0 0 10px; font-size: 15px; }
.breakdown-panel h4 { margin: 14px 0 6px; font-size: 13px; }
.supplement-log ul { margin: 6px 0; padding-left: 18px; font-size: 13px; color: #334155; }
.modal-wide { width: min(880px, 100%); }
.form-hint { font-size: 12px; color: var(--muted); background: #f8fafc; border-radius: 6px; padding: 8px; }
</style>

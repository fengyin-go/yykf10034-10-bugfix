<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th v-if="isTeamCheckin">报名资格</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td v-if="isTeamCheckin" class="qualification-cell" :data-testid="`qualification-${row.id}`">
            <span v-if="qualificationFor(row.id).label" :class="qualificationFor(row.id).qualified ? 'qualification-ok' : 'qualification-block'">
              {{ qualificationFor(row.id).label }}
            </span>
            <small>{{ qualificationFor(row.id).message }}</small>
          </td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              :disabled="isConfirmBlocked(row.id, action)"
              :title="isConfirmBlocked(row.id, action) ? qualificationFor(row.id).message : ''"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + (isTeamCheckin ? 3 : 2)" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>

    <!-- 跨模块联动面板 -->
    <details v-if="crossLinks.length > 0" class="cross-panel" data-testid="cross-panel" open>
      <summary>跨模块联动状态（{{ crossLinks.length }} 条关联）</summary>
      <div class="cross-grid">
        <article
          v-for="link in crossLinks"
          :key="`${link.from}-${link.to}`"
          class="cross-card"
        >
          <h4>{{ link.from }} → {{ link.to }}</h4>
          <p>{{ link.description }}</p>
          <span class="cross-count">关联数：{{ link.count }}</span>
        </article>
      </div>
    </details>

    <!-- 数据流面板 -->
    <details v-if="crossModules && Object.keys(crossModules).length > 0" class="cross-panel" data-testid="dataflow-panel">
      <summary>数据流编排</summary>
      <div class="flow-bar">
        <label class="flow-identity">
          <span>队伍注册身份（赛事 / 队伍）</span>
          <input v-model="flowParams" data-testid="flow-params" placeholder="例如：秋赛 甲队，留空则只给提示" />
        </label>
        <button
          v-for="flow in availableFlows"
          :key="flow.name"
          class="btn flow-btn"
          type="button"
          @click="runDataFlow(flow.name)"
          :disabled="executingFlow === flow.name"
        >
          {{ executingFlow === flow.name ? '执行中…' : flow.desc }}
        </button>
      </div>
      <p v-if="flowResult" class="flow-result">{{ flowResult }}</p>
    </details>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  fetchCrossModuleSnapshot,
  executeDataFlow,
} from '@/api/backend-service'
import { fetchCheckinQualification } from '@/api/registration'
import type { EntryRow } from '@/data/types'

type QualificationState = {
  qualified: boolean
  label: string
  message: string
}

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const isTeamCheckin = computed(() => meta.key === 'team_checkin')
const qualifications = ref<Record<number, QualificationState>>({})

function qualificationFor(id: number): QualificationState {
  return qualifications.value[id] ?? { qualified: false, label: '', message: '' }
}

function isConfirmBlocked(id: number, action: string): boolean {
  if (meta.key !== 'team_checkin' || action !== '确认报到') return false
  const state = qualifications.value[id]
  return Boolean(state) && !state.qualified
}

async function loadQualifications(entries: EntryRow[]) {
  if (!isTeamCheckin.value) return
  const next: Record<number, QualificationState> = {}
  await Promise.all(
    entries.map(async (row) => {
      try {
        const result = await fetchCheckinQualification(Number(row.id))
        next[Number(row.id)] = {
          qualified: Boolean(result.qualified),
          label: result.label || '待核对',
          message: result.message || '',
        }
      } catch {
        next[Number(row.id)] = {
          qualified: false,
          label: '待核对',
          message: '报名资格查询失败，确认报到前请重试',
        }
      }
    }),
  )
  qualifications.value = next
}

const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
    await loadQualifications(payload.items)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)

// ── 跨模块联动状态 ──
const crossLinks = ref<Array<{ from: string; to: string; description: string; count: number }>>([])
const crossModules = ref<Record<string, { total: number; abnormal: number }>>({})
const executingFlow = ref<string | null>(null)
const flowResult = ref('')
const flowParams = ref('')
const availableFlows = [
  { name: 'score_to_ranking_sync', desc: '成绩排名同步' },
  { name: 'handle_protest_full', desc: '申诉处理流程' },
  { name: 'team_registration', desc: '队伍注册流程' },
  { name: 'venue_booking_check', desc: '场地冲突检测' },
  { name: 'doping_investigation', desc: '兴奋剂调查' },
  { name: 'match_day_orchestration', desc: '比赛日编排' },
  { name: 'tournament_closeout', desc: '赛事闭幕归档' },
]

async function loadCrossModule() {
  try {
    const snapshot = await fetchCrossModuleSnapshot()
    crossModules.value = snapshot.modules || {}
    crossLinks.value = snapshot.links || []
  } catch {
    // 跨模块数据加载失败不影响主流程
  }
}

async function runDataFlow(flowName: string) {
  executingFlow.value = flowName
  flowResult.value = ''
  try {
    const params = flowName === 'team_registration' ? flowParams.value.trim() : null
    const result = await executeDataFlow(flowName, params)
    const summary = result.result?.summary || result.result
    flowResult.value = `数据流「${flowName}」执行完成：${JSON.stringify(summary)}`
    await reload()
    await loadCrossModule()
  } catch (err) {
    flowResult.value = `执行失败：${err instanceof Error ? err.message : '未知错误'}`
  } finally {
    executingFlow.value = null
  }
}

// 加载跨模块联动数据
loadCrossModule()
</script>

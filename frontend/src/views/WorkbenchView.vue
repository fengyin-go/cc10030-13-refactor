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
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="meta.key === 'clearance'"
              class="link"
              type="button"
              :data-testid="`workflow-${row.id}`"
              @click="openWorkflow(row)"
            >
              办理
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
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

    <div v-if="showWorkflow && workflow" class="modal-backdrop" data-testid="workflow-modal">
      <div class="modal workflow-modal">
        <h3>办理申报单 {{ workflow.登记编号 }}</h3>
        <dl class="workflow-summary">
          <dt>原受理号</dt><dd data-testid="workflow-receipt">{{ workflow.原受理号 || '—' }}</dd>
          <dt>实际采用的航次</dt>
          <dd data-testid="workflow-voyage">
            {{ workflow.航次归属?.['航次编号'] || '—' }}
            <span v-if="workflow.航次归属?.['航次登记回执号']" class="muted">
              （航次登记回执 {{ workflow.航次归属?.['航次登记回执号'] }}）
            </span>
          </dd>
          <dt>航次归属核对</dt>
          <dd data-testid="workflow-attribution">
            {{ workflow.航次归属?.['归属核验'] || '—' }}
          </dd>
          <dt>错件结论</dt>
          <dd data-testid="workflow-conclusion">
            {{ workflow.错件结论.length ? workflow.错件结论.join('；') : '尚无错件撤回记录' }}
          </dd>
        </dl>

        <h4>补件</h4>
        <table class="data-table">
          <thead>
            <tr><th>受理号</th><th>原受理号</th><th>证明材料</th><th>适用港口</th><th>状态</th><th>审核</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr
              v-for="item in workflow.补件"
              :key="item.id"
              :data-testid="`supplement-${item.id}`"
              :data-status="item.状态"
            >
              <td>{{ item.受理号 }}</td>
              <td>{{ item.原受理号 || '—' }}</td>
              <td>{{ item.证明材料 }}</td>
              <td>{{ item.适用港口 || '—' }}</td>
              <td>{{ item.状态 }}</td>
              <td>{{ item.审核结果 || '—' }}{{ item.撤回结论 ? `（${item.撤回结论}）` : '' }}</td>
              <td class="row-actions">
                <button
                  v-if="item.状态 === '待审核'"
                  class="link"
                  type="button"
                  :data-testid="`review-${item.id}`"
                  @click="reviewSupplementItem(item)"
                >审核</button>
                <button
                  v-if="item.状态 === '审核已受理'"
                  class="link"
                  type="button"
                  :data-testid="`deliver-${item.id}`"
                  @click="deliverReviewItem(item)"
                >送达审核结果</button>
                <button
                  v-if="item.状态 !== '已撤回'"
                  class="link"
                  type="button"
                  :data-testid="`withdraw-${item.id}`"
                  @click="withdrawItem(item)"
                >撤回错件</button>
              </td>
            </tr>
            <tr v-if="!workflow.补件.length">
              <td colspan="7" class="empty-state">暂无补件</td>
            </tr>
          </tbody>
        </table>

        <form class="supplement-form" @submit.prevent="submitSupplementItem">
          <label class="create-field">
            <span>证明材料</span>
            <input v-model="supplementMaterial" data-testid="supplement-material" required />
          </label>
          <label class="create-field">
            <span>适用港口</span>
            <input v-model="supplementPort" data-testid="supplement-port" required />
          </label>
          <button class="btn primary" data-testid="supplement-submit" type="submit">补入证明</button>
        </form>

        <h4>放行申请</h4>
        <table class="data-table">
          <thead>
            <tr><th>受理号</th><th>挂靠记录</th><th>状态</th><th>是否已受理</th><th>此前是否已受理</th><th>原放行申请</th><th>说明</th></tr>
          </thead>
          <tbody>
            <tr
              v-for="item in workflow.放行申请"
              :key="item.id"
              :data-testid="`release-${item.id}`"
              :data-status="item.状态"
            >
              <td>{{ item.受理号 }}</td>
              <td>{{ item.挂靠记录编号 }}</td>
              <td>{{ item.状态 }}</td>
              <td>{{ item.是否已受理 }}</td>
              <td>{{ item.此前是否已受理 }}</td>
              <td>{{ item.原放行申请 || '—' }}</td>
              <td>
                {{ item.放行说明 }}
                <button
                  class="link"
                  type="button"
                  :data-testid="`release-depart-${item.id}`"
                  @click="departFromRelease(item)"
                >申报离港</button>
              </td>
            </tr>
            <tr v-if="!workflow.放行申请.length">
              <td colspan="7" class="empty-state">暂无放行申请</td>
            </tr>
          </tbody>
        </table>

        <ol class="workflow-log">
          <li v-for="(note, index) in workflow.办理说明" :key="index">{{ note }}</li>
        </ol>

        <div class="page-actions">
          <span v-if="workflowMessage" class="error-text" data-testid="workflow-message">
            {{ workflowMessage }}
          </span>
          <button class="btn" type="button" data-testid="workflow-close" @click="closeWorkflow">
            关闭
          </button>
        </div>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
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
} from '@/api/backend-service'
import {
  declareDeparture,
  deliverSupplementReview,
  loadClearanceWorkflow,
  reviewSupplement,
  submitSupplement,
  withdrawSupplement,
  type ClearanceWorkflow,
  type ReleaseRow,
  type SupplementRow,
} from '@/domain/clearance'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const showWorkflow = ref(false)
const workflow = ref<ClearanceWorkflow | null>(null)
const workflowEntryId = ref(0)
const workflowMessage = ref('')
const supplementMaterial = ref('')
const supplementPort = ref('')
let supplementAttempt = 0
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
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

async function openWorkflow(row: EntryRow) {
  workflowEntryId.value = Number(row.id)
  workflowMessage.value = ''
  supplementMaterial.value = ''
  supplementPort.value = String(row['申报港口'] ?? '')
  showWorkflow.value = true
  await reloadWorkflow()
}

function closeWorkflow() {
  showWorkflow.value = false
  workflow.value = null
}

async function reloadWorkflow() {
  try {
    workflow.value = await loadClearanceWorkflow(workflowEntryId.value)
  } catch (error) {
    workflowMessage.value = error instanceof Error ? error.message : '办理记录读取失败'
  }
}

async function runWorkflowStep(
  step: () => Promise<{ ok: boolean; message: string }>,
) {
  workflowMessage.value = ''
  try {
    const result = await step()
    workflowMessage.value = result.message
    await reloadWorkflow()
    await reload()
  } catch (error) {
    workflowMessage.value = error instanceof Error ? error.message : '办理失败'
  }
}

function submitSupplementItem() {
  supplementAttempt += 1
  return runWorkflowStep(() =>
    submitSupplement(
      workflowEntryId.value,
      supplementMaterial.value,
      supplementPort.value,
      // 同一份补件的重复点击沿用同一个办理请求号，避免重复补件。
      `SUP-${workflowEntryId.value}-${supplementAttempt}`,
    ),
  ).then(() => {
    supplementMaterial.value = ''
  })
}

function reviewSupplementItem(item: SupplementRow) {
  return runWorkflowStep(() => reviewSupplement(workflowEntryId.value, item.id))
}

function deliverReviewItem(item: SupplementRow) {
  return runWorkflowStep(() => deliverSupplementReview(workflowEntryId.value, item.id))
}

function withdrawItem(item: SupplementRow) {
  return runWorkflowStep(() =>
    withdrawSupplement(workflowEntryId.value, item.id, item.办理说明 || '错件撤回'),
  )
}

function departFromRelease(item: ReleaseRow) {
  return runWorkflowStep(() => declareDeparture(item.挂靠记录编号))
}

onMounted(reload)
</script>

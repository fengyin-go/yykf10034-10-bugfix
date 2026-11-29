<template>
  <section class="page" data-module="team_registration">
    <header class="page-head">
      <div>
        <h2>队伍注册办理</h2>
        <p class="page-desc">
          领队按队伍登记注册单；值班员接单后按「同一赛事、同一队伍」核对报名资格，
          没有可供审核的队伍时只登记跳过回执，绝不放行无关队伍的报到单。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="refresh-orders" type="button" @click="reload">刷新注册单</button>
      </div>
    </header>

    <form class="analysis-form" data-testid="create-order-form" @submit.prevent="submitOrder">
      <label>
        赛事
        <input v-model="newOrder.event" data-testid="order-event" required placeholder="例如：秋赛" />
      </label>
      <label>
        队伍名称
        <input v-model="newOrder.team_name" data-testid="order-team" required placeholder="例如：甲队" />
      </label>
      <label>
        领队
        <input v-model="newOrder.leader" data-testid="order-leader" placeholder="例如：甲领队" />
      </label>
      <label>
        报名请求号
        <input v-model="newOrder.request_id" data-testid="order-request" placeholder="同一请求重复提交只会建一张单" />
      </label>
      <button class="btn primary" data-testid="submit-order" type="submit" :disabled="working">
        登记注册单
      </button>
    </form>

    <p v-if="errorMessage" class="error-text" data-testid="registration-error">{{ errorMessage }}</p>
    <p v-if="notice" class="flow-result" data-testid="registration-notice">{{ notice }}</p>

    <table class="data-table">
      <thead>
        <tr>
          <th>注册单</th>
          <th>赛事</th>
          <th>队伍</th>
          <th>状态</th>
          <th>当次处理</th>
          <th>能否当次继续</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="order in orders"
          :key="order.id"
          :data-testid="`order-${order.id}`"
          :data-status="order.status"
        >
          <td>{{ order.id }}</td>
          <td>{{ order.event }}</td>
          <td>{{ order.team_name }}</td>
          <td>{{ order.status }}</td>
          <td class="order-detail">
            <template v-if="order.skip_receipt">
              <strong>已跳过：</strong>{{ order.skip_reason }}
              <br />
              <small>回执 {{ order.skip_receipt.receipt_id }} · {{ order.skip_receipt.issued_at }}</small>
            </template>
            <template v-else-if="order.audited_team_ids.length">
              已审核报名单 {{ order.audited_team_ids.join('、') }}
              <span v-if="order.audited_team_names.length">
                （{{ order.audited_team_names.join('、') }}）
              </span>
            </template>
            <template v-else>尚未审核</template>
            <br />
            <small>{{ order.next_step }}</small>
            <ul v-if="order.supplements.length" class="order-supplements">
              <li v-for="item in order.supplements" :key="item.request_id">
                补录 {{ item.request_id }} → 报名单 {{ item.team_id }}（{{ item.status }}）
              </li>
            </ul>
          </td>
          <td>
            <span v-if="order.can_continue_current" data-testid="can-continue">可当次继续</span>
            <span v-else-if="order.need_new_order" data-testid="need-new-order">需另开办理</span>
            <span v-else>待接单</span>
          </td>
          <td class="row-actions">
            <button
              class="link"
              type="button"
              :data-testid="`process-${order.id}`"
              :disabled="working || order.status === '已完成' || order.status === '已取消'"
              @click="process(order)"
            >
              {{ order.skip_receipt ? '重新核对' : '办理注册' }}
            </button>
            <button
              class="link"
              type="button"
              :data-testid="`supplement-${order.id}`"
              :disabled="working"
              @click="openSupplement(order)"
            >
              补交报名
            </button>
            <button
              class="link"
              type="button"
              :data-testid="`lookup-${order.id}`"
              :disabled="working"
              @click="lookup(order)"
            >
              核对当次
            </button>
          </td>
        </tr>
        <tr v-if="!orders.length">
          <td colspan="7" class="empty-state">暂无注册单，可先按队伍登记一张</td>
        </tr>
      </tbody>
    </table>

    <div v-if="lookupResult" class="cross-panel" data-testid="lookup-result">
      <h4>当次核对</h4>
      <p>{{ lookupResult }}</p>
    </div>

    <div v-if="supplementTarget" class="modal-backdrop" data-testid="supplement-modal">
      <form class="modal" @submit.prevent="submitSupplement">
        <h3>补交报名 · 注册单 {{ supplementTarget.id }}（{{ supplementTarget.event }} / {{ supplementTarget.team_name }}）</h3>
        <p class="page-desc">
          补录必须与注册单同赛事、同队伍；同一请求号重复提交按幂等处理。
          若这张单已登记跳过回执，补录不能塞回当次，只能另开注册单。
        </p>
        <label class="create-field">
          <span>队长姓名</span>
          <input v-model="supplementValues.队长姓名" data-testid="supplement-leader" required />
        </label>
        <label class="create-field">
          <span>成员数量</span>
          <input v-model="supplementValues.成员数量" data-testid="supplement-members" required />
        </label>
        <label class="create-field">
          <span>请求号</span>
          <input v-model="supplementRequestId" data-testid="supplement-request" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="supplementTarget = null">取消</button>
          <button class="btn primary" data-testid="submit-supplement" type="submit" :disabled="working">
            提交补录
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  createRegistrationOrder,
  listRegistrationOrders,
  lookupRegistration,
  runRegistrationAction,
  supplementRegistration,
} from '@/api/registration'
import type { RegistrationOrder } from '@/api/registration'

const orders = ref<RegistrationOrder[]>([])
const errorMessage = ref('')
const notice = ref('')
const lookupResult = ref('')
const working = ref(false)
const newOrder = ref({ event: '', team_name: '', leader: '', request_id: '' })
const supplementTarget = ref<RegistrationOrder | null>(null)
const supplementValues = ref<Record<string, string>>({ 队长姓名: '', 成员数量: '' })
const supplementRequestId = ref('')

function describe(order: RegistrationOrder): string {
  if (order.skip_receipt) {
    return `注册单 ${order.id} 已登记跳过回执（${order.skip_reason}），需另开办理`
  }
  if (order.can_continue_current) {
    return `注册单 ${order.id} 可当次继续：${order.next_step}`
  }
  return `注册单 ${order.id}：${order.next_step}`
}

async function reload() {
  errorMessage.value = ''
  try {
    orders.value = await listRegistrationOrders()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '注册单读取失败'
  }
}

async function submitOrder() {
  working.value = true
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await createRegistrationOrder({ ...newOrder.value })
    if (!result.ok) throw new Error(result.message)
    notice.value = result.message
    newOrder.value = { event: '', team_name: '', leader: '', request_id: '' }
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记注册单失败'
  } finally {
    working.value = false
  }
}

async function process(order: RegistrationOrder) {
  working.value = true
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await runRegistrationAction(order.id, '办理注册')
    if (!result.ok) throw new Error(result.message)
    notice.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '办理注册失败'
  } finally {
    working.value = false
  }
}

function openSupplement(order: RegistrationOrder) {
  supplementTarget.value = order
  supplementValues.value = { 队长姓名: '', 成员数量: '' }
  supplementRequestId.value = `${order.id}-补录`
  errorMessage.value = ''
  notice.value = ''
}

async function submitSupplement() {
  if (!supplementTarget.value) return
  working.value = true
  errorMessage.value = ''
  try {
    const result = await supplementRegistration(
      supplementTarget.value.id,
      { ...supplementValues.value },
      supplementRequestId.value,
    )
    if (!result.ok) throw new Error(result.message)
    notice.value = result.message
    supplementTarget.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '补交报名失败'
  } finally {
    working.value = false
  }
}

async function lookup(order: RegistrationOrder) {
  working.value = true
  errorMessage.value = ''
  try {
    const result = await lookupRegistration({
      event: order.event,
      team_name: order.team_name,
    })
    const latest = result.latest
    lookupResult.value = latest
      ? `${describe(latest)}；补录 ${latest.supplements.length} 条，已审核对象 ${
          latest.audited_team_ids.length ? latest.audited_team_ids.join('、') : '无'
        }`
      : '未查到注册单'
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核对失败'
  } finally {
    working.value = false
  }
}

onMounted(reload)
</script>

<style scoped>
.order-detail { font-size: 12px; color: #475569; }
.order-supplements { margin: 4px 0 0; padding-left: 16px; }
</style>

/** 队伍注册与报到资格接口：注册单、资格查询、补交报名和值班核对。 */
import { request } from './client'

export type QualificationDecision = {
  ok: boolean
  qualified: boolean
  label: string
  message: string
  team_id: number | null
  team_event: string
  event: string
}

export type SkipReceipt = {
  receipt_id: string
  order_id: number
  run_id: string
  event: string
  team_name: string
  reason: string
  issued_at: string
  message: string
}

export type RegistrationRun = {
  run_id: string
  started_at: string
  request_id: string
  event: string
  team_name: string
  audited_team_ids: number[]
  skip_reason: string
  checkin_id: number | null
  checkin_confirmed: boolean
  checkin_ids?: number[]
  note?: string
  checkin_error?: string
}

export type RegistrationOrder = {
  id: number
  order_id: number
  status: string
  pending: boolean
  event: string
  team_name: string
  leader?: string
  request_id?: string
  skip_receipt: SkipReceipt | null
  skip_reason: string
  audited_team_ids: number[]
  audited_team_names: string[]
  last_run: RegistrationRun | Record<string, never>
  runs: RegistrationRun[]
  supplements: Array<{
    request_id: string
    team_id: number
    team_name: string
    event: string
    submitted_at: string
    status: string
  }>
  can_continue_current: boolean
  need_new_order: boolean
  next_step: string
}

type Result<T> = { ok: boolean; message: string; entry: T }

export async function fetchCheckinQualification(
  entryId: number,
): Promise<QualificationDecision & { ok: boolean }> {
  const response = await request(`/api/team_checkin/qualification?entry_id=${entryId}`)
  if (!response.ok) throw new Error('报到资格核对失败')
  return await response.json()
}

export async function listRegistrationOrders(): Promise<RegistrationOrder[]> {
  const response = await request('/api/team_registration?size=200')
  if (!response.ok) throw new Error('注册单读取失败')
  const payload = (await response.json()) as { items: RegistrationOrder[] }
  return payload.items
}

export async function createRegistrationOrder(values: Record<string, string>): Promise<Result<RegistrationOrder>> {
  const response = await request('/api/team_registration', {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return (await response.json()) as Result<RegistrationOrder>
}

export async function runRegistrationAction(
  orderId: number,
  action: string,
): Promise<Result<RegistrationOrder>> {
  const response = await request(`/api/team_registration/${orderId}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return (await response.json()) as Result<RegistrationOrder>
}

export async function supplementRegistration(
  orderId: number,
  values: Record<string, string>,
  requestId: string,
): Promise<Result<RegistrationOrder>> {
  const response = await request(`/api/team_registration/${orderId}/supplement`, {
    method: 'POST',
    body: JSON.stringify({ values, remark: requestId }),
  })
  return (await response.json()) as Result<RegistrationOrder>
}

export async function lookupRegistration(params: {
  event?: string
  team_name?: string
  request_id?: string
}): Promise<{
  ok: boolean
  orders: RegistrationOrder[]
  latest: RegistrationOrder | null
  can_continue_current: boolean
  need_new_order: boolean
}> {
  const query = new URLSearchParams(
    Object.entries(params).filter(([, value]) => value) as [string, string][],
  ).toString()
  const response = await request(`/api/team_registration/lookup?${query}`)
  if (!response.ok) throw new Error('注册办理核对失败')
  return await response.json()
}

export async function fetchQualification(params: {
  event?: string
  team_name?: string
  order_id?: number | string
}): Promise<{
  ok: boolean
  message: string
  pending_team_ids: number[]
  passed_team_ids: number[]
  can_continue_current: boolean
  need_new_order: boolean
  skip_receipt: SkipReceipt | null
}> {
  const query = new URLSearchParams(
    Object.entries(params)
      .filter(([, value]) => value !== '' && value !== null && value !== undefined)
      .map(([key, value]) => [key, String(value)]),
  ).toString()
  const response = await request(`/api/team_registration/qualification?${query}`)
  if (!response.ok) throw new Error('报名资格查询失败')
  return await response.json()
}

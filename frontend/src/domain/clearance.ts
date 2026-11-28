/** 通关申报办理：补件、审核、撤回与放行申请的纯前端数据层。 */

import { request } from '@/api/client'

export type SupplementRow = {
  id: number
  受理号: string
  原受理号: string
  申报单编号: number
  证明材料: string
  适用港口: string
  材料来源: string
  状态: string
  审核结果: string
  审核是否送达: boolean
  审核是否生效: boolean
  错件: boolean
  撤回结论: string
  办理说明: string
  办理序号: number
}

export type ReleaseRow = {
  id: number
  受理号: string
  挂靠记录编号: number
  航次编号: string
  挂靠港口: string
  申报单编号: number
  原受理号: string
  状态: string
  是否已受理: string
  此前是否已受理: string
  原放行申请: string
  放行说明: string
  办理序号: number
}

export type ClearanceWorkflow = {
  模块: string
  登记编号: number
  原受理号: string
  登记回执: {
    受理回执号: string
    业务模块: string
    业务对象: string
    登记编号: number
    办理请求号: string
    是否受理: boolean
    核验记录: { 核验对象: string; 引用编号: string; 核验结果: string; 说明: string }[]
    引用归属: Record<string, string | number>
  } | null
  航次归属: Record<string, string> | null
  补件: SupplementRow[]
  放行申请: ReleaseRow[]
  错件结论: string[]
  办理说明: string[]
}

type WorkflowAction = {
  ok: boolean
  message: string
}

async function post(path: string, body: Record<string, unknown>): Promise<WorkflowAction> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  if (!response.ok) throw new Error('办理请求未送达')
  return (await response.json()) as WorkflowAction
}

export async function loadClearanceWorkflow(entryId: number): Promise<ClearanceWorkflow> {
  const response = await request(`/api/clearance/${entryId}/workflow`)
  if (!response.ok) throw new Error('办理记录读取失败')
  return (await response.json()) as ClearanceWorkflow
}

export function submitSupplement(
  entryId: number,
  material: string,
  port: string,
  requestId: string,
): Promise<WorkflowAction> {
  return post(`/api/clearance/${entryId}/supplements`, {
    material,
    port,
    request_id: requestId,
  })
}

export function reviewSupplement(
  entryId: number,
  supplementId: number,
): Promise<WorkflowAction> {
  return post(`/api/clearance/${entryId}/supplements/${supplementId}/review`, {})
}

export function deliverSupplementReview(
  entryId: number,
  supplementId: number,
): Promise<WorkflowAction> {
  return post(`/api/clearance/${entryId}/supplements/${supplementId}/review`, {
    deliver: true,
  })
}

export function withdrawSupplement(
  entryId: number,
  supplementId: number,
  reason: string,
): Promise<WorkflowAction> {
  return post(`/api/clearance/${entryId}/supplements/${supplementId}/withdraw`, {
    reason,
  })
}

export function declareDeparture(portCallId: number): Promise<WorkflowAction> {
  return post(`/api/port_call/${portCallId}/departure`, {})
}

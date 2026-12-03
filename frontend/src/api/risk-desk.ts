/** 修复移交风险判定专用接口封装（与 backend/app/routers/handover.py 对应）。 */
import { request } from './client'

export type Json = Record<string, any>

async function postJson<T = Json>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new Error((payload as { detail?: string; message?: string }).detail
      || (payload as { message?: string }).message
      || `接口返回 ${response.status}`)
  }
  return payload as T
}

async function getJson<T = Json>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    throw new Error((payload as { detail?: string }).detail || `接口返回 ${response.status}`)
  }
  return (await response.json()) as T
}

export function fetchRiskSheet(id: number) {
  return getJson<{ ok: boolean; sheet: Json; evaluation: Json; handover: Json | null; gate: Json; custody: Json }>(
    `/api/risk-sheet/${id}`,
  )
}

export function fetchRiskSheetByMove(moveCode: string) {
  return getJson<{ ok: boolean; sheet: Json; evaluation: Json; handover: Json | null; gate: Json; custody: Json }>(
    `/api/risk-sheet/by-move/${encodeURIComponent(moveCode)}`,
  )
}

export function fetchHandoverByCode(moveCode: string) {
  return getJson<{ ok: boolean; handover: Json; risk_sheet: Json | null; custody: Json }>(
    `/api/handovers/by-code/${encodeURIComponent(moveCode)}`,
  )
}

export function fetchArtifactExposure(artifactCode: string, moveCode?: string) {
  const query = moveCode ? `?move_code=${encodeURIComponent(moveCode)}` : ''
  return getJson<{ ok: boolean; handover: Json; evaluation: Json; custody: Json; gate: Json }>(
    `/api/artifact-exposure/${encodeURIComponent(artifactCode)}${query}`,
  )
}

export function reassessRiskSheet(id: number, operator: string, remark?: string) {
  return postJson(`/api/risk-sheet/${id}/reassess`, { operator, remark })
}

export function registerRiskRecheck(id: number, operator: string, conclusion: string) {
  return postJson(`/api/risk-sheet/${id}/recheck`, { operator, conclusion })
}

export function closeRiskSheet(id: number, operator: string, remark?: string) {
  return postJson(`/api/risk-sheet/${id}/close`, { operator, remark })
}

export function claimHandover(id: number, operator: string, remark?: string) {
  return postJson(`/api/handover/${id}/claim`, { operator, remark })
}

export function receiveHandover(id: number, operator: string, remark?: string, riskSheetId?: number) {
  return postJson(`/api/handover/${id}/receive`, { operator, remark, risk_sheet_id: riskSheetId })
}

/** 转正交割流程专用接口封装：模型转正、交割单、预测签收/回执/重试、复核闸门。 */
import { fetchJson, request } from './client'

export type FlowRecord = Record<string, any>

export type FlowEnvelope = {
  ok: boolean
  message?: string
  code?: string
  [key: string]: any
}

async function post<T extends FlowEnvelope = FlowEnvelope>(
  path: string,
  body: Record<string, unknown> = {},
): Promise<T> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  if (!response.ok) {
    let detail = `接口返回 ${response.status}`
    try {
      const payload = (await response.json()) as FlowEnvelope
      if (payload?.message) detail = payload.message
    } catch {
      /* 非 JSON 错误体时保留状态码说明 */
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

function get<T>(path: string): Promise<T> {
  return fetchJson<T>(path)
}

function enc(ref: string | number): string {
  return encodeURIComponent(String(ref))
}

export const flowApi = {
  listVersions: () => get<{ ok: boolean; items: FlowRecord[]; total: number }>('/api/flow/versions'),
  registerVersion: (body: Record<string, unknown>) => post('/api/flow/versions', body),
  activateVersion: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/versions/${enc(ref)}/activate`, body),
  promote: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/versions/${enc(ref)}/promote`, body),
  approveNote: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/notes/${enc(ref)}/approve`, body),
  recycleVersion: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/versions/${enc(ref)}/recycle`, body),
  completeRecycle: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/recycles/${enc(ref)}/complete`, body),
  listNotes: () => get<{ ok: boolean; items: FlowRecord[]; total: number }>('/api/flow/notes'),
  getNote: (ref: string | number) => get<{ ok: boolean; note: FlowRecord }>(`/api/flow/notes/${enc(ref)}`),
  listOrders: (params: Record<string, string> = {}) => {
    const query = new URLSearchParams({ size: '200', ...params }).toString()
    return get<{ ok: boolean; items: FlowRecord[]; total: number }>(`/api/flow/orders?${query}`)
  },
  getOrder: (ref: string | number) =>
    get<{ ok: boolean; order: FlowRecord; summary: FlowRecord; reclaim_decision: string; reclaim_checks: FlowRecord }>(
      `/api/flow/orders/${enc(ref)}`,
    ),
  acceptOrder: (body: Record<string, unknown>) => post('/api/flow/orders', body),
  claim: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/orders/${enc(ref)}/claim`, body),
  returnSignoff: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/orders/${enc(ref)}/signoff`, body),
  confirmReceipt: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/orders/${enc(ref)}/receipt`, body),
  submitResult: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/orders/${enc(ref)}/result`, body),
  retryOrder: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/orders/${enc(ref)}/retry`, body),
  reclaim: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/orders/${enc(ref)}/reclaim`, body),
  restoreArtifact: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/orders/${enc(ref)}/restore`, body),
  listReviews: () => get<{ ok: boolean; items: FlowRecord[]; total: number }>('/api/flow/reviews'),
  createReview: (body: Record<string, unknown>) => post('/api/flow/reviews', body),
  confirmReview: (ref: string | number, body: Record<string, unknown> = {}) =>
    post(`/api/flow/reviews/${enc(ref)}/confirm`, body),
  listEvents: (order?: string) =>
    get<{ ok: boolean; items: FlowRecord[]; total: number }>(`/api/flow/events${order ? `?order=${enc(order)}` : ''}`),
}

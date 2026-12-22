import client from './client'

export interface AutoWonderTaskReview {
  root_dispatch: string
  review_expires_at: string
  operation_maximum_micros: number
  grant_maximum_micros: number
}

export interface AutoWonderTaskTerms {
  budget_micros: number
  expires_at: string
}

export interface AutoWonderTaskPreview extends AutoWonderTaskTerms {
  preview_binding: string
  preview_expires_at: string
  root_dispatch: string
  provider_id: number
  group_id: number
  key_id: number
  billing_bucket: 'wallet' | 'subscription'
  subscription_id: number | null
  model: string
  protocol: string
  operation_maximum_micros: number
}

const reviewPath = '/autowonder/task-reviews'

export async function resolveAutoWonderTaskReview(reviewCode: string, signal: AbortSignal) {
  const response = await client.post<AutoWonderTaskReview>(
    `${reviewPath}/resolve`,
    { review_code: reviewCode },
    { signal },
  )
  return response.data
}

export async function previewAutoWonderTaskReview(
  reviewCode: string,
  terms: AutoWonderTaskTerms,
  signal: AbortSignal,
) {
  const response = await client.post<AutoWonderTaskPreview>(
    `${reviewPath}/preview`,
    { review_code: reviewCode, budget_micros: terms.budget_micros, expires_at: terms.expires_at },
    { signal },
  )
  return response.data
}

export async function approveAutoWonderTaskReview(
  reviewCode: string,
  preview: AutoWonderTaskPreview,
  signal: AbortSignal,
) {
  const response = await client.post<{ status: 'approved' }>(
    `${reviewPath}/approve`,
    {
      review_code: reviewCode,
      budget_micros: preview.budget_micros,
      expires_at: preview.expires_at,
      preview_binding: preview.preview_binding,
      confirmed: true,
    },
    { signal },
  )
  return response.data
}

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import client from '@/api/client'
import type { AutoWonderTaskTerms } from '@/api/autoWonderTaskReview'
import { replaceBrowserSession } from '@/auth/browserSession'
import { installAuthNavigationGuards } from '@/router/authGuard'
import AutoWonderTaskReviewView from '@/views/AutoWonderTaskReviewView.vue'

vi.mock('@/api/client', () => ({ default: { post: vi.fn() } }))

const reviewCode = 'A'.repeat(43)
const previewBinding = 'synthetic-preview-binding'
const reviewPath = '/autowonder/task-review'
const endpoint = '/autowonder/task-reviews'
const reviewUrl = `${reviewPath}?review=${reviewCode}`
const post = vi.mocked(client.post)

function reviewResult() {
  return {
    root_dispatch: '10037',
    review_expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
    operation_maximum_micros: 50_000,
    grant_maximum_micros: 2_000_000,
  }
}

function previewResult(terms: { budget_micros: number; expires_at: string }) {
  return {
    ...reviewResult(),
    ...terms,
    preview_binding: previewBinding,
    preview_expires_at: new Date(Date.now() + 2 * 60_000).toISOString(),
    provider_id: 9,
    group_id: 2,
    key_id: 53,
    billing_bucket: 'subscription',
    subscription_id: 57,
    model: 'test-model',
    protocol: 'messages',
  }
}

function mockSuccess() {
  post.mockImplementation(async (path, data) => {
    if (path === `${endpoint}/resolve`) return { data: reviewResult() }
    if (path === `${endpoint}/preview`) return { data: previewResult(data as AutoWonderTaskTerms) }
    if (path === `${endpoint}/approve`) return { data: { status: 'approved' } }
    throw new Error('unexpected review endpoint')
  })
}

function memoryRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<main>Home</main>' } },
      { path: '/login', name: 'Login', component: { template: '<main>Login</main>' }, meta: { public: true } },
      { path: reviewPath, name: 'AutoWonderTaskReview', component: AutoWonderTaskReviewView },
    ],
  })
}

async function mountReview(url = reviewUrl) {
  replaceBrowserSession({ accessToken: 'synthetic-browser-session', refreshToken: null })
  const router = memoryRouter()
  await router.push(url)
  const wrapper = mount(AutoWonderTaskReviewView, { global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}

describe('AutoWonder employee review', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    post.mockReset()
  })

  it('preserves the opaque link across the existing employee sign-in redirect', async () => {
    const router = memoryRouter()
    const uninstall = installAuthNavigationGuards(router)
    await router.push(reviewUrl)
    expect(router.currentRoute.value.name).toBe('Login')
    expect(router.currentRoute.value.query.redirect).toBe(reviewUrl)
    expect(post).not.toHaveBeenCalled()
    uninstall()
  })

  it('previews lossless billing terms and approves only after the explicit action', async () => {
    mockSuccess()
    const wrapper = await mountReview()
    expect(post.mock.calls[0]?.slice(0, 2)).toEqual([`${endpoint}/resolve`, { review_code: reviewCode }])
    expect(wrapper.text()).toContain('10037')
    expect(wrapper.findAll('button').some(button => button.text().includes('Approve spending'))).toBe(false)

    await wrapper.get('#auto-wonder-budget').setValue('1.234567')
    const expiry = new Date(wrapper.get<HTMLInputElement>('#auto-wonder-expiry').element.value)
      .toISOString().replace('.000Z', 'Z')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(post.mock.calls[1]?.slice(0, 2)).toEqual([
      `${endpoint}/preview`, { review_code: reviewCode, budget_micros: 1_234_567, expires_at: expiry },
    ])
    expect(wrapper.text()).toContain('Subscription 57')
    expect(wrapper.text()).toContain('test-model')
    expect(wrapper.text()).toContain('1.234567')
    expect(wrapper.text()).not.toContain(previewBinding)

    await wrapper.findAll('button').find(button => button.text().includes('Approve spending'))!.trigger('click')
    await flushPromises()
    expect(post.mock.calls[2]?.slice(0, 2)).toEqual([
      `${endpoint}/approve`, {
        review_code: reviewCode, budget_micros: 1_234_567, expires_at: expiry,
        preview_binding: previewBinding, confirmed: true,
      },
    ])
    expect(wrapper.text()).toContain('Task spending approved')
    const storedValues = Array.from({ length: localStorage.length }, (_, index) => localStorage.getItem(localStorage.key(index)!))
    expect(storedValues.join()).not.toContain(previewBinding)
    expect(storedValues.join()).not.toContain(reviewCode)
    expect(sessionStorage.length).toBe(0)
    wrapper.unmount()
  })

  it('never resolves a duplicated opaque review query', async () => {
    const wrapper = await mountReview(`${reviewUrl}&review=${reviewCode}`)
    expect(post).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('This review link is unavailable')
    wrapper.unmount()
  })

  it('rejects excess decimal precision and invalidates the preview when terms are edited', async () => {
    mockSuccess()
    const wrapper = await mountReview()
    await wrapper.get('#auto-wonder-budget').setValue('1.2345678')
    await wrapper.get('form').trigger('submit')
    expect(post).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('Enter a budget within the allowed range')
    await wrapper.get('#auto-wonder-budget').setValue('0.5')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('Approve spending')
    await wrapper.get('#auto-wonder-budget').setValue('0.75')
    expect(wrapper.text()).not.toContain('Approve spending')
    expect(post).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('requires a new preview on changed terms and shows no backend-provided error text', async () => {
    mockSuccess()
    const wrapper = await mountReview()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    post.mockRejectedValueOnce({
      isAxiosError: true,
      response: { status: 409, data: { code: 'TASK_GRANT_PREVIEW_CHANGED', message: previewBinding } },
    })
    await wrapper.findAll('button').find(button => button.text().includes('Approve spending'))!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Preview again before approving')
    expect(wrapper.text()).not.toContain('Approve spending')
    expect(wrapper.text()).not.toContain(previewBinding)
    expect(post).toHaveBeenCalledTimes(3)
    wrapper.unmount()
  })

  it('drops a previous employee’s review on session replacement', async () => {
    mockSuccess()
    const wrapper = await mountReview()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('Subscription 57')
    post.mockRejectedValueOnce({ isAxiosError: true, response: { status: 404, data: { code: 'TASK_REVIEW_NOT_FOUND' } } })
    replaceBrowserSession({ accessToken: 'other-synthetic-browser-session', refreshToken: null })
    await flushPromises()
    expect(wrapper.text()).not.toContain('Subscription 57')
    expect(wrapper.text()).toContain('This review link is unavailable')
    expect(post.mock.calls[2]?.[0]).toBe(`${endpoint}/resolve`)
    wrapper.unmount()
  })
})

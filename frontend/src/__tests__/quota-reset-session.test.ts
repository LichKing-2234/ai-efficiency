import { expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import client from '@/api/client'
import { clearBrowserSession, replaceBrowserSession } from '@/auth/browserSession'
import { installAuthNavigationGuards } from '@/router/authGuard'
import App from '@/App.vue'
import DashboardView from '@/views/DashboardView.vue'
import QuotaResetView from '@/views/QuotaResetView.vue'
import { withTeleportedContent } from './helpers/teleport'

vi.mock('@/components/AppLayout.vue', () => ({ default: { template: '<main><slot /></main>' } }))

it.each(['storage', 'focus'])('withdraws the administrator decision after another tab signs in as a requester (%s)', async event => {
  const original = client.defaults.adapter
  const pinia = createPinia()
  setActivePinia(pinia)
  replaceBrowserSession({ accessToken: 'fixture-admin', refreshToken: null })
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/usage', name: 'Usage', component: DashboardView, children: [
      { path: 'quota-reset', name: 'UsageQuotaReset', component: QuotaResetView },
    ] },
  ] })
  const disposeGuards = installAuthNavigationGuards(router)
  const reads: string[] = []
  const writes: string[] = []
  client.defaults.adapter = async config => {
    const admin = config.headers.Authorization === 'Bearer fixture-admin'
    const user = admin
      ? { id: 99, role: 'admin', username: 'admin', email: 'admin@example.com', auth_source: 'ldap' }
      : { id: 7, role: 'user', username: 'alice', email: 'alice@example.com', auth_source: 'ldap' }
    const url = config.url!
    if (config.method !== 'get') writes.push(url)
    let data: unknown = { items: [], is_representative: false, account_count: 0, total_count: 0 }
    if (url === '/auth/me') data = user
    if (url.endsWith('/quota-reset/requests')) {
      reads.push(`${user.role} ${url}`)
      data = { total: 1, items: [{
        id: admin ? 1 : 2, group_name: admin ? 'Group Alpha' : 'Group Beta',
        requester_user_id: admin ? 8 : 7, status: 'pending', resolved_approver_user_ids: [],
      }] }
    }
    return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
  }
  await router.push('/usage/quota-reset?queue=admin')
  const wrapper = withTeleportedContent(mount(App, { global: { plugins: [pinia, router] } }))
  try {
    await flushPromises()
    expect(reads).toEqual(['admin /admin/quota-reset/requests'])
    await wrapper.get('[data-testid="quota-reset-approve-1"]').trigger('click')
    await wrapper.get('[data-testid="quota-reset-decision-comment"]').setValue('Reviewed')
    localStorage.setItem('token', 'fixture-user')
    window.dispatchEvent(new Event(event))
    await flushPromises()
    expect(wrapper.find('[data-testid="quota-reset-decision-comment"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Group Alpha')
    expect(wrapper.text()).toContain('Group Beta')
    expect(reads).toEqual(['admin /admin/quota-reset/requests', 'user /user/quota-reset/requests'])
    expect(writes).toEqual([])
  } finally {
    wrapper.unmount()
    disposeGuards()
    disposePinia(pinia)
    clearBrowserSession()
    client.defaults.adapter = original
  }
})

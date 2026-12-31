import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import client from '@/api/client'
import { clearBrowserSession, replaceBrowserSession, rotateBrowserSession } from '@/auth/browserSession'
import { installAuthNavigationGuards } from '@/router/authGuard'
import App from '@/App.vue'
import DashboardView from '@/views/DashboardView.vue'
import { cleanupTeleportedContent, withTeleportedContent } from './helpers/teleport'

const adapter = client.defaults.adapter
const cleanup: (() => void)[] = []

async function settle() {
  await flushPromises()
  await vi.dynamicImportSettled()
  await flushPromises()
}

afterEach(() => {
  cleanupTeleportedContent()
  while (cleanup.length) cleanup.pop()!()
  client.defaults.adapter = adapter
  clearBrowserSession()
})

it.each(['same', 'rotate', 'failed', 'switch', 'switch-failed', 'return', 'replace', 'exit', 'unmount'])(
  'refreshes a confirmed multiplier only in the originating member view (%s)', async mode => {
    const session = replaceBrowserSession({ accessToken: 'fixture-alice', refreshToken: null })
    const pinia = createPinia()
    setActivePinia(pinia)
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/usage/members/:user_id', name: 'UsageMember', component: DashboardView },
      { path: '/:pathMatch(.*)*', component: { template: '<div>Other</div>' } },
    ] })
    cleanup.push(() => disposePinia(pinia), installAuthNavigationGuards(router))
    let finish!: () => void
    const pending = new Promise<void>(resolve => { finish = resolve })
    const reads: string[] = []
    const writes: string[] = []
    const failed = mode.endsWith('failed')
    let updated = false
    client.defaults.adapter = async config => {
      const url = config.url!
      let data: unknown = {}
      if (url === '/auth/me') data = { id: mode === 'replace' && writes.length ? 4 : 1, username: 'alice', role: 'user' }
      if (url === '/user/relay-accounts/options') data = []
      const match = url.match(/subjects\/(\d+)\/usage\/(dashboard|credits)$/)
      if (match) {
        const id = Number(match[1])
        reads.push(match[1] + '/' + match[2])
        data = match[2] === 'credits' ? { users: [] } : {
          configured: true, trend: [], models: [],
          subject: { subject_type: 'member', user_id: id, email: 'member' + id + '@example.com' },
          subject_subscription_groups: [{
            group_id: '42', group_name: 'Group Alpha', editable: true, subscription_status: 'active',
            effective_multiplier: id === 2 && updated ? 2 : 1, monthly_display_used_usd: 4, monthly_effective_allowance_usd: 10,
          }],
        }
      }
      if (config.method !== 'get') {
        writes.push(config.method + ' ' + url)
        await pending
        if (failed) throw new Error('Update unavailable')
        updated = true
      }
      return { config, status: 200, statusText: 'OK', headers: {}, data: { data } }
    }
    await router.push('/usage/members/2')
    const wrapper = withTeleportedContent(mount(App, { global: { plugins: [pinia, router] } }))
    await settle()
    await wrapper.get('[data-testid="edit-multiplier-42"]').trigger('click')
    await settle()
    await wrapper.get('[data-testid="multiplier-input"]').setValue('2')
    await wrapper.findAll('button').find(button => button.text() === 'Confirm')!.trigger('click')
    await flushPromises()
    expect(writes).toEqual(['put /user/team-usage/subjects/2/groups/42/rate-multiplier'])
    if (mode.startsWith('switch') || mode === 'return') await router.push('/usage/members/3')
    if (mode === 'return') await router.push('/usage/members/2')
    if (mode === 'exit') await router.push('/work-items')
    if (mode === 'unmount') wrapper.unmount()
    if (mode === 'replace') replaceBrowserSession({ accessToken: 'fixture-bob', refreshToken: null })
    if (mode === 'rotate') rotateBrowserSession(session.generation, { accessToken: 'fixture-rotated', refreshToken: null })
    await settle()
    const before = reads.length
    finish()
    await settle()
    const shouldRefresh = mode === 'same' || mode === 'rotate'
    expect(reads.slice(before)).toEqual(shouldRefresh ? ['2/dashboard', '2/credits'] : [])
    expect(writes).toHaveLength(1)
    if (mode !== 'unmount') {
      expect(wrapper.text().includes('Unable to update rate multiplier')).toBe(mode === 'failed')
      if (shouldRefresh) expect(wrapper.text()).toContain('2x')
      if (mode.startsWith('switch')) expect(wrapper.text()).toContain('member3@example.com')
    }
  },
)

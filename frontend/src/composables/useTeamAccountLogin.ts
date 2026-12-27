import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { login } from '@/api/auth'
import {
  revealAdminTeamAccountCredentials,
  revealTeamAccountCredentials,
} from '@/api/teamAccounts'
import { replaceBrowserSession } from '@/auth/browserSession'
import { stashImpersonationReturn } from '@/auth/impersonation'
import type { useAccountRead } from './useTeamAccountReads'
import { useTeamSession } from '@/composables/useTeamSession'
import { useI18n } from '@/i18n'
import type { TeamAccountSummary } from '@/types'

type AccountMode = 'user' | 'admin'

/**
 * Signs the operator in as a team account.
 *
 * The account has no interactive login of its own, so the browser exchanges the
 * account's Relay credentials for a normal session, keeps the operator session
 * aside, and the banner restores it afterwards.
 */
export function useTeamAccountLogin(session = useTeamSession(), begin?: ReturnType<typeof useAccountRead>) {
  const { t } = useI18n()
  const pendingAccountID = ref<number | null>(null)

  let operation = 0
  function cancelLogin(id: number | null) {
    if (pendingAccountID.value === id) {
      operation++
      pendingAccountID.value = null
    }
  }
  watch(session.generation, () => cancelLogin(pendingAccountID.value))

  async function loginAs(account: TeamAccountSummary, mode: AccountMode = 'user') {
    if (pendingAccountID.value !== null || !session.current()) return
    const generation = session.generation.value
    const request = ++operation
    const current = () => request === operation && session.current(generation)
    pendingAccountID.value = account.id
    const read = begin?.(account.id)
    let revealing = true
    try {
      const credentialResponse = mode === 'admin'
        ? await revealAdminTeamAccountCredentials(account.id, current)
        : await revealTeamAccountCredentials(account.id, current)
      if (!current()) return
      revealing = false
      const credentials = credentialResponse.data.data
      if (!credentials) throw new Error('credentials unavailable')

      const loginResponse = await login({
        username: credentials.email || credentials.username,
        password: credentials.password,
        source: 'sso',
      }, current)
      if (!current()) return
      const payload = loginResponse.data.data
      const accessToken = payload?.tokens?.access_token || payload?.token
      if (!accessToken) throw new Error('login response missing token')

      if (!stashImpersonationReturn(account.name)) {
        throw new Error('current session cannot be restored')
      }
      replaceBrowserSession({
        accessToken,
        refreshToken: payload?.tokens?.refresh_token || payload?.refresh_token || null,
      })
      window.location.assign('/usage')
    } catch (error: unknown) {
      if (revealing && read && !read.fail(error)) return
      if (!current()) return
      const message = error instanceof Error && error.message
        ? error.message
        : String(error)
      ElMessage.error(t('teamAccounts.loginAsFailed', { message }))
    } finally {
      if (current()) pendingAccountID.value = null
    }
  }

  return { loginAs, pendingAccountID, cancelLogin }
}

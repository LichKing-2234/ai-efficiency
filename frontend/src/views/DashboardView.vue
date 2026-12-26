<script setup lang="ts">
import { computed, provide, ref, watch } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import AppLayout from '@/components/AppLayout.vue'
import UserUsageDashboard from '@/components/user/usage/UserUsageDashboard.vue'
import UsageCenterTabs from '@/components/user/usage/UsageCenterTabs.vue'
import { getTeamUsageScope } from '@/api/teamUsage'
import { getOwnerAccountScope } from '@/api/ownerAccounts'
import { listTeamAccounts } from '@/api/teamAccountList'
import { useI18n } from '@/i18n'
import { onTeamAccountsEmpty, useTeamSession } from '@/composables/useTeamSession'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const auth = useAuthStore()
const teamMode = ref<'loading' | 'representative' | 'accounts' | 'none' | 'error'>('loading')
const hasTeamUsageScope = computed(() => teamMode.value === 'representative' || teamMode.value === 'accounts')
const hasOwnerAccountsScope = ref(false)
const isMemberUsageRoute = computed(() => route.name === 'UsageMember')
const isUsageCenterRoute = computed(() => route.matched.some((record) => record.name === 'Usage'))
const activeTab = computed(() => {
  if (route.name === 'UsagePools') return 'pools'
  if (route.name === 'UsageTeam') return 'team'
  if (route.name === 'UsageQuotaReset') return 'quota-reset'
  if (route.name === 'usage-accounts') return 'accounts'
  return 'personal'
})

const session = useTeamSession()
provide(onTeamAccountsEmpty, () => {
  if (session.current() && route.name === 'UsageTeam' && teamMode.value === 'accounts') {
    teamMode.value = 'none'
  }
})

let scopeRequest = 0
async function discoverTeamAccess() {
  if (!session.current()) return
  const generation = session.generation.value
  const request = ++scopeRequest
  const current = () => request === scopeRequest && session.current(generation)
  teamMode.value = 'loading'
  try {
    const { data: scope } = (await getTeamUsageScope()).data
    if (!current()) return
    if (scope?.is_representative === true) {
      teamMode.value = 'representative'
      return
    }
    const accounts = await listTeamAccounts()
    if (!current()) return
    teamMode.value = (accounts.data.data?.items?.length ?? 0) > 0 ? 'accounts' : 'none'
  } catch {
    if (current()) teamMode.value = 'error'
  }
}

// Keep department links working for representatives and organization account
// managers. Only replace old bookmarks after both permissions are known.
watch([() => route.name, teamMode], ([name, mode]) => {
  if (name === 'UsageTeam' && mode === 'none') void router.replace({ name: 'UsagePools' })
})

watch([isUsageCenterRoute, session.generation], ([active, generation], _, onCleanup) => {
  teamMode.value = 'loading'
  hasOwnerAccountsScope.value = false
  if (!active || generation == null) return
  onCleanup(() => { scopeRequest++ })
  void discoverTeamAccess()
  void getOwnerAccountScope()
    .then((response) => {
      if (!session.current(generation)) return
      const data = response.data.data
      hasOwnerAccountsScope.value = (data?.account_count ?? 0) > 0
        || (auth.isAdmin && data?.impersonation_enabled === true)
    })
    .catch(() => { if (session.current(generation)) hasOwnerAccountsScope.value = false })
}, { immediate: true })

// Re-enter through the route's identity guard if a different tab replaced
// storage. Never mount a new team's data under the previous tab's identity.
watch([activeTab, session.external], ([tab, external]) => {
  if (tab === 'team' && external) {
    window.location.reload()
  }
}, { immediate: true })
</script>

<template>
  <AppLayout v-if="isMemberUsageRoute">
    <UserUsageDashboard :key="String(route.params.user_id)" embedded member-route />
  </AppLayout>
  <AppLayout v-else-if="isUsageCenterRoute">
    <div class="space-y-6">
      <header data-testid="usage-center-banner">
        <h1 class="text-2xl font-semibold text-slate-950">{{ t('usageDashboard.title') }}</h1>
        <p class="mt-1 max-w-3xl text-sm text-slate-600">{{ t('usageDashboard.subtitle') }}</p>
      </header>
      <UsageCenterTabs :active="activeTab" :show-team="hasTeamUsageScope" :show-accounts="hasOwnerAccountsScope" show-quota-reset />
      <UserUsageDashboard v-if="route.name === 'Usage'" embedded home-mode />
      <template v-else-if="route.name === 'UsageTeam'">
        <p v-if="teamMode === 'loading' || teamMode === 'none'" role="status" class="text-sm text-slate-500">{{ t('settings.loading') }}</p>
        <ElAlert v-else-if="teamMode === 'error'" :closable="false" show-icon
          type="warning" :title="t('teamUsage.unavailable')">
          <ElButton link type="primary" @click="discoverTeamAccess">{{ t('pagination.retry') }}</ElButton>
        </ElAlert>
        <RouterView v-else :key="teamMode" :mode="teamMode" />
      </template>
      <RouterView v-else />
    </div>
  </AppLayout>
  <UserUsageDashboard v-else embedded home-mode />
</template>

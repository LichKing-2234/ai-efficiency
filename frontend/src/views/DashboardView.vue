<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterView, useRoute } from 'vue-router'
import AppLayout from '@/components/AppLayout.vue'
import UserUsageDashboard from '@/components/user/usage/UserUsageDashboard.vue'
import UsageCenterTabs from '@/components/user/usage/UsageCenterTabs.vue'
import { getTeamUsageScope } from '@/api/teamUsage'
import { getOwnerAccountScope } from '@/api/ownerAccounts'
import { listTeamAccounts } from '@/api/teamAccountList'
import { useI18n } from '@/i18n'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const { t } = useI18n()
const auth = useAuthStore()
const teamMode = ref<'loading' | 'representative' | 'peers' | 'accounts' | 'none' | 'error'>('loading')
const hasManagedAccounts = ref(false)
const hasTeamUsageScope = computed(() => ['representative', 'peers', 'accounts'].includes(teamMode.value))
const hasOwnerAccountsScope = ref(false)
const isMemberUsageRoute = computed(() => route.name === 'UsageMember')
const isUsageCenterRoute = computed(() => route.matched.some((record) => record.name === 'Usage'))
const activeTab = computed(() => {
  if (route.name === 'UsageTeam') return 'team'
  if (route.name === 'UsageQuotaReset') return 'quota-reset'
  if (route.name === 'usage-accounts') return 'accounts'
  return 'personal'
})

let scopeRequest = 0
async function discoverTeamAccess() {
  const request = ++scopeRequest
  teamMode.value = 'loading'
  hasManagedAccounts.value = false
  try {
    const { data: scope } = (await getTeamUsageScope()).data
    if (request !== scopeRequest) return
    if (scope?.is_representative === true) {
      teamMode.value = 'representative'
      return
    }
    // Members can read peer usage without waiting for account management.
    const peers = scope?.can_view_peers === true
    if (peers) teamMode.value = 'peers'
    const accounts = await listTeamAccounts().catch(() => null)
    if (request !== scopeRequest) return
    hasManagedAccounts.value = (accounts?.data?.data?.items?.length ?? 0) > 0
    if (!peers) teamMode.value = hasManagedAccounts.value ? 'accounts' : 'none'
  } catch {
    if (request === scopeRequest) teamMode.value = 'error'
  }
}

watch(isUsageCenterRoute, (active, _, onCleanup) => {
  if (!active) return
  onCleanup(() => { scopeRequest++ })
  void discoverTeamAccess()
  void getOwnerAccountScope()
    .then((response) => {
      const data = response.data.data
      hasOwnerAccountsScope.value = (data?.account_count ?? 0) > 0
        || (auth.isAdmin && data?.impersonation_enabled === true)
    })
    .catch(() => { hasOwnerAccountsScope.value = false })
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
        <p v-if="teamMode === 'loading'" role="status" class="text-sm text-slate-500">{{ t('settings.loading') }}</p>
        <ElAlert v-else-if="teamMode === 'error' || teamMode === 'none'" :closable="false" show-icon
          :type="teamMode === 'error' ? 'warning' : 'info'"
          :title="t(teamMode === 'error' ? 'teamUsage.unavailable' : 'teamUsage.noScope')">
          <ElButton link type="primary" @click="discoverTeamAccess">{{ t('pagination.retry') }}</ElButton>
        </ElAlert>
        <RouterView v-else :key="teamMode" :mode="teamMode" :manages-accounts="hasManagedAccounts" />
      </template>
      <RouterView v-else />
    </div>
  </AppLayout>
  <UserUsageDashboard v-else embedded home-mode />
</template>

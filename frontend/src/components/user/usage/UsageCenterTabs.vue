<script setup lang="ts">
import { computed } from 'vue'
import { useMediaQuery } from '@/composables/useMediaQuery'
import { useI18n } from '@/i18n'
import { useRouter } from 'vue-router'
import { createFeatureTranslator } from '@/utils/featureI18n'
import { ownerAccountsTabMessages } from '@/locales/ownerAccountsTab'

const props = defineProps<{
  active: 'personal' | 'pools' | 'team' | 'quota-reset' | 'accounts'
  showTeam?: boolean
  showQuotaReset?: boolean
  showAccounts?: boolean
}>()

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'ownerAccounts', ownerAccountsTabMessages)
const router = useRouter()
const compact = useMediaQuery('(max-width: 479px)')
const options = computed(() => {
  const hasAccounts = props.showAccounts || props.active === 'accounts'
  const items = [
    { label: baseT('usageDashboard.personalTab'), value: 'personal' },
    { label: baseT('usageDashboard.poolTab'), value: 'pools' },
  ]
  if (props.showTeam) {
    const key = compact.value && hasAccounts ? 'usageDashboard.teamTabShort' : 'usageDashboard.teamTab'
    items.push({ label: baseT(key), value: 'team' })
  }
  if (props.showQuotaReset || props.active === 'quota-reset') items.push({ label: baseT('quotaReset.tab'), value: 'quota-reset' })
  if (hasAccounts) items.push({ label: t('ownerAccounts.tab'), value: 'accounts' })
  return items
})

function selectTab(name: string | number) {
  if (name === 'pools') void router.push('/usage/pools')
  else if (name === 'team') void router.push('/usage/team')
  else if (name === 'quota-reset') void router.push('/usage/quota-reset')
  else if (name === 'accounts') void router.push('/usage/accounts')
  else void router.push('/usage')
}
</script>

<template>
  <ElSegmented
    data-testid="usage-center-tabs"
    :model-value="active"
    :options="options"
    class="w-full max-w-full !min-h-11 sm:w-auto lg:!min-h-8"
    @change="selectTab"
  >
    <template #default="{ item }">
      <span
        class="whitespace-normal text-balance leading-tight max-[380px]:[overflow-wrap:anywhere] lg:whitespace-nowrap"
        :class="{ 'max-sm:text-xs': options.length > 4 }"
      >{{ item.label }}</span>
    </template>
  </ElSegmented>
</template>

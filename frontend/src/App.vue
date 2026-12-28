<script setup lang="ts">
import { RouterLink, RouterView } from 'vue-router'
import { usePageSession } from '@/composables/usePageSession'
import { useI18n } from '@/i18n'

const { state, version, verify } = usePageSession()
const { t } = useI18n()
</script>

<template>
  <RouterView v-if="state === 'ready'" :key="version" />
  <main v-else class="mx-auto max-w-lg space-y-3 px-5 py-12">
    <p v-if="state === 'checking'" role="status">{{ t('settings.loading') }}</p>
    <RouterLink v-else-if="state === 'signed-out'" class="text-blue-700 underline" to="/login">{{ t('auth.signIn') }}</RouterLink>
    <template v-else>
      <ElAlert type="error" :closable="false" :title="t('auth.profileLoadFailed')" />
      <ElButton data-testid="page-identity-retry" type="primary" @click="verify">{{ t('pagination.retry') }}</ElButton>
    </template>
  </main>
</template>

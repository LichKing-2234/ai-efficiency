<script setup lang="ts">
import { Close } from '@element-plus/icons-vue'
import { useI18n } from '@/i18n'
import AppSidebar from './AppSidebar.vue'

const open = defineModel<boolean>({ required: true })
const { t } = useI18n()
</script>

<template>
  <el-drawer
    v-model="open"
    append-to-body
    destroy-on-close
    direction="ltr"
    :show-close="false"
    header-class="!m-0"
    body-class="!p-0"
    size="min(20rem, 86vw)"
  >
    <template #header>
      <span class="text-sm font-semibold text-slate-900">{{ t('nav.menu') }}</span>
      <el-button
        :icon="Close"
        :title="t('app.close')"
        text
        @click="open = false"
      />
    </template>
    <div id="mobile-navigation" class="h-full">
      <AppSidebar v-if="open" mobile @navigate="open = false" />
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { defineAsyncComponent, ref, watch } from 'vue'
import { Menu, Switch } from '@element-plus/icons-vue'
import AppSidebar from './AppSidebar.vue'
// Loaded only when an impersonation session exists, so the shared shell stays inside its budget.
const ImpersonationBanner = defineAsyncComponent(() => import('./ImpersonationBanner.vue'))
import ElementPlusLocaleProvider from './ElementPlusLocaleProvider.vue'
import { useDesktopLayout } from '@/composables/useMediaQuery'
import { useI18n } from '@/i18n'

const MobileNavigationDrawer = defineAsyncComponent(() => import('./MobileNavigationDrawer.vue'))
const mobileNavRequested = ref(false)
const mobileNavOpen = ref(false)
const desktopLayout = useDesktopLayout()
const { languageToggleLabel, t, toggleLocale } = useI18n()

function openMobileNav() {
  mobileNavRequested.value = true
  mobileNavOpen.value = true
}

watch(desktopLayout, (isDesktop) => {
  if (isDesktop) mobileNavOpen.value = false
})

</script>

<template>
  <ElementPlusLocaleProvider>
    <div class="min-h-screen bg-slate-50 md:flex md:h-screen md:overflow-hidden">
      <header class="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-slate-200 bg-white px-4 md:hidden">
        <el-button
          :icon="Menu"
          :aria-expanded="mobileNavOpen"
          aria-controls="mobile-navigation"
          @click="openMobileNav"
        >
          {{ t('nav.menu') }}
        </el-button>
        <div class="text-sm font-semibold text-slate-900">{{ t('app.title') }}</div>
        <el-button :icon="Switch" plain @click="toggleLocale">
          {{ languageToggleLabel }}
        </el-button>
      </header>

      <AppSidebar class="hidden h-screen md:flex" />

      <main class="min-h-screen min-w-0 flex-1 overflow-auto p-4 sm:p-6 lg:p-8 md:h-screen md:min-h-0">
        <ImpersonationBanner />
        <slot />
      </main>

      <MobileNavigationDrawer v-if="mobileNavRequested" v-model="mobileNavOpen" />
    </div>
  </ElementPlusLocaleProvider>
</template>

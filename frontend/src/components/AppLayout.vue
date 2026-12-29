<script setup lang="ts">
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { Close, Menu, Switch } from '@element-plus/icons-vue'
import AppSidebar from './AppSidebar.vue'
// Loaded only when an impersonation session exists, so the shared shell stays inside its budget.
const ImpersonationBanner = defineAsyncComponent(() => import('./ImpersonationBanner.vue'))
import ElementPlusLocaleProvider from './ElementPlusLocaleProvider.vue'
import { useDesktopLayout } from '@/composables/useMediaQuery'
import { usePageOwner } from '@/composables/usePageSession'
import { useI18n } from '@/i18n'
import { getRepresentativeRelayNavigation, type RepresentativeRelayNavigation } from '@/api/representativeRelayAccounts'
import { useAuthStore } from '@/stores/auth'

const props = defineProps<{
  representativeRelayNavigation?: Partial<RepresentativeRelayNavigation> & { actorId?: number }
}>()

const auth = useAuthStore()
const ownsPage = usePageOwner()
const mobileNavOpen = ref(false)
const desktopLayout = useDesktopLayout()
const { languageToggleLabel, t, toggleLocale } = useI18n()
const fetchedNavigation = ref<RepresentativeRelayNavigation & { actorId: number }>()
const pageOwnsNavigation = computed(() => props.representativeRelayNavigation !== undefined)
const relayNavigation = computed(() => {
  if (!pageOwnsNavigation.value) return fetchedNavigation.value
  const facts = props.representativeRelayNavigation
  const actorId = facts?.actorId
  if (actorId === undefined || actorId !== auth.user?.id || !ownsPage()) return undefined
  return { ...facts, actorId }
})

watch([() => auth.user?.id, () => auth.user?.role, pageOwnsNavigation], async ([actorId, , ownedByPage], _previous, onCleanup) => {
  let current = true
  onCleanup(() => { current = false })
  fetchedNavigation.value = undefined
  // Receipt pages own this source even while their profile is still loading.
  if (actorId === undefined || ownedByPage || !ownsPage()) return
  try {
    const navigation = await getRepresentativeRelayNavigation()
    if (current && ownsPage()) fetchedNavigation.value = { ...navigation, actorId }
  } catch {
    // The sidebar only displays confirmed navigation facts.
  }
}, { immediate: true, flush: 'sync' })

function openMobileNav() {
  mobileNavOpen.value = true
}

function closeMobileNav() {
  mobileNavOpen.value = false
}

watch(desktopLayout, (isDesktop) => {
  if (isDesktop) closeMobileNav()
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

      <AppSidebar :representative-relay-navigation="relayNavigation" class="hidden h-screen md:flex" />

      <main class="min-h-screen min-w-0 flex-1 overflow-auto p-4 sm:p-6 lg:p-8 md:h-screen md:min-h-0">
        <ImpersonationBanner />
        <slot />
      </main>

      <el-drawer
        v-model="mobileNavOpen"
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
            @click="closeMobileNav"
          />
        </template>
        <div id="mobile-navigation" class="h-full">
          <AppSidebar v-if="mobileNavOpen" :representative-relay-navigation="relayNavigation" mobile @navigate="closeMobileNav" />
        </div>
      </el-drawer>
    </div>
  </ElementPlusLocaleProvider>
</template>

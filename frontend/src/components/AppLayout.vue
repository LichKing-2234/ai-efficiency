<script setup lang="ts">
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { Close, Menu, Switch } from '@element-plus/icons-vue'
import AppSidebar from './AppSidebar.vue'
// Loaded only when an impersonation session exists, so the shared shell stays inside its budget.
const ImpersonationBanner = defineAsyncComponent(() => import('./ImpersonationBanner.vue'))
import ElementPlusLocaleProvider from './ElementPlusLocaleProvider.vue'
import { useDesktopLayout } from '@/composables/useMediaQuery'
import { useI18n } from '@/i18n'
import { useAuthStore } from '@/stores/auth'
import { usePageOwner } from '@/composables/usePageSession'

const props = defineProps<{
  representativeRelayNavigation?: { has_groups: boolean }
}>()
const emit = defineEmits<{ recheckRepresentativeGroups: [currentActor: () => boolean] }>()
const mobileNavOpen = ref(false)

// A directly opened representative page can receive its options before the
// profile. Only the original actor can use this page's navigation facts.
const actorId = ref<number>()
let representativeActor: (() => boolean) | undefined
if (props.representativeRelayNavigation) {
  const auth = useAuthStore()
  const ownsPage = usePageOwner()
  watch(() => auth.user?.id, id => {
    if (id !== undefined && actorId.value === undefined && ownsPage()) actorId.value = id
  }, { immediate: true, flush: 'sync' })
  const currentActor = () => actorId.value !== undefined && auth.user?.id === actorId.value && ownsPage()
  representativeActor = currentActor
  watch(mobileNavOpen, open => {
    if (open && !auth.isAdmin && currentActor()) emit('recheckRepresentativeGroups', currentActor)
  })
}
const relayNavigation = computed(() => props.representativeRelayNavigation
  ? { ...props.representativeRelayNavigation, actorId: actorId.value }
  : undefined)

const desktopLayout = useDesktopLayout()
const { languageToggleLabel, t, toggleLocale } = useI18n()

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
        <slot :representative-actor="representativeActor" />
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

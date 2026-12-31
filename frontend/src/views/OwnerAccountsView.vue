<template>
  <section ref="accountContainer" class="space-y-4" data-testid="owner-accounts-view">
    <section
      v-if="auth.isAdmin && impersonationEnabled"
      data-testid="owner-impersonation"
      class="rounded-lg border border-amber-300 bg-amber-50 p-4"
    >
      <h2 class="text-sm font-semibold text-amber-900">{{ t('ownerAccounts.impersonationTitle') }}</h2>
      <p class="mt-1 text-xs text-amber-800">{{ t('ownerAccounts.impersonationHelp') }}</p>
      <div class="mt-3 flex flex-col gap-2 sm:flex-row">
        <ElInput
          v-model="impersonationEmail"
          data-testid="owner-impersonation-email"
          :placeholder="t('ownerAccounts.impersonationEmailPlaceholder')"
          class="sm:flex-1"
          @keyup.enter="submitImpersonation"
        />
        <ElButton
          type="warning"
          data-testid="owner-impersonation-submit"
          :loading="impersonationSubmitting" :disabled="updating"
          @click="submitImpersonation"
        >
          {{ impersonationSubmitting ? t('ownerAccounts.impersonationSubmitting') : t('ownerAccounts.impersonationSubmit') }}
        </ElButton>
      </div>
      <p v-if="impersonationError" class="mt-2 text-xs text-red-700">{{ impersonationError }}</p>
    </section>

    <div v-if="initialLoading" data-testid="owner-accounts-loading" class="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-500">
      {{ t('ownerAccounts.loading') }}
    </div>

    <ElAlert
      v-else-if="loadError"
      data-testid="owner-accounts-load-error"
      type="error"
      :closable="false"
      show-icon
      :title="t('ownerAccounts.loadFailed')"
    >
      <ElButton class="mt-3" size="small" @click="loadPage()">{{ t('ownerAccounts.retry') }}</ElButton>
    </ElAlert>

    <div
      v-else-if="accounts.length === 0"
      data-testid="owner-accounts-empty"
      class="rounded-lg border border-slate-200 bg-white p-8 text-center"
    >
      <p class="text-sm font-medium text-slate-900">{{ t('ownerAccounts.empty') }}</p>
      <p class="mt-1 text-sm text-slate-500">{{ t('ownerAccounts.emptyHint') }}</p>
      <p
        v-if="auth.isAdmin && impersonationEnabled"
        data-testid="owner-accounts-admin-empty-hint"
        class="mt-2 text-sm text-amber-700"
      >
        {{ t('ownerAccounts.adminEmptyHint') }}
      </p>
    </div>

    <template v-else>
      <ElAlert
        v-if="!mutationsEnabled"
        data-testid="owner-accounts-mutations-disabled"
        type="info"
        :closable="false"
        show-icon
        :title="t('ownerAccounts.mutationsDisabled')"
      />

      <div v-if="loading" data-testid="owner-accounts-progress" class="text-sm text-slate-500">
        {{ t('ownerAccounts.loading') }}
      </div>

      <section class="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex flex-wrap gap-2">
            <ElButton v-for="option in filters" :key="option.id" :data-testid="`owner-filter-${option.id}`"
              class="!m-0 !px-2" :type="filter === option.id ? 'primary' : 'default'" :plain="filter === option.id"
              :aria-pressed="filter === option.id" :disabled="updating" @click="filter = option.id">
              {{ option.label }} · {{ option.count }}
            </ElButton>
          </div>
          <div class="flex flex-wrap gap-2">
            <ElButton data-testid="owner-reload-list" :loading="loading" :disabled="loading || updating" @click="loadPage()">
              {{ t('ownerAccounts.list') }}
            </ElButton>
            <ElButton type="primary" class="!ml-0" data-testid="owner-update-page"
              :disabled="loading || updating || !eligibleCount" :loading="updating" @click="startUpdate(shownAccounts)">
              {{ t(filter === 'all' ? 'ownerAccounts.pageUpdate' : 'ownerAccounts.matchUpdate', { count: eligibleCount }) }}
            </ElButton>
          </div>
        </div>
        <p class="text-xs leading-5 text-slate-500">
          <span v-if="listReadAt">{{ t('ownerAccounts.listAt', { time: ownerAccountDateTime(listReadAt, locale) }) }} · </span>
          {{ t('ownerAccounts.listNote') }}
        </p>
        <div v-if="updateTotal" data-testid="owner-update-progress" class="space-y-2 border-t border-slate-100 pt-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div aria-live="polite" class="min-w-0 break-words text-sm font-medium text-slate-800">
              {{ results.length }} / {{ updateTotal }} ·
              <template v-if="updating">{{ stopping ? t('ownerAccounts.stopping') : currentName ? t('ownerAccounts.progress', { name: currentName }) : t('ownerAccounts.readback') }}</template>
              <template v-else>{{ stopped ? t('ownerAccounts.stopped') : t('ownerAccounts.complete') }}</template>
            </div>
            <ElButton v-if="updating && results.length + 1 < updateTotal" :disabled="stopping"
              data-testid="owner-stop" text @click="stopping = true">{{ t('ownerAccounts.stop') }}</ElButton>
            <ElButton v-if="results.length" data-testid="owner-toggle-results" link type="primary"
              :aria-expanded="resultsOpen" @click="resultsOpen = !resultsOpen">
              {{ resultsOpen ? t('ownerAccounts.hideResults') : t('ownerAccounts.batchDetails') }}
            </ElButton>
          </div>
          <ElProgress v-if="updating" :percentage="Math.floor(100 * results.length / updateTotal)" :show-text="false" />
          <div v-if="results.length" class="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
            <span v-for="item in counts" :key="item.outcome">{{ t(`ownerAccounts.${item.outcome}`) }} {{ item.count }}</span>
            <ElButton v-if="updatedHidden" link type="primary" @click="locateAccount(updatedHidden.id)">
              {{ t('ownerAccounts.showUpdated', { name: updatedHidden.name }) }}
            </ElButton>
          </div>
          <ul v-if="resultsOpen" class="max-h-72 divide-y divide-slate-100 overflow-y-auto">
            <li v-for="item in results" :key="item.id" :data-testid="`owner-update-result-${item.id}`"
              class="flex flex-wrap items-center gap-2 py-1 text-sm">
              <span class="min-w-0 flex-1 break-all">{{ item.name }}</span>
              <span :class="item.outcome === 'updated' ? 'text-slate-600' : 'text-amber-800'">
                {{ t(`ownerAccounts.${item.outcome}`) }}
              </span>
              <ElButton link type="primary" :disabled="!states.has(item.id)" @click="locateAccount(item.id)">{{ t('ownerAccounts.jump') }}</ElButton>
              <p v-if="item.outcome === 'review'" class="w-full text-xs text-amber-800">
                {{ t('ownerAccounts.reviewedUpdate') }}
              </p>
            </li>
          </ul>
        </div>
      </section>

      <div v-if="!shownAccounts.length" class="flex flex-wrap items-center gap-3 rounded-md border bg-white p-4 text-sm text-slate-600">
        {{ t('ownerAccounts.noMatch') }}
        <ElButton link type="primary" @click="filter = 'all'">{{ t('ownerAccounts.showAll') }}</ElButton>
      </div>
      <div v-else-if="!wide" data-testid="owner-accounts-cards" class="grid gap-4">
        <article
          v-for="account in shownAccounts"
          :data-account-id="account.id" tabindex="-1"
          :key="account.id"
          :data-testid="`owner-account-${account.id}`"
          class="space-y-4 rounded-lg border border-slate-200 bg-white p-4"
        >
          <header>
            <div class="flex flex-wrap items-start justify-between gap-2">
              <h2 class="text-base font-semibold text-slate-900">{{ account.name }}</h2>
              <span class="text-xs text-slate-500">{{ account.platform }} · {{ account.type }} · {{ account.status }}</span>
            </div>
            <p class="mt-1 break-words text-sm text-slate-500">{{ account.email }}</p>
            <p v-if="account.group_names.length" class="mt-1 text-xs text-slate-500">
              {{ t('ownerAccounts.groups') }}: {{ account.group_names.join(', ') }}
            </p>
          </header>

          <OwnerAccountActions
            :account="account"
            :quota="quotaFor(account)"
            :referral="referralFor(account)"
            :mutations-enabled="mutationsEnabled"
            :querying="sectionLoading[account.id]?.query === true"
            :locked="updating || loading" :status="statusFor(account)"
            :usage-observed="usageFor(account.id)?.observed_at"
            :unknown-reset="unknownFor(account, 'reset_credit')"
            :unknown-invite="unknownFor(account, 'send_invitation')"
            @query="startUpdate([account])"
            @reset="openResetDialog(account)"
            @invite="openInviteDialog(account)"
            @history="openHistory(account)"
          />

          <OwnerAccountOperationStatus
            :account-id="account.id"
            :operation="operations[account.id] ?? null"
            :interrupted="!!interruptedOperations[account.id]"
            :unknown-reset="unknownFor(account, 'reset_credit')"
            :unknown-invite="unknownFor(account, 'send_invitation')"
            @retry-poll="retryOperationPolling(account.id)"
            @history="historyForAccount(account.id)"
          />

          <OwnerAccountCurrentHealth
            :health="healthFor(account.id)"
            :loading="healthLoading"
            :error="healthErrors[account.id] ?? ''"
          />

          <OwnerAccountUsageSection
            :account="account"
            :usage="usageFor(account.id)"
            :loading="usageLoading || sectionLoading[account.id]?.usage === true"
            :error="usageErrors[account.id] ?? ''"
            :cooldown-until="cooldownActive(account.id) ? (cooldowns[account.id] ?? '') : ''"
            :now="now"
          />

          <section :data-testid="`owner-account-quota-${account.id}`" class="space-y-2 border-t border-slate-100 pt-3">
            <h3 class="text-sm font-semibold text-slate-900">{{ t('ownerAccounts.quota') }}</h3>
            <p
              v-if="sectionLoading[account.id]?.usage"
              :data-testid="`owner-account-quota-loading-${account.id}`"
              class="text-sm text-slate-500"
            >
              {{ baseT('usageDashboard.loading') }}
            </p>
            <ElAlert
              v-if="quotaErrors[account.id]"
              :data-testid="`owner-account-quota-error-${account.id}`"
              type="warning"
              :closable="false"
              show-icon
              :title="t('ownerAccounts.sectionUnavailable')"
            />
            <template v-if="quotaFor(account)">
              <dl class="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-2">
                <div class="flex justify-between gap-2">
                  <dt class="text-slate-500">{{ t('ownerAccounts.resetCredits') }}</dt>
                  <dd class="font-medium text-slate-900">
                    {{ quotaFor(account)!.reset_credits_unknown ? '—' : t('ownerAccounts.resetCreditsRemaining', { count: quotaFor(account)!.reset_credits_remaining }) }}
                  </dd>
                </div>
                <div class="flex justify-between gap-2">
                  <dt class="text-slate-500">{{ t('ownerAccounts.codexCredits') }}</dt>
                  <dd class="font-medium text-slate-900">{{ codexCreditsLabel(quotaFor(account)!) }}</dd>
                </div>
                <div class="flex justify-between gap-2 sm:col-span-2">
                  <dt class="text-slate-500">{{ t('ownerAccounts.autoResetOn') }}</dt>
                  <dd class="font-medium text-slate-900">
                    {{ quotaFor(account)!.auto_reset_credit ? t('ownerAccounts.autoResetOn') : t('ownerAccounts.autoResetOff') }}
                  </dd>
                </div>
              </dl>
              <div class="text-xs text-slate-500">
                <p v-for="(expiry, index) in quotaFor(account)!.reset_credit_expiries" :key="`${expiry}-${index}`">
                  {{ t('ownerAccounts.creditExpiry', { time: ownerAccountDateTime(expiry, locale) }) }}
                </p>
                <p v-if="quotaFor(account)!.reset_credit_expiries.length === 0">
                  {{ t('ownerAccounts.creditNoExpiry') }}
                </p>
              </div>
              <p class="text-xs text-slate-500">
                {{ quotaFor(account)!.observed_at
                  ? t('ownerAccounts.observedAt', { time: ownerAccountDateTime(quotaFor(account)!.observed_at, locale) })
                  : t('ownerAccounts.observedUnknown') }}
              </p>
            </template>
          </section>

          <section :data-testid="`owner-account-referral-${account.id}`" class="space-y-2 border-t border-slate-100 pt-3">
            <h3 class="text-sm font-semibold text-slate-900">{{ t('ownerAccounts.referral') }}</h3>
            <p
              v-if="sectionLoading[account.id]?.usage"
              :data-testid="`owner-account-referral-loading-${account.id}`"
              class="text-sm text-slate-500"
            >
              {{ baseT('usageDashboard.loading') }}
            </p>
            <ElAlert
              v-if="referralErrors[account.id]"
              :data-testid="`owner-account-referral-error-${account.id}`"
              type="warning"
              :closable="false"
              show-icon
              :title="t('ownerAccounts.sectionUnavailable')"
            />
            <template v-if="referralFor(account)">
              <p class="text-sm font-medium text-slate-900">
                {{ referralFor(account)!.eligible ? t('ownerAccounts.referralEligible') : t('ownerAccounts.referralIneligible') }}
              </p>
              <p v-if="referralFor(account)!.program_name" class="text-sm text-slate-600">
                {{ t('ownerAccounts.referralProgram', { program: referralFor(account)!.program_name! }) }}
              </p>
              <p class="text-sm text-slate-600">
                {{ t('ownerAccounts.invitesRemaining', { count: referralFor(account)!.remaining_invites }) }}
              </p>
              <p class="text-xs text-slate-500">
                {{ referralFor(account)!.observed_at
                  ? t('ownerAccounts.observedAt', { time: ownerAccountDateTime(referralFor(account)!.observed_at, locale) })
                  : t('ownerAccounts.observedUnknown') }}
              </p>
            </template>
          </section>

          <section class="space-y-2 border-t border-slate-100 pt-3">
            <ElButton
              :data-testid="`owner-account-health-toggle-${account.id}`"
              size="small"
              text
              @click="toggleHealth(account.id)"
            >
              {{ healthOpen[account.id] ? t('ownerAccounts.hideHealth') : t('ownerAccounts.showHealth') }}
            </ElButton>
            <OwnerAccountHealthFacts v-if="healthOpen[account.id]" :account="account" />
          </section>
        </article>
      </div>

      <ElTable
        v-else
        :data="shownAccounts"
        row-key="id"
        data-testid="owner-accounts-table"
        class="w-full"
      >
        <ElTableColumn type="expand">
          <template #default="{ row }">
            <div class="p-2">
              <OwnerAccountHealthFacts :account="accountRow(row)" />
            </div>
          </template>
        </ElTableColumn>
        <ElTableColumn :label="t('ownerAccounts.account')" min-width="158">
          <template #default="{ row }">
            <div :data-account-id="accountRow(row).id" tabindex="-1" class="min-w-0">
              <p class="font-medium text-slate-900">{{ accountRow(row).name }}</p>
              <p class="break-words text-xs text-slate-500">{{ accountRow(row).email }}</p>
              <p v-if="accountRow(row).group_names.length" class="text-xs text-slate-500">{{ accountRow(row).group_names.join(', ') }}</p>
            </div>
          </template>
        </ElTableColumn>
        <ElTableColumn :label="t('ownerAccounts.currentHealth')" min-width="173">
          <template #default="{ row }">
            <OwnerAccountCurrentHealth
              :health="healthFor(accountRow(row).id)"
              :loading="healthLoading"
              :error="healthErrors[accountRow(row).id] ?? ''"
            />
          </template>
        </ElTableColumn>
        <ElTableColumn :label="t('ownerAccounts.usage')" min-width="127">
          <template #default="{ row }">
            <div class="space-y-2 text-xs text-slate-500">
              <div v-for="period in (['five_hour', 'seven_day'] as const)" :key="period">
                <p>{{ t(period === 'five_hour' ? 'ownerAccounts.window5h' : 'ownerAccounts.window7d') }}</p>
                <p class="font-medium text-slate-900">{{ usageWindowLabel(accountRow(row).id, period) }}</p>
                <p>{{ usageWindowCountdown(accountRow(row).id, period) }}</p>
              </div>
            </div>
          </template>
        </ElTableColumn>
        <ElTableColumn :label="[t('ownerAccounts.resetCredits'), t('ownerAccounts.referral')].join(' / ')" min-width="163">
          <template #default="{ row }">
            <div class="text-sm">
              <p class="font-medium text-slate-900">{{ quotaFor(accountRow(row))?.reset_credits_unknown ? '—' : quotaFor(accountRow(row))?.reset_credits_remaining ?? '—' }}</p>
              <p class="text-xs text-slate-500">{{ t('ownerAccounts.codexCredits') }}: {{ quotaFor(accountRow(row)) ? codexCreditsLabel(quotaFor(accountRow(row))!) : '-' }}</p>
              <p
                v-for="(expiry, index) in quotaFor(accountRow(row))?.reset_credit_expiries ?? []"
                :key="`${expiry}-${index}`"
                class="text-xs text-slate-500"
              >
                {{ t('ownerAccounts.creditExpiry', { time: ownerAccountDateTime(expiry, locale) }) }}
              </p>
            </div>
            <div v-if="referralFor(accountRow(row))" class="mt-2 text-sm">
              <p class="font-medium text-slate-900">{{ referralFor(accountRow(row))?.eligible ? t('ownerAccounts.referralEligible') : t('ownerAccounts.referralIneligible') }}</p>
              <p class="text-xs text-slate-500">{{ t('ownerAccounts.invitesRemaining', { count: referralFor(accountRow(row))?.remaining_invites ?? 0 }) }}</p>
            </div>
            <p v-else class="mt-2 text-xs text-slate-500">{{ t('ownerAccounts.referral') }} · —</p>
          </template>
        </ElTableColumn>
        <ElTableColumn :label="t('ownerAccounts.actions')" min-width="276">
          <template #default="{ row }">
            <OwnerAccountActions
              :account="accountRow(row)"
              :quota="quotaFor(accountRow(row))"
              :referral="referralFor(accountRow(row))"
              :mutations-enabled="mutationsEnabled"
              :querying="sectionLoading[accountRow(row).id]?.query === true"
              :locked="updating || loading" :status="statusFor(accountRow(row))"
              :usage-observed="usageFor(accountRow(row).id)?.observed_at"
              :unknown-reset="unknownFor(accountRow(row), 'reset_credit')"
              :unknown-invite="unknownFor(accountRow(row), 'send_invitation')"
              @query="startUpdate([accountRow(row)])"
              @reset="openResetDialog(accountRow(row))"
              @invite="openInviteDialog(accountRow(row))"
              @history="openHistory(accountRow(row))"
            />
            <OwnerAccountOperationStatus
              class="mt-2"
              :account-id="accountRow(row).id"
              :operation="operations[accountRow(row).id] ?? null"
              :interrupted="!!interruptedOperations[accountRow(row).id]"
              :unknown-reset="unknownFor(accountRow(row), 'reset_credit')"
              :unknown-invite="unknownFor(accountRow(row), 'send_invitation')"
              @retry-poll="retryOperationPolling(accountRow(row).id)"
              @history="historyForAccount(accountRow(row).id)"
            />
          </template>
        </ElTableColumn>
      </ElTable>

      <footer class="flex flex-col flex-wrap items-center justify-between gap-3 lg:flex-row">
        <p class="text-sm text-slate-500" data-testid="owner-accounts-range">
          {{ t('ownerAccounts.pageRange', { start: rangeStart, end: rangeEnd, total }) }}
        </p>
        <ElPagination
          v-if="showPagination"
          data-testid="owner-accounts-pagination"
          :current-page="page"
          :page-size="pageSize"
          :page-sizes="FULL_PAGE_SIZES"
          :total="total"
          :disabled="loading || updating"
          background
          :pager-count="5"
          :layout="desktopPagination ? 'sizes, prev, pager, next' : 'prev, slot, next'"
          @current-change="changePage"
          @size-change="changePageSize"
        >
          <span v-if="!desktopPagination" class="px-2 text-sm text-slate-600">
            {{ baseT('pagination.pageOf', { page, pages: Math.ceil(total / pageSize) }) }}
          </span>
        </ElPagination>
      </footer>
    </template>

    <OwnerAccountHistoryDrawer
      v-if="historyTarget"
      :open="historyOpen"
      :account="historyTarget"
      :operations="historyOperations"
      :total="historyTotal"
      :page="historyPage"
      :loading="historyLoading"
      :error="historyError ? 'history-unavailable' : ''"
      @close="closeHistory"
      @page-change="loadHistoryPage"
    />

    <OwnerAccountInviteDialog
      v-if="inviteTarget"
      :open="inviteDialogOpen"
      :account="inviteTarget" :review-previous="knownUnknown[inviteTarget.id]?.invite"
      :referral="referralFor(inviteTarget)"
      :submitting="inviteSubmitting"
      :error="inviteDialogError"
      @close="closeInviteDialog"
      @confirm="submitInvite"
    />

    <OwnerAccountResetDialog
      v-if="resetTarget"
      :open="resetDialogOpen"
      :account="resetTarget" :review-previous="knownUnknown[resetTarget.id]?.reset"
      :usage="usageFor(resetTarget.id)"
      :quota="quotaFor(resetTarget)"
      :submitting="resetSubmitting"
      :refreshing="resetRefreshing"
      :cooldown-until="resetTarget && cooldownActive(resetTarget.id) ? (cooldowns[resetTarget.id] ?? '') : ''"
      :error="resetDialogError"
      @close="closeResetDialog"
      @confirm="submitReset"
      @refresh="refreshResetQuota"
    />
  </section>
</template>

<script setup lang="ts">
import { liveCredits } from '@/composables/useQuotaReadings'
import { useOwnerAccountUpdates, type AccountUpdateOutcome } from '@/composables/useOwnerAccountUpdates'
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { createFeatureTranslator } from '@/utils/featureI18n'
import {
  getOwnerAccountHealth,
  getOwnerAccountUsage,
  impersonateOwner,
  listOwnerAccounts,
  createOwnerAccountInvitation,
  createOwnerAccountReset,
  getOwnerAccountOperation,
  listOwnerAccountOperations,
  refreshOwnerAccountQuota,
  refreshOwnerAccountReferral,
  refreshOwnerAccountUsage,
} from '@/api/ownerAccounts'
import { useI18n } from '@/i18n'
import { ownerAccountsMessages } from '@/locales/ownerAccounts'
import { useAuthStore } from '@/stores/auth'
import { captureSessionOwner, replaceBrowserSession } from '@/auth/browserSession'
import { stashImpersonationReturn } from '@/auth/impersonation'
import { useMediaQuery, useWideContentLayout } from '@/composables/useMediaQuery'
import { FULL_PAGE_SIZES, fullPageSize, positivePage } from '@/utils/pagination'
import {
  ownerObservationStale,
  ownerAccountCountdown,
  ownerAccountDateTime,
  ownerAccountUtilization,
} from '@/utils/ownerAccounts'
import OwnerAccountUsageSection from '@/components/owner-accounts/OwnerAccountUsageSection.vue'
import OwnerAccountHealthFacts from '@/components/owner-accounts/OwnerAccountHealthFacts.vue'
import OwnerAccountCurrentHealth from '@/components/owner-accounts/OwnerAccountCurrentHealth.vue'
import OwnerAccountActions from '@/components/owner-accounts/OwnerAccountActions.vue'
import OwnerAccountOperationStatus from '@/components/owner-accounts/OwnerAccountOperationStatus.vue'
import OwnerAccountResetDialog from '@/components/owner-accounts/OwnerAccountResetDialog.vue'
import OwnerAccountInviteDialog from '@/components/owner-accounts/OwnerAccountInviteDialog.vue'
import OwnerAccountHistoryDrawer from '@/components/owner-accounts/OwnerAccountHistoryDrawer.vue'
import type {
  OwnerAccount,
  OwnerAccountHealthItem,
  OwnerAccountOperation,
  OwnerAccountQuota,
  OwnerAccountReferral,
  OwnerAccountUsage,
} from '@/types'

const { t: baseT, locale } = useI18n()
const t = createFeatureTranslator(locale, baseT, 'ownerAccounts', ownerAccountsMessages)
const route = useRoute()
const router = useRouter()
const wide = useWideContentLayout()
const desktopPagination = useMediaQuery('(min-width: 1024px)')
const auth = useAuthStore()

const accounts = ref<OwnerAccount[]>([])
const total = ref(0)
const mutationsEnabled = ref(false)
const impersonationEnabled = ref(false)
const impersonationEmail = ref('')
const impersonationSubmitting = ref(false)
const impersonationError = ref('')
const loading = ref(false)
const loadError = ref(false)
const usageLoading = ref(false)
const usageByAccount = ref<Record<number, OwnerAccountUsage>>({})
const usageErrors = reactive<Record<number, string>>({})
const healthByAccount = ref<Record<number, OwnerAccountHealthItem>>({})
const healthLoading = ref(false)
const healthErrors = reactive<Record<number, string>>({})
const quotaErrors = reactive<Record<number, string>>({})
const referralErrors = reactive<Record<number, string>>({})
const localQuota = reactive<Record<number, OwnerAccountQuota>>({})
const localReferral = reactive<Record<number, OwnerAccountReferral>>({})
const sectionLoading = reactive<Record<number, { usage: boolean; query: boolean }>>({})
const cooldowns = reactive<Record<number, string>>({})
const healthOpen = reactive<Record<number, boolean>>({})
type OperationView = {
  id: number
  action: 'refresh_quota' | 'refresh_referral' | 'reset_credit' | 'send_invitation'
  status: 'running' | 'succeeded' | 'failed' | 'unknown'
  windowsReset?: number
  sent?: boolean
  errorCode?: string
}
const operations = reactive<Record<number, OperationView>>({})
const interruptedOperations = reactive<Record<number, { operationID: number; action: 'reset_credit' | 'send_invitation' }>>({})
const unknownBlocks = reactive<Record<number, { reset?: boolean; invite?: boolean }>>({})
const resetTarget = ref<OwnerAccount | null>(null)
const resetDialogOpen = ref(false)
const resetSubmitting = ref(false)
const resetRefreshing = ref(false)
const resetDialogError = ref('')
const inviteTarget = ref<OwnerAccount | null>(null)
const inviteDialogOpen = ref(false)
const inviteSubmitting = ref(false)
const inviteDialogError = ref('')
const historyTarget = ref<OwnerAccount | null>(null)
const historyOpen = ref(false)
const historyOperations = ref<OwnerAccountOperation[]>([])
const historyTotal = ref(0)
const historyPage = ref(1)
const historyLoading = ref(false)
const historyError = ref(false)
let historyGeneration = 0
const pollTokens: Record<number, number> = {}
const pollTimers: Record<number, ReturnType<typeof setTimeout>> = {}
const now = ref(Date.now())
// Element Plus types table slot rows as `Record<PropertyKey, any>`, not the data
// item type. Narrow once at that single boundary instead of scattering casts
// through every cell.
function accountRow(row: Record<PropertyKey, any>): OwnerAccount {
  return row as OwnerAccount
}

const page = computed(() => positivePage(route.query.page))
const pageSize = computed(() => fullPageSize(route.query.page_size))
const initialLoading = computed(() => loading.value && accounts.value.length === 0)
const showPagination = computed(() => total.value > pageSize.value)
const rangeStart = computed(() => (accounts.value.length === 0 ? 0 : (page.value - 1) * pageSize.value + 1))
const rangeEnd = computed(() => (accounts.value.length === 0 ? 0 : rangeStart.value + accounts.value.length - 1))
let requestGeneration = 0
let disposed = false
let clock: ReturnType<typeof setInterval> | undefined


function usageFor(accountID: number) {
  return usageByAccount.value[accountID] ?? null
}

function healthFor(accountID: number) {
  return healthByAccount.value[accountID] ?? null
}


function latestObservation<T extends { observed_at?: string | null }>(listed: T | null | undefined, queried: T | undefined) {
  if (!queried) return listed
  if (!listed?.observed_at) return queried
  const local = Date.parse(queried.observed_at ?? '')
  return Number.isFinite(local) && !(Date.parse(listed.observed_at) > local) ? queried : listed
}

function quotaFor(account: OwnerAccount) {
  const quota = latestObservation(account.quota, localQuota[account.id])
  if (!quota) return null
  const live = liveCredits(quota.reset_credits_remaining, quota.reset_credit_expiries, now.value)
  return {
    ...quota,
    reset_credits_remaining: live?.available ?? 0,
    reset_credit_expiries: live?.expires_at ?? [],
    reset_credits_unknown: !live || (quota.reset_credits_unknown && !live.available),
  }
}

function referralFor(account: OwnerAccount) {
  return latestObservation(account.referral, localReferral[account.id]) ?? null
}

function serverUnknownFor(account: OwnerAccount, action: 'reset_credit' | 'send_invitation') {
  return (account.blocked_actions ?? []).some((item) => item.action === action && item.reason === 'unknown')
}

function unknownFor(account: OwnerAccount, action: 'reset_credit' | 'send_invitation') {
  const local = action === 'reset_credit' ? unknownBlocks[account.id]?.reset : unknownBlocks[account.id]?.invite
  return !!local || serverUnknownFor(account, action)
}

function codexCreditsLabel(quota: OwnerAccountQuota) {
  if (quota.codex_credits_unlimited) return t('ownerAccounts.codexUnlimited')
  if (quota.codex_credits_balance == null) return t('ownerAccounts.codexNoCredits')
  if (quota.codex_credits_balance <= 0) return t('ownerAccounts.codexNoCredits')
  return String(quota.codex_credits_balance)
}

function cooldownActive(accountID: number) {
  const value = cooldowns[accountID]
  if (!value) return false
  const time = new Date(value).getTime()
  return !Number.isNaN(time) && time > now.value
}

function usageWindowLabel(accountID: number, window: 'five_hour' | 'seven_day') {
  const usage = usageByAccount.value[accountID]
  return usage ? ownerAccountUtilization(usage[window].utilization_percent) : usageLoading.value ? '…' : '-'
}

function usageWindowCountdown(accountID: number, window: 'five_hour' | 'seven_day') {
  const usage = usageByAccount.value[accountID]
  const resetsAt = usage?.[window].resets_at
  if (!resetsAt) return ''
  return ownerAccountCountdown(resetsAt, now.value, t)
}

function toggleHealth(accountID: number) {
  healthOpen[accountID] = !healthOpen[accountID]
}

function clearAccountState() {
  usageByAccount.value = {}
  healthByAccount.value = {}
  for (const key of Object.keys(usageErrors)) delete usageErrors[Number(key)]
  for (const key of Object.keys(healthErrors)) delete healthErrors[Number(key)]
  for (const key of Object.keys(quotaErrors)) delete quotaErrors[Number(key)]
  for (const key of Object.keys(referralErrors)) delete referralErrors[Number(key)]
  for (const key of Object.keys(localQuota)) delete localQuota[Number(key)]
  for (const key of Object.keys(localReferral)) delete localReferral[Number(key)]
}

async function loadUsage(accountIDs: number[], generation: number) {
  if (accountIDs.length === 0) return
  usageLoading.value = true
  try {
    const response = await getOwnerAccountUsage({ account_ids: accountIDs })
    if (generation !== requestGeneration) return
    const data = response.data.data
    for (const item of data?.items ?? []) usageByAccount.value[item.account_id] = item.usage
    for (const item of data?.errors ?? []) usageErrors[item.account_id] = item.code
  } catch {
    if (generation !== requestGeneration) return
    for (const accountID of accountIDs) usageErrors[accountID] = 'usage-unavailable'
  } finally {
    if (generation === requestGeneration) usageLoading.value = false
  }
}

async function loadHealth(accountIDs: number[], generation: number) {
  if (accountIDs.length === 0) return
  healthLoading.value = true
  try {
    const response = await getOwnerAccountHealth({ account_ids: accountIDs })
    if (generation !== requestGeneration) return
    const data = response.data.data
    for (const item of data?.items ?? []) healthByAccount.value[item.account_id] = item
    for (const item of data?.errors ?? []) healthErrors[item.account_id] = item.code
  } catch {
    if (generation !== requestGeneration) return
    for (const accountID of accountIDs) healthErrors[accountID] = 'health-unavailable'
  } finally {
    if (generation === requestGeneration) healthLoading.value = false
  }
}

async function loadPage(afterUpdate = false) {
  const generation = ++requestGeneration
  loading.value = true
  loadError.value = false
  try {
    const response = await listOwnerAccounts({ page: page.value, page_size: pageSize.value })
    if (generation !== requestGeneration) return
    const data = response.data.data
    const previousIDs = new Set(afterUpdate ? accounts.value.map(account => account.id) : [])
    if (!afterUpdate) clearAccountState()
    accounts.value = data?.items ?? []
    total.value = data?.total ?? 0
    mutationsEnabled.value = data?.mutations_enabled === true
    impersonationEnabled.value = data?.impersonation_enabled === true
    listReadAt.value = new Date().toISOString()
    for (const account of accounts.value) {
      // History is independent of the current server block. Receiving a
      // newer observation never proves that an earlier operation succeeded.
      const history = knownUnknown[account.id] ?? {}
      if (serverUnknownFor(account, 'reset_credit')) history.reset = true
      if (serverUnknownFor(account, 'send_invitation')) history.invite = true
      if (history.reset || history.invite) knownUnknown[account.id] = history
      const serverCooldown = account.refresh_cooldown_until ?? ''
      if (!cooldownActive(account.id) || Date.parse(serverCooldown) > Date.parse(cooldowns[account.id])) {
        cooldowns[account.id] = serverCooldown
      }
      if (!serverUnknownFor(account, 'reset_credit')) unknownBlocks[account.id] = { ...unknownBlocks[account.id], reset: false }
      if (!serverUnknownFor(account, 'send_invitation')) unknownBlocks[account.id] = { ...unknownBlocks[account.id], invite: false }
    }
    const accountIDs = accounts.value.map((account) => account.id)
    await loadUsage(accountIDs.filter(id => !previousIDs.has(id)), generation)
    if (generation !== requestGeneration) return
    void loadHealth(accountIDs, generation)
  } catch {
    if (generation !== requestGeneration) return
    accounts.value = []
    total.value = 0
    loadError.value = true
  } finally {
    if (generation === requestGeneration) loading.value = false
  }
}

function impersonationErrorText(code: string) {
  switch (code) {
    case 'owner-impersonation-disabled':
      return t('ownerAccounts.impersonationDisabled')
    case 'owner-not-found':
      return t('ownerAccounts.impersonationNotFound')
    case 'owner-impersonation-admin-forbidden':
      return t('ownerAccounts.impersonationAdminTarget')
    case 'owner-inactive':
      return t('ownerAccounts.impersonationInactive')
    default:
      return t('ownerAccounts.impersonationFailed')
  }
}

async function submitImpersonation() {
  const email = impersonationEmail.value.trim()
  if (!email || impersonationSubmitting.value || updating.value) return
  impersonationSubmitting.value = true
  impersonationError.value = ''
  try {
    const response = await impersonateOwner({ email })
    const data = response.data.data
    if (!data?.token) throw new Error('missing token')
    if (!stashImpersonationReturn(data.user.email || data.user.username)) {
      throw new Error('cannot restore the current session')
    }
    replaceBrowserSession({ accessToken: data.token, refreshToken: data.refresh_token ?? null })
    window.location.assign('/usage/accounts')
  } catch (error) {
    impersonationError.value = impersonationErrorText(errorCode(error))
  } finally {
    impersonationSubmitting.value = false
  }
}

function errorCode(error: unknown): string {
  const response = (error as {
    response?: {
      data?: {
        details?: { error_code?: string }
        data?: { error_code?: string }
        message?: string
      }
    }
  })?.response
  return response?.data?.details?.error_code
    ?? response?.data?.data?.error_code
    ?? response?.data?.message
    ?? ''
}

function cooldownFromError(error: unknown): string {
  const response = (error as {
    response?: {
      data?: {
        details?: { retry_after_seconds?: number; cooldown_until?: string }
        data?: { cooldown_until?: string }
      }
    }
  })?.response
  const explicit = response?.data?.data?.cooldown_until ?? response?.data?.details?.cooldown_until
  if (explicit) return explicit
  const retryAfter = response?.data?.details?.retry_after_seconds
  const seconds = typeof retryAfter === 'number' && retryAfter > 0 ? retryAfter : 30
  return new Date(Date.now() + seconds * 1000).toISOString()
}

const listReadAt = ref('')
const filter = ref<'all' | 'review' | 'update'>('all')
const knownUnknown = reactive<Record<number, { reset?: boolean; invite?: boolean }>>({})
const accountContainer = ref<HTMLElement | null>(null)

function rowState(account: OwnerAccount) {
  const id = account.id
  const quota = quotaFor(account)
  const referral = referralFor(account)
  const oldQuota = ownerObservationStale('quota', quota?.observed_at, now.value)
  const oldReferral = ownerObservationStale('referral', referral?.observed_at, now.value)
  const reviewReset = !!knownUnknown[id]?.reset || unknownFor(account, 'reset_credit')
  const reviewInvite = !!knownUnknown[id]?.invite || unknownFor(account, 'send_invitation')
  const review = reviewReset || reviewInvite
  const failed = { usage: !!usageErrors[id], quota: !!quotaErrors[id], referral: !!referralErrors[id] }
  const missing = !quota?.observed_at || !referral?.observed_at || !!quota.reset_credits_unknown
    || (!usageLoading.value && !usageFor(id)?.observed_at)
  const needsUpdate = !review && (missing || oldQuota || oldReferral || failed.usage || failed.quota || failed.referral)
  const wait = cooldownActive(id) ? Math.ceil((Date.parse(cooldowns[id]) - now.value) / 1000) : 0
  const interrupted = !!interruptedOperations[id]
  const running = operations[id]?.status === 'running' && !interrupted
  return { review, reviewReset, reviewInvite, needsUpdate, oldQuota, oldReferral, failed, wait, running, interrupted }
}

const states = computed(() => new Map(accounts.value.map(account => [account.id, rowState(account)])))
function statusFor(account: OwnerAccount) {
  return states.value.get(account.id) ?? rowState(account)
}
const filters = computed(() => [
  { id: 'all', label: t('ownerAccounts.allHere'), count: accounts.value.length },
  { id: 'review', label: t('ownerAccounts.review'), count: accounts.value.filter(account => statusFor(account).review).length },
  { id: 'update', label: t('ownerAccounts.outdated'), count: accounts.value.filter(account => statusFor(account).needsUpdate).length },
] as const)
const shownAccounts = computed(() => accounts.value.filter(account => {
  if (filter.value === 'all') return true
  return filter.value === 'review' ? statusFor(account).review : statusFor(account).needsUpdate
}))

function skipUpdate(account: OwnerAccount) {
  if (cooldownActive(account.id)) return 'skippedCooldown' as const
  const state = statusFor(account)
  if (state.running || state.interrupted || sectionLoading[account.id]?.query
    || (resetRefreshing.value && resetTarget.value?.id === account.id)) return 'skippedBusy' as const
}
const eligibleCount = computed(() => shownAccounts.value.filter(account => !skipUpdate(account)).length)
const {
  active: updating, currentName, counts, results, total: updateTotal, expanded: resultsOpen,
  stopping, stopped, run: updateAccounts, clear: clearUpdates,
} = useOwnerAccountUpdates({
  skip: skipUpdate,
  query: queryAccount,
  readBack: () => loadPage(true),
})

const updatedHidden = computed(() => {
  const result = results.value[0]
  return result && results.value.length === 1 && states.value.has(result.id)
    && !shownAccounts.value.some(account => account.id === result.id) ? result : null
})

function startUpdate(rows: OwnerAccount[]) {
  if (updating.value || loading.value || resetSubmitting.value || inviteSubmitting.value || !rows.some(row => !skipUpdate(row))) return
  void updateAccounts(rows)
}

async function locateAccount(id: number) {
  filter.value = 'all'
  await nextTick()
  const element = accountContainer.value?.querySelector<HTMLElement>(`[data-account-id="${id}"]`)
  element?.focus({ preventScroll: true })
  element?.scrollIntoView?.({ block: 'center' })
}

function applyQueryFailure(id: number, error: unknown, errors: Record<number, string>) {
  const code = errorCode(error)
  if (code === 'refresh-cooldown') {
    cooldowns[id] = cooldownFromError(error)
  } else {
    errors[id] = code || 'section-unavailable'
  }
}

async function queryAccount(account: OwnerAccount, current: () => boolean): Promise<AccountUpdateOutcome> {
  const id = account.id
  sectionLoading[id] = { usage: true, query: true }
  delete usageErrors[id]
  delete quotaErrors[id]
  delete referralErrors[id]
  try {
    const [usage, quota, referral] = await Promise.allSettled([
      refreshOwnerAccountUsage(id), refreshOwnerAccountQuota(id), refreshOwnerAccountReferral(id),
    ])
    if (!current()) return 'notUpdated'
    let completed = 0
    const usageData = usage.status === 'fulfilled' ? usage.value.data.data : null
    if (usageData?.account_id === id && usageData.usage) {
      usageByAccount.value[id] = usageData.usage
      completed++
    } else {
      applyQueryFailure(id, usage.status === 'rejected' ? usage.reason : null, usageErrors)
    }
    const quotaData = quota.status === 'fulfilled' ? quota.value.data.data : null
    if (quotaData?.account_id === id && quotaData.quota) {
      localQuota[id] = quotaData.quota
      completed++
    } else {
      applyQueryFailure(id, quota.status === 'rejected' ? quota.reason : null, quotaErrors)
    }
    const referralData = referral.status === 'fulfilled' ? referral.value.data.data : null
    if (referralData?.account_id === id && referralData.referral) {
      localReferral[id] = referralData.referral
      completed++
    } else {
      applyQueryFailure(id, referral.status === 'rejected' ? referral.reason : null, referralErrors)
    }
    if ([usage, quota, referral].some(result => result.status === 'rejected'
      && [401, 403].includes(result.reason?.response?.status))) stopping.value = true
    if (completed === 3) {
      const state = rowState(account)
      if (state.review) return 'review'
      return state.needsUpdate ? 'partial' : 'updated'
    }
    return completed ? 'partial' : 'notUpdated'
  } finally {
    if (current()) delete sectionLoading[id]
  }
}

function updateQuery(next: { page?: number; page_size?: number }) {
  const query: Record<string, string> = {}
  const nextPage = next.page ?? page.value
  const nextPageSize = next.page_size ?? pageSize.value
  if (nextPage > 1) query.page = String(nextPage)
  if (nextPageSize !== 20) query.page_size = String(nextPageSize)
  void router.replace({ query })
}

function changePage(nextPage: number) {
  if (nextPage === page.value) return
  updateQuery({ page: nextPage })
}

function changePageSize(nextPageSize: number) {
  if (nextPageSize === pageSize.value) return
  updateQuery({ page: 1, page_size: nextPageSize })
}

// A confirmation and its pending callbacks belong to one opening, even
// when history returns to the same page and the same account ID.
let dialogVersion = 0
let sameSession = captureSessionOwner()

function closeActions() {
  closeResetDialog()
  closeInviteDialog()
}

function currentTarget(target: OwnerAccount) {
  return !disposed && sameSession() && mutationsEnabled.value &&
    shownAccounts.value.some(row => row.id === target.id && row.email === target.email && row.name === target.name)
}

watch([page, pageSize, filter, () => auth.user?.id, () => auth.user?.role], closeActions, { flush: 'sync' })
watch([shownAccounts, mutationsEnabled], () => {
  if (resetTarget.value && (!currentTarget(resetTarget.value) || unknownFor(resetTarget.value, 'reset_credit'))) closeResetDialog()
  if (inviteTarget.value && (!currentTarget(inviteTarget.value) || unknownFor(inviteTarget.value, 'send_invitation'))) closeInviteDialog()
})

function openResetDialog(account: OwnerAccount) {
  closeActions()
  sameSession = captureSessionOwner()
  if (loading.value || !currentTarget(account)) return
  resetTarget.value = account
  resetDialogError.value = ''
  resetDialogOpen.value = true
}

function closeResetDialog() {
  dialogVersion++
  resetTarget.value = null
  resetRefreshing.value = false
  resetDialogOpen.value = false
  resetSubmitting.value = false
}

// The dialog asks for this when its observation is missing or older than the
// server's 15-minute gate. It reuses the same quota refresh and the same
// 30-second cooldown as the row-level query, so opening the dialog never
// bypasses a cooldown that the operator already spent.
async function refreshResetQuota() {
  const target = resetTarget.value
  if (!target || !currentTarget(target) || resetRefreshing.value || cooldownActive(target.id)) return
  const version = dialogVersion
  resetRefreshing.value = true
  resetDialogError.value = ''
  try {
    const response = await refreshOwnerAccountQuota(target.id)
    if (version !== dialogVersion || !currentTarget(target)) return
    const quota = response.data.data?.quota
    if (quota) localQuota[target.id] = quota
  } catch (error) {
    if (version !== dialogVersion || !currentTarget(target)) return
    if (errorCode(error) === 'refresh-cooldown') {
      cooldowns[target.id] = cooldownFromError(error)
    } else {
      resetDialogError.value = operationErrorMessage(error)
    }
  } finally {
    if (version === dialogVersion) resetRefreshing.value = false
  }
}

function openInviteDialog(account: OwnerAccount) {
  closeActions()
  sameSession = captureSessionOwner()
  if (loading.value || !currentTarget(account)) return
  inviteTarget.value = account
  inviteDialogError.value = ''
  inviteDialogOpen.value = true
}

function closeInviteDialog() {
  dialogVersion++
  inviteTarget.value = null
  inviteDialogOpen.value = false
  inviteSubmitting.value = false
}

async function submitInvite(payload: { email: string; program_id: string | null; consent: boolean }) {
  const target = inviteTarget.value
  if (!target || !currentTarget(target) || inviteSubmitting.value) return
  const version = dialogVersion
  inviteSubmitting.value = true
  inviteDialogError.value = ''
  try {
    const response = await createOwnerAccountInvitation(target.id, payload)
    if (version !== dialogVersion || !currentTarget(target)) return
    const operationID = response.data.data?.operation_id
    if (!operationID) throw new Error('missing operation id')
    closeInviteDialog()
    operations[target.id] = { id: operationID, action: 'send_invitation', status: 'running' }
    startOperationPolling(target.id, operationID, 'send_invitation')
  } catch (error) {
    if (version === dialogVersion && currentTarget(target)) inviteDialogError.value = operationErrorMessage(error)
  } finally {
    if (version === dialogVersion) inviteSubmitting.value = false
  }
}

function openHistory(account: OwnerAccount) {
  historyTarget.value = account
  historyOpen.value = true
  historyOperations.value = []
  historyTotal.value = 0
  historyError.value = false
  void loadHistoryPage(1)
}

function closeHistory() {
  historyOpen.value = false
  historyTarget.value = null
  historyGeneration++
}

async function loadHistoryPage(nextPage: number) {
  const target = historyTarget.value
  if (!target) return
  const generation = ++historyGeneration
  historyPage.value = nextPage
  historyLoading.value = true
  historyError.value = false
  try {
    const response = await listOwnerAccountOperations(target.id, { page: nextPage, page_size: 20 })
    if (generation !== historyGeneration) return
    const data = response.data.data
    historyOperations.value = data?.items ?? []
    historyTotal.value = data?.total ?? 0
  } catch {
    if (generation !== historyGeneration) return
    historyOperations.value = []
    historyTotal.value = 0
    historyError.value = true
  } finally {
    if (generation === historyGeneration) historyLoading.value = false
  }
}

function markUnknown(accountID: number, action: 'reset_credit' | 'send_invitation', operationID: number) {
  operations[accountID] = { id: operationID, action, status: 'unknown' }
  knownUnknown[accountID] = { ...knownUnknown[accountID], [action === 'reset_credit' ? 'reset' : 'invite']: true }
  unknownBlocks[accountID] = {
    ...unknownBlocks[accountID],
    ...(action === 'reset_credit' ? { reset: true } : { invite: true }),
  }
}

function applyOperationResult(
  accountID: number,
  action: 'reset_credit' | 'send_invitation',
  operation: {
    id: number
    status: 'running' | 'succeeded' | 'failed' | 'unknown'
    result?: { windows_reset?: number; sent?: boolean } | null
    error_code?: string | null
  },
) {
  delete interruptedOperations[accountID]
  if (operation.status === 'unknown') {
    markUnknown(accountID, action, operation.id)
    return
  }
  operations[accountID] = {
    id: operation.id,
    action,
    status: operation.status,
    windowsReset: operation.result?.windows_reset,
    sent: operation.result?.sent,
    errorCode: operation.error_code ?? undefined,
  }
  if (!updating.value && (operation.status === 'succeeded' || operation.status === 'failed')) {
    void loadPage()
  }
}

// A poll that times out or fails is not a server-unknown outcome: the operation
// may still be running, so the console shows a non-blocking interrupted state and
// lets the owner retry polling or inspect the history instead of blocking a spend.
function markPollInterrupted(
  accountID: number,
  operationID: number,
  action: 'reset_credit' | 'send_invitation',
) {
  operations[accountID] = { id: operationID, action, status: 'running' }
  interruptedOperations[accountID] = { operationID, action }
}

function startOperationPolling(
  accountID: number,
  operationID: number,
  action: 'reset_credit' | 'send_invitation',
) {
  if (disposed) return
  const token = (pollTokens[accountID] ?? 0) + 1
  pollTokens[accountID] = token
  delete interruptedOperations[accountID]
  const startedAt = Date.now()
  const tick = async () => {
    if (pollTokens[accountID] !== token) return
    if (Date.now() - startedAt >= 90000) {
      markPollInterrupted(accountID, operationID, action)
      return
    }
    try {
      const response = await getOwnerAccountOperation(operationID)
      if (pollTokens[accountID] !== token) return
      const operation = response.data.data
      if (!operation) {
        markPollInterrupted(accountID, operationID, action)
        return
      }
      if (operation.status === 'running') {
        pollTimers[accountID] = setTimeout(tick, 2000)
        return
      }
      applyOperationResult(accountID, action, operation)
    } catch {
      if (pollTokens[accountID] !== token) return
      markPollInterrupted(accountID, operationID, action)
    }
  }
  pollTimers[accountID] = setTimeout(tick, 2000)
}

function retryOperationPolling(accountID: number) {
  const interrupted = interruptedOperations[accountID]
  const operation = operations[accountID]
  const operationID = interrupted?.operationID ?? operation?.id
  const action = interrupted?.action ?? operation?.action
  if (!operationID || !action) return
  startOperationPolling(accountID, operationID, action)
}

function historyForAccount(accountID: number) {
  const account = accounts.value.find((item) => item.id === accountID)
  if (account) openHistory(account)
}

async function submitReset() {
  const target = resetTarget.value
  if (!target || !currentTarget(target) || resetSubmitting.value || resetRefreshing.value) return
  const version = dialogVersion
  resetSubmitting.value = true
  resetDialogError.value = ''
  try {
    const response = await createOwnerAccountReset(target.id, { confirm: true })
    if (version !== dialogVersion || !currentTarget(target)) return
    const operationID = response.data.data?.operation_id
    if (!operationID) throw new Error('missing operation id')
    closeResetDialog()
    operations[target.id] = { id: operationID, action: 'reset_credit', status: 'running' }
    startOperationPolling(target.id, operationID, 'reset_credit')
  } catch (error) {
    if (version === dialogVersion && currentTarget(target)) resetDialogError.value = operationErrorMessage(error)
  } finally {
    if (version === dialogVersion) resetSubmitting.value = false
  }
}

function operationErrorMessage(error: unknown) {
  const code = errorCode(error)
  const mapping: Record<string, Parameters<typeof t>[0]> = {
    'refresh-cooldown': 'ownerAccounts.errorRefreshCooldown',
    'reset-freshness-required': 'ownerAccounts.errorFreshness',
    'invite-freshness-required': 'ownerAccounts.errorInviteFreshness',
    'compliance-ack-required': 'ownerAccounts.errorComplianceAck',
    'credits-expired': 'ownerAccounts.errorCreditsExpired',
    'actions-disabled': 'ownerAccounts.errorActionsDisabled',
    'consent-required': 'ownerAccounts.errorConsentRequired',
    'invalid-email': 'ownerAccounts.errorInvalidEmail',
    'program-changed': 'ownerAccounts.errorProgramChanged',
    'referral-unavailable': 'ownerAccounts.errorReferralUnavailable',
    'mutation-in-flight': 'ownerAccounts.errorMutationInFlight',
    busy: 'ownerAccounts.errorBusy',
    'mutation-rate-limited': 'ownerAccounts.errorRateLimited',
    'upstream-unavailable': 'ownerAccounts.errorUpstream',
    'capability-unsupported': 'ownerAccounts.errorCapability',
  }
  return mapping[code] ? t(mapping[code]) : t('ownerAccounts.errorGeneric')
}

watch(
  [page, pageSize],
  () => {
    clearUpdates()
    filter.value = 'all'
    for (const id of Object.keys(sectionLoading)) delete sectionLoading[Number(id)]
    void loadPage()
  },
)

onMounted(() => {
  clock = setInterval(() => { now.value = Date.now() }, 1000)
  void loadPage()
})

onBeforeUnmount(() => {
  disposed = true
  historyGeneration++
  for (const id of Object.keys(pollTokens)) delete pollTokens[Number(id)]
  if (clock) clearInterval(clock)
  for (const timer of Object.values(pollTimers)) clearTimeout(timer)
  requestGeneration++
})
</script>

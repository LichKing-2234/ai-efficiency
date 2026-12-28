import { captureSessionOwner } from '@/auth/browserSession'
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import {
	executeRelayMappingRenewal,
	previewRelayMappingRenewal,
	type RelayPlanningMapping,
	type RelayPlanningMappingRenewalExecution,
	type RelayPlanningMappingRenewalMember,
	type RelayPlanningMappingRenewalPreview,
	type RelayPlanningMappingRenewalReviewedMember,
} from '@/api/relayPlanning'
import type { t as translate } from '@/i18n'

export function canRenewMember(member: RelayPlanningMappingRenewalMember) {
	return !member.blocked_reason && (
		(member.status === 'active' && member.planned_action === 'extend')
		|| (member.status === 'expired' && member.planned_action === 'renew')
	)
}

function matchesReceipt(results: RelayPlanningMappingRenewalExecution['members'], requested: RelayPlanningMappingRenewalReviewedMember[]) {
	if (!Array.isArray(results) || results.length !== requested.length) return false
	const pending = new Map(requested.map(item => [item.user_id, item]))
	for (const item of results) {
		const reviewed = pending.get(item.user_id)
		if (!reviewed || reviewed.target_group_id !== item.target_group_id) return false
		if (reviewed.relay_user_id && item.relay_user_id && reviewed.relay_user_id !== item.relay_user_id) return false
		if (reviewed.subscription_id && item.subscription_id && reviewed.subscription_id !== item.subscription_id) return false
		if (item.status === 'skipped') {
			if (item.action !== 'skip') return false
		} else if (!['succeeded', 'failed'].includes(item.status) || item.action !== reviewed.planned_action) return false
		pending.delete(item.user_id)
	}
	return pending.size === 0
}

function hasRenewalIdentity(member: { relay_user_id: number; subscription_id?: number }) {
	return Number.isSafeInteger(member.relay_user_id) && member.relay_user_id > 0
		&& Number.isSafeInteger(member.subscription_id) && (member.subscription_id ?? 0) > 0
}

interface RenewalContext {
	t: typeof translate
	mapping: (id: number) => RelayPlanningMapping | undefined
	locked: (mapping: RelayPlanningMapping) => boolean
	selectedID: () => number | null | undefined
	requestErrorMessage: (error: unknown, fallback: string) => string
}

// Each drawer owns a single reviewed operation. Replacing a term can cancel
// reads, but cannot cancel or silently repeat a submitted write.
export function useRelayMappingRenewal({ t, mapping, locked, selectedID, requestErrorMessage }: RenewalContext) {
	const renewalMappingID = ref<number | null>(null)
	const renewalMapping = computed(() => renewalMappingID.value === null ? undefined : mapping(renewalMappingID.value))
	const renewalDepartment = computed(() => renewalMapping.value?.department_name || renewalMapping.value?.department_id || '')
	const renewalDialogOpen = computed(() => renewalMappingID.value !== null)
	const renewalDays = ref(365)
	const renewalPreview = shallowRef<RelayPlanningMappingRenewalPreview | null>(null)
	const selectedRenewalUserIDs = shallowRef(new Set<number>())
	const renewalExecuting = ref(false)
	const renewalExecution = shallowRef<RelayPlanningMappingRenewalExecution | null>(null)
	const renewalOperationKey = ref('')
	const renewalReviewNotice = ref('')
	const renewalUnconfirmed = ref(false)
	const renewalPreviewError = ref('')
	const pending = shallowRef<{ days: number; controller: AbortController }>()
	const renewalPreviewLoading = computed(() => !!pending.value)
	const renewalLoadingID = computed(() => renewalPreviewLoading.value ? renewalMappingID.value : null)
	// A fresh fingerprint alone cannot prove that the new subscription is
	// the one we tried to renew. Keep the original receipt across readbacks.
	const renewalRetries = computed(() => {
		const eligible: RelayPlanningMappingRenewalExecution['members'] = []
		const blocked: string[] = []
		const result = renewalExecution.value
		const current = new Map(result?.preview?.members.map(member => [member.user_id, member]))
		for (const failed of result?.members ?? []) {
			if (failed.status !== 'failed') continue
			const fresh = current.get(failed.user_id)
			// Without a preview the button can only request a fresh read.
			if (!renewalMapping.value?.shared_member_ids?.includes(failed.user_id) && hasRenewalIdentity(failed) && (!result?.preview || (fresh && canRenewMember(fresh)
				&& fresh.expected_target_group_id === failed.target_group_id
				&& fresh.relay_user_id === failed.relay_user_id && fresh.subscription_id === failed.subscription_id))) {
				eligible.push(failed)
			} else {
				blocked.push(t('relayPlanning.userNumber', { id: failed.user_id }))
			}
		}
		return { eligible, blocked }
	})
	const failedRenewalMembers = computed(() => renewalRetries.value.eligible)
	const renewalRetryNotice = computed(() => renewalRetries.value.blocked.length
		? t('relayPlanning.renewalRetryBlocked', { members: renewalRetries.value.blocked.join(', ') }) : '')
	const renewalSelectionBlocked = computed(() => !renewalExecution.value && !!renewalMapping.value?.shared_member_ids?.some(id => selectedRenewalUserIDs.value.has(id)))
	const canConfirmRenewal = computed(() => !renewalSelectionBlocked.value && !renewalExecuting.value && !renewalExecution.value && !renewalUnconfirmed.value
		&& !pending.value && !!renewalPreview.value && renewalDays.value === renewalPreview.value.renewal_days
		&& selectedRenewalUserIDs.value.size > 0 && !!renewalMapping.value && !locked(renewalMapping.value))
	let selectAll = true
	let disposed = false
	const ownsSession = captureSessionOwner()

	function cancelRead() {
		pending.value?.controller.abort()
		pending.value = undefined
	}

	onBeforeUnmount(() => {
		disposed = true
		cancelRead()
	})

	function closeRenewalOperation() {
		if (renewalExecuting.value) return
		cancelRead()
		renewalMappingID.value = null
		renewalPreview.value = null
		renewalExecution.value = null
		renewalUnconfirmed.value = false
		renewalOperationKey.value = ''
		renewalReviewNotice.value = ''
		renewalPreviewError.value = ''
		selectedRenewalUserIDs.value = new Set()
	}

	watch([selectedID, renewalMapping], ([selected, current]) => {
		if (renewalDialogOpen.value && (!current || locked(current) || (selected !== undefined && selected !== current.id))) {
			closeRenewalOperation()
		}
	})

	function renewMapping(item: RelayPlanningMapping) {
		if (renewalDialogOpen.value || locked(item)) return
		renewalMappingID.value = item.id
		renewalDays.value = 365
		renewalOperationKey.value = crypto.randomUUID()
		selectAll = true
		void refreshRenewalPreview()
	}

	function matchesPreview(next: RelayPlanningMappingRenewalPreview | undefined): next is RelayPlanningMappingRenewalPreview {
		return !!next && next.mapping_id === renewalMappingID.value && next.renewal_days === renewalDays.value
			&& Array.isArray(next.members) && !!next.relationship_fingerprint
	}

	function applyRenewalPreview(next: RelayPlanningMappingRenewalPreview) {
		renewalPreview.value = next
		const previous = selectedRenewalUserIDs.value
		selectedRenewalUserIDs.value = new Set(next.members
			.filter(member => canRenewMember(member) && (selectAll || previous.has(member.user_id)))
			.map(member => member.user_id))
		selectAll = false
	}

	function reviewFreshPreview(next: RelayPlanningMappingRenewalPreview) {
		applyRenewalPreview(next)
		if (renewalExecution.value) renewalExecution.value = { ...renewalExecution.value, preview: next, preview_error: undefined }
		renewalReviewNotice.value = renewalRetryNotice.value ? '' : t('relayPlanning.staleRenewal')
	}

	async function refreshRenewalPreview() {
		const id = renewalMappingID.value
		const days = renewalDays.value
		if (id === null || renewalExecuting.value || (pending.value && pending.value.days === days)) return
		cancelRead()
		renewalPreview.value = null
		if (!renewalUnconfirmed.value) renewalReviewNotice.value = ''
		if (!Number.isInteger(days) || days <= 0 || days > 36500) {
			renewalPreviewError.value = t('relayPlanning.positiveRenewalDaysRequired')
			return
		}
		renewalPreviewError.value = ''
		const controller = new AbortController()
		pending.value = { days, controller }
		try {
			const refresh = renewalUnconfirmed.value || !!renewalExecution.value
			const { data } = await previewRelayMappingRenewal(id, { renewal_days: days, ...(refresh && { refresh: true }) }, controller.signal)
			if (!ownsSession() || controller.signal.aborted || days !== renewalDays.value) return
			const next = data.data
			if (!matchesPreview(next)) throw new Error(t('relayPlanning.renewalPreviewFailed'))
			if (renewalExecution.value && !renewalUnconfirmed.value) reviewFreshPreview(next)
			else applyRenewalPreview(next)
		} catch (error) {
			if (ownsSession() && !controller.signal.aborted && days === renewalDays.value) {
				renewalPreviewError.value = requestErrorMessage(error, t('relayPlanning.renewalPreviewFailed'))
			}
		} finally {
			if (pending.value?.controller === controller) pending.value = undefined
		}
	}

	function toggleRenewalMember(userID: number, checked: boolean) {
		if (renewalExecution.value || renewalExecuting.value || renewalUnconfirmed.value || !renewalPreview.value?.members.some(
			member => member.user_id === userID && canRenewMember(member),
		)) return
		const next = new Set(selectedRenewalUserIDs.value)
		if (checked) next.add(userID)
		else next.delete(userID)
		selectedRenewalUserIDs.value = next
	}

	function reviewedRenewalMembers(): RelayPlanningMappingRenewalReviewedMember[] {
		return (renewalPreview.value?.members ?? [])
			.filter(member => canRenewMember(member) && selectedRenewalUserIDs.value.has(member.user_id))
			.map(member => ({
				user_id: member.user_id, target_group_id: member.expected_target_group_id, planned_action: member.planned_action,
				...(hasRenewalIdentity(member) && { relay_user_id: member.relay_user_id, subscription_id: member.subscription_id }),
			}))
	}

	async function confirmMappingRenewal() {
		if (!canConfirmRenewal.value || !renewalPreview.value) return
		await submitMappingRenewal(reviewedRenewalMembers(), renewalPreview.value.relationship_fingerprint, false)
	}

	async function retryMappingRenewalFailures() {
		if (!renewalExecution.value || !failedRenewalMembers.value.length || renewalExecuting.value || pending.value
			|| !renewalMapping.value || locked(renewalMapping.value)) return
		if (!renewalExecution.value.preview) {
			await refreshRenewalPreview()
			return
		}
		const members = failedRenewalMembers.value.map(member => ({
			user_id: member.user_id, target_group_id: member.target_group_id, planned_action: member.action,
			relay_user_id: member.relay_user_id, subscription_id: member.subscription_id,
		}))
		await submitMappingRenewal(members, renewalExecution.value.preview.relationship_fingerprint, true)
	}

	async function submitMappingRenewal(members: RelayPlanningMappingRenewalReviewedMember[], fingerprint: string, retry: boolean) {
		if (!ownsSession() || !members.length || renewalMappingID.value === null || renewalExecuting.value || pending.value || renewalUnconfirmed.value) return
		renewalReviewNotice.value = ''
		renewalExecuting.value = true
		try {
			const response = await executeRelayMappingRenewal(renewalMappingID.value, {
				renewal_days: renewalDays.value,
				members,
				expected_relationship_fingerprint: fingerprint,
				operation_key: renewalOperationKey.value,
				retry,
			})
			if (disposed || !ownsSession()) return
			const next = response.data.data
			if (!next || next.mapping_id !== renewalMappingID.value || next.renewal_days !== renewalDays.value
				|| next.operation_key !== renewalOperationKey.value || !matchesReceipt(next.members, members)
				|| (next.preview && !matchesPreview(next.preview))) {
				throw new Error(t('relayPlanning.renewalExecutionFailed'))
			}
			if (retry && renewalExecution.value) {
				const replacements = new Map(next.members.map((member) => [member.user_id, member]))
				renewalExecution.value = { ...next, members: renewalExecution.value.members.map((member) => replacements.get(member.user_id) ?? member) }
			} else {
				renewalExecution.value = next
			}
			if (next.preview) applyRenewalPreview(next.preview)
			else renewalPreview.value = null
		} catch (error) {
			if (disposed || !ownsSession()) return
			const { response } = error as { response?: { status: number; data?: {
				details?: { error_code?: string; refreshed_preview?: RelayPlanningMappingRenewalPreview }
			} } }
			const details = response?.data?.details
			if (response?.status === 409 && details?.error_code === 'stale_relay_plan' && matchesPreview(details.refreshed_preview)) {
				reviewFreshPreview(details.refreshed_preview)
				return
			}
			if (response && [400, 401, 403, 409, 422].includes(response.status)) {
				renewalReviewNotice.value = requestErrorMessage(error, t('relayPlanning.renewalExecutionFailed'))
				renewalPreview.value = null
				if (renewalExecution.value) renewalExecution.value = { ...renewalExecution.value, preview: undefined }
				return
			}
			// No trustworthy receipt. A readback can show current expiries,
			// but cannot prove that this particular request committed.
			renewalUnconfirmed.value = true
			renewalExecution.value = null
			renewalReviewNotice.value = t('relayPlanning.renewalUnconfirmed')
		} finally {
			renewalExecuting.value = false
		}
		if (renewalUnconfirmed.value) await refreshRenewalPreview()
	}

	return {
		renewalDialogOpen, renewalLoadingID, renewalPreviewLoading, renewalDepartment, renewalMapping,
		renewalDays, renewalPreview, renewalPreviewError, selectedRenewalUserIDs, renewalExecuting, renewalExecution,
		renewalUnconfirmed, renewalSelectionBlocked, renewalReviewNotice, renewalRetryNotice, failedRenewalMembers, canConfirmRenewal, renewMapping, closeRenewalOperation,
		refreshRenewalPreview, toggleRenewalMember, confirmMappingRenewal, retryMappingRenewalFailures,
	}
}

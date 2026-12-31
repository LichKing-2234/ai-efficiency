import { ref } from 'vue'
import { defineStore } from 'pinia'
import { listCredentials } from '@/api/credential'
import { listDirectorySources } from '@/api/directory'
import { captureSessionOwner } from '@/auth/browserSession'
import { registerSessionResourceReset } from '@/stores/sessionResources'
import type { Credential, DirectorySource } from '@/types'

const settingsResourceFreshnessMs = 5 * 60_000

function errorMessage(error: unknown) {
  if (error instanceof Error && error.message) return error.message
  return 'failed'
}

export const useSettingsResourcesStore = defineStore('settingsResources', () => {
  const credentials = ref<Credential[]>([])
  const credentialsLoading = ref(false)
  const credentialsLoaded = ref(false)
  const credentialsError = ref('')
  // Binding changes affect usage counts, not the options shown by credential pickers.
  const credentialUsageRevision = ref(0)
  let credentialReadRevision = 0
  const directorySources = ref<DirectorySource[]>([])
  const directorySourcesLoading = ref(false)
  const directorySourcesLoaded = ref(false)
  const directorySourcesError = ref('')
  const directorySourcesRevision = ref(0)
  const createdDirectorySourceId = ref<number | null>(null)
  let directoryReadRevision = 0

  let credentialsFreshUntil = 0
  let directorySourcesFreshUntil = 0
  let credentialsRequest: Promise<void> | null = null
  let directorySourcesRequest: Promise<void> | null = null
  let credentialsForceRequested = false
  let directorySourcesForceRequested = false
  let credentialsForceDrain: Promise<void> | null = null
  let directorySourcesForceDrain: Promise<void> | null = null
  let resolveCredentialsForceDrain: (() => void) | null = null
  let resolveDirectorySourcesForceDrain: (() => void) | null = null
  let generation = 0
  let ownsSession = captureSessionOwner()

  function invalidateCredentialUsage() {
    credentialUsageRevision.value++
  }

  function loadCredentials(options: { force?: boolean; withUsage?: boolean } = {}): Promise<void> {
    if (!ownsSession()) resetSettingsResources()
    const refresh = options.force || (options.withUsage && credentialReadRevision !== credentialUsageRevision.value)
    if (credentialsRequest) {
      if (!refresh) return credentialsForceDrain ?? credentialsRequest
      credentialsForceRequested = true
      if (!credentialsForceDrain) {
        credentialsForceDrain = new Promise<void>((resolve) => {
          resolveCredentialsForceDrain = resolve
        })
      }
      return credentialsForceDrain
    }
    if (!refresh && credentialsLoaded.value && Date.now() < credentialsFreshUntil) {
      return Promise.resolve()
    }
    return startCredentialsRequest()
  }

  function startCredentialsRequest() {
    const requestGeneration = generation
    credentialReadRevision = credentialUsageRevision.value
    credentialsLoading.value = true
    credentialsError.value = ''
    let request!: Promise<void>
    request = listCredentials()
      .then((response) => {
        if (requestGeneration !== generation || !ownsSession() || credentialsForceRequested) return
        const data = response.data.data
        credentials.value = Array.isArray(data) ? [...data] : []
        credentialsLoaded.value = true
        credentialsFreshUntil = Date.now() + settingsResourceFreshnessMs
      })
      .catch((error: unknown) => {
        if (requestGeneration !== generation || !ownsSession() || credentialsForceRequested) return
        credentialsError.value = errorMessage(error)
        credentialsFreshUntil = 0
      })
      .finally(() => {
        if (credentialsRequest !== request) return
        // Storage can change before the app processes the session transition.
        if (!ownsSession()) {
          resetSettingsResources()
          return
        }
        credentialsRequest = null
        if (credentialsForceRequested && requestGeneration === generation) {
          credentialsForceRequested = false
          void startCredentialsRequest()
          return
        }
        credentialsLoading.value = false
        resolveCredentialsForceDrain?.()
        resolveCredentialsForceDrain = null
        credentialsForceDrain = null
      })
    credentialsRequest = request
    return request
  }

  function loadDirectorySources(options: { force?: boolean } = {}): Promise<void> {
    if (!ownsSession()) resetSettingsResources()
    if (directorySourcesRequest && directoryReadRevision === directorySourcesRevision.value) {
      if (!options.force) return directorySourcesForceDrain ?? directorySourcesRequest
      directorySourcesForceRequested = true
      if (!directorySourcesForceDrain) {
        directorySourcesForceDrain = new Promise<void>((resolve) => {
          resolveDirectorySourcesForceDrain = resolve
        })
      }
      return directorySourcesForceDrain
    }
    if (!options.force && directorySourcesLoaded.value && Date.now() < directorySourcesFreshUntil) {
      return Promise.resolve()
    }
    return startDirectorySourcesRequest()
  }

  function startDirectorySourcesRequest() {
    const requestGeneration = generation
    const revision = directorySourcesRevision.value
    directoryReadRevision = revision
    directorySourcesForceRequested = false
    const current = () => requestGeneration === generation && revision === directorySourcesRevision.value && ownsSession()
    directorySourcesLoading.value = true
    directorySourcesError.value = ''
    let request!: Promise<void>
    request = listDirectorySources()
      .then((response) => {
        if (!current() || directorySourcesForceRequested) return
        const items = response.data.data?.items
        if (!Array.isArray(items)) throw new Error('Missing directory sources')
        directorySources.value = [...items]
        directorySourcesLoaded.value = true
        directorySourcesFreshUntil = Date.now() + settingsResourceFreshnessMs
      })
      .catch((error: unknown) => {
        if (!current() || directorySourcesForceRequested) return
        directorySourcesError.value = errorMessage(error)
        directorySourcesFreshUntil = 0
      })
      .finally(() => {
        if (directorySourcesRequest !== request) return
        if (!ownsSession()) {
          resetSettingsResources()
          return
        }
        directorySourcesRequest = null
        if (directorySourcesForceRequested && current()) {
          void startDirectorySourcesRequest()
          return
        }
        directorySourcesForceRequested = false
        directorySourcesLoading.value = false
        resolveDirectorySourcesForceDrain?.()
        resolveDirectorySourcesForceDrain = null
        directorySourcesForceDrain = null
      })
    directorySourcesRequest = request
    return request
  }

  function replaceDirectorySources(sources: DirectorySource[]) {
    directorySources.value = [...sources]
    directorySourcesLoaded.value = true
    directorySourcesError.value = ''
    directorySourcesFreshUntil = Date.now() + settingsResourceFreshnessMs
  }

  function invalidateCredentials() {
    credentialsFreshUntil = 0
  }

  function invalidateDirectorySources(createdId: number | null = null) {
    directorySourcesFreshUntil = 0
    createdDirectorySourceId.value = createdId
    // A late save retires pre-save reads. Only a visible section starts the next GET.
    directorySourcesRevision.value++
  }

  function resetSettingsResources() {
    generation += 1
    ownsSession = captureSessionOwner()
    credentialsRequest = null
    directorySourcesRequest = null
    credentialsForceRequested = false
    directorySourcesForceRequested = false
    resolveCredentialsForceDrain?.()
    resolveDirectorySourcesForceDrain?.()
    credentialsForceDrain = null
    directorySourcesForceDrain = null
    resolveCredentialsForceDrain = null
    resolveDirectorySourcesForceDrain = null
    credentialsFreshUntil = 0
    directorySourcesFreshUntil = 0
    credentials.value = []
    credentialsLoading.value = false
    credentialsLoaded.value = false
    credentialsError.value = ''
    directorySources.value = []
    createdDirectorySourceId.value = null
    directorySourcesLoading.value = false
    directorySourcesLoaded.value = false
    directorySourcesError.value = ''
  }

  registerSessionResourceReset('settingsResources', resetSettingsResources)

  return {
    credentials,
    credentialsLoading,
    credentialsLoaded,
    credentialsError,
    credentialUsageRevision,
    invalidateCredentialUsage,
    directorySources,
    directorySourcesLoading,
    directorySourcesLoaded,
    directorySourcesError,
    directorySourcesRevision,
    createdDirectorySourceId,
    loadCredentials,
    loadDirectorySources,
    replaceDirectorySources,
    invalidateCredentials,
    invalidateDirectorySources,
    resetSettingsResources,
  }
})

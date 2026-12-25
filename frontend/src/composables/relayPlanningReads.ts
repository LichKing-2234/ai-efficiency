import { isNetworkInterruption } from '@/api/client'

/** Only use for idempotent planning reads, including POST /replan previews. */
export async function readRelayState<T>(read: () => Promise<T>, signal?: AbortSignal): Promise<T> {
  for (const delay of [250, 650]) {
    signal?.throwIfAborted()
    try {
      return await read()
    } catch (error) {
      if (!isNetworkInterruption(error) || signal?.aborted) throw error
      await new Promise(resolve => setTimeout(resolve, delay))
    }
  }
  signal?.throwIfAborted()
  return read()
}

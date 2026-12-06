import { useCallback, useState } from 'react'

/**
 * Wraps one async mutation in busy/error state.
 *
 *   const { run, isBusy, error } = useAction(acceptQuotation)
 *   const result = await run(quotationId)   // result, or undefined on failure
 */
export function useAction(fn) {
  const [isBusy, setIsBusy] = useState(false)
  const [error, setError] = useState(null)

  const run = useCallback(
    async (...args) => {
      setIsBusy(true)
      setError(null)
      try {
        const result = await fn(...args)
        return result ?? true
      } catch (err) {
        setError(err?.message || 'Something went wrong. Please try again.')
        return undefined
      } finally {
        setIsBusy(false)
      }
    },
    [fn]
  )

  return { run, isBusy, error, clearError: () => setError(null) }
}

export default useAction

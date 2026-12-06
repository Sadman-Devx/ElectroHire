import { useCallback, useEffect, useRef, useState } from 'react'

import { getBookingPayment } from '@/services/paymentService'
import { getBookingQuotations } from '@/services/quotationService'

/**
 * Loads a booking's quotations and payment together (the two things the
 * money panels on both booking cards need), with one `refetch`.
 * Same reload-token + mounted-ref shape as useMyBookings.
 *
 *   const { quotations, payment, isLoading, error, refetch } = useBookingMoney(booking.id)
 */
export function useBookingMoney(bookingId) {
  const [quotations, setQuotations] = useState([])
  const [payment, setPayment] = useState(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState(null)
  const [reloadToken, setReloadToken] = useState(0)
  const isMountedRef = useRef(true)

  useEffect(() => {
    isMountedRef.current = true

    async function load() {
      try {
        const [quotationList, currentPayment] = await Promise.all([
          getBookingQuotations(bookingId),
          getBookingPayment(bookingId),
        ])
        if (!isMountedRef.current) return
        setQuotations(quotationList)
        setPayment(currentPayment)
        setError(null)
      } catch (err) {
        if (isMountedRef.current) setError(err?.message || 'Could not load pricing details.')
      } finally {
        if (isMountedRef.current) setIsLoading(false)
      }
    }

    load()
    return () => {
      isMountedRef.current = false
    }
  }, [bookingId, reloadToken])

  const refetch = useCallback(() => setReloadToken((token) => token + 1), [])

  return { quotations, payment, isLoading, error, refetch }
}

export default useBookingMoney

import { toServiceError } from '@/lib/apiError'

import apiClient from './apiClient'

/**
 * Escrow-lite payments — API client. Backend: backend/payments/.
 *
 * Flow: customer pays -> money is HELD by the platform -> customer
 * confirms the service (or 24–48h pass with no dispute) -> provider is
 * paid. A dispute freezes the money until an admin resolves it.
 */

/** POST /api/payments/ — start (or resume) the online payment for a booking. */
export async function startPayment(bookingId) {
  try {
    const { data } = await apiClient.post('/payments/', { booking_id: bookingId })
    return data?.data ?? null
  } catch (error) {
    throw toServiceError(error)
  }
}

/** GET /api/payments/booking/{id}/ — the booking's payment, or null if none yet. */
export async function getBookingPayment(bookingId) {
  try {
    const { data } = await apiClient.get(`/payments/booking/${bookingId}/`)
    return data?.data ?? null
  } catch (error) {
    throw toServiceError(error)
  }
}

/** POST /api/payments/{id}/confirm/ — customer confirms the service; releases the money. */
export async function confirmPayment(paymentId) {
  try {
    const { data } = await apiClient.post(`/payments/${paymentId}/confirm/`)
    return data?.data ?? null
  } catch (error) {
    throw toServiceError(error)
  }
}

/** POST /api/payments/{id}/dispute/ — freeze the payment until an admin decides. */
export async function disputePayment(paymentId, { reason, details = '' }) {
  try {
    const { data } = await apiClient.post(`/payments/${paymentId}/dispute/`, { reason, details })
    return data?.data ?? null
  } catch (error) {
    throw toServiceError(error)
  }
}

/** POST /api/payments/{id}/cancel/ — abandon a checkout that hasn't been paid. */
export async function cancelPayment(paymentId) {
  try {
    const { data } = await apiClient.post(`/payments/${paymentId}/cancel/`)
    return data?.data ?? null
  } catch (error) {
    throw toServiceError(error)
  }
}

/** POST /api/payments/{id}/sandbox-pay/ — DEV ONLY: fake the gateway's webhook. */
export async function sandboxPay(paymentId, outcome) {
  try {
    const { data } = await apiClient.post(`/payments/${paymentId}/sandbox-pay/`, { outcome })
    return data?.data ?? null
  } catch (error) {
    throw toServiceError(error)
  }
}

export default {
  startPayment,
  getBookingPayment,
  confirmPayment,
  disputePayment,
  cancelPayment,
  sandboxPay,
}

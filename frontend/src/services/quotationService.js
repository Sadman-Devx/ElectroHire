import { toServiceError } from '@/lib/apiError'

import apiClient from './apiClient'

/**
 * Hybrid pricing — quotation API client. Backend: backend/quotations/.
 *
 * A quotation = visit fee + labor charge + materials, as separate line
 * items. The provider sends it after confirming a booking; the customer
 * accepts or rejects it. Money values are decimal strings.
 */

/**
 * POST /api/quotations/ (provider). Sent as multipart so material receipt
 * photos can ride along: `materials` is a JSON string and each photo is a
 * file named receipt_<index>. The visit fee is NOT sent — the server uses
 * the fee the customer agreed when booking.
 *
 *   await sendQuotation({ bookingId: 7, laborCharge: '800', note: '',
 *     materials: [{ name: 'MCB 32A', cost: '450', vendor: '', receiptNumber: 'R-1', receiptFile: File }] })
 */
export async function sendQuotation({ bookingId, laborCharge, materials = [], note = '' }) {
  const formData = new FormData()
  formData.append('booking_id', bookingId)
  formData.append('labor_charge', laborCharge)
  formData.append('note', note)
  formData.append(
    'materials',
    JSON.stringify(
      materials.map((item) => ({
        name: item.name,
        cost: item.cost,
        vendor: item.vendor || '',
        receipt_number: item.receiptNumber || '',
      }))
    )
  )
  materials.forEach((item, index) => {
    if (item.receiptFile) formData.append(`receipt_${index}`, item.receiptFile)
  })

  try {
    const { data } = await apiClient.post('/quotations/', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
    return { quotation: data?.data ?? null, message: data?.message ?? '' }
  } catch (error) {
    throw toServiceError(error)
  }
}

/** GET /api/quotations/booking/{id}/ — every version, newest first. */
export async function getBookingQuotations(bookingId) {
  try {
    const { data } = await apiClient.get(`/quotations/booking/${bookingId}/`)
    return data?.data ?? []
  } catch (error) {
    throw toServiceError(error)
  }
}

/** POST /api/quotations/{id}/accept/ (customer). */
export async function acceptQuotation(quotationId) {
  try {
    const { data } = await apiClient.post(`/quotations/${quotationId}/accept/`)
    return data?.data ?? null
  } catch (error) {
    throw toServiceError(error)
  }
}

/** POST /api/quotations/{id}/reject/ (customer). `data.outcome` says what happens next. */
export async function rejectQuotation(quotationId, reason = '') {
  try {
    const { data } = await apiClient.post(`/quotations/${quotationId}/reject/`, { reason })
    return { quotation: data?.data ?? null, message: data?.message ?? '' }
  } catch (error) {
    throw toServiceError(error)
  }
}

/** POST /api/quotations/{id}/withdraw/ (provider). */
export async function withdrawQuotation(quotationId) {
  try {
    const { data } = await apiClient.post(`/quotations/${quotationId}/withdraw/`)
    return data?.data ?? null
  } catch (error) {
    throw toServiceError(error)
  }
}

export default {
  sendQuotation,
  getBookingQuotations,
  acceptQuotation,
  rejectQuotation,
  withdrawQuotation,
}

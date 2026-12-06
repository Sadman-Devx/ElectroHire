import { useState } from 'react'
import { Check, X } from 'lucide-react'

import { BookingPaymentPanel } from '@/components/payments/BookingPaymentPanel'
import { QuotationSummary } from '@/components/quotations/QuotationSummary'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { useAction } from '@/hooks/useAction'
import { useBookingMoney } from '@/hooks/useBookingMoney'
import { formatMoney } from '@/lib/formatMoney'
import { acceptQuotation, rejectQuotation } from '@/services/quotationService'

/**
 * Customer side of the quotation + escrow flow, inside MyBookingCard:
 * the provider's quotation (accept / reject), then the payment panel.
 *
 * Rejecting the first quotation means only the agreed visit fee is charged.
 *
 * Props: booking, onChanged() — refresh the bookings list after a change.
 */
function CustomerBookingMoney({ booking, onChanged }) {
  const { quotations, payment, isLoading, error, refetch } = useBookingMoney(booking.id)
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const accept = useAction(acceptQuotation)
  const reject = useAction(rejectQuotation)

  if (isLoading) return <div className="mt-3 h-12 animate-pulse rounded-[var(--radius-input)] bg-[var(--color-bg)]" />
  if (error) return <p role="alert" className="mt-3 text-xs text-[var(--color-danger)]">{error}</p>

  function refreshAll() {
    refetch()
    onChanged?.()
  }

  const pending = quotations.find((item) => item.status === 'sent')
  const approved = quotations.find((item) => item.status === 'accepted')
  const shown = pending ?? approved ?? null
  const visitFeeOnly = booking.pricing_mode === 'visit_fee_only'
  const canPay = Boolean(approved || visitFeeOnly) && !pending
  const busy = accept.isBusy || reject.isBusy

  return (
    <div className="mt-3">
      {shown ? <QuotationSummary quotation={shown} /> : null}

      {!shown && !visitFeeOnly && booking.status === 'confirmed' ? (
        <p className="rounded-[var(--radius-input)] bg-[var(--color-bg)] px-3 py-2 text-xs text-[var(--color-text-muted)]">
          The provider will send an itemised quotation (visit fee, labor, materials) for you to approve.
        </p>
      ) : null}

      {visitFeeOnly ? (
        <p className="mt-2 text-xs text-[var(--color-text-muted)]">
          You rejected the quotation, so only the agreed visit fee ({formatMoney(booking.agreed_visit_fee)}) is charged.
        </p>
      ) : null}

      {pending && booking.status === 'confirmed' ? (
        <div className="mt-2 flex flex-col gap-2">
          {pending.requires_reapproval && approved ? (
            <p className="text-xs text-[var(--color-text-muted)]">
              If you reject this revision, your earlier approved quotation ({formatMoney(approved.total_amount)}) stays in force.
            </p>
          ) : !approved ? (
            <p className="text-xs text-[var(--color-text-muted)]">
              If you reject, only the visit fee ({formatMoney(booking.agreed_visit_fee) ?? '৳0'}) will be charged.
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button type="button" size="sm" disabled={busy}
              onClick={async () => { if (await accept.run(pending.id)) refreshAll() }}>
              {accept.isBusy ? <Spinner /> : <Check className="h-3.5 w-3.5" />} Accept quotation
            </Button>
            {!rejecting ? (
              <Button type="button" size="sm" variant="secondary" disabled={busy} onClick={() => setRejecting(true)}>
                <X className="h-3.5 w-3.5" /> Reject
              </Button>
            ) : null}
          </div>
          {rejecting ? (
            <div className="flex flex-wrap items-center gap-2">
              <div className="min-w-[12rem] flex-1">
                <Input placeholder="Reason (optional)" value={reason} onChange={(event) => setReason(event.target.value)} />
              </div>
              <Button type="button" size="sm" variant="secondary" disabled={busy}
                onClick={async () => {
                  const result = await reject.run(pending.id, reason)
                  if (result) { setRejecting(false); refreshAll() }
                }}>
                {reject.isBusy ? <Spinner /> : null} Confirm reject
              </Button>
            </div>
          ) : null}
          {accept.error || reject.error ? (
            <p role="alert" className="text-xs font-medium text-[var(--color-danger)]">{accept.error || reject.error}</p>
          ) : null}
        </div>
      ) : null}

      <BookingPaymentPanel booking={booking} payment={payment} canPay={canPay} onChanged={refreshAll} />
    </div>
  )
}

export { CustomerBookingMoney }

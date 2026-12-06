import { useState } from 'react'
import { Undo2 } from 'lucide-react'

import { QuotationForm } from '@/components/quotations/QuotationForm'
import { QuotationSummary } from '@/components/quotations/QuotationSummary'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { useAction } from '@/hooks/useAction'
import { useBookingMoney } from '@/hooks/useBookingMoney'
import { formatMoney } from '@/lib/formatMoney'
import { withdrawQuotation } from '@/services/quotationService'

const PRICE_LOCKING = new Set(['initiated', 'held', 'disputed', 'refund_pending', 'released'])
const formatDateTime = (value) => (value ? new Date(value).toLocaleString() : '')

/**
 * Provider side of the quotation + escrow flow, inside ProviderBookingCard:
 * send / revise a quotation, and see where the customer's online payment
 * stands (held -> released). Commission shown is service charges only.
 *
 * Props: booking, commissionRate, onChanged() — refresh the bookings list.
 */
function ProviderBookingMoney({ booking, commissionRate = null, onChanged }) {
  const { quotations, payment, isLoading, error, refetch } = useBookingMoney(booking.id)
  const [showForm, setShowForm] = useState(false)
  const withdraw = useAction(withdrawQuotation)

  if (isLoading) return <div className="mt-3 h-12 animate-pulse rounded-[var(--radius-input)] bg-[var(--color-bg)]" />
  if (error) return <p role="alert" className="mt-3 text-xs text-[var(--color-danger)]">{error}</p>

  function refreshAll() {
    refetch()
    onChanged?.()
  }

  const pending = quotations.find((item) => item.status === 'sent')
  const approved = quotations.find((item) => item.status === 'accepted')
  const shown = pending ?? approved ?? null
  const priceLocked = Boolean(payment && PRICE_LOCKING.has(payment.status))
  const visitFeeOnly = booking.pricing_mode === 'visit_fee_only'
  const canQuote = booking.status === 'confirmed' && !priceLocked && !visitFeeOnly

  return (
    <div className="mt-3">
      {shown ? <QuotationSummary quotation={shown} /> : null}

      {visitFeeOnly ? (
        <p className="mt-2 text-xs text-[var(--color-text-muted)]">
          The customer rejected the quotation — only the agreed visit fee ({formatMoney(booking.agreed_visit_fee)}) is
          payable. You can mark the job completed.
        </p>
      ) : null}

      {pending ? (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <p className="text-xs text-[var(--color-text-muted)]">Waiting for the customer to respond.</p>
          <Button type="button" size="sm" variant="secondary" disabled={withdraw.isBusy}
            onClick={async () => { if (await withdraw.run(pending.id)) refreshAll() }}>
            {withdraw.isBusy ? <Spinner /> : <Undo2 className="h-3.5 w-3.5" />} Withdraw
          </Button>
          {withdraw.error ? <p role="alert" className="text-xs text-[var(--color-danger)]">{withdraw.error}</p> : null}
        </div>
      ) : null}

      {canQuote && !showForm ? (
        <Button type="button" size="sm" className="mt-2" onClick={() => setShowForm(true)}>
          {approved || pending ? 'Send revised quotation' : 'Send final quotation'}
        </Button>
      ) : null}
      {canQuote && showForm ? (
        <QuotationForm
          booking={booking}
          commissionRate={commissionRate}
          isRevision={Boolean(approved || pending)}
          onSent={() => { setShowForm(false); refreshAll() }}
        />
      ) : null}
      {priceLocked && booking.status === 'confirmed' ? (
        <p className="mt-2 text-xs text-[var(--color-text-muted)]">The customer has started paying, so the price is locked.</p>
      ) : null}

      {payment ? (
        <div className="mt-3 rounded-[var(--radius-input)] border border-[var(--color-border)] p-3 text-sm">
          <p className="font-semibold text-[var(--color-text)]">
            Online payment: {payment.status_label} · {formatMoney(payment.amount)}
          </p>
          {['held', 'disputed'].includes(payment.status) ? (
            <p className="mt-1 text-xs text-[var(--color-text-muted)]">
              {formatMoney(payment.provider_amount)} will be added to your wallet
              {payment.status === 'disputed'
                ? ' once the dispute is resolved.'
                : booking.status === 'completed'
                  ? payment.auto_release_at
                    ? ` when the customer confirms, or automatically on ${formatDateTime(payment.auto_release_at)}.`
                    : ' when the customer confirms.'
                  : ' after you complete the job and the customer confirms (or 24–48h pass with no dispute).'}
            </p>
          ) : null}
          {payment.status === 'released' ? (
            <p className="mt-1 text-xs text-[var(--color-text-muted)]">
              {formatMoney(payment.provider_amount)} was added to your wallet.
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

export { ProviderBookingMoney }

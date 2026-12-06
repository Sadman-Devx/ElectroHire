import { useState } from 'react'
import { AlertTriangle, CheckCircle2, CreditCard, ShieldCheck } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { Textarea } from '@/components/ui/textarea'
import { useAction } from '@/hooks/useAction'
import { formatMoney } from '@/lib/formatMoney'
import {
  cancelPayment,
  confirmPayment,
  disputePayment,
  sandboxPay,
  startPayment,
} from '@/services/paymentService'

const DISPUTE_REASONS = [
  { value: 'not_completed', label: 'Work not completed' },
  { value: 'poor_quality', label: 'Poor quality' },
  { value: 'overcharged', label: 'Charged more than agreed' },
  { value: 'no_show', label: "Provider didn't show up" },
  { value: 'other', label: 'Other' },
]
const RETRYABLE = new Set(['failed', 'cancelled', 'refunded'])
const formatDateTime = (value) => (value ? new Date(value).toLocaleString() : '')

/**
 * Customer's escrow-lite payment panel for one booking.
 *
 *   none / failed  -> "Pay online" (only once the quotation is accepted)
 *   initiated      -> checkout (sandbox: simulate buttons) / cancel
 *   held           -> money is safe; confirm the service or report a problem
 *   disputed       -> frozen until an admin decides
 *   released / refunded -> done
 *
 * Props: booking, payment (or null), canPay (quotation accepted and no
 * pending quotation), onChanged() — refetch after any action.
 */
function BookingPaymentPanel({ booking, payment, canPay, onChanged }) {
  const [showDispute, setShowDispute] = useState(false)
  const [reason, setReason] = useState('not_completed')
  const [details, setDetails] = useState('')

  const start = useAction(startPayment)
  const confirm = useAction(confirmPayment)
  const dispute = useAction(disputePayment)
  const cancel = useAction(cancelPayment)
  const simulate = useAction(sandboxPay)
  const error = start.error || confirm.error || dispute.error || cancel.error || simulate.error
  const busy = start.isBusy || confirm.isBusy || dispute.isBusy || cancel.isBusy || simulate.isBusy

  const amount = formatMoney(payment?.amount ?? booking.quoted_price)

  async function act(action, ...args) {
    const result = await action(...args)
    if (result) onChanged?.()
    return result
  }

  // ── No active payment ────────────────────────────────────────────
  if (!payment || RETRYABLE.has(payment.status)) {
    if (!canPay || booking.status !== 'confirmed') return null
    return (
      <div className="mt-3 rounded-[var(--radius-input)] border border-[var(--color-border)] p-3">
        {payment?.status === 'failed' ? (
          <p className="mb-2 text-xs text-[var(--color-danger)]">Your last payment attempt didn&rsquo;t go through.</p>
        ) : null}
        <p className="text-sm text-[var(--color-text)]">
          Pay <span className="font-semibold">{amount}</span> online. We hold it safely until you confirm the job is
          done — or you can simply pay the provider in cash.
        </p>
        <Button type="button" size="sm" className="mt-2" disabled={busy} onClick={() => act(start.run, booking.id)}>
          {start.isBusy ? <Spinner /> : <CreditCard className="h-3.5 w-3.5" />} Pay {amount} online
        </Button>
        {error ? <p role="alert" className="mt-1.5 text-xs font-medium text-[var(--color-danger)]">{error}</p> : null}
      </div>
    )
  }

  // ── Active payment ───────────────────────────────────────────────
  return (
    <div className="mt-3 rounded-[var(--radius-input)] border border-[var(--color-border)] p-3 text-sm">
      <div className="flex items-center gap-2 font-semibold text-[var(--color-text)]">
        <ShieldCheck className="h-4 w-4" aria-hidden="true" /> {payment.status_label} · {amount}
      </div>

      {payment.status === 'initiated' ? (
        <div className="mt-2 flex flex-col gap-2">
          {payment.is_sandbox ? (
            <>
              <p className="text-xs text-[var(--color-text-muted)]">
                Test mode: no real money. Simulate what the payment gateway would report.
              </p>
              <div className="flex flex-wrap gap-2">
                <Button type="button" size="sm" disabled={busy} onClick={() => act(simulate.run, payment.id, 'success')}>
                  {simulate.isBusy ? <Spinner /> : null} Simulate successful payment
                </Button>
                <Button type="button" size="sm" variant="secondary" disabled={busy}
                  onClick={() => act(simulate.run, payment.id, 'failure')}>
                  Simulate failed payment
                </Button>
              </div>
            </>
          ) : payment.checkout_url ? (
            <Button asChild size="sm" className="self-start">
              <a href={payment.checkout_url}>Continue to payment</a>
            </Button>
          ) : null}
          <Button type="button" size="sm" variant="secondary" className="self-start" disabled={busy}
            onClick={() => act(cancel.run, payment.id)}>
            Cancel payment
          </Button>
        </div>
      ) : null}

      {payment.status === 'held' ? (
        <div className="mt-2 flex flex-col gap-2">
          <p className="text-xs text-[var(--color-text-muted)]">
            Your money is held safely and the provider is paid only after you confirm.
            {payment.auto_release_at
              ? ` If you don’t respond or report a problem, it is released automatically on ${formatDateTime(payment.auto_release_at)}.`
              : ' Once the provider marks the job completed you can confirm it here.'}
          </p>
          <div className="flex flex-wrap gap-2">
            {payment.can_confirm ? (
              <Button type="button" size="sm" disabled={busy} onClick={() => act(confirm.run, payment.id)}>
                {confirm.isBusy ? <Spinner /> : <CheckCircle2 className="h-3.5 w-3.5" />} Confirm service &amp; release payment
              </Button>
            ) : null}
            {payment.can_dispute && !showDispute ? (
              <Button type="button" size="sm" variant="secondary" disabled={busy} onClick={() => setShowDispute(true)}>
                <AlertTriangle className="h-3.5 w-3.5" /> Report a problem
              </Button>
            ) : null}
          </div>

          {showDispute ? (
            <div className="flex flex-col gap-2 rounded-[var(--radius-input)] bg-[var(--color-bg)] p-2">
              <label htmlFor={`dispute-reason-${payment.id}`} className="text-xs font-medium text-[var(--color-text)]">
                What went wrong?
              </label>
              <select
                id={`dispute-reason-${payment.id}`}
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                className="h-10 rounded-[var(--radius-input)] border border-[var(--color-border)] bg-[var(--color-surface)] px-2 text-sm"
              >
                {DISPUTE_REASONS.map((item) => (
                  <option key={item.value} value={item.value}>{item.label}</option>
                ))}
              </select>
              <Textarea rows={2} placeholder="Details (optional)" value={details}
                onChange={(event) => setDetails(event.target.value)} />
              <div className="flex gap-2">
                <Button type="button" size="sm" disabled={busy}
                  onClick={async () => {
                    const ok = await act(dispute.run, payment.id, { reason, details })
                    if (ok) setShowDispute(false)
                  }}>
                  {dispute.isBusy ? <Spinner /> : null} Hold payment &amp; report
                </Button>
                <Button type="button" size="sm" variant="secondary" disabled={busy} onClick={() => setShowDispute(false)}>
                  Never mind
                </Button>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {payment.status === 'disputed' ? (
        <p className="mt-2 text-xs text-[var(--color-text-muted)]">
          Your payment is on hold while our team reviews
          {payment.open_dispute ? ` “${payment.open_dispute.reason_label}”` : ' your report'}. Nobody is paid until it is resolved.
        </p>
      ) : null}
      {payment.status === 'refund_pending' ? (
        <p className="mt-2 text-xs text-[var(--color-text-muted)]">Your refund is being processed.</p>
      ) : null}
      {payment.status === 'released' ? (
        <p className="mt-2 text-xs text-[var(--color-text-muted)]">
          Paid out to the provider{payment.released_at ? ` on ${formatDateTime(payment.released_at)}` : ''}.
          {Number(payment.refunded_amount) > 0 ? ` ${formatMoney(payment.refunded_amount)} was refunded to you.` : ''}
        </p>
      ) : null}

      {error ? <p role="alert" className="mt-1.5 text-xs font-medium text-[var(--color-danger)]">{error}</p> : null}
    </div>
  )
}

export { BookingPaymentPanel }

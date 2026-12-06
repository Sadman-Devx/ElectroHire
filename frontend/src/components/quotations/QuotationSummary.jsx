import { ExternalLink, Receipt } from 'lucide-react'

import { formatMoney } from '@/lib/formatMoney'

const STATUS_STYLES = {
  sent: 'bg-[var(--color-primary-tint)] text-[var(--color-primary-hover)]',
  accepted: 'bg-[var(--color-success)]/10 text-[var(--color-success)]',
  rejected: 'bg-[var(--color-danger-tint)] text-[var(--color-danger)]',
  superseded: 'bg-[var(--color-bg)] text-[var(--color-text-muted)]',
  withdrawn: 'bg-[var(--color-bg)] text-[var(--color-text-muted)]',
}

function Row({ label, value, strong = false }) {
  return (
    <div className="flex items-center justify-between gap-3 text-sm">
      <dt className="text-[var(--color-text-muted)]">{label}</dt>
      <dd className={strong ? 'font-semibold text-[var(--color-text)]' : 'text-[var(--color-text)]'}>
        {value}
      </dd>
    </div>
  )
}

/**
 * One quotation as separate line items: visit fee, labor, and materials
 * (each material with its cost and receipt info). The provider's copy
 * also carries commission fields (commission_amount, provider_net_amount)
 * — a customer's copy never does, so they are only shown when present.
 */
function QuotationSummary({ quotation }) {
  const materialsLine = quotation.line_items?.find((item) => item.key === 'materials')
  const materials = materialsLine?.items ?? []
  const hasCommission = quotation.commission_amount !== undefined

  return (
    <div className="rounded-[var(--radius-input)] border border-[var(--color-border)] bg-[var(--color-bg)] p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-semibold text-[var(--color-text)]">Quotation v{quotation.version}</p>
        <span
          className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${STATUS_STYLES[quotation.status] ?? ''}`}
        >
          {quotation.status_label}
        </span>
      </div>

      <dl className="flex flex-col gap-1.5">
        <Row label="Visit / diagnosis fee" value={formatMoney(quotation.visit_fee) ?? '৳0'} />
        <Row label="Labor charge" value={formatMoney(quotation.labor_charge) ?? '৳0'} />
        <Row label="Materials" value={formatMoney(quotation.materials_cost) ?? '৳0'} />
        {materials.length > 0 ? (
          <ul className="ml-3 flex flex-col gap-1 border-l border-[var(--color-border)] pl-3">
            {materials.map((material) => (
              <li key={material.id} className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="text-[var(--color-text)]">
                  {material.name}
                  {material.vendor ? ` · ${material.vendor}` : ''}
                </span>
                <span className="flex items-center gap-2 text-[var(--color-text-muted)]">
                  {material.receipt_number ? (
                    <span className="flex items-center gap-1">
                      <Receipt className="h-3 w-3" aria-hidden="true" /> {material.receipt_number}
                    </span>
                  ) : null}
                  {material.receipt_image ? (
                    <a
                      href={material.receipt_image}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="flex items-center gap-0.5 text-[var(--color-secondary)] hover:underline"
                    >
                      Receipt <ExternalLink className="h-3 w-3" aria-hidden="true" />
                    </a>
                  ) : !material.receipt_number ? (
                    <span>No receipt</span>
                  ) : null}
                  <span className="font-medium text-[var(--color-text)]">{formatMoney(material.cost)}</span>
                </span>
              </li>
            ))}
          </ul>
        ) : null}
        <div className="mt-1 border-t border-[var(--color-border)] pt-1.5">
          <Row label="Total" value={formatMoney(quotation.total_amount)} strong />
        </div>
        {hasCommission ? (
          <>
            <Row
              label={`Platform commission (${Number(quotation.commission_rate)}% of service charges only)`}
              value={`− ${formatMoney(quotation.commission_amount) ?? '৳0'}`}
            />
            <Row label="You receive (materials reimbursed in full)" value={formatMoney(quotation.provider_net_amount)} strong />
          </>
        ) : null}
      </dl>

      {quotation.note ? (
        <p className="mt-2 text-xs text-[var(--color-text-muted)]">Note: {quotation.note}</p>
      ) : null}
      {quotation.response_note ? (
        <p className="mt-1 text-xs text-[var(--color-text-muted)]">Customer: {quotation.response_note}</p>
      ) : null}
      {quotation.requires_reapproval && quotation.status === 'sent' ? (
        <p role="note" className="mt-2 text-xs font-medium text-[var(--color-primary-hover)]">
          This revision is {Number(quotation.increase_percent)}% above the approved{' '}
          {formatMoney(quotation.previous_approved_total)} — it needs the customer&rsquo;s approval again.
        </p>
      ) : null}
      {quotation.auto_approved ? (
        <p className="mt-2 text-xs text-[var(--color-text-muted)]">
          Within the approved budget — applied automatically.
        </p>
      ) : null}
    </div>
  )
}

export { QuotationSummary }

import { useState } from 'react'
import { Plus, Send, Trash2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { Textarea } from '@/components/ui/textarea'
import { useAction } from '@/hooks/useAction'
import { formatMoney, previewCommission, toMoneyNumber } from '@/lib/formatMoney'
import { sanitizeMoneyInput } from '@/lib/pricing'
import { sendQuotation } from '@/services/quotationService'

const MAX_MATERIALS = 20
const MONEY_RE = /^\d+(\.\d{1,2})?$/
const emptyMaterial = () => ({ name: '', cost: '', vendor: '', receiptNumber: '', receiptFile: null })

/**
 * Provider's final-quotation form: visit fee (read-only — it is the fee the
 * customer agreed when booking), labor charge, and materials (each with
 * cost + receipt number/photo). Shows a live total and the commission
 * preview: commission is taken on service charges only, never materials.
 * The server recomputes everything; this preview is only a courtesy.
 *
 * Props: booking, commissionRate (percent|null), isRevision, onSent()
 */
function QuotationForm({ booking, commissionRate = null, isRevision = false, onSent }) {
  const [labor, setLabor] = useState('')
  const [materials, setMaterials] = useState([])
  const [note, setNote] = useState('')
  const [attempted, setAttempted] = useState(false)
  const { run, isBusy, error } = useAction(sendQuotation)

  const visitFee = toMoneyNumber(booking.agreed_visit_fee) ?? 0
  const laborValid = MONEY_RE.test(labor.trim())
  const materialsValid = materials.every(
    (item) => item.name.trim() && MONEY_RE.test(item.cost.trim())
  )
  const laborNumber = laborValid ? Number(labor) : 0
  const materialsTotal = materials.reduce(
    (sum, item) => sum + (MONEY_RE.test(item.cost.trim()) ? Number(item.cost) : 0),
    0
  )
  const total = Math.round((visitFee + laborNumber + materialsTotal) * 100) / 100
  const preview = previewCommission(visitFee + laborNumber, commissionRate)
  const canSubmit = laborValid && materialsValid && total > 0

  function updateMaterial(index, field, value) {
    setMaterials((current) =>
      current.map((item, position) => (position === index ? { ...item, [field]: value } : item))
    )
  }

  async function handleSubmit(event) {
    event.preventDefault()
    setAttempted(true)
    if (!canSubmit) return
    const result = await run({
      bookingId: booking.id,
      laborCharge: labor.trim(),
      materials: materials.map((item) => ({
        ...item,
        name: item.name.trim(),
        cost: item.cost.trim(),
      })),
      note: note.trim(),
    })
    if (result) {
      setLabor('')
      setMaterials([])
      setNote('')
      setAttempted(false)
      onSent?.(result)
    }
  }

  return (
    <form onSubmit={handleSubmit} noValidate className="mt-3 flex flex-col gap-3 rounded-[var(--radius-input)] border border-[var(--color-border)] p-3">
      <p className="text-sm font-semibold text-[var(--color-text)]">
        {isRevision ? 'Send a revised quotation' : 'Send your final quotation'}
      </p>

      <div className="flex items-center justify-between text-sm">
        <span className="text-[var(--color-text-muted)]">Visit / diagnosis fee (agreed at booking)</span>
        <span className="font-medium text-[var(--color-text)]">{formatMoney(visitFee) ?? '৳0'}</span>
      </div>

      <div>
        <label htmlFor={`labor-${booking.id}`} className="mb-1 block text-sm font-medium text-[var(--color-text)]">
          Labor charge (৳)
        </label>
        <Input
          id={`labor-${booking.id}`}
          inputMode="decimal"
          placeholder="e.g. 800"
          value={labor}
          invalid={attempted && !laborValid}
          disabled={isBusy}
          onChange={(event) => setLabor(sanitizeMoneyInput(event.target.value))}
        />
      </div>

      <div className="flex flex-col gap-2">
        <p className="text-sm font-medium text-[var(--color-text)]">Materials (kept separate, never commissioned)</p>
        {materials.map((item, index) => (
          <div key={index} className="grid gap-2 rounded-[var(--radius-input)] bg-[var(--color-bg)] p-2 sm:grid-cols-2">
            <Input placeholder="Material (e.g. MCB 32A)" value={item.name} disabled={isBusy}
              invalid={attempted && !item.name.trim()}
              onChange={(event) => updateMaterial(index, 'name', event.target.value)} />
            <Input inputMode="decimal" placeholder="Cost ৳" value={item.cost} disabled={isBusy}
              invalid={attempted && !MONEY_RE.test(item.cost.trim())}
              onChange={(event) => updateMaterial(index, 'cost', sanitizeMoneyInput(event.target.value))} />
            <Input placeholder="Shop / vendor (optional)" value={item.vendor} disabled={isBusy}
              onChange={(event) => updateMaterial(index, 'vendor', event.target.value)} />
            <Input placeholder="Receipt no. (optional)" value={item.receiptNumber} disabled={isBusy}
              onChange={(event) => updateMaterial(index, 'receiptNumber', event.target.value)} />
            <div className="flex items-center justify-between gap-2 sm:col-span-2">
              <input
                type="file"
                accept="image/*"
                disabled={isBusy}
                aria-label={`Receipt photo for material ${index + 1}`}
                className="min-w-0 flex-1 text-xs text-[var(--color-text-muted)]"
                onChange={(event) => updateMaterial(index, 'receiptFile', event.target.files?.[0] ?? null)}
              />
              <Button type="button" variant="secondary" size="sm" disabled={isBusy}
                onClick={() => setMaterials((current) => current.filter((_, position) => position !== index))}>
                <Trash2 className="h-3.5 w-3.5" /> Remove
              </Button>
            </div>
          </div>
        ))}
        {materials.length < MAX_MATERIALS ? (
          <Button type="button" variant="secondary" size="sm" className="self-start" disabled={isBusy}
            onClick={() => setMaterials((current) => [...current, emptyMaterial()])}>
            <Plus className="h-3.5 w-3.5" /> Add material
          </Button>
        ) : null}
      </div>

      <Textarea rows={2} placeholder="Note for the customer (optional)" value={note} disabled={isBusy}
        onChange={(event) => setNote(event.target.value)} />

      <div className="rounded-[var(--radius-input)] bg-[var(--color-bg)] p-2 text-sm">
        <div className="flex justify-between"><span className="text-[var(--color-text-muted)]">Customer pays</span>
          <span className="font-semibold text-[var(--color-text)]">{formatMoney(total) ?? '৳0'}</span></div>
        {preview ? (
          <p className="mt-1 text-xs text-[var(--color-text-muted)]">
            Commission {formatMoney(preview.commission)} on service charges ({formatMoney(visitFee + laborNumber)}) —
            materials excluded. You receive {formatMoney(Math.round((total - preview.commission) * 100) / 100)}.
          </p>
        ) : null}
      </div>

      {attempted && !canSubmit ? (
        <p role="alert" className="text-xs font-medium text-[var(--color-danger)]">
          Enter a labor charge, name and cost for every material, and make sure the total is above ৳0.
        </p>
      ) : null}
      {error ? <p role="alert" className="text-xs font-medium text-[var(--color-danger)]">{error}</p> : null}

      <Button type="submit" size="sm" className="self-start" disabled={isBusy}>
        {isBusy ? <Spinner /> : <Send className="h-3.5 w-3.5" />} {isRevision ? 'Send revision' : 'Send quotation'}
      </Button>
    </form>
  )
}

export { QuotationForm }

import { formatMoney, toMoneyNumber } from '@/lib/formatMoney'

/**
 * Hybrid pricing helpers (visit fee / hourly rate / starting price).
 * The API sends money as decimal strings ("500.00"); these turn them into
 * form-input text and display text.
 */

/** Keeps only digits and one dot, max 2 decimals — for controlled money inputs. */
export function sanitizeMoneyInput(raw) {
  const cleaned = String(raw ?? '').replace(/[^\d.]/g, '')
  const [whole, ...rest] = cleaned.split('.')
  if (rest.length === 0) return whole
  return `${whole}.${rest.join('').slice(0, 2)}`
}

/** "500.00" -> "500", null -> "" (for pre-filling an input). */
export function moneyToInput(value) {
  const amount = toMoneyNumber(value)
  if (amount === null) return ''
  return String(amount)
}

/** Display bits for a provider's advertised pricing; empty array if none advertised. */
export function pricingChips(provider) {
  const chips = []
  const visit = toMoneyNumber(provider?.visit_fee)
  if (visit !== null) {
    chips.push({ key: 'visit', label: visit === 0 ? 'Free visit' : `Visit ${formatMoney(visit)}` })
  }
  const starting = toMoneyNumber(provider?.starting_price)
  if (starting !== null) chips.push({ key: 'starting', label: `From ${formatMoney(starting)}` })
  const hourly = toMoneyNumber(provider?.hourly_rate)
  if (hourly !== null) chips.push({ key: 'hourly', label: `${formatMoney(hourly)}/hr` })
  return chips
}

export default { sanitizeMoneyInput, moneyToInput, pricingChips }

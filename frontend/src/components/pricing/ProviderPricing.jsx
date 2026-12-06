import { pricingChips } from '@/lib/pricing'

/**
 * A provider's advertised pricing as small chips (visit fee, "from"
 * price, hourly rate). Renders nothing when the provider hasn't
 * advertised anything, so cards without pricing look exactly as before.
 *
 *   <ProviderPricing provider={provider} />
 */
function ProviderPricing({ provider, className = '' }) {
  const chips = pricingChips(provider)
  if (chips.length === 0) return null

  return (
    <div className={`flex flex-wrap gap-1.5 ${className}`} aria-label="Pricing">
      {chips.map((chip) => (
        <span
          key={chip.key}
          className="rounded-full bg-[var(--color-secondary-tint)] px-2 py-0.5 text-[11px] font-semibold text-[var(--color-secondary)]"
        >
          {chip.label}
        </span>
      ))}
    </div>
  )
}

export { ProviderPricing }

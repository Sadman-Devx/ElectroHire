import { FormField } from '@/components/FormField'
import { Input } from '@/components/ui/input'
import { sanitizeMoneyInput } from '@/lib/pricing'

/**
 * Hybrid pricing inputs for the provider profile forms (setup + edit):
 * Visit fee, Hourly rate, Starting price. All optional.
 *
 * Props: values ({visitFee, hourlyRate, startingPrice}), errors (same
 * keys), shouldShow(field), onChange(field, value), onBlur(field), disabled.
 */
const FIELDS = [
  { key: 'visitFee', label: 'Visit fee (৳)', placeholder: 'e.g. 300 (0 = free visit)' },
  { key: 'hourlyRate', label: 'Hourly rate (৳)', placeholder: 'e.g. 400' },
  { key: 'startingPrice', label: 'Starting price (৳)', placeholder: 'e.g. 800' },
]

function PricingFields({ values, errors, shouldShow, onChange, onBlur, disabled }) {
  return (
    <fieldset className="flex flex-col gap-3 rounded-[var(--radius-input)] border border-[var(--color-border)] p-4">
      <legend className="px-1 text-sm font-semibold text-[var(--color-text)]">Your pricing</legend>
      <p className="text-xs text-[var(--color-text-muted)]">
        Shown to customers in the directory. The visit fee is fixed once a customer books you; the
        final price of a job is always the quotation the customer approves.
      </p>
      <div className="grid gap-4 sm:grid-cols-3">
        {FIELDS.map(({ key, label, placeholder }) => (
          <FormField
            key={key}
            id={key}
            label={label}
            error={shouldShow(key) ? errors[key] : null}
          >
            <Input
              id={key}
              inputMode="decimal"
              placeholder={placeholder}
              value={values[key]}
              invalid={Boolean(shouldShow(key) && errors[key])}
              onChange={(event) => onChange(key, sanitizeMoneyInput(event.target.value))}
              onBlur={() => onBlur(key)}
              disabled={disabled}
            />
          </FormField>
        ))}
      </div>
    </fieldset>
  )
}

export { PricingFields }

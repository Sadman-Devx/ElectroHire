# Hybrid Pricing/Quotation + Escrow-lite — change guide

All paths are relative to the repo root. Copy the folders over your project (same structure).
**New apps:** `backend/quotations/`, `backend/payments/`. Everything else is a full replacement of an existing file.

## Setup (in order)
```bash
cd backend
pip install -r ../requirements.txt          # no new packages
# add the new block from backend/.env.example to your .env (PAYMENT_*, QUOTATION_*, COMMISSION_ON_VISIT_FEE)
python manage.py migrate                    # providers 0002, bookings 0004, quotations 0001, payments 0001
python manage.py runserver
# auto-release sweep -- schedule every 5-10 min (cron/systemd), or run by hand:
python manage.py release_due_payments
```
Production: set `PAYMENT_WEBHOOK_SECRET`, use PostgreSQL (row locks are a no-op on SQLite), and replace the sandbox gateway (see below).

## Money rules implemented
| Rule | Where |
|---|---|
| Provider sets visit fee / hourly rate / starting price | `providers/models.py`, `serializers.py` |
| Pricing shown in directory + detail | `ProviderPricing.jsx` in `ProviderCard`, `ProviderProfileHeader` |
| Visit fee snapshotted at booking (provider can't raise it later) | `Booking.agreed_visit_fee` |
| Quotation = visit fee + labor + materials as separate lines; materials with cost + receipt no./photo | `quotations/` |
| Customer accept / reject; payment only after accept | `quotations/services.py`, `payments.initiate_payment` |
| Reject first quotation -> only visit fee charged (free visit -> booking cancelled) | `reject_quotation` |
| Revision > 20% above the FIRST approved total -> re-approval; <= 20% auto-approved | `send_quotation` |
| Commission on visit fee + labor only, never materials | `bookings/commission.py` |
| Pay -> HELD (wallet not credited) | `payments/services.py` |
| Release: customer confirm / auto after 24-48h / admin / dispute resolution | same |
| Dispute or report on provider -> payment frozen until admin resolves | `raise_dispute`, `open_disputes_for_report`, `reports/views.py` |
| Release credits Provider Wallet via existing `post_online_earning` (commission already deducted) | `_release_locked` |
| Refunds, cancellations, signed idempotent webhooks | `payments/services.py`, `gateways/` |
| No duplicate release / payment / commission | status gates + unique constraints + wallet unique line + pricing-drift check |

## Assumptions to confirm (easy to change)
1. **Visit fee counts as commissionable** (it is a service charge). Labor-only? set `COMMISSION_ON_VISIT_FEE=False`.
2. **Providers still enter an initial estimate when confirming** (unchanged, keeps your current flow/tests). Online payment requires an accepted quotation; cash still works without one.
3. **Pay before completion**: pay while booking is `confirmed`; provider marks completed; customer confirms or auto-release runs `PAYMENT_AUTO_RELEASE_HOURS` (clamped 24-48, default 48) after completion.
4. Price is **locked once a payment exists** (no revisions after that).
5. Refunds are possible only while money is held/disputed. Partial dispute split scales commission to what the provider keeps.
6. A customer reporting a provider freezes any payment they currently hold with that provider.

## IMPORTANT: there was no real gateway in the repo
Only the placeholder `mark_booking_paid_online` existed. I built a gateway layer plus a **sandbox gateway**
(HMAC-signed webhooks, replay window, dev-only "simulate payment" button/command). To go live write one subclass of
`payments/gateways/base.py::BaseGateway` for SSLCommerz/bKash/etc. (verify signature, normalise event, idempotent refund)
and register it in `gateways/__init__.py`. Nothing else changes.

## Manual test walkthrough
1. Provider: set pricing on profile; admin approves. Customer sees pricing in directory.
2. Customer books -> provider confirms with an estimate -> provider **Send final quotation** (add a material + receipt).
3. Customer accepts -> **Pay online** -> **Simulate successful payment** (status: Held; wallet unchanged).
4. Provider **Mark completed** -> customer **Confirm service** -> check provider wallet (`/api/wallet/`): total - commission(labor+visit).
5. Repeat but **Report a problem** -> Django admin > Payments > Disputes: release / refund / split.
6. Repeat and don't confirm; set `auto_release_at` in the past via admin shell, run `release_due_payments`.
7. Revision: quotation 1000 accepted; send 1150 (auto-approved) vs 1300 (needs approval).
8. Reject first quotation -> only visit fee is payable.
9. Webhook replay: `python manage.py simulate_payment_webhook <ref> --event-id evt_1` twice -> second is `duplicate`.

## Existing tests you may need to touch (I did NOT run any tests)
- `backend/providers/tests.py`: updated the list-keys assertion (3 new pricing keys). Included.
- Frontend: `MyBookingCard`/`ProviderBookingCard` now fetch quotations/payments for confirmed/completed bookings, and the
  provider's confirm label changed to "Initial estimate ...". Tests in `MyBookingsPage.test.jsx` / `ProviderBookingsPage.test.jsx`
  that use those states need the two new services mocked and the label updated.
- I only ran static checks: `manage.py check`, `makemigrations --check`, ESLint and `vite build` (all clean).

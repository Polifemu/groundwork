# Invoice approval process

## Purpose

This document describes the intended invoice approval process at Nordwind
Components. It is the SOP, not the event log: the log shows what actually happens.

## Steps

1. **Receive invoice** — email or supplier portal.
2. **Extract invoice data** — supplier, number, date, amount, PO, VAT, terms.
3. **Match with PO** — three-way match: invoice, purchase order, goods receipt.
4. **Resolve mismatch** — procurement contacts the requester or the supplier.
5. **Approve invoice** — cost-center manager; above **€5,000** a second approval.
6. **Schedule payment** — treasury includes the invoice in the next payment run.
7. **Archive** — retention is 10 years.

## SLAs

- Approval: **2 working days**.
- Mismatch resolution: **2 working days**.
- Payment: next payment run. Payment runs are **Tuesday and Thursday**.
- End-to-end target: 7 working days.

## Rules

- No payment without a successful three-way match and an approval.
- Invoices above €5,000 require two approvals.
- A mismatch is resolved by procurement, not by the AP clerk.
- Invoices older than 30 days are escalated.

# Seed data: source-system exports

The synthetic company arrives the way a mid-size customer's first integration often does: as files
exported from each system of record and dropped into a folder. `app/connectors/file_drop.py` maps
them into the canonical model (PRD §9), stamping every row with its source system, its ID there,
and the sync time. Every name, domain and number here is fictional. Email domains use the reserved
`.example` top-level domain.

```
exports/
  erp/        source_system = "erp"        US dates (MM/DD/YYYY), Y/N flags, "1,200" quantities
    contract_manufacturers.csv   cm_id, name, region, email_domains (optional, ";"-separated)
    vendors.csv                  vendor_id, vendor_name, region, on_time_pct, email_domains (";"-separated)
    items.csv                    part_number, description, single_source (Y/N), buy_responsibility (consigned / turnkey)
    approved_sources.csv         part_number, vendor_id, unit_price, lead_time_days, primary (Y/N)
    po_lines.csv                 po_number, vendor_id, ship_to_cm, order_date, line_no, part_number,
                                 qty_ordered, qty_received, unit_price, promised_date
    build_schedule.csv           work_order, product_sku, cm_id, qty, start_date,
                                 status (PLANNED / RELEASED / IN_PROCESS / COMPLETE / CANCELLED)
  plm/        source_system = "plm"
    bom.csv                      product_sku, product_name, part_number, qty_per
  cm/         source_system = "cm_report"  ISO dates
    inventory_report.csv         report_date, cm_id, part_number, on_hand, allocated
  contracts/  source_system = "manual"     procurement's onboarding sheet, keyed from signed agreements; ISO dates
    contract_terms.csv           term_id, vendor_id or cm_id, part_number (optional), term, value,
                                 document_title, document_ref, clause, effective_from, effective_to, entered_by
  inbox/      source_system = "email"
    *.eml                        one supplier message per file; Message-ID is the external ID
```

**External IDs** (what makes a re-sync update instead of duplicate):

| Canonical table | External ID |
|---|---|
| suppliers | vendor_id |
| contract_manufacturers | cm_id |
| parts | part_number |
| approved_sources | `part_number:vendor_id` |
| purchase_orders / po_lines | po_number / `po_number:line_no` |
| builds | work_order |
| products / boms | product_sku / `product_sku:part_number` |
| inventory | `cm_id:part_number` |
| messages | the email's Message-ID header |
| contract_terms | term_id |

**Generating and loading.** `make seed` writes `exports/` from `story.py` (the story core's
numbers) plus a background company generated with a fixed seed, and `exports/manifest.json`
listing every planted case and the records it touches. Same seed, same bytes: the exports are
committed, and a test fails if they drift from the generator. `make seed-load` loads them through
the connector, sets the simulation clock, and has a second person approve contract terms C1–C4
(C5 stays proposed). One PO row is planted with an unknown part, so the load report always shows
a rejection. The inbox is empty until the story messages and eval emails are accepted.

**Bad rows are rejected, not loaded:** a row that references an unknown part, vendor, CM or product, or
has an unreadable date or number, is skipped and listed in the load report with its file, row and
reason. The rest of the file still loads. This is how real connectors quarantine bad source data.

**Contract terms** load as *proposed*: a second person approves each one in the app before the agent can use it. The value is read by the term's type (a date, a number, or Y/N). If an approved term changes in a later sheet, its approval is withdrawn, the change is logged, and the load report lists it under `needs_reapproval`. Only terms and clause references are stored, never the documents.

**Attachments:** only file name, type and size are recorded. Contents are never stored (PRD §10).

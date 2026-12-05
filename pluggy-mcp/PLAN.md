# Build plan

Thin read-only tools over the Pluggy API. Tools deliver data; the model does the analysis.
No ledger contract, no categorisation, no deduplication, no server-side aggregation.

Status: **all ten tools are built.** Nine are verified against live data:
`list_connections`, `list_accounts`, `list_transactions`, `search_transactions`,
`list_credit_card_bills`, `list_investments`, `list_investment_transactions`, `list_loans`,
`list_categories`. The tenth, `ofx_transactions`, is verified only against fixtures, because
no OFX file exists here to test against — see the open items below and
[DESIGN.md §19](DESIGN.md). 556 tests pass, and `list_transactions` reconciles to the cent
against the raw API across every account and currency. The four questions at the bottom of
this file are answered, and what the build measured is recorded in [DESIGN.md](DESIGN.md)
§2, §5, §5a, §8, §10–§19.

## Scope of the first pass

Three tools, in this order, because they settle the output format every later tool follows:

1. `list_connections` — per-item status and freshness
2. `list_accounts` — accounts with balances
3. `list_transactions` — the statement, as TSV

Then, once the format is proven on real data: `search_transactions`,
`list_credit_card_bills`, `list_investments`, `list_investment_transactions`, `list_loans`,
`list_categories`, `ofx_transactions`. All of them are done.

Explicitly **not** building: `refresh_connection` (see DESIGN.md §4), `get_identity`
(PII into the context window, no analytical value), `list_connectors` (one connector exists).

## Milestones, with your checkpoints

Each checkpoint is a stop. I do not start the next milestone until you have looked.

### M0 — Scaffold. No tools.
- `pyproject.toml`, `uv.lock`, package layout
- `client.py`: auth (`clientId`/`clientSecret` → 2h `apiKey`), retry-once on 401, pagination,
  and the read-only allowlist carried over from the old server
- `config.py`: loads `items:` and nothing else
- Tests for the allowlist and the auth refresh, against a stubbed transport

**→ Checkpoint 0:** you run the allowlist tests and read `client.py`. This is the file that
makes the read-only guarantee true, so it is the one worth reading closely.

### M1 — `list_connections`
- `GET /items/{id}` per configured item
- Status table and the 48h staleness rule carried over from the old server
- Degraded-item banner on line 1 (DESIGN.md §6)

**→ Checkpoint 1:** you run it against your real items. This is the first call that needs
credentials, and the first proof the item ids in `config.yml` are right.

### M2 — `list_accounts` — done
- `GET /accounts?itemId=` across all items. The fan-out is **required**, not a choice:
  `/accounts` answers `400` without an `itemId`
- Columns: `account_id`, `item`, `name`, `type`, `subtype`, `currency`, `balance`
- Credit-card accounts also carry limit, available, closing and due dates, as sparse columns
  present only when a card is in the table
- Added from live data: a balance of exactly `0.00` is called out as possibly unreported. A
  MeuPluggy proxy passes transactions through without a balance, and it arrives as `0.00`
  rather than as missing, which is indistinguishable from an empty account

**→ Checkpoint 2:** you confirm every account you expect is present, and that the balances
match your banking apps. A missing account here means a product was not authorised.

### M3 — `list_transactions` — done
- `GET /v2/transactions` with cursor pagination
- Lean TSV projection (DESIGN.md §2), measured at 11–12x cheaper than raw JSON
- Default window 90 days when none given; `days` or `date_from`/`date_to`, never both
- Row ceiling with a visible truncation warning on line 1 (DESIGN.md §5), minus the real
  count, which `/v2` cursor endpoints do not return
- Not in the original plan, all three found in live data: direction as its own column because
  Pluggy's sign flips between cards and bank accounts (§10), a mixed-currency warning (§11),
  and the card-bill double-count stated in every footer (§13)

**→ Checkpoint 3:** the important one. You pick one closed credit-card bill and one month of
a checking account, and check the totals against the bank. If they do not reconcile, the
column set is wrong and we fix it before any other tool copies it.

Machine-side, this already passes: the tool's own TSV output was parsed back and compared
against sums computed independently from the raw API — 172 rows, 7 account/currency/direction
groups, **0 mismatches**. That proves the projection loses nothing, not that the figures match
your bank. The second half is yours.

## The four questions, as answered

**1. Language.** Python + `uv` + the `mcp` SDK, as recommended. One wrinkle found on the way:
the SDK is **v2.3.0**, where `MCPServer` replaced `FastMCP` and `FastMCP` is gone entirely.
`ToolAnnotations` takes snake_case fields, and **only `ToolError` carries its message to the
model** — every other exception arrives as a bare "Error executing tool", which would have
hidden exactly the setup mistakes the error text explains.

**2. Transaction columns.** Shipped close to the proposal, with one change the data forced:

```
date  account  flow  amount  currency  description  category
```

`flow` was not in the plan. It exists because Pluggy signs `amount` in opposite directions on
cards and bank accounts, so the proposed column set would have produced confidently wrong card
totals. `amount` is now always a magnitude and `flow` is `out` or `in`. See DESIGN.md §10 —
this is the one place the shipped format departs from the plan, and it is not cosmetic.

Sparse card columns, printed only when a row actually uses them:

```
purchase_date  installment
```

`transaction_id` is omitted by default behind an `ids: true` argument, as recommended.

**3. Row ceiling.** 800, overridable by `MCP_MAX_ROWS`, as recommended. The "leads with the
real count" half could not be delivered: `/v2` cursor endpoints return no `total`. What leads
instead is the range the shown rows actually cover, which is verifiable. DESIGN.md §5.

**4. Sequencing wrinkle.** Took the recommended option: **M3 shipped without the `bill`
column.** `list_credit_card_bills` has since landed, and it reversed the case for adding it.
The column existed to let a reader group transactions into statements; measured, that grouping
reproduces the bill total on none of 20 bills, so printing it would invite a sum that does not
work. The authoritative total lives in the bills tool. See DESIGN.md §14.

## Still open

- **`list_connections` shows `MeuPluggy` as the connector for every row**, because that is
  the connector in play. With two banks connected they are distinguishable only by UUID. Three
  options: add a `label:` per item in `config.yml`, derive a name from the accounts behind each
  item, or leave it.
- **Account labels truncate at 24 characters**, so `Nu Pagamentos S.A. - Instituição de
  Pagamento` renders as `Nu Pagamentos S.A. - Ins`. Unique and usable, but ugly.
- **The `.env` protection hook has a false positive.** It matches the literal `.env`, which
  also matches `os.environ`, so it blocks scripts that never touch credentials.
- **`ofx_transactions` has never been run on a real bank export.** It is the one tool in
  this project that broke the build's own rule of measuring before shipping, because no
  `.ofx` file exists here. Its fixtures were written from the OFX 1.0.2 spec and the
  documented Brazilian quirks, not captured from a bank. **Export one month from Santander or
  Nubank as OFX, drop it in `pluggy-mcp/statements/`, and reconcile it against
  `list_transactions` for the same period.** Until then a total from it is unreconciled, and
  the sign convention is the likeliest thing to be wrong.
- **63 of Pluggy's 130 categories never appear in this data.** `list_categories` returns the
  whole vocabulary because telling which ones occur would mean reading every transaction. A
  model can be filtered against reality by searching for a category and getting no rows, but
  nothing warns it in advance.
- **`list_investments` prints no `quantity` or unit price.** For fixed income they are
  internal bookkeeping that fails to reconcile with `balance` on 18 of 95 positions. An
  equities or ETF position would want them, and this portfolio has none to test against.
- **`list_loans` prints no payment releases and no warranty.** `payments.releases` is not
  the payment history — 6 of 17 contracts list fewer releases than `paidInstallments` claims,
  one reporting 25 paid against a single release — so a table of them would read as a
  complete history. The `warranties` block, which shows 10 contracts secured against FGTS,
  is left out as contract fine print rather than a figure; it may be worth a column later.
- **`list_investment_transactions` fans out one request per position**, 101 of them on this
  data, which took 5.8s concurrently. It is the most expensive tool here. An `investment_id`
  narrows it to one position, but there is no endpoint that answers for all of them.
- **`list_investment_transactions` cannot produce a realised return**, which was the reason
  it was on this list. The movements say when money moved; the cost basis has to come from
  `list_investments`. See DESIGN.md §17 for why, and treat "what did I earn on the positions
  I closed" as still unanswered.
- **No contract in this data is in arrears**, so `list_loans`' `past_due` column and the
  footer line that explains it are covered by tests only.
- **`search_transactions` never fires its `INCOMPLETE SCAN` warning on this data.** The
  deepest account holds 930 rows over the five-year maximum window, against a per-account
  read bound of 2,000, so the path is covered by tests only. It stays because the bound is a
  function of the row ceiling, which is configurable.

## Carried over from the old server

Worth salvaging rather than rewriting — all of it tested:

| From | What | Why |
|---|---|---|
| `client.py` | read-only allowlist + forbidden-substring check | the whole read-only guarantee |
| `client.py` | auth, 2h key TTL, retry-once on 401, pagination | already handles a key expiring mid-sync |
| `server.py` | `_STATUS_MEANING`, `_STALE_AFTER_HOURS` | encodes what each Pluggy status means for a sync |
| ~~`ofx.py`~~ | **nothing: it was never in this repository** | see below |

**Correction.** This table was written from memory of another project, and `ofx.py` has
never existed in this repository's git history. Nothing was salvaged: `src/pluggy_mcp/ofx.py`
is new code, written from the OFX 1.0.2 spec. The rows above it did carry over and are real.

Being dropped: `ledger.py` entirely (`COLUMNS`, `to_row`, `to_values`, `txn_id`, the category,
merchant and FX maps) and `test_contract_sync.py` with it.

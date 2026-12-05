# pluggy-mcp

Read-only MCP server over the [Pluggy](https://docs.pluggy.ai) API (Open Finance Brasil).
Thin tools that hand back your bank, card, investment and loan data; the model does the
analysis.

> **All ten tools work.** `ofx_transactions` is the only one not yet verified
> against a real bank export — see [DESIGN.md §19](DESIGN.md).
> Start with [PLAN.md](PLAN.md) for build order and the open questions,
> then [DESIGN.md](DESIGN.md) for the decisions and their reasoning.

## Tools

| Tool | What it gives you |
|---|---|
| `list_connections` ✅ | Per-connection status and data freshness |
| `list_accounts` ✅ | Checking, savings and credit-card accounts, with balances |
| `list_transactions` ✅ | The statement as TSV: posting date, direction, purchase date, installment |
| `search_transactions` ✅ | Search by text, amount range, category and direction, across accounts |
| `list_credit_card_bills` ✅ | Bills: due date, closing date, total, payments, finance charges |
| `list_investments` ✅ | Positions with balance, provisioned tax, index rate and maturity |
| `list_investment_transactions` ✅ | Purchases, withdrawals and tax, with when money moved |
| `list_loans` ✅ | Loans and financing: what is owed, the annual cost, the schedule |
| `list_categories` ✅ | Pluggy's category tree: the exact strings a category filter needs |
| `ofx_transactions` ✅ | An OFX statement file as TSV — needs no Pluggy account at all |

The first three settled the output format the rest follow. `list_credit_card_bills` was
pulled forward because a card's statement total cannot be derived from its transactions.
`search_transactions` filters in this process, because Pluggy has no search endpoint — see
[DESIGN.md §5a](DESIGN.md).

An investment `balance` is **net of the income tax the bank has provisioned**. The gain is
`balance + taxes - invested`; the obvious `balance - invested` understates it by the whole tax
column, measured at a fifth of the gain. And `rate` is a share of an index, not a return:
`100% CDI` tracks CDI, it does not pay 100%. See [DESIGN.md §15](DESIGN.md).

Those positions' movements will **not** give you a return. `invested` is the cost basis still
held, reduced in proportion to what was withdrawn, so summing the `BUY` rows of
`list_investment_transactions` and comparing them to a balance is wrong by every withdrawal
ever made — and 5 positions report withdrawals with no purchase at all. Take the gain from
`list_investments` and take only the timing from the movements. See
[DESIGN.md §17](DESIGN.md).

**A category filter never reaches that category's children.** A transaction carries one
category string, so searching `Taxes` returns *nothing* while 73 transactions sit under it,
and `Food and drinks` returns 2 against a subtree of 77. `list_categories` prints the tree
with each row's parent so the descendants can be asked for and added. The names are English
even on a Brazilian account. See [DESIGN.md §18](DESIGN.md).

`ofx_transactions` reads a file instead of the API, and it is the only thing here that touches
the filesystem. It reads `.ofx` and `.qfx` files inside one configured directory
(`pluggy-mcp/statements` by default) and nothing else: a name that climbs out of it, or any
other extension, is refused. Call it with no arguments to see what is there. **Its parser has
not been verified against a real bank export** — no OFX file existed in this project to test
against — so treat a total from it as unreconciled until one has been read. The sign
convention is the likeliest thing to be wrong, which is why it prints both `flow` and the
file's own `type` and warns when they disagree. See [DESIGN.md §19](DESIGN.md).

A loan's `totalRemainingAmount` is **not what is owed**: it sums the installments still
scheduled, interest included, and it is absent on revolving credit that does carry a balance.
`list_loans` reports the bank's own outstanding balance as `outstanding` and that schedule
separately. Every rate Pluggy returns is a fraction — a `CET` of `2.146577` is 214.66% a year
— and the periodicity it labels a rate with is wrong on some contracts. See
[DESIGN.md §16](DESIGN.md).

## Running it

```bash
uv sync
uv run pytest              # 556 tests, no credentials or network needed
uv run pluggy-mcp          # stdio server; it waits for a client, so this looks idle
```

Register it with Claude Code from this directory:

```bash
claude mcp add pluggy -- uv --directory /home/lorenzo/Workspace/Projects/finance-bro/pluggy-mcp run pluggy-mcp
```

Credentials come from a gitignored `.env`; see Setup below.

## Four things to know before using it

**Data is never fresher than about a day.** Meu Pluggy refreshes each connection every 24
hours, and nothing here can trigger a sync — a MeuPluggy proxy item cannot be updated through
the API. So "how much did I spend today" is not a question this can answer. See
[DESIGN.md §4](DESIGN.md).

**Nothing here can move money.** Pluggy's API can, and three independent layers make that
surface unreachable. See [DESIGN.md §3](DESIGN.md).

**A credit card's amounts are signed the opposite way from a bank account's.** In Pluggy's own
data a purchase is negative on a checking account and *positive* on a card, so adding the raw
column across both subtracts spending from spending. `list_transactions` therefore returns
`amount` as a magnitude and direction in a separate `flow` column: sum `amount` where
`flow = out` for spending, whatever the account. See [DESIGN.md §10](DESIGN.md).

**A card bill paid from a checking account appears twice** — once leaving the account, once as
the purchases on the card. Totals are per account, never blended. The same goes for currency:
a BRL card carries foreign purchases in their original currency and no exchange rate exists in
the data, so mixed-currency tables are flagged and never combined.
See [DESIGN.md §11](DESIGN.md) and [§13](DESIGN.md).

## Setup

Credentials never go in `config.yml`. Either export them, or put them in a
gitignored `.env`:

```bash
cp .env.example .env    # then fill in the two values
```

Read in this order, first one wins: real environment variables, then
`pluggy-mcp/.env`, then the repo root `.env`.

Prefer the `.env` for day-to-day use. A stdio server inherits the environment of
whatever launched it — the MCP client, not your shell — so `export` reaches it only
when the client was started from that same shell.

**`config.yml` is optional in the code and necessary in practice.**

```bash
cp config/config.example.yml config/config.yml
```

With no item ids the server asks Pluggy which connections the application has. On a personal
account that does not work, and it fails in the worst possible way: `GET /v2/items` answers
`200` with an **empty list** while the items exist and read fine one by one. Discovery sees
nothing and cannot tell that it is seeing nothing, so there is no error to report.

The practical consequence: **a bank you connect later is invisible with no warning** until you
add its `itemId` here. Copy each one from the Pluggy Dashboard under Applications → your
application → Connected Items. Pluggy issues one item per *bank*, not per account.

`list_connections` prints whether it read `config.yml` or discovered the items, so you can
always tell which of the two you are getting. Configured ids win over discovery, and the two
are never merged — a list here is also how you read *fewer* connections than you have.

Connecting a bank happens outside this server — creating an item is a write, and nothing here
can write. It is a four-step job done once per bank, in a browser: connect the banks at
[meu.pluggy.ai](https://meu.pluggy.ai), enable the **MeuPluggy** connector in the
[Dashboard](https://dashboard.pluggy.ai) under the *same* account, authorise it from
Applications → your application → Demo → Connect Account, then copy each `itemId` from
Connected Items.

If the Dashboard asks for your CPF and a bank approval at that third step, you picked your
bank's own connector instead of MeuPluggy. That is the mistake everyone makes once.

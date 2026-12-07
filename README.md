# mcp-pluggy

Read-only MCP server over the [Pluggy](https://docs.pluggy.ai) API (Open Finance Brasil).
Thin tools hand back your bank, card, investment and loan data; the model does the analysis.

> **All nine tools work**, each verified against live data.

## Tools

| Tool | What it gives you |
|---|---|
| `list_connections` | Per-connection status and data freshness |
| `list_accounts` | Checking, savings and credit-card accounts, with balances |
| `list_transactions` | The statement as TSV: posting date, direction, purchase date, installment |
| `search_transactions` | Search by text, amount range, category and direction, across accounts |
| `list_credit_card_bills` | Bills: due date, closing date, total, payments, finance charges |
| `list_investments` | Positions with balance, provisioned tax, index rate and maturity |
| `list_investment_transactions` | Purchases, withdrawals and tax, with when money moved |
| `list_loans` | Loans and financing: what is owed, the annual cost, the schedule |
| `list_categories` | Pluggy's category tree: the exact strings a category filter needs |

## Running it

```bash
uv sync
uv run pytest              # 498 tests, no credentials or network needed
uv run pluggy-mcp          # stdio server; it waits for a client, so this looks idle
```

Register it with Claude Code from this directory:

```bash
claude mcp add pluggy -- uv --directory /home/lorenzo/Workspace/Projects/AI/mcp-pluggy run pluggy-mcp
```

## Setup

Two files, both gitignored. Credentials never go in `config.yml`.

```bash
cp .env.example .env                              # the two credentials
cp config/config.example.yml config/config.yml    # one itemId per bank
```

`config.yml` is optional in the code and necessary in practice. With no item ids the server
asks Pluggy which connections exist, and on a personal account `GET /v2/items` answers `200`
with an **empty list** while those items read fine one by one — so a bank you connect later is
invisible, with no error, until you add its `itemId`.

## Before you trust a number

**Data is never fresher than about a day.** Meu Pluggy refreshes each connection every 24
hours, and nothing here can trigger a sync.

**Nothing here can move money.** Pluggy's API can; three independent layers make that surface
unreachable.

**A credit card's amounts are signed the opposite way from a bank account's.** In Pluggy's own
data a purchase is negative on a checking account and *positive* on a card, so adding the raw
column across both subtracts spending from spending.

![architecture](/docs/architecture.png)
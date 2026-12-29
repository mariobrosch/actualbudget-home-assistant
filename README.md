# Actual Budget integration for Home Assistant

Monitor your Actual Budget accounts and categories in Home Assistant and trigger
syncs from dashboards or automations. This standalone integration is based on
[jlvcm/ha-actualbudget](https://github.com/jlvcm/ha-actualbudget).

## Dashboard card

The integration includes a Dutch-language Lovelace card that follows the Home
Assistant theme. These browser screenshots use sample data and placeholder icons.

<p>
  <img src="docs/light.png" width="43%" alt="Light theme with balance, monthly spending, accounts and payments">
  <img src="docs/dark.png" width="43%" alt="The same dashboard in dark mode">
</p>

### Add the card

From v4.5.1 the integration loads the card automatically with a versioned URL.
No dashboard resource or YAML is required. After a HACS update, restart Home
Assistant if prompted and reopen the dashboard.

Choose **Edit dashboard → Add card → Actual Budget**. The card finds open
on-budget accounts, visible expense categories and summary sensors. Use the
visual editor to select a budget and hide individual rows or sections.
Save the card where you want it. The summary still covers the entire budget.

From v4.5.2, **Recent transactions** and **Upcoming payments** are enabled
by default, including upgrades from the previous integration defaults.
Entities you disabled yourself stay disabled. You can hide each section
independently in the editor. Hiding a section only changes the card.
Disable the entity in Home Assistant to stop exposing its details.

Their lists are excluded from Recorder but visible to users with live entity access.

The card shows the original account and category names from Actual.
Click the category heading to expand or collapse the list. The editor can
start it collapsed (`collapsed: true`) and hide categories where both
allocation and spending are zero (`hide_empty: true`). Both options default to off.

### Sync from the card

Select **Sync nu** to sync linked bank accounts and refresh the selected
budget. The button is disabled during sync and when the card cannot identify
a single budget. A failed request displays a message on the card.

**Laatste banksync** shows the last successful bank sync through this
integration, including scheduled runs, as relative time and local clock time.
The `last_bank_sync` attribute on the last sync sensor stores this timestamp.
Ordinary sensor refreshes and budget-only syncs leave it unchanged. After
upgrading, the card shows no recorded bank sync until the first successful run.
Keep the last sync sensor enabled for time and progress updates.

### Internal transfers

From v4.5.4 the card shows a linked transfer between open budget accounts
once, with a neutral amount and the direction **Checking → Savings**.
Select **Verberg interne overboekingen** in the editor or set
`hide_transfers: true` to show the latest five other entries when available.
The sensor provides both lists in `recent_transactions` and `without_transfers`.

Both entries must link back to each other in Actual, have opposite amounts
and belong to different accounts. Matching dates or payees alone are insufficient.
Two positive deposits stay separate. Check the account registers in Actual
if they look duplicated. The integration does not edit or delete those entries.
Linked internal transfers are excluded from budget income and spending totals.

### Checking possible duplicates

From v4.5.5, **Mogelijk dubbel** flags recent entries on the same account
with the same nonempty import ID or matching date, signed amount and payee
(including missing payees). The check covers the two recent lists and linked
transfer sides. Legitimate repeated payments can match. No records are changed.

In **Developer Tools → States**, inspect the recent transactions sensor.
Each entry shows `transaction_id` (Actual record), `imported_id` (bank reference,
if available), `transferred_id` (linked transaction, if present) and
`possible_duplicate`. For a combined transfer the IDs refer to the displayed
side. Compare these privately with the account register before editing anything.
Users with access to the live sensor can see these identifiers.

### Optional manual configuration

Existing v4.5.0 cards continue to work. A previously added JavaScript resource
is redundant and can be left in place. To specify individual sensors in YAML,
replace the example IDs below with entities from one budget.

```yaml
type: custom:actualbudget-card
accounts:
  - sensor.betaalrekening
  - sensor.spaarrekening
categories:
  - sensor.budget_boodschappen
  - sensor.budget_vervoer
  - sensor.budget_vrije_tijd
balance: sensor.total_balance
budget: sensor.monthly_budget
spending: sensor.monthly_spending
forecast: sensor.month_end_balance
transactions: sensor.recent_transactions
payments: sensor.upcoming_payments
names:
  sensor.budget_boodschappen: Boodschappen
  sensor.budget_vervoer: Vervoer
  sensor.budget_vrije_tijd: Vrije tijd
```

For manual selection, specify `accounts` and `categories`. Tap a row to inspect the entity.
Omit optional feeds to hide them. Without the summary sensors the card totals
the selected rows. With them the header covers the whole budget.

| Sensor | Scope |
| --- | --- |
| Total balance | Sum of open, on-budget account registers |
| Monthly budget | Allocations to visible expense categories this month, excluding carryover |
| Monthly spending | Net categorized spending in those categories. Attributes include daily totals, the full previous month and the difference |
| Monthly remaining | Monthly budget minus monthly spending |
| Recent transactions | Up to five latest posted entries through today on open budget accounts, including transfers. Splits appear once |
| Upcoming payments | Fixed, signed payments and receipts for the next 31 days, including today |
| Month end balance | Total balance plus those scheduled amounts through month end |

The forecast is an estimate. It assumes fixed amounts with a specific open
budget account and a supported one-time or recurring date. Internal transfers,
variable amounts and unscheduled spending are excluded from the projection.
A matching schedule ID and date suppress an already booked occurrence.
An early or late posting may therefore be counted twice. The comparison uses
the entire previous month, even partway through the current month.

## Install or update

### Marketplace

1. In Home Assistant, open **Marketplace** and add
   `https://github.com/mariobrosch/actualbudget-home-assistant` as a custom repository
   in the **Integration** category.
2. Download the [latest release](https://github.com/mariobrosch/actualbudget-home-assistant/releases/latest)
   and restart Home Assistant when prompted.
3. For a new setup, go to **Settings → Devices & services → Add integration** and
   search for **Actual Budget**. Install later releases from the same Marketplace
   repository.

### Migrate from the original repository

Both repositories use the `actualbudget` integration domain and the same component
directory. Back up your Home Assistant configuration and switch the Marketplace
update source before installing from this repository. Leave the existing **Actual
Budget** entry in **Devices & services** in place. If Marketplace requires
uninstalling the old repository, that operation removes the shared component
files. Install the replacement before restarting Home Assistant.

The first refresh after upgrading from the shared-cache version downloads a
fresh local copy of each configured budget.

### Manual installation

Download a tagged release and copy its `custom_components/actualbudget` directory
into the `custom_components` directory in your Home Assistant configuration.
Restart Home Assistant. Install updates manually the same way, using a tagged
release from this repository.

## Configure a budget

| Field | Required | Value |
| --- | --- | --- |
| Endpoint | Yes | Base URL of your Actual Budget server, reachable from Home Assistant |
| Authentication method | Yes | Password or budget-scoped API key |
| Password | With Password | Actual Budget server password |
| API key | With API key | Key for this budget from Actual Budget 26.12 or later |
| File | Yes | Budget file ID, sync ID, or unique file name |
| Encryption password | If enabled | Password for the budget's end-to-end encryption |
| Unit | Yes | Monetary unit for the sensors, such as `EUR` |
| Entity prefix | Optional | Prefix for the entities created by this entry |
| Certificate | Optional | Path to a custom TLS certificate accessible to Home Assistant |
| Skip certificate validation | Optional | Off by default. Keep it off for normally trusted HTTPS servers |

Add a separate entry for each budget. Each entry has its own local SQLite cache.

### API keys and OpenID

In Actual Budget, open the budget and go to **Settings → General → Security →
API keys → Add key**. Create a key for that budget, then select **API key** in
the Home Assistant setup form. This works with OpenID-enabled Actual servers,
including servers that disallow password login for API clients. Home Assistant
uses the key directly. For shared bank connections, enable the key's shared bank
sync permission if you use the bank-sync action. [Actual Budget API key documentation](https://actualbudget.org/docs/api/#api-keys)

Existing entries continue to use their saved passwords. To switch methods,
rotate a key, or change the server URL, open the existing entry's menu under
**Settings → Devices & services → Actual Budget** and select **Reconfigure**.
Home Assistant tests the new connection before saving it. Keep the same budget
when moving an entry to a new URL so its entities continue to represent it.

## Sensors and actions

| Entity | What it shows |
| --- | --- |
| Account balance | Current balance with closed and off-budget attributes |
| Category balance | Remaining balance with current and previous month allocation and spending |
| Tracking Budget summaries | Monthly income, monthly expenses, and projected savings for Tracking Budgets |
| Uncategorized transactions | Count of transactions that still need a category |
| Last sync | Time of the last successful refresh |
| Server version | Version reported by the connected Actual server |
| Connection problem | Whether the most recent refresh failed, with diagnostics such as the error category and last attempt |

Use `actualbudget.budget_sync` to pull the latest budget and refresh sensors.
Use `actualbudget.bank_sync` to trigger bank sync for linked accounts and then
refresh the sensors. Both actions take the Actual Budget config entry as
`config_entry_id`. New accounts and categories appear after a successful refresh.

### Bank sync compatibility

The integration connects directly to Actual Server through `actualpy`.
No separate Actual HTTP API container is required. Budget sync downloads
the budget. Bank sync also contacts the linked providers through Actual Server.

Version 4.5.3 accepts ISO 20022 balance codes such as `ITAV` (interim available)
and `CLBD` (closing booked). Existing amounts and transaction data are unchanged.
Unknown balance types still fail validation. Bank sync errors are reported
without including raw bank responses. After updating, restart Home Assistant
and run **Developer Tools → Actions → actualbudget.bank_sync** to retry.

### Protect and repair internal transfers

From v4.5.6, bank sync preserves linked transfer payees and skips rule processing
for already linked transactions. Ordinary unlinked imports still run rules.
If the target account already has an opposite entry on the same date, the
integration skips the transfer rule, including any other actions in that rule.
Review these entries in Actual. Matching amounts alone do not establish a link.
This protection covers bank sync initiated by this integration.

Upgrading never removes existing entries. To review a suspected extra credit,
pause automatic bank sync and avoid concurrent edits. As a Home Assistant
administrator, open **Developer Tools → Actions**.

1. Run `actualbudget.check_duplicate_transfers` for the budget. This read-only
   check scans the full history for one-way transfer links. It cannot identify
   every kind of duplicate. The response includes account, date, amount, IDs
   and eligibility for each finding.
2. Compare the finding against your bank register and verify the proposed
   `balance_change`. A duplicate credit of 100 should show a change of -100.
   If anything is unclear or `repairable` is false, review in Actual instead.
3. To remove **one** verified orphan, run `actualbudget.repair_duplicate_transfer`
   for the same budget. Copy `transaction_id` and `confirmation` from that
   finding and enable **Confirm removal**. Do not enter `kept_id` or
   `transferred_id`. The action rechecks a fresh copy before marking the
   orphan deleted in Actual. It refuses imported, reconciled, split or
   referenced copies and requires a matching reciprocal pair.
4. Recheck the balance and run the scan again before resuming automatic sync.
   If a network error interrupts a repair, check the result before retrying.

### Automatic bank sync

Open **Settings → Devices & services → Actual Budget → Configure** and select
an **Automatic bank sync** interval for that budget. It is off by default.
Choose 15 or 30 minutes, 1, 2, 6 or 12 hours, or once a day. Choose an interval
that fits your bank provider's rate limits. The first automatic sync runs
after the selected interval. Manual sync remains available. A scheduled sync
skips its turn if a sync or write for the same budget is already in progress.

### Write actions

Each write targets the budget selected by `config_entry_id`. Amounts are in
major currency units with up to two decimals. Transaction expenses use negative
amounts. Use an existing account or category name, or its ID if names are
ambiguous.

```yaml
action: actualbudget.add_transaction
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
  account: Checking
  date: "2026-12-27"
  amount: -12.34
  payee: Grocery store
  category: Groceries
  imported_id: home-assistant-groceries-2026-12-27
```

`actualbudget.import_transactions` takes a `transactions` list with the same
transaction fields. Supply a stable `imported_id` for retries. An exact match on
the same account is skipped and returned in the optional response. A transaction
without an import ID is added on every call. Write actions accept the optional
Home Assistant action response and refresh the sensors after a successful write.

```yaml
action: actualbudget.set_budget
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
  category: Groceries
  amount: 350
  months:
    - "2027-01"
    - "2027-02"
```

`set_budget` replaces the category allocation for each specified month in an
Envelope or Tracking Budget. Existing carryover settings are preserved.

## Upstream coverage

- Included: [balance fixes](https://github.com/jlvcm/ha-actualbudget/pull/66),
  [uncategorized count](https://github.com/jlvcm/ha-actualbudget/pull/45),
  [server version](https://github.com/jlvcm/ha-actualbudget/issues/48),
  [Tracking Budget monthly summaries](https://github.com/jlvcm/ha-actualbudget/issues/34),
  and [Spanish](https://github.com/jlvcm/ha-actualbudget/pull/71) and
  [Basque](https://github.com/jlvcm/ha-actualbudget/pull/72) translations.
- Partially included: [connection diagnostics](https://github.com/jlvcm/ha-actualbudget/pull/70).
- Included: [API-key authentication for Actual/OpenID servers](https://github.com/jlvcm/ha-actualbudget/issues/69).
- Included from [the write-action proposal](https://github.com/jlvcm/ha-actualbudget/pull/61):
  adding and importing transactions and setting monthly category allocations.
- For [missing entities](https://github.com/jlvcm/ha-actualbudget/issues/44),
  [SQLite cache collisions](https://github.com/jlvcm/ha-actualbudget/issues/30),
  and [unavailable sensors](https://github.com/jlvcm/ha-actualbudget/issues/32),
  this integration includes targeted fixes for reproduced failure paths.
  The original reports have not all been reproduced in full.

Report issues in [this repository](https://github.com/mariobrosch/actualbudget-home-assistant/issues).
Include your Home Assistant, Actual Budget server, and integration versions.
Remove credentials and personal budget details from any logs or examples.

# Actual Budget integration for Home Assistant

This custom integration exposes Actual Budget balances in Home Assistant. It is based on [jlvcm/ha-actualbudget](https://github.com/jlvcm/ha-actualbudget).

Note: It's a work in progress, it should work but it may have some bugs and breaking changes.

# Features

- Gets all accounts balance and set it as sensors
- Gets all budgets and set the current month as sensors (last month and total are set as extra attributes)

The integration also exposes the server version, a connection problem sensor,
and a count of uncategorized transactions. Tracking Budget files additionally
show monthly income, monthly expenses, and projected savings. The connection
sensor remains available during failed refreshes and reports the last attempt,
error category, and reconnect count.

Each configured budget stores a separate local sync cache. On the first load
after upgrading from a shared-cache version, the integration downloads a fresh
copy of the budget.

# Installation

1. Clone this repository and copy `custom_components/actualbudget` into the `custom_components` directory in your Home Assistant configuration directory.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and search for **Actual Budget**.

# Configuration

1. Go to Configuration -> Integrations
2. Click on the "+" button
3. Search for `Actual Budget`
4. Enter the needed information

| Setting       | Required | Description |
| ------------- | --------- | ----------- |
| Endpoint      | Yes       | The endpoint of the Actual Budget API |
| Password      | Yes       | The password of the Actual Budget API |
| Encrypt Password | No    | The password to decrypt the Actual Budget file (if set) |
| File          | Yes       | The file id of the Actual Budget file |
| Cert          | No        | The certificate to use for the connection, you can set it as 'SKIP' to ignore certificate validation|

Example:

```
Endpoint: https://localhost:5001
Password: password
Encrypt Password: ''
File: ab7c8d8e-048b-41b1-a9cf-13f0679edc0b
Cert: 'SKIP'
```

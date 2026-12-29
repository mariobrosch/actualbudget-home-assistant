"""Compatibility with banks returning ISO 20022 balance codes."""

from datetime import date

from actual import Actual
from actual.api.models import BankSyncResponseDTO, Endpoints
from actual.exceptions import ActualBankSyncError, ActualInvalidOperationError, AuthorizationError
from pydantic import ValidationError
from requests.exceptions import HTTPError, RequestException

BALANCE_TYPES = {
    "CLAV": "closingAvailable",
    "CLBD": "closingBooked",
    "XPCD": "expected",
    "FWAV": "forwardAvailable",
    "ITAV": "interimAvailable",
    "ITBD": "interimBooked",
    "INFO": "information",
    "OPAV": "openingAvailable",
    "OPBD": "openingBooked",
    "PRCD": "previouslyClosedBooked",
}


class BankCompatibleActual(Actual):
    """Keep actualpy's session and validator, adapting only transaction responses."""

    def bank_sync_transactions(
        self, bank_sync: str, account_id: str, start_date: date, requisition_id: str | None = None
    ):
        # actualpy 0.21 validates inside this method, before the caller gets the data.
        if bank_sync == "gocardless" and requisition_id is None:
            raise ActualInvalidOperationError("GoCardless requires a requisition ID")
        endpoint = Endpoints.BANK_SYNC_TRANSACTIONS.value.format(bank_sync=bank_sync)
        payload = {"accountId": account_id, "startDate": start_date.isoformat()}
        if requisition_id:
            payload["requisitionId"] = requisition_id
        response = self._requests_session.post(f"{self.api_url}/{endpoint}", json=payload)
        response.raise_for_status()
        body = response.json()
        data = body.get("data") if isinstance(body, dict) else None
        if isinstance(data, dict) and isinstance(data.get("balances"), list):
            for balance in data["balances"]:
                code = balance.get("balanceType") if isinstance(balance, dict) else None
                if isinstance(code, str) and code in BALANCE_TYPES:
                    balance["balanceType"] = BALANCE_TYPES[code]
        return BankSyncResponseDTO.validate_python(body)


def sync_error(exc: Exception) -> str:
    """Explain failures without logging raw responses, amounts or credentials."""
    if isinstance(exc, ValidationError):
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        if any(e["loc"][-1:] == ("balanceType",) for e in errors):
            return "Bank sync failed. The bank returned an unsupported balance type."
        return "Bank sync failed. The bank response has an unexpected format."
    if isinstance(exc, HTTPError) and exc.response is not None:
        if exc.response.status_code not in (401, 403):
            return f"Bank sync failed. The server returned HTTP {exc.response.status_code}."
    if isinstance(exc, (AuthorizationError, HTTPError)):
        return "Bank sync denied. Check your credentials and shared bank sync permission."
    if isinstance(exc, RequestException):
        return "Bank sync failed. Check the connection to Actual Server."
    if isinstance(exc, ActualBankSyncError):
        return "The bank provider rejected the sync. Check the bank connection in Actual."
    return f"Bank sync failed ({type(exc).__name__}). Check the bank connection in Actual."

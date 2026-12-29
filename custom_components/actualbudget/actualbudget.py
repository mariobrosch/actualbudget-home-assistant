"""API to ActualBudget."""

from __future__ import annotations

import datetime
import logging
import pathlib
import threading
from tempfile import TemporaryDirectory
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

from homeassistant.exceptions import HomeAssistantError
from actual.exceptions import (
    ActualError,
    AuthorizationError,
    InvalidFile,
    InvalidZipFile,
    UnknownFileId,
)
from requests.exceptions import ConnectionError, HTTPError, RequestException, SSLError
from sqlalchemy.exc import DBAPIError

from .bank_sync import BankCompatibleActual as Actual, sync_error
from .transfers import check_transfers, sync_bank
from .balances import BudgetData, read_balances
from .const import (
    AUTH_API_KEY,
    AUTH_PASSWORD,
    CONFIG_API_KEY,
    CONFIG_AUTH_METHOD,
    CONFIG_CERT,
    CONFIG_ENCRYPT_PASSWORD,
    CONFIG_ENDPOINT,
    CONFIG_FILE,
    CONFIG_PASSWORD,
    CONFIG_SKIP_VALIDATE_CERT,
    CONFIG_SOURCE_ID,
)

_LOGGER = logging.getLogger(__name__)

SESSION_TIMEOUT = datetime.timedelta(minutes=30)


def resolve_cert(data: Mapping[str, Any]) -> str | bool | None:
    """Translate config entry data into actualpy's ``cert`` argument.

    ``False`` disables certificate verification, a string is a path to a
    custom certificate, and ``None`` keeps the default verification.
    Typing ``SKIP`` in the certificate field is kept as a legacy way to
    disable verification.
    """
    cert = (data.get(CONFIG_CERT) or "").strip()
    if data.get(CONFIG_SKIP_VALIDATE_CERT) or cert.upper() == "SKIP":
        return False
    return cert or None


def source_id(data: Mapping[str, Any]) -> str:
    """Return the identity used by existing account and budget sensors."""
    if CONFIG_SOURCE_ID in data:
        return data[CONFIG_SOURCE_ID]
    parsed = urlparse(data[CONFIG_ENDPOINT])
    return f"{parsed.hostname}_{parsed.port}_{data[CONFIG_FILE]}"


def classify_error(error: Exception) -> str:
    """Map client exceptions to config-flow and diagnostic error codes."""
    if isinstance(error, SSLError):
        return "failed_ssl"
    if isinstance(error, ConnectionError):
        return "failed_connection"
    if isinstance(error, AuthorizationError) or (
        isinstance(error, HTTPError)
        and error.response is not None
        and error.response.status_code in {401, 403}
    ):
        return "failed_auth"
    if isinstance(error, (UnknownFileId, InvalidFile, InvalidZipFile)):
        return "failed_file"
    return "failed_unknown"


class ActualBudget:
    """Interface to an Actual Budget server.

    All blocking operations must run in the executor via hass.async_add_executor_job.
    A reentrant lock serializes access to the Actual session so concurrent
    refreshes (e.g. poll + manual sync) don't corrupt SQLAlchemy state.
    """

    def __init__(
        self, hass, endpoint, password, file, cert, encrypt_password, *,
        entry_id=None, api_key=None,
    ):
        self.hass = hass
        self.endpoint = endpoint
        self.password = password
        self.api_key = api_key
        self.file = file
        self.cert = cert
        self.encrypt_password = encrypt_password
        self.actual: Actual | None = None
        self.entry_id = entry_id
        self.session_started_at = datetime.datetime.now()
        self._session_count = 0
        self._lock = threading.RLock()

    @classmethod
    def from_config(cls, hass, data: Mapping[str, Any], *, entry_id=None):
        """Use legacy password credentials when no auth method is stored."""
        use_key = data.get(CONFIG_AUTH_METHOD, AUTH_PASSWORD) == AUTH_API_KEY
        return cls(
            hass,
            data[CONFIG_ENDPOINT],
            None if use_key else data.get(CONFIG_PASSWORD),
            data[CONFIG_FILE],
            resolve_cert(data),
            data.get(CONFIG_ENCRYPT_PASSWORD) or None,
            entry_id=entry_id,
            api_key=data.get(CONFIG_API_KEY) if use_key else None,
        )

    def _ensure_session(self):
        """Return a valid Actual session, creating one if needed.

        Caller must already hold self._lock.
        """
        now = datetime.datetime.now()
        if self.actual and self.session_started_at + SESSION_TIMEOUT < now:
            self._close_session()

        if self.actual:
            try:
                result = self.actual.validate()
                if not result.data.validated:
                    raise RuntimeError("Session not validated")
            except Exception as err:
                _LOGGER.warning("Existing Actual session invalid, reconnecting: %s", err)
                self._close_session()

        if not self.actual:
            self.actual = self._create_session()
            self.session_started_at = now
            self._session_count += 1

        return self.actual.session

    @property
    def reconnect_count(self) -> int:
        return max(0, self._session_count - 1)

    def _close_session(self) -> None:
        """Dispose of the cached session while holding the session lock."""
        actual, self.actual = self.actual, None
        if actual is not None:
            try:
                actual.__exit__(None, None, None)
            except Exception:
                _LOGGER.exception("Error closing Actual session")

    async def close(self) -> None:
        """Release resources when the config entry is unloaded."""
        await self.hass.async_add_executor_job(self._close_sync)

    def _close_sync(self) -> None:
        with self._lock:
            self._close_session()

    def _create_session(self, test_directory: str | None = None) -> Actual:
        actual = Actual(
            base_url=self.endpoint,
            password=self.password,
            token=self.api_key,
            cert=self.cert,
            encryption_password=self.encrypt_password,
            file=self.file,
        )
        if test_directory is None:
            actual._data_dir = (
                pathlib.Path(self.hass.config.path("actualbudget"))
                / "entries" / self.entry_id / str(actual._file.file_id)
            )
        else:
            actual._data_dir = pathlib.Path(test_directory)

        try:
            actual.__enter__()
            if not actual.validate().data.validated:
                raise AuthorizationError("Session not validated")
        except Exception:
            try:
                actual.__exit__(None, None, None)
            except Exception:
                _LOGGER.exception("Error closing a failed Actual session")
            raise
        return actual

    # -- bulk fetch ---------------------------------------------------------

    async def fetch_all(self) -> BudgetData:
        """Fetch all accounts and budgets in a single session lock acquisition."""
        return await self.hass.async_add_executor_job(self._fetch_all_sync)

    def _fetch_all_sync(self) -> BudgetData:
        with self._lock:
            session = self._ensure_session()
            try:
                data = read_balances(session, datetime.date.today())
            except DBAPIError:
                self._close_session()
                raise
            try:
                build = self.actual.info().build
                if build is not None:
                    data.server_version = build.version or None
            except (ActualError, RequestException, ValueError) as err:
                _LOGGER.debug("Could not read the Actual server version: %s", err)
            return data

    # -- sync actions -------------------------------------------------------

    async def run_bank_sync(self) -> None:
        """Trigger a bank sync on the Actual server and commit."""
        try:
            await self.hass.async_add_executor_job(self._run_bank_sync)
        except Exception as exc:
            raise HomeAssistantError(sync_error(exc)) from None

    def _run_bank_sync(self) -> None:
        with self._lock:
            self._ensure_session()
            self.actual.sync()
            try:
                sync_bank(self.actual)
                self.actual.commit()
            except Exception:
                self._close_session()
                raise

    async def run_budget_sync(self) -> None:
        """Pull latest budget file from the server."""
        await self.hass.async_add_executor_job(self._run_budget_sync)

    def _run_budget_sync(self) -> None:
        with self._lock:
            self._ensure_session()
            self.actual.sync()

    async def write(self, operation, *args) -> dict:
        """Apply and sync a write using a disposable copy of the budget."""
        return await self.hass.async_add_executor_job(self._write_sync, operation, args)

    def _write_sync(self, operation, args) -> dict:
        with self._lock, TemporaryDirectory(prefix="ha-actualbudget-write-") as directory:
            actual = self._create_session(directory)
            try:
                if not actual._file.group_id:
                    raise InvalidFile("The Actual budget does not have a sync ID")
                response = operation(actual.session, *args)
                if operation is not check_transfers:
                    actual.commit()
            finally:
                try:
                    actual.__exit__(None, None, None)
                finally:
                    # A failed network commit may already have reached the server.
                    self._close_session()
            return response

    # -- connection test ----------------------------------------------------

    async def test_connection(self):
        return await self.hass.async_add_executor_job(self._test_connection_sync)

    def _test_connection_sync(self):
        try:
            with TemporaryDirectory(prefix="ha-actualbudget-") as directory:
                actual = self._create_session(directory)
                actual.__exit__(None, None, None)
        except (ActualError, RequestException, ValueError) as err:
            return classify_error(err)
        return None

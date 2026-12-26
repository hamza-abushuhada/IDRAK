from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable


@dataclass
class Capabilities:
    initial_import: bool = False
    incremental: bool = False
    webhook: bool = False
    refunds: bool = False
    inventory: bool = False
    secure_submit: bool = False
    file_import: bool = False

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


@dataclass
class AdapterContext:
    org_id: str
    config: dict = field(default_factory=dict)
    cursor: dict = field(default_factory=dict)
    retry: list = field(default_factory=list)


class POSAdapter:
    provider_code: str = "base"
    display_name: str = "POS adapter"
    capabilities: Capabilities = Capabilities()
    implemented: bool = False

    def initial_events(self, ctx: AdapterContext) -> Iterable:
        raise NotImplementedError

    def fetch_changes(self, ctx: AdapterContext) -> tuple[list, dict]:
        raise NotImplementedError

    def verify_webhook(self, headers: dict, body: bytes, secret: str) -> bool:
        raise NotImplementedError("webhook verification must be implemented per vendor")


class PushedAdapter(POSAdapter):
    implemented = True

    def fetch_changes(self, ctx):
        return [], {}


class StoreApiAdapter(PushedAdapter):
    provider_code = "store_api"
    display_name = "Your website"
    capabilities = Capabilities(webhook=True, refunds=True, inventory=True)


class FolderAdapter(PushedAdapter):
    provider_code = "file_export"
    display_name = "Cashier on this computer"
    capabilities = Capabilities(refunds=True, file_import=True)


class SourceAuthError(Exception):
    pass

class SourceTemporaryError(Exception):
    pass

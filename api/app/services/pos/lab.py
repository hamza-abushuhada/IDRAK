from __future__ import annotations

import hashlib
import hmac
import json
import urllib.request
from decimal import Decimal

from . import adapter, model

DEFAULT_BASE_URL = "http://127.0.0.1:8765"
DEFAULT_SECRET = "idrak-local-demo-only-secret"
DEFAULT_BRANCH = "متجر التجربة"

_PAYMENT_MAP = {"cash": "cash", "card": "card", "demo_card": "online", "cash_on_delivery": "cash"}


def _norm_ts(value: str) -> str:
    return (value or "").replace("Z", "+00:00")


def map_payload(payload: dict, branch: str = DEFAULT_BRANCH) -> "model.Event | None":
    etype = payload.get("event_type")
    if etype in ("sale.created", "sale.updated"):
        order = payload.get("order") or {}
        status = order.get("status")
        external_id = order.get("external_id")
        rev = str(order.get("revision", "1"))
        invoice = external_id
        if status == "completed":
            ev_type, sale_status = model.EVENT_SALE, "completed"
        elif status == "refunded":
            ev_type, sale_status = model.EVENT_REFUND, "returned"
            external_id = f"{external_id}:refund"
        else:
            return None
        lines = []
        for it in (order.get("items") or []):
            lines.append(model.SaleLine(
                product=model.ProductRef(name=it.get("name") or it.get("sku"), sku=it.get("sku")),
                quantity=Decimal(str(it.get("quantity", 0))),
                unit_price=Decimal(str(it.get("unit_price", "0"))),
                unit_cost=Decimal("0")))
        sale = model.Sale(
            external_id=external_id, invoice_number=invoice,
            occurred_at=_norm_ts(order.get("updated_at") or payload.get("occurred_at") or ""),
            lines=lines, branch=branch, cashier=None,
            payment_method=_PAYMENT_MAP.get(order.get("payment_method"), "cash"),
            status=sale_status)
        return model.Event(type=ev_type, external_id=external_id,
                           occurred_at=sale.occurred_at, payload=sale, version=rev)
    if etype == "inventory.updated":
        inv = payload.get("inventory") or {}
        sku = inv.get("sku")
        ext = f"inv:{sku}"
        when = _norm_ts(payload.get("occurred_at") or "")
        return model.Event(
            type=model.EVENT_INVENTORY, external_id=ext, occurred_at=when,
            version=str(payload.get("source_sequence", "")),
            payload=model.InventoryMovement(
                external_id=ext, product=model.ProductRef(name=sku, sku=sku),
                branch=branch, delta=Decimal(str(inv.get("on_hand", 0))),
                occurred_at=when, reason="lab_inventory", absolute=True))
    return None


class _LabAdapter(adapter.POSAdapter):
    channel = "pos"
    implemented = True
    capabilities = adapter.Capabilities(
        initial_import=True, incremental=True, refunds=True, inventory=True, webhook=True)

    def __init__(self, base_url: str = DEFAULT_BASE_URL, secret: str = DEFAULT_SECRET,
                 branch: str = DEFAULT_BRANCH, transport=None, authorization: str | None = None,
                 account_ref: str | None = None):
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.secret = secret or DEFAULT_SECRET
        self.branch = branch or DEFAULT_BRANCH
        self._transport = transport
        self.authorization = authorization
        self.account_ref = account_ref

    def _get(self, after: int, limit: int = 100) -> dict:
        path = "pos" if self.channel == "pos" else "web"
        url = f"{self.base_url}/api/{path}/events?after={int(after)}&limit={int(limit)}"
        if self._transport is not None:
            return self._transport(url)
        headers = {"Accept": "application/json"}
        if self.authorization:
            headers["Authorization"] = self.authorization
        req = urllib.request.Request(url, headers=headers)
        if self.account_ref:
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *args, **kwargs):
                    return None
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
                with opener.open(req, timeout=5) as r:
                    raw = r.read(2_000_001)
                    if len(raw) > 2_000_000:
                        raise ValueError()
                    return json.loads(raw or '{}')
            except Exception:
                raise ValueError('Paired Lab event source unavailable') from None
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read() or "{}")

    def _owns_payload(self, payload):
        if self.account_ref is None:
            return True
        if not isinstance(payload, dict) or not isinstance(payload.get('source'), dict):
            return False
        source = payload['source']
        expected = 'idrak-lab-pos' if self.channel == 'pos' else 'idrak-lab-store'
        return source.get('account_id') == self.account_ref and source.get('channel') == self.channel and source.get('system') == expected

    def _pull(self, after: int) -> tuple[list, int]:
        events: list = []
        cursor = int(after or 0)
        for _ in range(1000):
            data = self._get(cursor)
            rows = data.get("events") or []
            for row in rows:
                payload = row.get('payload') or {}
                if not self._owns_payload(payload):
                    raise ValueError('Lab event does not belong to this shop and channel')
                ev = map_payload(payload, branch=self.branch)
                if ev is not None:
                    events.append(ev)
            cursor = int(data.get("next_cursor", cursor))
            if not data.get("has_more"):
                break
        return events, cursor

    def initial_events(self, ctx: "adapter.AdapterContext | None" = None) -> list:
        events, _ = self._pull(0)
        return events

    def fetch_changes(self, ctx: "adapter.AdapterContext") -> tuple[list, dict]:
        after = int((ctx.cursor or {}).get("after", 0))
        events, nxt = self._pull(after)
        return events, {"after": nxt}

    def signature_for(self, body: bytes) -> str:
        return "sha256=" + hmac.new(self.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()

    def verify_webhook(self, headers: dict, body: bytes, secret: str = "") -> bool:
        provided = ""
        for k, v in (headers or {}).items():
            if k.lower() == "x-idrak-signature":
                provided = v or ""
                break
        if not hmac.compare_digest(self.signature_for(body), provided):
            return False
        try:
            return self._owns_payload(json.loads(body))
        except (ValueError, TypeError):
            return False

    def normalize_webhook(self, body: bytes) -> "model.Event | None":
        payload = json.loads(body.decode("utf-8"))
        if not self._owns_payload(payload):
            raise ValueError('Lab event does not belong to this shop and channel')
        return map_payload(payload, branch=self.branch)

    @staticmethod
    def event_id_of(body: bytes) -> str:
        try:
            return str(json.loads(body.decode("utf-8")).get("event_id") or "")
        except Exception:
            return ""


class LabPOSAdapter(_LabAdapter):
    provider_code = "lab_pos"
    display_name = "IDRAK Lab — POS (test)"
    channel = "pos"


class LabWebAdapter(_LabAdapter):
    provider_code = "lab_web"
    display_name = "IDRAK Lab — Online store (test)"
    channel = "web"

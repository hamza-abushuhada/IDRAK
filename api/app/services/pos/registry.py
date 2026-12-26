from __future__ import annotations

from . import adapter, demo, lab, loyverse, woocommerce

REGISTRY: dict[str, type] = {
    "demo": demo.DemoPOSAdapter,
    "lab_pos": lab.LabPOSAdapter,
    "lab_web": lab.LabWebAdapter,
    "loyverse": loyverse.LoyverseAdapter,
    "woocommerce": woocommerce.WooCommerceAdapter,
    "store_api": adapter.StoreApiAdapter,
    "file_export": adapter.FolderAdapter,
}


INTERNAL: frozenset[str] = frozenset({"demo", "lab_pos", "lab_web"})


def get_adapter_class(provider_code: str) -> type | None:
    return REGISTRY.get(provider_code)


def is_implemented(provider_code: str) -> bool:
    return provider_code in REGISTRY


def is_internal(provider_code: str) -> bool:
    return provider_code in INTERNAL


def capabilities(provider_code: str) -> dict | None:
    cls = REGISTRY.get(provider_code)
    caps = getattr(cls, "capabilities", None) if cls else None
    return caps.as_dict() if caps is not None else None

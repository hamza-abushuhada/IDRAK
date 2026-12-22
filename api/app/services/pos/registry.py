"""سجلّ المزوّدين: يربط provider_code بصنف الموصّل المنفَّذ.

منطق نقيّ (لا قاعدة بيانات). كتالوج العرض نفسه يُقرأ من جدول pos_providers،
لكن ربط الكود بالتنفيذ الفعلي يعيش هنا — فالموصّل غير المنفَّذ لا يملك صنفاً
هنا، وبذلك تميّز الواجهة والخطّ بوضوح بين «منفَّذ» و«مدعوم معماريّاً فقط».
"""

from __future__ import annotations

try:
    from . import demo, lab, loyverse, woocommerce
except ImportError:  # pragma: no cover
    import demo  # type: ignore
    import lab  # type: ignore

# provider_code → صنف الموصّل. تُضاف الموصّلات الحقيقية هنا عند تنفيذها.
REGISTRY: dict[str, type] = {
    "demo": demo.DemoPOSAdapter,
    "lab_pos": lab.LabPOSAdapter,
    "lab_web": lab.LabWebAdapter,
    "loyverse": loyverse.LoyverseAdapter,
    "woocommerce": woocommerce.WooCommerceAdapter,
}


# Providers that exist for IDRAK's own testing and demonstration, never offered
# to a merchant as a commercial system. Their rows, connections and imported
# history stay exactly as they are — this set governs what is *offered*, not what
# is kept. Membership belongs to the connector, not to any organization, so the
# rule is the same for every tenant and for every tenant created in future.
INTERNAL: frozenset[str] = frozenset({"demo", "lab_pos", "lab_web"})


def get_adapter_class(provider_code: str) -> type | None:
    return REGISTRY.get(provider_code)


def is_implemented(provider_code: str) -> bool:
    return provider_code in REGISTRY


def is_internal(provider_code: str) -> bool:
    """True for IDRAK's own test connectors, for every organization alike."""
    return provider_code in INTERNAL


def capabilities(provider_code: str) -> dict | None:
    """What the connector in *this build* can do, as the adapter declares it.

    The catalogue table carries a copy of this for display, and a copy drifts:
    Loyverse gained stock authority in migration 025 while the stored row still
    said `inventory: false`, and both real connectors stayed `coming_soon` long
    after they were implemented, because the migrations that added them used
    ON CONFLICT DO NOTHING against rows seeded before they existed. The adapter
    is the thing that is actually true, so it is what the catalogue is read from.
    """
    cls = REGISTRY.get(provider_code)
    caps = getattr(cls, "capabilities", None) if cls else None
    return caps.as_dict() if caps is not None else None

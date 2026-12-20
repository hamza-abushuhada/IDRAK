"""What the Reports Centre offers, and who may open each one.

The permission on every entry is the one the equivalent screen already carries
(`view_dashboard`, which is every role from cashier up): the Reports Centre
re-presents figures the app already shows, so it widens nobody's access. The
check is applied by the router on BOTH the data endpoint and the export
endpoint — a role that cannot read a report cannot download it either.

`extras` names the report's own filters, beyond period / branch / comparison.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .document import t


@dataclass(frozen=True)
class Spec:
    id: str
    title: dict[str, str]
    blurb: dict[str, str]
    icon: str                       # a lucide name the web app already bundles
    permission: str = "view_dashboard"
    extras: list[str] = field(default_factory=list)
    supports_compare: bool = True
    supports_branch: bool = True
    period_scoped: bool = True      # False: the figures are a snapshot of now

    def card(self) -> dict:
        return {"id": self.id, "title": self.title, "blurb": self.blurb, "icon": self.icon,
                "extras": self.extras, "supports_compare": self.supports_compare,
                "supports_branch": self.supports_branch, "period_scoped": self.period_scoped}


SPECS: list[Spec] = [
    Spec("business_overview", t("Business Overview", "ملخص الأعمال"),
         t("Sales, profit, returns and the period's trend on one executive page.",
           "المبيعات والأرباح والمرتجعات واتجاه الفترة في صفحة تنفيذية واحدة."),
         "LayoutDashboard"),
    Spec("sales_performance", t("Sales Performance", "أداء المبيعات"),
         t("Gross and net sales, discounts, returns, baskets, and what sold where.",
           "المبيعات الإجمالية والصافية والخصومات والمرتجعات ومتوسط السلة وأداء الأصناف والفروع."),
         "TrendingUp", extras=["granularity"]),
    Spec("profitability", t("Profitability", "الربحية"),
         t("Revenue against cost of goods, margin by product, category and branch.",
           "الإيرادات مقابل تكلفة البضاعة المباعة، وهامش الربح حسب الصنف والفئة والفرع."),
         "PiggyBank"),
    Spec("inventory", t("Inventory", "المخزون"),
         t("What is on the shelf right now: value, stockouts, slow movers, reorders.",
           "الموجود على الرف الآن: القيمة والنافد والراكد وتوصيات إعادة الطلب."),
         "PackageSearch", supports_compare=False, period_scoped=False, extras=["stock_view"]),
    Spec("customers", t("Customers", "العملاء"),
         t("Known customers against anonymous sales, repeat rate, and top spenders.",
           "العملاء المعروفون مقابل المبيعات مجهولة العميل، وتكرار الشراء، وأفضل العملاء."),
         "Users"),
    Spec("branch_performance", t("Branch Performance", "أداء الفروع"),
         t("Sales, profit, baskets and returns for every branch, side by side.",
           "المبيعات والربح ومتوسط السلة والمرتجعات لكل فرع، جنباً إلى جنب."),
         "Store", supports_branch=False),
    Spec("employee_performance", t("Employee Performance", "أداء الموظفين"),
         t("Sales recorded against each employee, with discounts, returns and voids.",
           "المبيعات المسجّلة على كل موظف، مع الخصومات والمرتجعات والفواتير الملغية."),
         "UserCheck"),
    Spec("suppliers", t("Suppliers", "الموردون"),
         t("Purchases by supplier, order counts, the products behind them and cost trend.",
           "المشتريات حسب المورد وعدد الطلبيات والأصناف المرتبطة واتجاه التكاليف."),
         "Truck"),
    Spec("money_leaks", t("Money Leaks", "تسرب الأرباح"),
         t("Measured losses, the monthly rate, tied-up capital — each kept apart.",
           "الخسائر المقاسة ومعدلها الشهري ورأس المال العالق — كل رقم على حدة."),
         "Siren", supports_compare=False, supports_branch=False, period_scoped=False),
    Spec("sales_channels", t("Sales Channels", "قنوات المبيعات"),
         t("Sales by recorded channel, and separately by how the data reached IDRAK.",
           "المبيعات حسب القناة المسجّلة، وبشكل منفصل حسب طريقة وصول البيانات إلى إدراك."),
         "Share2"),
]

BY_ID = {s.id: s for s in SPECS}

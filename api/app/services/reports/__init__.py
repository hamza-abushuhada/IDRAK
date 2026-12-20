"""The Reports Centre: one document per report, four ways of showing it."""

from .builders import BUILDERS
from .document import Document
from .filters import Filters, resolve
from .registry import BY_ID, SPECS, Spec

__all__ = ["BUILDERS", "Document", "Filters", "resolve", "BY_ID", "SPECS", "Spec"]

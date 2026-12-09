# app/utils/sku_names.py - SKU names for the Blinkit Inventory Portal (8 Dec 2026).
#
# item_master names carry the rate: 'Bisleri Water  10LTR  01 (MRP 100)'. Users never see the
# rate, the extra spaces or the item number - only the clean name 'Bisleri Water 10LTR 01'.
# Items that differ only in rate (or in spacing / letter case) are ONE product: the picker lists
# the name once, and a line picked by name is saved against the first item number of that name
# in A-Z order. The item master itself is never changed.
import re
from typing import Dict, Iterable, List, Optional, Tuple

_MRP = re.compile(r"\(\s*MRP[^)]*\)", re.IGNORECASE)


def clean_sku_name(name: Optional[str]) -> str:
    """'Bisleri Water  10LTR  01 (MRP 100)' -> 'Bisleri Water 10LTR 01'."""
    if not name:
        return ""
    return re.sub(r"\s+", " ", _MRP.sub("", name)).strip()


def sku_key(name: Optional[str]) -> str:
    """Case-insensitive identity of a product name."""
    return clean_sku_name(name).lower()


class SkuCatalog:
    """The item master seen as products: one entry per clean name."""

    def __init__(self, items: Iterable[Tuple[str, Optional[str]]]):
        best: Dict[str, Tuple[str, str]] = {}        # key -> (canonical item number, display name)
        self.name_of_code: Dict[str, str] = {}
        for code, name in items:
            if not code:
                continue
            shown = clean_sku_name(name) or code     # an item with no name falls back to its number
            self.name_of_code[code] = shown
            k = shown.lower()
            if k not in best or code < best[k][0]:
                best[k] = (code, shown)
        self.by_key = best

    def products(self, term: str = "") -> List[dict]:
        t = (term or "").strip().lower()
        rows = [{"code": c, "name": n} for (c, n) in self.by_key.values() if not t or t in n.lower()]
        return sorted(rows, key=lambda r: r["name"].lower())

    def resolve_name(self, name: str) -> Optional[Tuple[str, str]]:
        return self.by_key.get(sku_key(name))

    def display(self, code: Optional[str], stored_name: Optional[str] = None) -> str:
        """Clean name for an item number (falls back to the stored name, then the number)."""
        return self.name_of_code.get(code or "") or clean_sku_name(stored_name) or (code or "")

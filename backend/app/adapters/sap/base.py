"""SAP data-access contract. The AI pipeline depends ONLY on this interface.

A future S/4HANA adapter (OData APIs such as API_PURCHASEORDER_PROCESS_SRV, API_SUPPLIERINVOICE_PROCESS_SRV,
API_MATERIAL_DOCUMENT_SRV, or CDS-view extracts) implements the same methods and returns the same dict shapes.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

Record = dict[str, Any]


class SAPAdapter(ABC):
    name: str = "abstract"

    @abstractmethod
    def get_suppliers(self) -> list[Record]: ...

    @abstractmethod
    def get_materials(self) -> list[Record]: ...

    @abstractmethod
    def get_purchase_orders(self) -> list[Record]: ...

    @abstractmethod
    def get_purchase_order_items(self) -> list[Record]: ...

    @abstractmethod
    def get_invoices(self) -> list[Record]:
        """Invoice headers, each with a nested 'lines' list."""

    @abstractmethod
    def get_goods_receipts(self) -> list[Record]: ...

    @abstractmethod
    def get_credit_notes(self) -> list[Record]: ...

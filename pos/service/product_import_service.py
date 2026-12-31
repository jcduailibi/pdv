"""
SaleFlex.PyPOS - Point of Sale Application
Copyright (C) 2025-2026 Mousavi.Tech

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU Affero General Public License for more details.

You should have received a copy of the GNU Affero General Public License
along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""

"""
Import of products read from a spreadsheet: all the accepted rows are saved, or none.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from core.i18n import tr
from core.logger import get_logger
from data_layer.model.definition.department_main_group import DepartmentMainGroup
from data_layer.model.definition.department_sub_group import DepartmentSubGroup
from data_layer.model.definition.product import Product
from data_layer.model.definition.product_barcode import ProductBarcode
from data_layer.model.definition.product_unit import ProductUnit
from data_layer.model.definition.store import Store
from data_layer.model.definition.vat import Vat
from data_layer.model.definition.warehouse_product_stock import WarehouseProductStock
from data_layer.model.definition.warehouse_stock_movement import WarehouseStockMovement
from pos.service.inventory_service import InventoryService
from pos.service.product_sheet import Problem, SheetRow

logger = get_logger(__name__)

# Products created with a new database (data_layer/db_init_data/product.py): code -> name
_SAMPLES = {
    "1": "Baguette", "2": "Granny Smith Apple", "3": "Cavendish Banana", "4": "Heinz Tomato Ketchup",
    "5": "Cadbury Dairy Milk Chocolate Bar", "6": "Walkers Ready Salted Crisps", "7": "PG Tips Tea Bags",
    "8": "Coca-Cola Original Taste", "9": "Beard Butter Original", "10": "Cadbury Dairy Milk Chocolate",
    "11": "Walkers Ready Salted Crisps", "12": "Heinz Baked Beans", "13": "Warburtons Sliced White Bread",
    "14": "Lurpak Butter Spreadable", "15": "Ariel Washing Powder", "16": "Domestos Thick Bleach",
    "17": "Tropicana Orange Juice",
}


@dataclass
class ImportPlan:
    """What an import would do; ``matches`` has the current product of each row, or None."""

    matches: list = field(default_factory=list)
    problems: list = field(default_factory=list)

    @property
    def new(self) -> int:
        return sum(product is None for _row, product in self.matches)

    @property
    def updated(self) -> int:
        return len(self.matches) - self.new

    @property
    def changes_stock(self) -> bool:
        return any(product is not None and "stock" in row.values for row, product in self.matches)


def sample_products(session) -> list:
    """Return the sample products that are still there and were not renamed."""
    return [
        p for p in session.query(Product).filter(Product.code.in_(_SAMPLES), Product.is_deleted.is_(False))
        if p.name == _SAMPLES[p.code]
    ]


def make_plan(session, rows: list[SheetRow], remove_samples: bool) -> ImportPlan:
    """Find the current product of each row, by code or barcode, without changing anything."""
    removed = {p.id for p in sample_products(session)} if remove_samples else set()
    products = {
        p.id: p for p in session.query(Product).filter(Product.is_deleted.is_(False)) if p.id not in removed
    }
    by_code = {p.code: p for p in products.values()}
    by_barcode = {
        b.barcode: products[b.fk_product_id]
        for b in session.query(ProductBarcode).filter(ProductBarcode.is_deleted.is_(False))
        if b.fk_product_id in products
    }
    plan = ImportPlan()
    used = {}
    for row in rows:
        code, barcode = row.values.get("code"), row.values.get("barcode")
        owner = by_barcode.get(barcode)
        if code is None:
            product = owner or by_code.get(barcode)
        else:
            product = by_code.get(code)
            if owner is not None and owner is not product:
                plan.problems.append(
                    Problem(row.line, f"the barcode {barcode} already belongs to the product {owner.code}")
                )
                continue
        # The same product by code on one line and by barcode on another
        key = product.id if product is not None else code or barcode
        if key in used:
            plan.problems.append(Problem(row.line, f"it is the same product as line {used[key]}"))
            continue
        used[key] = row.line
        plan.matches.append((row, product))
    return plan


def run_import(session, rows, remove_samples: bool, update_stock: bool, cashier_id) -> ImportPlan:
    """
    Save the rows in the given session. The caller commits, or rolls everything back.

    The stock of products that already exist changes only with ``update_stock``.
    """
    plan = make_plan(session, rows, remove_samples)
    writer = _Writer(session, cashier_id)
    if remove_samples:
        for product in sample_products(session):
            writer.remove(product)
        session.flush()
    writer.release_deleted_codes(plan)
    for row, product in plan.matches:
        is_new = product is None
        product = writer.save_product(row.values, product)
        if "stock" in row.values and (is_new or update_stock):
            writer.set_stock(product, row.values["stock"], is_new)
    session.flush()
    logger.info("[PRODUCT_IMPORT] %s new, %s updated", plan.new, plan.updated)
    return plan


class _Writer:
    def __init__(self, session, cashier_id) -> None:
        self.session = session
        self.cashier_id = cashier_id
        self.now = datetime.now()
        self.movements = 0
        self.vats = session.query(Vat).filter(Vat.is_deleted.is_(False)).all()
        self.units = {u.code: u for u in session.query(ProductUnit).filter(ProductUnit.is_deleted.is_(False))}
        self.main_groups = session.query(DepartmentMainGroup).all()
        self.sub_groups = session.query(DepartmentSubGroup).all()
        self.store = session.query(Store).filter(Store.is_deleted.is_(False)).first()
        self.location = InventoryService.find_sales_floor_location(session)
        if self.location is None:
            raise RuntimeError("No warehouse location to keep the stock")
        self.stocks = {
            s.fk_product_id: s for s in session.query(WarehouseProductStock).filter(
                WarehouseProductStock.fk_warehouse_location_id == self.location.id,
                WarehouseProductStock.is_deleted.is_(False), WarehouseProductStock.is_active.is_(True),
            )
        }
        self.barcodes = {}
        for barcode in session.query(ProductBarcode).filter(ProductBarcode.is_deleted.is_(False)):
            self.barcodes.setdefault(barcode.fk_product_id, []).append(barcode)

    def _created(self, record):
        record.id = uuid4()
        if hasattr(record, "fk_cashier_create_id"):
            record.fk_cashier_create_id = record.fk_cashier_update_id = self.cashier_id
        self.session.add(record)
        return record

    def _delete(self, record) -> None:
        record.is_deleted = True
        record.deleted_at = self.now
        record.deleted_by = self.cashier_id
        record.delete_description = "Sample removed at the product import"

    def remove(self, product) -> None:
        """Soft delete: what was already sold keeps its history."""
        self._delete(product)
        for barcode in self.barcodes.pop(product.id, []):
            self._delete(barcode)
        for stock in self.session.query(WarehouseProductStock).filter(
            WarehouseProductStock.fk_product_id == product.id
        ):
            self._delete(stock)

    def release_deleted_codes(self, plan: ImportPlan) -> None:
        """Deleted records still hold their code in the database: give it back to the new ones."""
        codes = {row.values.get("code") or row.values["barcode"] for row, _product in plan.matches}
        barcodes = {row.values["barcode"] for row, _product in plan.matches if "barcode" in row.values}
        for product in self.session.query(Product).filter(Product.is_deleted.is_(True)):
            if product.code in codes:
                product.old_code, product.code = product.code, f"del-{uuid4().hex[:15]}"
        for barcode in self.session.query(ProductBarcode):
            if barcode.barcode not in barcodes:
                continue
            owner = None if barcode.is_deleted else self.session.get(Product, barcode.fk_product_id)
            if owner is None or owner.is_deleted:
                barcode.old_barcode, barcode.barcode = barcode.barcode, f"del-{uuid4().hex}"
                if not barcode.is_deleted:
                    self._delete(barcode)
        self.session.flush()

    def save_product(self, values: dict, product):
        is_new = product is None
        if is_new:
            product = Product(code=values.get("code") or values["barcode"])
            product.stock_unit_no = 1
            product.purchase_price = Decimal(0)
            product.stock = Decimal(0)
            # A wrong count in the system must not stop the sale of something at the register
            product.is_allowed_negative_stock = True
            product.fk_store_id = self.store.id if self.store else None
            product.fk_primary_warehouse_id = self.location.fk_warehouse_id
        product.fk_cashier_update_id = self.cashier_id

        if is_new or product.name != values["name"]:
            product.name = values["name"]
            product.short_name = values["name"][:50]
            for name in ("description", "description_on_screen", "description_on_shelf"):
                setattr(product, name, values["name"])
        product.sale_price = values["sale_price"]
        for name in ("purchase_price", "min_stock"):
            if name in values:
                setattr(product, name, values[name])
        if is_new or "unit" in values:
            unit = self.units.get(values.get("unit", "PCS"))
            product.fk_product_unit_id = unit.id if unit else None
            product.stock_unit = values.get("unit", "PCS")
        if is_new or "tax" in values:
            vat = self._vat(values.get("tax", Decimal(0)))
            product.fk_vat_id, product.vat_no = vat.id, vat.no
        if is_new or "group" in values:
            main, sub = self._group(values.get("group") or tr("GENERAL"), product.fk_vat_id)
            product.fk_department_main_group_id, product.fk_department_sub_group_id = main.id, sub.id
        if is_new:
            self._created(product)

        own = self.barcodes.setdefault(product.id, [])
        if "barcode" in values and all(b.barcode != values["barcode"] for b in own):
            own.append(self._created(ProductBarcode(fk_product_id=product.id, barcode=values["barcode"])))
        for barcode in own:
            barcode.sale_price = barcode.purchase_price = Decimal(0)  # zero: the price of the product is used
        return product

    def set_stock(self, product, quantity: Decimal, is_new: bool) -> None:
        stock = self.stocks.get(product.id)
        if stock is None:
            stock = self.stocks[product.id] = self._created(
                WarehouseProductStock(fk_product_id=product.id, fk_warehouse_location_id=self.location.id, quantity=0)
            )
            stock.min_stock_level = product.min_stock or 0
        before = stock.quantity or Decimal(0)
        product.stock = stock.quantity = stock.available_quantity = quantity
        stock.last_movement_date = stock.last_count_date = self.now
        difference = quantity - before
        if not difference:
            return
        self.movements += 1
        movement = self._created(WarehouseStockMovement(
            fk_product_id=product.id, movement_type="RECEIPT" if is_new else "ADJUSTMENT", quantity=difference
        ))
        movement.movement_number = f"IMP-{self.now:%Y%m%d-%H%M%S}-{self.movements:05d}-{uuid4().hex[:4].upper()}"
        if difference > 0:
            movement.fk_warehouse_location_to = self.location.id
        else:
            movement.fk_warehouse_location_from = self.location.id
        movement.movement_date = self.now
        movement.status = "COMPLETED"
        movement.quantity_before, movement.quantity_after = before, quantity
        movement.source_system = "POS"
        movement.reason = tr("Spreadsheet import")
        movement.approved_by, movement.is_approved = self.cashier_id, True

    def _vat(self, rate: Decimal):
        for vat in self.vats:
            if vat.rate == rate:
                return vat
        vat = self._created(Vat(
            name=f"{rate.normalize():f}%", no=max((v.no for v in self.vats), default=0) + 1, rate=rate
        ))
        self.vats.append(vat)
        return vat

    def _next_group_code(self) -> str:
        """Main and sub groups are looked up with the same numbers, so they never share one."""
        used = {g.code for g in self.main_groups + self.sub_groups}
        return next(str(n) for n in range(300, 10 ** 9) if str(n) not in used)

    def _group(self, name: str, vat_id) -> tuple:
        main = next(
            (g for g in self.main_groups if not g.is_deleted and g.name.casefold() == name.casefold()), None
        )
        if main is None:
            main = self._created(DepartmentMainGroup(code=self._next_group_code(), name=name))
            main.fk_vat_id = vat_id
            self.main_groups.append(main)
        sub = next((g for g in self.sub_groups if not g.is_deleted and g.main_group_id == main.id), None)
        if sub is None:
            sub = self._created(DepartmentSubGroup(main_group_id=main.id, code=self._next_group_code(), name=name))
            self.sub_groups.append(sub)
        return main, sub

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
Reading of product spreadsheets (.xlsx or .csv) and writing of the empty template.

Nothing here touches the database; see product_import_service.
"""

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from core.i18n import is_pt_br, tr

MAX_ROWS = 20000

# Field -> accepted column titles, without accents, spaces and punctuation
_TITLES = {
    "code": ("codigo", "cod", "codigointerno", "codigodoproduto", "codigoproduto", "code", "sku", "plu",
             "referencia", "ref"),
    "barcode": ("codigodebarras", "codigobarras", "codbarras", "codigoean", "ean", "ean13", "gtin", "eangtin",
                "gtinean", "barcode"),
    "name": ("nome", "nomedoproduto", "produto", "descricao", "descricaodoproduto", "name", "description"),
    "sale_price": ("precodevenda", "precovenda", "preco", "valordevenda", "valorvenda", "venda", "valor",
                   "valorunitario", "saleprice", "price"),
    "purchase_price": ("precodecusto", "precocusto", "custo", "valordecusto", "precodecompra", "costprice", "cost"),
    "stock": ("estoque", "estoqueatual", "quantidade", "qtde", "qtd", "saldo", "stock", "quantity"),
    "min_stock": ("estoqueminimo", "estoquemin", "minimo", "minimumstock", "minstock"),
    "unit": ("unidade", "unidadedemedida", "medida", "unid", "und", "un", "unit"),
    "group": ("grupo", "categoria", "departamento", "secao", "group", "category"),
    "tax": ("imposto", "impostos", "tributos", "aliquota", "tax"),
}
_TEMPLATE = (
    "Code", "Barcode", "Name", "Sale Price", "Cost price", "Stock", "Minimum stock", "Unit", "Group", "Tax (%)",
)
# Typed unit -> code of ProductUnit
_UNITS = {
    "PCS": ("UN", "UND", "UNID", "UNIDADE", "PC", "PCS", "PCA", "PECA", "PIECE", "PIECES"),
    "KG": ("KG", "KILO", "QUILO", "KILOGRAM", "QUILOGRAMA"),
    "GR": ("G", "GR", "GRAMA", "GRAM"),
    "LT": ("L", "LT", "LITRO", "LITER"),
    "M": ("M", "MT", "METRO", "METER"),
    "M2": ("M2", "METROQUADRADO"),
    "PKT": ("PKT", "PCT", "PT", "PACOTE", "CX", "CAIXA", "FD", "FARDO", "PACKAGE"),
}
_UNIT_CODES = {typed: code for code, names in _UNITS.items() for typed in names}
_SCIENTIFIC = re.compile(r"\d([.,]\d+)?E\+?\d+", re.IGNORECASE)
_DOT_THOUSANDS = re.compile(r"-?[1-9]\d{0,2}(\.\d{3})+")
_COMMA_THOUSANDS = re.compile(r"-?[1-9]\d{0,2}(,\d{3})+")


class SheetError(Exception):
    """The file cannot be used at all; the text is shown to the user."""


@dataclass
class SheetRow:
    """One product; only the cells that were filled in are in ``values``."""

    line: int
    values: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Problem:
    line: int
    message: str

    def __str__(self) -> str:
        return tr(f"Line {self.line}: ") + tr(self.message)


def read_sheet(path: str) -> tuple[list[SheetRow], list[Problem]]:
    """Read the products of a file; rows with a problem are only in the second list."""
    suffix = Path(path).suffix.lower()
    try:
        if suffix in (".xlsx", ".xlsm"):
            tables = _read_excel(path)
        elif suffix in (".csv", ".txt"):
            tables = [_read_csv(path)]
        else:
            raise SheetError("Use a file of the type .xlsx or .csv.")
    except PermissionError as e:
        raise SheetError("Close the spreadsheet in Excel and try again.") from e
    except SheetError:
        raise
    except Exception as e:
        raise SheetError("The file could not be read. Save it again as .xlsx and try again.") from e

    for table in tables:
        header_at, columns = _find_header(table)
        if columns:
            return _read_rows(table, header_at, columns)
    raise SheetError("The columns were not found. The spreadsheet needs Name, Sale price and Code or Barcode.")


def _read_excel(path: str) -> list[list[list]]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        tables = []
        for sheet in workbook.worksheets:
            sheet.reset_dimensions()  # some programs write a wrong size
            table = []
            for cells in sheet.iter_rows(max_row=MAX_ROWS + 20):
                table.append([
                    # A cell shown as "18%" is stored as 0.18
                    Decimal(str(c.value)) * 100
                    if isinstance(c.value, (int, float)) and "%" in (getattr(c, "number_format", "") or "")
                    else c.value
                    for c in cells
                ])
            tables.append(table)
        return tables
    finally:
        workbook.close()


def _read_csv(path: str) -> list[list]:
    data = Path(path).read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")  # Excel in Portuguese
    first_line = text.lstrip().split("\n", 1)[0]
    delimiter = max(";\t,", key=first_line.count)
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))


def _title(value) -> str:
    plain = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", plain.lower())


def _find_header(table: list[list]) -> tuple[int, dict[str, int]]:
    for index, cells in enumerate(table[:15]):
        titles = [_title(cell) for cell in cells]
        columns = {}
        for name, accepted in _TITLES.items():
            position = next((titles.index(t) for t in accepted if t in titles), None)
            if position is not None:
                columns[name] = position
        if "name" in columns and "sale_price" in columns and ("code" in columns or "barcode" in columns):
            return index, columns
    return 0, {}


def _read_rows(table, header_at, columns) -> tuple[list[SheetRow], list[Problem]]:
    rows, problems = [], []
    seen = {"code": {}, "barcode": {}}
    for index, cells in enumerate(table[header_at + 1:], start=header_at + 2):
        raw = {name: cells[at] for name, at in columns.items() if at < len(cells)}
        raw = {name: value for name, value in raw.items() if value is not None and str(value).strip()}
        if not raw:
            continue
        if len(rows) + len(problems) >= MAX_ROWS:
            raise SheetError("The spreadsheet is too long. Use at most 20000 products at a time.")
        try:
            row = SheetRow(index, _convert(raw))
            for name, lines in seen.items():
                value = row.values.get(name)
                if value in lines:
                    title = "code" if name == "code" else "barcode"
                    raise ValueError(f"the {title} {value} is already on line {lines[value]}")
            for name, lines in seen.items():
                if name in row.values:
                    lines[row.values[name]] = index
            rows.append(row)
        except ValueError as e:
            problems.append(Problem(index, str(e)))
    return rows, problems


def _convert(raw: dict) -> dict:
    values = {}
    for name in ("code", "barcode"):
        if name in raw:
            text = _text(raw[name])
            if _SCIENTIFIC.fullmatch(text):
                raise ValueError(f"the number {text} lost digits; format the column as text and type it again")
            limit = 20 if name == "code" else 50
            if len(text) > limit:
                raise ValueError(f"{text[:20]}... is too long")
            values[name] = text
    if not values:
        raise ValueError("the code or the barcode is missing")
    if "code" not in values:
        if len(values["barcode"]) > 20:
            raise ValueError("the code is missing")

    if "name" not in raw:
        raise ValueError("the name is missing")
    values["name"] = " ".join(_text(raw["name"]).split())
    if len(values["name"]) > 100:
        raise ValueError("the name has more than 100 characters")

    if "sale_price" not in raw:
        raise ValueError("the price is missing")
    values["sale_price"] = _number(raw["sale_price"], "price", "0.01")
    if values["sale_price"] <= 0:
        raise ValueError("the price must be greater than zero")
    for name, title, step in (
        ("purchase_price", "cost price", "0.01"), ("stock", "stock", "0.001"),
        ("min_stock", "minimum stock", "0.001"), ("tax", "tax", "0.01"),
    ):
        if name in raw:
            values[name] = _number(raw[name], title, step)
    if values.get("tax", 0) > 100:
        raise ValueError("the tax must be at most 100")

    if "unit" in raw:
        code = _UNIT_CODES.get(_title(raw["unit"]).upper())
        if code is None:
            raise ValueError(f"unknown unit: {_text(raw['unit'])[:20]}")
        values["unit"] = code
    if "group" in raw:
        values["group"] = " ".join(_text(raw["group"]).split())[:50]
    return values


def _text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # Excel keeps 7891000100103 as 7891000100103.0
    return str(value).strip()


def _number(value, title: str, step: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"invalid number in {title}: {value}")
    if not isinstance(value, (int, float, Decimal)):
        text = re.sub(r"R\$|[\s%]", "", str(value))
        if "," in text and "." in text:
            thousands = "." if text.rfind(",") > text.rfind(".") else ","
            text = text.replace(thousands, "")
        elif (_DOT_THOUSANDS if is_pt_br() else _COMMA_THOUSANDS).fullmatch(text):
            text = text.replace(".", "").replace(",", "")
        value = text.replace(",", ".")
    try:
        number = Decimal(str(value))
    except InvalidOperation as e:
        raise ValueError(f"invalid number in {title}: {str(value)[:20]}") from e
    if not number.is_finite() or not 0 <= number < 10_000_000:
        raise ValueError(f"invalid number in {title}: {str(value)[:20]}")
    return number.quantize(Decimal(step), rounding=ROUND_HALF_UP)


def write_template(path: str) -> None:
    """Write an empty spreadsheet with the accepted columns and a sheet that explains them."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = tr("Products")
    sheet.append([tr(title) for title in _TEMPLATE])
    required = {"Code", "Barcode", "Name", "Sale Price"}
    for cell, title, width in zip(sheet[1], _TEMPLATE, (14, 20, 42, 16, 16, 12, 16, 12, 20, 14)):
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1B5E20" if title in required else "546E7A")
        sheet.column_dimensions[cell.column_letter].width = width
    for line in range(2, 2002):
        for column in (1, 2):  # as text, so that Excel keeps every digit
            sheet.cell(line, column).number_format = "@"
    sheet.freeze_panes = "A2"

    guide = workbook.create_sheet(tr("How to fill in"))
    guide.column_dimensions["A"].width = 24
    guide.column_dimensions["B"].width = 95
    for title, text in (
        ("Code", "Your number for the product. If it is empty, the barcode is used."),
        ("Barcode", "The number printed below the bars. Fill in the code, the barcode or both."),
        ("Name", "Required."),
        ("Sale Price", "Required. Example: 5.90"),
        ("Cost price", "Optional."),
        ("Stock", "Optional. Quantity you have now."),
        ("Minimum stock", "Optional."),
        ("Unit", "Optional: UN, KG, G, L, M, M2, PCT or CX. Empty means UN."),
        ("Group", "Optional. Example: Drinks. A new group is created if needed."),
        ("Tax (%)", "Optional. Share of tax included in the price, only for information on the receipt. Ask your accountant."),
    ):
        guide.append([tr(title), tr(text)])
    for cell in guide["A"]:
        cell.font = Font(bold=True)
    workbook.save(path)

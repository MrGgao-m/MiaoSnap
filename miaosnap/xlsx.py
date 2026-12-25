"""把表格写成 Excel 文件，或转成能粘贴到 Excel 的内容。只用标准库。"""
from __future__ import annotations

import os
import re
import unicodedata
import zipfile
from html import escape

from .table import Table

NUMBER = re.compile(r"(-?)(\d{1,3}(?:,\d{3})+|0|[1-9]\d*)(?:\.(\d+))?(%?)")
BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")  # XML 不允许的字符


def number(text: str) -> tuple[str, str] | None:
    """返回 (数值, 显示格式)。卡号、手机号、0 开头的编号返回 None，按文字保存，避免丢零或变成科学计数。"""
    m = NUMBER.fullmatch(text.strip())
    if not m:
        return None
    sign, whole, decimals, percent = m.groups()
    digits = whole.replace(",", "")
    if len(digits) >= 11 or len(digits) + len(decimals or "") > 15:
        return None
    value = f"{sign}{digits}" + (f".{decimals}" if decimals else "")
    style = ("#,##0" if "," in whole else "0") + (f".{'0' * len(decimals)}" if decimals else "")
    if percent:
        from decimal import Decimal
        return format(Decimal(value) / 100, "f"), style + "%"
    return value, style


def column(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _width(text: str) -> int:
    return max((sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in part)
                for part in text.split("\n")), default=0)


def write_xlsx(table: Table, path: str) -> None:
    """先写临时文件再改名，失败时不留下残缺文件。文件正被 Excel 打开时抛出 PermissionError。"""
    formats: dict[str, int] = {}
    rows: dict[int, list[str]] = {r: [] for r in range(table.rows)}
    merges, widths = [], [8] * table.cols
    for cell in sorted(table.cells, key=lambda c: (c.row, c.col)):
        text = BAD.sub("", cell.text)
        value = number(text)
        style = 1 if value is None else formats.setdefault(value[1], len(formats) + 2)
        for r in range(cell.row, cell.row + cell.rowspan):
            for c in range(cell.col, cell.col + cell.colspan):
                at = f'{column(c)}{r + 1}'
                if (r, c) != (cell.row, cell.col) or not text:
                    body = f'<c r="{at}" s="1"/>'
                elif value:
                    body = f'<c r="{at}" s="{style}"><v>{value[0]}</v></c>'
                else:
                    body = f'<c r="{at}" s="1" t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>'
                rows[r].append((c, body))
        if cell.rowspan * cell.colspan > 1:
            merges.append(f'<mergeCell ref="{column(cell.col)}{cell.row + 1}:'
                          f'{column(cell.col + cell.colspan - 1)}{cell.row + cell.rowspan}"/>')
        if cell.colspan == 1:
            widths[cell.col] = max(widths[cell.col], min(_width(text) + 3, 60))
    main = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package = "http://schemas.openxmlformats.org/package/2006"
    kind = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    body = "".join(f'<row r="{r + 1}">{"".join(x for _, x in sorted(cells))}</row>' for r, cells in rows.items())
    sheet = (f'{head}<worksheet {main}><cols>'
             + "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))
             + f'</cols><sheetData>{body}</sheetData>'
             + (f'<mergeCells count="{len(merges)}">{"".join(merges)}</mergeCells>' if merges else "") + '</worksheet>')
    side = "".join(f'<{s} style="thin"><color rgb="FFBFBFBF"/></{s}>' for s in ("left", "right", "top", "bottom"))
    align = 'applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>'
    styles = (f'{head}<styleSheet {main}><numFmts count="{len(formats) + 1}"><numFmt numFmtId="164" formatCode="@"/>'
              + "".join(f'<numFmt numFmtId="{163 + i}" formatCode="{escape(f)}"/>' for f, i in formats.items())
              + '</numFmts><fonts count="1"><font><sz val="11"/><name val="等线"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill>'
              '<fill><patternFill patternType="gray125"/></fill></fills>'
              f'<borders count="2"><border/><border>{side}</border></borders>'
              '<cellStyleXfs count="1"><xf/></cellStyleXfs>'
              f'<cellXfs count="{len(formats) + 2}"><xf xfId="0"/>'
              f'<xf numFmtId="49" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" {align}'
              + "".join(f'<xf numFmtId="{163 + i}" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" {align}'
                        for i in formats.values()) + '</cellXfs></styleSheet>')
    parts = {
        "[Content_Types].xml": f'{head}<Types xmlns="{package}/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{kind}.sheet.main+xml"/>'
        f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{kind}.worksheet+xml"/>'
        f'<Override PartName="/xl/styles.xml" ContentType="{kind}.styles+xml"/></Types>',
        "_rels/.rels": f'{head}<Relationships xmlns="{package}/relationships">'
        f'<Relationship Id="rId1" Type="{office}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'{head}<workbook {main} xmlns:r="{office}"><sheets>'
        '<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'{head}<Relationships xmlns="{package}/relationships">'
        f'<Relationship Id="rId1" Type="{office}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{office}/styles" Target="styles.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": sheet, "xl/styles.xml": styles}
    part = f"{path}.part"
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            for name, content in parts.items():
                z.writestr(name, content)
        os.replace(part, path)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise


def to_html(table: Table) -> str:
    """粘贴到 Excel、WPS 时保留合并单元格，编号按文字处理。"""
    rows: list[list[str]] = [[] for _ in range(table.rows)]
    for c in sorted(table.cells, key=lambda c: (c.row, c.col)):
        value = number(c.text)
        style = "" if value else " style=\"mso-number-format:'\\@'\""
        span = (f' rowspan="{c.rowspan}"' if c.rowspan > 1 else "") + (f' colspan="{c.colspan}"' if c.colspan > 1 else "")
        text = escape(c.text).replace("\n", '<br style="mso-data-placement:same-cell">')
        rows[c.row].append(f"<td{span}{style}>{text}</td>")
    return '<table border="1">' + "".join(f"<tr>{''.join(r)}</tr>" for r in rows) + "</table>"


def to_tsv(table: Table) -> str:
    grid = [[""] * table.cols for _ in range(table.rows)]
    for c in table.cells:
        text = c.text
        if any(ch in text for ch in '\t\n"'):
            text = '"' + text.replace('"', '""') + '"'
        grid[c.row][c.col] = text
    return "\n".join("\t".join(r) for r in grid)

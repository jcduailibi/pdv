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
ESC/POS receipt printer driver (network or USB), without external libraries.

The printer is set in Settings > POS settings:

    Receipt Printer Type   ESCPOS80 (80 mm paper) or ESCPOS58 (58 mm); empty = log only
    Receipt Printer Port   IP address of a network printer (192.168.0.50 or
                           192.168.0.50:9100), or the name the USB printer has in Windows
"""

import re
import socket
import sys
import unicodedata

_CONNECT_TIMEOUT_SECONDS = 4
_DEFAULT_PORT = 9100
_NETWORK_ADDRESS = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})(?::(\d+))?|([\w.-]+):(\d+)")

_INIT = b"\x1b@"
_CANCEL_KANJI = b"\x1c."          # many low-cost printers start in Chinese mode
_CODE_PAGE_850 = b"\x1bt\x02"
_ALIGN_CENTER = b"\x1ba\x01"
_FONTS = {"ESCPOS80": b"\x1bM\x00", "ESCPOS58": b"\x1bM\x01"}  # font B fits 42 columns in 58 mm
_FEED_AND_CUT = b"\x1bd\x03\x1dVB\x03"
DRAWER_KICK = b"\x1bp\x00\x19\xfa"


class PrinterConfigError(Exception):
    """The printer settings are wrong; the message is shown to the operator."""


def normalize_printer_type(printer_type: str | None) -> str:
    """Return ESCPOS80, ESCPOS58 or "" (no printer); PrinterConfigError if unknown."""
    text = re.sub(r"[^A-Z0-9]", "", (printer_type or "").upper())
    if text == "ESCPOS":
        return "ESCPOS80"
    if text and text not in _FONTS:
        raise PrinterConfigError("The printer type must be ESCPOS80 or ESCPOS58.")
    return text


def _encode(text: str) -> bytes:
    """Encode to code page 850; characters it lacks lose the accent or become '?'."""
    result = bytearray()
    for char in unicodedata.normalize("NFC", text.replace("—", "-").replace("–", "-")):
        try:
            result += char.encode("cp850")
        except UnicodeEncodeError:
            plain = unicodedata.normalize("NFKD", char).encode("ascii", "ignore")
            result += plain or b"?"
    return bytes(result)


def build_document(lines: list[str], width: int, printer_type: str) -> bytes:
    """Return the bytes that print *lines* (each up to *width* columns) and cut the paper."""
    body = b"".join(_encode(line.ljust(width)) + b"\n" for line in lines)
    return _INIT + _CANCEL_KANJI + _CODE_PAGE_850 + _FONTS[printer_type] + _ALIGN_CENTER + body + _FEED_AND_CUT


def send(port: str | None, data: bytes) -> None:
    """
    Send raw bytes to the printer.

    Raises:
        PrinterConfigError: If the port is empty or the printer does not exist.
        OSError: If the printer cannot be reached.
    """
    port = (port or "").strip()
    if not port:
        raise PrinterConfigError("Fill in the receipt printer port.")
    match = _NETWORK_ADDRESS.fullmatch(port)
    if match:
        address = (match[1] or match[3], int(match[2] or match[4] or _DEFAULT_PORT))
        if address[1] > 65535:
            raise PrinterConfigError("The receipt printer port is not valid.")
        with socket.create_connection(address, timeout=_CONNECT_TIMEOUT_SECONDS) as connection:
            connection.sendall(data)
            connection.shutdown(socket.SHUT_WR)
    else:
        _send_to_windows_printer(port, data)


def _send_to_windows_printer(name: str, data: bytes) -> None:
    """Queue raw bytes in the Windows spooler, skipping the driver's page layout."""
    if sys.platform != "win32":
        raise PrinterConfigError("The receipt printer port is not valid.")

    import ctypes
    from ctypes import wintypes

    class DocInfo(ctypes.Structure):
        _fields_ = [
            ("pDocName", wintypes.LPCWSTR), ("pOutputFile", wintypes.LPCWSTR), ("pDatatype", wintypes.LPCWSTR),
        ]

    spooler = ctypes.WinDLL("winspool.drv", use_last_error=True)
    spooler.OpenPrinterW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
    spooler.StartDocPrinterW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(DocInfo)]
    spooler.StartDocPrinterW.restype = wintypes.DWORD
    spooler.WritePrinter.argtypes = [
        wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    for function in ("StartPagePrinter", "EndPagePrinter", "EndDocPrinter", "AbortPrinter", "ClosePrinter"):
        getattr(spooler, function).argtypes = [wintypes.HANDLE]

    def check(result):
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())

    handle = wintypes.HANDLE()
    if not spooler.OpenPrinterW(name, ctypes.byref(handle), None):
        raise PrinterConfigError("Printer not found. Use the exact name it has in Windows.")
    try:
        check(spooler.StartDocPrinterW(handle, 1, ctypes.byref(DocInfo("SaleFlex PyPOS", None, "RAW"))))
        try:
            check(spooler.StartPagePrinter(handle))
            written = wintypes.DWORD()
            check(spooler.WritePrinter(handle, data, len(data), ctypes.byref(written)))
            if written.value != len(data):
                raise OSError("the printer accepted only part of the document")
            check(spooler.EndPagePrinter(handle))
            check(spooler.EndDocPrinter(handle))
        except OSError:
            spooler.AbortPrinter(handle)
            raise
    finally:
        spooler.ClosePrinter(handle)

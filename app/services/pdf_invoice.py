"""
Alias wrapper module for app.services.invoice_pdf.
Ensures seamless compatibility whether imported as pdf_invoice or invoice_pdf.
"""

from app.services.invoice_pdf import generate_invoice_pdf, _safe_text, _fmt_date, _fmt_currency

__all__ = ["generate_invoice_pdf", "_safe_text", "_fmt_date", "_fmt_currency"]

"""ingestion.receipt — receipt OCR pipeline (Phase 5)."""
from ingestion.receipt.models import OCRToken, OCRDocument, FieldCandidate, ReceiptResult  # noqa: F401
from ingestion.receipt.rapidocr_engine import (  # noqa: F401
    RapidOCRAvailabilityError, RapidOCRInferenceUnavailableError)

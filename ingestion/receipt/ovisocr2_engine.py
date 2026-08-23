"""Optional OvisOCR2 adapter for a loopback OpenAI-compatible vLLM server."""
from __future__ import annotations

import base64
import io
import json
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from ingestion.receipt.models import OCRDocument, OCRToken


OCR_ENGINE_VERSION = "ATH-MaaS/OvisOCR2-0.8B"
DEFAULT_URL = "http://127.0.0.1:8000/v1/chat/completions"


def run_ovisocr2(image, stage="pass1", *, endpoint=DEFAULT_URL,
                 model="ATH-MaaS/OvisOCR2", timeout=120):
    """Return the shared OCRDocument shape without allowing off-device URLs."""
    parsed = urlparse(str(endpoint))
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("OvisOCR2 endpoint must be an HTTP loopback URL")
    output = io.BytesIO()
    image.convert("RGB").save(output, format="PNG")
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "Transcribe this receipt in reading order as plain text only."},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + encoded}},
        ]}],
    }
    request = Request(endpoint, data=json.dumps(payload).encode("utf-8"),
                      headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=float(timeout)) as response:
            data = json.loads(response.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "\n".join(str(part.get("text") or "") for part in content
                                if isinstance(part, dict))
        lines = [line.strip() for line in str(content or "").splitlines()
                 if line.strip() and not line.lstrip().startswith("```")]
        tokens = [OCRToken(text=line, confidence=.7,
                           polygon=((0, 0),) * 4, line_id=index)
                  for index, line in enumerate(lines)]
        return OCRDocument(tokens=tokens, width=image.width, height=image.height,
                           mean_confidence=.7 if tokens else 0.0,
                           engine="OvisOCR2", model_version=OCR_ENGINE_VERSION,
                           preprocessing=stage)
    except Exception:
        return OCRDocument(width=image.width, height=image.height,
                           engine="OvisOCR2-error", model_version=OCR_ENGINE_VERSION,
                           preprocessing=stage)

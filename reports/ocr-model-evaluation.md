# Local OCR Model Evaluation — 2026-08-23

## Receipt benchmark

The committed corpus contains five English/Serbian receipts covering Latin and Cyrillic scripts, EUR/RSD, skew, darkness, screen capture, cash/change, VAT, discounts, and a reconciliation failure.

| Pipeline | Merchant | Total | Date | Currency | All critical | Reconciliation | Wrong high-confidence | p50 | p95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Tesseract fallback | 80% | 60% | 100% | 100% | 40% | 60% | 3 | 177 ms | 869 ms |
| PP-OCRv6-small / ONNX | 60% | 100% | 100% | 100% | 60% | 60% | 2 | 219 ms | 1,278 ms cold-start inclusive |

Run the benchmark with `python -m qa.bench_ocr`. Use `--ovis-url http://127.0.0.1:8000/v1/chat/completions` to evaluate a local OvisOCR2 vLLM server against the same gates.

## Decision

- Keep RapidOCR 3.9.2 / PP-OCRv6-small as the ordinary CPU path. It is a 7.7M-parameter tier, uses the already-pinned ONNX Runtime dependency, and materially improves the financially critical total field.
- Keep Tesseract only as the no-RapidOCR fallback.
- Do not enable unattended receipt creation. Both measured pipelines still produce wrong high-confidence fields; the review screen remains mandatory.
- Keep OvisOCR2 behind the loopback benchmark adapter until it reaches: merchant ≥80%, total/date/currency ≥95%, all-critical ≥80%, zero wrong-high-confidence results, and acceptable hardware-specific latency.
- Keep PaddleOCR-VL-1.6 for optional complex-document parsing, not routine receipts. Its complete layout-plus-VLM pipeline is materially heavier than PP-OCRv6.

## Small-footprint candidates

- [PP-OCRv6 / RapidOCR](https://rapidai.github.io/RapidOCRDocs/main/model_list/): tiny 1.5M, small 7.7M, and medium 34.5M tiers with ONNX/OpenVINO/Paddle/Torch backends. Small is the current default.
- [OvisOCR2](https://huggingface.co/ATH-MaaS/OvisOCR2): compact 0.8B-class end-to-end document model, Apache-2.0. Official high-throughput inference uses vLLM/Triton, so it is an optional GPU path.
- [GOT-OCR2](https://github.com/Ucas-HaoranWei/GOT-OCR2.0): 580M parameters and broad formatted OCR, but its official stack is CUDA/Flash-Attention oriented and it offers no demonstrated receipt advantage here.
- [PaddleOCR-VL-1.6](https://github.com/PaddlePaddle/PaddleOCR): 0.9B document VLM with an official x64 CPU path and broad language/layout coverage; the app already keeps it in the optional advanced-document dependency set.

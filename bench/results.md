# Formula bench results

One row per `bench.py measure`. "cache": the readings came from the cache, so the time
does not measure the model.

| Date | Reference | pdf2md | Model | Service | Formulas read | Exact | Mean score | s per page | Words lost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-04 | openstax-physics-1 | 0.9.6 | `glm-ocr` | Ollama | zones | 26/29 | 0.965 | 31 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.6 | `mistral-small-3.2-24b-instruct-2506` | scaleway | zones | 17/29 | 0.977 | 4 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.6 | `nvidia/nemotron-3.5-super-vl:free` | openrouter | zones | 16/29 | 0.934 | 7 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.6 | `mistral-medium-3.5-128b` | scaleway | zones | 12/29 | 0.896 | 6 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.6 | `gemma-4-26b-a4b-it` | scaleway | zones | 14/29 | 0.961 | 3 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.6 | `qwen3.5-397b-a17b` | scaleway | zones | 20/29 | 0.966 | 8 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.6 | `qwen3.6-35b-a3b` | scaleway | zones | 21/29 | 0.938 | 4 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.6 | `qwen3.8-27b` | scaleway | zones | 14/29 | 0.949 | 3 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.6 | `deepseek-v4.1-flash-1017` | scaleway | zones | 19/29 | 0.966 | 3 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.6 | `inkling-2-mini` | Ollama | zones | 13/29 | 0.949 | 385 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.7 | `deepseek-ocr` | Ollama | zones | 1/29 | 0.223 | 184 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.7 | `yasserrmd/Nanonets-OCR-s` | Ollama | zones | 17/29 | 0.898 | 733 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.7 | `llamaindex/ocria-1` | Ollama | zones | 11/29 | 0.515 | 73 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.7 | `maternion/LightOnOCR-3:4b` | Ollama | zones | 17/29 | 0.756 | 64 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.7 | `richardyoung/olmocr2:7b-q8` | Ollama | zones | 11/29 | 0.819 | 192 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.7 | `deepseek-ocr`, prompt `Free OCR.` | Ollama | zones | 0/29 | 0.262 | 50 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.7 | `maternion/LightOnOCR-3:4b`, image alone | Ollama | zones | 15/29 | 0.930 | 61 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.7 | `llamaindex/ocria-1`, image alone | Ollama | zones | 10/29 | 0.512 | 72 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.8 | `llamaindex/ocria-1` | Ollama | zones | 21/29 | 0.928 | cache |  |
| 2026-12-05 | openstax-physics-1 | 0.9.8 | `llamaindex/ocria-1`, image alone | Ollama | zones | 20/29 | 0.925 | cache |  |
| 2026-12-05 | openstax-physics-1 | 0.9.8 | `richardyoung/olmocr2:7b-q8` | Ollama | zones | 12/29 | 0.853 | cache |  |
| 2026-12-05 | openstax-physics-1 | 0.9.8 | `qwen4:35b-a3b` | Ollama | zones | 12/29 | 0.951 | 128 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.8 | `hf.co/PaddlePaddle/PaddleOCR-VL-1.6-GGUF`, prompt `Formula Recognition:` | Ollama | zones | 17/29 | 0.954 | 38 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.8 | `hf.co/bartowski/ATH-MaaS_OvisOCR2-GGUF:Q8_0` | Ollama | zones | 19/29 | 0.916 | 15 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.8 | `qwen4:35b-a3b`, with reasoning | Ollama | zones | 21/29 | 0.975 | 270 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.9 | `qwen3.6:35b-a3b` | Ollama | zones | 18/29 | 0.970 | 88 |  |
| 2026-12-05 | openstax-physics-1 | 0.9.9 | `qwen3.6:35b-a3b`, with reasoning | Ollama | zones | 14/29 | 0.916 | 427 |  |
| 2026-12-22 | openstax-physics-1 | 0.9.47 | `lightonocr-3-0.8b`, image alone | scaleway | zones | 0/29 | 0.010 | cache |  |
| 2026-12-23 | openstax-physics-1 | 0.9.53 | `mistral-ocr-latest` | mistral | zones | 21/29 | 0.894 | 3 |  |
| 2026-12-23 | openstax-physics-1 | 0.9.53 | `mistral-ocr-latest` | mistral | page | 23/29 | 0.891 | 2 | 19/2034 |
| 2026-12-24 | openstax-physics-1 | 0.9.61 | `glm-ocr`, prompt `Formula Recognition:` | Ollama | zones | 26/29 | 0.965 | 40 |  |

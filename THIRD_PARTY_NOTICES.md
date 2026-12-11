# Third-party notices / 第三方组件说明

VV-Agent 自身代码以 MIT License 发布。它使用了以下第三方项目/资源，遵循各自的许可证：

| Component | License | Usage |
|---|---|---|
| llama.cpp | MIT | Local LLM inference runtime (`runtime/llama`) |
| Qwen3-4B-Instruct-2507 | Apache-2.0 | Local GGUF model (`models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf`) |
| Qwen2.5-1.5B-Instruct | Apache-2.0 | Fallback low-spec model (`models/vv-qwen2.5-1.5b-instruct-q4_k_m.gguf`) |
| Python 3.11 | PSF License | Embedded Python runtime |
| Node.js / Electron | MIT | Desktop shell (full build) |
| pypdf, python-docx, python-pptx, openpyxl, xlsxwriter, xlrd | BSD/MIT (per project) | Document parsing |
| Pillow | HPND | Image processing |
| numpy | BSD-3-Clause | Numerical / data-analysis dependencies |
| rawpy / LibRaw | MIT / LGPL-2.1 (LibRaw) | RAW image processing |
| Windows OCR (PowerShell WinRT) | OS component | Image OCR |
| Open-Meteo | Free API (attribution) | Weather data |
| Bing | Third-party search | Search snippets in online mode |

Notes:
- The source repository intentionally excludes `runtime/`, `models/` and `app/vendor/` to keep the repo small. Get them from the full portable build.
- The full portable build redistributes third-party binaries; keep their license files (e.g. `runtime/llama/LICENSE-llama.cpp.txt`) when redistributing.
- "The Genius Club" / 《天才俱乐部》 is only an inspiration; no copyrighted content from the novel is included.

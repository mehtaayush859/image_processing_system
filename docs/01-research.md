# 01 — Market & Landscape Research (Phase 1)

Date: 2026-12-05. Sources were gathered by 3 research sub-agents, with full citations in `docs/research/`:
- `research/products.md`: 14 products and OSS projects, with pricing and gaps
- `research/users-and-market.md`: 4 personas and skill counts from 17 job postings
- `research/risks.md`: risks specific to image and AI systems, plus OWASP and ATLAS mappings

**Verification status.** The lead spot-checked these claims on 2026-12-05 with independent searches and confirmed them:
- Pillow CVE-2026-112398 is fixed in 13.0.0 ([Rapid7](https://www.rapid7.com/db/vulnerabilities/cve-2026-112398/), [oss-security](https://openwall.com/lists/oss-security/2026/10/21/24)).
- Thumbor CVE-2026-53501 is an HMAC bypass fixed in 7.8.0 ([NVD](https://nvd.nist.gov/vuln/detail/CVE-2026-53501)).
- The 2026 edition of the OWASP LLM Top 10 exists, and entries 1–5 match ([OWASP](https://genai.owasp.org/resource/owasp-genai-llm-top-10-2026/), [Help Net Security](https://www.helpnetsecurity.com/2026/08/06/owasp-2026-llm-top-10-released/)). Entries 6–10 come from the OWASP GitHub README as read by the sub-agent and have not been independently confirmed.

Prices were read by an automated fetch tool. Re-check them before quoting.

## 1. Summary table

| Area | Key finding | Implication for us |
|---|---|---|
| Image delivery (Cloudinary, imgix, ImageKit, imgproxy, Thumbor) | Mature and fast. imgproxy has strong limits but leaves URL signing **off by default**. Thumbor shipped 6 High advisories in 2026, including a signature bypass | Don't compete on delivery. Compete on *secure defaults* and show the reasoning behind them |
| Cloud vision (Google, AWS, Azure) | Small free tiers: Google 1,000 units/feature/month, AWS 1,000 images/month for 12 months, Azure F0 5,000 transactions/month | Use optional adapters only. Default to a local, free, offline provider |
| Photo libraries (Immich, PhotoPrism) | Immich already does CLIP/SigLIP search in Postgres. Its users ask for text-in-image search (OCR) | Semantic search on its own is a solved, crowded space |
| AI image search OSS (clip-retrieval, rclip) | Research tools and CLIs with little auth or hardening | Search is a feature, not the product |
| Image MCP servers | The official MCP servers repo has none (EverArt is archived). Registry entries are thin wrappers. ImageSorcery has **no path restriction by default**. ImageKit's hosted MCP has good OAuth scoping | **This is a real gap: a secure-by-default image-tools MCP server** |
| Job postings (17, Indeed, 2026-12-05) | Agents / tool calling 12, cloud/containers 12, Python 10, evals 9, LLM security 7, observability 7, RAG 6. MCP, vector DB and embeddings 2 each | Agents, evals and LLM security are the strongest signals. Use RAG, vector DB and MCP as supporting features |
| AI-security postings (6 of 17) | All 6 ask for agents and prompt injection, and 3 ask for threat modeling. They often mention guardrails, sandboxing, least privilege, audit, and OWASP / ATLAS / NIST AI RMF | A threat model, attack tests and evals are worth more than feature count |
| Risks | Parser CVEs (about 50 fixed in Pillow 13.0.0), decompression bombs, image-scaling prompt injection (Trail of Bits 2025), markdown-image exfiltration (EchoLeak), MCP tool poisoning, RAG poisoning, embedding inversion | Each of these becomes a concrete test case |

## 2. Personas (details in research/users-and-market.md)

| Persona | Job to be done | Main pain |
|---|---|---|
| P1 Backend developer accepting uploads | Process untrusted images safely | Parser RCEs and bombs, spoofed MIME types, metadata leakage |
| P2 Team searching an image library | Find images by content, text in the image, or metadata | CLIP can't read text, and permission-aware retrieval is hard |
| P3 AI agent builder | Give an agent safe image tools (often via MCP) | Injection through images, over-privileged tools, tool poisoning |
| P4 Trust & safety / security reviewer | Screen uploads, audit what agents did | No audit trail, and opaque moderation |

## 3. Risks unique to image and AI systems (top 8; full catalogue in research/risks.md)

1. Decoder memory-safety bugs. Mitigate with a pinned Pillow ≥ 13.0.0, an allowlist passed to `Image.open(formats=…)`, and a sandboxed worker with resource limits.
2. Decompression and transform bombs. Cap bytes, pixels, output size and operation count. Our audit reproduced this in our own code.
3. SSRF in fetch-by-URL. Simplest fix: **don't fetch URLs at all** (imgproxy CVE-2025-24354 shows how hard it is to get right).
4. Prompt injection hidden in pixels, OCR text or metadata. Treat everything derived from an image as untrusted data with a provenance label.
5. Excessive agency and tool abuse (LLM03:2026). Use minimal tools, schema-validated arguments, scopes, and budgets.
6. Exfiltration through rendered output, such as markdown image URLs. Never render URLs the model emits.
7. MCP-specific risks: tool poisoning, token passthrough, confused deputy. Follow the MCP security best practices.
8. RAG risks: poisoning, cross-tenant leakage, embedding inversion. Use server-side filters, provenance, and treat vectors as sensitive.

## 4. Gaps I can fill (honest)

1. **A secure-by-default image-tools MCP server and agent.** Opaque asset IDs instead of paths, no URL fetch, hard limits, per-tool scopes, an audit log, and confirmation for destructive actions. This is a real gap, but ImageKit already does OAuth scoping well.
2. **A pre-flight injection scanner for images.** It runs OCR at the resolution the model will actually see, including the downscaled size, which is the Trail of Bits attack. It flags instruction-like text and suspicious metadata, and labels provenance before anything reaches an LLM. This is novel and squarely a security skill. *Opinion: the strongest differentiator.*
3. **A threat model plus a regression suite built from real CVEs and attack classes.** Few small projects publish this.
4. **Agent evaluation that includes adversarial cases**, not just how often the agent completes tasks.
5. **Small, injection-aware multimodal search** (CLIP + OCR + EXIF filters) as the "untrusted data" source the agent reads from. Do not compete with Immich on quality.

Not gaps (avoid): delivery and CDN performance, polished photo-library UX, cloud-vision accuracy.

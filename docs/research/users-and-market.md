# Users & Market Research — Secure AI Image Service

Researched 2026-12-05. Every fact has a URL with "(accessed 2026-12-05)". Lines marked
**Opinion** are judgment, not evidence. **UNVERIFIED** means it could not be confirmed.

## Summary

| Question | Finding | Evidence strength |
|---|---|---|
| Strongest user pain with real evidence | Untrusted image input. Image parsers have exploitable CVEs, and images can carry hidden prompt injections for multimodal agents | Strong (NVD/Red Hat, Trail of Bits, OWASP) |
| Most demanded skill (17 postings) | AI agents / tool calling: 12 of 17 | Direct count |
| Next most demanded | Cloud/containers 12, Python 10, LLM evals 9, prompt injection / LLM security 7, observability 7, RAG 6 | Direct count |
| Rare in postings | MCP 2, vector DB 2, embeddings 2, gRPC 2, multimodal 1, explicit OpenTelemetry 1 | Direct count |
| Security-role pattern | All 6 AI-security postings ask for agents / tool calling; 6 of 6 ask for prompt injection or LLM security; 3 ask for threat modeling | Direct count |
| Industry report | ISC2 2025: 41% of respondents named AI as the top skill needed, with cloud security next at 36% | Verified (ISC2) |
| Direction implication (Opinion) | **A (secure MCP image tools) + C (ingestion and security agent)** matches the security-role signals best. B (RAG) is common in AI-engineer roles, but a plain RAG demo is a weak signal for security roles | Opinion grounded in the counts |

---

## Part 1 — Personas

### P1. Backend or platform developer who must accept user image uploads
- **Jobs to be done:** accept, validate, transform, and store user images without turning the image parser into an RCE or data-leak path.
- **Pains (evidence):**
  - With a crafted PNG, ImageMagick can read arbitrary server files and embed them in the output image (CVE-2022-44268, CVSS 6.5). https://access.redhat.com/security/cve/CVE-2022-44268 ; https://nvd.nist.gov/vuln/detail/CVE-2022-44268 (accessed 2026-12-05)
  - libwebp heap overflow CVE-2023-4863. Google said an exploit "exists in the wild", and it was fixed in libwebp 1.3.2. https://access.redhat.com/security/cve/CVE-2023-4863 ; https://snyk.io/de/blog/critical-webp-0-day-cve-2023-4863 (accessed 2026-12-05)
  - OWASP says Content-Type headers can be spoofed and that rewriting an image "does not guarantee that all malicious content is removed". https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html (accessed 2026-12-05)
- **Current workarounds:** a restrictive ImageMagick `policy.xml` (Red Hat, above); OWASP controls: extension allowlist, signature check, random server-side names, size limits, decode → re-encode with metadata stripped, storage outside the webroot (OWASP, above). **Opinion:** many teams hand this to a managed image CDN and don't sandbox their own decoders.

### P2. Team searching a large image library (photos, screenshots, scanned docs)
- **Jobs to be done:** find images by content ("whiteboard from Q3 planning"), by the text inside them, and by metadata, without hand-tagging.
- **Pains (evidence):**
  - The Immich feature request for OCR says CLIP is not good at detecting text in images. Users want OCR for screenshots and signs. https://github.com/immich-app/immich/discussions/3168 (accessed 2026-12-05)
  - Immich docs say larger CLIP models give more accurate results but run slower, and that the best model varies by language. https://docs.immich.app/features/searching (accessed 2026-12-05)
  - OWASP LLM08:2025 (Vector & Embedding Weaknesses) warns that embedding stores can leak sensitive data or be poisoned. RAG over private images needs permission-aware retrieval. Source: OWASP list as summarized by https://www.hackerone.com/blog/owasp-top-10-llms-2025-how-genai-risks-are-evolving (accessed 2026-12-05). The 2026 renumbering to LLM09 is **UNVERIFIED**.
- **Current workarounds:** filenames, folders, manual tags; separate local OCR add-ons (PaddleOCR is suggested in discussion #3168, above). **Opinion:** hybrid search (CLIP embeddings + OCR text + EXIF filters) is the obvious gap. Tools like Immich already ship it, so a portfolio project needs a different angle, such as security.

### P3. AI agent builder who needs safe image tools for an agent
- **Jobs to be done:** let an agent resize, crop, inspect, or OCR images through tools (often MCP) without the agent being hijacked or over-privileged.
- **Pains (evidence):**
  - Image-scaling prompt injection: instructions that are invisible at full resolution appear after downscaling. Trail of Bits demonstrated calendar-data exfiltration through Gemini CLI and Vertex AI Studio, among others, and released the "Anamorpher" tool. https://blog.trailofbits.com/2025/08/21/weaponizing-image-scaling-against-production-ai-systems/ (accessed 2026-12-05)
  - OWASP LLM01:2025 explicitly covers multimodal injection. One example scenario hides a prompt in an image. https://genai.owasp.org/llmrisk/llm01-prompt-injection/ (accessed 2026-12-05)
  - MCP tool poisoning: hidden instructions in tool descriptions (an `add` tool that read `~/.ssh/id_rsa` via Cursor). https://invariantlabs.ai/blog/mcp-security-notification (accessed 2026-12-05; primary post found in search, not opened)
  - The MCP spec's security best practices name token passthrough (forbidden), SSRF, confused deputy, state-handle hijacking, local server compromise, and scope minimization. https://modelcontextprotocol.io/specification/draft/basic/security_best_practices (accessed 2026-12-05)
  - OWASP Top 10 for Agentic Applications (2026) was released on 2025-12-09. https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/ (accessed 2026-12-05). Entry names such as ASI01 Agent Goal Hijack and ASI02 Tool Misuse come from a secondary source: https://paloaltonetworks.com/blog/cloud-security/owasp-agentic-ai-security/ (accessed 2026-12-05)
- **Current workarounds:** Trail of Bits advises against downscaling in agentic systems, or showing the user what the model actually sees (above). MCP spec: sandbox local servers, use stdio, least-privilege scopes (above). **Opinion:** most community MCP servers run with the user's full privileges and no input sanitization.

### P4. Trust & safety / security reviewer
- **Jobs to be done:** detect known-bad or policy-violating images at ingestion, keep an audit trail, and review AI-flagged items quickly.
- **Pains (evidence):**
  - Cloudflare notes that an exact hash changes completely after even a slight alteration, so its CSAM tool uses fuzzy hashing and raises detection events. https://blog.cloudflare.com/a-simpler-path-to-a-safer-internet-an-update-to-our-csam-scanning-tool/ ; https://developers.cloudflare.com/cache/reference/csam-scanning/ (accessed 2026-12-05)
  - Security teams want agent actions to be "observable, auditable, and attributable", with human-in-the-loop controls (Veracode posting, Part 2 #3). Plaid wants guardrails, sandboxes, and AI identity tracking (Part 2 #4).
- **Current workarounds:** perceptual-hash matching services, vendor moderation APIs, manual review queues. **Opinion:** an AI moderation agent is only credible when it has deterministic pre-filters, calibrated thresholds, and a human review path. Otherwise reviewers won't trust it.

---

## Part 2 — Market signals (17 postings)

**Method:** postings were found with the Indeed job search API on 2026-12-05 and read in full. "Posted" is Indeed's date.
They were **not** cross-checked on company career pages, so treat each as current-per-Indeed only. Two have
caveats (#15, #16). Y = explicitly asked for; ~ = implied or partial; blank = absent.

| # | Role (company) — posted | Track | RAG | VecDB | Emb | Agents/tools | MCP | Evals | Obs | MM | PI/LLM-sec | Threat model | SSDLC | Cloud/cont. | Py | Go | gRPC |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Security Eng, AI Native Dev (Cerebras) — 2026-12-02 | Sec | | | | Y | | Y | | | Y | Y | Y | ~ | Y | Y | |
| 2 | AI Security Architect (FM) — 2026-11-18 | Sec | Y | | | Y | | | Y | | Y | Y | ~ | Y | | | |
| 3 | AI Security Engineer (Veracode) — 2026-12-01 | Sec | | | | Y | | | Y | | Y | Y | Y | Y | Y | | |
| 4 | AI Security Engineer (Plaid) — 2026-09-19 | Sec | | | | Y | | | | | Y | | Y | ~ | | | |
| 5 | Applied AI Security Research Eng (Lockheed Martin) — 2026-12-04 | Sec | Y | | | Y | | Y | ~ | | Y | ~ | | Y | Y | | |
| 6 | Research Eng, AI Security (Tolmo) — 2026-11-02 | Sec | | | | Y | | Y | | | Y | | | | Y | Y | |
| 7 | AI Engineer, Agentic (Navy Federal CU) — 2026-10-17 | AI | Y | Y¹ | Y | Y | | Y | ~ | | ~ | | | Y | Y | | |
| 8 | AI/ML Eng, GenAI & LLM (Peraton) — 2026-12-04 | AI | Y | Y² | Y | Y | | Y³ | ~ | | ~ | | ~ | Y | Y | | |
| 9 | AI Solutions Engineer (Baker Tilly) — 2026-12-04 | AI | | | | Y | Y | | | | | | | Y | Y | | |
| 10 | ML Engineer, Creator Studio (Apple) — 2026-12-03 | AI | Y | | | Y | | Y | | Y | | | | | Y | | |
| 11 | SWE, Agent Eval Platform (ServiceNow) — 2026-12-03 | AI/BE | | | | Y | | Y | Y⁴ | | | | | | Y | Y | Y |
| 12 | Staff SWE, Consumer 360 (Credit Acceptance) — 2026-10-22 | BE | Y | | | Y | Y | Y | Y | | Y | | | Y | ~ | | |
| 13 | Sr Backend SWE, Core Backend (Crusoe) — 2026-09-03 | BE | | | | | | | Y | | | | | Y | | Y | Y |
| 14 | Sr Full Stack Eng, Backend (VibeIQ) — 2026-10-27 | BE | | | | | | Y | Y | | | | | Y | | | |
| 15 | Senior Backend Engineer (Kaleido) — 2026-05-18 ⚠ | BE | | | | | | | Y | | | | | Y | ~ | Y | |
| 16 | Cloud Software Engineer (Akamai) — 2026-11-06 ⚠ | BE | | | | | | | ~ | | | | | Y | Y | Y | |
| 17 | Software Engineer, AI-Native (Libra Solutions) — 2026-12-02 | BE | | | | ~ | | | | | | | | Y | | | |
| | **Count Y (Y+~)** | | **6** | **2** | **2** | **12 (13)** | **2** | **9** | **7 (11)** | **1** | **7 (9)** | **3 (4)** | **3 (5)** | **12 (14)** | **10 (12)** | **6** | **2** |

¹ "Vector Databases & Graph Databases", no product named. ² Pinecone, ChromaDB, pgvector. ³ names RAGAS, DeepEval.
⁴ the only posting to name OpenTelemetry (SDKs, collectors, span propagation).
⚠ #15 was posted more than 6 months ago, so whether it is still current is **UNVERIFIED**. #16 has generic Indeed-style text
(e.g. "Work Location: In person") and was not confirmed on akamai.com, so its authenticity is **UNVERIFIED**.

**Posting URLs** (all accessed 2026-12-05):
1 https://to.indeed.com/aagwq8fptc74 · 2 https://to.indeed.com/aa6yp9xfxxdc · 3 https://to.indeed.com/aakq97rx88dd ·
4 https://to.indeed.com/aasfbpz6c9jw · 5 https://to.indeed.com/aagcht89lj77 · 6 https://to.indeed.com/aa6npmfmph98 ·
7 https://to.indeed.com/aaynxlcvxb2b · 8 https://to.indeed.com/aapnxntqh8ww · 9 https://to.indeed.com/aangpxqn97qw ·
10 https://to.indeed.com/aar722dpjqjv · 11 https://to.indeed.com/aazlyvn9vbyy · 12 https://to.indeed.com/aa676ssybskv ·
13 https://to.indeed.com/aatg6bljvlkq · 14 https://to.indeed.com/aargsn67vzsw · 15 https://to.indeed.com/aa6ny49wrwry ·
16 https://to.indeed.com/aayt6bdrtzxk · 17 https://to.indeed.com/aacxj2pp2gwg

### Breakdown by track
- **Security (6):** agents/tool calling 6/6 and PI/LLM security 6/6. Threat modeling 3/6, evals 3/6, secure SDLC 3/6 (+1 ~), cloud 3/6 (+2 ~).
  Frameworks named: OWASP LLM Top 10 (#2, #3), MITRE ATLAS (#2, #3), NIST AI RMF (#2, #3), OWASP Agentic guidance (#2).
  Recurring phrases: "guardrails", "sandboxes", "least-privilege access for agent actions", "AI identities",
  "approval gates", "observable, auditable, and attributable" (#3, #4). RAG appears only twice and vector DBs never.
- **AI/ML engineer (5, counting #11):** agents 5/5, evals 5/5, RAG 3/5, vector DB and embeddings 2/5, MCP 1/5, multimodal 1/5.
- **Backend (6):** cloud/containers 6/6, observability 5/6 (+1 ~). AI features show up in 3/6 (#12 asks for production agents with MCP,
  evals, guardrails, and prompt-injection awareness; #14 asks for LLM features with evaluation; #17 asks for AI-assisted SDLC). gRPC appears in 1/6 (#13), and Go in 3/6.
- **MCP:** named twice (#9, #12), both alongside AWS Bedrock AgentCore. Thin in absolute terms, but #12 frames it
  as "governed agent tools (e.g., MCP), with guardrails, offline and online evaluations, observability".

### Industry reports (verified only)
- ISC2 2025 Cybersecurity Workforce Study (published 2025-12-04; n=16,029; fielded May–Jun 2025): 41% cited AI as a top
  skill needed, with cloud security next at 36%. https://www.isc2.org/Insights/2025/12/ISC2-publishes-2025-cybersecurity-workforce-study (accessed 2026-12-05)
- OWASP Top 10 for Agentic Applications 2026 (released 2025-12-09) and OWASP LLM Top 10 2025 are standards that postings #2 and #3
  name directly (URLs in Part 1). No vendor hiring survey with verifiable numbers on AI-security headcount was found; any such figures are **UNVERIFIED**.

### Small-sample caveat
17 postings from one board (Indeed, US-heavy) on one day is a directional signal, not a market statistic. Frontier-lab
and big-tech career pages (Greenhouse/Ashby) were not sampled, and LinkedIn was not used.

---

## Part 3 — What would credibly demonstrate each skill (Opinion, grounded in posting language)

| Skill (posting count) | Credible signal in this project | "Toy" signal to avoid |
|---|---|---|
| Agents / tool calling (12) | Agent calls narrowly scoped image tools with typed schemas, per-tool allowlists, and human approval for destructive ops | Chatbot wrapper that forwards prompts to an API |
| Prompt injection / LLM security (7) | Documented attack suite (image-scaling injection à la Anamorpher, OCR-text injection, tool-description poisoning) with before/after mitigation results in CI | Regex "jailbreak filter" with no adversarial tests |
| Evals (9) | Versioned eval set with metrics gating merges: attack success rate, false-positive rate, retrieval precision@k | "Looks good to me" screenshots |
| Threat modeling (3, every architect role) | STRIDE / OWASP-Agentic threat model with trust boundaries (uploader → decoder → model → tools → store), mapped to tests | Generic checklist pasted into the README |
| Secure SDLC (3+2) | Pinned deps, SAST/dep scan, SBOM, signed images, fuzzing the decode path (CVE-2022-44268 / CVE-2023-4863 class) | "Uses HTTPS" |
| MCP (2) | MCP server following the spec's security practices: no token passthrough, scoped auth, stdio or authenticated HTTP, sandboxed decoder | MCP server exposing `run_shell` or unrestricted filesystem access |
| Observability (7; OTel 1) | OpenTelemetry traces spanning gRPC → tool call → model call, plus an audit log of agent actions (who/what/why) | print() logging |
| Cloud/containers (12) | Hardened container (non-root, read-only FS, seccomp), compose/K8s manifest, IaC | "Runs on my laptop" |
| RAG / vector DB / embeddings (6/2/2) | Hybrid image search (CLIP + OCR + EXIF) with permission-aware retrieval and a poisoning test (OWASP LLM08) | Single-PDF "chat with your docs" |
| Multimodal (1) | Vision model used for captioning or moderation, with a preview of exactly what the model sees (Trail of Bits advice) | Calling a vision API once in a notebook |
| Go / gRPC (6/2) | Keep the existing gRPC surface; optionally a small Go sidecar (e.g. an egress-filtering proxy) | Rewriting in Go for the sake of it |

**Bottom line (Opinion):** security postings consistently ask for *agents + prompt injection + guardrails/sandboxing +
audit/observability + threat modeling*. That overlaps most with **A** (secure MCP image tools) plus the ingestion
hardening from **C**. **B** is worth adding only as a bounded feature with permission-aware retrieval and poisoning
tests, which turns a common AI-engineer signal into a security signal.

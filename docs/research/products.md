# Product & OSS Landscape: Image Processing, Vision APIs, AI Image Search, Image MCP Servers

Researched 2026-12-05. Every fact cites its source; all sources accessed 2026-12-05.
"UNVERIFIED" means the official source did not confirm it. Star counts are from the GitHub page on that date.
Method note: pages were read with an automated fetch-and-summarize tool. Re-check prices before quoting them.

## Summary table

| Name | Category | How it works | Cost / free tier | License | Key gap |
|---|---|---|---|---|---|
| Cloudinary | Image SaaS / CDN | URL-based transforms, DAM, AI add-ons, official MCP servers | Free: 25 credits/mo; Plus $99/mo | Proprietary | Credit pricing is opaque; agent access via API key/secret or OAuth |
| imgix | Image SaaS / CDN | URL-parameter rendering over your origin | 30-day trial (100 credits); Starter $25/mo | Proprietary | No permanent free tier |
| ImageKit | Image SaaS / CDN / DAM | URL transforms + DAM; hosted MCP (DAM/Admin/DevTools) | Free: 20 GB bandwidth, 3 GB storage; Lite $9/mo | Proprietary | MCP docs show no read-only mode or MCP audit log |
| imgproxy | Self-hosted image server | Go + libvips; signed URLs; many limits | OSS free; Pro $49/mo or $499/yr | Apache-2.0 | Signing off by default; private source IPs allowed by default |
| Thumbor | Self-hosted image server | Python; HMAC-SHA1 signed URLs; filters | OSS free | MIT | 6 High-severity GHSAs (2026-06-10), fixed in 7.8.0 |
| Google Cloud Vision | Cloud vision API | Labels, OCR, SafeSearch per image | 1,000 units/feature/mo free; $1.50/1k after | Proprietary | Per-feature billing; images leave your infra |
| AWS Rekognition | Cloud vision API | Labels, text, moderation, faces | 1,000 images/mo per group for 12 mo; $0.001/image | Proprietary | Legacy free-tier terms vs. new credit plan (see section) |
| Azure AI Vision | Cloud vision API | Image Analysis: tags, captions, OCR, embeddings | F0: 5,000 tx/mo, 20/min; USD S1 price UNVERIFIED | Proprietary | Pricing page shows "$-" placeholders |
| Immich | Self-hosted photo app | CLIP/SigLIP embeddings in Postgres + VectorChord; faces, OCR | Free (self-host) | AGPL-3.0 | Personal-library tool, not an API or agent tool surface |
| PhotoPrism | Self-hosted photo app | Local ONNX labels/NSFW/faces; optional Ollama/OpenAI captions | Free OSS (paid tiers not checked) | AGPL-3.0 | Docs page doesn't mention CLIP/vector semantic search |
| clip-retrieval | AI image-search OSS | CLIP inference -> autofaiss index -> Flask backend + UI | Free | MIT | Batch/research-oriented; little auth or hardening shown |
| rclip | AI image-search OSS | OpenCLIP ViT-B/32, local CLI index | Free | MIT | Single-user CLI; no service/API |
| ImageSorcery MCP | Image MCP server (OSS) | OpenCV + YOLO + EasyOCR tools over MCP | Free | MIT | No path restriction by default; symlinks not resolved |
| Cloudinary / ImageKit MCP | Vendor image MCP servers | Remote MCP over vendor APIs | Tied to vendor plans | MIT (Cloudinary repo) / n/a | Vendor lock-in; security depends on the vendor account model |

---

## 1. Image processing / delivery

### Cloudinary
- Hosted image/video platform: URL-based transformations, storage, delivery, DAM (https://cloudinary.com/pricing, accessed 2026-12-05).
- Free plan: 25 monthly credits, 3 users, 1 account. 1 credit = 1,000 transformations OR 1 GB managed storage OR 1 GB image bandwidth (https://cloudinary.com/pricing, accessed 2026-12-05).
- Cheapest paid plan: Plus, $99/mo monthly or $89/mo billed yearly (https://cloudinary.com/pricing, accessed 2026-12-05).
- Official MCP servers: Asset Management, Environment Config, Structured Metadata, Analysis, Video, MediaFlows. They run remote (OAuth2 by default, or API key/secret in headers) or local via npm with env-var credentials. Repo is MIT, 10 stars (https://github.com/cloudinary/mcp-servers, accessed 2026-12-05).
- Gap: the header-credential mode puts a full API secret in the MCP client config. Cloudinary's MCP docs say nothing about per-tool scoping (UNVERIFIED either way).

### imgix
- URL-parameter image rendering and CDN in front of your own storage origin (https://imgix.com/pricing, accessed 2026-12-05).
- Free trial: 30 days, 100 credits, no card. The page shows no permanent free tier (https://imgix.com/pricing, accessed 2026-12-05).
- Plans: Starter $25/mo (100 credits), Basic $75/mo (375), Midrange $150/mo (830), Growth $300/mo (1,875), Growth Plus $500/mo (3,570), Enterprise custom (https://imgix.com/pricing, accessed 2026-12-05).
- Official imgix MCP server: UNVERIFIED (not searched in depth).
- Gap: no free tier for hobby/portfolio use. Proprietary.

### ImageKit
- Image/video CDN with URL transformations and a DAM (https://imagekit.io/plans/, accessed 2026-12-05).
- Free "Forever free" plan: 20 GB bandwidth/mo, 3 GB DAM storage, 500 video units, 650 extension units, 2 users, 25 MB image upload limit. Lite plan $9/mo plus pay-as-you-go (https://imagekit.io/plans/, accessed 2026-12-05).
- Hosted MCP servers: DAM (`imagekit.io/mcp/dam`) and Admin (`imagekit.io/mcp/admin`) use account sign-in with a consent screen where you pick permissions. DevTools (`search_docs`, `transformation_builder`) needs no auth (https://imagekit.io/docs/mcp-server, accessed 2026-12-05).
- Strength: consent-based scoping, role limits, revocable grants, and the agent never sees API keys (https://imagekit.io/docs/mcp-server, accessed 2026-12-05).
- Gap: the docs only *recommend* human review of destructive operations (bulk delete, cache purge). They show no built-in confirmation step, read-only mode, or MCP audit log (https://imagekit.io/docs/mcp-server, accessed 2026-12-05).

### imgproxy
- "Fast and secure standalone server for resizing, processing, and converting images on the fly." Written in Go on libvips. Apache-2.0, 11.2k stars (https://github.com/imgproxy/imgproxy, accessed 2026-12-05).
- Pro: $49/mo or $499/yr (max 16 workers). 14-day trial. Adds advanced compression, watermarks, video previews (https://imgproxy.net/pricing/, accessed 2026-12-05).
- Documented security options and defaults (https://docs.imgproxy.net/configuration/options, accessed 2026-12-05):
  - `IMGPROXY_KEY`/`IMGPROXY_SALT` URL signing: **disabled by default**. `IMGPROXY_SECRET` bearer token: optional.
  - `IMGPROXY_MAX_SRC_RESOLUTION` 50 MP. `MAX_SRC_FILE_SIZE` 0 (off). `MAX_ANIMATION_FRAMES` 1. `MAX_RESULT_DIMENSION` 0 (off). `MAX_REDIRECTS` 10.
  - SSRF controls: `ALLOWED_SOURCES` blank (all allowed). Loopback and link-local sources blocked by default, **private network addresses allowed by default (true)**.
  - `IMGPROXY_SANITIZE_SVG` true. TIFF limit 50 MB, SVG limit 10 MB. Optional AES-CBC source-URL encryption.
- Gap: secure, but only if you configure it. The defaults leave signing off and private IPs reachable.

### Thumbor
- "Open-source photo thumbnail service by globo.com": on-demand crop, resize, filters, smart cropping. MIT, 10.5k stars, Python (https://github.com/thumbor/thumbor, accessed 2026-12-05).
- Security model: HMAC-SHA1 over options + path, 28-char signature prefix, `SECURITY_KEY` (https://thumbor.readthedocs.io/en/latest/security.html, accessed 2026-12-05). `MAX_WIDTH`/`MAX_HEIGHT` default 0 (no limit). Docs warn to set `ALLOW_UNSAFE_URL = False` in production (https://thumbor.readthedocs.io/en/latest/configuration.html, accessed 2026-12-05).
- Security history: 6 advisories, all rated High, published 2026-06-10. They cover an ALLOWED_SOURCES regex bypass, an HMAC validation bypass (CVE-2026-53501, `<=7.7.7`, patched 7.8.0), file_loader path traversal, and three DoS bugs (convolution divide-by-zero, ReDoS, unbounded proportion resize) (https://github.com/thumbor/thumbor/security/advisories, https://github.com/thumbor/thumbor/security/advisories/GHSA-mw3h-qjxj-6xg9, accessed 2026-12-05).
- Gap: a good case study. Signature checks, source allowlists, and parameter bounds were each bypassable, which is exactly the threat model an image service must test.

## 2. Cloud vision APIs

### Google Cloud Vision
- Per-image features: Label Detection, Text Detection (OCR), SafeSearch, and others. Each feature applied to an image is 1 unit (https://cloud.google.com/vision/pricing, accessed 2026-12-05).
- Free: first 1,000 units/month per feature (https://cloud.google.com/vision/pricing, accessed 2026-12-05).
- Labels/OCR/SafeSearch: $1.50 per 1,000 units for 1,000–5M. Above 5M: labels $1.00, OCR and SafeSearch $0.60 (https://cloud.google.com/vision/pricing, accessed 2026-12-05).
- The general Google Cloud offer is $300 in free credits (not Vision-specific) (https://cloud.google.com/vision/pricing, accessed 2026-12-05).
- Gap: images leave your infrastructure, and cost multiplies per feature. Fine as an optional provider behind an interface, not as the CI default.

### AWS Rekognition (Image)
- Group 2 APIs include DetectLabels, DetectText, DetectModerationLabels, DetectFaces. Group 1 holds face-collection APIs (https://aws.amazon.com/rekognition/pricing/, accessed 2026-12-05).
- Free tier: 1,000 images/mo for each of Group 1 and Group 2, for 12 months (https://aws.amazon.com/rekognition/pricing/, accessed 2026-12-05).
- Price: $0.0010/image for the first 1M images/mo, in both groups (https://aws.amazon.com/rekognition/pricing/, accessed 2026-12-05).
- Since 2025-07-15, new AWS customers get up to $200 in Free Tier credits instead. The free plan lasts 6 months, and credits must be used within 12 months (https://aws.amazon.com/rekognition/pricing/, accessed 2026-12-05). Whether the 1,000-image allowance still applies to new accounts is UNVERIFIED.
- Gap: same data-egress concern as Google. Moderation labels are probabilistic and need thresholds and human review.

### Azure AI Vision (Image Analysis)
- Features: Tag, OCR, Caption, Read, Dense Captions, plus image/text embeddings (https://azure.microsoft.com/en-us/pricing/details/cognitive-services/computer-vision/, accessed 2026-12-05).
- Free F0: 5,000 transactions/month, 20/minute. Availability varies by region (same URL, accessed 2026-12-05).
- S1 USD price: **UNVERIFIED**. The US page shows "$-" placeholders. The China page lists ¥6.36 (Group 1) and ¥9.54 (Group 2) per 1,000 transactions for 0–1M (https://www.azure.cn/en-us/pricing/details/cognitive-services/, accessed 2026-12-05). A search snippet quoted Image Embeddings at $0.1/1k, but I did not open that page (UNVERIFIED).
- Retirement notices: none seen on the pricing page. Deprecation docs not checked (UNVERIFIED).
- Gap: the most generous free transaction count of the three, but pricing is hard to read.

## 3. Self-hosted photo / DAM with AI search

### Immich
- "High performance self-hosted photo and video management solution." AGPL-3.0, ~120.9k stars (https://github.com/immich-app/immich, accessed 2026-12-05).
- Smart search: a separate ML service creates CLIP-style embeddings. They are stored in Postgres with the **VectorChord** extension (https://docs.immich.app/features/searching, accessed 2026-12-05). If several extensions are installed, it prefers VectorChord, then pgvector (https://docs.immich.app/install/environment-variables, accessed 2026-12-05).
- Models are swappable in admin settings and include multilingual (nllb, xlm, siglip2) options. The docs use `ViT-B-16-SigLIP__webli` as an example. The default model name is UNVERIFIED (https://docs.immich.app/features/searching, accessed 2026-12-05).
- You can also search by faces ("People") and OCR text in images (https://docs.immich.app/features/searching, accessed 2026-12-05).
- Gap: a full consumer app. It isn't built as a security-focused API or an agent tool surface. Very strong on UX and scale, so don't try to compete there.

### PhotoPrism
- "AI-powered, privacy-first app" for photos. AGPL-3.0, 40.5k stars (https://github.com/photoprism/photoprism, accessed 2026-12-05).
- Built-in local ONNX models handle labels and NSFW detection (224 px) and faces (YuNet detection, SFace embeddings). Legacy FaceNet/TensorFlow remains for old libraries (https://docs.photoprism.app/user-guide/ai/, accessed 2026-12-05).
- Optional captions and labels via Ollama (self-hosted) or the OpenAI API (cloud, needs a key) (https://docs.photoprism.app/user-guide/ai/, accessed 2026-12-05).
- Gap: the AI docs page doesn't mention CLIP/vector semantic search. Whether PhotoPrism has it is UNVERIFIED. Paid membership tiers not checked.

## 4. AI image-search OSS and image agents

### clip-retrieval (rom1504)
- "Easily compute clip embeddings and build a clip retrieval system with them." MIT, 2.8k stars (https://github.com/rom1504/clip-retrieval, accessed 2026-12-05).
- Pipeline: `clip inference` (default ViT-B/32, open_clip/HF backends) writes NumPy + Parquet. `clip index` builds a Faiss index via autofaiss. `clip back` is a Flask kNN service with optional NSFW/violence filters. `clip front` is a web UI (same URL).
- README claim: 100M embeddings in ~20 h on an RTX 3080 (project's own claim, not verified here).
- Gap: research and bulk-indexing focus. The README shows no auth, rate limiting, or upload hardening. Last-commit date UNVERIFIED.

### rclip
- "grep for images – local, offline image search for the terminal." MIT, 1.1k stars (https://github.com/yurijmikhalevich/rclip, accessed 2026-12-05).
- Uses OpenCLIP ViT-B/32 and supports text, image, or combined queries. Indexing is incremental. The index stays local, and its storage format (SQLite?) is UNVERIFIED (same URL).
- Gap: single-user CLI, with no service, multi-tenant, or agent interface.

### ImageSorcery MCP (example of an OSS image "agent tool" server)
- MCP server with 17 local tools: crop, resize, rotate, blur, draw, `detect` (YOLO), `find` (CLIP), `ocr` (EasyOCR), metainfo. MIT, 338 stars (https://github.com/sunriseapps/imagesorcery-mcp, accessed 2026-12-05).
- Security, per its README: **file paths are unrestricted by default**. `IMAGESORCERY_AVAILABLE_PATHS` is a path-string check that doesn't resolve symlinks. Sample configs auto-approve all tools. HTTP mode can bind 0.0.0.0, and the README gives no auth guidance (same URL).
- Gap: shows the typical agent-tool risk profile (path traversal, unauthenticated transport, auto-approval) that a security-first server could address.

## 5. MCP servers for image tasks

- Official `modelcontextprotocol/servers` repo: 7 reference servers (Everything, Fetch, Filesystem, Git, Memory, Sequential Thinking, Time). None is image-focused. The only image entry, EverArt (AI image generation), is **archived**. 92.6k stars (https://github.com/modelcontextprotocol/servers, accessed 2026-12-05).
- The official MCP Registry has many third-party image servers, for example `ai.pictomancer/image-processing`, `co.byondr/image-tools`, `com.bestremotetools/image-resize-convert-compress-crop`, and `co.kymac.ocr/image-ocr`. Many list no source repository (https://registry.modelcontextprotocol.io/v0/servers?search=image&limit=50, accessed 2026-12-05). Their quality and security are UNVERIFIED.
- Vendor servers: Cloudinary (6 remote/local servers, see §1) and ImageKit (hosted DAM/Admin/DevTools, see §1).
- Gap: the registry is crowded with thin wrappers that list no repo. There is no widely known reference "secure image-ops MCP server" with published threat model, limits, and tests (absence claim based on the searches above only, UNVERIFIED beyond them).

---

## Gaps a solo portfolio project could credibly fill

1. **Security-first image-ops MCP server.** Incumbents' MCP servers are API wrappers (Cloudinary, ImageKit), and OSS ones default to open file access (ImageSorcery). A small server could be secure by default: no filesystem paths (opaque asset IDs only), pixel and file-size caps like imgproxy's, SSRF-safe fetch (deny private, loopback, and link-local addresses), format allowlist, per-tool scopes, and a confirmation flag for destructive ops. Honest caveat: ImageKit already does OAuth consent scoping well.
2. **Published threat model + regression tests derived from real CVEs.** Turn Thumbor's 2026 advisories (signature bypass, allowlist regex bypass, path traversal, filter DoS) and imgproxy's documented limits into a concrete test suite: decompression bombs, oversized animations, SVG scripts, URL-signature tampering. Few small projects ship this. It's a credible security-engineering artifact.
3. **Prompt-injection-aware semantic search.** CLIP/OCR/caption RAG is well served (Immich, clip-retrieval, rclip). The less-covered angle is treating OCR text and captions as *untrusted* input to agents (provenance tags, output encoding, eval cases with injected text in images). Don't compete on search quality or UX. Immich is far ahead.
4. **Provider-abstracted moderation pipeline with offline default.** Google, AWS, and Azure all offer moderation/labels with small free tiers (1,000/mo; 1,000/mo for 12 mo; 5,000/mo). A pluggable interface with a deterministic local mock for CI, plus optional cloud adapters, shows good engineering without depending on paid APIs.
5. **Audit logging and per-call authorization for agent image actions.** ImageKit's docs recommend human review but show no MCP audit log. A structured, tamper-evident action log (who/what tool/which asset/result) is small to build and easy to demo.
6. **Hardened ingestion: strip and inspect metadata.** EXIF/GPS stripping, MIME sniffing vs. declared type, and re-encoding before any AI step. These are standard features in incumbents, so the value is in clear docs and tests, not novelty.
7. **Be honest about scope.** Don't pitch this as a Cloudinary/imgix/imgproxy competitor on performance or delivery. libvips-based imgproxy and the CDNs will win. Pitch it as a reference implementation of a *secure* AI image service.

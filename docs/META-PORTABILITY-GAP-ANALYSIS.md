# Meta Data Portability — Phase I gap analysis (first pass, 2026-11-28)

Phase I of the Meta Data Portability project plan: what the plan assumes,
what Meta and the DTI Trust Registry actually require, and where Written
stands against it today. A first pass from the repository and the public
documentation — the rows marked **verify** need the live database, the
consoles, or the official CASA/"Cloud App and Config" test lists.

## 1. What the requirements actually are (checked 2026-11-28)

**Meta's chain** (Meta Data Portability docs, onboarding guide, core data types):
DTI Trust Registry entry → verified Meta Business Manager → developer account
(Platform Terms) → a *Data Transfer* app (Data Portability Terms) → pre-approval
form → Meta tests end to end → release by email.

- **Typed data, Level 1 is enough:** Instagram *Stories and Posts* (photos,
  videos, media, social posts), *Threads Posts*, Facebook photos, videos,
  posts and events — **the user's own content only**.
- **Not typed for Instagram or Threads:** liked posts, saved posts, followed
  accounts, search history, viewed content, interest signals. The only route
  to those is the **Archive** type (the Instagram "Download your information"
  schema), which needs **Level 2**. Whether the archive schema carries each of
  them is **unconfirmed** — read Meta's IG schema bundle before building parsers.
- **Push, not pull:** Meta's Data Transfer Project (DTP) worker calls *the
  destination's* API. Written must be an **OAuth 2.0 authorization server**
  (Authorization Code flow; Written issues Meta a client ID and secret) and
  expose import endpoints — a **Universal Adapter** (HTTP, Generic Importers
  API spec, any language) or a Java custom adapter in the DTP codebase. Users
  start transfers from Meta's *Export Your Information* tool, not from Written.

**DTI Trust Registry** (submission guide):
- **Level 1:** a registered legal entity; a home page describing the service;
  a privacy policy covering collection, use, sharing, protection, retention
  and deletion; **a way to report security issues** (HTTPS URL or email); and
  a description of the service and data use that is **"transparent and
  consistent"**.
- **Level 2:** Level 1 first; a recorded interview; and an independent audit:
  **SOC 2, ISO 27001, or ADA certifications covering both CASA and "Cloud App
  and Config" at AL1 or higher**.

**CASA** is the App Defense Alliance's assessment, based on OWASP ASVS, run by
an authorized lab (self-scanning tier deprecated). The exact "Cloud App and
Config" requirement list was **not found publicly** — obtain it from the ADA or
a lab before the matrix in §3 can be completed row by row.

## 2. Findings that change the plan

1. **The "academic research" framing collides with DTI Level 1's third
   question.** Written's home page, privacy policy and App Store listing
   describe a dating app. Applying as consent-based academic research while
   the receiving service is a dating product is the inconsistency that
   question exists to catch, and Meta's Data Portability Terms bind the use.
   Either apply as what Written is, or stand up a genuinely separate research
   entity, service description and IRB protocol with its own data store —
   Phase IV assumes the second without deciding it.
   **Applying as a dating app — what the terms say (read 2026-11-28).** No
   clause forbids it. The Data Portability Terms (10 Jan 2025) put the
   transferred user's relationship "between the user and the Receiving
   Party", under its own terms and privacy policy, and control over the
   Platform Terms in a conflict; neither document mentions dating or
   matching. Soft spots, if the Platform Terms (3 Feb 2026) still reach a
   destination — the documents do not say: §3.a.v (no profile building
   "without valid User consent"), §3.a.i (no discrimination on attributes
   such as sexual orientation or religion — infer interests, never protected
   traits), §3.c (sharing with others needs the user's express direction or
   consent — dynamic prompting shows a person's interests to other people).
   GDPR special-category inferences need covering in policy and consent.
   **Ask dataportability@meta.com in writing** whether §3 binds a
   destination and whether consent-based profiling and cross-user display
   are permitted, before building Phase V.
2. **The target data needs Level 2, and Level 2 needs an external audit.**
   Phase V's list (likes, saved, follows, searches, viewed content, interest
   signals) is archive-only. Level 1 yields only the person's own posts.
3. **Phase V builds the wrong side.** There is no "Instagram archive importer"
   that Written pulls; Written must *be* an OAuth provider and a DTP
   destination. Supabase Auth issues sessions, not third-party OAuth clients,
   so the authorization server is new work.
4. **The timeline omits the external clock.** An authorized-lab CASA plus
   Cloud App and Config assessment, then the DTI Level 2 interview, then
   Meta's review, each run on someone else's calendar after week 4.

## 3. Compliance matrix (repository evidence)

Status: ✅ meets · ⚠️ partial · ❌ gap · 🔍 verify

| Area | Requirement | Current state | Status | Remediation |
|---|---|---|---|---|
| DTI L1 | Security-issue reporting channel | None on the site (no `/.well-known/security.txt`, no security address) | ❌ | Add `security.txt` and a monitored address; test it with a round trip |
| DTI L1 | Service description consistent with data use | Site and policy describe a dating app | ⚠️ | Decide the framing (§2.1) before applying |
| DTI L1 | Privacy policy: collection, use, sharing, protection, retention, deletion | `web/en-us/privacy/` covers every source | ✅ | Add Meta data and the research use, if any |
| Infra | Production data path governed (KMS vault, lineage, erasure) | **AWS is off since 2026-08-24** (`docs/NEXT-STEPS.md`); the governed lane is not running | ❌ | An assessor audits what runs, not what is in the tree |
| Infra | No plaintext user data outside the governed path | The RIS lane files titles as `ris_lab_plaintext_v1` and bypasses the key discipline by design | ❌ | Exclude Meta data from RIS outright; state the RIS lane's scope to the assessor |
| Auth | Third-party credentials not stored | Netflix, Crunchyroll, Chewy, PetSmart, PlayStation logins kept in the Keychain (device only) | ⚠️ | Expect ASVS credential-handling and "transparent data use" questions; consider dropping before assessment |
| Auth | Third parties' terms respected | Automated access to Netflix, Crunchyroll, Chewy, PetSmart (terms forbid it, risk accepted); Spotify in the model lane under an owner's interpretation | ⚠️ | An auditor reading the data inventory will ask |
| Auth | Server-side authorization on every endpoint | 5 edge functions; each checks a session, a signature or a shared secret; 3 deployed with JWT verification off by design | 🔍 | Document each function's check; add tests |
| Auth | Admin MFA (Supabase, Cloudflare, GitHub, Apple, Google, Twilio, Twitch, Steam) | Not visible from the repo | 🔍 | Owner to confirm and screenshot |
| Data | Row-level security on every table holding user data | `public`: RLS throughout. Text scan finds ~20 `ontology` and ~31 `semantic_private` tables with no RLS statement (some enabled in loops the scan cannot see) | 🔍 | Query `pg_class.relrowsecurity` on the live database |
| Data | Secrets never exposed | None in tracked files; **four keys exposed in chat transcripts historically**, owner's standing rule is no rotation | ⚠️ | Rotate before assessment — an assessor will ask |
| AppSec | CORS restricted | 4 functions answer `Access-Control-Allow-Origin: *` | ⚠️ | Restrict where a browser origin is not needed |
| AppSec | No production debug interfaces | Debug launch options and probes are `#if DEBUG`; reviewer sign-in is a separate build | ✅ | Confirm in a Release archive |
| AppSec | Archive processing hardened | The Safari ZIP reader (hidden) bounds offsets but not total uncompressed size | ⚠️ | Size caps and zip-bomb limits before any archive ingestion |
| SDLC | SAST, SCA, secret detection in CI | One workflow (`semantic.yml`); no CodeQL, dependency scanning or secret scanning | ❌ | Add CodeQL (Swift, TS, Python), Dependabot, gitleaks |
| SDLC | Authorization and isolation tests | `tools/chat_e2e.py`, RLS probes run by hand | ⚠️ | Automate cross-user read attempts per table |
| Ops | Audit logging, alerts, incident response, backups tested | Supabase defaults; nothing documented | 🔍 / ❌ | Write the incident-response and restore runbooks; test a restore |
| Docs | Threat model, data-flow diagrams, security policy | None | ❌ | Produce for Phase IV |
| Gov | Research data separated, pseudonymized, consent-scoped, withdrawable | Training data from collaborators is separated (`private.collaborators`, `0041`); no research store | ⚠️ | Only if the research framing is kept |

## 4. Prioritized backlog

1. **Decide the framing** (§2.1) — everything after it depends on it.
2. **Decide the Level**: Level 1 (own posts only, no external audit) or
   Level 2 (archive, needs CASA + Cloud App and Config, SOC 2 or ISO 27001).
3. Security reporting channel (`security.txt` + address) — DTI L1 prerequisite.
4. A running, governed production path (AWS or a replacement) with Meta data
   barred from RIS.
5. RLS verified on the live database for every user-data table.
6. CI: CodeQL, Dependabot, gitleaks; automated cross-user isolation tests.
7. Rotate historically exposed keys; admin MFA everywhere, evidenced.
8. Decide the kept-password sources before an assessor sees them.
9. Threat model, data-flow diagram, incident response, restore test.
10. Then Phase V on the right side: an OAuth 2.0 authorization server and a
    DTP Universal Adapter, after reading the Instagram archive schema.

## Sources

- Meta Data Portability: overview, onboarding guide, core data types
  (developers.facebook.com/documentation/data-portability/…)
- DTI Trust Registry submission guide: https://dt-reg.org/submission-guide/
- DTI: Data Trust Registry post-pilot: https://dtinit.org/blog/2026/04/28/dtr-now-post-pilot
- App Defense Alliance, CASA Tier 2: https://appdefensealliance.dev/casa/tier-2/tier2-overview

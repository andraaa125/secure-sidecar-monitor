# Threat Model (STRIDE)

**Revision:** 27 December 2026 — implemented proof-of-concept architecture

## 1. Purpose and scope

This threat model evaluates the Secure Sidecar Monitor for vLLM Services. STRIDE is used to identify threats against the local monitoring process, the restricted Docker API, the notification channel and the development dashboard. The implementation uses authenticated SMTP over TLS, rather than the HTTPS webhook originally considered. No webhook receiver or SMS provider is included in the evaluated delivery path.

The evaluated environment is a Windows development PC with Docker Desktop, a simulated vLLM service (`mock-vllm`) and synthetic failure scenarios. It does not contain production client prompts, model output or company infrastructure. The dashboard and simulation endpoints are demonstration tools, not production components.

## 2. Security objectives and assets

- Keep operational logs, prompts, model responses and confidential client information local.
- Send only the predefined, validated alert to an explicitly authorized recipient.
- Protect SMTP credentials, configuration and the integrity of alert delivery.
- Minimize container privileges, exposed interfaces and access to Docker resources.
- Continue monitoring during recoverable detection and delivery failures, within bounded resource budgets.

| Asset | Protection requirement |
|---|---|
| Application logs, HTTP bodies, prompts, model responses and metric labels | Local processing only; no raw content in alerts. |
| SMTP application password | Host secret file, mounted only into the monitor; never included in an alert or source control. |
| SMTP account and authorized recipient | Trusted operator configuration; not supplied by alert inputs or the dashboard. |
| Docker Engine and socket | Access limited to the restricted proxy; no socket in the monitor or mock. |
| Alert records and delivery status | Fixed schema, traceable identifiers, local bounded history and protected delivery. |
| Local dashboard and control state | Loopback access, fixed actions and a bounded notification-control file. |
| Host and configuration | Trusted local administrator; unauthorized modification is outside the protection of the POC. |

## 3. Trust boundaries and data flow

```mermaid
flowchart LR
    subgraph Client[Client-managed PC / development environment]
        Browser[Local browser]
        Dashboard[Host dashboard: 127.0.0.1:8500]
        History[(Local SQLite incident history)]
        Secret[Local SMTP secret file]
        subgraph Docker[Docker environment]
            Mock[Mock vLLM]
            Monitor[Sidecar monitor]
            Proxy[Restricted Docker API proxy]
            Engine[Docker Engine]
            Mock ---|Internal monitoring network| Monitor
            Monitor ---|Internal Docker API network| Proxy
            Proxy <-->|Docker socket| Engine
            Secret -->|Read-only secret mount| Monitor
        end
        Browser -->|Local HTTP and session token| Dashboard
        Dashboard -->|Fixed local HTTP simulation requests| Mock
        Dashboard -->|Fixed Docker CLI operations| Engine
        Dashboard -->|Validated incident records| History
    end
    Monitor -->|Dedicated delivery network: SMTP with TLS| SMTP[Authorized SMTP server]
    SMTP --> Mailbox[Authorized recipient mailbox]
```

| Boundary | Permitted flow and control |
|---|---|
| `monitoring-network` | Internal bridge; only the monitor and mock exchange health and operational metrics. |
| `docker-api-network` | Internal bridge; the monitor requests scoped state, events and logs from the proxy. The mock is not attached. |
| `demo-access-network` | Development-only bridge for the mock's loopback-published port `127.0.0.1:8000`. The mock has external connectivity through this bridge; do not use this arrangement for a production service handling confidential data. |
| `delivery-network` | Added by the email Compose configuration; only the monitor is attached among project services. It provides external connectivity needed for SMTP. |
| Host dashboard | Uvicorn binds to `127.0.0.1:8500`. The dashboard uses fixed Docker CLI commands and local HTTP simulation requests; it is not served by the monitor. |
| External network and mail provider | SMTP submission to the configured Gmail service (`smtp.gmail.com:465`) using authenticated implicit TLS. The application validates the authorized recipient. |

The monitor and Docker API proxy have no published ports. The dashboard is separate from the outbound-only monitoring service. An internal Docker bridge is not a defense against a compromised Docker daemon or host administrator. The delivery bridge provides separation, not a network-level SMTP-only firewall.

### Approved outbound alert data

The JSON message body contains exactly these seven fields:

| Field | Restriction |
|---|---|
| `schema_version` | Fixed supported schema version: `1.0`. |
| `alert_id` | Valid UUIDv4; stable across retries of the same alert. |
| `timestamp` | UTC timestamp. |
| `service_id` | Approved enum value (`mock-vllm` in the POC). |
| `failure_type` | Approved failure classification enum; no arbitrary text. |
| `severity` | Approved severity enum. |
| `detection_source` | Approved source enum. |

Email also necessarily includes transport metadata, sender/recipient addresses, the fixed alert subject with the failure classification, and message identification headers. The JSON body contains no raw operational or confidential data. TLS protects the submission connection to the SMTP provider, not end-to-end message confidentiality from that provider or the recipient's mailbox.

## 4. STRIDE risk register

Likelihood and impact are qualitative engineering estimates (Low, Medium, High). They are not measured probabilities. Risk is assessed using the matrix below; the residual rating assumes the documented controls operate as intended and is subject to final verification.

| Likelihood / impact | Low | Medium | High |
|---|---|---|---|
| Low | Low | Low | Medium |
| Medium | Low | Medium | High |
| High | Medium | High | High |

| ID | STRIDE category | Threat | Initial likelihood / impact / risk | Implemented mitigation and residual limitation | Residual risk |
|---|---|---|---|---|---|
| TM-01 | Spoofing | Unauthorized sender submits false alerts. | M / H / H | SMTP account authentication with application password. No cryptographic proof of event origin for the recipient; compromised account can send false messages. | Medium |
| TM-02 | Spoofing | Monitor connects to a fake SMTP server. | M / H / H | Fixed SMTP destination, TLS certificate and hostname validation; trust in system CA store remains. | Medium |
| TM-03 | Tampering | Alert intercepted or modified in transit. | M / H / H | Implicit TLS submission, no cleartext fallback; mail provider and mailbox remain trusted. | Medium |
| TM-04 | Tampering | Invalid or manipulated alert payload. | M / M / M | Strict, frozen alert schema; unknown fields and unauthorized values rejected. | Low |
| TM-05 | Repudiation | Alert delivery cannot be traced. | M / M / M | Alert UUID, timestamp, stable message ID, sanitized delivery status and bounded local incident history. Not an immutable audit log. | Medium |
| TM-06 | Information disclosure | Raw logs, prompts, model responses or metric labels leave the PC. | M / H / H | Structured alert projection; no raw data fields; local-only processing and strict enum values. A compromised process or provider is not prevented by schema validation alone. | Medium |
| TM-07 | Information disclosure | SMTP credentials are exposed. | M / H / H | File-based Compose secret only in monitor; ignored host secret and environment configuration; sanitized errors, non-root processes and read-only filesystems. Host secret is not encrypted by Compose. | Medium |
| TM-08 | Information disclosure | Alert delivered to an unauthorized recipient. | M / H / H | Configured recipient must match authorized recipient; fixed Gmail host and port; validated single address and no arbitrary dashboard destination. No network-level egress allowlist. | Medium |
| TM-09 | Denial of service | SMTP provider or network unavailable. | M / M / M | Bounded queues, timeouts and retry attempts; asynchronous delivery; no guarantee of delivery. | Medium |
| TM-10 | Denial of service | Repeated failure signals generate excessive alerts. | M / M / M | Incident deduplication and correlation, bounded delivery queues and resource limits. Sustained independent events can still exceed capacity. | Medium |
| TM-11 | Elevation of privilege | Monitor gains excessive Docker permissions. | M / H / H | No socket in monitor; narrow read API, fixed target and internal network. Proxy's Docker socket remains privileged at the daemon/API level even when mounted `:ro`; proxy compromise remains serious. | High |
| TM-12 | Elevation of privilege | Compromised container gains unnecessary OS privileges. | L / H / M | All three run as appuser, drop all capabilities, use no-new-privileges, read-only root filesystem and bounded tmpfs, CPU and memory. Proxy has supplementary socket group. | Medium |
| TM-13 | Tampering | Monitoring signals are inconsistent or manipulated. | M / M / M | Input validation, detector state, cross-source correlation and conservative classifications. Monitoring cannot establish authenticity of a compromised service's logs or metrics. | Medium |
| TM-14 | Information disclosure | Docker API exposes unrelated containers or unbounded logs. | M / H / H | Proxy only serves authorized container, filters responses and bounds log/event collection; other paths/methods rejected. Direct socket possession remains a separate residual risk. | Medium |
| TM-15 | Spoofing/replay | Previously accepted alerts are replayed or duplicated. | M / M / M | Unique alert IDs, UTC timestamps, stable Message-ID during retry. SMTP does not implement a receiver-side replay cache or timestamp rejection policy; duplicates remain possible. | Medium |
| TM-16 | Tampering / elevation of privilege | Untrusted web page or local process uses demo controls. | M / H / H | Local bind, trusted host check, origin and per-session token for modifying requests, fixed actions and bounded inputs. Same-host processes and local Docker users remain trusted; the demo is not a production authentication boundary. | Medium |
| TM-17 | Information disclosure | Compromised container uses outbound network for other traffic. | M / H / H | Separate internal monitoring and proxy networks, separate SMTP delivery and demo-access bridges, least privilege and application destination restrictions. No enforced firewall for SMTP-only egress; demo mock has egress. | High |
| TM-18 | Elevation of privilege / tampering | Vulnerable or compromised dependency or image. | M / H / H | Explicit direct dependency versions, limited container privileges and small base images; final dependency/image finding review required. Base image tag is mutable and transitive dependencies may change. | High (scan deferred) |

## 5. Implemented security controls

| Control | Implementation |
|---|---|
| SC-01 Data minimization | Strict seven-field `Alert` model; confidential or unknown field values rejected; email body generated only from validated alert. |
| SC-02 Secure communication | `SMTP_SSL` with certificate/hostname validation and minimum TLS 1.2; fixed submission host and port. |
| SC-03 Authentication and authorization | SMTP account credentials, separately configured authorized recipient; rejected invalid destination or malformed credentials. No webhook bearer-token receiver in scope. |
| SC-04 Secret management | `.env.smtp` and `secrets/` ignored; password file assigned only to monitor through Compose secret; no password in environment variables; local owner permissions and rotation remain operator responsibilities. |
| SC-05 Least privilege | Non-root users for all runtime containers; read-only root filesystem and bounded `/tmp`; cap_drop ALL, no-new-privileges, CPU and memory limits. Proxy Docker socket group is configurable (`DOCKER_SOCKET_GID`, default 0 for the tested Docker Desktop socket). The group grants daemon access; this is not a restricted Docker authorization mechanism. |
| SC-06 Network separation | Internal monitoring and Docker API networks, dedicated SMTP delivery network, mock-only development access network. No monitor/proxy published ports. |
| SC-07 Availability | Timeouts, bounded retries/queues, deduplication, separate delivery workers and independent monitoring loops; resource limits. |
| SC-08 Safe logging | Alert IDs, structured alert content and delivery codes rather than raw log messages, SMTP exception contents or secret values; local dashboard stores only validated alerts and recognized fixed events. |
| SC-09 Traceability | Unique IDs and UTC timestamps; reuse same ID on retries; stable message ID. No custom SMTP receiver-side replay protection. |
| SC-10 Demo isolation | Mock-only failure endpoints, loopback-bound host interfaces, advanced simulations explicitly enabled; host OOM and GPU failures simulated; real container OOM constrained to 64 MiB with no swap and verified limits. |
| SC-11 Notification control | Switch stored as bounded JSON in monitor's tmpfs; invalid/missing state disables the configured demo channel. Default dashboard startup is OFF; graceful shutdown attempts OFF; stopping/recreating the monitor clears tmpfs. Already in-flight delivery may complete. |

## 6. Security verification and evidence

The following distinguishes checks performed against the hardened system on 27 December from automated tests available for the final regression run. Passing implementation tests from earlier revisions are not a substitute for re-running them after hardening.

| ID | Verification | Evidence / status |
|---|---|---|
| ST-01 | Valid SMTP authentication and authorized delivery | Manual verified after hardening: GPU_OOM generated via dashboard, SMTP delivery received in recipient inbox. |
| ST-02 | Missing or invalid credentials | Existing SMTP tests `test_missing_password_rejected`, `test_invalid_password_rejected`; re-run required. |
| ST-03 | TLS validation / untrusted certificate | `test_tls_certificate_validation`, `test_untrusted_certificate_prevents_login`; re-run required. |
| ST-04 | Only approved outbound transport | Fixed authenticated SMTP; HTTPS webhook disabled in email deployment. Confirm destination configuration tests in regression. |
| ST-05 / ST-06 | Extra fields, invalid field values and invalid alerts | `test_unexpected_fields_are_rejected`, `test_invalid_field_values`, `test_invalid_alert_is_not_sent`; re-run required. |
| ST-07 | No confidential content in alerts | Manual received message contains only structured JSON; `test_email_contains_only_structured_alert`, `test_confidential_data_cannot_be_used_as_service_id`; final synthetic-content regression required. |
| ST-08 | Sensitive files excluded from Git | `git check-ignore` verified `.env.smtp`, password file and SQLite history. Earlier Git history path check found none of the checked secret files. This is not a complete content-based secret scan. |
| ST-09 | Unauthorized recipient rejected | `test_recipient_rejection` and delivery configuration tests; re-run required. |
| ST-10 | External destination limited to SMTP application configuration | Dedicated delivery network observed. No HTTPS redirects apply to SMTP. Network-level destination filtering is not implemented. |
| ST-11 / ST-12 | Transient delivery errors and repeated signals | Existing delivery, failure correlation and detector tests; final regression required. |
| ST-13 / ST-16 | Docker API rejects disallowed methods, paths, unrelated resources and query manipulation | Existing `test_docker_api_security.py`; re-run against non-root proxy required. |
| ST-14 | Runtime least privilege and network isolation | Verified all three `User=appuser`, `ReadonlyRootfs=true`, `Privileged=false`, `CapDrop=[ALL]`; both monitoring and Docker API bridges `Internal=true`. Proxy effective uid 999 and supplementary socket group 0. |
| ST-15 | Invalid or inconsistent monitoring evidence | Existing metrics, detector and correlation tests; final regression required. |
| ST-17 / ST-18 | Duplicate delivery and timestamp policy | Stable Message-ID and UUID format tests exist; receiver-side rejection of duplicates/old timestamps is not implemented and is out of current SMTP scope. |
| ST-19 | Delivery traceability | Dashboard showed real incident and delivery outcomes; received structured email includes a unique alert ID. Persistent non-repudiation not provided. |
| ST-20 | No monitor socket or published monitor/proxy ports | Verified monitor socket absent, SMTP secret readable and runtime port bindings empty for monitor and proxy. |
| ST-21 | Dashboard request protection and switch behavior | Dashboard runs on loopback; verify origin/session rejection, strict input and disabled switch behavior in final security regression. |
| ST-22 | Dependency/container vulnerability review | Deferred: automated dependency and container vulnerability scanning is a future improvement. No CVE scan results are claimed. |

## 7. Residual risks and limitations

- Full host outage, Docker daemon failure or network outage may prevent timely alerts. Queued notifications are in memory and can be lost on restart; SMTP server acceptance is not a guaranteed inbox delivery receipt. Retried delivery can produce duplicates.
- Docker socket access is sensitive even with a non-root proxy and read-only bind mount. The narrow proxy API reduces ordinary exposed operations but does not contain a fully compromised proxy; Docker administrators are trusted.
- SMTP/TLS protects the submission hop. Provider infrastructure, account security and the recipient mailbox remain trusted. The local password file is not an encrypted vault; compromise of the host or Docker administrator can expose it.
- The delivery network has external connectivity, not a DNS/IP/port-level egress enforcement policy. A compromised monitor is not constrained by application validation. The extra mock access bridge is development-only and permits egress.
- The dashboard uses the local user's Docker CLI permissions. Loopback and origin/session checks reduce remote browser abuse but do not protect against a hostile same-host process or administrator. Do not expose the dashboard or mock simulation endpoints to other machines or use real prompts in the demo.
- Operational signals may be incomplete, delayed or misleading; GPU OOM, CUDA and host OOM validation uses synthetic evidence rather than real hardware/host instrumentation. A controlled container OOM is not equivalent to host memory exhaustion.
- Local incident history is bounded and collected from a finite log window; missed/rotated records cannot be recovered. Local records are not tamper-evident.
- Vulnerability scanning is a point-in-time activity; the final findings must be reviewed and updates evaluated before a production deployment.

## 8. Maintenance and references

Reassess this threat model when components, credentials, authorized destinations, networks, dependencies or deployment assumptions change. Update verification status after the security and end-to-end regression runs. Do not claim production readiness solely on the basis of POC tests.

- Microsoft Threat Modeling Tool: https://learn.microsoft.com/en-us/azure/security/develop/threat-modeling-tool
- OWASP Threat Modeling Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Threat_Modeling_Cheat_Sheet.html
- OWASP Secrets Management Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html
- Docker Engine Security: https://docs.docker.com/engine/security/
- Compose networking: https://docs.docker.com/reference/compose-file/networks/
- Compose secrets: https://docs.docker.com/compose/how-tos/use-secrets/
- RFC 8314, TLS for email submission: https://www.rfc-editor.org/rfc/rfc8314.html

## 9. Security verification result

27 December 2026: 449 unit and Docker API security tests passed. Runtime hardening and authenticated SMTP delivery were also verified manually.

Direct Python dependencies are version-pinned. The runtime base was verified as Debian 13.8. Automated CVE scanning is deferred to future improvements.

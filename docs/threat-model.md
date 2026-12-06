
# Initial Threat Model

## 1. Purpose

This threat model identifies potential security threats,
risks and mitigations for the secure sidecar monitor.

The STRIDE methodology is used to identify threats
across the system architecture.

This is an initial threat model and will be updated
during implementation and security testing.

## 2. Security Objectives

- Protect confidential client information.
- Prevent unauthorized alert delivery.
- Protect alert integrity and authenticity.
- Restrict access to Docker resources.
- Protect authentication credentials.
- Maintain monitoring availability where possible.
- Minimize the system attack surface.

## 3. Protected Assets

| Asset | Protection Requirement |
|---|---|
| Application logs | Must remain local. |
| User prompts | Must not be transmitted externally. |
| Model responses | Must not be transmitted externally. |
| Client information | Must remain confidential. |
| Authentication token | Must be protected from unauthorized access. |
| Docker Engine | Must be protected from unauthorized operations. |
| Alert data | Must be validated and securely transmitted. |
| TLS private keys | Must be protected from unauthorized access. |
| System configuration | Must be protected from unauthorized changes. |

## 4. Trust Boundaries

```mermaid
flowchart TD
    subgraph Local["Client Environment"]
        Mock["Mock vLLM Service"]
        Monitor["Sidecar Monitor"]

        subgraph Privileged["Privileged Docker Boundary"]
            Engine["Docker Engine"]
            Proxy["Restricted Docker API Proxy"]
            Proxy <-->|"Docker API"| Engine
        end

        Monitor -->|"Health and metrics"| Mock
        Monitor -->|"Restricted API requests"| Proxy
    end

    Monitor -->|"Validated JSON over HTTPS"| Network["Untrusted Network"]

    subgraph Remote["Authorized Receiver Environment"]
        Receiver["Alert Receiver"]
    end

    Network --> Receiver
```

### Boundary Description

| Boundary | Description |
|---|---|
| Client Environment | Local processing of operational and potentially sensitive data. |
| Docker API Boundary | Access to privileged Docker resources. |
| External Network | Transmission of approved alert data only. |
| Receiver Environment | Authentication and validation of incoming alerts. |

Local components are not automatically considered trusted.
Access must be restricted according to their responsibilities.

## 5. STRIDE Threat Analysis

| ID | Category | Threat | Proposed Mitigation |
|---|---|---|---|
| TM-01 | Spoofing | Unauthorized sender submits fake alerts. | Bearer token authentication. |
| TM-02 | Spoofing | Monitor connects to a fake receiver. | TLS certificate validation and authorized destination configuration. |
| TM-03 | Tampering | Alert data is modified during transmission. | HTTPS with TLS. |
| TM-04 | Tampering | Invalid or manipulated alert payload. | Strict schema and value validation. |
| TM-05 | Repudiation | Alert delivery cannot be traced. | Unique alert IDs, timestamps and local delivery records. |
| TM-06 | Information Disclosure | Raw logs, prompts or model responses are transmitted. | Fixed schema and approved fields and values. |
| TM-07 | Information Disclosure | Authentication token is exposed. | Secret management and sanitized logging. |
| TM-08 | Information Disclosure | Alerts are sent to an unauthorized destination. | Destination allowlist and disabled redirects. |
| TM-09 | Denial of Service | Receiver becomes unavailable. | Timeouts, bounded retries and bounded alert queues. |
| TM-10 | Denial of Service | Repeated failure signals generate excessive alerts. | Incident deduplication and rate limiting. |
| TM-11 | Elevation of Privilege | Monitor gains excessive Docker permissions. | Restricted Docker API access. |
| TM-12 | Elevation of Privilege | Compromised container gains unnecessary privileges. | Non-root execution and minimum required capabilities. |
| TM-13 | Tampering | Monitoring signals are manipulated. | Signal validation and correlation. |
| TM-14 | Information Disclosure | Docker API exposes unrelated container information. | Restrict resource access and returned data. |
| TM-15 | Spoofing | Previously accepted alerts are replayed. | Duplicate alert ID detection and timestamp validation. |

## 6. Risk Assessment

Risk levels are estimated using likelihood and impact.

Likelihood and impact are rated as Low, Medium or High.

| Likelihood / Impact | Low | Medium | High |
|---|---|---|---|
| Low | Low | Low | Medium |
| Medium | Low | Medium | High |
| High | Medium | High | High |

### Initial Risk Register

| Threat | Likelihood | Impact | Initial Risk |
|---|---|---|---|
| TM-01 - Fake alerts | Medium | High | High |
| TM-02 - Fake receiver | Medium | High | High |
| TM-03 - Alert interception or modification | Medium | High | High |
| TM-04 - Invalid payload | Medium | Medium | Medium |
| TM-05 - Missing delivery traceability | Medium | Medium | Medium |
| TM-06 - Confidential data leakage | Medium | High | High |
| TM-07 - Credential exposure | Medium | High | High |
| TM-08 - Unauthorized destination | Medium | High | High |
| TM-09 - Receiver unavailable | Medium | Medium | Medium |
| TM-10 - Alert flooding | Medium | Medium | Medium |
| TM-11 - Excessive Docker permissions | Medium | High | High |
| TM-12 - Container privilege escalation | Low | High | Medium |
| TM-13 - Manipulated monitoring signals | Medium | Medium | Medium |
| TM-14 - Unrelated container data exposure | Medium | High | High |
| TM-15 - Alert replay | Medium | Medium | Medium |

These ratings are preliminary estimates, not measured
probabilities or confirmed vulnerabilities.

## 7. Security Controls

### SC-01 - Data Minimization

- Construct alerts from predefined fields.
- Restrict field values to approved values.
- Reject unknown fields.
- Do not copy raw operational data into alerts.

### SC-02 - Secure Communication

- Use HTTPS for external alert delivery.
- Validate TLS certificates and hostnames.
- Reject insecure HTTP destinations.
- Disable HTTP redirects.

### SC-03 - Authentication

- Authenticate alert requests using a bearer token.
- Reject missing or invalid credentials.
- Use securely generated tokens.
- Never include tokens in application logs.

### SC-04 - Secret Management

- Store secrets outside source code.
- Exclude secret files from version control.
- Protect TLS private keys.
- Use placeholders in example configuration.

### SC-05 - Least Privilege

- Restrict Docker API operations.
- Restrict access to unrelated Docker resources.
- Avoid privileged containers.
- Run containers as non-root where possible.
- Remove unnecessary Linux capabilities.

### SC-06 - Network Security

- Do not expose inbound ports on the monitor.
- Isolate internal Docker networks.
- Do not publish the Docker API proxy port.
- Restrict external alert delivery to an authorized destination.

Application-level destination validation does not replace
network-level outbound access restrictions.

### SC-07 - Availability

- Use bounded request timeouts and retry attempts.
- Limit pending alert queue size.
- Prevent duplicate incident alerts.
- Configure appropriate container resource limits.
- Continue monitoring during temporary delivery failures.

### SC-08 - Secure Logging

- Record only necessary operational information.
- Avoid logging credentials or confidential content.
- Record alert IDs and delivery status.
- Sanitize error messages.

### SC-09 - Replay Protection

- Generate unique alert IDs.
- Reuse the same alert ID during delivery retries.
- Detect repeated alert IDs at the receiver.
- Validate alert timestamps.

Replay protection is limited by the receiver's
in-memory state and retention period.

## 8. Security Testing Plan

| Test ID | Test Scenario | Expected Result | Related Threat |
|---|---|---|---|
| ST-01 | Send alert without authentication. | Request rejected. | TM-01 |
| ST-02 | Send alert with invalid token. | Request rejected. | TM-01 |
| ST-03 | Connect using an untrusted TLS certificate. | Connection rejected. | TM-02, TM-03 |
| ST-04 | Configure an HTTP webhook URL. | Configuration rejected. | TM-03 |
| ST-05 | Send alert with additional fields. | Payload rejected. | TM-04, TM-06 |
| ST-06 | Send alert with unauthorized field values. | Payload rejected. | TM-04, TM-06 |
| ST-07 | Generate logs containing synthetic confidential data. | External alert contains no confidential data. | TM-06 |
| ST-08 | Inspect logs and tracked files for test credentials. | No credentials exposed. | TM-07 |
| ST-09 | Configure an unauthorized alert destination. | Destination rejected. | TM-08 |
| ST-10 | Receiver redirects to another destination. | Redirect not followed. | TM-08 |
| ST-11 | Stop the alert receiver. | Limited retries; monitoring continues. | TM-09 |
| ST-12 | Generate repeated failure signals. | Duplicate alerts are limited. | TM-10 |
| ST-13 | Attempt unauthorized Docker API operations. | Operations rejected. | TM-11 |
| ST-14 | Inspect container privilege configuration. | Minimum required privileges are used. | TM-12 |
| ST-15 | Provide invalid or inconsistent monitoring signals. | Signals handled safely. | TM-13 |
| ST-16 | Request unrelated container information. | Unauthorized access rejected. | TM-14 |
| ST-17 | Resend an accepted alert ID. | Duplicate alert is not processed again. | TM-15 |
| ST-18 | Send an outdated alert timestamp. | Alert rejected according to timestamp policy. | TM-15 |
| ST-19 | Inspect local alert delivery records. | Alert ID and delivery status are available. | TM-05 |

All security tests will use controlled environments
and synthetic data.

## 9. Residual Risks and Limitations

The following residual risks are expected even after
the proposed security controls are implemented:

- A complete host failure may stop the monitor.
- Network failures may prevent alert delivery.
- Pending alerts may be lost after a monitor restart.
- A compromised host may expose local secrets.
- A compromised authorized sender may generate false alerts.
- Docker API proxy access remains a sensitive resource.
- Silent stall detection may produce false positives.
- In-memory replay protection is lost after receiver restart.
- Local delivery records do not provide full non-repudiation.
- Simulated GPU and host OOM failures do not demonstrate
  production-level detection accuracy.

Residual risks will be reassessed after security testing.

## 10. Threat Model Maintenance

The threat model must be reviewed when:

- System architecture changes.
- New components or dependencies are introduced.
- Security controls are modified.
- New vulnerabilities are identified.
- Security testing reveals unexpected behavior.

The final threat model will include implemented controls,
test results and updated residual risk assessments.

## 11. References

- Microsoft Threat Modeling:
  https://learn.microsoft.com/en-us/azure/security/develop/threat-modeling-tool

- OWASP Threat Modeling Cheat Sheet:
  https://cheatsheetseries.owasp.org/cheatsheets/Threat_Modeling_Cheat_Sheet.html

- OWASP REST Security Cheat Sheet:
  https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html

- OWASP Secrets Management Cheat Sheet:
  https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html

- Docker Engine Security:
  https://docs.docker.com/engine/security/

- RFC 6750 - Bearer Token Usage:
  https://www.rfc-editor.org/rfc/rfc6750.html

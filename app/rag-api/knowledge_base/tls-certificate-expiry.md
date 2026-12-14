# TLS Certificate Expiry

**Severity:** SEV1 if expired in production, SEV3 if expiring soon · **Owner:** Platform SRE · **Tags:** tls, ssl, certificate, cert-manager, expired, x509, https, letsencrypt, ingress

## Symptoms
- Clients fail with `x509: certificate has expired or is not yet valid` or `SSL_ERROR_EXPIRED_CERT_ALERT`.
- Browsers show "Your connection is not private" (`NET::ERR_CERT_DATE_INVALID`).
- Alert `CertificateExpiringSoon` fires (expiry under 14 days) or synthetic HTTPS checks fail.
- Service-to-service mTLS calls fail with handshake errors.

## Likely Causes
- cert-manager failed to renew: ACME HTTP-01/DNS-01 challenge failing, rate limits, wrong ClusterIssuer.
- Certificate was issued manually and nobody tracked its expiry date.
- Renewed certificate stored in the Secret but the ingress or pod still serves the old one (no reload).
- DNS change broke ACME validation.

## Diagnosis
1. Check the served certificate dates: `echo | openssl s_client -connect <host>:443 -servername <host> 2>/dev/null | openssl x509 -noout -dates -subject`.
2. Check cert-manager resources: `kubectl get certificate,certificaterequest,order,challenge -A`.
3. Describe the failing certificate: `kubectl describe certificate <name> -n <ns>` and look at events.
4. Check cert-manager logs: `kubectl logs -n cert-manager deploy/cert-manager`.
5. Verify the TLS Secret content: `kubectl get secret <tls-secret> -n <ns> -o jsonpath='{.data.tls\.crt}' | base64 -d | openssl x509 -noout -enddate`.

## Immediate Mitigation
- Force renewal with cert-manager: `cmctl renew <certificate> -n <ns>` (or delete the Certificate's Secret to trigger re-issue).
- Fix the failing ACME challenge (DNS record, ingress class, firewall for HTTP-01) and re-run the order.
- If renewal cannot complete quickly, upload a valid certificate manually to the TLS Secret as a stop-gap.
- Restart or reload components that cache certificates: `kubectl rollout restart deploy/<ingress-controller> -n <ns>`.
- Post an incident update; expired certificates usually affect all customers at once.

## Prevention
- Manage every certificate with cert-manager or Google-managed certificates; no manual certs.
- Alert at 21 and 7 days before expiry using `certmanager_certificate_expiration_timestamp_seconds`.
- Add synthetic HTTPS probes that validate the certificate chain.

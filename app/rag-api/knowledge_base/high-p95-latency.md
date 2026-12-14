# High p95 Latency on API Service

**Severity:** SEV2 (SEV1 if SLO burn rate > 14x) · **Owner:** Service team + SRE · **Tags:** latency, p95, p99, slow requests, slo, response time, tail latency, performance

## Symptoms
- Alert `HighLatencyP95` fires: p95 request latency above the SLO threshold (e.g. > 300ms for 10 minutes).
- Grafana shows `histogram_quantile(0.95, ...)` rising while request rate may be flat or growing.
- Users report slow pages or client timeouts; upstream services see increased retries.
- Error budget burn rate alerts start firing.

## Likely Causes
- Slow downstream dependency: database queries, cache misses, third-party API.
- CPU throttling because CPU limits are too low (`container_cpu_cfs_throttled_seconds_total` rising).
- Traffic surge beyond current capacity, or HPA not scaling fast enough.
- A recent deploy introduced an N+1 query, missing index, or synchronous call in the hot path.
- Garbage collection pauses or connection pool saturation.

## Diagnosis
1. Confirm scope: is latency high for all endpoints or one? Break down p95 by `endpoint` label in Prometheus.
2. Correlate with deploys: check ArgoCD history and `kubectl rollout history` around the spike start time.
3. Check dependencies: database slow query log, Redis latency and hit ratio, external API latency.
4. Check saturation: CPU throttling, memory, pod count vs HPA max, connection pool wait time.
5. Use distributed tracing to find the slowest span for sampled slow requests.

## Immediate Mitigation
- Roll back the most recent deploy if the latency spike started right after it.
- Scale out the service: `kubectl scale deploy/<name> --replicas=<n> -n <ns>` or raise HPA `maxReplicas`.
- Remove or raise CPU limits if pods are being throttled.
- Enable or warm the cache, shed non-critical traffic, or turn off expensive features with a feature flag.
- Add timeouts and circuit breakers to the slow dependency so it cannot stall every request.

## Prevention
- Define latency SLOs with multi-window burn-rate alerts.
- Load test every release (k6) with p95 thresholds in CI.
- Track per-dependency latency metrics and set sane client timeouts.

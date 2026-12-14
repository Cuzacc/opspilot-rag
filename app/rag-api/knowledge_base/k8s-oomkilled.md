# Kubernetes Container OOMKilled (Out of Memory)

**Severity:** SEV2 · **Owner:** Platform SRE · **Tags:** kubernetes, oomkilled, out of memory, exit code 137, memory limit, memory leak, cgroup

## Symptoms
- `kubectl describe pod` shows `Last State: Terminated`, `Reason: OOMKilled`, `Exit Code: 137`.
- Container memory usage climbs steadily toward the memory limit before every restart (sawtooth graph).
- Node events show `SystemOOM` or kubelet evicting pods under `MemoryPressure`.
- Latency spikes and dropped requests during restarts.

## Likely Causes
- Memory limit set too low for real workload (common after traffic growth or a new feature).
- Memory leak: unbounded in-process cache, growing queues, unclosed connections or goroutine/thread leaks.
- JVM / runtime heap not aligned with container limit (e.g. `-Xmx` larger than the limit).
- Large payloads or batch jobs loading whole datasets into memory.

## Diagnosis
1. Confirm the OOM kill: `kubectl get pod <pod> -n <ns> -o jsonpath='{.status.containerStatuses[*].lastState.terminated.reason}'`.
2. Compare usage vs limit: `kubectl top pod <pod> -n <ns> --containers` and the Grafana panel `container_memory_working_set_bytes / container_spec_memory_limit_bytes`.
3. Check whether memory grows linearly over time (leak) or spikes with traffic (sizing).
4. Review recent changes to limits or code: `kubectl rollout history deploy/<name> -n <ns>`.
5. For node-level OOM, check `kubectl describe node <node>` for `MemoryPressure` and evictions.

## Immediate Mitigation
- Raise the memory limit (and request) in Helm values, e.g. `resources.limits.memory: 1Gi`, and sync via GitOps.
- Roll back if the OOMs started right after a deploy: `kubectl rollout undo deploy/<name> -n <ns>`.
- Scale out horizontally to spread load: `kubectl scale deploy/<name> --replicas=<n> -n <ns>`.
- For runtimes with a heap setting, set heap to about 75% of the container limit (e.g. `-XX:MaxRAMPercentage=75`).
- Capture a heap profile from a running replica before it is killed to find the leak.

## Prevention
- Set requests equal to observed p95 usage and limits with 25-50% headroom; review with VPA recommendations.
- Bound in-memory caches (LRU with max size) and stream large payloads.
- Alert at 85% of the memory limit so teams act before OOM kills happen.

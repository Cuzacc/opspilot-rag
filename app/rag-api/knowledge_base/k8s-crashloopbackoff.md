# Kubernetes Pod CrashLoopBackOff

**Severity:** SEV2 (SEV1 if all replicas affected) · **Owner:** Platform SRE · **Tags:** kubernetes, pod, crashloopbackoff, crash loop, restarts, back-off, container exits

## Symptoms
- `kubectl get pods` shows `STATUS: CrashLoopBackOff` and the `RESTARTS` count keeps increasing.
- Alert `KubePodCrashLooping` fires for the workload.
- Events show `Back-off restarting failed container` and the restart delay grows exponentially (10s, 20s, 40s ... up to 5m).
- Service has fewer ready endpoints; error rate rises if no healthy replica remains.

## Likely Causes
- Application crashes on startup: missing environment variable, bad config, failed migration, unhandled exception.
- Secret or ConfigMap referenced by the pod is missing or has a wrong key.
- Liveness probe is too aggressive and kills a slow-starting container.
- Dependency (database, Redis, external API) unreachable and the app exits instead of retrying.
- Wrong container command/entrypoint or image built for a different CPU architecture (`exec format error`).

## Diagnosis
1. Identify crashing pods: `kubectl get pods -n <ns> --field-selector=status.phase!=Succeeded -o wide`.
2. Read logs from the *previous* crashed container: `kubectl logs <pod> -n <ns> --previous`.
3. Inspect last state and exit code: `kubectl describe pod <pod> -n <ns>` (look at `Last State: Terminated`, `Exit Code`, `Reason`).
4. Exit code 1 means an application error; exit code 137 means SIGKILL (check memory limits); exit code 139 means a segfault.
5. Check recent rollouts: `kubectl rollout history deploy/<name> -n <ns>` and compare the image tag with the last known good version.
6. Verify referenced Secrets/ConfigMaps exist: `kubectl get secret,configmap -n <ns>`.

## Immediate Mitigation
- Roll back the deployment to the last healthy revision: `kubectl rollout undo deploy/<name> -n <ns>` (or revert the commit and let ArgoCD sync).
- If the liveness probe is killing a slow start, add a `startupProbe` or raise `initialDelaySeconds` / `failureThreshold`.
- Restore the missing Secret or ConfigMap key, then restart: `kubectl rollout restart deploy/<name> -n <ns>`.
- If a dependency is down, fail over the dependency or scale the crashing consumer to zero to stop restart storms.
- Communicate status in the incident channel and update the status page if customers are impacted.

## Prevention
- Make applications retry dependencies with exponential backoff instead of exiting.
- Validate configuration at build time and use `startupProbe` for slow boots.
- Use progressive delivery (canary / maxUnavailable=0) so a bad image never replaces all healthy pods.

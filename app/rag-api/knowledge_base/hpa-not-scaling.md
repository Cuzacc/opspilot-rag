# HPA Not Scaling (Horizontal Pod Autoscaler)

**Severity:** SEV2 during traffic peaks · **Owner:** Platform SRE · **Tags:** hpa, autoscaling, horizontal pod autoscaler, not scaling, metrics-server, targets unknown, replicas, cpu utilization

## Symptoms
- `kubectl get hpa` shows `TARGETS: <unknown>/65%` or current replicas stuck at `minReplicas` while CPU is high.
- HPA events: `FailedGetResourceMetric`, `FailedComputeMetricsReplicas`, or `missing request for cpu`.
- Latency rises during peaks because no new pods are created.
- Replicas pinned at `maxReplicas` while load keeps growing.

## Likely Causes
- metrics-server not installed or unhealthy, so resource metrics are unavailable.
- Pods have no CPU `requests`; utilization percentage cannot be computed.
- `maxReplicas` reached, or cluster has no capacity (pending pods, quota exhausted).
- Custom/external metrics adapter (Prometheus Adapter) misconfigured.
- Scale-up behavior policies or stabilization windows too conservative.

## Diagnosis
1. Inspect the HPA: `kubectl describe hpa <name> -n <ns>` and read the Conditions and Events.
2. Check metrics availability: `kubectl top pods -n <ns>` and `kubectl get apiservice v1beta1.metrics.k8s.io`.
3. Confirm the target has CPU requests: `kubectl get deploy <name> -n <ns> -o jsonpath='{.spec.template.spec.containers[*].resources}'`.
4. Look for pending pods and capacity issues: `kubectl get pods -n <ns> --field-selector=status.phase=Pending` and `kubectl describe resourcequota -n <ns>`.
5. Verify the HPA `scaleTargetRef` points at the right Deployment name.

## Immediate Mitigation
- Manually scale to absorb the peak: `kubectl scale deploy/<name> --replicas=<n> -n <ns>` (the HPA resumes control afterwards).
- Add CPU requests to the Deployment so utilization can be computed, then sync via GitOps.
- Restore metrics-server: `kubectl rollout restart deploy/metrics-server -n kube-system`.
- Raise `maxReplicas` and confirm the cluster (or GKE Autopilot) can provision capacity.
- Tune `behavior.scaleUp` (e.g. allow 100% increase every 15s) for spiky traffic.

## Prevention
- Always set CPU and memory requests; lint for missing requests in CI.
- Alert when HPA current replicas equal `maxReplicas` for more than 10 minutes.
- Load test scaling behavior with k6 before peak events.

# ArgoCD Application OutOfSync

**Severity:** SEV3 (SEV2 if blocking a hotfix) · **Owner:** Platform / GitOps · **Tags:** argocd, gitops, outofsync, out of sync, sync failed, drift, helm, self-heal, prune

## Symptoms
- ArgoCD UI or `argocd app get <app>` shows `Sync Status: OutOfSync` for a long time.
- Sync operations fail with `ComparisonError`, `one or more objects failed to apply`, or hooks stuck in `Running`.
- Live cluster state differs from Git (manual `kubectl edit` drift) or new commits are not deployed.
- Health may be `Degraded` or `Progressing` alongside the sync problem.

## Likely Causes
- Manual change in the cluster (drift) with `selfHeal` disabled.
- Fields mutated by controllers (HPA changing `replicas`, webhooks injecting sidecars) causing permanent diffs.
- Invalid manifests or Helm template errors in the latest commit.
- Missing CRDs, RBAC denied for the ArgoCD service account, or namespace not created.
- Repository credentials expired or the repo server cannot render the chart.

## Diagnosis
1. Show the diff: `argocd app diff <app>` to see exactly which fields differ.
2. Get details and conditions: `argocd app get <app> --show-operation`.
3. Render locally to catch template errors: `helm template <release> deploy/helm/<chart> -f values.yaml`.
4. Check repo-server and application-controller logs: `kubectl logs -n argocd deploy/argocd-repo-server`.
5. Confirm CRDs and namespaces exist and that the target revision is the expected commit.

## Immediate Mitigation
- Trigger a sync with prune: `argocd app sync <app> --prune` (add `--force` only for immutable-field conflicts).
- Enable automated `selfHeal` and `prune` so ArgoCD reverts manual drift.
- Add `ignoreDifferences` for controller-managed fields such as `/spec/replicas` when an HPA owns them.
- Fix the broken manifest in Git and push; never patch the cluster by hand during a GitOps incident.
- Use `syncOptions: [CreateNamespace=true, ServerSideApply=true]` for large CRDs or missing namespaces.

## Prevention
- Run `helm lint` and `helm template` plus schema validation in CI before merging.
- Enable automated sync with prune and selfHeal; restrict `kubectl edit` in production with RBAC.
- Alert on applications OutOfSync for more than 15 minutes.

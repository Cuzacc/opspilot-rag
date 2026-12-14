# PostgreSQL Connection Exhaustion

**Severity:** SEV1 (writes failing) · **Owner:** Database / SRE · **Tags:** postgresql, postgres, database, connections, too many clients, max_connections, connection pool, pgbouncer

## Symptoms
- Application errors: `FATAL: sorry, too many clients already` or `remaining connection slots are reserved`.
- Connection pool timeouts in the app (`timeout acquiring connection from pool`).
- `pg_stat_activity` count close to `max_connections`; many sessions `idle in transaction`.
- Error rate and latency rise across every service that shares the database.

## Likely Causes
- Each pod opens its own pool and the HPA scaled out: replicas x pool size > `max_connections`.
- Connection leak: connections not returned to the pool after errors.
- Long-running or stuck transactions (`idle in transaction`) holding connections and locks.
- Missing connection pooler (PgBouncer / Cloud SQL Auth Proxy pooling) in front of PostgreSQL.

## Diagnosis
1. Count connections by state: `SELECT state, count(*) FROM pg_stat_activity GROUP BY state;`.
2. Count by application/user: `SELECT usename, application_name, count(*) FROM pg_stat_activity GROUP BY 1,2 ORDER BY 3 DESC;`.
3. Find long transactions: `SELECT pid, now() - xact_start AS age, state, query FROM pg_stat_activity WHERE xact_start IS NOT NULL ORDER BY age DESC LIMIT 10;`.
4. Check the limit: `SHOW max_connections;` and compare with replicas x pool size from Helm values.
5. Check whether the HPA recently scaled the client deployment: `kubectl get hpa -n <ns>`.

## Immediate Mitigation
- Terminate idle-in-transaction sessions older than a few minutes: `SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE state = 'idle in transaction' AND now() - state_change > interval '5 minutes';`.
- Reduce the per-pod pool size or cap the client HPA `maxReplicas` so total connections fit.
- Restart the leaking service to release connections: `kubectl rollout restart deploy/<name> -n <ns>`.
- Put PgBouncer in transaction pooling mode in front of PostgreSQL.
- Only raise `max_connections` as a last resort; each connection costs memory.

## Prevention
- Budget connections: `sum(replicas_max x pool_size) < max_connections - reserved`.
- Set `idle_in_transaction_session_timeout` and statement timeouts.
- Alert when connections exceed 80% of `max_connections`.

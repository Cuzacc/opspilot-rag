# Redis Cache Eviction and Low Hit Ratio

**Severity:** SEV3 (SEV2 if database overload follows) · **Owner:** Platform SRE · **Tags:** redis, cache, eviction, evicted_keys, maxmemory, hit ratio, cache miss, memory

## Symptoms
- `INFO stats` shows `evicted_keys` increasing rapidly.
- Cache hit ratio drops (alert `LowCacheHitRatio`), and database QPS and latency rise at the same time.
- `used_memory` sits at or near `maxmemory`.
- Application logs show more cache misses and slower responses.

## Likely Causes
- `maxmemory` too small for the working set after traffic or data growth.
- Keys written without TTL so the cache fills with stale data.
- A large key or a new feature caching big payloads (values of several MB).
- Eviction policy not suited to the workload (e.g. `noeviction` causing write errors, or `volatile-*` with few TTL keys).
- Memory fragmentation (`mem_fragmentation_ratio` > 1.5).

## Diagnosis
1. Check memory and evictions: `redis-cli INFO memory` and `redis-cli INFO stats | grep -E "evicted_keys|keyspace_hits|keyspace_misses"`.
2. Compute hit ratio: `keyspace_hits / (keyspace_hits + keyspace_misses)`.
3. Find big keys: `redis-cli --bigkeys` and `redis-cli MEMORY USAGE <key>`.
4. Check policy: `redis-cli CONFIG GET maxmemory-policy`.
5. Check how many keys lack TTL: sample with `redis-cli --scan | head` and `TTL <key>`.

## Immediate Mitigation
- Increase `maxmemory` or scale the Redis instance tier (Memorystore: resize; self-hosted: raise limit and container memory).
- Set eviction policy to `allkeys-lru` (or `allkeys-lfu`) for pure cache workloads: `redis-cli CONFIG SET maxmemory-policy allkeys-lru`.
- Delete or shrink unexpectedly large keys found with `--bigkeys` (use `UNLINK` to avoid blocking).
- Add TTLs to cache writes and protect the database with rate limiting while the cache warms up.
- Make the application degrade gracefully (bypass cache on Redis errors) rather than fail requests.

## Prevention
- Always set TTLs on cache keys; alert on `evicted_keys` rate and hit ratio below 80%.
- Capacity plan the working set and keep `used_memory` below 75% of `maxmemory`.
- Avoid caching values larger than a few hundred KB.

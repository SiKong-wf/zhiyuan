-- Atomic Redis distributed lock lease renewal (Watchdog)
-- KEYS[1]: lock key, ARGV[1]: lock owner token, ARGV[2]: new TTL in milliseconds
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("PEXPIRE", KEYS[1], tonumber(ARGV[2]))
else
    return 0
end

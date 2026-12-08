-- Sliding-window rate limiter using Redis ZSet
-- KEYS[1] = rate limit key, ARGV[1] = nowMs, ARGV[2] = windowMs, ARGV[3] = maxRequests, ARGV[4] = memberId
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]

redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
    return {0, count}
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window + 2000)
return {1, count + 1}

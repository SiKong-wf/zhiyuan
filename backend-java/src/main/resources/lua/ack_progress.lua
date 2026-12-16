-- A stale worker must never remove a newer generation of the same lesson.
local removed = 0
for i=1,#ARGV,2 do
    local row = redis.call('HGET', KEYS[1], ARGV[i])
    if row and cjson.decode(row).token == ARGV[i+1] then
        removed = removed + redis.call('HDEL', KEYS[1], ARGV[i])
    end
end
return removed

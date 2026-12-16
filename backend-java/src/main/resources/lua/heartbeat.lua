-- Snapshots may expire, but uncommitted deltas never do.
-- Separates historical max readPercent from event-time-ordered latestReadPercent.
local member = ARGV[1] .. ':' .. ARGV[3]
local existing = redis.call('HGET', KEYS[3], member)
local incomingPct = tonumber(ARGV[4]) or 0
local incomingSec = tonumber(ARGV[6]) or 0
local incomingTs = tonumber(ARGV[10]) or 0

local row = {
    token = ARGV[8],
    userId = tonumber(ARGV[1]),
    courseId = tonumber(ARGV[2]),
    lessonId = tonumber(ARGV[3]),
    readPercent = incomingPct,
    latestReadPercent = incomingPct,
    activeHeading = ARGV[5],
    staySeconds = incomingSec,
    updatedAt = ARGV[7],
    eventTimeMs = incomingTs
}

if existing then
    local prev = cjson.decode(existing)
    local prevTs = tonumber(prev.eventTimeMs) or 0
    row.staySeconds = (tonumber(prev.staySeconds) or 0) + incomingSec
    row.readPercent = math.max(tonumber(prev.readPercent) or 0, incomingPct)
    if incomingTs < prevTs then
        row.latestReadPercent = tonumber(prev.latestReadPercent) or tonumber(prev.readPercent) or incomingPct
        row.activeHeading = prev.activeHeading or ARGV[5]
        row.updatedAt = prev.updatedAt or ARGV[7]
        row.eventTimeMs = prevTs
    end
end

if ARGV[9] == 'live' then
    for i = 1, 2 do
        local prevSnapTs = tonumber(redis.call('HGET', KEYS[i], 'event_time_ms') or '0') or 0
        if incomingTs >= prevSnapTs then
            redis.call('HSET', KEYS[i],
                'course_id', ARGV[2],
                'lesson_id', ARGV[3],
                'read_percent', ARGV[4],
                'latest_read_percent', ARGV[4],
                'active_heading', ARGV[5],
                'updated_at', ARGV[7],
                'event_time_ms', tostring(incomingTs))
        end
        redis.call('EXPIRE', KEYS[i], 604800)
    end
    redis.call('INCR', KEYS[4])
end

redis.call('HSET', KEYS[3], member, cjson.encode(row))
return 1

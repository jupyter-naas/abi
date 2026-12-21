CREATE INDEX IF NOT EXISTS idx_analytics_events_user_ts ON analytics_events (user_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_analytics_hourly_user_hour ON analytics_hourly (user_id, bucket_hour);
CREATE INDEX IF NOT EXISTS idx_analytics_user_hourly_user_hour ON analytics_user_hourly (user_id, bucket_hour);

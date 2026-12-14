CREATE TABLE IF NOT EXISTS appointment_bookings (
 id TEXT PRIMARY KEY, start_at INTEGER UNIQUE NOT NULL, end_at INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('holding','pending','confirmed','failed')),
 name TEXT NOT NULL, email TEXT NOT NULL, event_id TEXT NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS appointment_attempts (bucket TEXT PRIMARY KEY, attempts INTEGER NOT NULL);

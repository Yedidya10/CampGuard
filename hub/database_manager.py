import sqlite3
import datetime
import json

DB_NAME = "campguard.db"

def init_db():
  """Initializes the database and creates tables if they don't exist."""
  conn = sqlite3.connect(DB_NAME)
  cursor = conn.cursor()
  
  # Table for system configuration (Armed/Disarmed)
  cursor.execute('''CREATE TABLE IF NOT EXISTS config 
                    (key TEXT PRIMARY KEY, value TEXT)''')
  
  # Table for alert logs (legacy — kept for backwards compat)
  cursor.execute('''CREATE TABLE IF NOT EXISTS alerts 
                    (id INTEGER PRIMARY KEY AUTOINCREMENT, 
                      timestamp TEXT, 
                      device_id TEXT)''')

  # Table for sensor events (new — rich event logging)
  cursor.execute('''CREATE TABLE IF NOT EXISTS events
                    (id INTEGER PRIMARY KEY AUTOINCREMENT,
                     timestamp TEXT NOT NULL,
                     event_type TEXT NOT NULL,
                     sensor_source TEXT,
                     threat_level TEXT,
                     details TEXT)''')
  
  # Set defaults if empty
  cursor.execute("INSERT OR IGNORE INTO config (key, value) VALUES ('is_armed', '1')")
  cursor.execute("INSERT OR IGNORE INTO config (key, value) VALUES ('resident_ble_uuid', '')")
  cursor.execute("INSERT OR IGNORE INTO config (key, value) VALUES ('pre_alert_disarm_seconds', '15')")

  conn.commit()
  conn.close()

def set_armed_status(status):
  val = 1 if status else 0
  conn = sqlite3.connect(DB_NAME)
  conn.cursor().execute("UPDATE config SET value = ? WHERE key = 'is_armed'", (val,))
  conn.commit()
  conn.close()

def get_armed_status():
  conn = sqlite3.connect(DB_NAME)
  res = conn.cursor().execute("SELECT value FROM config WHERE key = 'is_armed'").fetchone()
  conn.close()
  return True if res and res[0] == '1' else False

def log_alert(device_address):
  timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
  conn = sqlite3.connect(DB_NAME)
  conn.cursor().execute("INSERT INTO alerts (timestamp, device_id) VALUES (?, ?)", (timestamp, device_address))
  conn.commit()
  conn.close()

def log_event(event_type: str, sensor_source: str = None,
              threat_level: str = None, details: dict = None):
  """Log a sensor event to the events table.

  Args:
      event_type: One of 'motion', 'presence', 'zipper', 'audio', 'alert',
                  'deterrence', 'disarm', 'resident_detected', 'state_change'.
      sensor_source: Which sensor triggered it ('rcwl0516', 'ld2410', 'microphone', 'ble').
      threat_level: Current threat zone ('critical', 'danger', 'warning', 'watch', None).
      details: Additional JSON-serializable data.
  """
  timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
  details_json = json.dumps(details) if details else None
  conn = sqlite3.connect(DB_NAME)
  conn.cursor().execute(
      "INSERT INTO events (timestamp, event_type, sensor_source, threat_level, details) "
      "VALUES (?, ?, ?, ?, ?)",
      (timestamp, event_type, sensor_source, threat_level, details_json))
  conn.commit()
  conn.close()

def get_recent_alerts(limit=5):
  conn = sqlite3.connect(DB_NAME)
  res = conn.cursor().execute("SELECT timestamp FROM alerts ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
  conn.close()
  return [row[0] for row in res]

def get_recent_events(limit: int = 20, event_type: str = None):
  """Retrieve recent events, optionally filtered by type."""
  conn = sqlite3.connect(DB_NAME)
  if event_type:
      res = conn.cursor().execute(
          "SELECT timestamp, event_type, sensor_source, threat_level, details "
          "FROM events WHERE event_type = ? ORDER BY id DESC LIMIT ?",
          (event_type, limit)).fetchall()
  else:
      res = conn.cursor().execute(
          "SELECT timestamp, event_type, sensor_source, threat_level, details "
          "FROM events ORDER BY id DESC LIMIT ?",
          (limit,)).fetchall()
  conn.close()
  return [
      {"timestamp": r[0], "event_type": r[1], "sensor_source": r[2],
       "threat_level": r[3], "details": json.loads(r[4]) if r[4] else None}
      for r in res
  ]

def clear_all_alerts():
  conn = sqlite3.connect(DB_NAME)
  conn.cursor().execute("DELETE FROM alerts")
  conn.commit()
  conn.close()

def get_config(key: str, default: str = None) -> str:
  """Get a configuration value by key."""
  conn = sqlite3.connect(DB_NAME)
  res = conn.cursor().execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
  conn.close()
  return res[0] if res else default

def set_config(key: str, value: str):
  """Set a configuration value."""
  conn = sqlite3.connect(DB_NAME)
  conn.cursor().execute(
      "INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)", (key, value))
  conn.commit()
  conn.close()
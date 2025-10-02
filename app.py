from flask import Flask, render_template, request, jsonify
import sqlite3
from datetime import datetime, timedelta
from flaskwebgui import FlaskUI




app = Flask(__name__)
DB_PATH = "coworking.db"

# ---------------- DB init ----------------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS clients (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone TEXT UNIQUE,
                    name TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS reservations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    seat_number TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    duration_type TEXT NOT NULL,
                    end_time TEXT NOT NULL
                )''')
    c.execute('''CREATE TABLE IF NOT EXISTS todos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    completed INTEGER DEFAULT 0
                )''')
    conn.commit()
    conn.close()

# ---------------- helpers ----------------
def calculate_end_time(duration_type, start_time: datetime):
    """Return a datetime for the reservation end based on duration_type."""
    # Normalize some common aliases if you used different strings earlier
    d = duration_type.lower()
    if d in ("1h", "1hour", "1_hour"):
        return start_time + timedelta(hours=1)
    if d in ("2h", "2hour", "2_hours"):
        return start_time + timedelta(hours=2)
    if d in ("4h", "4hour", "4_hours"):
        return start_time + timedelta(hours=4)
    if d in ("halfday_am", "half_day_am", "halfday1", "session1"):
        # AM session ends at 15:30 same day
        return datetime.combine(start_time.date(), datetime.strptime("15:30", "%H:%M").time())
    if d in ("halfday_pm", "half_day_pm", "halfday2", "session2"):
        # PM session ends at 22:00 same day
        return datetime.combine(start_time.date(), datetime.strptime("22:00", "%H:%M").time())
    if d in ("day", "fullday"):
        # Full day ends at 22:00 same day
        return datetime.combine(start_time.date(), datetime.strptime("22:00", "%H:%M").time())
    if d in ("week", "1week"):
        return start_time + timedelta(weeks=1)
    if d in ("2week", "2_weeks", "2weeks"):
        return start_time + timedelta(weeks=2)
    if d in ("month", "1month"):
        return start_time + timedelta(days=30)
    if d in ("3month", "3months", "3_months"):
        return start_time + timedelta(days=90)
    # unknown -> raise to allow caller to return a friendly error
    raise ValueError(f"Unknown duration type: {duration_type}")

# ---------------- routes ----------------
@app.route("/")
def index():
    return render_template("floor.html")

@app.route("/get_reserved_seats")
def get_reserved_seats():
    """Return currently active reservations (end_time > now).
       Returns JSON: [{ "seat_number": "seat-1", "end_time": "YYYY-MM-DD HH:MM:SS" }, ...]
    """
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT seat_number, end_time FROM reservations WHERE end_time > ?", (now_str,))
    rows = c.fetchall()
    conn.close()
    results = [{"seat_number": r[0], "end_time": r[1]} for r in rows]
    return jsonify(results)

@app.route("/search_client")
def search_client():
    phone = request.args.get("phone", "")
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT id, phone, name FROM clients WHERE phone LIKE ?", (f"%{phone}%",))
    results = [{"id": row[0], "phone": row[1], "name": row[2]} for row in c.fetchall()]
    conn.close()
    return jsonify(results)

@app.route("/reserve", methods=["POST"])
def reserve():
    data = request.get_json() or {}
    phone = (data.get("phone") or "").strip()
    name = (data.get("name") or "").strip()
    seat_number = data.get("seat_number")
    duration_type = data.get("duration")

    # basic validation
    if not phone or not name or not seat_number or not duration_type:
        return jsonify({"success": False, "error": "Missing required fields"}), 400

    start_time = datetime.now()
    try:
        end_dt = calculate_end_time(duration_type, start_time)
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400

    start_str = start_time.strftime("%Y-%m-%d %H:%M:%S")
    end_str = end_dt.strftime("%Y-%m-%d %H:%M:%S")

    # Check seat availability (no active reservation overlapping)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(DB_PATH, timeout=10) as conn:
        c = conn.cursor()
        # If there is already a reservation for that seat with end_time > now => blocked
        c.execute("SELECT COUNT(1) FROM reservations WHERE seat_number = ? AND end_time > ?", (seat_number, now_str))
        if c.fetchone()[0] > 0:
            return jsonify({"success": False, "error": "Seat already reserved"}), 409

        # Insert or ignore client (phone unique)
        c.execute("INSERT OR IGNORE INTO clients (phone, name) VALUES (?, ?)", (phone, name))
        # Insert reservation
        c.execute("""INSERT INTO reservations (seat_number, phone, start_time, duration_type, end_time)
                     VALUES (?, ?, ?, ?, ?)""", (seat_number, phone, start_str, duration_type, end_str))
        conn.commit()

    return jsonify({"success": True, "seat_number": seat_number, "end_time": end_str})


# ---------------- DASHBOARD ROUTE ----------------
@app.route("/dashboard")
def dashboard():
    """Receptionist dashboard showing general info and reservations."""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # General info
    total_seats = 44
    c.execute("SELECT COUNT(DISTINCT seat_number) FROM reservations WHERE end_time > ?", (now_str,))
    reserved_count = c.fetchone()[0] or 0
    free_seats = total_seats - reserved_count

    # Count reservations this week
    start_week = datetime.now() - timedelta(days=datetime.now().weekday())
    start_week_str = start_week.strftime("%Y-%m-%d 00:00:00")
    end_week = start_week + timedelta(days=7)
    end_week_str = end_week.strftime("%Y-%m-%d 23:59:59")
    c.execute("SELECT COUNT(1) FROM reservations WHERE start_time BETWEEN ? AND ?", (start_week_str, end_week_str))
    reservations_week = c.fetchone()[0] or 0

    # Today's reservations (short-term only: duration <=1 day)
    today_str = datetime.now().strftime("%Y-%m-%d")
    c.execute("""
        SELECT r.id, r.seat_number, r.phone, c.name, r.start_time, r.end_time
        FROM reservations r
        LEFT JOIN clients c ON r.phone = c.phone
        WHERE date(r.start_time) = ? AND (julianday(r.end_time) - julianday(r.start_time)) <= 1
    """, (today_str,))
    today_reservations = [
        (r[0], r[1], r[2], r[3], datetime.strptime(r[4], "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M"),
         datetime.strptime(r[5], "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M"))
        for r in c.fetchall()
    ]

    # Long subscription clients (>1 day remaining)
    c.execute("""
        SELECT r.id, r.seat_number, r.phone, c.name, r.start_time, r.end_time,
               (julianday(r.end_time) - julianday(?)) as days_left
        FROM reservations r
        LEFT JOIN clients c ON r.phone = c.phone
        WHERE julianday(r.end_time) - julianday(?) > 1
    """, (now_str, now_str))
    long_clients = [
        (r[0], r[1], r[2], r[3], datetime.strptime(r[4], "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M"),
         datetime.strptime(r[5], "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M"), r[6])
        for r in c.fetchall()
    ]

    # To-do list
    c.execute("SELECT id, text, completed FROM todos ORDER BY id")
    todos = c.fetchall()

    conn.close()

    return render_template(
        "dashboard.html",
        free_seats=free_seats,
        reservations_week=reservations_week,
        today_reservations=today_reservations,
        long_clients=long_clients,
        todos=todos
    )

# ---------------- DASHBOARD CRUD ----------------

@app.route("/cancel_reservation", methods=["POST"])
def cancel_reservation():
    data = request.get_json() or {}
    res_id = data.get("id")
    if not res_id:
        return jsonify({"success": False, "error": "Missing reservation ID"}), 400

    with sqlite3.connect(DB_PATH) as conn:
        c = conn.cursor()
        c.execute("DELETE FROM reservations WHERE id = ?", (res_id,))
        conn.commit()

    return jsonify({"success": True})

@app.route("/change_seat", methods=["POST"])
def change_seat():
    data = request.get_json() or {}
    res_id = data.get("id")
    new_seat = data.get("new_seat")
    if not res_id or not new_seat:
        return jsonify({"success": False, "error": "Missing data"}), 400

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # Check if new seat is free
    with sqlite3.connect(DB_PATH, timeout=10) as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(1) FROM reservations WHERE seat_number = ? AND end_time > ?", (new_seat, now_str))
        if c.fetchone()[0] > 0:
            return jsonify({"success": False, "error": "Seat already reserved"}), 409
        # Update reservation
        c.execute("UPDATE reservations SET seat_number = ? WHERE id = ?", (new_seat, res_id))
        conn.commit()

    return jsonify({"success": True})

# ---------------- CLIENTS ROUTES ----------------
@app.route("/clients")
def clients():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT id, phone, name FROM clients ORDER BY name")
    clients = c.fetchall()
    conn.close()
    return render_template("clients.html", clients=clients)

@app.route("/delete_client", methods=["POST"])
def delete_client():
    data = request.get_json() or {}
    client_id = data.get("id")
    if not client_id:
        return jsonify({"success": False, "error": "Missing client ID"}), 400
    with sqlite3.connect(DB_PATH) as conn:
        c = conn.cursor()
        c.execute("DELETE FROM clients WHERE id = ?", (client_id,))
        conn.commit()
    return jsonify({"success": True})

@app.route("/get_client_reservations")
def get_client_reservations():
    phone = request.args.get("phone")
    if not phone:
        return jsonify({"success": False, "error": "Missing phone"}), 400
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT seat_number, start_time, end_time, duration_type FROM reservations WHERE phone = ? ORDER BY start_time DESC", (phone,))
    rows = c.fetchall()
    conn.close()
    reservations = [{"seat_number": r[0], "start_time": r[1], "end_time": r[2], "duration_type": r[3]} for r in rows]
    return jsonify({"success": True, "reservations": reservations})

# ---------------- TO-DO ROUTES ----------------
@app.route("/add_todo", methods=["POST"])
def add_todo():
    data = request.get_json() or {}
    text = data.get("text")
    if not text:
        return jsonify({"success": False, "error": "Missing text"}), 400
    with sqlite3.connect(DB_PATH) as conn:
        c = conn.cursor()
        c.execute("INSERT INTO todos (text) VALUES (?)", (text,))
        new_id = c.lastrowid
        conn.commit()
    return jsonify({"success": True, "id": new_id, "text": text, "completed": 0})

@app.route("/delete_todo", methods=["POST"])
def delete_todo():
    data = request.get_json() or {}
    todo_id = data.get("id")
    if not todo_id:
        return jsonify({"success": False, "error": "Missing id"}), 400
    with sqlite3.connect(DB_PATH) as conn:
        c = conn.cursor()
        c.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
        conn.commit()
    return jsonify({"success": True})

@app.route("/update_todo", methods=["POST"])
def update_todo():
    data = request.get_json() or {}
    todo_id = data.get("id")
    text = data.get("text")
    if not todo_id or not text:
        return jsonify({"success": False, "error": "Missing data"}), 400
    with sqlite3.connect(DB_PATH) as conn:
        c = conn.cursor()
        c.execute("UPDATE todos SET text = ? WHERE id = ?", (text, todo_id))
        conn.commit()
    return jsonify({"success": True})

@app.route("/toggle_todo", methods=["POST"])
def toggle_todo():
    data = request.get_json() or {}
    todo_id = data.get("id")
    if not todo_id:
        return jsonify({"success": False, "error": "Missing id"}), 400
    with sqlite3.connect(DB_PATH) as conn:
        c = conn.cursor()
        c.execute("SELECT completed FROM todos WHERE id = ?", (todo_id,))
        row = c.fetchone()
        if not row:
            return jsonify({"success": False, "error": "Not found"}), 404
        new_completed = 1 if row[0] == 0 else 0
        c.execute("UPDATE todos SET completed = ? WHERE id = ?", (new_completed, todo_id))
        conn.commit()
    return jsonify({"success": True, "completed": new_completed})

# ---------------- main ----------------
if __name__ == "__main__":
    init_db()
    app.run(debug=True)
from flask import Flask, render_template, request, jsonify, session
from functools import wraps
import pymysql
import secrets
from datetime import datetime
import traceback

app = Flask(__name__)
app.secret_key = secrets.token_hex(16)

# ========== НАСТРОЙКИ БД ==========
DB_CONFIG = {
    'host': 'bpnsjupqnrsnfbdkpag7-mysql.services.clever-cloud.com',
    'user': 'ucdennlmuxfhwhmf',
    'password': 'iyhORGLPfCNVMYkn5VCb',
    'database': 'bpnsjupqnrsnfbdkpag7',
    'charset': 'utf8mb4',
    'cursorclass': pymysql.cursors.DictCursor
}

# Пароль для входа в панель
PANEL_PASSWORD = 'admin123'

# ========== ДЕКОРАТОР ДЛЯ ПРОВЕРКИ АВТОРИЗАЦИИ ==========
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('logged_in'):
            return jsonify({'error': 'Unauthorized'}), 401
        return f(*args, **kwargs)
    return decorated

# ========== ПОДКЛЮЧЕНИЕ К БД ==========
def get_db():
    return pymysql.connect(**DB_CONFIG)

# ========== ВХОД / ВЫХОД ==========
@app.route('/api/login', methods=['POST'])
def api_login():
    data = request.get_json()
    if data and data.get('password') == PANEL_PASSWORD:
        session['logged_in'] = True
        return jsonify({'ok': True})
    return jsonify({'error': 'Неверный пароль'}), 401

@app.route('/api/logout', methods=['POST'])
def api_logout():
    session.clear()
    return jsonify({'ok': True})

# ========== ДАШБОРД ==========
@app.route('/api/dashboard')
@login_required
def api_dashboard():
    conn = get_db()
    cur = conn.cursor()
    # общее число жалоб
    cur.execute("SELECT COUNT(*) as cnt FROM complaints")
    total = cur.fetchone()['cnt']

    # по статусам
    cur.execute("SELECT status, COUNT(*) as cnt FROM complaints GROUP BY status")
    status_counts = {row['status']: row['cnt'] for row in cur.fetchall()}
    new_cnt = status_counts.get('новая', 0)
    in_work = status_counts.get('в_работе', 0)
    closed = status_counts.get('отработана', 0)

    # действий модерации (из mod_logs, общее)
    cur.execute("SELECT COUNT(*) as cnt FROM mod_logs")
    mod_actions = cur.fetchone()['cnt']

    # последние 5 жалоб
    cur.execute("SELECT complaint_id, user_id, organization, status, created_at FROM complaints ORDER BY created_at DESC LIMIT 5")
    recent = [{
        'id': str(row['complaint_id']),
        'userId': str(row['user_id']),
        'organization': row['organization'],
        'status': row['status'].capitalize() if row['status'] else '',
        'date': row['created_at'].strftime('%d.%m.%Y %H:%M')
    } for row in cur.fetchall()]

    conn.close()
    return jsonify({
        'total': total,
        'new_count': new_cnt,
        'in_progress': in_work,
        'mod_actions': mod_actions,
        'chart_data': [new_cnt, in_work, closed],
        'recent': recent
    })

# ========== ЖАЛОБЫ ==========
@app.route('/api/complaints')
@login_required
def api_complaints():
    status = request.args.get('status')
    organization = request.args.get('organization')
    search = request.args.get('search')
    conn = get_db()
    cur = conn.cursor()
    query = "SELECT * FROM complaints WHERE 1=1"
    params = []
    if status:
        query += " AND status = %s"
        params.append(status)
    if organization:
        query += " AND organization = %s"
        params.append(organization)
    if search:
        query += " AND (complaint_id LIKE %s OR user_id LIKE %s OR user_message LIKE %s)"
        like = f"%{search}%"
        params.extend([like, like, like])
    query += " ORDER BY created_at DESC"
    cur.execute(query, params)
    complaints = [{
        'id': str(row['complaint_id']),
        'userId': str(row['user_id']),
        'organization': row['organization'],
        'status': row['status'].capitalize() if row['status'] else '',
        'date': row['created_at'].strftime('%d.%m.%Y %H:%M'),
        'text': row['user_message'] or '',
        'extraAnswers': row['extra_answers'],
        'anonymous': bool(row['anonymous'])
    } for row in cur.fetchall()]
    conn.close()
    return jsonify(complaints)

@app.route('/api/complaints', methods=['POST'])
@login_required
def api_create_complaint():
    data = request.get_json()
    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO complaints (user_id, user_message, organization, status, anonymous, extra_answers) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (data['userId'], data.get('text', ''), data['organization'],
             'новая', int(data.get('anonymous', False)), data.get('extraAnswers', ''))
        )
        conn.commit()
        cid = str(cur.lastrowid)
        conn.close()
        return jsonify({'ok': True, 'complaint_id': cid})
    except Exception as e:
        return jsonify({'error': str(e)}), 400

@app.route('/api/complaints/<cid>', methods=['PUT'])
@login_required
def api_update_complaint(cid):
    data = request.get_json()
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "UPDATE complaints SET user_id=%s, user_message=%s, organization=%s, status=%s, anonymous=%s, extra_answers=%s "
        "WHERE complaint_id=%s",
        (data['userId'], data.get('text', ''), data['organization'],
         data['status'].lower(), int(data.get('anonymous', False)), data.get('extraAnswers', ''), cid)
    )
    affected = cur.rowcount
    conn.commit()
    conn.close()
    if affected:
        return jsonify({'ok': True})
    return jsonify({'error': 'Жалоба не найдена'}), 404

@app.route('/api/complaints/<cid>', methods=['DELETE'])
@login_required
def api_delete_complaint(cid):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM complaints WHERE complaint_id=%s", (cid,))
    conn.commit()
    affected = cur.rowcount
    conn.close()
    if affected:
        return jsonify({'ok': True})
    return jsonify({'error': 'Жалоба не найдена'}), 404

@app.route('/api/complaints/<cid>/status', methods=['PATCH'])
@login_required
def api_change_status(cid):
    data = request.get_json()
    new_status = data['status'].lower()  # новая, в_работе, отработана
    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE complaints SET status=%s WHERE complaint_id=%s", (new_status, cid))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

# ========== СОТРУДНИКИ ==========
@app.route('/api/staff')
@login_required
def api_staff():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT DISTINCT c.assigned_staff_id as id FROM complaints WHERE assigned_staff_id IS NOT NULL
    """)
    staff_ids = [row['id'] for row in cur.fetchall()]
    result = []
    for sid in staff_ids:
        cur.execute("SELECT COUNT(*) as cnt FROM complaints WHERE assigned_staff_id=%s AND status='отработана'", (sid,))
        closed = cur.fetchone()['cnt']
        cur.execute("SELECT COUNT(*) as cnt FROM complaints WHERE assigned_staff_id=%s AND status='в_работе'", (sid,))
        in_work = cur.fetchone()['cnt']
        cur.execute("SELECT AVG(rating) as avg_rating, COUNT(rating) as cnt_rating FROM complaints WHERE assigned_staff_id=%s AND rating IS NOT NULL", (sid,))
        rating_row = cur.fetchone()
        avg_rating = round(rating_row['avg_rating'], 1) if rating_row['cnt_rating'] > 0 else 0
        result.append({
            'id': str(sid),
            'name': str(sid),  # можно сохранять имена отдельно, пока без имени
            'done': closed,
            'active': in_work,
            'rating': avg_rating
        })
    conn.close()
    return jsonify(result)

@app.route('/api/staff', methods=['POST'])
@login_required
def api_create_staff():
    data = request.get_json()
    # В вашей текущей БД таблица staff отсутствует, используем таблицу complaints.
    # Минимально: можно добавить запись с нулевым рейтингом, но проще вести отдельную таблицу.
    # Пока возвращаем ошибку или создаём пустую запись в complaints?
    # Для реальной работы нужно создать таблицу staff или хранить в complaints.
    # Пока оставим заглушку, чтобы не ломать панель.
    return jsonify({'error': 'Создание сотрудника через панель пока не поддерживается. Используйте команды бота.'}), 400

@app.route('/api/staff/<sid>', methods=['DELETE'])
@login_required
def api_delete_staff(sid):
    # Удалить сотрудника – убрать из всех complaints?
    # Просто сбросим assigned_staff_id.
    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE complaints SET assigned_staff_id = NULL WHERE assigned_staff_id=%s", (sid,))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

# ========== ЧЁРНЫЙ СПИСОК ==========
@app.route('/api/blacklist')
@login_required
def api_blacklist():
    # Предположим, что в коде бота чёрный список хранится в set, но для панели нужна таблица.
    # Создадим таблицу, если её нет, при старте.
    # Для простоты будем хранить в таблице blacklist (user_id). Уже есть таблица mod_logs, но лучше отдельно.
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT user_id FROM blacklist")
    blacklist = [str(row['user_id']) for row in cur.fetchall()]
    conn.close()
    # вернём в формате, который ожидает панель: массив ID
    return jsonify(blacklist)

@app.route('/api/blacklist', methods=['POST'])
@login_required
def api_add_blacklist():
    data = request.get_json()
    user_id = data['userId']
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute("INSERT IGNORE INTO blacklist (user_id) VALUES (%s)", (user_id,))
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 400

@app.route('/api/blacklist/<uid>', methods=['DELETE'])
@login_required
def api_remove_blacklist(uid):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM blacklist WHERE user_id=%s", (uid,))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

# ========== ЖУРНАЛ МОДЕРАЦИИ ==========
@app.route('/api/modlog')
@login_required
def api_modlog():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM mod_logs ORDER BY action_time DESC LIMIT 100")
    logs = [{
        'time': row['action_time'].strftime('%d.%m.%Y %H:%M'),
        'action': row['action'],
        'initiator': str(row['initiator_id']),
        'target': str(row['target_id']),
        'reversible': row['action'] in ('kick', 'ban')  # упростим
    } for row in cur.fetchall()]
    conn.close()
    return jsonify(logs)

# ========== НАСТРОЙКИ ==========
@app.route('/api/settings')
@login_required
def api_get_settings():
    # Настройки храним в отдельной таблице settings (key-value)
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT setting_key, setting_value FROM settings")
    rows = cur.fetchall()
    settings_dict = {row['setting_key']: row['setting_value'] for row in rows}
    conn.close()
    # Парсим
    import json
    organizations = json.loads(settings_dict.get('organizations', '{"FSIN":true,"GAI":false,"VCH":false}'))
    reminders = json.loads(settings_dict.get('reminders', '["14:00","14:30"]'))
    antislav = settings_dict.get('antislav', 'true') == 'true'
    auto_moderation = settings_dict.get('auto_moderation', 'false') == 'true'
    return jsonify({
        'organizations': organizations,
        'reminders': reminders,
        'antislav': antislav,
        'autoModeration': auto_moderation
    })

@app.route('/api/settings', methods=['POST'])
@login_required
def api_save_settings():
    data = request.get_json()
    conn = get_db()
    cur = conn.cursor()
    import json
    updates = {
        'organizations': json.dumps(data.get('organizations', {})),
        'reminders': json.dumps(data.get('reminders', [])),
        'antislav': 'true' if data.get('antislav') else 'false',
        'auto_moderation': 'true' if data.get('autoModeration') else 'false'
    }
    for key, value in updates.items():
        cur.execute("REPLACE INTO settings (setting_key, setting_value) VALUES (%s, %s)", (key, value))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

# ========== СТАТИКА ==========
@app.route('/')
def index():
    return render_template('index.html')

# ========== ИНИЦИАЛИЗАЦИЯ ТАБЛИЦ ПРИ ЗАПУСКЕ ==========
def init_db_tables():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS blacklist (
            user_id BIGINT PRIMARY KEY
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            setting_key VARCHAR(50) PRIMARY KEY,
            setting_value TEXT NOT NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    # Заполним настройки по умолчанию, если пусто
    cur.execute("SELECT COUNT(*) as cnt FROM settings")
    if cur.fetchone()['cnt'] == 0:
        import json
        defaults = [
            ('organizations', json.dumps({'FSIN': True, 'GAI': False, 'VCH': False})),
            ('reminders', json.dumps(['14:00', '14:30'])),
            ('antislav', 'true'),
            ('auto_moderation', 'false')
        ]
        for k, v in defaults:
            cur.execute("INSERT INTO settings (setting_key, setting_value) VALUES (%s, %s)", (k, v))
    conn.commit()
    conn.close()

if __name__ == '__main__':
    init_db_tables()
    app.run(host='0.0.0.0', port=5000, debug=True)

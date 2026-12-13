import re
import secrets
import sqlite3
from pathlib import Path

import requests
from flask import Flask, abort, g, jsonify, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.config.update(SECRET_KEY=secrets.token_hex(32), SESSION_COOKIE_SAMESITE='Lax',
                  SESSION_COOKIE_HTTPONLY=True, MAX_CONTENT_LENGTH=16384)
folder = Path(app.instance_path)
folder.mkdir(exist_ok=True)


def db():
    if 'db' not in g:
        g.db = sqlite3.connect(folder / 'weather.sqlite')
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys=ON')
    return g.db


@app.teardown_appcontext
def close_db(error):
    if 'db' in g:
        g.db.close()


with app.app_context():
    db().executescript('''
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','user')));
    CREATE TABLE IF NOT EXISTS cities(
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL,
        latitude REAL NOT NULL, longitude REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS history(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id),
        city_id INTEGER NOT NULL REFERENCES cities(id),
        temperature REAL NOT NULL, humidity INTEGER NOT NULL, wind REAL NOT NULL,
        queried_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    ''')


@app.errorhandler(400)
@app.errorhandler(401)
@app.errorhandler(404)
@app.errorhandler(502)
def error_response(error):
    return jsonify(error=error.description if not error.description.isascii()
                   else 'Запись или страница не найдена' if error.code == 404 else 'Ошибка запроса'), error.code


def fields(*keys):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) for k in keys):
        abort(400, 'Проверьте поля формы')
    return [data[k] for k in keys]


@app.before_request
def authorize():
    if request.path.startswith('/api/') and request.path not in ('/api/login', '/api/register'):
        g.user = db().execute('SELECT id, login, role FROM users WHERE id=?',
                              (session.get('uid'),)).fetchone()
        if not g.user:
            abort(401, 'Войдите в аккаунт')


@app.post('/api/register')
@app.post('/api/login')
def auth():
    login, password = fields('login', 'password')
    login = login.strip().lower()
    if not re.fullmatch(r'[a-z0-9_]{3,24}', login) or not 8 <= len(password) <= 128 or not password.strip():
        abort(400, 'Логин: 3–24 символа (a–z, цифры, _). Пароль: 8–128 символов.')
    register = request.path == '/api/register'
    if register:
        hashed = generate_password_hash(password, method='scrypt')
        try:
            with db() as conn:
                conn.execute('BEGIN IMMEDIATE')
                role = 'user' if conn.execute('SELECT 1 FROM users LIMIT 1').fetchone() else 'admin'
                conn.execute('INSERT INTO users(login,password_hash,role) VALUES(?,?,?)',
                             (login, hashed, role))
        except sqlite3.IntegrityError:
            abort(400, 'Логин уже занят')
    user = db().execute('SELECT * FROM users WHERE login=?', (login,)).fetchone()
    if not register and (not user or not check_password_hash(user['password_hash'], password)):
        abort(401, 'Неверный логин или пароль')
    session.clear()
    session['uid'] = user['id']
    return jsonify(login=login, role=user['role']), 201 if register else 200


@app.post('/api/logout')
def logout():
    session.clear()
    return jsonify(ok=True)


def weather(name):
    try:
        geo = requests.get('https://geocoding-api.open-meteo.com/v1/search',
                           params={'name': name, 'count': 1, 'language': 'ru'}, timeout=8)
        geo.raise_for_status()
        results = geo.json().get('results')
        if not results:
            abort(404, 'Город не найден')
        city = results[0]
        response = requests.get('https://api.open-meteo.com/v1/forecast', params={
            'latitude': city['latitude'], 'longitude': city['longitude'],
            'current': 'temperature_2m,relative_humidity_2m,wind_speed_10m'}, timeout=8)
        response.raise_for_status()
        now = response.json()['current']
        values = (float(now['temperature_2m']), int(now['relative_humidity_2m']),
                  float(now['wind_speed_10m']))
        return city, values
    except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError):
        abort(502, 'Сервис погоды недоступен. Повторите позже.')


SELECT = '''SELECT h.*, c.name AS city, c.country, u.login FROM history h
            JOIN cities c ON h.city_id=c.id JOIN users u ON h.user_id=u.id
            WHERE (?='admin' OR h.user_id=?)'''


def visible(item=None):
    params = (g.user['role'], g.user['id'])
    if item is None:
        rows = db().execute(SELECT + ' ORDER BY queried_at DESC, h.id DESC', params)
        return [dict(row) for row in rows]
    row = db().execute(SELECT + ' AND h.id=?', (*params, item)).fetchone()
    if not row:
        abort(404, 'Запись не найдена')
    return dict(row)


@app.route('/api/history', methods=['GET', 'POST'])
@app.route('/api/history/<int:item>', methods=['GET', 'PUT', 'DELETE'])
def history(item=None):
    if item is not None:
        record = visible(item)
        if request.method in ('GET', 'HEAD'):
            return jsonify(record)
        if request.method == 'DELETE':
            with db() as conn:
                conn.execute('DELETE FROM history WHERE id=?', (item,))
            return jsonify(ok=True)
    elif request.method in ('GET', 'HEAD'):
        return jsonify(user=dict(g.user), items=visible())
    name = fields('city')[0].strip()
    if not re.fullmatch(r"[^\W\d_]+(?:[ .'-][^\W\d_]+)*", name) or not 2 <= len(name) <= 80:
        abort(400, 'Введите название города (2–80 символов)')
    city, values = weather(name)
    with db() as conn:
        conn.execute('INSERT OR IGNORE INTO cities VALUES(?,?,?,?,?)',
                     (city['id'], city['name'], city.get('country', ''), city['latitude'], city['longitude']))
        if item is None:
            item = conn.execute('''INSERT INTO history(city_id,temperature,humidity,wind,user_id)
                                   VALUES(?,?,?,?,?)''', (city['id'], *values, g.user['id'])).lastrowid
        else:
            conn.execute('''UPDATE history SET city_id=?, temperature=?, humidity=?, wind=?,
                            queried_at=CURRENT_TIMESTAMP WHERE id=?''', (city['id'], *values, item))
        result = visible(item)
    return jsonify(result), 201 if request.method == 'POST' else 200


@app.get('/')
@app.get('/login')
@app.get('/register')
@app.get('/new')
@app.get('/history/<int:item>')
@app.get('/history/<int:item>/edit')
def page(item=None):
    return render_template('index.html')


if __name__ == '__main__':
    app.run()

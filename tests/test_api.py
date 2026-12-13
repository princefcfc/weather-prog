import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app as application

# Tests use a throwaway database file: instance/weather.sqlite is never touched.
_tmpdir = tempfile.TemporaryDirectory()
_db_path = Path(_tmpdir.name) / 'test.sqlite'
_test_db = sqlite3.connect(_db_path)
_test_db.executescript('''
CREATE TABLE users(id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','user')));
CREATE TABLE cities(id INTEGER PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL,
    latitude REAL NOT NULL, longitude REAL NOT NULL);
CREATE TABLE history(id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id), city_id INTEGER NOT NULL REFERENCES cities(id),
    temperature REAL NOT NULL, humidity INTEGER NOT NULL, wind REAL NOT NULL,
    queried_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
''')
from flask import g


def _test_db_connection():
    if 'test_db' not in g:
        g.test_db = _test_db
        g.test_db.row_factory = sqlite3.Row
        g.test_db.execute('PRAGMA foreign_keys=ON')
    return g.test_db


application.db = _test_db_connection

CITY_VALUES = (524901, 'Москва', 'Россия', 55.75, 37.62)


def fake_weather(name):
    # app.py writes the city row itself; abort() must come from inside the request context.
    if name.lower() == 'атлантида':
        application.abort(404, 'Город не найден')
    return ({'id': 524901, 'name': 'Москва', 'country': 'Россия', 'latitude': 55.75, 'longitude': 37.62},
            (-4.2, 81, 11.5))


class WeatherAPITest(unittest.TestCase):
    def setUp(self):
        self.client = application.app.test_client()
        _test_db.execute('DELETE FROM history')
        _test_db.execute('DELETE FROM users')
        _test_db.commit()
        self.patcher = mock.patch.object(application, 'weather', side_effect=fake_weather)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()

    def register(self, login, password='secretpass1'):
        return self.client.post('/api/register', json={'login': login, 'password': password})

    def test_01_register_first_user_is_admin(self):
        res = self.register('student')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.get_json(), {'login': 'student', 'role': 'admin'})

    def test_02_register_second_user_is_regular(self):
        self.register('student')
        res = self.register('second')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.get_json()['role'], 'user')

    def test_03_register_validation(self):
        self.assertEqual(self.client.post('/api/register', json={'login': 'ab', 'password': 'secretpass1'}).status_code, 400)
        self.assertEqual(self.client.post('/api/register', json={'login': 'bad login', 'password': 'secretpass1'}).status_code, 400)
        self.assertEqual(self.client.post('/api/register', json={'login': 'student', 'password': 'short'}).status_code, 400)
        self.assertEqual(self.client.post('/api/register', json={'login': 'student', 'password': '        '}).status_code, 400)
        self.assertEqual(self.client.post('/api/register', json={'login': 5, 'password': 'secretpass1'}).status_code, 400)

    def test_04_duplicate_login(self):
        self.register('student')
        self.assertEqual(self.register('student').status_code, 400)

    def test_05_history_requires_session(self):
        self.assertEqual(self.client.get('/api/history').status_code, 401)
        self.assertEqual(self.client.post('/api/history', json={'city': 'Москва'}).status_code, 401)

    def test_06_login_and_logout(self):
        self.register('student')
        self.assertEqual(self.client.post('/api/logout').get_json(), {'ok': True})
        self.assertEqual(self.client.post('/api/login', json={'login': 'student', 'password': 'wrongpass1'}).status_code, 401)
        res = self.client.post('/api/login', json={'login': 'student', 'password': 'secretpass1'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()['role'], 'admin')

    def test_07_create_read_update_delete(self):
        self.register('student')
        created = self.client.post('/api/history', json={'city': 'Москва'})
        self.assertEqual(created.status_code, 201)
        record = created.get_json()
        self.assertEqual((record['city'], record['country'], record['login']), ('Москва', 'Россия', 'student'))
        self.assertEqual(record['temperature'], -4.2)
        item = record['id']

        listing = self.client.get('/api/history').get_json()
        self.assertEqual(listing['user']['role'], 'admin')
        self.assertEqual([row['id'] for row in listing['items']], [item])

        self.assertEqual(self.client.get(f'/api/history/{item}').get_json()['city'], 'Москва')

        updated = self.client.put(f'/api/history/{item}', json={'city': 'Москва'})
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.get_json()['id'], item)

        self.assertEqual(self.client.delete(f'/api/history/{item}').get_json(), {'ok': True})
        self.assertEqual(self.client.get(f'/api/history/{item}').status_code, 404)

    def test_08_invalid_city(self):
        self.register('student')
        for body in ({'city': 'a'}, {'city': '12345'}, {'city': None}, {}):
            self.assertEqual(self.client.post('/api/history', json=body).status_code, 400)
        self.assertEqual(self.client.post('/api/history', json={'city': 'Атлантида'}).status_code, 404)
        self.assertEqual(self.client.get('/api/history').get_json()['items'], [])

    def test_09_user_isolated_from_foreign_record(self):
        self.register('admin_user')
        item = self.client.post('/api/history', json={'city': 'Москва'}).get_json()['id']
        other = application.app.test_client()
        other.post('/api/register', json={'login': 'regular', 'password': 'secretpass1'})

        self.assertEqual(other.get(f'/api/history/{item}').status_code, 404)
        self.assertEqual(other.put(f'/api/history/{item}', json={'city': 'Москва'}).status_code, 404)
        self.assertEqual(other.delete(f'/api/history/{item}').status_code, 404)
        self.assertEqual(other.get('/api/history').get_json()['items'], [])
        self.assertEqual(self.client.get(f'/api/history/{item}').status_code, 200)

    def test_10_admin_sees_foreign_record(self):
        self.register('admin_user')
        other = application.app.test_client()
        other.post('/api/register', json={'login': 'regular', 'password': 'secretpass1'})
        item = other.post('/api/history', json={'city': 'Москва'}).get_json()['id']

        self.assertEqual(len(self.client.get('/api/history').get_json()['items']), 1)
        self.assertEqual(self.client.get(f'/api/history/{item}').status_code, 200)

    def test_11_json_errors(self):
        self.register('student')
        res = self.client.post('/api/history', data='not json', content_type='application/json')
        self.assertEqual(res.status_code, 400)
        self.assertIn('error', res.get_json())
        self.assertEqual(self.client.get('/api/unknown').status_code, 404)


def tearDownModule():
    _test_db.close()
    try:
        os.remove(_db_path)
        _tmpdir.cleanup()
    except OSError:
        pass


if __name__ == '__main__':
    unittest.main()

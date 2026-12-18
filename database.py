import os
import sqlite3
from .config import DATABASE_PATH

os.makedirs(os.path.dirname(DATABASE_PATH) or ".", exist_ok=True)


def connect():
    db = sqlite3.connect(DATABASE_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def initialize():
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            display_name TEXT NOT NULL,
            role TEXT NOT NULL,
            gray_group INTEGER,
            platform TEXT NOT NULL,
            chat_id TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            UNIQUE(username,platform)
        );
        CREATE TABLE IF NOT EXISTS debates(
            id INTEGER PRIMARY KEY,
            topic TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            current_step INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS assignments(
            debate_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            team INTEGER,
            role_name TEXT,
            PRIMARY KEY(debate_id,user_id),
            FOREIGN KEY(debate_id) REFERENCES debates(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS speeches(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            debate_id INTEGER NOT NULL,
            step INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            platform TEXT NOT NULL,
            file_id TEXT,
            file_path TEXT,
            duration INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(debate_id,step)
        );
        CREATE TABLE IF NOT EXISTS scores(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            debate_id INTEGER NOT NULL,
            judge_id INTEGER NOT NULL,
            team INTEGER NOT NULL,
            argument REAL NOT NULL,
            rebuttal REAL NOT NULL,
            delivery REAL NOT NULL,
            structure REAL NOT NULL,
            teamwork REAL NOT NULL,
            time_rules REAL NOT NULL,
            note TEXT DEFAULT '',
            UNIQUE(debate_id,judge_id,team)
        );
        CREATE TABLE IF NOT EXISTS judge_reviews(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            debate_id INTEGER NOT NULL,
            judge_id INTEGER NOT NULL,
            file_path TEXT NOT NULL,
            transcript TEXT DEFAULT '',
            analysis TEXT DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS gray_reviews(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            debate_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            file_path TEXT NOT NULL,
            transcript TEXT DEFAULT '',
            UNIQUE(debate_id,user_id)
        );
        CREATE TABLE IF NOT EXISTS votes(
            debate_id INTEGER NOT NULL,
            voter_id INTEGER NOT NULL,
            vote_type TEXT NOT NULL,
            choice TEXT NOT NULL,
            PRIMARY KEY(debate_id,voter_id,vote_type)
        );
        CREATE TABLE IF NOT EXISTS reports(
            debate_id INTEGER PRIMARY KEY,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """)


def one(sql, args=()):
    with connect() as db:
        return db.execute(sql, args).fetchone()


def all_rows(sql, args=()):
    with connect() as db:
        return db.execute(sql, args).fetchall()


def execute(sql, args=()):
    with connect() as db:
        cur = db.execute(sql, args)
        return cur.lastrowid

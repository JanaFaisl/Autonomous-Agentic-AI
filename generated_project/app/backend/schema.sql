-- Generated DDL (SQLite)

-- Store user accounts for everyday readers and students
CREATE TABLE IF NOT EXISTS users (
    id TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    username TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL DEFAULT 'everyday_reader',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login TEXT,
    PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);

-- Store Quran chapters (surahs) metadata
CREATE TABLE IF NOT EXISTS surahs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name_arabic TEXT NOT NULL,
    name_english TEXT NOT NULL,
    name_translation TEXT NOT NULL,
    revelation_place TEXT NOT NULL,
    total_verses INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_surahs_name_english ON surahs(name_english);

-- Store individual Quran verses with Arabic text
CREATE TABLE IF NOT EXISTS verses (
    id TEXT NOT NULL UNIQUE,
    surah_id INTEGER NOT NULL,
    verse_number INTEGER NOT NULL,
    text_arabic TEXT NOT NULL,
    text_simple TEXT NOT NULL,
    juz_number INTEGER NOT NULL,
    page_number INTEGER NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY (surah_id) REFERENCES surahs(id)
);

CREATE INDEX IF NOT EXISTS idx_verses_surah_id ON verses(surah_id);
CREATE INDEX IF NOT EXISTS idx_verses_verse_number ON verses(verse_number);
CREATE INDEX IF NOT EXISTS idx_verses_text_simple ON verses(text_simple);

-- Store information about translation authors
CREATE TABLE IF NOT EXISTS translators (
    id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    language TEXT NOT NULL,
    description TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS idx_translators_language ON translators(language);
CREATE INDEX IF NOT EXISTS idx_translators_name ON translators(name);

-- Store verse translations in multiple languages
CREATE TABLE IF NOT EXISTS translations (
    id TEXT NOT NULL UNIQUE,
    verse_id TEXT NOT NULL,
    translator_id TEXT NOT NULL,
    text TEXT NOT NULL,
    footnotes TEXT,
    PRIMARY KEY (id),
    FOREIGN KEY (verse_id) REFERENCES verses(id),
    FOREIGN KEY (translator_id) REFERENCES translators(id)
);

CREATE INDEX IF NOT EXISTS idx_translations_verse_id ON translations(verse_id);
CREATE INDEX IF NOT EXISTS idx_translations_translator_id ON translations(translator_id);

-- Store information about Quran reciters
CREATE TABLE IF NOT EXISTS reciters (
    id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    style TEXT,
    description TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS idx_reciters_name ON reciters(name);

-- Store audio file references for verse recitations
CREATE TABLE IF NOT EXISTS audio_recitations (
    id TEXT NOT NULL UNIQUE,
    verse_id TEXT NOT NULL,
    reciter_id TEXT NOT NULL,
    audio_url TEXT NOT NULL,
    duration_seconds INTEGER,
    file_format TEXT NOT NULL DEFAULT 'mp3',
    PRIMARY KEY (id),
    FOREIGN KEY (verse_id) REFERENCES verses(id),
    FOREIGN KEY (reciter_id) REFERENCES reciters(id)
);

CREATE INDEX IF NOT EXISTS idx_audio_recitations_verse_id ON audio_recitations(verse_id);
CREATE INDEX IF NOT EXISTS idx_audio_recitations_reciter_id ON audio_recitations(reciter_id);

-- Store user bookmarked verses
CREATE TABLE IF NOT EXISTS bookmarks (
    id TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL,
    verse_id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    folder_name TEXT,
    PRIMARY KEY (id),
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (verse_id) REFERENCES verses(id)
);

CREATE INDEX IF NOT EXISTS idx_bookmarks_user_id ON bookmarks(user_id);
CREATE INDEX IF NOT EXISTS idx_bookmarks_verse_id ON bookmarks(verse_id);
CREATE INDEX IF NOT EXISTS idx_bookmarks_created_at ON bookmarks(created_at);

-- Store user personal notes on verses
CREATE TABLE IF NOT EXISTS notes (
    id TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL,
    verse_id TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (verse_id) REFERENCES verses(id)
);

CREATE INDEX IF NOT EXISTS idx_notes_user_id ON notes(user_id);
CREATE INDEX IF NOT EXISTS idx_notes_verse_id ON notes(verse_id);
CREATE INDEX IF NOT EXISTS idx_notes_updated_at ON notes(updated_at);

-- Store user preferences for translations, notifications, and display settings
CREATE TABLE IF NOT EXISTS user_preferences (
    id TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL UNIQUE,
    preferred_translator_ids TEXT,
    preferred_reciter_id TEXT,
    daily_notification_enabled INTEGER NOT NULL DEFAULT 0,
    notification_time TEXT,
    timezone TEXT,
    font_size TEXT NOT NULL DEFAULT 'medium',
    theme TEXT NOT NULL DEFAULT 'light',
    PRIMARY KEY (id),
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (preferred_reciter_id) REFERENCES reciters(id)
);

CREATE INDEX IF NOT EXISTS idx_user_preferences_user_id ON user_preferences(user_id);

-- Track sent daily verse notifications to users
CREATE TABLE IF NOT EXISTS daily_notifications (
    id TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL,
    verse_id TEXT NOT NULL,
    sent_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    opened INTEGER NOT NULL DEFAULT 0,
    opened_at TEXT,
    PRIMARY KEY (id),
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (verse_id) REFERENCES verses(id)
);

CREATE INDEX IF NOT EXISTS idx_daily_notifications_user_id ON daily_notifications(user_id);
CREATE INDEX IF NOT EXISTS idx_daily_notifications_sent_at ON daily_notifications(sent_at);
CREATE INDEX IF NOT EXISTS idx_daily_notifications_verse_id ON daily_notifications(verse_id);

-- Store Quranic topics and themes for categorization
CREATE TABLE IF NOT EXISTS topics (
    id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE,
    description TEXT,
    parent_topic_id TEXT,
    PRIMARY KEY (id),
    FOREIGN KEY (parent_topic_id) REFERENCES topics(id)
);

CREATE INDEX IF NOT EXISTS idx_topics_name ON topics(name);
CREATE INDEX IF NOT EXISTS idx_topics_parent_topic_id ON topics(parent_topic_id);

-- Junction table for many-to-many relationship between verses and topics
CREATE TABLE IF NOT EXISTS verse_topics (
    id TEXT NOT NULL UNIQUE,
    verse_id TEXT NOT NULL,
    topic_id TEXT NOT NULL,
    relevance_score INTEGER,
    PRIMARY KEY (id),
    FOREIGN KEY (verse_id) REFERENCES verses(id),
    FOREIGN KEY (topic_id) REFERENCES topics(id)
);

CREATE INDEX IF NOT EXISTS idx_verse_topics_verse_id ON verse_topics(verse_id);
CREATE INDEX IF NOT EXISTS idx_verse_topics_topic_id ON verse_topics(topic_id);

-- Track user search queries for analytics and personalization
CREATE TABLE IF NOT EXISTS search_history (
    id TEXT NOT NULL UNIQUE,
    user_id TEXT,
    query TEXT NOT NULL,
    search_type TEXT NOT NULL DEFAULT 'keyword',
    results_count INTEGER,
    searched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_search_history_user_id ON search_history(user_id);
CREATE INDEX IF NOT EXISTS idx_search_history_searched_at ON search_history(searched_at);
CREATE INDEX IF NOT EXISTS idx_search_history_query ON search_history(query);

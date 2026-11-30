-- Generated DDL (PostgreSQL)

-- Store user accounts for everyday readers and students
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    username VARCHAR(255) NOT NULL UNIQUE,
    role VARCHAR(255) NOT NULL DEFAULT 'everyday_reader',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);

-- Store Quran chapters (surahs) metadata
CREATE TABLE IF NOT EXISTS surahs (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name_arabic VARCHAR(255) NOT NULL,
    name_english VARCHAR(255) NOT NULL,
    name_translation VARCHAR(255) NOT NULL,
    revelation_place VARCHAR(255) NOT NULL,
    total_verses INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_surahs_name_english ON surahs(name_english);

-- Store individual Quran verses with Arabic text
CREATE TABLE IF NOT EXISTS verses (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    surah_id INTEGER NOT NULL,
    verse_number INTEGER NOT NULL,
    text_arabic TEXT NOT NULL,
    text_simple TEXT NOT NULL,
    juz_number INTEGER NOT NULL,
    page_number INTEGER NOT NULL,
    FOREIGN KEY (surah_id) REFERENCES surahs(id)
);

CREATE INDEX IF NOT EXISTS idx_verses_surah_id ON verses(surah_id);
CREATE INDEX IF NOT EXISTS idx_verses_verse_number ON verses(verse_number);
CREATE INDEX IF NOT EXISTS idx_verses_text_simple ON verses(text_simple);

-- Store information about translation authors
CREATE TABLE IF NOT EXISTS translators (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    language VARCHAR(255) NOT NULL,
    description TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS idx_translators_language ON translators(language);
CREATE INDEX IF NOT EXISTS idx_translators_name ON translators(name);

-- Store verse translations in multiple languages
CREATE TABLE IF NOT EXISTS translations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    verse_id UUID NOT NULL,
    translator_id UUID NOT NULL,
    text TEXT NOT NULL,
    footnotes TEXT,
    FOREIGN KEY (verse_id) REFERENCES verses(id),
    FOREIGN KEY (translator_id) REFERENCES translators(id)
);

CREATE INDEX IF NOT EXISTS idx_translations_verse_id ON translations(verse_id);
CREATE INDEX IF NOT EXISTS idx_translations_translator_id ON translations(translator_id);

-- Store information about Quran reciters
CREATE TABLE IF NOT EXISTS reciters (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    style VARCHAR(255),
    description TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS idx_reciters_name ON reciters(name);

-- Store audio file references for verse recitations
CREATE TABLE IF NOT EXISTS audio_recitations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    verse_id UUID NOT NULL,
    reciter_id UUID NOT NULL,
    audio_url VARCHAR(255) NOT NULL,
    duration_seconds INTEGER,
    file_format VARCHAR(255) NOT NULL DEFAULT 'mp3',
    FOREIGN KEY (verse_id) REFERENCES verses(id),
    FOREIGN KEY (reciter_id) REFERENCES reciters(id)
);

CREATE INDEX IF NOT EXISTS idx_audio_recitations_verse_id ON audio_recitations(verse_id);
CREATE INDEX IF NOT EXISTS idx_audio_recitations_reciter_id ON audio_recitations(reciter_id);

-- Store user bookmarked verses
CREATE TABLE IF NOT EXISTS bookmarks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL,
    verse_id UUID NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    folder_name VARCHAR(255),
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (verse_id) REFERENCES verses(id)
);

CREATE INDEX IF NOT EXISTS idx_bookmarks_user_id ON bookmarks(user_id);
CREATE INDEX IF NOT EXISTS idx_bookmarks_verse_id ON bookmarks(verse_id);
CREATE INDEX IF NOT EXISTS idx_bookmarks_created_at ON bookmarks(created_at);

-- Store user personal notes on verses
CREATE TABLE IF NOT EXISTS notes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL,
    verse_id UUID NOT NULL,
    content TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (verse_id) REFERENCES verses(id)
);

CREATE INDEX IF NOT EXISTS idx_notes_user_id ON notes(user_id);
CREATE INDEX IF NOT EXISTS idx_notes_verse_id ON notes(verse_id);
CREATE INDEX IF NOT EXISTS idx_notes_updated_at ON notes(updated_at);

-- Store user preferences for translations, notifications, and display settings
CREATE TABLE IF NOT EXISTS user_preferences (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL UNIQUE,
    preferred_translator_ids JSONB,
    preferred_reciter_id UUID,
    daily_notification_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    notification_time VARCHAR(255),
    timezone VARCHAR(255),
    font_size VARCHAR(255) NOT NULL DEFAULT 'medium',
    theme VARCHAR(255) NOT NULL DEFAULT 'light',
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (preferred_reciter_id) REFERENCES reciters(id)
);

CREATE INDEX IF NOT EXISTS idx_user_preferences_user_id ON user_preferences(user_id);

-- Track sent daily verse notifications to users
CREATE TABLE IF NOT EXISTS daily_notifications (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL,
    verse_id UUID NOT NULL,
    sent_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    opened BOOLEAN NOT NULL DEFAULT FALSE,
    opened_at TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (verse_id) REFERENCES verses(id)
);

CREATE INDEX IF NOT EXISTS idx_daily_notifications_user_id ON daily_notifications(user_id);
CREATE INDEX IF NOT EXISTS idx_daily_notifications_sent_at ON daily_notifications(sent_at);
CREATE INDEX IF NOT EXISTS idx_daily_notifications_verse_id ON daily_notifications(verse_id);

-- Store Quranic topics and themes for categorization
CREATE TABLE IF NOT EXISTS topics (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    parent_topic_id UUID,
    FOREIGN KEY (parent_topic_id) REFERENCES topics(id)
);

CREATE INDEX IF NOT EXISTS idx_topics_name ON topics(name);
CREATE INDEX IF NOT EXISTS idx_topics_parent_topic_id ON topics(parent_topic_id);

-- Junction table for many-to-many relationship between verses and topics
CREATE TABLE IF NOT EXISTS verse_topics (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    verse_id UUID NOT NULL,
    topic_id UUID NOT NULL,
    relevance_score INTEGER,
    FOREIGN KEY (verse_id) REFERENCES verses(id),
    FOREIGN KEY (topic_id) REFERENCES topics(id)
);

CREATE INDEX IF NOT EXISTS idx_verse_topics_verse_id ON verse_topics(verse_id);
CREATE INDEX IF NOT EXISTS idx_verse_topics_topic_id ON verse_topics(topic_id);

-- Track user search queries for analytics and personalization
CREATE TABLE IF NOT EXISTS search_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID,
    query VARCHAR(255) NOT NULL,
    search_type VARCHAR(255) NOT NULL DEFAULT 'keyword',
    results_count INTEGER,
    searched_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_search_history_user_id ON search_history(user_id);
CREATE INDEX IF NOT EXISTS idx_search_history_searched_at ON search_history(searched_at);
CREATE INDEX IF NOT EXISTS idx_search_history_query ON search_history(query);

# Quran Search App

Generated from your requirements, database schema, and UI/UX design.

## Features
- **Advanced Verse Search** (High): Search Quran verses by keywords, topics, or phrases with accurate results.
- **Multiple Clear Translations** (High): Display verses with multiple high-quality translations for better understanding.
- **Bookmarking and Notes** (Medium): Save favorite verses and add personal notes for future reference.
- **Audio Recitation** (Medium): Listen to professional recitations of Quran verses with translation sync.
- **Daily Verse Notifications** (Low): Receive daily inspirational verses with translations as notifications.

## Database tables
- `users`
- `surahs`
- `verses`
- `translators`
- `translations`
- `reciters`
- `audio_recitations`
- `bookmarks`
- `notes`
- `user_preferences`
- `daily_notifications`
- `topics`
- `verse_topics`
- `search_history`

## Screens
- Home Screen
- Search Screen
- Verse Detail Screen
- Bookmarks Screen
- Profile Screen
- Note Editor Modal

## Running this project

### Backend (Express + SQLite)
Requires **Node.js 22.5+** (uses the built-in `node:sqlite` module — no native compilation, no node-gyp, nothing that can break across Node versions or platforms).
```bash
cd backend
npm install
npm start
```
Serves a REST API at `http://localhost:4000/api/<table>` for every generated table (GET list, GET :id, POST, PUT :id, DELETE :id). The SQLite DB file (`app.db`) is created automatically from `schema.sql` on first run.

### Frontend (React + Vite)
```bash
cd frontend
npm install
npm run dev
```
Opens a page per generated screen with basic navigation, styled with your design's color scheme. The dev server proxies `/api` to the backend on port 4000.

## Notes
This is a starting scaffold, not a finished app: the frontend renders each screen's components as simple placeholders (buttons/inputs/cards) rather than final visual designs, and backend routes are generic CRUD. Use it as a working base to build the real feature logic on top of.

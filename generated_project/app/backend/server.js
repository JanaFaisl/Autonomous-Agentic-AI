const express = require("express");
const cors = require("cors");
const usersRouter = require("./routes/users");
const surahsRouter = require("./routes/surahs");
const versesRouter = require("./routes/verses");
const translatorsRouter = require("./routes/translators");
const translationsRouter = require("./routes/translations");
const recitersRouter = require("./routes/reciters");
const audioRecitationsRouter = require("./routes/audio-recitations");
const bookmarksRouter = require("./routes/bookmarks");
const notesRouter = require("./routes/notes");
const userPreferencesRouter = require("./routes/user-preferences");
const dailyNotificationsRouter = require("./routes/daily-notifications");
const topicsRouter = require("./routes/topics");
const verseTopicsRouter = require("./routes/verse-topics");
const searchHistoryRouter = require("./routes/search-history");

const app = express();
app.use(cors());
app.use(express.json());

app.get("/api/health", (req, res) => res.json({ status: "ok", project: "Quran Search App" }));

app.use("/api/users", usersRouter);
app.use("/api/surahs", surahsRouter);
app.use("/api/verses", versesRouter);
app.use("/api/translators", translatorsRouter);
app.use("/api/translations", translationsRouter);
app.use("/api/reciters", recitersRouter);
app.use("/api/audio-recitations", audioRecitationsRouter);
app.use("/api/bookmarks", bookmarksRouter);
app.use("/api/notes", notesRouter);
app.use("/api/user-preferences", userPreferencesRouter);
app.use("/api/daily-notifications", dailyNotificationsRouter);
app.use("/api/topics", topicsRouter);
app.use("/api/verse-topics", verseTopicsRouter);
app.use("/api/search-history", searchHistoryRouter);

const PORT = process.env.PORT || 4000;
app.listen(PORT, () => console.log(`Quran Search App backend listening on http://localhost:${PORT}`));

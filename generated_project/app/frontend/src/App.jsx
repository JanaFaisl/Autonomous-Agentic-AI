import { Routes, Route, NavLink } from "react-router-dom";
import HomeScreen from "./pages/HomeScreen.jsx";
import SearchScreen from "./pages/SearchScreen.jsx";
import VerseDetailScreen from "./pages/VerseDetailScreen.jsx";
import BookmarksScreen from "./pages/BookmarksScreen.jsx";
import ProfileScreen from "./pages/ProfileScreen.jsx";
import NoteEditorModal from "./pages/NoteEditorModal.jsx";

export default function App() {
  return (
    <div className="device-frame">
      <div className="screen-shell">
        <Routes>
          <Route path="/" element={<HomeScreen />} />
          <Route path="/search-screen" element={<SearchScreen />} />
          <Route path="/verse-detail-screen" element={<VerseDetailScreen />} />
          <Route path="/bookmarks-screen" element={<BookmarksScreen />} />
          <Route path="/profile-screen" element={<ProfileScreen />} />
          <Route path="/note-editor-modal" element={<NoteEditorModal />} />
        </Routes>
      </div>
      <nav className="bottom-nav">
        <NavLink to="/" end className={({ isActive }) => "nav-item" + (isActive ? " active" : "")}>
          <div className="nav-ic">{"\u2302"}</div>
          <div className="lbl">{"Home Screen"}</div>
        </NavLink>
        <NavLink to="/search-screen" end className={({ isActive }) => "nav-item" + (isActive ? " active" : "")}>
          <div className="nav-ic">{"\ud83d\udd0d"}</div>
          <div className="lbl">{"Search Screen"}</div>
        </NavLink>
        <NavLink to="/verse-detail-screen" end className={({ isActive }) => "nav-item" + (isActive ? " active" : "")}>
          <div className="nav-ic">{"\u25cf"}</div>
          <div className="lbl">{"Verse Detail Screen"}</div>
        </NavLink>
        <NavLink to="/bookmarks-screen" end className={({ isActive }) => "nav-item" + (isActive ? " active" : "")}>
          <div className="nav-ic">{"\u2605"}</div>
          <div className="lbl">{"Bookmarks Screen"}</div>
        </NavLink>
      </nav>
    </div>
  );
}

import { useNavigate } from "react-router-dom";

export default function BookmarksScreen() {
  const navigate = useNavigate();
  return (
    <>
      <div className="appbar">
        <button className="back-btn icon-btn" onClick={() => navigate(-1)} aria-label="Go back">←</button>
        <div className="title">{"Bookmarks Screen"}</div>
        <button className="icon-btn" onClick={() => alert("Notifications")} aria-label="Notifications">◉</button>
      </div>
      <div className="screen-content">
      <div className="card">
        <div className="row">
          <div className="ic">{"\u25a4"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Bookmarks Header"}</div>
            <div className="t2">{"Header"}</div>
          </div>
        </div>
      </div>
      <div className="card">
        <div className="row">
          <div className="ic">{"F"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Folder Tabs"}</div>
            <div className="t2">{"Tabs"}</div>
          </div>
        </div>
      </div>
      <div className="section-label">{"Lists & Menus"}</div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u2630"}</div>
          <div className="t1">{"Sort and Filter Bar"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card">
        <div className="row">
          <div className="ic">{"\u2605"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Bookmarks Count"}</div>
            <div className="t2">{"Text"}</div>
          </div>
        </div>
      </div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u2630"}</div>
          <div className="t1">{"Bookmarked Verses List"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="section-label">{"Primary Actions"}</div>
      <button className="btn-primary" onClick={() => navigate("/bookmarks-screen")}>
        <span>{"\u25b6"}</span> <span>{"Bookmark Card Actions"}</span>
      </button>
      <div className="section-label">{"Media & Images"}</div>
      <div className="card" style={{ cursor: "default" }} >
        <div className="image-placeholder">🖼️</div>
        <div className="row">
          <div className="ic">{"\u25a3"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Empty State"}</div>
            <div className="t2">{"Image"}</div>
          </div>
          
        </div>
      </div>
      <button className="btn-primary" >
        <span>{"\u25b6"}</span> <span>{"Create Folder Button"}</span>
      </button>
      <div className="section-label">{"Content Cards"}</div>
      <div className="card" style={{ cursor: "default" }} >
        <div className="row">
          <div className="ic">{"\u25a6"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Bulk Actions Bar"}</div>
            <div className="t2">{"Card"}</div>
          </div>
          
        </div>
      </div>
      <div className="card">
        <div className="row">
          <div className="ic">{"B"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Bottom Navigation Bar"}</div>
            <div className="t2">{"Navigation"}</div>
          </div>
        </div>
      </div>
      </div>
    </>
  );
}

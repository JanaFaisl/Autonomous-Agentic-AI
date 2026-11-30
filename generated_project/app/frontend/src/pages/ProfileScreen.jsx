import { useNavigate } from "react-router-dom";

export default function ProfileScreen() {
  const navigate = useNavigate();
  return (
    <>
      <div className="appbar">
        <button className="back-btn icon-btn" onClick={() => navigate(-1)} aria-label="Go back">←</button>
        <div className="title">{"Profile Screen"}</div>
        <button className="icon-btn" onClick={() => alert("Notifications")} aria-label="Notifications">◉</button>
      </div>
      <div className="screen-content">
      <div className="card" style={{ cursor: "pointer" }} onClick={() => navigate("/profile-screen")}>
        <div className="image-placeholder">🖼️</div>
        <div className="row">
          <div className="ic">{"\u25a4"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Profile Header"}</div>
            <div className="t2">{"Header"}</div>
          </div>
          <span style={{ marginLeft: "auto", opacity: 0.35, fontWeight: 900, fontSize: "1.2rem" }}>›</span>
        </div>
      </div>
      <div className="section-label">{"Content Cards"}</div>
      <div className="card" style={{ cursor: "default" }} >
        <div className="row">
          <div className="ic">{"\u25a6"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Reading Stats Card"}</div>
            <div className="t2">{"Card"}</div>
          </div>
          
        </div>
      </div>
      <div className="section-label">{"Lists & Menus"}</div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u2630"}</div>
          <div className="t1">{"Preferences Section"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u2630"}</div>
          <div className="t1">{"Translation Preferences Row"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u2630"}</div>
          <div className="t1">{"Notifications Section"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card">
        <div className="row">
          <div className="ic">{"D"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Daily Verse Toggle"}</div>
            <div className="t2">{"Toggle"}</div>
          </div>
        </div>
      </div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u2630"}</div>
          <div className="t1">{"App Settings Section"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u2630"}</div>
          <div className="t1">{"Account Actions"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card">
        <div className="row">
          <div className="ic">{"A"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"App Version"}</div>
            <div className="t2">{"Text"}</div>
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

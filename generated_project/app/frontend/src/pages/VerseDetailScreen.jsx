import { useNavigate } from "react-router-dom";

export default function VerseDetailScreen() {
  const navigate = useNavigate();
  return (
    <>
      <div className="appbar">
        <button className="back-btn icon-btn" onClick={() => navigate(-1)} aria-label="Go back">←</button>
        <div className="title">{"Verse Detail Screen"}</div>
        <button className="icon-btn" onClick={() => alert("Notifications")} aria-label="Notifications">◉</button>
      </div>
      <div className="screen-content">
      <div className="card">
        <div className="row">
          <div className="ic">{"\u25a4"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Detail Header"}</div>
            <div className="t2">{"Header"}</div>
          </div>
        </div>
      </div>
      <div className="section-label">{"Content Cards"}</div>
      <div className="card" style={{ cursor: "pointer" }} onClick={() => navigate("/verse-detail-screen")}>
        <div className="row">
          <div className="ic">{"\u25a6"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Arabic Verse Card"}</div>
            <div className="t2">{"Card"}</div>
          </div>
          <span style={{ marginLeft: "auto", opacity: 0.35, fontWeight: 900, fontSize: "1.2rem" }}>›</span>
        </div>
      </div>
      <div className="card" style={{ cursor: "default" }} >
        <div className="row">
          <div className="ic">{"\u25a6"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Audio Player Controls"}</div>
            <div className="t2">{"Card"}</div>
          </div>
          
        </div>
      </div>
      <div className="section-label">{"Primary Actions"}</div>
      <button className="btn-primary" >
        <span>{"\u25b6"}</span> <span>{"Reciter Selector"}</span>
      </button>
      <div className="card">
        <div className="row">
          <div className="ic">{"\u25a4"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Translations Section Header"}</div>
            <div className="t2">{"Text"}</div>
          </div>
        </div>
      </div>
      <div className="section-label">{"Lists & Menus"}</div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u25a6"}</div>
          <div className="t1">{"Translation Cards List"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u25b6"}</div>
          <div className="t1">{"Action Buttons Row"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card" style={{ cursor: "pointer" }} onClick={() => navigate("/note-editor-modal")}>
        <div className="row">
          <div className="ic">{"\u25a6"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Existing Note Display"}</div>
            <div className="t2">{"Card"}</div>
          </div>
          <span style={{ marginLeft: "auto", opacity: 0.35, fontWeight: 900, fontSize: "1.2rem" }}>›</span>
        </div>
      </div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u2630"}</div>
          <div className="t1">{"Context Navigation"}</div>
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
          <div className="t1">{"Related Topics Tags"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      </div>
    </>
  );
}

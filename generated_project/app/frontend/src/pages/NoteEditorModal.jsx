import { useNavigate } from "react-router-dom";

export default function NoteEditorModal() {
  const navigate = useNavigate();
  return (
    <>
      <div className="appbar">
        <button className="back-btn icon-btn" onClick={() => navigate(-1)} aria-label="Go back">←</button>
        <div className="title">{"Note Editor Modal"}</div>
        <button className="icon-btn" onClick={() => alert("Notifications")} aria-label="Notifications">◉</button>
      </div>
      <div className="screen-content">
      <div className="card">
        <div className="row">
          <div className="ic">{"\u25a4"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Modal Header"}</div>
            <div className="t2">{"Header"}</div>
          </div>
        </div>
      </div>
      <div className="section-label">{"Content Cards"}</div>
      <div className="card" style={{ cursor: "pointer" }} onClick={() => navigate("/verse-detail-screen")}>
        <div className="row">
          <div className="ic">{"\u25a6"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Verse Reference Display"}</div>
            <div className="t2">{"Card"}</div>
          </div>
          <span style={{ marginLeft: "auto", opacity: 0.35, fontWeight: 900, fontSize: "1.2rem" }}>›</span>
        </div>
      </div>
      <div className="section-label">{"Forms & Inputs"}</div>
      <div style={{ margin: "14px 0" }}>
        <div className="input-label">
          <span>{"\u270e"}</span>
          <label>{"Note Text Area"}</label>
        </div>
        <div className="input-wrap">
          <div className="left">{"\u270e"}</div>
          <input className="input" type="text" placeholder="Enter note text area..." />
        </div>
      </div>
      <div className="section-label">{"Lists & Menus"}</div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u2630"}</div>
          <div className="t1">{"Formatting Toolbar"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card">
        <div className="row">
          <div className="ic">{"T"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Timestamp Display"}</div>
            <div className="t2">{"Text"}</div>
          </div>
        </div>
      </div>
      <div className="section-label">{"Primary Actions"}</div>
      <button className="btn-primary" onClick={() => navigate("/note-editor-modal")}>
        <span>{"\u25b6"}</span> <span>{"Delete Note Button"}</span>
      </button>
      <button className="btn-primary" >
        <span>{"\u25b6"}</span> <span>{"Save Button"}</span>
      </button>
      <button className="btn-primary" >
        <span>{"\u25b6"}</span> <span>{"Cancel Button"}</span>
      </button>
      </div>
    </>
  );
}

import { useNavigate } from "react-router-dom";

export default function SearchScreen() {
  const navigate = useNavigate();
  return (
    <>
      <div className="appbar">
        <button className="back-btn icon-btn" onClick={() => navigate(-1)} aria-label="Go back">←</button>
        <div className="title">{"Search Screen"}</div>
        <button className="icon-btn" onClick={() => alert("Notifications")} aria-label="Notifications">◉</button>
      </div>
      <div className="screen-content">
      <div className="card">
        <div className="row">
          <div className="ic">{"\ud83d\udd0d"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Search Header"}</div>
            <div className="t2">{"Header"}</div>
          </div>
        </div>
      </div>
      <div className="section-label">{"Forms & Inputs"}</div>
      <div style={{ margin: "14px 0" }}>
        <div className="input-label">
          <span>{"\ud83d\udd0d"}</span>
          <label>{"Search Input Field"}</label>
        </div>
        <div className="input-wrap">
          <div className="left">{"\ud83d\udd0d"}</div>
          <input className="input" type="text" placeholder="Enter search input field..." />
        </div>
      </div>
      <div className="card">
        <div className="row">
          <div className="ic">{"\ud83d\udd0d"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Search Type Tabs"}</div>
            <div className="t2">{"Tabs"}</div>
          </div>
        </div>
      </div>
      <div className="section-label">{"Lists & Menus"}</div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\u2630"}</div>
          <div className="t1">{"Active Filters Chips"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\ud83d\udd0d"}</div>
          <div className="t1">{"Search Results List"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
        </div>
      </div>
      <div className="card">
        <div className="row">
          <div className="ic">{"R"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Results Count Badge"}</div>
            <div className="t2">{"Text"}</div>
          </div>
        </div>
      </div>
      <div className="section-label">{"Media & Images"}</div>
      <div className="card" style={{ cursor: "default" }} >
        <div className="image-placeholder">🖼️</div>
        <div className="row">
          <div className="ic">{"\u25a3"}</div>
          <div style={{ flex: 1 }}>
            <div className="t1">{"Empty State Illustration"}</div>
            <div className="t2">{"Image"}</div>
          </div>
          
        </div>
      </div>
      <div className="card">
        <div className="row" style={{ marginBottom: "8px" }}>
          <div className="ic">{"\ud83d\udd0d"}</div>
          <div className="t1">{"Recent Searches Section"}</div>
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
          <div className="t1">{"Popular Topics Suggestions"}</div>
        </div>
        <div style={{ paddingLeft: "52px" }}>
          <div className="list-row">• Item 1</div>
          <div className="list-row">• Item 2</div>
          <div className="list-row" style={{ borderBottom: "none" }}>• Item 3</div>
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
